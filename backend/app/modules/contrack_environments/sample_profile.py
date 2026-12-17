"""Versioned, declarative sample profiles. Shared with the stdlib-only host runner."""
from __future__ import annotations

import hashlib
import csv
import io
import json
import math
import re
from datetime import datetime

SAMPLE_PROTOCOL = 6

if __package__:
    from .source_model import BUILTIN_MODELS, automatic_rules, effective_metadata, hint_for, validate_model
else:
    from source_model import BUILTIN_MODELS, automatic_rules, effective_metadata, hint_for, validate_model


class ProfileError(ValueError):
    pass


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]{0,62}", value):
        raise ProfileError("Use PostgreSQL identifiers containing letters, digits, underscore or $. Maximum 63 characters.")
    return value


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def fingerprint(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def fields(value, allowed, required=()):
    if not isinstance(value, dict) or set(value) - set(allowed) or set(required) - set(value):
        raise ProfileError("Profile contains missing or unsupported fields.")


CSV_COLUMNS = ('status', 'reason', 'is_sample', 'schema', 'table', 'estimated_rows',
               'table_bytes', 'index_bytes', 'dead_tuples', 'index_scans')
STAT_COUNTERS = ('table_bytes', 'index_bytes', 'dead_tuples', 'index_scans')


def validate_statistics(value):
    keys = ('status', 'reason', 'is_sample', *STAT_COUNTERS)
    fields(value, keys, keys)
    if value['status'] not in ('Estimated', 'Exact', 'Unavailable'):
        raise ProfileError('status must be Estimated, Exact or Unavailable.')
    if type(value['is_sample']) is not bool:
        raise ProfileError('is_sample must be TRUE or FALSE.')
    if value['reason'] is not None and (not isinstance(value['reason'], str) or len(value['reason']) > 500 or
                                      any(ord(c) < 32 for c in value['reason'])):
        raise ProfileError('reason must be empty or text of at most 500 characters without control characters.')
    if any(value[k] is not None and (type(value[k]) is not int or not 0 <= value[k] <= 9_223_372_036_854_775_807) for k in STAT_COUNTERS):
        raise ProfileError('Statistics counters must be nonnegative 64-bit integers or null when not measured.')
    return dict(value)


def csv_profile(content, name, schema_version):
    """Convert customer measurements to a declarative profile, never executable SQL."""
    if not isinstance(content, str) or len(content.encode('utf-8')) > 1_000_000:
        raise ProfileError('CSV must be UTF-8 text of at most 1 MB.')
    reader = csv.reader(io.StringIO(content.removeprefix('\ufeff'), newline=''), strict=True)
    tables = []
    try:
        headers = [h.strip() for h in next(reader, [])]
        if len(headers) != len(CSV_COLUMNS) or set(headers) != set(CSV_COLUMNS):
            raise ProfileError('CSV headers must be: ' + ','.join(CSV_COLUMNS))
        for values in reader:
            if not values:
                continue
            try:
                if len(values) != len(headers):
                    raise ProfileError('Expected exactly 10 columns; quote values containing commas.')
                row = dict(zip(headers, (v.strip() for v in values)))
                status = {'estimated': 'Estimated', 'exact': 'Exact', 'unavailable': 'Unavailable'}.get(row['status'].lower(), row['status'])
                counters = {}
                for key in ('estimated_rows', *STAT_COUNTERS):
                    if key == 'estimated_rows' and status == 'Unavailable' and row[key].lower() in ('', 'none', 'null', 'n/a'):
                        counters[key] = None
                        continue
                    if not re.fullmatch(r'[0-9]{1,19}', row[key]):
                        raise ProfileError(key + ' must be a nonnegative integer, without separators or decimals.')
                    counters[key] = int(row[key])
                if row['is_sample'].lower() not in ('true', 'false'):
                    raise ProfileError('is_sample must be TRUE or FALSE.')
                statistics = validate_statistics({
                    'status': status,
                    'reason': None if row['reason'].lower() in ('', 'none', 'null') else row['reason'],
                    'is_sample': row['is_sample'].lower() == 'true',
                    **{k: counters[k] for k in STAT_COUNTERS},
                })
                # Validate every row here to attach its line number to errors. The final validation checks duplicates.
                table = {'schema': row['schema'], 'name': row['table'],
                         'rows': None if status == 'Unavailable' else counters['estimated_rows'],
                         'protected': status == 'Unavailable',
                         'statistics': statistics}
                validate_profile({'format_version': 1, 'name': name, 'schema_version': schema_version, 'tables': [table]})
                if any(t['schema'] == table['schema'] and t['name'] == table['name'] for t in tables):
                    raise ProfileError('Duplicate schema/table measurement.')
                tables.append(table)
                if len(tables) > 500:
                    raise ProfileError('Supply between 1 and 500 tables.')
            except ProfileError as exc:
                raise ProfileError(f'CSV row {reader.line_num}: {exc}') from exc
    except csv.Error as exc:
        raise ProfileError(f'CSV row {reader.line_num}: malformed CSV quoting.') from exc
    return validate_profile({'format_version': 1, 'name': name, 'schema_version': schema_version, 'tables': tables})


def validate_profile(value):
    fields(value, ("format_version", "name", "schema_version", "tables", "source_model", "target_mode", "distribution"), ("format_version", "name", "schema_version", "tables"))
    if type(value["format_version"]) is not int or value["format_version"] != 1:
        raise ProfileError("format_version must be 1.")
    for name in ("name", "schema_version"):
        if not isinstance(value[name], str) or not value[name].strip() or len(value[name]) > 100 or any(ord(c) < 32 for c in value[name]):
            raise ProfileError("Profile name and schema_version must be nonempty text, at most 100 characters.")
    if not isinstance(value["tables"], list) or not 1 <= len(value["tables"]) <= 500:
        raise ProfileError("Supply between 1 and 500 tables.")
    seen, index_names = set(), set()
    result = {"format_version": 1, "name": value["name"], "schema_version": value["schema_version"], "tables": []}
    if 'target_mode' in value:
        if value['target_mode'] not in ('total', 'minimum'):
            raise ProfileError('target_mode must be total or minimum.')
        result['target_mode'] = value['target_mode']
    if 'source_model' in value:
        try:
            result['source_model'] = validate_model(value['source_model'])
        except (ValueError, TypeError, KeyError) as exc:
            raise ProfileError('Invalid source model: ' + str(exc)) from exc
        if result['source_model']['schema_version'] != value['schema_version']:
            raise ProfileError('Source model version must match the active schema version.')
    for table in value["tables"]:
        fields(table, ("schema", "name", "rows", "protected", "columns", "indexes", "index_count", "statistics"), ("schema", "name", "rows"))
        schema, name = identifier(table["schema"]), identifier(table["name"])
        if schema.startswith("pg_") or schema == "information_schema" or (schema, name) in seen:
            raise ProfileError("Duplicate or system tables are not allowed.")
        seen.add((schema, name))
        statistics = validate_statistics(table['statistics']) if 'statistics' in table else None
        unavailable = statistics is not None and statistics['status'] == 'Unavailable'
        if unavailable and (table['rows'] is not None or table.get('protected') is not True):
            raise ProfileError('Unavailable measurements require rows: null and protected: true to retain baseline data.')
        if not unavailable and (type(table["rows"]) is not int or not 0 <= table["rows"] <= 1_000_000_000):
            raise ProfileError("rows must be an integer between 0 and 1000000000.")
        if type(table.get("protected", False)) is not bool:
            raise ProfileError("protected must be a boolean.")
        columns = table.get("columns", {})
        if not isinstance(columns, dict) or len(columns) > 300:
            raise ProfileError("columns must be a dictionary of generation rules.")
        clean_columns = {}
        for column, rule in columns.items():
            identifier(column)
            fields(rule, ("kind", "value", "values", "prefix", "suffix", "start"), ("kind",))
            kind = rule["kind"]
            expected = {"constant": {"kind", "value"}, "choice": {"kind", "values"},
                        "sequence": {"kind", "start"}, "text": {"kind", "prefix", "suffix"},
                        "uuid": {"kind"}}.get(kind)
            if expected is None or set(rule) - expected:
                raise ProfileError("Supported rules: constant, choice, sequence, text and uuid.")
            if kind == "constant" and ("value" not in rule or isinstance(rule["value"], (list, dict))):
                raise ProfileError("constant requires a scalar value.")
            if kind == "choice" and (not isinstance(rule.get("values"), list) or not 1 <= len(rule["values"]) <= 1000 or
                                     any(isinstance(v, (list, dict)) for v in rule["values"])):
                raise ProfileError("choice requires 1–1000 scalar values.")
            if kind == "sequence" and (type(rule.get("start")) is not int or abs(rule["start"]) > 9_000_000_000_000_000):
                raise ProfileError("sequence requires an integer start.")
            if kind == "text" and any(not isinstance(rule.get(k, ""), str) or len(rule.get(k, "")) > 1000 for k in ("prefix", "suffix")):
                raise ProfileError("text prefix/suffix must be strings of at most 1000 characters.")
            if len(canonical(rule)) > 32_000 or any(isinstance(v, float) and not math.isfinite(v) for v in rule.values()):
                raise ProfileError("Invalid rule value.")
            clean_columns[column] = rule
            if name == 'file' and column == 'created_at':
                values = [rule.get('value')] if kind == 'constant' else rule.get('values', []) if kind == 'choice' else []
                try:
                    if not values:
                        raise ValueError()
                    for value in values:
                        if not isinstance(value, str) or not re.fullmatch(
                                r'\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})?)?', value):
                            raise ValueError()
                        datetime.fromisoformat(value.replace('Z', '+00:00'))
                except ValueError as exc:
                    raise ProfileError('file.created_at requires a non-null ISO date/timestamp constant or choice; source timestamps take priority.') from exc
        indexes = table.get("indexes", [])
        if not isinstance(indexes, list) or len(indexes) > 100:
            raise ProfileError("indexes must contain at most 100 definitions.")
        clean_indexes = []
        for index in indexes:
            fields(index, ("name", "columns", "unique", "method"), ("name", "columns"))
            identifier(index["name"])
            if (schema, index['name']) in index_names:
                raise ProfileError('Index names must be unique within a schema.')
            index_names.add((schema, index['name']))
            if not isinstance(index["columns"], list) or not 1 <= len(index["columns"]) <= 32:
                raise ProfileError("Indexes need 1–32 columns.")
            for col in index["columns"]:
                identifier(col)
            if len(set(index["columns"])) != len(index["columns"]) or type(index.get("unique", False)) is not bool or index.get("method", "btree") != "btree":
                raise ProfileError("Version 1 supports btree indexes with distinct column names.")
            clean_indexes.append({"name": index["name"], "columns": index["columns"], "unique": index.get("unique", False), "method": "btree"})
        if "index_count" in table and (type(table["index_count"]) is not int or not 0 <= table["index_count"] <= 1000):
            raise ProfileError("index_count must be between 0 and 1000.")
        result["tables"].append({"schema": schema, "name": name, "rows": table["rows"],
                                 "protected": table.get("protected", False), "columns": clean_columns,
                                 "indexes": clean_indexes, **({"index_count": table["index_count"]} if "index_count" in table else {}),
                                 **({'statistics': statistics} if statistics is not None else {})})
    if 'distribution' in value:
        result['distribution'] = validate_distribution(value['distribution'], seen)
        measured = {}
        for row in result['distribution']['measurements']:
            key = (row['schema'], row['name'])
            measured[key] = measured.get(key, 0) + row['rows']
        if any(measured.get((t['schema'], t['name'])) != t['rows'] for t in result['tables']):
            raise ProfileError('Scoped table totals must equal their detailed measurement totals.')
    return result


def scope_text(value):
    if not isinstance(value, str) or not value or len(value) > 200 or any(ord(c) < 32 for c in value):
        raise ProfileError('Project/branch identifiers must contain 1 to 200 printable characters.')
    return value


def validate_distribution(value, tables):
    fields(value, ('version', 'measurements', 'mappings'), ('version', 'measurements', 'mappings'))
    if type(value['version']) is not int or value['version'] != 1:
        raise ProfileError('Distribution version must be 1.')
    rows, mappings, seen, contexts, scopes = [], [], set(), set(), {}
    if not isinstance(value['measurements'], list) or not 1 <= len(value['measurements']) <= 1000:
        raise ProfileError('Supply 1 to 1000 scoped measurements.')
    for row in value['measurements']:
        fields(row, ('schema', 'name', 'scope', 'project', 'branch', 'rows'), ('schema', 'name', 'scope', 'project', 'branch', 'rows'))
        key = (identifier(row['schema']), identifier(row['name']))
        project, branch = scope_text(row['project']), row['branch']
        if row['scope'] not in ('project', 'branch') or (row['scope'] == 'project' and branch != ''):
            raise ProfileError('Scoped measurements require project or branch scope with consistent identifiers.')
        if row['scope'] == 'branch':
            scope_text(branch)
        if key not in tables or type(row['rows']) is not int or not 0 <= row['rows'] <= 1_000_000_000:
            raise ProfileError('Invalid scoped table or row count.')
        identity = (*key, project, branch)
        scope_set = scopes.setdefault((*key, project), set())
        scope_set.add(row['scope'])
        if identity in seen or len(scope_set) != 1:
            raise ProfileError('Duplicate or overlapping project/branch table measurements.')
        seen.add(identity); contexts.add((project, branch)); rows.append(dict(row))
    if len(contexts) > 20 or not isinstance(value['mappings'], list) or len(value['mappings']) > 20:
        raise ProfileError('At most 20 project/branch contexts are supported per sample recipe.')
    sources, destinations, projects = set(), set(), {}
    for mapping in value['mappings']:
        fields(mapping, ('project', 'branch', 'target_project', 'target_branch'), ('project', 'branch', 'target_project', 'target_branch'))
        src = (scope_text(mapping['project']), mapping['branch'])
        dst = (scope_text(mapping['target_project']), mapping['target_branch'])
        if src not in contexts or (bool(src[1]) != bool(dst[1])) or (not src[1] and dst[1] != ''):
            raise ProfileError('Each mapping must match an imported context and its scope.')
        if src[1]:
            scope_text(src[1]); scope_text(dst[1])
        if src in sources or dst in destinations or projects.get(src[0], dst[0]) != dst[0]:
            raise ProfileError('Map each source context once to a distinct target; branches of one project must share a target project.')
        sources.add(src); destinations.add(dst); projects[src[0]] = dst[0]; mappings.append(dict(mapping))
    mapped = {(m['project'], m['branch']): m for m in mappings}
    destination_scopes = {}
    for row in rows:
        mapping = mapped.get((row['project'], row['branch']))
        if mapping:
            key = (row['schema'], row['name'], mapping['target_project'])
            branches = destination_scopes.setdefault(key, set())
            branches.add(mapping['target_branch'])
            if '' in branches and len(branches) > 1:
                raise ProfileError('Destination project totals must not overlap destination branch totals for the same table.')
    return {'version': 1, 'measurements': rows, 'mappings': mappings}


def table_key(table):
    return table["schema"] + "." + table["name"]


def qi(value):
    return '"' + str(value).replace('"', '""') + '"'


def relation(table):
    return qi(table["schema"]) + "." + qi(table["name"])


def literal(value):
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ProfileError("Non-finite numbers are not allowed.")
        return str(value)
    # E strings explicitly escape backslashes, independent of standard_conforming_strings.
    return "E'" + str(value).replace("\\", "\\\\").replace("'", "''").replace("\0", "") + "'"


KEY_TYPES = {'int2', 'int4', 'int8', 'uuid', 'text', 'varchar', 'bpchar', 'timestamp', 'timestamptz', 'date'}
TEMPORAL_TYPES = {'timestamp', 'timestamptz', 'date'}


def unique_groups(table, entry):
    groups = [table['pk'], *table['unique'], *table.get('source_model_unique_groups', []), *table.get('source_model_allocation_groups', []),
              *(i['columns'] for i in [*table['indexes'], *entry['indexes']] if i.get('unique'))]
    return [list(g) for g in dict.fromkeys(tuple(g) for g in groups if g and all(isinstance(c, str) for c in g))]


def generation_spec(table, entry):
    """Vary a key component, preserving the remaining composite/tenant context."""
    columns = {c['name']: c for c in table['columns']}
    groups = [g for g in unique_groups(table, entry) if all(c in columns for c in g)]
    existing_unique = [*table['unique'], *(i['columns'] for i in table['indexes'] if i.get('unique') and i.get('simple', True))]
    key = table['pk'] or table.get('source_model_key') or next((g for g in existing_unique if g and all(c in columns and not columns[c]['nullable'] for c in g)), [])
    foreign = {c for fk in table.get('generation_fks', table['fks']) for c in fk['columns']} | set(table.get('source_model_value_pools', {}))
    generated = (set(entry['columns']) | {c['name'] for c in table['columns']
                 if c.get('identity') or (c.get('default') or '').startswith('nextval(')}) - foreign
    problems = []
    scope_columns = {'project_id', 'tenant_id', 'organization_id'} if len(key) > 1 else set()
    own_keys = {table['name'] + suffix for suffix in ('_uuid', '_id', '_seq_no')}
    for group in groups:
        if set(group) & generated:
            continue
        choices = [c for c in reversed(group) if c not in foreign and c not in scope_columns and not columns[c].get('generated') and columns[c]['type'] in KEY_TYPES]
        choices.sort(key=lambda c: (c in own_keys, c.endswith('revision'), c != 'branch_uuid'), reverse=True)
        if choices:
            generated.add(choices[0])
    finite_keys = [g for g in groups if set(g).issubset(foreign)]
    combinations = bool(key) and (set(key).issubset(foreign) or bool((table.get('source_model_unique_groups') or table.get('source_model_allocation_groups')) and finite_keys))
    allocation_key = min(finite_keys, key=len) if combinations and finite_keys else key
    strategy = ('combinations' if combinations else
                'seed' if table['count'] and (len(key) > 1 or table.get('source_model_active')) else
                'joined_fk' if foreign and table.get('source_model_active') else 'independent_fk')
    if not key:
        problems.append('no primary key or non-null unique key is available; supply a baseline with its real constraints.')
    elif not combinations and not set(key) & generated:
        problems.append('key has no supported component outside foreign keys; supply an explicit generation rule or dedicated generator.')
    for group in groups:
        if not set(group) & generated and not (combinations and set(allocation_key).issubset(group)):
            problems.append('unique combination ' + ', '.join(group) + ' cannot be varied safely; a dedicated generator is required.')
    if any(i.get('unique') and not i.get('simple', True) for i in table['indexes']):
        problems.append('expression/partial unique indexes require a dedicated generator.')
    return {'strategy': strategy, 'key': key, 'allocation_key': allocation_key,
            'generated_columns': sorted(generated), 'problems': problems}


def make_scoped_plan(profile, metadata, scale, seed, max_rows, scope_data):
    metadata = json.loads(canonical(metadata))
    for table in metadata:
        table['sample_scope_policy'] = True
    distribution = profile['distribution']
    context_keys = sorted({(r['project'], r['branch']) for r in distribution['measurements']})
    mappings = {(m['project'], m['branch']): m for m in distribution['mappings']}
    data = scope_data or {'contexts': [], 'counts': {}, 'issues': []}
    scoped_entries, issues, warnings, relationship_limits = {}, list(data.get('issues', [])), [], []
    diagnostics = {'source_contexts': [{'project': p, 'branch': b} for p, b in context_keys],
                   'available_contexts': data['contexts'], 'mappings': distribution['mappings']}
    plain = {k: v for k, v in profile.items() if k != 'distribution'}
    for project, branch in context_keys:
        mapping = mappings.get((project, branch))
        if mapping is None:
            issues.append('Choose an existing destination for source project ' + project + (' / branch ' + branch if branch else '') + '.')
            continue
        where = {'project_id': mapping['target_project']}
        if branch:
            where['branch_uuid'] = mapping['target_branch']
        context_id = fingerprint(where)
        counts = data.get('counts', {}).get(context_id)
        if counts is None:
            issues.append('Mapped destination no longer exists; choose an existing project/branch and run Preview again.')
            continue
        scoped_metadata = json.loads(canonical(metadata))
        for table in scoped_metadata:
            key = table_key(table)
            table['count'] = counts.get(key, table['count'])
            table['orphan_project_rows'] = 0
            table.pop('retained_file_path_seed_rows', None)
            if 'file_path_seed_rows' in table:
                table['file_path_seed_rows'] = min(table['file_path_seed_rows'], table['count'])
            if table['name'] == 'tree':
                table['tree_allocated_products'] = data.get('tree_allocations', {}).get(context_id, {}).get(key, table['count'])
        measurements = [r for r in distribution['measurements'] if (r['project'], r['branch']) == (project, branch)]
        row_targets = {table_key(r): r['rows'] for r in measurements}
        subprofile = {**plain, 'tables': [{**t, 'rows': row_targets[table_key(t)]}
                                        for t in plain['tables'] if table_key(t) in row_targets]}
        subplan = make_plan(subprofile, scoped_metadata, scale, seed, max_rows)
        submodeled, _subissues, _subnotes = effective_metadata(subprofile, scoped_metadata, scale)
        subcatalog = {table_key(t): t for t in submodeled}
        label = 'Destination ' + mapping['target_project'] + (' / ' + mapping['target_branch'] if branch else '')
        issues.extend(label + ': ' + issue for issue in subplan['issues'])
        warnings.extend(label + ': ' + warning for warning in subplan['warnings'])
        relationship_limits.extend({**limit, 'where': where}
                                   for limit in subplan['diagnostics'].get('relationship_limits', []))
        for entry in subplan['tables']:
            policy = subcatalog[table_key(entry)]
            scoped_entries.setdefault(table_key(entry), []).append({**entry, 'where': where,
                'source_project': project, 'source_branch': branch,
                'sampling_policy': {'generation_fks': policy.get('generation_fks', policy['fks']),
                                    'source_model_null_columns': policy.get('source_model_null_columns', [])}})
    modeled, _issues, _notes = effective_metadata(plain, metadata, scale)
    catalog = {table_key(t): t for t in modeled}
    main_tables = []
    for entry in plain['tables']:
        table = catalog.get(table_key(entry), {})
        count = table.get('count', 0)
        if table.get('source_model_orphan_cleanup') and not table.get('source_model_cleanup_blocked'):
            count -= table.get('orphan_project_rows', 0)
        target = count + sum(t['additional'] for t in scoped_entries.get(table_key(entry), []))
        # Main plan handles total bounds, DDL policy and ordering. Scoped subplans own the volume rules.
        main_tables.append({**entry, 'rows': target, 'statistics': {'status': 'Exact', 'reason': 'scope_recipe',
            'is_sample': True, **{k: None for k in STAT_COUNTERS}}})
    # Main volume is already scaled by the subplans; do not scale it twice.
    plan = make_plan({**plain, 'tables': main_tables}, metadata, 100, seed, max_rows)
    originals = {table_key(t): t for t in profile['tables']}
    for entry in plan['tables']:
        original = originals[table_key(entry)]
        entry['rows'] = original['rows']
        entry.pop('statistics', None)
        entry['scope_targets'] = scoped_entries.get(table_key(entry), [])
        # An unresolved mapping must never fall back to unconstrained table generation.
        if entry['additional'] != sum(t['additional'] for t in entry['scope_targets']):
            issues.append(table_key(entry) + ': scoped counts changed; run a new Preview.')
    plan['profile'], plan['scale'] = profile, scale
    plan['diagnostics']['scope_distribution'] = diagnostics
    plan['diagnostics']['relationship_limits'] = [*relationship_limits, *plan['diagnostics'].get('relationship_limits', [])]
    for need in plan['diagnostics']['required_seed_tables']:
        need['can_set_target'] = False
    plan['issues'] = list(dict.fromkeys([*issues, *plan['issues']]))
    plan['warnings'] = list(dict.fromkeys([*warnings, *plan['warnings'],
        'Only mapped scopes receive new rows. Per-scope targets are minimum totals; larger existing scopes and other baseline scopes are retained.',
        'Required parent/configuration records must exist in the destination scope. Statistics cannot recreate business configuration or repository files.']))
    return plan


def make_plan(profile, metadata, scale, seed, max_rows=50_000_000, scope_data=None):
    profile = validate_profile(profile)
    if type(scale) not in (int, float) or not math.isfinite(scale) or not 0 < scale <= 1000 or type(seed) is not int or not 0 <= seed <= 2_147_483_647:
        raise ProfileError("Scale must be > 0 and <= 1000 percent; seed must be a nonnegative 32-bit integer.")
    if 'distribution' in profile:
        return make_scoped_plan(profile, metadata, scale, seed, max_rows, scope_data)
    physical_foreign_keys = sum(len(t['fks']) for t in metadata)
    metadata, model_issues, model_notes = effective_metadata(profile, metadata, scale)
    for table in metadata:
        excluded = table.get('orphan_project_rows', 0)
        if table.get('source_model_orphan_cleanup') and excluded:
            if type(excluded) is not int or not 0 <= excluded <= table['count']:
                model_issues.append(table_key(table) + ': baseline row counts changed during inspection; run Preview again.')
            elif table.get('source_model_cleanup_blocked'):
                model_issues.append(table_key(table) + ': orphan cleanup requires supported project-scoped dependencies and an ordinary table without partitions, user triggers or RLS; reconcile the baseline before building.')
            else:
                table['source_existing'] = table['count']
                table['baseline_excluded'] = excluded
                table['count'] -= excluded
                if 'retained_file_path_seed_rows' in table:
                    table['file_path_seed_rows'] = table['retained_file_path_seed_rows']
                model_notes.append(table_key(table) + ': exclude ' + str(excluded) + ' baseline rows with missing projects from the sample clone. Source rows and source.dump are retained; generate valid replacement rows to reach the target.')
    if any(t.get('baseline_excluded') for t in metadata):
        metadata, retained_issues, retained_notes = effective_metadata(profile, metadata, scale)
        model_issues.extend(retained_issues)
        model_notes.extend(retained_notes)
    catalog = {table_key(t): t for t in metadata}
    index_owners = {(t['schema'], i['name']): table_key(t) for t in metadata for i in t['indexes']}
    issues, warnings, tables, skipped = list(model_issues), list(model_notes), [], []
    diagnostics = {'schema_version': profile['schema_version'],
                   'source_model_id': profile.get('source_model', {}).get('id'),
                   'physical_foreign_keys': physical_foreign_keys,
                   'sampling_references': sum(bool(fk.get('sample_evidence')) for t in metadata for fk in t['fks']),
                   'missing_tables': [], 'unseeded_tables': [], 'required_seed_tables': [], 'relationship_limits': []}
    input_tables = {table_key(t): t for t in profile['tables']}

    def parent_target(key):
        parent = catalog.get(key)
        if not parent:
            return 0
        entry = input_tables.get(key)
        hint = hint_for(profile.get('source_model'), parent['name'])
        if not entry or entry['protected'] or (profile.get('source_model') and (not hint or not hint['generate'])):
            return parent['count']
        requested = int(math.floor(entry['rows'] * scale / 100 + 0.5))
        return max(parent['count'], requested) if (profile.get('target_mode') == 'minimum'
            or entry.get('statistics', {}).get('status') == 'Estimated') else requested
    if any(t.get('statistics', {}).get('status') == 'Estimated' for t in profile['tables']):
        warnings.append('Customer row counts marked Estimated are approximate measurements, used as total generation targets after scaling.')
    if any('statistics' in t for t in profile['tables']):
        warnings.append('is_sample is source metadata, not protection or a table filter. Table/index bytes, dead tuples and index scans are observational; existing indexes are retained. Supply index definitions separately to add indexes.')
    for entry in profile["tables"]:
        key = table_key(entry)
        model_hint = hint_for(profile.get('source_model'), entry['name'])
        policy_protected = bool(profile.get('source_model') and (not model_hint or not model_hint['generate']))
        if policy_protected:
            scope = model_hint['scope'] if model_hint else 'outside_current_model'
            warnings.append(key + ': source-model policy retains baseline rows for ' + scope + '; requested volume is not applied.')
            if entry['columns'] or entry['indexes']:
                issues.append(key + ': source-model policy protects this table; remove generation/index rules or use a separately reviewed profile.')
        if entry.get('statistics', {}).get('status') == 'Unavailable':
            warnings.append(key + ': customer row count is unavailable; keep baseline rows unchanged and do not generate additional rows for this table.')
        if key not in catalog:
            if policy_protected:
                skipped.append({'schema': entry['schema'], 'name': entry['name'], 'reason': 'Excluded by source-model policy; no table will be created.'})
                continue
            if entry.get('statistics', {}).get('status') == 'Unavailable' and not entry['columns'] and not entry['indexes']:
                skipped.append({'schema': entry['schema'], 'name': entry['name'], 'reason': 'No customer row count and no table in the active schema.'})
                warnings.append(key + ': metadata-only table is absent from the active schema; skipped, no table or records will be created.')
                continue
            issues.append(key + ": table not found in the active schema.")
            diagnostics['missing_tables'].append(key)
            continue
        table = catalog[key]
        requested = table["count"] if entry["protected"] or policy_protected else int(math.floor(entry["rows"] * scale / 100 + 0.5))
        target = requested
        if requested < table['count'] and (entry.get('statistics', {}).get('status') == 'Estimated' or profile.get('target_mode') == 'minimum'):
            target = table['count']
            warnings.append(key + ': requested estimate/minimum is below the baseline count; retaining all baseline rows instead of deleting data.')
        limit = None
        # Customer statistics can retain more status rows than live traces. Under the approved
        # scoped policy, keep the measured trace volume and generate at most one status per
        # actual/planned trace. Never delete baseline rows or manufacture duplicate status keys.
        if (table.get('sample_scope_policy') and table.get('source_model_active')
                and table['name'] in ('in_process_trace_status', 'inter_process_trace_status')
                and not entry['protected'] and not policy_protected):
            parent_name = table['name'].removesuffix('_status')
            child_key = table.get('source_model_key') or table['pk']
            reference = next((fk for fk in table['fks']
                if fk['schema'] == table['schema'] and fk['table'] == parent_name
                and set(fk['columns']) == set(child_key)
                and set(zip(fk['columns'], fk['references'])) == {(c, c) for c in child_key}
                and (fk.get('sample_evidence') == 'trace_status_policy' or not fk.get('sample_evidence'))), None)
            if reference:
                parent = table['schema'] + '.' + parent_name
                capacity = parent_target(parent)
                limited = max(table['count'], min(target, capacity))
                if target > capacity:
                    limit = {'table': key, 'parent': parent, 'parent_target': capacity,
                        'requested_target': target, 'target': limited, 'not_generated_rows': target - limited,
                        'reason': 'one_status_per_trace', 'baseline_retained': table['count'] > capacity}
                    diagnostics['relationship_limits'].append(limit)
                    warnings.append(key + ': requested ' + str(target) + ' status rows; '
                        + parent + ' has ' + str(capacity) + ' planned traces. Scoped target is '
                        + str(limited) + '; ' + str(target - limited)
                        + ' requested rows will not be generated. Original measurements and baseline rows are retained.')
                    target = limited
        additional = max(0, target - table["count"])
        item = {**entry, "protected": entry['protected'] or policy_protected, "existing": table["count"], "requested_target": requested, "target": target, "additional": additional}
        if limit:
            item['relationship_limit'] = limit
        if table.get('source_model_tree_products') and not item['protected']:
            parent = table['schema'] + '.product'
            products = parent_target(parent)
            used = min(table['count'], table.get('tree_allocated_products', table['count']))
            limited = max(table['count'], min(target, table['count'] + max(0, products - used)))
            if limited < target:
                item['relationship_limit'] = {'table': key, 'parent': parent, 'parent_target': products,
                    'requested_target': target, 'target': limited, 'not_generated_rows': target - limited,
                    'reason': 'one_new_tree_per_product', 'baseline_retained': False}
                diagnostics['relationship_limits'].append(item['relationship_limit'])
                warnings.append(key + ': requested ' + str(target) + ' tree rows; target is limited to '
                    + str(limited) + ' to avoid reusing product UUIDs in tree-files. Existing tag versions and original measurements are retained.')
                target = limited
                additional = max(0, target - table['count'])
                item.update(target=target, additional=additional)
        if table.get('baseline_excluded'):
            item.update(source_existing=table['source_existing'], baseline_excluded=table['baseline_excluded'])
        tables.append(item)
        columns = {c["name"]: c for c in table["columns"]}
        if entry['name'] == 'file' and 'created_at' in columns:
            created = columns['created_at']
            if created['type'] not in TEMPORAL_TYPES or created.get('generated'):
                issues.append(key + '.created_at: sampling requires a writable date/timestamp column for client compatibility.')
            else:
                warnings.append(key + '.created_at: preserve valid source timestamps; missing values in mapped destinations are filled only in the sample clone. New rows always receive a client-compatible timestamp.')
        if target < table["count"]:
            issues.append(key + ": target is below existing rows; rebuild from a clean baseline or mark this table protected.")
        if set(entry["columns"]) - set(columns):
            issues.append(key + ": generation rules reference unknown columns.")
        for index in entry["indexes"]:
            if index_owners.get((entry['schema'], index['name']), key) != key:
                issues.append(key + ': index name already belongs to another table in this schema.')
            if set(index["columns"]) - set(columns):
                issues.append(key + ": index references unknown columns.")
            existing = next((i for i in table["indexes"] if i["name"] == index["name"]), None)
            if existing and (not existing.get('simple', True) or any(existing.get(k) != index[k] for k in ("columns", "unique", "method"))):
                issues.append(key + ": an index with that name has a different definition.")
            if index["unique"] and not existing and additional:
                warnings.append(key + ": new unique index will be checked after generation; column rules must produce unique values.")
        if "index_count" in entry and entry["index_count"] != len(table["indexes"]) and not entry["indexes"]:
            warnings.append(key + ": index count is observational; supply definitions to add indexes. Existing indexes are retained.")
        if table.get('source_model_required_paths') and table.get('file_path_seed_rows', table['count']) < table['count']:
            if table.get('source_model_filename_fallback'):
                warnings.append(key + '.repository_path: null/blank baseline paths will receive single-level sample filenames in the cloned DB; source rows and existing paths are retained.')
                item['filename_backfill'] = table['count'] - table['file_path_seed_rows']
            else:
                issues.append(key + '.repository_path: protected baseline contains null/blank file paths; supply valid paths or remove explicit protection to allow sample filenames.')
        if table.get('source_model_filename_fallback'):
            path = columns['repository_path']
            size = re.search(r'\((\d+)\)', path['sql_type'])
            if size and int(size[1]) < 43:
                issues.append(key + '.repository_path: sample filenames require a text column of at least 43 characters.')
        if item.get('filename_backfill'):
            if table.get('kind') != 'r' or table.get('partition') or table.get('rls'):
                issues.append(key + ': filename backfill into partitions, partitioned tables or RLS tables is not supported.')
            if table.get('triggers'):
                issues.append(key + ': filename backfill with user triggers requires a reviewed generator.')
        if not additional:
            continue
        for path in table.get('source_model_required_paths', []):
            rule = entry['columns'].get(path)
            reviewed = (rule and ((rule['kind'] == 'constant' and isinstance(rule.get('value'), str) and rule['value'].strip()) or
                                  (rule['kind'] == 'choice' and all(isinstance(v, str) and v.strip() for v in rule['values']))))
            if rule and not reviewed:
                issues.append(key + '.' + path + ': use a reviewed nonempty constant/choice of real repository file paths; synthetic path rules are not supported.')
            elif not reviewed and not table.get('source_model_filename_fallback') and (not table['count'] or table.get('file_path_seed_rows') == 0):
                issues.append(key + '.' + path + ': register a real sample file in the source ConTrack environment, or supply a reviewed real path rule, before Build. No repository file path will be invented.')
        if table.get("kind") != "r" or table.get("partition") or table.get("rls"):
            issues.append(key + ": generation into partitions, partitioned tables or RLS tables is not supported in version 1.")
        spec = generation_spec(table, entry)
        item['generation'] = spec
        item['auto_columns'] = automatic_rules(table, entry, spec['generated_columns']) if table.get('source_model_active') else {}
        issues.extend(key + ': ' + problem for problem in spec['problems'])
        fk_columns = [c for fk in table.get('generation_fks', table['fks']) for c in fk['columns']] + list(table.get('source_model_value_pools', {}))
        if set(fk_columns) & set(entry['columns']):
            issues.append(key + ': explicit rules on foreign-key columns need a dedicated generator.')
        if spec['strategy'] == 'independent_fk' and len(fk_columns) != len(set(fk_columns)):
            issues.append(key + ': overlapping foreign keys in an empty table need a seed row or dedicated generator.')
        all_unique = unique_groups(table, entry)
        if table.get("triggers"):
            issues.append(key + ": user triggers require a reviewed generator; they may write outside the selected table.")
        missing_columns = []
        for col in table["columns"]:
            if col["name"] in fk_columns or col.get("generated"):
                continue
            unique = col['name'] in spec['generated_columns']
            filename = table.get('source_model_filename_fallback') and col['name'] == 'repository_path'
            if not table["count"] and not col.get("default") and not col.get("nullable") and col["name"] not in entry["columns"] and col['name'] not in item['auto_columns'] and not unique and not filename and col['type'] not in TEMPORAL_TYPES:
                missing_columns.append(col['name'])
                issues.append(key + "." + col["name"] + ": empty table needs a baseline seed row, column rule or schema default; reference/business values are not guessed.")
        if missing_columns:
            diagnostics['unseeded_tables'].append({'table': key, 'columns': missing_columns})
        if spec['strategy'] == 'seed':
            warnings.append(key + ': seed expansion keeps the existing project/reference context; only selected non-FK key/unique components change.')
        if spec['strategy'] == 'combinations':
            warnings.append(key + ': generate unused parent-key combinations with shared FK columns matched; insufficient valid combinations will stop the build.')
        if spec['strategy'] == 'joined_fk':
            warnings.append(key + ': sample parent tuples are joined by shared project/key columns; new identifiers are generated only outside those reference tuples.')
        if item['auto_columns']:
            warnings.append(key + ': synthetic scalar rules supplied for ' + ', '.join(item['auto_columns']) + '; these are sample values, not DB defaults or verified business states.')
        warnings.append(key + ": unspecified non-key values reuse an existing seed row; business compatibility requires an application smoke test.")
    if sum(t["additional"] for t in tables) > max_rows:
        issues.append("Additional row count exceeds the host data_samples.max_rows budget.")
    growing = {table_key(t) for t in tables if t["additional"]}
    targets = {table_key(t): t["target"] for t in tables}
    planned = {table_key(t): t for t in tables}
    required_seeds = {}
    dependencies = {}
    for key in growing:
        dependencies[key] = set()
        entry = next(t for t in tables if table_key(t) == key)
        if entry.get('generation', {}).get('strategy') == 'seed':
            continue  # All FK tuples refer to retained rows, including cyclic/self relationships.
        for fk in catalog[key].get('generation_fks', catalog[key]['fks']):
            parent = fk["schema"] + "." + fk["table"]
            if parent not in catalog or targets.get(parent, catalog.get(parent, {}).get("count", 0)) == 0:
                issues.append(key + ": referenced table " + parent + " has no rows.")
                parent_entry = planned.get(parent, {})
                parent_hint = hint_for(profile.get('source_model'), fk['table'])
                explicitly_protected = parent_entry.get('protected') and parent_entry.get('statistics', {}).get('status') != 'Unavailable'
                bundled = profile.get('source_model', {}).get('id') == BUILTIN_MODELS.get(profile['schema_version'])
                need = required_seeds.setdefault(parent, {'table': parent,
                    'existing': catalog.get(parent, {}).get('count', 0), 'target': targets.get(parent, 0),
                    'measurement_status': parent_entry.get('statistics', {}).get('status'),
                    'can_set_target': bool(bundled and parent in catalog and parent_hint and parent_hint['generate'] and not explicitly_protected),
                    'required_by': []})
                if key not in need['required_by']:
                    need['required_by'].append(key)
            if parent in growing:
                dependencies[key].add(parent)
    order = []
    while dependencies:
        ready = sorted(k for k, parents in dependencies.items() if not parents)
        if not ready:
            issues.append("Growing tables contain cyclic/self foreign keys; a dedicated generator is required.")
            break
        order.extend(ready)
        dependencies = {k: parents - set(ready) for k, parents in dependencies.items() if k not in ready}
    sized = [t for t in tables if t['additional']]
    growth = (sum(round(t['additional'] * catalog[table_key(t)].get('bytes', 0) / max(1, t.get('source_existing', t['existing']))) for t in sized)
              if all(t['existing'] and catalog[table_key(t)].get('bytes', 0) for t in sized) else None)
    diagnostics['required_seed_tables'] = [dict(required_seeds[key], required_by=sorted(required_seeds[key]['required_by'])) for key in sorted(required_seeds)]
    for need in diagnostics['required_seed_tables']:
        parent = catalog.get(need['table'], {})
        scope = parent.get('schema', '') + ('.branch' if {'project_id', 'branch_uuid'}.issubset(parent.get('pk', [])) else '.project')
        contexts = max(1, targets.get(scope, catalog.get(scope, {}).get('count', 0)))
        multiple = 1
        for child_key in need['required_by']:
            child = planned.get(child_key, {})
            if child.get('generation', {}).get('strategy') != 'combinations':
                continue
            child_fks = catalog[child_key].get('generation_fks', catalog[child_key]['fks'])
            covered = {c for fk in child_fks if fk['schema'] + '.' + fk['table'] == need['table'] for c in fk['columns']}
            other_counts = [targets.get(fk['schema'] + '.' + fk['table'], catalog.get(fk['schema'] + '.' + fk['table'], {}).get('count', 0))
                            for fk in child_fks if set(fk['columns']) - covered]
            available = max(other_counts, default=0)
            if available:
                multiple = max(multiple, math.ceil(child['target'] / available))
        need['suggested_rows'] = min(1_000_000_000, contexts * multiple)
    return {"tables": tables, "skipped_tables": skipped, "diagnostics": diagnostics, "order": order, "issues": list(dict.fromkeys(issues)),
            "warnings": list(dict.fromkeys(warnings)), "scale": scale, "seed": seed,
            "estimated_growth_bytes": growth,
            "additional_rows": sum(t["additional"] for t in tables), "profile": profile}
