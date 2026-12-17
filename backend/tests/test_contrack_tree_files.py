"""Tree-files projection tests use synthetic UUID labels, never customer records."""
import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.modules.contrack_environments.sample_profile import fingerprint, make_plan, table_key, validate_profile
from app.modules.contrack_environments.sample_runner import SampleRunner, SCHEMA_SQL, TreeFilesError, tree_files_diagnostic
from app.modules.contrack_environments.source_model import builtin_model, effective_metadata
import test_contrack_data_samples as workflows
import test_contrack_data_samples_sql as sql_checks
from test_contrack_source_model import root, table


def recipe():
    return validate_profile({'format_version': 1, 'name': 'Tree mapping', 'schema_version': '5.2.0',
        'source_model': builtin_model('contrack-5.2.0'), 'target_mode': 'minimum',
        'tables': [{'schema': 'public', 'name': 'tree', 'rows': 6}],
        'distribution': {'version': 1,
            'measurements': [{'schema': 'public', 'name': 'tree', 'scope': 'branch', 'project': 'source', 'branch': 'branch', 'rows': 6}],
            'mappings': [{'project': 'source', 'branch': 'branch', 'target_project': 'p1', 'target_branch': 'b1'}]}})


class TreeFilesPlanTests(unittest.TestCase):
    def test_tree_allocation_uses_product_keys_and_does_not_enforce_cross_tag_uniqueness_on_baseline(self):
        keys = ['project_id', 'branch_uuid', 'product_uuid']
        raw = [root(), table('branch', keys[:2], keys[:2], 1),
            table('file', ['project_id', 'branch_uuid', 'file_uuid'], ['project_id', 'branch_uuid', 'file_uuid', 'repository_uuid'], 2),
            table('product', keys, [*keys, 'file_uuid'], 3),
            table('product_domain', ['project_id', 'product_domain_uuid'], ['project_id', 'product_domain_uuid'], 2),
            table('tree', ['project_id', 'branch_uuid', 'domain_uuid', 'tree_uuid'],
                ['project_id', 'branch_uuid', 'domain_uuid', 'tree_uuid', 'product_uuid', 'file_uuid', 'repository_uuid', 'tag_uuid'])]
        raw[-1]['columns'][-1]['nullable'] = True
        where = {'project_id': 'p1', 'branch_uuid': 'b1'}
        data = {'contexts': [], 'issues': [], 'counts': {fingerprint(where): {table_key(t): t['count'] for t in raw}},
                'tree_allocations': {fingerprint(where): {'public.tree': 0}}}
        p = recipe(); original = copy.deepcopy(p)
        plan = make_plan(p, raw, 100, 1, scope_data=data)
        self.assertEqual(plan['issues'], [], plan['issues'])
        entry = plan['tables'][0]['scope_targets'][0]
        self.assertEqual((entry['rows'], entry['target'], entry['additional']), (6, 3, 3))
        self.assertEqual(entry['generation']['strategy'], 'combinations')
        self.assertEqual(entry['generation']['allocation_key'], keys)
        self.assertEqual(plan['profile'], original)
        modeled, issues, _ = effective_metadata(p, raw)
        self.assertEqual(issues, [])
        tree = modeled[-1]
        self.assertNotIn('source_model_unique_groups', tree)
        self.assertIn('tag_uuid', tree['source_model_null_columns'])
        composite = [fk for fk in tree['generation_fks'] if fk.get('sample_evidence') == 'tree_product_file_policy']
        self.assertEqual({tuple(fk['columns']) for fk in composite},
                         {(*keys, 'file_uuid'), ('project_id', 'branch_uuid', 'file_uuid', 'repository_uuid')})
        self.assertFalse(any(fk.get('sample_evidence') == 'tree_product_file_policy' for fk in tree['fks']))

    def test_job_retains_audit_and_blocks_activation_before_server_changes(self):
        fixture = workflows.SampleWorkflowTests('test_required_parent_targets_create_a_reviewable_recipe_keep_measurements_and_reload_selection')
        fixture.setUp(); self.addCleanup(fixture.doCleanups)
        built = fixture.build()
        runner = SampleRunner(fixture.host)
        directory, dataset = runner.dataset(built['run_id'])
        report = {'table': 'public.tree', 'where': {'project_id': 'demo', 'branch_uuid': 'branch'},
            'same_tag_duplicates': [{'product_uuid': 'duplicate-product'}], 'user_tag_duplicates': [],
            'unfiltered_duplicates': [{'product_uuid': 'duplicate-product'}], 'current_mapping_conflicts': [], 'blocking': True}
        with patch.object(runner, 'audit_tree_files', return_value=[report]):
            with self.assertRaises(TreeFilesError) as caught:
                runner.activate(directory, dataset, lambda *_: None)
        self.assertIn('duplicate-product', tree_files_diagnostic(caught.exception))
        self.assertNotIn('stop', fixture.host.calls)
        self.assertEqual(fixture.s.runtime.get_current_environment(), fixture.original)
        imported = fixture.s.import_profile(workflows.profile(), 'user')
        with patch.object(SampleRunner, 'audit_tree_files', return_value=[report]):
            preview = fixture.action('preview', {'profile_id': imported['id'], 'scale': 100, 'seed': 1})
        self.assertEqual(preview['status'], 'SUCCESS')
        self.assertTrue(any('duplicate-product' in issue for issue in preview['result']['plan']['issues']))
        saved = json.loads((fixture.s.job_dir(preview['run_id']) / 'tree-files-audit.json').read_text(encoding='utf-8'))
        self.assertEqual(saved[0]['same_tag_duplicates'][0]['product_uuid'], 'duplicate-product')


