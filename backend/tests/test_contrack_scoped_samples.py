"""Synthetic scoped exports and destination planning; no customer identifiers are committed."""
import copy
import csv
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.modules.contrack_environments.customer_profile import SCOPE_COLUMNS, collection_profile
from app.modules.contrack_environments.sample_profile import ProfileError, fingerprint, make_plan, table_key, validate_profile
from app.modules.contrack_environments.sample_runner import SampleRunner, SCHEMA_SQL
from app.modules.contrack_environments.source_model import builtin_model, effective_metadata
from test_contrack_customer_profile import collection_members, zip_bytes
import test_contrack_data_samples_sql as sql_checks
import test_contrack_data_samples as workflow_checks


def scoped_members(rows=None):
    members = collection_members()
    document = json.loads(members['profile.json'])
    rows = rows or [dict(zip(SCOPE_COLUMNS, ['Collected', 'None', 'false', 'branch', 'customer-p',
        'Customer project', 'customer-b', 'Customer branch', 'public', 'items', '2', 'exact', 'collector-v1']))]
    section = {'id': 'database_project_branch_profile', 'status': 'Unavailable', 'reason': 'Redacted',
               'rows': [{'status': r['status'], 'reason': r['reason'],
                         'fields': {k: v for k, v in r.items() if k not in ('status', 'reason', 'is_sample')}} for r in rows]}
    document['sections'].append(section)
    members['profile.json'] = json.dumps(document)
    stream = io.StringIO(newline='')
    writer = csv.DictWriter(stream, fieldnames=SCOPE_COLUMNS)
    writer.writeheader(); writer.writerows(rows)
    members['database/project_branch_profile.csv'] = stream.getvalue()
    return members


def scoped_profile():
    return validate_profile({'format_version': 1, 'name': 'Scoped sample', 'schema_version': '5.2.0',
        'source_model': builtin_model('contrack-5.2.0'), 'target_mode': 'minimum',
        'tables': [{'schema': 'public', 'name': 'file', 'rows': 5}],
        'distribution': {'version': 1, 'measurements': [
            {'schema': 'public', 'name': 'file', 'scope': 'branch', 'project': 'source-a', 'branch': 'source-b1', 'rows': 2},
            {'schema': 'public', 'name': 'file', 'scope': 'branch', 'project': 'source-b', 'branch': 'source-b2', 'rows': 3}],
            'mappings': [{'project': 'source-a', 'branch': 'source-b1', 'target_project': 'p1', 'target_branch': 'b2'},
                         {'project': 'source-b', 'branch': 'source-b2', 'target_project': 'p2', 'target_branch': 'b1'}]}})


class ScopedImportTests(unittest.TestCase):
    def test_scope_counts_replace_global_targets_and_partial_status_is_visible(self):
        profile, report = collection_profile(zip_bytes(scoped_members()), 'Scoped ZIP', '5.2.0')
        self.assertEqual([(t['name'], t['rows']) for t in profile['tables']], [('items', 2)])
        self.assertEqual(report['requested_rows'], 2)
        self.assertEqual(report['global_requested_rows'], 9)
        self.assertEqual(report['distribution']['status'], 'Unavailable')
        self.assertTrue(any('Redacted' in w for w in report['warnings']))
        self.assertEqual(profile['distribution']['mappings'], [])
        self.assertNotIn('statistics', profile['tables'][0])
        self.assertEqual(profile, validate_profile(profile))

    def test_scope_csv_json_disagreement_missing_partner_and_unavailable_rows_do_not_fall_back_to_global(self):
        for kind in ('mismatch', 'missing_csv', 'unavailable', 'negative', 'duplicate'):
            members = scoped_members()
            if kind == 'mismatch':
                members['database/project_branch_profile.csv'] = members['database/project_branch_profile.csv'].replace(',2,exact,', ',99,exact,')
            elif kind == 'missing_csv':
                members.pop('database/project_branch_profile.csv')
            else:
                rows = list(csv.DictReader(io.StringIO(members['database/project_branch_profile.csv'])))
                if kind == 'unavailable': rows[0]['status'] = 'Unavailable'
                if kind == 'negative': rows[0]['row_count'] = '-1'
                if kind == 'duplicate': rows.append(dict(rows[0]))
                members = scoped_members(rows)
            with self.subTest(kind=kind), self.assertRaises(ProfileError):
                collection_profile(zip_bytes(members), 'Invalid scope', '5.2.0')

    def test_mappings_reject_overlap_duplicate_destinations_and_cross_project_branch_remapping(self):
        value = scoped_profile()
        for kind in ('same_destination', 'unknown_source', 'overlap', 'split_project', 'incomplete_branch'):
            invalid = copy.deepcopy(value)
            d = invalid['distribution']
            if kind == 'same_destination':
                d['mappings'][1].update(target_project='p1', target_branch='b2')
            elif kind == 'unknown_source': d['mappings'][0]['project'] = 'unknown'
            elif kind == 'overlap':
                d['measurements'].append({**d['measurements'][0], 'scope': 'project', 'branch': ''})
            elif kind == 'split_project':
                d['measurements'][1]['project'] = 'source-a'; d['mappings'][1]['project'] = 'source-a'
            else: d['mappings'][0]['target_branch'] = ''
            with self.subTest(kind=kind), self.assertRaises(ProfileError): validate_profile(invalid)


