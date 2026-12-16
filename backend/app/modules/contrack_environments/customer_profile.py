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
import stat
import zipfile
import zlib
from pathlib import PurePosixPath

from .sample_profile import CSV_COLUMNS, ProfileError, canonical, csv_profile
from .source_model import BUILTIN_MODELS

MAX_ZIP_BYTES = 5_000_000
MAX_EXPANDED_BYTES = 10_000_000
MAX_ENTRY_BYTES = 2_000_000
MAX_ENTRIES = 100

METRICS = {
    'database_environment': ('postgresql_version', 'encoding', 'collation', 'ctype', 'timezone', 'database_size'),
    'database_configuration': ('autovacuum', 'autovacuum_analyze_threshold', 'autovacuum_max_workers',
                               'checkpoint_timeout', 'effective_cache_size', 'max_connections'),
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


def collection_profile(content, name, schema_version):
    members = _read_members(content)
    required = ('manifest.json', 'profile.json', 'database/table_profile.csv')
    if any(path not in members for path in required):
        raise ProfileError('Customer ZIP requires manifest.json, profile.json and database/table_profile.csv at its root.')
    manifest, document = (_json(members[path], path) for path in required[:2])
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
    table_section = indexed.get('table_profile')
    if not table_section or table_section.get('status') not in ('Estimated', 'Exact', 'Collected'):
        raise ProfileError('ZIP table_profile was not collected successfully.')
    try:
        profile = csv_profile(members[required[2]].decode('utf-8-sig'), name, schema_version)
    except UnicodeError as exc:
        raise ProfileError('ZIP database/table_profile.csv must be UTF-8.') from exc
    # The package repeats its measurements in JSON and CSV. Reject ambiguity rather than silently
    # choosing one source. Unavailable counts are normalized identically by the existing CSV parser.
    stream = io.StringIO(newline='')
    writer = csv.writer(stream)
    writer.writerow(CSV_COLUMNS)
    for row in table_section['rows']:
        if not isinstance(row, dict) or not isinstance(row.get('fields'), dict):
            raise ProfileError('ZIP table_profile contains an invalid table row.')
        fields = row['fields']
        writer.writerow([row.get('status', ''), row.get('reason', ''), str(document['isSample']).lower(),
                         *[fields.get(key, '') for key in CSV_COLUMNS[3:]]])
    repeated = csv_profile(stream.getvalue(), name, schema_version)
    order = lambda p: sorted(p['tables'], key=lambda t: (t['schema'], t['name']))
    if canonical(order(profile)) != canonical(order(repeated)):
        raise ProfileError('ZIP table measurements disagree between profile.json and database/table_profile.csv.')
    # Preserve baseline credentials, lookup data and larger baseline tables. Never delete rows to
    # imitate an estimate. Existing generator/Preview still enforce catalog and relationship checks.
    profile['target_mode'] = 'minimum'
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
        'Server, PostgreSQL tuning and repository statistics are reference information; host settings and repository files are not recreated.',
        'Client access uses baseline users, roles and application configuration. Validate and Activate must pass; client login and feature smoke tests remain required.',
    ]
    if schema_version not in BUILTIN_MODELS:
        warnings.append('No bundled ConTrack relationship model for this schema version; generation uses actual database constraints and baseline seed rows.')
    if manifest.get('reviewedByOperator') is not True:
        warnings.append('The export does not record an operator review acknowledgement.')
    return profile, {
        'format': 'contrack-production-profile', 'format_version': '1.0',
        'sha256': hashlib.sha256(content).hexdigest(), 'name': name,
        'created_utc': _text(document.get('createdUtc', ''), 'createdUtc', 60),
        'is_sample': document['isSample'], 'reviewed_by_operator': manifest.get('reviewedByOperator') is True,
        'table_count': len(profile['tables']),
        'measured_table_count': sum(t['rows'] is not None for t in profile['tables']),
        'unavailable_table_count': sum(t['rows'] is None for t in profile['tables']),
        'requested_rows': sum(t['rows'] or 0 for t in profile['tables']),
        'metrics': metrics, 'warnings': warnings,
    }
