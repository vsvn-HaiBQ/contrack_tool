"""Source-informed sampling policies. No source SQL/DDL or document instructions are executed."""
from __future__ import annotations

import copy
import csv
import hashlib
import json
from pathlib import Path
import re


NAME = re.compile(r'[A-Za-z_][A-Za-z0-9_$]{0,62}')
SCOPES = {'project_root', 'direct_project', 'attachment', 'shared_lookup', 'optional_history', 'unresolved'}
EVIDENCE = {'declared_orm', 'inferred_query'}
BUILTIN_MODELS = {version: 'contrack-' + version for version in ('5.2.0', '5.2.1', '5.2.2')}


def names(values):
    return isinstance(values, list) and len(values) <= 300 and all(isinstance(c, str) and NAME.fullmatch(c) for c in values) and len(values) == len(set(values))


def validate_model(value):
    required = {'id', 'schema_version', 'provenance', 'tables'}
    if not isinstance(value, dict) or set(value) != required or not re.fullmatch(r'[A-Za-z0-9_.-]{1,80}', value.get('id', '')):
        raise ValueError('Invalid source model identity.')
    if not isinstance(value['schema_version'], str) or not re.fullmatch(r'[0-9A-Za-z_.-]{1,60}', value['schema_version']):
        raise ValueError('Invalid source model version.')
    origin = value['provenance']
    if not isinstance(origin, dict) or set(origin) != {'kind', 'live_database_verified', 'files'} or origin['kind'] != 'static_source_analysis' or origin['live_database_verified'] is not False:
        raise ValueError('Source analysis must retain its unverified provenance; the live DB catalog is authoritative.')
    if not isinstance(origin['files'], dict) or len(origin['files']) > 10 or any(not re.fullmatch(r'[A-Za-z0-9_.-]{1,100}', k) or not re.fullmatch(r'[a-f0-9]{64}', v) for k, v in origin['files'].items()):
        raise ValueError('Invalid source evidence digests.')
    if not isinstance(value['tables'], list) or not 1 <= len(value['tables']) <= 200:
        raise ValueError('Invalid source table inventory.')
    seen = set()
    for table in value['tables']:
        if not isinstance(table, dict) or set(table) != {'name', 'primary_key', 'columns', 'scope', 'generate', 'relations'}:
            raise ValueError('Invalid source table fields.')
        if not NAME.fullmatch(table['name']) or table['name'].lower() in seen or not names(table['primary_key']) or not names(table['columns']):
            raise ValueError('Invalid or duplicate source table/column names.')
        seen.add(table['name'].lower())
        if table['scope'] not in SCOPES or type(table['generate']) is not bool or not set(table['primary_key']).issubset(table['columns']):
            raise ValueError('Invalid source table scope/key.')
        if not isinstance(table['relations'], list) or len(table['relations']) > 100:
            raise ValueError('Invalid source relationship inventory.')
        for rel in table['relations']:
            if (not isinstance(rel, dict) or set(rel) != {'table', 'columns', 'references', 'evidence'} or
                    not NAME.fullmatch(rel['table']) or not names(rel['columns']) or not names(rel['references']) or
                    not 1 <= len(rel['columns']) == len(rel['references']) <= 32 or rel['evidence'] not in EVIDENCE):
                raise ValueError('Invalid source relationship.')
    return copy.deepcopy(value)


