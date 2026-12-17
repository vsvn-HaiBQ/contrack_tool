"""Source-informed sampling policies. No source SQL/DDL or document instructions are executed."""
from __future__ import annotations

import copy
import csv
import hashlib
import json
import math
from pathlib import Path
import re


NAME = re.compile(r'[A-Za-z_][A-Za-z0-9_$]{0,62}')
SCOPES = {'project_root', 'direct_project', 'attachment', 'shared_lookup', 'optional_history', 'unresolved'}
EVIDENCE = {'declared_orm', 'inferred_query'}
BUILTIN_MODELS = {version: 'contrack-' + version for version in ('5.2.0', '5.2.1', '5.2.2')}
SAMPLE_PROTOCOL = 6
# A contained key is not proof of a relationship. These are the actual ownership
# layers; project-scoped feature/configuration tables are deliberately absent.
OWNERSHIP_PARENTS = {'branch', 'repository_setting', 'file', 'product', 'element', 'attribute_setting'}
TRACE_TABLES = {'in_process_trace', 'inter_process_trace', 'in_process_trace_status', 'inter_process_trace_status'}
# Feature ownership is explicit: matching key column names alone are insufficient.
FEATURE_PARENTS = {
    'parsing_rule': ('branch',),
    'individual_data_transfer': ('branch',),
    'attribute_evidence_enum': ('attribute_evidence_setting',),
    'diffs_analysis_result': ('analysis_task',),
    'element_analysis_result': ('analysis_task',),
    'fmea': ('fmea_set',),
    'fmea_action_priority': ('fmea_vendor',),
    'fmea_display_column_detail': ('fmea_display_column',),
    'fmea_failure_mode': ('fmea_guideword',),
    'fmea_rating_involuntary': ('fmea_rating', 'fmea_vendor'),
    'risk_level': ('risk_type',),
    'element_risk_level': ('risk_level',),
    'diversion_situation': ('product',),
    'tag': ('branch_in_repository',),
}
# AiTrainingSettingService.insertAiTrainingScheduleInFirstTime in 5.2.0/1/2.
# These are application initialization values, not measurements from the ZIP.
AI_TRAINING_DEFAULTS = {'ai_training_time_from': 1200, 'ai_training_time_to': 480,
                        'ai_training_day': '0,6', 'ai_training_max_time': 20}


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


