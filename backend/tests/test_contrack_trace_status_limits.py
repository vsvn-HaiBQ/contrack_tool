"""Preserve measured trace targets while limiting scoped statuses to valid trace keys."""
import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.modules.contrack_environments.sample_profile import fingerprint, make_plan, table_key, validate_profile
from app.modules.contrack_environments.sample_runner import SampleKeySpaceError, SampleRunner, SCHEMA_SQL
from app.modules.contrack_environments.source_model import builtin_model, effective_metadata
import test_contrack_data_samples as workflows
import test_contrack_data_samples_sql as sql_checks
from test_contrack_source_model import root, table


TRACE_KEY = ['project_id', 'branch_uuid', 'upper_product_uuid', 'upper_element_uuid', 'lower_product_uuid', 'lower_element_uuid']


def inputs(version='5.2.0', kind='inter', traces=1, statuses=16, existing_trace=0, existing_status=0):
    base = kind + '_process_trace'
    raw = [root(), table('branch', TRACE_KEY[:2], TRACE_KEY[:2], 2),
           table('product', ['project_id', 'branch_uuid', 'product_uuid'], ['project_id', 'branch_uuid', 'product_uuid'], 4),
           table('element', ['project_id', 'branch_uuid', 'product_uuid', 'element_uuid'],
                 ['project_id', 'branch_uuid', 'product_uuid', 'element_uuid'], 8),
           table(base, TRACE_KEY, TRACE_KEY, 10 + existing_trace),
           table(base + '_status', TRACE_KEY, TRACE_KEY, 10 + existing_status)]
    profile = validate_profile({'format_version': 1, 'name': 'Scoped trace status limits', 'schema_version': version,
        'source_model': builtin_model('contrack-' + version), 'target_mode': 'minimum',
        'tables': [{'schema': 'public', 'name': base, 'rows': traces},
                   {'schema': 'public', 'name': base + '_status', 'rows': statuses}],
        'distribution': {'version': 1, 'measurements': [
            {'schema': 'public', 'name': base, 'scope': 'branch', 'project': 'customer', 'branch': 'branch', 'rows': traces},
            {'schema': 'public', 'name': base + '_status', 'scope': 'branch', 'project': 'customer', 'branch': 'branch', 'rows': statuses}],
            'mappings': [{'project': 'customer', 'branch': 'branch', 'target_project': 'p1', 'target_branch': 'b1'}]}})
    where = {'project_id': 'p1', 'branch_uuid': 'b1'}
    counts = {table_key(t): 1 for t in raw}
    counts.update({'public.' + base: existing_trace, 'public.' + base + '_status': existing_status})
    data = {'contexts': [{'schema': 'public', 'project': 'p1', 'branch': 'b1'}],
            'counts': {fingerprint(where): counts}, 'issues': []}
    return profile, raw, data