SETUP = '''
CREATE TABLE project(project_seq_no bigint PRIMARY KEY,project_id text NOT NULL UNIQUE);
INSERT INTO project VALUES(1,'p1'),(2,'p2');
CREATE TABLE branch(project_id text,branch_uuid text,PRIMARY KEY(project_id,branch_uuid));
INSERT INTO branch VALUES('p1','b1'),('p1','b2'),('p2','b1');
CREATE TABLE repository_setting(project_id text,repository_uuid text,PRIMARY KEY(project_id,repository_uuid));
INSERT INTO repository_setting VALUES('p1','r1'),('p1','r2'),('p2','r1');
CREATE TABLE branch_in_repository(project_id text,branch_uuid text,repository_uuid text,branch_in_repository_uuid text,tag_uuid text,
 PRIMARY KEY(project_id,branch_uuid,repository_uuid,branch_in_repository_uuid));
INSERT INTO branch_in_repository VALUES('p1','b1','r1','bir1',NULL),('p1','b1','r2','bir2',NULL),('p1','b2','r1','other',NULL),('p2','b1','r1','other',NULL);
CREATE TABLE user_tag(user_id text,project_id text,branch_uuid text,repository_uuid text,branch_in_repository_uuid text,tag_uuid text,
 PRIMARY KEY(user_id,project_id,branch_uuid,repository_uuid,branch_in_repository_uuid));
CREATE TABLE file(project_id text,branch_uuid text,file_uuid text,repository_uuid text,repository_path text,created_at timestamp DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(project_id,branch_uuid,file_uuid));
INSERT INTO file(project_id,branch_uuid,file_uuid,repository_uuid,repository_path) VALUES
 ('p1','b1','f1','r1','one.dat'),('p1','b1','f2','r2','two.dat'),('p1','b2','f1','r1','other.dat'),('p2','b1','f1','r1','other.dat');
CREATE TABLE product(project_id text,branch_uuid text,product_uuid text,file_uuid text,PRIMARY KEY(project_id,branch_uuid,product_uuid),
 FOREIGN KEY(project_id,branch_uuid,file_uuid) REFERENCES file(project_id,branch_uuid,file_uuid));
INSERT INTO product VALUES('p1','b1','pr1','f1'),('p1','b1','pr2','f1'),('p1','b1','pr3','f2'),('p1','b2','pr1','f1'),('p2','b1','pr1','f1');
CREATE TABLE product_domain(project_id text,product_domain_uuid text,PRIMARY KEY(project_id,product_domain_uuid));
INSERT INTO product_domain VALUES('p1','d1'),('p1','d2'),('p2','d1');
CREATE TABLE tree(project_id text,branch_uuid text,domain_uuid text,tree_uuid text,product_uuid text,file_uuid text,repository_uuid text,tag_uuid text,
 PRIMARY KEY(project_id,branch_uuid,domain_uuid,tree_uuid));
'''