class ScopedServiceTests(unittest.TestCase):
    def test_zero_measurement_and_larger_destination_baselines_are_retained_without_global_growth(self):
        from test_contrack_source_model import table, root
        profile = scoped_profile()
        profile['tables'][0]['rows'] = 3
        profile['distribution']['measurements'][0]['rows'] = 0
        raw = [root(), table('branch', ['project_id', 'branch_uuid'], ['project_id', 'branch_uuid'], 3),
            table('repository_setting', ['project_id', 'repository_uuid'], ['project_id', 'repository_uuid'], 2),
            table('branch_in_repository', ['project_id', 'branch_uuid', 'repository_uuid', 'branch_in_repository_uuid'],
                  ['project_id', 'branch_uuid', 'repository_uuid', 'branch_in_repository_uuid'], 2),
            table('file', ['project_id', 'branch_uuid', 'file_uuid'], ['project_id', 'branch_uuid', 'file_uuid', 'repository_uuid'], 15)]
        data = {'contexts': [], 'counts': {}, 'issues': []}
        for mapping, existing in zip(profile['distribution']['mappings'], (7, 5)):
            where = {'project_id': mapping['target_project'], 'branch_uuid': mapping['target_branch']}
            data['counts'][fingerprint(where)] = {table_key(t): existing if t['name'] == 'file' else 1 for t in raw}
        plan = make_plan(profile, raw, 100, 1, scope_data=data)
        self.assertEqual(plan['issues'], [], plan['issues'])
        self.assertEqual(plan['additional_rows'], 0)
        self.assertEqual(plan['tables'][0]['target'], 15)
        self.assertEqual([t['target'] for t in plan['tables'][0]['scope_targets']], [7, 5])

    def test_destinations_are_bound_to_preview_environment_saved_immutably_and_restored(self):
        from test_contrack_source_model import table, root
        from app.modules.contrack_environments.config import EnvironmentError
        from app.modules.contrack_environments.host_runner import save_json
        fixture = workflow_checks.SampleWorkflowTests('test_required_parent_targets_create_a_reviewable_recipe_keep_measurements_and_reload_selection')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        raw = [root(), table('branch', ['project_id', 'branch_uuid'], ['project_id', 'branch_uuid'], 2),
            table('repository_setting', ['project_id', 'repository_uuid'], ['project_id', 'repository_uuid'], 2),
            table('branch_in_repository', ['project_id', 'branch_uuid', 'repository_uuid', 'branch_in_repository_uuid'],
                  ['project_id', 'branch_uuid', 'repository_uuid', 'branch_in_repository_uuid'], 2),
            table('file', ['project_id', 'branch_uuid', 'file_uuid'],
                  ['project_id', 'branch_uuid', 'file_uuid', 'repository_uuid', 'repository_path'])]
        fixture.host.databases['ct_source'] = raw
        value = scoped_profile()
        mappings = copy.deepcopy(value['distribution']['mappings'])
        value['distribution']['mappings'] = []
        data = {'contexts': [{'schema': 'public', 'project': m['target_project'], 'branch': m['target_branch']} for m in mappings],
                'counts': {}, 'issues': []}
        for mapping in mappings:
            where = {'project_id': mapping['target_project'], 'branch_uuid': mapping['target_branch']}
            data['counts'][fingerprint(where)] = {table_key(t): 0 if t['name'] == 'file' else 1 for t in raw}
        with patch.object(SampleRunner, 'inspect_scopes', return_value=data):
            imported = fixture.s.import_profile(value, 'operator')
            before = fixture.action('preview', {'profile_id': imported['id'], 'scale': 100, 'seed': 1})
            self.assertEqual(before['status'], 'SUCCESS', before)
            with self.assertRaises(EnvironmentError):
                fixture.s.set_scope_mappings(before['run_id'], [{**m, 'target_branch': 'not-present'} for m in mappings], 'operator')
            saved = fixture.s.set_scope_mappings(before['run_id'], mappings, 'operator')
            self.assertNotEqual(saved['id'], imported['id'])
            self.assertEqual(fixture.s.profile(imported['id'])['profile']['distribution']['mappings'], [])
            self.assertEqual(fixture.s.switch_profile(fixture.original)['imported']['id'], saved['id'])
            from fastapi import FastAPI
            from fastapi.testclient import TestClient
            from app.modules.contrack_environments.router import router
            from app.modules.contrack_environments.sample_api import service
            app = FastAPI(); app.include_router(router, prefix='/api')
            app.dependency_overrides[service] = lambda: fixture.s
            for route in router.routes:
                for dependency in route.dependant.dependencies:
                    if dependency.call is not service:
                        app.dependency_overrides[dependency.call] = lambda: SimpleNamespace(username='operator')
            client = TestClient(app)
            endpoint = '/api/contrack-environments/data-samples/profiles/scope-mappings'
            response = client.post(endpoint, json={'preview_id': before['run_id'], 'mappings': mappings})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['id'], saved['id'])
            self.assertEqual(client.post(endpoint, json={'preview_id': before['run_id'], 'mappings': []}).status_code, 422)
            after = fixture.action('preview', {'profile_id': saved['id'], 'scale': 100, 'seed': 1})
            self.assertEqual(after['result']['plan']['issues'], [], after)
            self.assertEqual(after['result']['plan']['additional_rows'], 5)
            save_json(fixture.settings.path('current') / 'version.yaml', {**fixture.original, 'database': 'other-db'})
            with self.assertRaises(EnvironmentError) as caught:
                fixture.s.set_scope_mappings(after['run_id'], mappings, 'operator')
            self.assertEqual(caught.exception.code, 'SAMPLE_SOURCE_CHANGED')