class TraceStatusPlanTests(unittest.TestCase):
    def test_one_trace_sixteen_statuses_keeps_measurements_and_reports_fifteen_not_generated(self):
        for version in ('5.2.0', '5.2.1', '5.2.2'):
            for kind in ('in', 'inter'):
                profile, raw, data = inputs(version, kind)
                original = copy.deepcopy(profile)
                plan = make_plan(profile, raw, 100, 1, scope_data=data)
                self.assertEqual(plan['issues'], [], plan['issues'])
                entries = {t['name']: t for t in plan['tables']}
                trace, status = entries[kind + '_process_trace'], entries[kind + '_process_trace_status']
                self.assertEqual(trace['additional'], 1)
                self.assertEqual((status['rows'], status['additional'], status['target']), (16, 1, 11))
                self.assertEqual(status['scope_targets'][0]['target'], 1)
                self.assertEqual(plan['profile'], original)
                self.assertEqual(profile, original)
                self.assertEqual(len(plan['diagnostics']['relationship_limits']), 1)
                limit = plan['diagnostics']['relationship_limits'][0]
                self.assertEqual((limit['requested_target'], limit['target'], limit['not_generated_rows'], limit['parent_target']), (16, 1, 15, 1))
                self.assertEqual(limit['where'], {'project_id': 'p1', 'branch_uuid': 'b1'})
                self.assertFalse(limit['baseline_retained'])

    def test_larger_parent_baseline_zero_and_protected_parents_are_respected(self):
        for existing_trace, existing_status, expected, omitted in [(3, 2, 3, 13), (0, 0, 0, 16), (2, 4, 4, 12)]:
            profile, raw, data = inputs(traces=0, existing_trace=existing_trace, existing_status=existing_status)
            plan = make_plan(profile, raw, 100, 1, scope_data=data)
            self.assertEqual(plan['issues'], [], plan['issues'])
            target = plan['tables'][1]['scope_targets'][0]
            self.assertEqual((target['target'], target['additional']), (expected, expected - existing_status))
            limit = plan['diagnostics']['relationship_limits'][0]
            self.assertEqual(limit['not_generated_rows'], omitted)
            self.assertEqual(limit['baseline_retained'], existing_status > existing_trace)
        profile, raw, data = inputs()
        profile['tables'][0]['protected'] = True
        plan = make_plan(profile, raw, 100, 1, scope_data=data)
        self.assertEqual(plan['tables'][1]['additional'], 0)

    def test_missing_trace_measurement_uses_only_destination_baseline_and_physical_fk_is_retained(self):
        profile, raw, data = inputs(existing_trace=2)
        profile['tables'].pop(0); profile['distribution']['measurements'].pop(0)
        raw[-1]['fks'] = [{'schema': 'public', 'table': 'inter_process_trace', 'columns': TRACE_KEY, 'references': TRACE_KEY}]
        plan = make_plan(profile, raw, 100, 1, scope_data=data)
        self.assertEqual(plan['issues'], [], plan['issues'])
        self.assertEqual(plan['tables'][0]['additional'], 2)
        modeled, issues, _ = effective_metadata(profile, raw)
        self.assertEqual(issues, [])
        ref = next(fk for fk in modeled[-1]['fks'] if fk['table'] == 'inter_process_trace')
        self.assertNotIn('sample_evidence', ref)

    def test_generic_profiles_do_not_silently_change_their_targets(self):
        profile, raw, _ = inputs()
        profile.pop('distribution')
        plan = make_plan(profile, raw, 100, 1)
        self.assertEqual(plan['tables'][1]['target'], 16)
        self.assertEqual(plan['diagnostics']['relationship_limits'], [])

    def test_capacity_failure_persists_table_counts_and_scope_in_job_and_log(self):
        fixture = workflows.SampleWorkflowTests('test_required_parent_targets_create_a_reviewable_recipe_keep_measurements_and_reload_selection')
        fixture.setUp(); self.addCleanup(fixture.doCleanups)
        imported = fixture.s.import_profile(workflows.profile(), 'user')
        preview = fixture.action('preview', {'profile_id': imported['id'], 'scale': 100, 'seed': 1})
        original = SampleRunner.generate_table
        def fail(runner, database, metadata, entry, catalog, seed, progress=None):
            if metadata['name'] == 'items':
                raise SampleKeySpaceError({**metadata, 'sample_scope': {'project_id': 'demo', 'branch_uuid': 'branch'}}, entry, 1)
            return original(runner, database, metadata, entry, catalog, seed, progress)
        with patch.object(SampleRunner, 'generate_table', fail):
            result = fixture.action('build', {'preview_id': preview['run_id']})
        self.assertEqual(result['error']['code'], 'SAMPLE_KEY_SPACE_EXHAUSTED')
        self.assertEqual(result['error']['key_space']['table'], 'public.items')
        self.assertEqual((result['error']['key_space']['target'], result['error']['key_space']['actual']), (6, 1))
        self.assertIn('Table: public.items; existing=1; target=6; actual=1; missing=5', result['log'])
        self.assertIn('destination=', result['error']['message'])
        self.assertEqual(fixture.s.runtime.get_current_environment(), fixture.original)
        self.assertNotIn('SECRET', result['log'])