@unittest.skipUnless(os.getenv('CT_SAMPLE_SQL_ENGINE'), 'Set CT_SAMPLE_SQL_ENGINE for embedded PostgreSQL')
class TreeFilesSQLTests(unittest.TestCase):
    engine = sql_checks.NativeSQLTests.engine

    def metadata(self, setup=SETUP, tree_count=0):
        raw = json.loads(next(iter(self.engine(SCHEMA_SQL, setup=setup)[0].values())))
        for t in raw:
            t['count'] = {'project': 2, 'branch': 3, 'repository_setting': 3, 'branch_in_repository': 4,
                'user_tag': 0, 'file': 4, 'product': 5, 'product_domain': 3, 'tree': tree_count}[t['name']]
        return raw

    def report(self, setup):
        raw = self.metadata(setup)
        catalog = {table_key(t): t for t in raw}
        query = SampleRunner.tree_files_audit_query(catalog['public.tree'], catalog['public.file'], catalog,
                                                   {'project_id': 'p1', 'branch_uuid': 'b1'})
        return json.loads(next(iter(self.engine(query, setup=setup)[0].values())))

    def test_distinct_does_not_hide_same_product_tree_rows_and_scope_filters_are_exact(self):
        setup = SETUP + '''
        INSERT INTO tree VALUES('p1','b1','d1','t1','pr1','f1','r1',NULL),('p1','b1','d2','t2','pr1','f1','r1',NULL),
          ('p1','b2','d1','outside1','pr2','f1','r1',NULL),('p1','b2','d2','outside2','pr2','f1','r1',NULL);
        '''
        report = self.report(setup)
        self.assertEqual([r['product_uuid'] for r in report['unfiltered_duplicates']], ['pr1'])
        self.assertEqual(report['unfiltered_duplicates'][0]['response_rows'], 2)
        self.assertEqual([r['product_uuid'] for r in report['same_tag_duplicates']], ['pr1'])
        self.assertEqual(len(report['user_tag_duplicates']), 1)
        self.assertEqual({r['tree_uuid'] for r in report['bindings']}, {'t1', 't2'})

    def test_legitimate_tag_versions_remain_distinct_and_multi_tag_selection_exposes_query_ambiguity(self):
        setup = SETUP + '''
        INSERT INTO tree VALUES('p1','b1','d1','tag-a-tree','pr1','f1','r1','tag-a'),('p1','b1','d1','tag-b-tree','pr1','f1','r1','tag-b');
        INSERT INTO user_tag VALUES('alice','p1','b1','r1','bir1','tag-a');
        '''
        report = self.report(setup)
        self.assertEqual(len(report['unfiltered_duplicates']), 1)
        self.assertEqual(report['same_tag_duplicates'], [])
        self.assertEqual(report['user_tag_duplicates'], [])
        ambiguous = setup + '''
        INSERT INTO branch_in_repository VALUES('p1','b1','r1','tag-branch','tag-b');
        INSERT INTO user_tag VALUES('alice','p1','b1','r1','tag-branch','tag-b');
        '''
        report = self.report(ambiguous)
        self.assertEqual(report['user_tag_duplicates'], [{'user_id': 'alice','project_id': 'p1','branch_uuid': 'b1','product_uuid': 'pr1','response_rows': 2}])
        self.assertEqual({r['branch_in_repository_uuid'] for r in report['user_tag_selections']}, {'bir1', 'tag-branch'})
        self.assertFalse(report['selection_join_includes_branch_in_repository_uuid'])
        self.assertEqual(self.engine('SELECT count(*)::int AS preserved FROM tree', setup=ambiguous), [{'preserved': 2}])

    def test_current_mapping_conflicts_report_actual_product_file_and_repository_values(self):
        report = self.report(SETUP + "INSERT INTO tree VALUES('p1','b1','d1','wrong-map','pr1','f2','r1',NULL)")
        conflict = report['current_mapping_conflicts'][0]
        self.assertEqual((conflict['product_uuid'], conflict['file_uuid'], conflict['product_file_uuid']), ('pr1','f2','f1'))
        self.assertEqual((conflict['repository_uuid'], conflict['tree_repository_uuid']), ('r2', 'r1'))

    def test_build_allocates_unused_products_with_coherent_file_repo_and_preserves_multi_product_files(self):
        raw = self.metadata()
        profile = recipe()
        writes = []
        with tempfile.TemporaryDirectory() as directory:
            runner = SampleRunner(SimpleNamespace(root=Path(directory), layout={'runs': 'runs'}, config={}))
            def execute(_db, query):
                if ' INSERT INTO ' in query:
                    writes.append(query); return ''
                value = next(iter(self.engine(query, writes, SETUP)[0].values()))
                return 't' if value is True else 'f' if value is False else str(value)
            runner.sql = execute
            scope = runner.inspect_scopes('source', profile, raw)
            plan = make_plan(profile, raw, 100, 1, scope_data=scope)
            self.assertEqual(plan['issues'], [], plan['issues'])
            self.assertEqual(plan['tables'][0]['scope_targets'][0]['target'], 3)
            modeled, issues, _ = effective_metadata(profile, raw)
            self.assertEqual(issues, [])
            catalog = {table_key(t): t for t in modeled}
            runner.generate_table('ct_ds_tree', catalog['public.tree'], plan['tables'][0], catalog, 1)
            reports = runner.audit_tree_files('ct_ds_tree', plan, catalog)
            self.assertFalse(reports[0]['blocking'], reports)
            self.assertEqual(reports[0]['unfiltered_duplicates'], [])
            built = copy.deepcopy(raw)
            next(t for t in built if t['name'] == 'tree')['count'] = 3
            runner.inspect = lambda _db: copy.deepcopy(built)
            validation = runner.validate_database('ct_ds_tree', {'plan': plan, 'built_schema': runner.schema_hash(built)})
            self.assertFalse(validation['tree_files_audit'][0]['blocking'])
        self.assertEqual(self.engine('''SELECT count(*)::int AS rows,count(DISTINCT product_uuid)::int AS products,
            count(*) FILTER(WHERE file_uuid='f1')::int AS products_in_one_file,
            count(*) FILTER(WHERE tag_uuid IS NOT NULL)::int AS tagged FROM tree''', writes, SETUP),
            [{'rows': 3, 'products': 3, 'products_in_one_file': 2, 'tagged': 0}])
        self.assertEqual(self.engine('SELECT product_uuid,file_uuid FROM product ORDER BY project_id,branch_uuid,product_uuid', writes, SETUP),
                         self.engine('SELECT product_uuid,file_uuid FROM product ORDER BY project_id,branch_uuid,product_uuid', setup=SETUP))

    def test_generation_preserves_existing_tags_and_does_not_copy_seed_tag_to_new_products(self):
        setup = SETUP + '''
        INSERT INTO tree VALUES('p1','b1','d1','tag-a-tree','pr1','f1','r1','tag-a'),('p1','b1','d1','tag-b-tree','pr1','f1','r1','tag-b');
        INSERT INTO user_tag VALUES('alice','p1','b1','r1','bir1','tag-a');
        '''
        raw = self.metadata(setup, tree_count=2)
        writes = []
        with tempfile.TemporaryDirectory() as directory:
            runner = SampleRunner(SimpleNamespace(root=Path(directory), layout={'runs': 'runs'},
                config={'data_samples': {'tree_files_query_mode': 'user_tag'}}))
            def execute(_db, query):
                if ' INSERT INTO ' in query:
                    writes.append(query); return ''
                value = next(iter(self.engine(query, writes, setup)[0].values()))
                return 't' if value is True else 'f' if value is False else str(value)
            runner.sql = execute
            profile = recipe()
            plan = make_plan(profile, raw, 100, 1, scope_data=runner.inspect_scopes('source', profile, raw))
            self.assertEqual(plan['issues'], [], plan['issues'])
            self.assertEqual(plan['tables'][0]['additional'], 2)
            modeled, issues, _ = effective_metadata(profile, raw)
            self.assertEqual(issues, [])
            catalog = {table_key(t): t for t in modeled}
            runner.generate_table('ct_ds_tags', catalog['public.tree'], plan['tables'][0], catalog, 1)
            report = runner.audit_tree_files('ct_ds_tags', plan, catalog)[0]
            self.assertFalse(report['blocking'], report)
            self.assertEqual(report['same_tag_duplicates'], [])
            self.assertEqual(report['user_tag_duplicates'], [])
            self.assertEqual([row['product_uuid'] for row in report['unfiltered_duplicates']], ['pr1'])
            runner.h.config['data_samples']['tree_files_query_mode'] = 'unknown'
            unknown = runner.audit_tree_files('ct_ds_tags', plan, catalog)[0]
            self.assertTrue(unknown['blocking'])
            self.assertTrue(unknown['requires_query_verification'])
            runner.h.config['data_samples']['tree_files_query_mode'] = 'unfiltered'
            self.assertTrue(runner.audit_tree_files('ct_ds_tags', plan, catalog)[0]['blocking'])
        self.assertEqual(self.engine('''SELECT count(*)::int AS total,
            count(*) FILTER(WHERE product_uuid='pr1' AND tag_uuid IN('tag-a','tag-b'))::int AS retained_versions,
            count(*) FILTER(WHERE product_uuid IN('pr2','pr3') AND tag_uuid IS NULL)::int AS new_current FROM tree''', writes, setup),
            [{'total': 4, 'retained_versions': 2, 'new_current': 2}])
