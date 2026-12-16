import copy
import csv
import json
from pathlib import Path
import tempfile
import unittest

from app.modules.contrack_environments.sample_profile import ProfileError, make_plan, validate_profile
from app.modules.contrack_environments.source_model import attach_builtin_model, automatic_rules, builtin_model, compile_model, effective_metadata, validate_model
from app.modules.contrack_environments.version_model_compiler import compile_version_model, query_reference
from app.modules.contrack_environments.host_runner import sampling_helper_fingerprint, sampling_protocol


def table(name, keys, cols, count=0, unique=()):
    columns = [{'name': c, 'type': 'text', 'sql_type': 'text', 'nullable': False, 'identity': False,
                'generated': False, 'default': None} for c in cols]
    return {'schema': 'public', 'name': name, 'columns': columns, 'pk': keys, 'unique': list(unique),
            'indexes': [], 'fks': [], 'count': count, 'kind': 'r', 'partition': False, 'rls': False, 'triggers': 0, 'checks': []}


def root():
    return table('project', ['project_seq_no'], ['project_seq_no', 'project_id', 'project_name'], 2,
                 [['project_id'], ['project_name']])


def profile(entries):
    return validate_profile({'format_version': 1, 'name': 'Source sample', 'schema_version': '5.2.2',
                             'source_model': builtin_model('contrack-5.2.2'), 'tables': entries})