@unittest.skipUnless(os.getenv('CT_SAMPLE_SQL_ENGINE'), 'Set CT_SAMPLE_SQL_ENGINE for embedded PostgreSQL checks')
class ScopedSQLTests(unittest.TestCase):
    engine = sql_checks.NativeSQLTests.engine

    def test_scoped_counts_joined_parents_seed_rows_and_validation_preserve_other_destinations(self):
        from test_contrack_data_samples_sql import REPOSITORY_SETUP
        setup = REPOSITORY_SETUP + """
            ALTER TABLE branch ADD COLUMN removed boolean DEFAULT false;
            INSERT INTO branch VALUES('p2','removed-branch',true);
            INSERT INTO branch_in_repository VALUES('p2','b1','r1','registered-p2b1');
            INSERT INTO file VALUES('p2','b1','existing-p2','r1','keep-p2.xlsx');
            CREATE TABLE optional_lookup(project_id text,branch_uuid text,lookup_uuid text PRIMARY KEY);
            INSERT INTO optional_lookup VALUES('p1','b1','lookup-outside');
            ALTER TABLE file ADD COLUMN optional_lookup_uuid text REFERENCES optional_lookup(lookup_uuid);
            UPDATE file SET optional_lookup_uuid='lookup-outside' WHERE project_id='p1' AND branch_uuid='b1';"""
        raw = json.loads(next(iter(self.engine(SCHEMA_SQL, setup=setup)[0].values())))
        counts = {'project': 2, 'branch': 4, 'repository_setting': 3, 'branch_in_repository': 2, 'file': 2, 'optional_lookup': 1}
        for table in raw: table['count'] = counts[table['name']]
        profile = scoped_profile()
        profile['tables'].append({'schema': 'public', 'name': 'branch_in_repository', 'rows': 2})
        profile['distribution']['measurements'].extend([
            {**row, 'name': 'branch_in_repository', 'rows': 1} for row in profile['distribution']['measurements'][:]])
        profile = validate_profile(profile)
        writes = []
        with tempfile.TemporaryDirectory() as directory:
            runner = SampleRunner(SimpleNamespace(root=Path(directory), layout={'runs': 'runs'}, config={}))
            def execute(_db, query):
                if 'INSERT INTO' in query or query.startswith('SELECT setval'):
                    writes.append(query)
                    return ''
                value = next(iter(self.engine(query, writes, setup)[0].values()))
                return 't' if value is True else 'f' if value is False else str(value)
            runner.sql = execute
            data = runner.inspect_scopes('source', profile, raw)
            self.assertNotIn('removed-branch', [c['branch'] for c in data['contexts']])
            unmapped = copy.deepcopy(profile); unmapped['distribution']['mappings'] = []
            before = make_plan(unmapped, raw, 100, 1, scope_data=data)
            self.assertTrue(any('Choose an existing destination' in issue for issue in before['issues']))
            plan = make_plan(profile, raw, 100, 1, scope_data=data)
            self.assertEqual(plan['issues'], [], plan['issues'])
            entry = plan['tables'][0]
            self.assertEqual((entry['existing'], entry['target'], entry['additional']), (2, 6, 4))
            self.assertEqual([(s['existing'], s['target'], s['additional']) for s in entry['scope_targets']], [(0, 2, 2), (1, 3, 2)])
            modeled, issues, _ = effective_metadata(profile, raw)
            self.assertEqual(issues, [])
            catalog = {table_key(t): t for t in modeled}
            entries = {table_key(t): t for t in plan['tables']}
            self.assertLess(plan['order'].index('public.branch_in_repository'), plan['order'].index('public.file'))
            for key in plan['order']:
                runner.generate_table('ct_ds_scoped', catalog[key], entries[key], catalog, 1)
            final_raw = copy.deepcopy(raw)
            next(t for t in final_raw if t['name'] == 'file')['count'] = 6
            next(t for t in final_raw if t['name'] == 'branch_in_repository')['count'] = 3
            runner.inspect = lambda _db: final_raw
            report = runner.validate_database('ct_ds_scoped', {'plan': plan, 'built_schema': runner.schema_hash(final_raw)})
            self.assertTrue(report['foreign_keys_valid'])
            # A wrong branch must fail even though total rows, FK validity and schema are unchanged.
            writes.append("UPDATE file SET branch_uuid='b1' WHERE project_id='p1' AND branch_uuid='b2'")
            from app.modules.contrack_environments.host_runner import RunnerError
            with self.assertRaises(RunnerError) as caught:
                runner.validate_database('ct_ds_scoped', {'plan': plan, 'built_schema': runner.schema_hash(final_raw)})
            self.assertEqual(caught.exception.code, 'SAMPLE_SCOPE_ROW_COUNT_MISMATCH')
            writes.pop()
        rows = self.engine('''SELECT project_id,branch_uuid,count(*)::int AS rows FROM file
            GROUP BY project_id,branch_uuid ORDER BY project_id,branch_uuid''', writes, setup)
        self.assertEqual(rows, [{'project_id': 'p1', 'branch_uuid': 'b1', 'rows': 1},
                                {'project_id': 'p1', 'branch_uuid': 'b2', 'rows': 2},
                                {'project_id': 'p2', 'branch_uuid': 'b1', 'rows': 3}])
        self.assertEqual(self.engine("SELECT repository_path FROM file WHERE file_uuid='existing-p2'", writes, setup),
                         [{'repository_path': 'keep-p2.xlsx'}])
        self.assertEqual(self.engine('''SELECT count(*)::int AS invalid FROM file f WHERE NOT EXISTS(
            SELECT 1 FROM repository_setting r WHERE r.project_id=f.project_id AND r.repository_uuid=f.repository_uuid)''', writes, setup), [{'invalid': 0}])
        self.assertEqual(self.engine('''SELECT count(*)::int AS invalid FROM file f WHERE NOT EXISTS(
            SELECT 1 FROM branch_in_repository r WHERE r.project_id=f.project_id AND r.branch_uuid=f.branch_uuid
            AND r.repository_uuid=f.repository_uuid)''', writes, setup), [{'invalid': 0}])
        self.assertEqual(self.engine('''SELECT count(*)::int AS crossed_scope FROM file
            WHERE NOT(project_id='p1' AND branch_uuid='b1') AND optional_lookup_uuid IS NOT NULL''', writes, setup), [{'crossed_scope': 0}])