@unittest.skipUnless(os.getenv('CT_SAMPLE_SQL_ENGINE'), 'Set CT_SAMPLE_SQL_ENGINE for embedded PostgreSQL')
class TraceStatusSQLTests(unittest.TestCase):
    engine = sql_checks.NativeSQLTests.engine

    def test_scoped_build_one_trace_and_one_status_validate_with_original_sixteen_measurements(self):
        setup = '''
        CREATE TABLE project(project_seq_no bigint PRIMARY KEY,project_id text NOT NULL UNIQUE);
        INSERT INTO project VALUES(1,'p1'),(2,'p2');
        CREATE TABLE branch(project_id text,branch_uuid text,PRIMARY KEY(project_id,branch_uuid));
        INSERT INTO branch VALUES('p1','b1'),('p2','b1');
        CREATE TABLE product(project_id text,branch_uuid text,product_uuid text,PRIMARY KEY(project_id,branch_uuid,product_uuid));
        INSERT INTO product SELECT p,'b1',prod FROM unnest(ARRAY['p1','p2']) p,unnest(ARRAY['a','b']) prod;
        CREATE TABLE element(project_id text,branch_uuid text,product_uuid text,element_uuid text,
            PRIMARY KEY(project_id,branch_uuid,product_uuid,element_uuid));
        INSERT INTO element SELECT p,'b1',prod,e FROM unnest(ARRAY['p1','p2']) p,unnest(ARRAY['a','b']) prod,unnest(ARRAY['x','y']) e;
        CREATE TABLE inter_process_trace(project_id text,branch_uuid text,upper_product_uuid text,upper_element_uuid text,
            lower_product_uuid text,lower_element_uuid text,
            PRIMARY KEY(project_id,branch_uuid,upper_product_uuid,upper_element_uuid,lower_product_uuid,lower_element_uuid));
        INSERT INTO inter_process_trace VALUES('p2','b1','a','x','b','x');
        CREATE TABLE inter_process_trace_status(LIKE inter_process_trace INCLUDING ALL);
        ALTER TABLE inter_process_trace_status ADD FOREIGN KEY(project_id,branch_uuid,upper_product_uuid,upper_element_uuid,lower_product_uuid,lower_element_uuid)
            REFERENCES inter_process_trace(project_id,branch_uuid,upper_product_uuid,upper_element_uuid,lower_product_uuid,lower_element_uuid);
        INSERT INTO inter_process_trace_status SELECT * FROM inter_process_trace;
        '''
        profile, _, _ = inputs()
        raw = json.loads(next(iter(self.engine(SCHEMA_SQL, setup=setup)[0].values())))
        for t in raw:
            t['count'] = {'project': 2, 'branch': 2, 'product': 4, 'element': 8,
                          'inter_process_trace': 1, 'inter_process_trace_status': 1}[t['name']]
        writes = []
        with tempfile.TemporaryDirectory() as directory:
            runner = SampleRunner(SimpleNamespace(root=Path(directory), layout={'runs': 'runs'}, config={}))
            def execute(_db, query):
                if 'INSERT INTO' in query or query.startswith('SELECT setval'):
                    writes.append(query); return ''
                value = next(iter(self.engine(query, writes, setup)[0].values()))
                return 't' if value is True else 'f' if value is False else str(value)
            runner.sql = execute
            scope = runner.inspect_scopes('source', profile, raw)
            plan = make_plan(profile, raw, 100, 1, scope_data=scope)
            self.assertEqual(plan['issues'], [], plan['issues'])
            self.assertEqual(plan['additional_rows'], 2)
            self.assertEqual(plan['diagnostics']['relationship_limits'][0]['not_generated_rows'], 15)
            modeled, issues, _ = effective_metadata(profile, raw)
            self.assertEqual(issues, [])
            catalog = {table_key(t): t for t in modeled}
            entries = {table_key(t): t for t in plan['tables']}
            for key in plan['order']:
                runner.generate_table('ct_ds_trace_limit', catalog[key], entries[key], catalog, 1)
            built = copy.deepcopy(raw)
            for t in built:
                if t['name'].startswith('inter_process_trace'): t['count'] = 2
            runner.inspect = lambda _db: built
            report = runner.validate_database('ct_ds_trace_limit', {'plan': plan, 'built_schema': runner.schema_hash(built)})
            self.assertTrue(report['foreign_keys_valid'])
        for table_name in ('inter_process_trace', 'inter_process_trace_status'):
            self.assertEqual(self.engine('SELECT project_id,count(*)::int AS rows FROM ' + table_name
                                        + ' GROUP BY project_id ORDER BY project_id', writes, setup),
                             [{'project_id': 'p1', 'rows': 1}, {'project_id': 'p2', 'rows': 1}])
        self.assertEqual(plan['profile']['distribution']['measurements'][1]['rows'], 16)