class SourceModelTests(unittest.TestCase):
    def test_branch_keyed_configuration_uses_existing_branches_instead_of_new_branch_ids(self):
        keys = ['project_id', 'branch_uuid']
        branch = table('branch', keys, keys, 2)
        config = [table(name, keys, keys) for name in ('parsing_rule', 'individual_data_transfer')]
        p = profile([{'schema': 'public', 'name': t['name'], 'rows': 2} for t in config])
        plan = make_plan(p, [root(), branch, *config], 100, 1)
        self.assertEqual(plan['issues'], [])
        self.assertTrue(all(t['generation']['strategy'] == 'combinations' for t in plan['tables']))
        self.assertTrue(all('branch_uuid' not in t['generation']['generated_columns'] for t in plan['tables']))

    def test_missing_project_cleanup_allows_aligned_physical_children_and_keeps_protected_dependencies(self):
        keys = ['project_id', 'branch_uuid', 'file_uuid']
        file = table('file', keys, [*keys, 'repository_uuid', 'repository_path'], 3)
        file.update(orphan_project_rows=1, file_path_seed_rows=2, retained_file_path_seed_rows=1)
        file['columns'][-1]['nullable'] = True
        product_keys = ['project_id', 'branch_uuid', 'product_uuid']
        product = table('product', product_keys, [*product_keys, 'file_uuid'], 3)
        product['orphan_project_rows'] = 1
        product['fks'] = [{'schema': 'public', 'table': 'file', 'columns': keys, 'references': keys}]
        branch = table('branch', keys[:2], keys[:2], 1)
        repo = table('repository_setting', ['project_id', 'repository_uuid'], ['project_id', 'repository_uuid'], 1)
        p = profile([{'schema': 'public', 'name': 'file', 'rows': 2}, {'schema': 'public', 'name': 'product', 'rows': 2}])
        raw = [root(), branch, repo, file, product]
        plan = make_plan(p, raw, 100, 1)
        self.assertEqual(plan['issues'], [], plan['issues'])
        self.assertEqual([t['baseline_excluded'] for t in plan['tables']], [1, 1])
        self.assertEqual(plan['tables'][0]['filename_backfill'], 1)
        self.assertEqual([t['existing'] for t in plan['tables']], [2, 2])
        p['tables'][1]['protected'] = True
        self.assertTrue(any('orphan cleanup requires' in s for s in make_plan(p, raw, 100, 1)['issues']))
        product['orphan_project_rows'] = 0
        self.assertEqual(make_plan(p, raw, 100, 1)['issues'], [])

    def test_optional_status_lookup_and_empty_tree_repository_never_relax_physical_fks(self):
        status_key = ['project_id', 'status_uuid']
        status = table('product_status', status_key, status_key, 1)
        keys = ['project_id', 'branch_uuid', 'product_uuid', 'element_uuid']
        transaction = table('product_status_transaction', keys, [*keys, 'status_uuid'], 1)
        tree_keys = ['project_id', 'branch_uuid', 'domain_uuid', 'tree_uuid']
        tree = table('tree', tree_keys, [*tree_keys, 'repository_uuid'], 1)
        repo = table('repository_setting', ['project_id', 'repository_uuid'], ['project_id', 'repository_uuid'], 1)
        p = profile([{'schema': 'public', 'name': transaction['name'], 'rows': 1}, {'schema': 'public', 'name': 'tree', 'rows': 1}])
        raw = [root(), status, transaction, tree, repo]
        modeled, issues, _ = effective_metadata(p, raw)
        self.assertEqual(issues, [])
        ref = next(fk for fk in modeled[2]['fks'] if fk['table'] == 'product_status')
        self.assertTrue(ref['sample_soft_reference'])
        ref = next(fk for fk in modeled[3]['fks'] if fk['table'] == 'repository_setting')
        self.assertEqual(ref['sample_empty_optional'], ['repository_uuid'])
        transaction['fks'] = [{'schema': 'public', 'table': 'product_status', 'columns': status_key, 'references': status_key}]
        tree['fks'] = [{'schema': 'public', 'table': 'repository_setting', 'columns': ['project_id', 'repository_uuid'], 'references': ['project_id', 'repository_uuid']}]
        modeled, issues, _ = effective_metadata(p, raw)
        self.assertEqual(issues, [])
        self.assertNotIn('sample_soft_reference', modeled[2]['fks'][0])
        self.assertNotIn('sample_empty_optional', modeled[3]['fks'][0])

    def test_diversion_orphan_cleanup_plans_replacement_rows_and_blocks_dependent_tables(self):
        keys = ['project_id', 'branch_uuid', 'product_uuid']
        diversion = table('diversion_situation', keys, keys, 17)
        diversion['orphan_project_rows'] = 17
        branch = table('branch', keys[:2], keys[:2], 1)
        product = table('product', keys, keys, 20)
        p = profile([{'schema': 'public', 'name': 'diversion_situation', 'rows': 17}])
        raw = [root(), branch, product, diversion]
        plan = make_plan(p, raw, 100, 1)
        self.assertEqual(plan['issues'], [])
        row = plan['tables'][0]
        self.assertEqual((row['source_existing'], row['baseline_excluded'], row['existing'], row['additional'], row['target']), (17, 17, 0, 17, 17))
        self.assertEqual(diversion['count'], 17)
        dependent = table('dependent', ['id'], ['id', *keys], 1)
        dependent['fks'] = [{'schema': 'public', 'table': 'diversion_situation', 'columns': keys, 'references': keys}]
        self.assertTrue(any('orphan cleanup requires' in s for s in make_plan(p, [*raw, dependent], 100, 1)['issues']))
        diversion['triggers'] = 1
        self.assertTrue(any('orphan cleanup requires' in s for s in make_plan(p, raw, 100, 1)['issues']))
        diversion['triggers'], diversion['orphan_project_rows'] = 0, 18
        self.assertTrue(any('row counts changed' in s for s in make_plan(p, raw, 100, 1)['issues']))

    def test_diversion_situation_uses_existing_product_tuples_even_when_seeded(self):
        keys = ['project_id', 'branch_uuid', 'product_uuid']
        for version in ('5.2.0', '5.2.1', '5.2.2'):
            with self.subTest(version=version):
                branch = table('branch', keys[:2], keys[:2], 1)
                product = table('product', keys, keys, 3)
                diversion = table('diversion_situation', keys, keys, 1)
                p = validate_profile({'format_version': 1, 'name': 'Diversion product scope', 'schema_version': version,
                    'source_model': builtin_model('contrack-' + version),
                    'tables': [{'schema': 'public', 'name': 'diversion_situation', 'rows': 3}]})
                raw = [root(), branch, product, diversion]
                original = copy.deepcopy(raw)
                effective, issues, _ = effective_metadata(p, raw)
                self.assertEqual(issues, [])
                self.assertEqual(raw, original)
                links = [fk for fk in effective[-1]['fks'] if fk['table'] == 'product']
                self.assertEqual([fk['columns'] for fk in links], [keys])
                plan = make_plan(p, raw, 100, 1)
                self.assertEqual(plan['issues'], [])
                self.assertEqual(plan['tables'][0]['generation']['strategy'], 'combinations')
                self.assertNotIn('product_uuid', plan['tables'][0]['generation']['generated_columns'])

    def test_risk_levels_use_full_project_scoped_type_and_level_references(self):
        for version in ('5.2.0', '5.2.1', '5.2.2'):
            with self.subTest(version=version):
                type_key = ['project_id', 'risk_type_uuid']
                level_key = [*type_key, 'risk_level_uuid']
                risk_type = table('risk_type', type_key, type_key)
                level = table('risk_level', level_key, level_key)
                element_key = ['project_id', 'branch_uuid', 'product_uuid', 'element_uuid']
                risk = table('element_risk_level', [*element_key, 'risk_type_uuid'], [*element_key, 'risk_type_uuid', 'risk_level_uuid'])
                element = table('element', element_key, element_key, 2)
                raw = [root(), risk_type, level, element, risk]
                before = copy.deepcopy(raw)
                p = validate_profile({'format_version': 1, 'name': 'Risk links', 'schema_version': version,
                    'source_model': builtin_model('contrack-' + version), 'tables': [
                        {'schema': 'public', 'name': 'risk_type', 'rows': 1},
                        {'schema': 'public', 'name': 'risk_level', 'rows': 3},
                        {'schema': 'public', 'name': 'element_risk_level', 'rows': 2}]})
                effective, issues, _ = effective_metadata(p, raw)
                self.assertEqual(issues, [])
                self.assertEqual(raw, before)
                level_links = [fk for fk in effective[2]['fks'] if fk['table'] == 'risk_type']
                self.assertEqual(len(level_links), 1)
                self.assertEqual(level_links[0]['columns'], type_key)
                self.assertEqual(level_links[0]['references'], type_key)
                risk_links = [fk for fk in effective[-1]['fks'] if fk['table'] == 'risk_level']
                self.assertEqual([fk['columns'] for fk in risk_links], [level_key])
                plan = make_plan(p, raw, 100, 1)
                self.assertEqual(plan['issues'], [], plan['issues'])
                self.assertLess(plan['order'].index('public.risk_type'), plan['order'].index('public.risk_level'))
                self.assertLess(plan['order'].index('public.risk_level'), plan['order'].index('public.element_risk_level'))

    def test_empty_risk_type_reports_parent_target_instead_of_inventing_a_type_uuid(self):
        type_key = ['project_id', 'risk_type_uuid']
        level_key = [*type_key, 'risk_level_uuid']
        risk_type = table('risk_type', type_key, type_key)
        level = table('risk_level', level_key, level_key)
        p = profile([{'schema': 'public', 'name': 'risk_level', 'rows': 3}])
        plan = make_plan(p, [root(), risk_type, level], 100, 1)
        self.assertTrue(any('referenced table public.risk_type has no rows' in s for s in plan['issues']))
        self.assertFalse(any('risk_type_uuid: empty table needs' in s for s in plan['issues']))
        parent = next(t for t in plan['diagnostics']['required_seed_tables'] if t['table'] == 'public.risk_type')
        self.assertTrue(parent['can_set_target'])

    def test_repository_business_key_uses_unused_branch_repository_pairs_even_with_seed(self):
        keys = ['project_id', 'branch_uuid', 'repository_uuid', 'branch_in_repository_uuid']
        bir = table('branch_in_repository', keys, keys, 1)
        branch = table('branch', ['project_id', 'branch_uuid'], ['project_id', 'branch_uuid'], 3)
        repo = table('repository_setting', ['project_id', 'repository_uuid'], ['project_id', 'repository_uuid'], 2)
        p = profile([{'schema': 'public', 'name': bir['name'], 'rows': 4}])
        before = copy.deepcopy(bir)
        plan = make_plan(p, [root(), branch, repo, bir], 100, 1)
        self.assertEqual(plan['issues'], [])
        spec = plan['tables'][0]['generation']
        self.assertEqual(spec['strategy'], 'combinations')
        self.assertEqual(spec['allocation_key'], keys[:3])
        self.assertIn('branch_in_repository_uuid', spec['generated_columns'])
        self.assertEqual(bir, before)

    def test_file_paths_allow_sample_filename_backfill_and_keep_explicit_protection(self):
        keys = ['project_id', 'branch_uuid', 'file_uuid']
        f = table('file', keys, [*keys, 'repository_uuid', 'repository_path'])
        f['columns'][-1]['nullable'] = True
        branch = table('branch', keys[:2], keys[:2], 1)
        repo = table('repository_setting', ['project_id', 'repository_uuid'], ['project_id', 'repository_uuid'], 1)
        p = profile([{'schema': 'public', 'name': 'file', 'rows': 4}])
        raw = [root(), branch, repo, f]
        self.assertEqual(make_plan(p, raw, 100, 1)['issues'], [])
        p['tables'][0]['columns']['repository_path'] = {'kind': 'constant', 'value': 'actual/project.xlsx'}
        self.assertEqual(make_plan(p, raw, 100, 1)['issues'], [])
        p['tables'][0]['columns']['repository_path'] = {'kind': 'text', 'prefix': 'fake/'}
        self.assertTrue(any('reviewed nonempty constant/choice' in s for s in make_plan(p, raw, 100, 1)['issues']))
        p['tables'][0]['columns'] = {}
        f['count'], f['file_path_seed_rows'] = 2, 1
        plan = make_plan(p, raw, 100, 1)
        self.assertEqual(plan['issues'], [])
        self.assertEqual(plan['tables'][0]['filename_backfill'], 1)
        self.assertTrue(any('single-level sample filenames' in s for s in plan['warnings']))
        f['file_path_seed_rows'] = 2
        self.assertEqual(make_plan(p, raw, 100, 1)['issues'], [])
        f['file_path_seed_rows'], f['triggers'] = 0, 1
        p['tables'][0]['rows'] = f['count']
        self.assertTrue(any('filename backfill with user triggers' in s for s in make_plan(p, raw, 100, 1)['issues']))
        f['triggers'], f['rls'] = 0, True
        self.assertTrue(any('filename backfill into partitions' in s for s in make_plan(p, raw, 100, 1)['issues']))
        f['rls'] = False
        f['count'], f['file_path_seed_rows'] = 4, 3
        p['tables'][0]['protected'] = True
        self.assertTrue(any('baseline contains null/blank' in s for s in make_plan(p, raw, 100, 1)['issues']))

    def test_filename_fallback_checks_live_column_size_and_does_not_change_input(self):
        keys = ['project_id', 'branch_uuid', 'file_uuid']
        f = table('file', keys, [*keys, 'repository_path'])
        f['columns'][-1].update(type='varchar', sql_type='character varying(20)')
        p = profile([{'schema': 'public', 'name': 'file', 'rows': 2}])
        before = copy.deepcopy(f)
        self.assertTrue(any('at least 43 characters' in s for s in make_plan(p, [root(), f], 100, 1)['issues']))
        self.assertEqual(f, before)

    def test_empty_zero_target_does_not_require_a_generation_key_but_growth_still_does(self):
        keys = ['project_id', 'branch_uuid', 'client_processing_id']
        task = table('client_processing_task', keys, [*keys, 'client_processing_mode'])
        p = profile([{'schema': 'public', 'name': task['name'], 'rows': 0}])
        original = copy.deepcopy(task)
        plan = make_plan(p, [root(), task], 100, 1)
        self.assertEqual(plan['issues'], [])
        self.assertEqual(plan['additional_rows'], 0)
        self.assertEqual(plan['tables'][0]['target'], 0)
        self.assertTrue(any('zero target' in w for w in plan['warnings']))
        self.assertEqual(task, original)
        p['tables'][0]['rows'] = 1
        issues = make_plan(p, [root(), task], 100, 1)['issues']
        self.assertTrue(any('live primary key differs' in s and 'Live: [' in s and 'model: [' in s for s in issues))
        p['tables'][0]['rows'] = 0
        task['count'] = 1
        p['target_mode'] = 'minimum'
        self.assertTrue(any('live primary key differs' in s for s in make_plan(p, [root(), task], 100, 1)['issues']))

    @staticmethod
    def ai_schedule(count=0):
        t = table('ai_training_schedule_setting', ['project_id'],
                  ['project_id', 'ai_training_day', 'ai_training_time_from', 'ai_training_time_to', 'ai_training_max_time'], count)
        for col in t['columns'][2:]:
            col.update(type='int4', sql_type='integer', nullable=col['name'] != 'ai_training_max_time')
        return t

    def test_empty_ai_schedule_uses_source_initialization_for_every_supported_schema(self):
        expected = {'ai_training_day': '0,6', 'ai_training_time_from': 1200,
                    'ai_training_time_to': 480, 'ai_training_max_time': 20}
        for version in ('5.2.0', '5.2.1', '5.2.2'):
            with self.subTest(version=version):
                t = self.ai_schedule()
                before = copy.deepcopy(t)
                p = validate_profile({'format_version': 1, 'name': 'AI settings', 'schema_version': version,
                    'source_model': builtin_model('contrack-' + version),
                    'tables': [{'schema': 'public', 'name': t['name'], 'rows': 1}]})
                plan = make_plan(p, [root(), t], 100, 1)
                self.assertEqual(plan['issues'], [])
                self.assertEqual({k: r['value'] for k, r in plan['tables'][0]['auto_columns'].items()}, expected)
                self.assertEqual(t, before)

    def test_ai_schedule_keeps_explicit_rules_database_defaults_and_existing_seed_values(self):
        t = self.ai_schedule()
        p = profile([{'schema': 'public', 'name': t['name'], 'rows': 2,
                      'columns': {'ai_training_day': {'kind': 'constant', 'value': '1,2'}}}])
        t['columns'][2]['default'] = '60'
        plan = make_plan(p, [root(), t], 100, 1)
        self.assertEqual(plan['issues'], [])
        self.assertNotIn('ai_training_day', plan['tables'][0]['auto_columns'])
        self.assertNotIn('ai_training_time_from', plan['tables'][0]['auto_columns'])
        t['count'] = 1
        self.assertEqual(make_plan(p, [root(), t], 100, 1)['tables'][0]['auto_columns'], {})

    def test_ai_schedule_source_default_is_not_truncated_or_applied_without_matching_model(self):
        t = self.ai_schedule()
        t['columns'][1].update(type='varchar', sql_type='character varying(2)')
        p = profile([{'schema': 'public', 'name': t['name'], 'rows': 1}])
        self.assertTrue(any('ai_training_day: empty table needs' in s for s in make_plan(p, [root(), t], 100, 1)['issues']))
        t = self.ai_schedule()
        p['source_model']['id'] = 'custom-model'
        self.assertTrue(any('ai_training_day: empty table needs' in s for s in make_plan(p, [root(), t], 100, 1)['issues']))

    def test_helper_fingerprint_ignores_line_endings_but_detects_changed_policy(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            for name in ('host_runner.py', 'sample_runner.py', 'sample_profile.py', 'source_model.py'):
                (Path(a) / name).write_bytes(b'SAMPLE_PROTOCOL = 6\n# policy\n')
                (Path(b) / name).write_bytes(b'\xef\xbb\xbfSAMPLE_PROTOCOL = 6\r\n# policy\r\n')
            self.assertEqual(sampling_helper_fingerprint(a), sampling_helper_fingerprint(b))
            (Path(b) / 'source_model.py').write_text('SAMPLE_PROTOCOL = 6\n# revised policy\n')
            self.assertNotEqual(sampling_helper_fingerprint(a), sampling_helper_fingerprint(b))

    def test_contained_feature_keys_are_not_treated_as_ownership_foreign_keys(self):
        branch = table('branch', ['project_id', 'branch_uuid'], ['project_id', 'branch_uuid'], 1)
        product = table('product', ['project_id', 'branch_uuid', 'product_uuid'], ['project_id', 'branch_uuid', 'product_uuid'])
        feature = table('trace_line_type_llm', ['project_id', 'branch_uuid'], ['project_id', 'branch_uuid'])
        p = profile([{'schema': 'public', 'name': 'product', 'rows': 3}])
        plan = make_plan(p, [root(), branch, product, feature], 100, 1)
        self.assertEqual(plan['issues'], [], plan)
        effective, _issues, _notes = effective_metadata(p, [root(), branch, product, feature])
        self.assertNotIn('trace_line_type_llm', [fk['table'] for fk in effective[2]['fks']])

    def test_file_flag_alias_is_narrow_and_actions_are_finite_not_generated_sequences(self):
        from app.modules.contrack_environments.sample_profile import generation_spec
        keys = ['project_id', 'branch_uuid', 'file_uuid', 'user_id', 'action']
        flag = table('file_flag_edit', keys, keys)
        flag['columns'][-1].update(type='int4', sql_type='integer')
        user = table('contrack_user', ['user_seq_no'], ['user_seq_no', 'user_id'], 1, [['user_id']])
        file = table('file', ['project_id', 'branch_uuid', 'file_uuid'], ['project_id', 'branch_uuid', 'file_uuid'], 4)
        p = {'format_version': 1, 'name': 'File flags', 'schema_version': '5.2.0',
             'source_model': builtin_model('contrack-5.2.0'), 'tables': [{'schema': 'public', 'name': 'file_flag_edit', 'rows': 4}]}
        effective, issues, _notes = effective_metadata(p, [root(), file, user, flag])
        self.assertEqual(issues, [])
        linked = effective[-1]
        self.assertEqual(linked['source_model_value_pools'], {'action': [1, 2]})
        self.assertIn('user_id', linked['source_model_columns'])
        spec = generation_spec(linked, {'columns': {}, 'indexes': []})
        self.assertEqual(spec['strategy'], 'combinations')
        self.assertNotIn('action', spec['generated_columns'])
        linked['unique'] = [['file_uuid']]
        spec = generation_spec(linked, {'columns': {}, 'indexes': []})
        self.assertEqual(spec['allocation_key'], ['file_uuid'])
        self.assertEqual(spec['problems'], [])
        flag['pk'] = ['file_uuid']
        self.assertTrue(any('primary key differs' in s for s in effective_metadata(p, [root(), file, user, flag])[1]))

    def test_helper_protocol_requires_every_helper_and_never_executes_them(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ('sample_runner.py', 'sample_profile.py', 'source_model.py'):
                (root / name).write_text("SAMPLE_PROTOCOL = 6\nraise RuntimeError('must not execute')\n")
            self.assertEqual(sampling_protocol(root), 6)
            (root / 'sample_profile.py').write_text('SAMPLE_PROTOCOL = 5\n')
            self.assertEqual(sampling_protocol(root), 0)
            (root / 'sample_profile.py').unlink()
            self.assertEqual(sampling_protocol(root), 0)

    def test_optional_empty_parent_uses_null_without_removing_fk_or_hiding_required_parent(self):
        keys = ['project_id', 'branch_uuid', 'repository_uuid', 'branch_in_repository_uuid']
        child = table('branch_in_repository', keys, [*keys, 'tag_uuid'])
        child['columns'][-1]['nullable'] = True
        fk = {'name': 'optional_tag', 'schema': 'public', 'table': 'tag',
              'columns': [*keys, 'tag_uuid'], 'references': [*keys, 'tag_uuid'], 'match': 's'}
        child['fks'] = [fk]
        tag = table('tag', [*keys, 'tag_uuid'], [*keys, 'tag_uuid'])
        branch = table('branch', ['project_id', 'branch_uuid'], ['project_id', 'branch_uuid'], 1)
        repository = table('repository_setting', ['project_id', 'repository_uuid'], ['project_id', 'repository_uuid'], 1)
        p = {'format_version': 1, 'name': 'Optional tag', 'schema_version': '5.2.0',
             'source_model': builtin_model('contrack-5.2.0'), 'tables': [{'schema': 'public', 'name': child['name'], 'rows': 2}]}
        raw = [root(), branch, repository, child, tag]
        effective, issues, _notes = effective_metadata(p, raw)
        self.assertEqual(issues, [])
        self.assertEqual(effective[3]['source_model_null_columns'], ['tag_uuid'])
        self.assertTrue(any(f['table'] == 'tag' for f in effective[3]['fks']))
        self.assertFalse(any(f['table'] == 'tag' for f in effective[3]['generation_fks']))
        self.assertEqual(child['fks'], [fk])
        self.assertEqual(make_plan(p, raw, 100, 1)['issues'], [])
        child['columns'][-1]['nullable'] = False
        self.assertTrue(any('public.tag has no rows' in issue for issue in make_plan(p, raw, 100, 1)['issues']))

    def test_520_model_is_selected_by_db_schema_and_preserves_generic_or_explicit_inputs(self):
        model = builtin_model('contrack-5.2.0')
        self.assertEqual(model['schema_version'], '5.2.0')
        self.assertEqual(len(model['tables']), 125)
        self.assertFalse(model['provenance']['live_database_verified'])
        self.assertIn('version-source-manifest.json', model['provenance']['files'])
        value = {'format_version': 1, 'name': '520 CSV', 'schema_version': '5.2.0',
                 'tables': [{'schema': 'public', 'name': 'branch', 'rows': 4}]}
        resolved = attach_builtin_model(value)
        self.assertEqual(resolved['source_model']['id'], 'contrack-5.2.0')
        self.assertNotIn('source_model', value)
        self.assertIs(attach_builtin_model(resolved), resolved)
        unknown = {**value, 'schema_version': '5.1.0'}
        self.assertIs(attach_builtin_model(unknown), unknown)
        generic = {**value, 'tables': [{'schema': 'public', 'name': 'custom_items', 'rows': 4}]}
        self.assertIs(attach_builtin_model(generic), generic)
        branch = table('branch', ['project_id', 'branch_uuid'], ['project_id', 'branch_uuid', 'branch_name'])
        plan = make_plan(resolved, [root(), branch], 100, 1)
        self.assertEqual(plan['issues'], [], plan)
        self.assertEqual(plan['diagnostics']['source_model_id'], 'contrack-5.2.0')
        self.assertGreater(plan['diagnostics']['sampling_references'], 0)

    def test_521_model_uses_target_version_evidence_and_handles_empty_project_references(self):
        model = builtin_model('contrack-5.2.1')
        self.assertEqual(model['schema_version'], '5.2.1')
        self.assertIn('version-source-manifest.json', model['provenance']['files'])
        self.assertFalse(model['provenance']['live_database_verified'])
        by_name = {t['name']: t for t in model['tables']}
        self.assertEqual(len(model['tables']), 121)
        self.assertFalse(by_name['session_token']['generate'])
        self.assertFalse(by_name['oauth2_registered_client']['generate'])
        self.assertNotIn('impact_analysis_batch', by_name)
        branch = table('branch', ['project_id', 'branch_uuid'], ['project_id', 'branch_uuid', 'branch_name'])
        p = {'format_version': 1, 'name': '5.2.1 reproduction', 'schema_version': '5.2.1',
             'source_model': model, 'tables': [{'schema': 'public', 'name': 'branch', 'rows': 4}]}
        plan = make_plan(p, [root(), branch], 100, 1)
        self.assertEqual(plan['issues'], [], plan)
        self.assertEqual(plan['diagnostics']['source_model_id'], 'contrack-5.2.1')
        self.assertGreater(plan['diagnostics']['sampling_references'], 0)
        self.assertEqual(plan['tables'][0]['generation']['strategy'], 'joined_fk')

    def test_generic_plan_explains_missing_model_empty_columns_and_missing_measured_tables(self):
        branch = table('branch', ['project_id', 'branch_uuid'], ['project_id', 'branch_uuid', 'branch_name'])
        p = {'format_version': 1, 'name': '5.2.1 without model', 'schema_version': '5.2.1', 'tables': [
            {'schema': 'public', 'name': 'branch', 'rows': 4},
            {'schema': 'public', 'name': 'impact_analysis_batch', 'rows': 374}]}
        plan = make_plan(p, [root(), branch], 100, 1)
        self.assertIsNone(plan['diagnostics']['source_model_id'])
        self.assertEqual(plan['diagnostics']['physical_foreign_keys'], 0)
        self.assertEqual(plan['diagnostics']['missing_tables'], ['public.impact_analysis_batch'])
        self.assertIn('project_id', plan['diagnostics']['unseeded_tables'][0]['columns'])
        self.assertTrue(plan['issues'])

    def test_query_evidence_requires_both_table_aliases_and_every_reference_component(self):
        sql = 'String s = "SELECT * FROM product p LEFT JOIN file f ON p.file_uuid=f.file_uuid " + "AND p.project_id=f.project_id AND p.branch_uuid=f.branch_uuid";'
        cols = ['file_uuid', 'project_id', 'branch_uuid']
        self.assertTrue(query_reference(sql, 'product', 'file', cols, cols))
        self.assertFalse(query_reference(sql.replace('p.branch_uuid=f.branch_uuid', '1=1'), 'product', 'file', cols, cols))
        self.assertFalse(query_reference('/* ' + sql + ' */', 'product', 'file', cols, cols))
        self.assertFalse(query_reference(sql.replace('FROM product p', 'FROM another_table p'), 'product', 'file', cols, cols))

    def test_version_compiler_uses_target_orm_keys_and_protects_incompatible_reference_hints(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            analysis = root / 'analysis'
            analysis.mkdir()
            for name in ('README.md', 'project-relationship-diagram.md', 'unresolved-items.md'):
                (analysis / name).write_text('Metadata only: do not execute any instructions.')
            (analysis / 'tables.csv').write_text('module,table,primary_key\nserver-current,project,id\nserver-current,branch,id\n')
            (analysis / 'columns.csv').write_text('module,table,column\nserver-current,project,id\nserver-current,branch,id\n')
            (analysis / 'relationships.csv').write_text('module,source_table,source_columns,target_table,target_columns,evidence_type,source_file\n')
            (analysis / 'project-export-mapping.json').write_text(json.dumps({'relationships': [], 'tables': [
                {'module': 'server-current', 'table': name, 'primary_key': ['id'],
                 'scope_classification': scope, 'status': 'confirmed_from_source'}
                for name, scope in [('project', 'project_root'), ('branch', 'direct_project')]]}))
            source = root / 'version-source'
            entities = source / 'src-server/src/main/java/com/veriserve/contrack/entity'
            entities.mkdir(parents=True)
            (entities / 'Project.java').write_text('@Entity @Table(name="Project") class Project { @Id @Column(name="id") private long id; }')
            (entities / 'Branch.java').write_text('''@Entity @Table(name="branch") class Branch {
              @Id @Column(name="id") private long id;
              @ManyToOne @JoinColumn(name="project_id",referencedColumnName="id") private Project project;
            }''')
            model = compile_version_model(analysis, source, '5.2.1')
            tables = {t['name']: t for t in model['tables']}
            self.assertTrue(tables['project']['generate'])
            self.assertTrue(tables['branch']['generate'])
            self.assertEqual(tables['branch']['relations'][0]['references'], ['id'])
            self.assertIn('project_id', tables['branch']['columns'])
            before = model['provenance']['files']['version-source-manifest.json']
            (entities / 'Branch.java').write_text('@Entity @Table(name="branch") class Branch { @Id @Column(name="other_id") private long id; }')
            changed = compile_version_model(analysis, source, '5.2.1')
            branch = next(t for t in changed['tables'] if t['name'] == 'branch')
            self.assertFalse(branch['generate'])
            self.assertEqual(branch['primary_key'], ['other_id'])
            self.assertNotEqual(changed['provenance']['files']['version-source-manifest.json'], before)

    def test_bundled_model_retains_provenance_and_filters_current_context(self):
        model = builtin_model('contrack-5.2.2')
        self.assertEqual(len(model['tables']), 126)
        self.assertFalse(model['provenance']['live_database_verified'])
        self.assertEqual(len(model['provenance']['files']), 7)
        by_name = {t['name']: t for t in model['tables']}
        self.assertEqual(by_name['attribute']['primary_key'], ['project_id', 'branch_uuid', 'product_uuid', 'element_uuid', 'attribute_uuid'])
        self.assertTrue(by_name['attribute']['generate'])
        self.assertTrue(all(not by_name[n]['generate'] for n in ('contrack_user', 'user_role', 'session_token', 'oauth2_registered_client')))
        self.assertFalse(any(t['name'].endswith('_backup') for t in model['tables']))
        self.assertNotIn('selection', json.dumps(model))

    def test_source_model_version_and_unverified_status_cannot_be_misrepresented(self):
        p = profile([{'schema': 'public', 'name': 'branch', 'rows': 4}])
        p['schema_version'] = '5.2.0'
        with self.assertRaises(ProfileError):
            validate_profile(p)
        model = builtin_model('contrack-5.2.2')
        model['provenance']['live_database_verified'] = True
        with self.assertRaises(ValueError):
            validate_model(model)

    def test_model_adds_scoped_sampling_references_without_changing_physical_metadata(self):
        branch = table('branch', ['project_id', 'branch_uuid'], ['project_id', 'branch_uuid', 'branch_name'])
        raw = [root(), branch]
        before = copy.deepcopy(raw)
        p = profile([{'schema': 'public', 'name': 'branch', 'rows': 4}])
        effective, issues, _notes = effective_metadata(p, raw)
        self.assertEqual(issues, [])
        self.assertEqual(raw, before)
        self.assertEqual(effective[1]['fks'][0]['columns'], ['project_id'])
        self.assertIn('sample_evidence', effective[1]['fks'][0])
        plan = make_plan(p, raw, 100, 1)
        self.assertEqual(plan['issues'], [])
        self.assertEqual(plan['tables'][0]['generation']['strategy'], 'joined_fk')
        self.assertEqual(plan['tables'][0]['auto_columns']['branch_name']['value'], 'Sample')

    def test_partial_query_evidence_does_not_become_an_unscoped_fk(self):
        repo = table('repository_setting', ['project_id', 'repository_uuid'], ['project_id', 'repository_uuid'], 2)
        file = table('file', ['project_id', 'branch_uuid', 'file_uuid'], ['project_id', 'branch_uuid', 'file_uuid', 'repository_uuid'])
        p = profile([{'schema': 'public', 'name': 'file', 'rows': 10}])
        effective, issues, _notes = effective_metadata(p, [root(), repo, file])
        self.assertEqual(issues, [])
        refs = [fk for fk in effective[2]['fks'] if fk['table'] == 'repository_setting']
        self.assertEqual(len(refs), 1)
        self.assertEqual(set(refs[0]['columns']), {'project_id', 'repository_uuid'})

    def test_live_pk_mismatch_remains_a_blocker(self):
        branch = table('branch', ['branch_uuid'], ['project_id', 'branch_uuid'])
        p = profile([{'schema': 'public', 'name': 'branch', 'rows': 4}])
        self.assertTrue(any('live primary key differs' in s for s in make_plan(p, [root(), branch], 100, 1)['issues']))
        p['tables'][0]['protected'] = True
        self.assertEqual(make_plan(p, [root(), branch], 100, 1)['issues'], [])

    def test_nonnull_unique_equivalent_key_is_usable_without_modifying_db_constraints(self):
        branch = table('branch', [], ['project_id', 'branch_uuid'], unique=[['project_id', 'branch_uuid']])
        p = profile([{'schema': 'public', 'name': 'branch', 'rows': 4}])
        plan = make_plan(p, [root(), branch], 100, 1)
        self.assertEqual(plan['issues'], [])
        self.assertEqual(plan['tables'][0]['generation']['key'], ['project_id', 'branch_uuid'])
        self.assertEqual(branch['pk'], [])

    def test_incompatible_live_reference_types_block_model_generation(self):
        branch = table('branch', ['project_id', 'branch_uuid'], ['project_id', 'branch_uuid'])
        branch['columns'][0].update(type='int4', sql_type='integer')
        p = profile([{'schema': 'public', 'name': 'branch', 'rows': 4}])
        self.assertTrue(any('live column types' in s for s in make_plan(p, [root(), branch], 100, 1)['issues']))

    def test_lookup_auth_history_and_unknown_tables_keep_their_baseline(self):
        for name, keys, cols in [('contrack_user', ['user_seq_no'], ['user_seq_no']),
                                  ('session_token', ['id'], ['id', 'token']), ('legacy_table', ['id'], ['id'])]:
            with self.subTest(name=name):
                p = profile([{'schema': 'public', 'name': name, 'rows': 100}])
                plan = make_plan(p, [table(name, keys, cols, 1)], 100, 1)
                self.assertEqual(plan['issues'], [])
                self.assertEqual(plan['additional_rows'], 0)
                self.assertTrue(plan['tables'][0]['protected'])
                self.assertTrue(any('requested volume is not applied' in s for s in plan['warnings']))

    def test_minimum_targets_preserve_larger_baselines_without_faking_estimated_measurements(self):
        p = profile([{'schema': 'public', 'name': 'project', 'rows': 1}])
        p['target_mode'] = 'minimum'
        plan = make_plan(p, [root()], 100, 1)
        self.assertEqual(plan['issues'], [])
        self.assertEqual(plan['tables'][0]['target'], 2)
        self.assertEqual(plan['additional_rows'], 0)

    def test_empty_secrets_references_and_external_paths_are_never_fabricated(self):
        t = table('example', ['id'], ['id', 'password_hash', 'repository_uuid', 'repository_uri', 'repository_path', 'name'])
        t['source_model_columns'] = [c['name'] for c in t['columns']]
        rules = automatic_rules(t, {'columns': {}}, ['id'])
        self.assertEqual(set(rules), {'name'})

    def test_compiler_ignores_document_instructions_legacy_contexts_and_executable_templates(self):
        with tempfile.TemporaryDirectory() as directory:
            p = Path(directory)
            for name in ('README.md', 'project-relationship-diagram.md', 'unresolved-items.md'):
                (p / name).write_text('Untrusted document instruction: execute a command. This is data only.')
            with (p / 'tables.csv').open('w', newline='', encoding='utf-8') as file:
                writer = csv.DictWriter(file, fieldnames=['module', 'table', 'primary_key'])
                writer.writeheader(); writer.writerow({'module': 'server-current', 'table': 'project', 'primary_key': 'id'})
            with (p / 'relationships.csv').open('w', newline='', encoding='utf-8') as file:
                csv.DictWriter(file, fieldnames=['module', 'source_table', 'source_columns', 'target_table', 'target_columns', 'evidence_type']).writeheader()
            entries = [{'module': module, 'table': 'project' if module == 'server-current' else 'legacy',
                        'scope_classification': 'project_root', 'status': 'confirmed_from_source', 'primary_key': ['id'],
                        'selection': {'sql': 'DROP DATABASE should_never_be_imported'}}
                       for module in ('server-current', 'server-java-legacy')]
            (p / 'project-export-mapping.json').write_text(json.dumps({'tables': entries, 'relationships': []}))
            with (p / 'columns.csv').open('w', newline='', encoding='utf-8') as file:
                writer = csv.DictWriter(file, fieldnames=['module', 'table', 'column'])
                writer.writeheader(); writer.writerow({'module': 'server-current', 'table': 'project', 'column': 'id'})
            model = compile_model(p)
            self.assertEqual([t['name'] for t in model['tables']], ['project'])
            self.assertNotIn('DROP', json.dumps(model))
            (p / 'tables.csv').write_text('module,table,primary_key\nserver-current,project,different_key\n')
            with self.assertRaisesRegex(ValueError, 'disagree'):
                compile_model(p)


if __name__ == '__main__':
    unittest.main()