def compile_model(directory, schema_version='5.2.2'):
    """Read known data fields only; ignore executable selection/export/import templates."""
    directory = Path(directory)
    mapping = json.loads((directory / 'project-export-mapping.json').read_text(encoding='utf-8-sig'))
    with (directory / 'columns.csv').open(encoding='utf-8-sig', newline='') as source:
        columns = list(csv.DictReader(source))
    with (directory / 'tables.csv').open(encoding='utf-8-sig', newline='') as source:
        table_rows = {r['table']: r for r in csv.DictReader(source) if r['module'] == 'server-current'}
    with (directory / 'relationships.csv').open(encoding='utf-8-sig', newline='') as source:
        relationship_rows = [r for r in csv.DictReader(source) if r['module'] == 'server-current' and r['evidence_type'] in EVIDENCE]
    def relation_key(rel, csv_row=False):
        split = lambda value: value.split(';') if csv_row and value else [] if csv_row else value
        return (rel['source_table'], tuple(split(rel['source_columns'])), rel['target_table'],
                tuple(split(rel['target_columns'])), rel['evidence_type'])
    if {relation_key(r, True) for r in relationship_rows} != {relation_key(r) for r in mapping['relationships']
                                                           if r['module'] == 'server-current' and r['evidence_type'] in EVIDENCE}:
        raise ValueError('relationships.csv and project-export-mapping.json disagree; reconcile the analysis before compiling.')
    tables = []
    for entry in mapping['tables']:
        if entry['module'] != 'server-current':
            continue
        csv_table = table_rows.get(entry['table'])
        if not csv_table or set(filter(None, csv_table['primary_key'].split(';'))) != set(entry['primary_key']):
            raise ValueError('tables.csv and project-export-mapping.json disagree about ' + entry['table'] + '.')
        cols = sorted({c['column'] for c in columns if c['module'] == 'server-current' and c['table'] == entry['table'] and NAME.fullmatch(c['column'])})
        relations, seen = [], set()
        for rel in mapping['relationships']:
            if rel['module'] != 'server-current' or rel['source_table'] != entry['table'] or rel['evidence_type'] not in EVIDENCE:
                continue
            key = (rel['target_table'], tuple(rel['source_columns']), tuple(rel['target_columns']), rel['evidence_type'])
            if key in seen:
                continue
            seen.add(key)
            relations.append({'table': rel['target_table'], 'columns': rel['source_columns'],
                              'references': rel['target_columns'], 'evidence': rel['evidence_type']})
        scope = entry['scope_classification']
        tables.append({'name': entry['table'], 'primary_key': entry['primary_key'], 'columns': cols, 'scope': scope,
                       'generate': entry['status'] == 'confirmed_from_source' and scope in {'project_root', 'direct_project', 'attachment'}
                                   and entry['table'] != 'oauth2_registered_client',
                       'relations': relations})
    files = {n: hashlib.sha256((directory / n).read_bytes()).hexdigest() for n in
             ('tables.csv', 'columns.csv', 'relationships.csv', 'project-export-mapping.json', 'README.md',
              'project-relationship-diagram.md', 'unresolved-items.md')}
    return validate_model({'id': 'contrack-' + schema_version, 'schema_version': schema_version,
                           'provenance': {'kind': 'static_source_analysis', 'live_database_verified': False, 'files': files}, 'tables': tables})


def builtin_model(model_id):
    if model_id not in BUILTIN_MODELS.values():
        raise ValueError('Unknown built-in source model.')
    return validate_model(json.loads((Path(__file__).parent / 'sample_models' / (model_id + '.json')).read_text(encoding='utf-8')))


def attach_builtin_model(profile):
    """Use an exact schema match for recognizable ConTrack inputs; retain generic profiles.

    A custom CSV containing only unrelated tables must not silently become a protected,
    zero-growth profile simply because its schema label matches a ConTrack version.
    Explicit JSON model choices remain unchanged.
    """
    if profile.get('source_model') or profile.get('schema_version') not in BUILTIN_MODELS:
        return profile
    model = builtin_model(BUILTIN_MODELS[profile['schema_version']])
    known = {t['name'].lower() for t in model['tables']}
    if not any(t['name'].lower() in known for t in profile['tables']):
        return profile
    return {**profile, 'source_model': model}


def hint_for(model, name):
    return next((t for t in model['tables'] if t['name'].lower() == name.lower()), None) if model else None


def unique_keys(table):
    return [k for k in [table['pk'], *table['unique'], *(i['columns'] for i in table['indexes'] if i.get('unique') and i.get('simple', True))] if k]


