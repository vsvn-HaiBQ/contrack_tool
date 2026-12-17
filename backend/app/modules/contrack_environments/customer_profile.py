"""Read the customer's collection format as measurements, never as executable input.

The export's schemaVersion is the *export format*, not a ConTrack schema version.
The caller binds the converted profile to an explicitly selected application schema.
Archives are inspected in memory and are never extracted onto the server.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import stat
import zipfile
import zlib
from pathlib import PurePosixPath

from .sample_profile import CSV_COLUMNS, STAT_COUNTERS, ProfileError, canonical, csv_profile, validate_profile
from .source_model import BUILTIN_MODELS

MAX_ZIP_BYTES = 5_000_000
MAX_EXPANDED_BYTES = 10_000_000
MAX_ENTRY_BYTES = 2_000_000
MAX_ENTRIES = 100

METRICS = {
    'database_environment': ('postgresql_version', 'encoding', 'collation', 'ctype', 'timezone', 'database_size'),
    'database_configuration': ('autovacuum', 'autovacuum_analyze_threshold', 'autovacuum_max_workers',
                               'checkpoint_timeout', 'effective_cache_size', 'max_connections'),
    'h2_environment': ('h2_version', 'connection_mode', 'read_only'),
    'h2_configuration': ('database_mode', 'cache_size', 'max_memory_rows', 'lock_timeout'),
    'server': ('os_distribution', 'os_version', 'architecture', 'cpu_family', 'logical_cores', 'memory_total',
               'memory_available', 'swap_total', 'storage_capacity', 'storage_available', 'filesystem_type',
               'disk_type', 'network_latency'),
    'runtime': ('java_version', 'java_vendor', 'jvm_xms', 'jvm_xmx', 'gc_type', 'tomcat_version', 'max_threads',
                'connection_timeout', 'pool_max', 'batch_size', 'cache_size', 'application_timeout'),
}
REPOSITORY_METRICS = ('repository_type', 'revision_count', 'commit_count', 'repository_size', 'file_count',
                      'folder_count', 'directory_depth', 'branch_count', 'tag_count', 'binary_text_ratio',
                      'files_under_1k', 'files_1k_to_1m', 'files_1m_to_100m', 'files_over_100m', 'logical_file_bytes',
                      'revision_number')
METRICS.update({key: REPOSITORY_METRICS for key in ('svn', 'svn_branches', 'github', 'github_branches')})


def _text(value, label, maximum=200):
    if not isinstance(value, str) or len(value) > maximum or any(ord(c) < 32 for c in value):
        raise ProfileError(f'ZIP {label}: invalid text (maximum {maximum} characters).')
    return value


def _json(content, name):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ProfileError(f'ZIP {name}: duplicate JSON field.')
            result[key] = value
        return result

    try:
        result = json.loads(content.decode('utf-8-sig'), object_pairs_hook=pairs,
                            parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
    except (UnicodeError, ValueError, RecursionError) as exc:
        if isinstance(exc, ProfileError):
            raise
        raise ProfileError(f'ZIP {name}: invalid UTF-8 JSON.') from exc
    if not isinstance(result, dict):
        raise ProfileError(f'ZIP {name}: expected a JSON object.')
    return result


def _read_members(content):
    if not isinstance(content, bytes) or not content or len(content) > MAX_ZIP_BYTES:
        raise ProfileError('Customer ZIP must be at most 5 MB.')
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            entries = archive.infolist()
            if not 1 <= len(entries) <= MAX_ENTRIES or sum(i.file_size for i in entries) > MAX_EXPANDED_BYTES:
                raise ProfileError('Customer ZIP exceeds 100 entries or 10 MB expanded.')
            seen, members = set(), {}
            for entry in entries:
                name = entry.orig_filename
                path = PurePosixPath(name)
                if (not name or name != entry.filename or len(name) > 250 or '\\' in name or ':' in name or path.is_absolute()
                        or '..' in path.parts or any(ord(c) < 32 for c in name)
                        or path.as_posix() != name.rstrip('/') or name.rstrip('/').casefold() in seen):
                    raise ProfileError('Customer ZIP contains an unsafe or duplicate path.')
                seen.add(name.rstrip('/').casefold())
                mode = entry.external_attr >> 16
                if stat.S_ISLNK(mode) or (stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR)):
                    raise ProfileError('Customer ZIP must not contain links or special files.')
                if (entry.flag_bits & 1 or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                        or entry.file_size > MAX_ENTRY_BYTES
                        or entry.file_size > max(1, entry.compress_size) * 200):
                    raise ProfileError('Customer ZIP contains encrypted, unsupported or oversized entries.')
                # Even unused entries are CRC/size checked; no member is executed or extracted.
                if not entry.is_dir():
                    with archive.open(entry) as source:
                        data = source.read(MAX_ENTRY_BYTES + 1)
                    if len(data) != entry.file_size or len(data) > MAX_ENTRY_BYTES:
                        raise ProfileError('Customer ZIP contains an invalid entry size.')
                    members[name] = data
            return members
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError, EOFError, zlib.error) as exc:
        raise ProfileError('Customer ZIP is corrupt or uses an unsupported format.') from exc


H2_COLUMNS = CSV_COLUMNS[:6]

SCOPE_COLUMNS = ('status', 'reason', 'is_sample', 'scope', 'project_id', 'project_name',
                 'branch_id', 'branch_name', 'schema', 'table', 'row_count', 'count_method', 'mapping_version')


def _distribution(members, indexed, document, profile, manifest):
    """The detailed scope counts take precedence over whole-database estimates, never vice versa."""
    path, section_id = 'database/project_branch_profile.csv', 'database_project_branch_profile'
    section = indexed.get(section_id)
    declared = section_id in manifest.get('sections', []) or 'database/scope_info.json' in members or 'database_scope_info' in indexed
    if path not in members and section is None and not declared:
        return None
    if path not in members or section is None:
        raise ProfileError('Scoped ZIP requires both project_branch_profile.csv and its profile.json section.')
    try:
        reader = csv.DictReader(io.StringIO(members[path].decode('utf-8-sig'), newline=''), strict=True)
        if reader.fieldnames != list(SCOPE_COLUMNS):
            raise ProfileError('Scoped CSV headers must be: ' + ','.join(SCOPE_COLUMNS))
        rows = list(reader)
    except (UnicodeError, csv.Error) as exc:
        raise ProfileError('Scoped CSV must contain valid UTF-8 CSV.') from exc
    if not rows or len(rows) > 1000 or any(None in r or any(v is None for v in r.values()) for r in rows):
        raise ProfileError('Scoped CSV requires 1 to 1000 complete rows.')
    repeated = []
    for row in section['rows']:
        if not isinstance(row, dict) or not isinstance(row.get('fields'), dict):
            raise ProfileError('Invalid scoped JSON measurement.')
        repeated.append({key: str(document['isSample']).lower() if key == 'is_sample' else
                         str(row.get(key, '')) if key in ('status', 'reason') else str(row['fields'].get(key, ''))
                         for key in SCOPE_COLUMNS})
    normalize = lambda values: sorted(canonical(r) for r in values)
    if normalize(rows) != normalize(repeated):
        raise ProfileError('Scoped measurements disagree between profile.json and project_branch_profile.csv.')
    measurements, contexts, versions = [], {}, set()
    for number, row in enumerate(rows, 2):
        if (row['status'] not in ('Collected', 'Exact') or row['reason'] not in ('', 'None')
                or row['count_method'] != 'exact' or row['is_sample'] != str(document['isSample']).lower()
                or not re.fullmatch(r'[0-9]{1,10}', row['row_count'])):
            raise ProfileError(f'Scoped CSV row {number}: an exact, successfully collected count is required; unavailable is not zero.')
        schema, name = row['schema'], row['table']
        # H2 default identifiers follow the same folding rule as its global table profile.
        if 'h2_table_profile' in indexed:
            schema = schema.lower() if schema.isupper() else schema
            name = name.lower() if name.isupper() else name
        measurements.append({'schema': schema, 'name': name, 'scope': row['scope'],
                             'project': row['project_id'], 'branch': row['branch_id'], 'rows': int(row['row_count'])})
        key = (row['project_id'], row['branch_id'])
        label = {'project': row['project_id'], 'branch': row['branch_id'],
                 'project_name': _text(row['project_name'], 'project name'), 'branch_name': _text(row['branch_name'], 'branch name')}
        if key in contexts and contexts[key] != label:
            raise ProfileError('Scoped ZIP has inconsistent names for the same context.')
        contexts[key] = label
        versions.add(_text(row['mapping_version'], 'mapping version', 100))
    # Global counters are deliberately not relabelled as branch counters.
    selected = {}
    for row in measurements:
        key = (row['schema'], row['name'])
        selected[key] = selected.get(key, 0) + row['rows']
    profile['tables'] = [{'schema': key[0], 'name': key[1], 'rows': count, 'protected': False,
                          'columns': {}, 'indexes': []} for key, count in sorted(selected.items())]
    profile['distribution'] = {'version': 1, 'measurements': measurements, 'mappings': []}
    # Validate duplicate/overlapping scopes, identifiers, limits and counts before accepting import.
    validate_profile(profile)
    info = indexed.get('database_scope_info')
    if 'database/scope_info.json' in members:
        external_info = _json(members['database/scope_info.json'], 'database/scope_info.json')
        if external_info != info:
            raise ProfileError('Scope information disagrees between profile.json and scope_info.json.')
    metrics = {}
    for row in (info or {}).get('rows', []):
        if not isinstance(row, dict) or not isinstance(row.get('fields'), dict):
            raise ProfileError('Invalid scope information row.')
        fields = row.get('fields', {})
        if fields.get('metric') in ('scope_mode', 'mapping_version', 'snapshot_consistency'):
            key = fields['metric']
            if key in metrics:
                raise ProfileError('Duplicate scope information metric.')
            metrics[key] = _text(fields.get('value', ''), key)
    return {'contexts': list(contexts.values()), 'measurement_count': len(measurements),
            'requested_rows': sum(r['rows'] for r in measurements), 'mapping_versions': sorted(versions),
            'status': _text(section.get('status', ''), 'scope status', 40),
            'reason': _text(section.get('reason', ''), 'scope reason', 40), **metrics}


def _h2_profile(content, name, schema_version):
    """Adapt H2 measurements to the PostgreSQL baseline without inventing PG counters.

    Default H2 identifiers are uppercase. Fold those to PostgreSQL's default lowercase;
    preserve mixed-case identifiers so Preview can check them against the real catalog.
    """
    if len(content.encode('utf-8')) > 1_000_000:
        raise ProfileError('H2 CSV must be UTF-8 text of at most 1 MB.')
    reader = csv.reader(io.StringIO(content.removeprefix('\ufeff'), newline=''), strict=True)
    tables, seen = [], set()
    try:
        headers = [h.strip() for h in next(reader, [])]
        if len(headers) != len(H2_COLUMNS) or set(headers) != set(H2_COLUMNS):
            raise ProfileError('H2 CSV headers must be: ' + ','.join(H2_COLUMNS))
        for values in reader:
            if not values:
                continue
            try:
                if len(values) != len(headers):
                    raise ProfileError('Expected exactly 6 columns; quote values containing commas.')
                row = dict(zip(headers, (v.strip() for v in values)))
                status = {'estimated': 'Estimated', 'exact': 'Exact', 'unavailable': 'Unavailable'}.get(row['status'].lower(), row['status'])
                count = row['estimated_rows']
                if status == 'Unavailable' and count.lower() in ('', 'none', 'null', 'n/a'):
                    count = None
                elif not re.fullmatch(r'[0-9]{1,19}', count):
                    raise ProfileError('estimated_rows must be a nonnegative integer, without separators or decimals.')
                else:
                    count = int(count)
                if row['is_sample'].lower() not in ('true', 'false'):
                    raise ProfileError('is_sample must be TRUE or FALSE.')
                schema, table_name = (row[k].lower() if row[k].isupper() else row[k] for k in ('schema', 'table'))
                table = {'schema': schema, 'name': table_name, 'rows': None if status == 'Unavailable' else count,
                         'protected': status == 'Unavailable', 'statistics': {
                             'status': status, 'reason': None if row['reason'].lower() in ('', 'none', 'null') else row['reason'],
                             'is_sample': row['is_sample'].lower() == 'true', **dict.fromkeys(STAT_COUNTERS)}}
                validate_profile({'format_version': 1, 'name': name, 'schema_version': schema_version, 'tables': [table]})
                if (schema, table_name) in seen:
                    raise ProfileError('Duplicate schema/table measurement after H2 identifier mapping.')
                seen.add((schema, table_name))
                tables.append(table)
                if len(tables) > 500:
                    raise ProfileError('Supply between 1 and 500 tables.')
            except ProfileError as exc:
                raise ProfileError(f'CSV row {reader.line_num}: {exc}') from exc
    except csv.Error as exc:
        raise ProfileError(f'CSV row {reader.line_num}: malformed CSV quoting.') from exc
    return validate_profile({'format_version': 1, 'name': name, 'schema_version': schema_version, 'tables': tables})


def collection_profile(content, name, schema_version):
    members = _read_members(content)
    candidates = {'table_profile': 'database/table_profile.csv', 'h2_table_profile': 'database/h2_table_profile.csv'}
    present = [key for key, path in candidates.items() if path in members]
    if any(path not in members for path in ('manifest.json', 'profile.json')) or not present:
        raise ProfileError('Customer ZIP requires manifest.json and profile.json at its root, plus '
                           'database/table_profile.csv (PostgreSQL) or database/h2_table_profile.csv (H2).')
    if len(present) != 1:
        raise ProfileError('Customer ZIP must contain exactly one database table profile: PostgreSQL or H2, not both.')
    section_id = present[0]
    csv_path = candidates[section_id]
    is_h2 = section_id == 'h2_table_profile'
    parser = _h2_profile if is_h2 else csv_profile
    columns = H2_COLUMNS if is_h2 else CSV_COLUMNS
    manifest, document = (_json(members[path], path) for path in ('manifest.json', 'profile.json'))
    for label, value in (('manifest.json', manifest), ('profile.json', document)):
        if value.get('schemaVersion') != '1.0' or type(value.get('isSample')) is not bool:
            raise ProfileError(f'ZIP {label}: supported collection schemaVersion is 1.0; isSample must be boolean.')
    if manifest['isSample'] != document['isSample'] or manifest.get('mode') != document.get('mode'):
        raise ProfileError('ZIP manifest.json and profile.json describe different collections.')
    sections = document.get('sections')
    if not isinstance(sections, list) or not 1 <= len(sections) <= 30:
        raise ProfileError('ZIP profile.json: supply 1 to 30 collection sections.')
    indexed = {}
    for section in sections:
        if (not isinstance(section, dict) or not isinstance(section.get('id'), str)
                or section['id'] in indexed or not isinstance(section.get('rows'), list)
                or len(section['rows']) > 1000):
            raise ProfileError('ZIP profile.json contains invalid or duplicate sections.')
        indexed[section['id']] = section
    if any(key in indexed for key in candidates if key != section_id):
        raise ProfileError('ZIP profile.json contains a conflicting database table profile section.')
    table_section = indexed.get(section_id)
    if not table_section or table_section.get('status') not in ('Estimated', 'Exact', 'Collected'):
        raise ProfileError(f'ZIP {section_id} was not collected successfully.')
    try:
        profile = parser(members[csv_path].decode('utf-8-sig'), name, schema_version)
    except UnicodeError as exc:
        raise ProfileError(f'ZIP {csv_path} must be UTF-8.') from exc
    # The package repeats its measurements in JSON and CSV. Reject ambiguity rather than silently
    # choosing one source. Unavailable counts are normalized identically by the existing CSV parser.
    stream = io.StringIO(newline='')
    writer = csv.writer(stream)
    writer.writerow(columns)
    for row in table_section['rows']:
        if not isinstance(row, dict) or not isinstance(row.get('fields'), dict):
            raise ProfileError(f'ZIP {section_id} contains an invalid table row.')
        fields = row['fields']
        writer.writerow([row.get('status', ''), row.get('reason', ''), str(document['isSample']).lower(),
                         *[fields.get(key, '') for key in columns[3:]]])
    repeated = parser(stream.getvalue(), name, schema_version)
    order = lambda p: sorted(p['tables'], key=lambda t: (t['schema'], t['name']))
    if canonical(order(profile)) != canonical(order(repeated)):
        raise ProfileError(f'ZIP table measurements disagree between profile.json and {csv_path}.')
    # Preserve baseline credentials, lookup data and larger baseline tables. Never delete rows to
    # imitate an estimate. Existing generator/Preview still enforce catalog and relationship checks.
    profile['target_mode'] = 'minimum'
    global_table_count = len(profile['tables'])
    global_requested_rows = sum(t['rows'] or 0 for t in profile['tables'])
    distribution = _distribution(members, indexed, document, profile, manifest)
    metrics = {}
    for section_id, allowed in METRICS.items():
        values = []
        for row in indexed.get(section_id, {}).get('rows', []):
            if not isinstance(row, dict) or not isinstance(row.get('fields'), dict):
                raise ProfileError('ZIP contains an invalid metric row.')
            fields = row['fields']
            if fields.get('metric') not in allowed:
                continue
            values.append({'metric': fields['metric'], 'value': None if fields.get('value') is None else _text(fields['value'], 'metric value'),
                           'unit': _text(fields.get('unit', ''), 'metric unit', 30),
                           'status': _text(row.get('status', ''), 'metric status', 40)})
        if values:
            metrics[section_id] = values
    warnings = [
        'Row counts are targets; missing measurements retain baseline rows. Larger baseline tables are retained.',
        'The selected sampling model can protect or exclude measured tables. Preview reports actual targets and exclusions; the imported row total is not the final generated total.',
        'Index sizes and scan counters do not define indexes or value distributions. Baseline indexes are retained.',
        'Server, database tuning and repository statistics are reference information; host settings and repository files are not recreated.',
        'Client access uses baseline users, roles and application configuration. Validate and Activate must pass; client login and feature smoke tests remain required.',
    ]
    if is_h2:
        warnings.extend([
            'H2 row targets are applied to the selected PostgreSQL baseline; this does not create an H2 database or migrate H2 row contents.',
            'Uppercase H2 schema/table names are mapped to lowercase PostgreSQL names; mixed-case names are preserved and checked by Preview.',
            'H2 does not supply PostgreSQL table/index sizes, dead tuples or index scans in this export; these measurements remain unavailable, not zero.',
        ])
    if distribution:
        warnings.extend([
            'Scoped counts replace global volume targets. Choose existing destination projects/branches in Preview; tables outside the scoped measurements retain baseline rows.',
            'Scoped counts are minimum totals for each destination, not extra inserts. Larger baseline scopes are retained; customer IDs and names are not copied into baseline projects.',
            'Collector mapping version is provenance, not the target ConTrack schema. Actual columns and relationships are checked against the selected baseline.',
        ])
        if distribution['status'] not in ('Collected', 'Exact'):
            warnings.append('Collector marks the scope section ' + distribution['status'] + '/' + distribution['reason']
                            + '; all supplied detail rows were checked as exact collected measurements. Missing contexts are not inferred.')
        if distribution.get('scope_mode') == 'all_projects_branches':
            warnings.append('Collector scope_mode says all_projects_branches; only contexts explicitly present in the detail CSV are used. This does not prove that every customer project/branch was exported.')
    if schema_version not in BUILTIN_MODELS:
        warnings.append('No bundled ConTrack relationship model for this schema version; generation uses actual database constraints and baseline seed rows.')
    if manifest.get('reviewedByOperator') is not True:
        warnings.append('The export does not record an operator review acknowledgement.')
    return profile, {
        'format': 'contrack-production-profile', 'format_version': '1.0',
        'source_database': 'H2' if is_h2 else 'PostgreSQL',
        'sha256': hashlib.sha256(content).hexdigest(), 'name': name,
        'created_utc': _text(document.get('createdUtc', ''), 'createdUtc', 60),
        'is_sample': document['isSample'], 'reviewed_by_operator': manifest.get('reviewedByOperator') is True,
        'table_count': len(profile['tables']),
        'measured_table_count': sum(t['rows'] is not None for t in profile['tables']),
        'unavailable_table_count': sum(t['rows'] is None for t in profile['tables']),
        'requested_rows': sum(t['rows'] or 0 for t in profile['tables']),
        'metrics': metrics, 'warnings': warnings,
        **({'distribution': distribution, 'global_table_count': global_table_count,
            'global_requested_rows': global_requested_rows} if distribution else {}),
    }
