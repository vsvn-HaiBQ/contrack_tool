import copy
import csv
import json
from pathlib import Path
import tempfile
import unittest

from app.modules.contrack_environments.sample_profile import ProfileError, make_plan, validate_profile
from app.modules.contrack_environments.source_model import automatic_rules, builtin_model, compile_model, effective_metadata, validate_model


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