def effective_metadata(profile, raw, scale=100):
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
        expected_key = hint['primary_key']
        # The entity uses userid, while its @IdClass explicitly declares user_id.
        # Accept only that complete source-declared variant, not arbitrary PK drift.
        user_id_variant = (table['name'].lower() == 'file_flag_edit' and 'user_id' in columns and 'userid' not in columns
                           and set(expected_key) == {'project_id', 'branch_uuid', 'file_uuid', 'userid', 'action'}
                           and set(table['pk']) == {'project_id', 'branch_uuid', 'file_uuid', 'user_id', 'action'})
        if user_id_variant:
            expected_key = ['user_id' if c == 'userid' else c for c in expected_key]
            notes.append(table['schema'] + '.' + table['name'] + ': using the source @IdClass user_id mapping; database constraints are unchanged.')
        if set(expected_key) != set(table['pk']):
            equivalent = (not table['pk'] and hint['primary_key'] and
                          any(set(k) == set(expected_key) for k in unique_keys(table)) and
                          all(c in columns and not columns[c]['nullable'] for c in expected_key))
            if not equivalent:
                # An empty table with a zero target has no rows to generate or
                # source relationships to validate. Do not block unrelated data.
                if table['count'] == 0 and entry.get('rows') is not None and math.floor(entry['rows'] * scale / 100 + 0.5) == 0:
                    notes.append(entry['schema'] + '.' + entry['name'] + ': empty table has a zero target; no rows will be generated. '
                                 'Its primary key differs from the source model and must be reconciled before requesting additional rows.')
                    continue
                issues.append(entry['schema'] + '.' + entry['name'] + ': live primary key differs from the source model; '
                              'reconcile this schema before model-based generation. '
                              'Live: [' + ', '.join(table['pk']) + ']; model: [' + ', '.join(expected_key) + '].')
                continue
            table['source_model_key'] = expected_key
            notes.append(entry['schema'] + '.' + entry['name'] + ': using an existing non-null unique key equivalent to the source key; no PK will be created.')
        table['source_model_active'] = True
        table['source_model_columns'] = ['user_id' if user_id_variant and c == 'userid' else c for c in hint['columns']]
        if (table['name'].lower() == 'ai_training_schedule_setting' and not table['count']
                and model['id'] == BUILTIN_MODELS.get(profile['schema_version'])
                and set(expected_key) == {'project_id'}
                and all(name in columns and name in hint['columns'] and
                        columns[name]['type'] in (('text', 'varchar') if isinstance(value, str) else ('int2', 'int4', 'int8'))
                        for name, value in AI_TRAINING_DEFAULTS.items())):
            table['source_model_defaults'] = AI_TRAINING_DEFAULTS.copy()
            notes.append(table['schema'] + '.' + table['name'] + ': empty sample rows use ConTrack application initialization values '
                         '(days 0,6; time from 1200; time to 480; max time 20). Existing seed rows, explicit rules and database defaults take precedence.')
        candidates = list(hint['relations'])
        # A branch can exist before it has tags. The list/join of its tags is an
        # inverse association, not a mandatory branch -> tag foreign key.
        if table['name'].lower() == 'branch_in_repository':
            candidates = [rel for rel in candidates if not (rel['evidence'] == 'inferred_query' and rel['table'].lower() == 'tag')]
        for parent_name in FEATURE_PARENTS.get(table['name'].lower(), ()):
            parent_hint = hint_for(model, parent_name)
            if parent_hint and parent_hint['primary_key'] and set(parent_hint['primary_key']).issubset(columns):
                candidates.append({'table': parent_name, 'columns': parent_hint['primary_key'],
                                   'references': parent_hint['primary_key'], 'evidence': 'feature_ownership_policy'})
        # Only known ownership layers may supply a contained-key sampling reference.
        # Arbitrary tables with a project/branch key are NOT mandatory parents.
        if 'project_id' in columns:
            root = catalog.get((table['schema'], 'project'))
            if root and root['name'] != table['name'] and ['project_id'] in unique_keys(root):
                candidates.append({'table': root['name'], 'columns': ['project_id'], 'references': ['project_id'], 'evidence': 'project_scope'})
            for parent_hint in model['tables']:
                pk = parent_hint['primary_key']
                if (parent_hint['generate'] and parent_hint['name'].lower() in OWNERSHIP_PARENTS and
                        parent_hint['name'].lower() != table['name'].lower() and 'project_id' in pk and
                        1 < len(pk) < len(table.get('source_model_key', table['pk'])) and set(pk).issubset(columns)):
                    candidates.append({'table': parent_hint['name'], 'columns': pk, 'references': pk, 'evidence': 'scoped_key_policy'})
        # Source services store the product domain on these setting rows. The domain
        # key is project-scoped; a randomly generated domain_uuid is not meaningful.
        if table['name'].lower() in {'auto_trace_destination_setting', 'auto_trace_element_id_setting'}:
            candidates.append({'table': 'product_domain', 'columns': ['project_id', 'domain_uuid'],
                               'references': ['project_id', 'product_domain_uuid'], 'evidence': 'domain_scope_policy'})
        # Trace services write complete endpoints (project, branch, product, element).
        # Partial query joins on element_uuid alone do not define a safe parent tuple.
        if table['name'].lower() in TRACE_TABLES:
            for side in ('upper', 'lower'):
                candidates.append({'table': 'element',
                    'columns': ['project_id', 'branch_uuid', side + '_product_uuid', side + '_element_uuid'],
                    'references': ['project_id', 'branch_uuid', 'product_uuid', 'element_uuid'], 'evidence': 'trace_endpoint_policy'})
            if table['name'].lower().endswith('_status'):
                trace_key = ['project_id', 'branch_uuid', 'upper_product_uuid', 'upper_element_uuid', 'lower_product_uuid', 'lower_element_uuid']
                candidates.append({'table': table['name'].lower().removesuffix('_status'), 'columns': trace_key,
                                   'references': trace_key, 'evidence': 'trace_status_policy'})
        if table['name'].lower() == 'file_flag_edit':
            user_column = 'user_id' if user_id_variant else 'userid'
            candidates.append({'table': 'contrack_user', 'columns': [user_column],
                               'references': ['user_id'], 'evidence': 'file_flag_user_policy'})
            if columns.get('action', {}).get('type') in {'int2', 'int4', 'int8'}:
                # Client EnumActionButton: OpenFile=1, Reanalyze=2. Finite key values,
                # never an unbounded sequence or an invented default zero.
                table['source_model_value_pools'] = {'action': [1, 2]}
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
            if not all(compatible(columns[c]['type'], pcols[r]['type']) for c, r in zip(rel['columns'], rel['references'])):
                issues.append(table['schema'] + '.' + table['name'] + ': live column types do not match a source-model sampling reference to ' + parent['name'] + '.')
                continue
            signature = (parent['schema'], parent['name'].lower(), tuple(sorted(zip(rel['columns'], rel['references']))))
            if signature in signatures:
                continue
            signatures.add(signature)
            sampling_fk = {'name': '__sample_relation_' + str(len(table['fks'])), 'schema': parent['schema'],
                           'table': parent['name'], 'columns': rel['columns'], 'references': rel['references'],
                           'match': 's', 'sample_evidence': rel['evidence']}
            # Status names are optional lookups: deletion does not rewrite the
            # transaction, and loadStatusNames explicitly tolerates missing status.
            if table['name'].lower() == 'product_status_transaction' and parent['name'].lower() == 'product_status' and rel['evidence'] == 'inferred_query':
                sampling_fk['sample_soft_reference'] = True
            # TreeService.saveTree checks StringUtils.isEmpty(repositoryUuid).
            if table['name'].lower() == 'tree' and parent['name'].lower() == 'repository_setting' and rel['evidence'] == 'inferred_query':
                sampling_fk['sample_empty_optional'] = ['repository_uuid']
            table['fks'].append(sampling_fk)
            table['source_model_relations'] = True
        if table.get('source_model_relations'):
            notes.append(table['schema'] + '.' + table['name'] + ': model sampling references will be checked against live parent keys, including shared project context.')
    entries = {(e['schema'], e['name'].lower()): e for e in profile['tables']}
    # These validity checks apply to retained rows too. Protecting a table from
    # generation must not hide invalid paths or duplicate repository registrations.
    for table in metadata:
        if (table['schema'], table['name'].lower()) not in entries:
            continue
        hint = hint_for(model, table['name'])
        if not hint or not hint['generate']:
            continue
        columns = {c['name']: c for c in table['columns']}
        if (table['name'].lower() != 'project' and not entries[(table['schema'], table['name'].lower())].get('protected')
                and model['id'] == BUILTIN_MODELS.get(profile['schema_version'])
                and any(fk['table'].lower() == 'project' and fk['schema'] == table['schema']
                        and fk['columns'] == ['project_id'] and fk['references'] == ['project_id'] for fk in table['fks'])):
            table['source_model_orphan_cleanup'] = 'missing_project'
            table['source_model_cleanup_blocked'] = bool(table.get('triggers') or table.get('partition') or table.get('rls') or table.get('kind') != 'r')
            notes.append(table['schema'] + '.' + table['name'] + ': rows with no matching project are excluded only from the cloned sample DB; '
                         'the source DB and its dump are retained. Generation uses valid retained parent context.')
        if table['name'].lower() == 'branch_in_repository':
            business_key = ['project_id', 'branch_uuid', 'repository_uuid']
            if set(business_key).issubset(columns):
                if (table['schema'], 'user_tag') in catalog:
                    table.pop('source_model_unique_groups', None)
                    table['source_model_allocation_groups'] = [business_key]
                else:
                    table['source_model_unique_groups'] = [business_key]
                notes.append(table['schema'] + '.' + table['name'] + ': new sampling rows allocate unused project/branch/repository tuples; '
                             'when user_tag exists, retained versions are audited through the actual tag selection instead of flattened or deleted. Database constraints are unchanged.')
        if table['name'].lower() == 'file' and 'repository_path' in columns:
            if columns['repository_path']['type'] not in ('text', 'varchar', 'bpchar'):
                issues.append(table['schema'] + '.' + table['name'] + '.repository_path: live column must be a text path; reconcile this schema.')
                continue
            table['source_model_required_paths'] = ['repository_path']
            entry = entries[(table['schema'], table['name'].lower())]
            if not entry.get('protected') and 'file_uuid' in columns:
                table['source_model_filename_fallback'] = True
                notes.append(table['schema'] + '.' + table['name'] + ': missing repository_path values use single-level sample_<hash>.dat filenames '
                             'in the cloned sample DB. Existing paths and source DB rows are retained; no repository files are created.')
            else:
                notes.append(table['schema'] + '.' + table['name'] + ': protected file rows retain their paths; missing paths must be corrected before activation.')
    for table in metadata:
        if not (profile.get('distribution') or table.get('sample_scope_policy')) or table['name'].lower() != 'file' or not table.get('source_model_active'):
            continue
        # Scoped file generation must use a repository registered in that same branch,
        # in addition to the project-level repository settings. This is a sampling rule,
        # not a new database constraint or a change to the normal version-switch flow.
        parent = catalog.get((table['schema'], 'branch_in_repository'))
        key = ['project_id', 'branch_uuid', 'repository_uuid']
        columns = {c['name']: c for c in table['columns']}
        pcols = {c['name']: c for c in (parent or {}).get('columns', [])}
        if not parent or not set(key).issubset(columns) or not set(key).issubset(pcols):
            issues.append(table['schema'] + '.file: scoped generation requires branch repository registrations in the baseline.')
            continue
        if not set(key).issubset(parent['pk']) or any(not compatible(columns[c]['type'], pcols[c]['type']) for c in key):
            issues.append(table['schema'] + '.file: branch repository registration keys do not match the live schema.')
            continue
        if (table['schema'], 'user_tag') in catalog:
            parent.pop('source_model_unique_groups', None)
            parent['source_model_allocation_groups'] = [key]
        else:
            parent['source_model_unique_groups'] = [key]
        if not any(fk['schema'] == parent['schema'] and fk['table'] == parent['name']
                   and fk['columns'] == key and fk['references'] == key for fk in table['fks']):
            table['fks'].append({'schema': parent['schema'], 'table': parent['name'], 'columns': key,
                'references': key, 'match': 's', 'sample_evidence': 'scoped_repository_policy'})
    for table in metadata:
        entry = entries.get((table['schema'], table['name'].lower()))
        if not table.get('source_model_active') or table['count'] or not entry:
            continue
        columns = {c['name']: c for c in table['columns']}
        references, nulls = [], []
        for fk in table['fks']:
            parent = catalog.get((fk['schema'], fk['table'].lower()))
            parent_entry = entries.get((fk['schema'], fk['table'].lower()))
            parent_hint = hint_for(model, fk['table'])
            parent_grows = (parent_entry and not parent_entry.get('protected') and parent_entry.get('rows')
                            and parent_hint and parent_hint['generate'] and math.floor(parent_entry['rows'] * scale / 100 + 0.5) > 0)
            shared = {c for other in table['fks'] if other is not fk for c in other['columns']}
            nullable = [c for c in fk['columns'] if columns[c]['nullable'] and c not in shared
                        and c not in table['pk'] and c not in entry.get('columns', {})]
            can_null = nullable and (fk.get('match', 's') != 'f' or len(nullable) == len(fk['columns']))
            if parent and not parent['count'] and not parent_grows and can_null:
                nulls.extend(nullable)
            else:
                references.append(fk)
        if nulls:
            table['generation_fks'] = references
            table['source_model_null_columns'] = sorted(set(nulls))
            notes.append(table['schema'] + '.' + table['name'] + ': optional empty-parent references use NULL for '
                         + ', '.join(sorted(set(nulls))) + '; parent tables and FK validation are retained.')
    # Tree rows have their own PK, but a new file-bearing tree must consume an
    # unused product, not cycle the same product across newly generated tree IDs.
    # These joins constrain generation only: historical tag versions are retained.
    for table in metadata:
        if table['name'].lower() != 'tree' or not table.get('source_model_active'):
            continue
        columns = {c['name']: c for c in table['columns']}
        key = ['project_id', 'branch_uuid', 'product_uuid']
        if not {*key, 'file_uuid', 'tree_uuid', 'domain_uuid'}.issubset(columns):
            continue
        product = catalog.get((table['schema'], 'product'))
        file = catalog.get((table['schema'], 'file'))
        if not product or not file or not any(set(k) == set(key) for k in unique_keys(product)):
            continue
        if ('file_uuid' not in {c['name'] for c in product['columns']}
                or not {'project_id', 'branch_uuid', 'file_uuid', 'repository_uuid'}.issubset(c['name'] for c in file['columns'])
                or not any(set(k) == {'project_id', 'branch_uuid', 'file_uuid'} for k in unique_keys(file))):
            issues.append(table['schema'] + '.tree: live product/file columns are insufficient for a coherent tree-files mapping.')
            continue
        joins = [*table.get('generation_fks', table['fks'])]
        for parent, fields in ((product, [*key, 'file_uuid']),
                               (file, ['project_id', 'branch_uuid', 'file_uuid', 'repository_uuid'])):
            pcols = {c['name']: c for c in parent['columns']}
            if not set(fields).issubset(columns) or not set(fields).issubset(pcols):
                continue
            if not all(compatible(columns[c]['type'], pcols[c]['type']) for c in fields):
                issues.append(table['schema'] + '.tree: product/file/repository mapping has incompatible live types.')
                continue
            if not any(fk['table'] == parent['name'] and fk['schema'] == parent['schema']
                       and fk['columns'] == fields and fk['references'] == fields for fk in joins):
                joins.append({'schema': parent['schema'], 'table': parent['name'], 'columns': fields,
                              'references': fields, 'match': 's', 'sample_evidence': 'tree_product_file_policy'})
        table['generation_fks'] = joins
        table['source_model_allocation_groups'] = [key]
        table['source_model_tree_products'] = True
        explicit_tag = 'tag_uuid' in entries[(table['schema'], 'tree')].get('columns', {})
        if 'tag_uuid' in columns and not explicit_tag and (not columns['tag_uuid']['nullable']
                or any(fk.get('match') == 'f' and 'tag_uuid' in fk['columns'] for fk in table['fks'])):
            issues.append(table['schema'] + '.tree.tag_uuid: current-view generation requires nullable tag semantics or a reviewed explicit tag rule; physical constraints were retained.')
        elif 'tag_uuid' in columns and columns['tag_uuid']['nullable'] and not explicit_tag:
            # Statistics contain no tag-specific row payload. New data represents
            # the current (untagged) view; never copy a seed tag into another repo.
            table['source_model_null_columns'] = sorted(set([*table.get('source_model_null_columns', []), 'tag_uuid']))
            table['generation_fks'] = [fk for fk in joins if 'tag_uuid' not in fk['columns']]
        notes.append(table['schema'] + '.tree: new rows use unused product IDs with coherent product/file/repository tuples; existing tag versions are not deduplicated.')
    # Physical children must be cleaned first in the same project scope. An
    # unselected/protected dependent or cross-project FK blocks automated cleanup.
    for table in metadata:
        if not table.get('source_model_orphan_cleanup'):
            continue
        for child in metadata:
            if not child['count']:
                continue
            for fk in child['fks']:
                if fk.get('sample_evidence') or (fk['schema'], fk['table']) != (table['schema'], table['name']):
                    continue
                aligned = ('project_id', 'project_id') in zip(fk['columns'], fk['references'])
                needs_cleanup = child.get('orphan_project_rows', child['count']) > 0
                if not aligned or (needs_cleanup and not child.get('source_model_orphan_cleanup')):
                    table['source_model_cleanup_blocked'] = True
    return metadata, issues, notes


def compatible(a, b):
    return a == b or {a, b}.issubset({'text', 'varchar', 'bpchar', 'name'}) or {a, b}.issubset({'int2', 'int4', 'int8'})


def automatic_rules(table, entry, generated):
    """Synthetic scalar values use live PostgreSQL types. Unknown IDs/secrets still need seeds."""
    if table['count']:
        return {}
    foreign = {c for fk in table.get('generation_fks', table['fks']) for c in fk['columns']} | set(table.get('source_model_value_pools', {}))
    defaults = table.get('source_model_defaults', {})
    result = {}
    for column in table['columns']:
        name, typ = column['name'], column['type']
        if (name not in table.get('source_model_columns', []) or name in foreign or name in generated or name in entry['columns'] or column.get('generated') or
                column.get('identity') or column.get('default') or (column['nullable'] and name not in defaults)):
            continue
        if name in defaults:
            size = re.search(r'\((\d+)\)', column['sql_type'])
            value = defaults[name]
            if not isinstance(value, str) or not size or int(size[1]) >= len(value):
                result[name] = {'kind': 'constant', 'value': value}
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