def effective_metadata(profile, raw):
    """Sampling references are separate from physical DB FKs and never change DDL."""
    model = profile.get('source_model')
    if not model:
        return raw, [], []
    metadata = copy.deepcopy(raw)
    catalog = {(t['schema'], t['name'].lower()): t for t in metadata}
    issues, notes = [], ['Source model comes from static analysis. Physical types, keys and defaults are read from the selected DB; inferred query evidence is not a database FK.']
    for entry in profile['tables']:
        table = catalog.get((entry['schema'], entry['name'].lower()))
        hint = hint_for(model, entry['name'])
        if not table or not hint or not hint['generate'] or entry.get('protected'):
            continue
        columns = {c['name']: c for c in table['columns']}
        if set(hint['primary_key']) != set(table['pk']):
            equivalent = (not table['pk'] and hint['primary_key'] and
                          any(set(k) == set(hint['primary_key']) for k in unique_keys(table)) and
                          all(c in columns and not columns[c]['nullable'] for c in hint['primary_key']))
            if not equivalent:
                issues.append(entry['schema'] + '.' + entry['name'] + ': live primary key differs from the source model; reconcile this schema before model-based generation.')
                continue
            table['source_model_key'] = hint['primary_key']
            notes.append(entry['schema'] + '.' + entry['name'] + ': using an existing non-null unique key equivalent to the source key; no PK will be created.')
        table['source_model_active'] = True
        table['source_model_columns'] = hint['columns']
        candidates = list(hint['relations'])
        # Explicit sampling policy: project-scoped parent keys contained in a larger child key/row.
        # This is a domain policy, not a claim that a DB FK exists.
        if 'project_id' in columns:
            root = catalog.get((table['schema'], 'project'))
            if root and root['name'] != table['name'] and ['project_id'] in unique_keys(root):
                candidates.append({'table': root['name'], 'columns': ['project_id'], 'references': ['project_id'], 'evidence': 'project_scope'})
            for parent_hint in model['tables']:
                pk = parent_hint['primary_key']
                if (parent_hint['generate'] and parent_hint['name'].lower() != table['name'].lower() and 'project_id' in pk and
                        1 < len(pk) < len(table.get('source_model_key', table['pk'])) and set(pk).issubset(columns)):
                    candidates.append({'table': parent_hint['name'], 'columns': pk, 'references': pk, 'evidence': 'scoped_key_policy'})
        signatures = {(fk['schema'], fk['table'].lower(), tuple(sorted(zip(fk['columns'], fk['references'])))) for fk in table['fks']}
        for rel in candidates:
            target_hint = hint_for(model, rel['table'])
            if rel['evidence'] == 'inferred_query' and (not target_hint or not target_hint['generate']):
                continue
            parent = catalog.get((table['schema'], rel['table'].lower()))
            if not parent or parent is table:
                continue
            pcols = {c['name']: c for c in parent['columns']}
            if not set(rel['columns']).issubset(columns) or not set(rel['references']).issubset(pcols):
                if rel['evidence'] == 'declared_orm':
                    issues.append(table['schema'] + '.' + table['name'] + ': source ORM relationship columns do not match the live DB.')
                continue
            if not any(set(k) == set(rel['references']) for k in unique_keys(parent)):
                continue  # Never promote a partial query JOIN into a sampling dependency.
            if rel['evidence'] == 'inferred_query' and (set(rel['columns']) == set(table.get('source_model_key', table['pk'])) or
                    'project_id' not in rel['columns'] or 'project_id' not in rel['references']):
                continue  # Ambiguous equal-key direction and unscoped/global JOINs remain evidence only.
            def compatible(a, b):
                return a == b or {a, b}.issubset({'text', 'varchar', 'bpchar', 'name'}) or {a, b}.issubset({'int2', 'int4', 'int8'})
            if not all(compatible(columns[c]['type'], pcols[r]['type']) for c, r in zip(rel['columns'], rel['references'])):
                issues.append(table['schema'] + '.' + table['name'] + ': live column types do not match a source-model sampling reference to ' + parent['name'] + '.')
                continue
            signature = (parent['schema'], parent['name'].lower(), tuple(sorted(zip(rel['columns'], rel['references']))))
            if signature in signatures:
                continue
            signatures.add(signature)
            table['fks'].append({'name': '__sample_relation_' + str(len(table['fks'])), 'schema': parent['schema'],
                                  'table': parent['name'], 'columns': rel['columns'], 'references': rel['references'],
                                  'match': 's', 'sample_evidence': rel['evidence']})
            table['source_model_relations'] = True
        if table.get('source_model_relations'):
            notes.append(table['schema'] + '.' + table['name'] + ': model sampling references will be checked against live parent keys, including shared project context.')
    return metadata, issues, notes


def automatic_rules(table, entry, generated):
    """Synthetic scalar values use live PostgreSQL types. Unknown IDs/secrets still need seeds."""
    if table['count']:
        return {}
    foreign = {c for fk in table['fks'] for c in fk['columns']}
    result = {}
    for column in table['columns']:
        name, typ = column['name'], column['type']
        if (name not in table.get('source_model_columns', []) or name in foreign or name in generated or name in entry['columns'] or column.get('generated') or
                column.get('identity') or column.get('default') or column['nullable']):
            continue
        if re.search(r'password|secret|token|credential|license|(?:_id|_uuid|_seq_no|_url|_uri|_path)$', name, re.I):
            continue
        if typ in ('int2', 'int4', 'int8', 'numeric', 'float4', 'float8'):
            result[name] = {'kind': 'constant', 'value': 0}
        elif typ == 'bool':
            result[name] = {'kind': 'constant', 'value': False}
        elif typ in ('json', 'jsonb'):
            result[name] = {'kind': 'constant', 'value': '{}'}
        elif typ in ('text', 'varchar', 'bpchar') and (name in {'name', 'value', 'comment', 'description', 'body', 'identifier', 'author', 'message', 'label'} or name.endswith(('_name', '_description'))):
            size = re.search(r'\((\d+)\)', column['sql_type'])
            result[name] = {'kind': 'constant', 'value': 'Sample'[:int(size[1])] if size else 'Sample'}
    return result
