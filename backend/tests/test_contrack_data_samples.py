import copy
import json
import os
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from test_contrack_environments import EnvironmentTestCase
from app.modules.contrack_environments.catalog import DatabaseBaseline, VersionCatalogService
from app.modules.contrack_environments.config import EnvironmentError
from app.modules.contrack_environments.host_runner import HostRunner, RunnerError, change_jdbc, file_lock, save_json, sha256
from app.modules.contrack_environments.sample_profile import ProfileError, csv_profile, generation_spec, literal, make_plan, validate_profile
from app.modules.contrack_environments.sample_runner import SampleRunner, SCHEMA_SQL, SampleReferenceError, reference_diagnostic, safe_reference
from app.modules.contrack_environments.sample_service import SampleService
from app.modules.contrack_environments.state import EnvironmentLock, RunHistoryService, read_yaml


def metadata_table(name, count=1, fks=None):
    columns = [{'name': 'id', 'type': 'int8', 'sql_type': 'bigint', 'nullable': False,
                'generated': False, 'identity': True, 'default': None},
               {'name': 'name', 'type': 'text', 'sql_type': 'text', 'nullable': False,
                'generated': False, 'identity': False, 'default': None}]
    if fks:
        columns.append({'name': 'project_id', 'type': 'int8', 'sql_type': 'bigint', 'nullable': False,
                        'generated': False, 'identity': False, 'default': None})
    return {'schema': 'public', 'name': name, 'columns': columns, 'pk': ['id'], 'unique': [], 'fks': fks or [],
            'indexes': [], 'triggers': 0, 'checks': [], 'kind': 'r', 'partition': False, 'rls': False, 'count': count}


def metadata():
    return [metadata_table('projects'), metadata_table('items', fks=[{'name': 'item_project', 'schema': 'public',
        'table': 'projects', 'columns': ['project_id'], 'references': ['id']}])]


def profile():
    return {'format_version': 1, 'name': 'Customer A', 'schema_version': '5.2.0', 'tables': [
        {'schema': 'public', 'name': 'items', 'rows': 6},
        {'schema': 'public', 'name': 'projects', 'rows': 3}]}


CSV_HEADER = 'status,reason,is_sample,schema,table,estimated_rows,table_bytes,index_bytes,dead_tuples,index_scans\n'
CSV_DATA = CSV_HEADER + 'Estimated,None,FALSE,public,items,6,8192,32768,30,0\nExact,,TRUE,public,projects,3,8192,49152,6,2\n'
CSV_METADATA_ONLY = CSV_HEADER + 'Estimated,None,FALSE,public,items,6,8192,32768,30,0\nUnavailable,MetadataOnly,FALSE,public,projects,,8192,49152,6,2\n'


class SampleHost(HostRunner):
    """Real host dispatch, files, locks, orchestration and SQL generation; fake only external PG/Tomcat."""
    def __init__(self, config):
        super().__init__(config)
        self.active = True
        self.databases = {'ct_source': metadata()}
        self.calls = []
        self.queries = []
        self.fail_health = False
        self.fail_restore = False

    def running(self): return self.active
    def port_open(self): return self.active

    def command(self, argv, **kwargs):
        if argv == self.config['start_command']:
            self.active = True
            self.calls.append('start')
        elif argv == self.config['stop_command']:
            self.active = False
            self.calls.append('stop')
        else:
            raise AssertionError(argv)

    def pg_command(self, tool, args, **kwargs):
        self.calls.append(tool)
        if tool == 'createdb':
            if args[-1] in self.databases:
                raise AssertionError('Never reuse staging DBs')
            self.databases[args[-1]] = []
        elif tool == 'pg_restore':
            if self.fail_restore:
                raise RunnerError('SAMPLE_RESTORE_FAILED')
            database = next(a.split('=', 1)[1] for a in args if a.startswith('--dbname='))
            self.databases[database] = json.loads(kwargs['source'].read())
        elif tool == 'psql':
            database = next(a.split('=', 1)[1] for a in args if a.startswith('--dbname='))
            query = next(a.split('=', 1)[1] for a in args if a.startswith('--command='))
            return self.sql(database, query)
        else:
            raise AssertionError(tool)

    def sql(self, database, query):
        self.queries.append((database, query))
        if query == 'SELECT 1': return '1'
        data = self.databases[database]
        if query.startswith('SELECT count(*)') and ' c WHERE c."project_id" IS NOT NULL AND NOT EXISTS' in query:
            return '0'
        if query == SCHEMA_SQL:
            return json.dumps([{k: v for k, v in t.items() if k != 'count'} for t in data])
        if 'FROM pg_database WHERE' in query:
            return json.dumps({'encoding': 'UTF8', 'collate': 'C', 'ctype': 'C', 'provider': 'c', 'icu': None})
        if query.startswith('SELECT EXISTS'): return 'f'
        if query.startswith('SELECT setval'): return '1'
        if query == 'ANALYZE': return ''
        if 'INSERT INTO' in query:
            name = re.search(r'INSERT INTO "public"\."([^"]+)"', query)[1]
            start, end = map(int, re.search(r'generate_series\((\d+),(\d+)\)', query).groups())
            next(t for t in data if t['name'] == name)['count'] += end - start + 1
            return ''
        if query.startswith('SELECT count(*)') or query.startswith('SELECT COALESCE(max('):
            name = re.search(r'FROM "public"\."([^"]+)"', query)[1]
            return str(next(t for t in data if t['name'] == name)['count'])
        if query.startswith('CREATE '): return ''
        raise AssertionError(query)

    def health(self, database=None):
        self.calls.append(('health', database))
        if self.fail_health and database != 'ct_source':
            raise RunnerError('APPLICATION_HEALTH_FAILED')
        if database:
            self.assert_jdbc(database)

    def assert_jdbc(self, database):
        assert change_jdbc(self.jdbc.read_text(), self.config['jdbc'], database) == self.jdbc.read_text()


class Bridge:
    def __init__(self, host): self.host = host
    def configuration_error(self): return None
    def call(self, action, run_id=None):
        return self.host.check() if action == 'check' else self.host.run(run_id)


class ProfileTests(unittest.TestCase):
    def test_reference_diagnostic_contains_only_identifiers_and_known_evidence(self):
        child = {'schema': 'public', 'name': 'risk_level', 'password': 'DO_NOT_LOG'}
        fk = {'schema': 'public', 'table': 'risk_type', 'columns': ['project_id', 'risk_type_uuid'],
              'references': ['project_id', 'risk_type_uuid'], 'sample_evidence': 'feature_ownership_policy',
              'name': 'SECRET_CONSTRAINT', 'sql': 'DO_NOT_LOG', 'match': 'f'}
        error = SampleReferenceError(child, fk)
        self.assertEqual(error.code, 'SAMPLE_SAMPLING_REFERENCE_INVALID')
        text = reference_diagnostic(error)
        self.assertIn('public.risk_level(project_id, risk_type_uuid) -> public.risk_type(project_id, risk_type_uuid)', text)
        self.assertIn('evidence=feature_ownership_policy', text)
        self.assertEqual(error.reference['match'], 'FULL')
        self.assertNotIn('DO_NOT_LOG', text + json.dumps(error.reference))
        self.assertNotIn('SECRET_CONSTRAINT', text + json.dumps(error.reference))
        for value in ('postgres://PASSWORD', {'password': 'DO_NOT_LOG'}):
            unknown = SampleReferenceError(child, {**fk, 'sample_evidence': value})
            self.assertNotIn('evidence=', reference_diagnostic(unknown))
            self.assertNotIn('PASSWORD', reference_diagnostic(unknown))
        for change in ({'schema': 'public; DO_NOT_LOG'}, {'columns': ['password\nDO_NOT_LOG']}, {'references': []}):
            self.assertIsNone(safe_reference(child, {**fk, **change}))
        self.assertEqual(reference_diagnostic(RunnerError('UNKNOWN')), '')
    def test_file_path_seed_count_is_not_a_schema_change(self):
        before = metadata()
        before[0]['file_path_seed_rows'] = 1
        before[0]['orphan_project_rows'] = 17
        before[0]['retained_file_path_seed_rows'] = 1
        after = copy.deepcopy(before)
        after[0]['file_path_seed_rows'] = 20
        after[0]['orphan_project_rows'] = 0
        after[0]['retained_file_path_seed_rows'] = 20
        self.assertEqual(SampleRunner.schema_hash(before), SampleRunner.schema_hash(after))
        after[0]['columns'][0]['nullable'] = True
        self.assertNotEqual(SampleRunner.schema_hash(before), SampleRunner.schema_hash(after))

    def test_unmeasured_statistics_counters_remain_null_but_invalid_values_are_rejected(self):
        p = csv_profile(CSV_DATA, 'Customer DB', '5.2.0')
        counters = ('table_bytes', 'index_bytes', 'dead_tuples', 'index_scans')
        p['tables'][0]['statistics'].update(dict.fromkeys(counters))
        self.assertEqual(validate_profile(p), p)
        self.assertEqual(make_plan(p, metadata(), 100, 1)['tables'][0]['statistics'], p['tables'][0]['statistics'])
        for value in (True, -1, 1.5, '0', 9223372036854775808):
            invalid = copy.deepcopy(p)
            invalid['tables'][0]['statistics']['table_bytes'] = value
            with self.subTest(value=value), self.assertRaises(ProfileError):
                validate_profile(invalid)

    def test_csv_example_preserves_statistics_and_false_rows_are_generation_targets(self):
        path = Path(__file__).resolve().parents[2] / 'deploy/contrack-environments/data-sample-statistics.example.csv'
        p = csv_profile('\ufeff' + path.read_text(encoding='utf-8').replace('\n', '\r\n'), 'Customer DB', '5.2.0')
        self.assertEqual([t['rows'] for t in p['tables']], [2, 6, 204])
        self.assertTrue(all(not t['protected'] for t in p['tables']))
        self.assertEqual(p, validate_profile(p))
        table = p['tables'][0]
        self.assertEqual(table['statistics'], {'status': 'Estimated', 'reason': None, 'is_sample': False,
            'table_bytes': 8192, 'index_bytes': 49152, 'dead_tuples': 6, 'index_scans': 0})
        plan = make_plan(p, [metadata_table(t['name']) for t in p['tables']], 100, 1)
        self.assertEqual(plan['issues'], [])
        self.assertEqual(plan['additional_rows'], 209)
        self.assertEqual(plan['tables'][0]['statistics'], table['statistics'])
        self.assertTrue(any('approximate' in w for w in plan['warnings']))
        self.assertTrue(all(not t['indexes'] for t in plan['tables']))

    def test_csv_handles_reordered_headers_quoted_reason_and_lowercase_boolean(self):
        content = ('table,schema,status,reason,is_sample,estimated_rows,table_bytes,index_bytes,dead_tuples,index_scans\r\n'
                   'items,public,estimated,"stats, collected",false,6,8192,32768,30,0\r\n\r\n')
        p = csv_profile(content, 'Customer DB', '5.2.0')
        self.assertEqual(p['tables'][0]['statistics']['reason'], 'stats, collected')
        self.assertFalse(p['tables'][0]['statistics']['is_sample'])

    def test_unavailable_counts_keep_baseline_rows_instead_of_becoming_zero_targets(self):
        for cell in ('', 'None', 'null', 'N/A', '0', '8192'):
            with self.subTest(cell=cell):
                p = csv_profile(CSV_METADATA_ONLY.replace('projects,,', 'projects,' + cell + ','), 'Customer', '5.2.0')
                table = p['tables'][1]
                self.assertIsNone(table['rows'])
                self.assertTrue(table['protected'])
                self.assertEqual(table['statistics']['reason'], 'MetadataOnly')
                self.assertEqual(table['statistics']['index_bytes'], 49152)
                self.assertEqual(p, validate_profile(p))
                plan = make_plan(p, metadata(), 100, 1)
                self.assertEqual(plan['issues'], [])
                self.assertEqual(plan['tables'][1]['target'], 1)
                self.assertEqual(plan['tables'][1]['additional'], 0)
                self.assertEqual(plan['additional_rows'], 5)
                self.assertTrue(any('public.projects: customer row count is unavailable' in w for w in plan['warnings']))

    def test_unavailable_measurements_cannot_bypass_protection_or_parent_readiness(self):
        p = csv_profile(CSV_METADATA_ONLY, 'Customer', '5.2.0')
        for change in ({'protected': False}, {'rows': 0}, {'statistics': None}):
            invalid = copy.deepcopy(p)
            invalid['tables'][1].update(change)
            with self.subTest(change=change), self.assertRaises(ProfileError):
                validate_profile(invalid)
        data = metadata()
        data[0]['count'] = 0
        plan = make_plan(p, data, 100, 1)
        self.assertTrue(any('referenced table public.projects has no rows' in issue for issue in plan['issues']))

    def test_csv_rejects_invalid_measurements_with_row_numbers(self):
        row = 'Estimated,None,FALSE,public,items,6,8192,32768,30,0'
        invalid = [(0, 'Error'), (2, 'yes'), (3, 'pg_catalog'), (4, 'items; DROP TABLE items'),
                   (5, '-1'), (5, '1.5'), (5, ''), (5, '1000000001'), (6, '9223372036854775808'),
                   (7, 'NaN'), (8, '-1'), (9, '1e6')]
        for column, value in invalid:
            values = row.split(',')
            values[column] = value
            with self.subTest(column=column, value=value), self.assertRaisesRegex(ProfileError, 'CSV row 2:'):
                csv_profile(CSV_HEADER + ','.join(values), 'Customer', '5.2.0')
        for content in [CSV_HEADER + row + ',extra', CSV_HEADER + row + '\n' + row,
                        CSV_HEADER + 'Estimated,"unterminated']:
            with self.subTest(content=content), self.assertRaisesRegex(ProfileError, 'CSV row'):
                csv_profile(content, 'Customer', '5.2.0')

    def test_csv_rejects_bad_headers_empty_and_oversized_files(self):
        for content in ['', CSV_HEADER, CSV_DATA.replace('index_scans', 'table_bytes'),
                        CSV_DATA.replace('index_scans', 'sql'), 'x' * 1_000_001, '\u00e9' * 500_001,
                        CSV_HEADER + ''.join(f'Exact,,FALSE,public,t{i},0,0,0,0,0\n' for i in range(501))]:
            with self.subTest(size=len(content)), self.assertRaises(ProfileError):
                csv_profile(content, 'Customer', '5.2.0')

    def test_dependency_order_counts_and_protected_seed_rows(self):
        plan = make_plan(profile(), metadata(), 100, 7)
        self.assertEqual(plan['issues'], [])
        self.assertEqual(plan['order'], ['public.projects', 'public.items'])
        self.assertEqual(plan['additional_rows'], 7)
        p = profile()
        p['tables'][1].update(rows=0, protected=True)
        plan = make_plan(p, metadata(), 10, 7)
        self.assertEqual(plan['tables'][1]['target'], 1)
        self.assertEqual(plan['tables'][1]['additional'], 0)

    def test_import_rejects_sql_identifiers_unknown_fields_duplicates_and_nonfinite_values(self):
        variants = []
        for key, value in [('name', 'items; DROP DATABASE postgres'), ('rows', -1), ('rows', True), ('sql', 'DELETE FROM x')]:
            p = profile()
            p['tables'][0][key] = value
            variants.append(p)
        p = profile()
        p['tables'].append(copy.deepcopy(p['tables'][0]))
        variants.append(p)
        for p in variants:
            with self.subTest(p=p), self.assertRaises(ProfileError): validate_profile(p)

    def test_blockers_explain_cycles_empty_parents_and_budgets(self):
        data = metadata()
        data[0]['fks'] = [{'schema': 'public', 'table': 'items', 'columns': ['id'], 'references': ['id']}]
        self.assertTrue(any('cyclic' in s for s in make_plan(profile(), data, 100, 1)['issues']))
        data = metadata()
        data[0]['count'] = 0
        p = profile()
        p['tables'][1]['rows'] = 0
        self.assertTrue(any('has no rows' in s for s in make_plan(p, data, 100, 1)['issues']))
        data = metadata()
        data[1]['pk'].append('name')
        self.assertEqual(make_plan(profile(), data, 100, 1)['issues'], [])
        self.assertTrue(any('budget' in s for s in make_plan(profile(), metadata(), 100, 1, 2)['issues']))

    def test_composite_key_generation_varies_one_component_and_keeps_fk_context(self):
        data = metadata()
        data[1]['pk'] = ['project_id', 'id']
        plan = make_plan(profile(), data, 100, 1)
        self.assertEqual(plan['issues'], [])
        spec = plan['tables'][0]['generation']
        self.assertEqual(spec['strategy'], 'seed')
        self.assertEqual(spec['generated_columns'], ['id'])

    def test_nonnull_unique_key_can_replace_a_missing_pk_but_no_constraints_still_blocks(self):
        table = metadata()[0]
        table['pk'] = []
        table['unique'] = [['id']]
        entry = validate_profile(profile())['tables'][1]
        self.assertEqual(generation_spec(table, entry)['key'], ['id'])
        self.assertEqual(generation_spec(table, entry)['problems'], [])
        table['unique'] = []
        self.assertTrue(generation_spec(table, entry)['problems'])

    def test_composite_scope_is_preserved_even_when_pk_order_is_reversed_and_orm_fk_is_not_declared(self):
        table = metadata_table('attribute')
        table['columns'][0].update(name='attribute_uuid', type='text', sql_type='text', identity=False)
        table['columns'].append({'name': 'project_id', 'type': 'text', 'sql_type': 'text', 'nullable': False})
        table['pk'] = ['attribute_uuid', 'project_id']
        entry = validate_profile({'format_version': 1, 'name': 'Customer', 'schema_version': '5.2.2',
                                 'tables': [{'schema': 'public', 'name': 'attribute', 'rows': 10}]})['tables'][0]
        spec = generation_spec(table, entry)
        self.assertEqual(spec['strategy'], 'seed')
        self.assertEqual(spec['generated_columns'], ['attribute_uuid'])

    def test_only_unavailable_missing_tables_are_skipped_and_estimated_targets_keep_baseline_floor(self):
        p = csv_profile(CSV_METADATA_ONLY, 'Customer', '5.2.0')
        p['tables'][1]['name'] = 'projects_backup'
        p['tables'][0]['rows'] = 0
        plan = make_plan(p, metadata(), 100, 1)
        self.assertEqual(plan['issues'], [])
        self.assertEqual(plan['skipped_tables'][0]['name'], 'projects_backup')
        self.assertEqual(plan['tables'][0]['requested_target'], 0)
        self.assertEqual(plan['tables'][0]['target'], 1)
        p['tables'][0]['statistics']['status'] = 'Exact'
        self.assertTrue(any('below existing' in s for s in make_plan(p, metadata(), 100, 1)['issues']))
        p['tables'][1]['statistics']['status'] = 'Estimated'
        p['tables'][1]['rows'] = 1
        p['tables'][1]['protected'] = False
        self.assertTrue(any('table not found' in s for s in make_plan(p, metadata(), 100, 1)['issues']))

    def test_empty_temporal_values_are_supported_but_unknown_business_references_need_seeds(self):
        table = metadata()[0]
        table['count'] = 0
        table['columns'][1].update(name='occurred_at', type='timestamp', sql_type='timestamp without time zone')
        p = profile(); p['tables'] = [p['tables'][1]]
        self.assertEqual(make_plan(p, [table], 100, 1)['issues'], [])
        table['columns'][1].update(name='repository_uuid', type='text', sql_type='text')
        self.assertTrue(any('reference/business values are not guessed' in s for s in make_plan(p, [table], 100, 1)['issues']))

    def test_empty_required_columns_need_rules_and_index_count_does_not_invent_indexes(self):
        data = metadata()
        data[0]['count'] = 0
        p = profile()
        p['tables'][1]['index_count'] = 4
        plan = make_plan(p, data, 100, 1)
        self.assertTrue(any('column rule' in s for s in plan['issues']))
        self.assertTrue(any('observational' in s for s in plan['warnings']))
        p['tables'][1]['columns'] = {'name': {'kind': 'text', 'prefix': 'Project '}}
        self.assertFalse(any('column rule' in s for s in make_plan(p, data, 100, 1)['issues']))

    def test_literal_escapes_quotes_and_backslashes_without_executable_sql(self):
        self.assertEqual(literal("a'b\\c"), "E'a''b\\\\c'")
        with self.assertRaises(ProfileError): literal(float('nan'))


class SampleWorkflowTests(EnvironmentTestCase):
    def test_dataset_overview_keeps_five_newest_builds_and_the_latest_validation_beyond_history_window(self):
        ids = []
        for i in range(7):
            job_id = '20261216T100000-' + format(100 - i, '012x')
            ids.append(job_id)
            created = f'2026-12-16T10:00:00.{i:06d}+00:00'
            directory = self.s.job_dir(job_id)
            directory.mkdir(parents=True, exist_ok=True)
            save_json(directory / 'state.yaml', {'run_id': job_id, 'action': 'build', 'status': 'SUCCESS', 'created_at': created})
            save_json(directory / 'dataset.json', {'id': job_id, 'database': 'ct_ds_' + str(i), 'status': 'VALIDATED',
                'created_at': created, 'source': {**self.original, 'signature': 'signature'},
                'plan': {'profile': {'name': 'Dataset ' + str(i), 'schema_version': '5.2.0'}}})
        for i in range(105):
            job_id = '20261216T110000-' + format(i, '012x')
            directory = self.s.job_dir(job_id)
            directory.mkdir(parents=True, exist_ok=True)
            save_json(directory / 'state.yaml', {'run_id': job_id, 'action': 'preview', 'status': 'SUCCESS',
                'created_at': '2026-12-16T11:00:00+00:00'})
        for suffix, status, created in [('ffffffffffff', 'SUCCESS', '2026-12-16T10:30:00.100000+00:00'),
                                         ('000000000001', 'FAILED', '2026-12-16T10:30:00.900000+00:00')]:
            job_id = '20261216T103000-' + suffix
            directory = self.s.job_dir(job_id)
            directory.mkdir(parents=True, exist_ok=True)
            save_json(directory / 'state.yaml', {'run_id': job_id, 'action': 'validate', 'status': status,
                'created_at': created, 'completed_at': created})
            save_json(directory / 'host-request.json', {'payload': {'dataset_id': ids[-1]}})
        overview = self.s.overview()
        self.assertEqual([d['id'] for d in overview['datasets']], list(reversed(ids))[:5])
        self.assertEqual(len(overview['jobs']), 100)
        self.assertTrue(all(j['action'] == 'preview' for j in overview['jobs']))
        latest = overview['datasets'][0]
        self.assertEqual(latest['status'], 'VALIDATED')
        self.assertEqual(latest['built_at'], '2026-12-16T10:00:00.000006+00:00')
        self.assertEqual(latest['latest_validation']['status'], 'FAILED')
        self.assertEqual(latest['latest_validation']['run_id'], '20261216T103000-000000000001')
        self.assertIsNone(overview['datasets'][1]['latest_validation'])
        self.assertTrue((self.s.job_dir(ids[0]) / 'dataset.json').is_file())

    def test_dataset_overview_shows_failed_revalidation_after_a_successful_validation(self):
        built = self.build()
        first = self.action('validate', {'dataset_id': built['run_id']})
        self.assertEqual(first['status'], 'SUCCESS')
        self.host.databases[built['working_database']][0]['count'] += 1
        last = self.action('validate', {'dataset_id': built['run_id']})
        self.assertEqual(last['status'], 'FAILED')
        dataset = self.s.overview()['datasets'][0]
        self.assertEqual(dataset['status'], 'VALIDATED')
        self.assertEqual(dataset['latest_validation']['run_id'], last['run_id'])
        self.assertEqual(dataset['latest_validation']['status'], 'FAILED')
        self.assertEqual(dataset['latest_validation']['completed_at'], last['completed_at'])

    def setUp(self):
        super().setUp()
        self.settings = self.settings.model_copy(update={'operation_mode': 'switch_version'})
        server = self.settings.path('server')
        for name in ('bin', 'conf', 'webapps'):
            (server / name).mkdir(parents=True, exist_ok=True)
        (server / 'conf/server.xml').write_text('<Server/>')
        self.jdbc = server / 'conf/db.properties'
        self.jdbc.write_text('jdbc.url=jdbc:postgresql://127.0.0.1:5432/ct_source?ssl=false\npassword=SECRET\n')
        (server / 'webapps/app.war').write_bytes(b'unchanged WAR')
        config = {'root': str(self.root), 'postgres': {'container': 'pg16', 'user': 'postgres'},
                  'jdbc': {'file': 'runtime/server/conf/db.properties', 'format': 'properties', 'property': 'jdbc.url'},
                  'start_command': ['start'], 'stop_command': ['stop'], 'health_url': 'http://localhost/app/'}
        self.host = SampleHost(config)
        self.s = SampleService(self.settings, Bridge(self.host))
        self.original_id = '20261202T010101-aaaaaaaaaaaa'
        (self.settings.path('runs') / self.original_id).mkdir(parents=True)
        self.settings.path('current').mkdir(parents=True)
        save_json(self.settings.path('runs') / self.original_id / 'state.yaml', {'status': 'READY', 'run_id': self.original_id})
        save_json(self.settings.path('runs') / self.original_id / 'host-request.json', {'recipe': {'war_sha256': sha256(self.host.target)}})
        self.original = {'status': 'RUNNING', 'operation_mode': 'switch_version', 'database': 'ct_source',
                         'war': 'WAR-520-release', 'schema_version': '5.2.0', 'run_id': self.original_id}
        save_json(self.settings.path('current') / 'version.yaml', self.original)
        self.dump_patch = patch.object(SampleRunner, 'dump', lambda runner, database, path: path.write_bytes(json.dumps(runner.h.databases[database]).encode()))
        self.dump_patch.start()
        self.addCleanup(self.dump_patch.stop)

    def action(self, name, payload):
        state, lock = self.s.begin(name, payload, 'demo-user')
        self.s.execute(state, lock)
        return self.s.get_job(state['run_id'])

    def test_required_parent_targets_create_a_reviewable_recipe_keep_measurements_and_reload_selection(self):
        from test_contrack_source_model import table, root
        from app.modules.contrack_environments.source_model import builtin_model
        from app.modules.contrack_environments.sample_profile import csv_profile
        parent_key = ['project_id', 'branch_uuid', 'attribute_uuid']
        element_key = ['project_id', 'branch_uuid', 'product_uuid', 'element_uuid']
        self.host.databases['ct_source'] = [root(),
            table('branch', ['project_id', 'branch_uuid'], ['project_id', 'branch_uuid'], 1),
            table('product', element_key[:3], element_key[:3], 1),
            table('element', element_key, element_key, 1),
            table('attribute_setting', parent_key, [*parent_key, 'attribute_name']),
            table('attribute', [*element_key, 'attribute_uuid'], [*element_key, 'attribute_uuid', 'value'])]
        value = csv_profile(CSV_HEADER + 'Estimated,None,FALSE,public,attribute,4,0,0,0,0\nUnavailable,MetadataOnly,FALSE,public,attribute_setting,,0,0,0,0\n', 'Customer targets', '5.2.0')
        value['source_model'] = builtin_model('contrack-5.2.0')
        imported = self.s.import_profile(value, 'user')
        original_path = self.s.profiles / (imported['id'] + '.json')
        original_bytes = original_path.read_bytes()
        preview = self.action('preview', {'profile_id': imported['id'], 'scale': 100, 'seed': 1})
        self.assertEqual(preview['status'], 'SUCCESS', preview.get('error'))
        needs = preview['result']['plan']['diagnostics']['required_seed_tables']
        self.assertEqual([p['table'] for p in needs], ['public.attribute_setting'])
        self.assertTrue(needs[0]['can_set_target'])
        self.assertEqual(needs[0]['suggested_rows'], 4)
        before_databases = json.loads(json.dumps(self.host.databases))
        derived = self.s.set_parent_targets(preview['run_id'], [{'schema': 'public', 'table': 'attribute_setting', 'rows': 4}], 'user')
        self.assertNotEqual(derived['id'], imported['id'])
        parent = next(t for t in derived['profile']['tables'] if t['name'] == 'attribute_setting')
        self.assertEqual(parent['rows'], 4)
        self.assertFalse(parent['protected'])
        self.assertNotIn('statistics', parent)
        self.assertEqual(derived['derivation']['parent_targets'][0]['original_statistics']['status'], 'Unavailable')
        self.assertEqual(original_path.read_bytes(), original_bytes)
        self.assertEqual(self.host.databases, before_databases)
        self.assertEqual(SampleService(self.settings, self.s.runner).overview()['switch_profile']['imported']['id'], derived['id'])
        followup = self.action('preview', {'profile_id': derived['id'], 'scale': 100, 'seed': 1})
        self.assertEqual(followup['result']['plan']['issues'], [])
        adjusted_parent = next(t for t in followup['result']['plan']['tables'] if t['name'] == 'attribute_setting')
        self.assertTrue(adjusted_parent['recipe_override'])
        self.assertIsNone(adjusted_parent['original_rows'])
        revised = self.s.set_parent_targets(followup['run_id'], [{'schema': 'public', 'table': 'attribute_setting', 'rows': 8}], 'user')
        self.assertEqual(next(t for t in revised['profile']['tables'] if t['name'] == 'attribute_setting')['rows'], 8)
        self.assertEqual(revised['derivation']['parent_targets'][0]['original_statistics']['status'], 'Unavailable')
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.modules.contrack_environments.router import router
        from app.modules.contrack_environments.sample_api import service
        app = FastAPI()
        app.include_router(router, prefix='/api')
        app.dependency_overrides[service] = lambda: self.s
        for route in router.routes:
            for dependency in route.dependant.dependencies:
                if dependency.call is not service:
                    app.dependency_overrides[dependency.call] = lambda: SimpleNamespace(username='api-user')
        response = TestClient(app).post('/api/contrack-environments/data-samples/profiles/parent-targets', json={
            'preview_id': followup['run_id'], 'targets': [{'schema': 'public', 'table': 'attribute_setting', 'rows': 12}]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(next(t for t in response.json()['profile']['tables'] if t['name'] == 'attribute_setting')['rows'], 12)
        for targets in ([{'schema': 'public', 'table': 'contrack_user', 'rows': 1}],
                        [{'schema': 'public', 'table': 'attribute_setting', 'rows': -1}]):
            with self.assertRaises(EnvironmentError):
                self.s.set_parent_targets(preview['run_id'], targets, 'user')
        save_json(self.settings.path('current') / 'version.yaml', {**self.original, 'database': 'ct_changed'})
        with self.assertRaises(EnvironmentError) as error:
            self.s.set_parent_targets(preview['run_id'], [{'schema': 'public', 'table': 'attribute_setting', 'rows': 1}], 'user')
        self.assertEqual(error.exception.code, 'SAMPLE_SOURCE_CHANGED')

    def test_helper_fingerprint_rejects_same_protocol_with_stale_installed_policy(self):
        imported = self.s.import_profile(profile(), 'user')
        actual = self.host.check()
        actual['sampling_helper_fingerprint'] = '0' * 64
        with patch.object(self.host, 'check', return_value=actual), self.assertRaises(EnvironmentError) as caught:
            self.s.begin('preview', {'profile_id': imported['id'], 'scale': 100, 'seed': 1}, 'user')
        self.assertEqual(caught.exception.code, 'SAMPLE_HOST_UPDATE_REQUIRED')

    def test_old_preview_must_be_recreated_after_sampling_policy_upgrade(self):
        imported = self.s.import_profile(profile(), 'user')
        preview = self.action('preview', {'profile_id': imported['id'], 'scale': 100, 'seed': 1})
        state_path = self.s.job_dir(preview['run_id']) / 'state.yaml'
        old = read_yaml(state_path)
        old['sample_protocol'] = 5
        save_json(state_path, old)
        with self.assertRaises(EnvironmentError) as error:
            self.s.begin('build', {'preview_id': preview['run_id']}, 'user')
        self.assertEqual(error.exception.code, 'SAMPLE_PREVIEW_OUTDATED')

    def build(self):
        p = self.s.import_profile(profile(), 'demo-user')
        preview = self.action('preview', {'profile_id': p['id'], 'scale': 100, 'seed': 1})
        self.assertEqual(preview['status'], 'SUCCESS', preview)
        return self.action('build', {'preview_id': preview['run_id']})

    def test_customer_zip_import_build_validate_activate_uses_staging_and_keeps_collection_after_reload(self):
        from test_contrack_customer_profile import zip_bytes
        imported = self.s.import_zip(zip_bytes(), 'Customer collection', None, 'demo-user')
        self.assertEqual(imported['collection']['requested_rows'], 9)
        self.assertEqual(imported['profile']['schema_version'], '5.2.0')
        self.assertEqual(self.s.import_zip(zip_bytes(), 'Customer collection', None, 'demo-user')['id'], imported['id'])
        reloaded = SampleService(self.settings, self.s.runner)
        self.assertEqual(reloaded.profile(imported['id'])['collection'], imported['collection'])
        preview = self.action('preview', {'profile_id': imported['id'], 'scale': 100, 'seed': 1})
        self.assertEqual(preview['result']['plan']['issues'], [])
        build = self.action('build', {'preview_id': preview['run_id']})
        self.assertEqual(build['status'], 'SUCCESS', build)
        self.assertEqual(self.s.runtime.get_current_environment()['database'], 'ct_source')
        self.assertEqual([t['count'] for t in self.host.databases['ct_source']], [1, 1])
        self.assertEqual(self.action('validate', {'dataset_id': build['run_id']})['status'], 'SUCCESS')
        self.assertEqual(self.action('activate', {'dataset_id': build['run_id']})['status'], 'SUCCESS')
        current = self.s.runtime.get_current_environment()
        self.assertNotEqual(current['database'], 'ct_source')
        self.assertEqual([t['count'] for t in self.host.databases[current['database']]], [3, 6])
        self.assertIn('SECRET', self.jdbc.read_text())

    def test_build_fills_missing_filenames_in_clone_even_when_no_additional_rows_are_needed(self):
        f = metadata_table('file', count=2)
        names = ['project_id', 'branch_uuid', 'file_uuid', 'repository_uuid', 'repository_path']
        f['columns'] = [{'name': name, 'type': 'text', 'sql_type': 'text', 'nullable': name == 'repository_path',
                         'identity': False, 'generated': False, 'default': None} for name in names]
        f['pk'] = names[:3]
        self.host.databases['ct_source'] = [f]
        paths, writes = {'ct_source': 0}, []
        original_pg = self.host.pg_command
        def pg(tool, args, **kwargs):
            if tool == 'psql':
                query = next(a.split('=', 1)[1] for a in args if a.startswith('--command='))
                database = next(a.split('=', 1)[1] for a in args if a.startswith('--dbname='))
                if query.startswith('SELECT count(*)') and 'WHERE "repository_path"' in query:
                    return str(paths.get(database, 0))
                if query.startswith('UPDATE "public"."file"'):
                    self.assertNotEqual(database, 'ct_source')
                    writes.append((database, query))
                    paths[database] = self.host.databases[database][0]['count']
                    return ''
            return original_pg(tool, args, **kwargs)
        with patch.object(self.host, 'pg_command', side_effect=pg):
            imported = self.s.import_profile({'format_version': 1, 'name': 'Filename backfill', 'schema_version': '5.2.0',
                'tables': [{'schema': 'public', 'name': 'file', 'rows': 2}]}, 'user')
            preview = self.action('preview', {'profile_id': imported['id'], 'scale': 100, 'seed': 1})
            self.assertEqual(preview['result']['plan']['issues'], [])
            self.assertEqual(preview['result']['plan']['additional_rows'], 0)
            self.assertEqual(preview['result']['plan']['tables'][0]['filename_backfill'], 2)
            build = self.action('build', {'preview_id': preview['run_id']})
            self.assertEqual(build['status'], 'SUCCESS', build)
            self.assertEqual(len(writes), 1)
            self.assertEqual(writes[0][0], build['working_database'])
            self.assertEqual(paths['ct_source'], 0)
            self.assertEqual(paths[build['working_database']], 2)
            self.assertEqual(self.s.runtime.get_current_environment(), self.original)
            validate = self.action('validate', {'dataset_id': build['run_id']})
            self.assertEqual(validate['status'], 'SUCCESS', validate)

    def test_zip_can_be_staged_before_first_switch_and_attaches_model_for_selected_schema_only(self):
        from test_contrack_customer_profile import zip_bytes
        (self.settings.path('current') / 'version.yaml').unlink()
        with self.assertRaisesRegex(EnvironmentError, 'Switch an environment'):
            self.s.import_zip(zip_bytes(), 'Collection', None, 'user')
        known = CSV_DATA.replace('public,items,', 'public,attribute,').replace(',TRUE,', ',FALSE,')
        imported = self.s.import_zip(zip_bytes(content=known), 'Collection', '5.2.2', 'user')
        self.assertEqual(imported['profile']['source_model']['id'], 'contrack-5.2.2')
        self.assertNotIn('source_model', self.s.import_zip(zip_bytes(), 'Collection', '5.2.0', 'user')['profile'])

    def test_h2_zip_import_build_validate_activate_preserves_unknown_counters_and_live_source(self):
        from test_contrack_customer_profile import h2_members, zip_bytes
        imported = self.s.import_zip(zip_bytes(h2_members()), 'H2 collection', None, 'demo-user')
        self.assertEqual(imported['collection']['source_database'], 'H2')
        self.assertEqual(self.s.overview()['switch_profile']['imported']['id'], imported['id'])
        self.assertIsNone(SampleService(self.settings, self.s.runner).profile(imported['id'])['profile']['tables'][0]['statistics']['index_bytes'])
        preview = self.action('preview', {'profile_id': imported['id'], 'scale': 100, 'seed': 1})
        self.assertEqual(preview['result']['plan']['issues'], [])
        self.assertIsNone(preview['result']['plan']['tables'][0]['statistics']['table_bytes'])
        build = self.action('build', {'preview_id': preview['run_id']})
        self.assertEqual(build['status'], 'SUCCESS', build)
        self.assertEqual(self.s.runtime.get_current_environment()['database'], 'ct_source')
        self.assertEqual([t['count'] for t in self.host.databases['ct_source']], [1, 1])
        self.assertEqual(self.action('validate', {'dataset_id': build['run_id']})['status'], 'SUCCESS')
        self.assertEqual(self.action('activate', {'dataset_id': build['run_id']})['status'], 'SUCCESS')
        current = self.s.runtime.get_current_environment()
        self.assertEqual([t['count'] for t in self.host.databases[current['database']]], [3, 6])

    def test_h2_zip_staged_for_war_attaches_selected_contrack_model_after_identifier_mapping(self):
        from test_contrack_customer_profile import H2_DATA, h2_members, zip_bytes
        (self.settings.path('current') / 'version.yaml').unlink()
        content = H2_DATA.replace('ITEMS,', 'ATTRIBUTE,')
        for version in ('5.2.0', '5.2.1', '5.2.2'):
            with self.subTest(version=version):
                imported = self.s.import_zip(zip_bytes(h2_members(content)), 'H2', version, 'demo-user')
                self.assertEqual(imported['profile']['source_model']['id'], 'contrack-' + version)
                self.assertEqual(imported['profile']['tables'][0]['name'], 'attribute')
                self.assertEqual(imported['collection']['source_database'], 'H2')

    def test_switch_link_is_recovered_only_for_running_matching_environment(self):
        from test_contrack_customer_profile import zip_bytes
        imported = self.s.import_zip(zip_bytes(), 'Collection', None, 'user')
        save_json(self.settings.path('runs') / self.original_id / 'request.yaml', {'sample_profile_id': imported['id']})
        linked = SampleService(self.settings, self.s.runner).overview()['switch_profile']
        self.assertEqual(linked['run_id'], self.original_id)
        self.assertEqual(linked['imported']['id'], imported['id'])
        save_json(self.settings.path('current') / 'version.yaml', {**self.original, 'status': 'UNKNOWN'})
        self.assertIsNone(self.s.overview()['switch_profile'])
        save_json(self.settings.path('current') / 'version.yaml', {**self.original, 'schema_version': '5.2.2'})
        self.assertIn('does not match', self.s.overview()['switch_profile']['error'])
        self.s.profiles.joinpath(imported['id'] + '.json').unlink()
        self.assertIn('missing', self.s.overview()['switch_profile']['error'])

    def test_full_workflow_keeps_live_db_and_war_until_activation_and_can_publish_validated_snapshot(self):
        original_jdbc = self.jdbc.read_bytes()
        build = self.build()
        self.assertEqual(build['status'], 'SUCCESS', build)
        dataset_id = build['run_id']
        dataset = read_yaml(self.s.job_dir(dataset_id) / 'dataset.json')
        self.assertEqual(dataset['status'], 'BUILT')
        self.assertEqual([t['count'] for t in self.host.databases[dataset['database']]], [3, 6])
        self.assertEqual([t['count'] for t in self.host.databases['ct_source']], [1, 1])
        self.assertEqual(self.jdbc.read_bytes(), original_jdbc)
        self.assertNotIn('stop', self.host.calls)
        self.assertEqual(RunHistoryService(self.settings).list()['total'], 1)
        validate = self.action('validate', {'dataset_id': dataset_id})
        self.assertEqual(validate['status'], 'SUCCESS', validate)
        self.assertEqual(self.action('activate', {'dataset_id': dataset_id})['status'], 'SUCCESS')
        current = self.s.runtime.get_current_environment()
        self.assertEqual(current['database'], dataset['database'])
        self.assertEqual(current['war'], self.original['war'])
        self.assertEqual((self.host.server / 'webapps/app.war').read_bytes(), b'unchanged WAR')
        published = self.action('publish', {'dataset_id': dataset_id})
        self.assertEqual(published['status'], 'SUCCESS', published)
        baseline_id = published['result']['baseline_id']
        catalog = VersionCatalogService(self.settings, war_database_only=True)
        self.assertIn(baseline_id, catalog.databases)
        DatabaseBaseline.model_validate(read_yaml(self.root / 'catalog/databases/5.2.0' / ('sample-' + dataset_id) / 'manifest.yaml'))
        self.assertNotIn('SECRET', json.dumps(self.s.overview()))

    def test_composite_key_build_and_validation_keep_current_database_unchanged(self):
        self.host.databases['ct_source'][1]['pk'] = ['project_id', 'id']
        build = self.build()
        self.assertEqual(build['status'], 'SUCCESS', build)
        dataset = read_yaml(self.s.job_dir(build['run_id']) / 'dataset.json')
        entry = next(t for t in dataset['plan']['tables'] if t['name'] == 'items')
        self.assertEqual(entry['generation']['strategy'], 'seed')
        self.assertEqual(entry['generation']['generated_columns'], ['id'])
        validated = self.action('validate', {'dataset_id': build['run_id']})
        self.assertEqual(validated['status'], 'SUCCESS', validated)
        self.assertEqual(self.s.runtime.get_current_environment()['database'], 'ct_source')
        self.assertEqual([t['count'] for t in self.host.databases['ct_source']], [1, 1])
        self.assertNotIn('stop', self.host.calls)

    def test_metadata_only_missing_backup_is_reported_and_does_not_block_existing_tables(self):
        imported = self.s.import_csv(CSV_METADATA_ONLY.replace('public,projects,', 'public,projects_backup,'), 'Customer', 'user')
        preview = self.action('preview', {'profile_id': imported['id'], 'scale': 100, 'seed': 1})
        self.assertEqual(preview['status'], 'SUCCESS', preview)
        self.assertEqual(preview['result']['plan']['issues'], [])
        self.assertEqual(preview['result']['plan']['skipped_tables'][0]['name'], 'projects_backup')
        build = self.action('build', {'preview_id': preview['run_id']})
        self.assertEqual(build['status'], 'SUCCESS', build)
        self.assertEqual([t['name'] for t in self.host.databases[build['working_database']]], ['projects', 'items'])

    def test_activate_without_validation_fails_without_stopping_tomcat(self):
        built = self.build()
        result = self.action('activate', {'dataset_id': built['run_id']})
        self.assertEqual(result['error']['code'], 'SAMPLE_NOT_VALIDATED')
        self.assertNotIn('stop', self.host.calls)

    def test_activation_health_failure_restores_jdbc_and_current_and_retains_candidate(self):
        built = self.build()
        self.action('validate', {'dataset_id': built['run_id']})
        before = self.jdbc.read_bytes()
        self.host.fail_health = True
        result = self.action('activate', {'dataset_id': built['run_id']})
        self.assertEqual(result['status'], 'FAILED')
        self.assertEqual(self.jdbc.read_bytes(), before)
        self.assertEqual(self.s.runtime.get_current_environment(), self.original)
        self.assertIn('Previous JDBC/database restored', result['log'])
        self.assertGreater(len(self.host.databases), 1)

    def test_source_change_blocks_build_and_activation(self):
        built = self.build()
        self.action('validate', {'dataset_id': built['run_id']})
        self.jdbc.write_text(self.jdbc.read_text() + '# externally changed\n')
        result = self.action('activate', {'dataset_id': built['run_id']})
        self.assertEqual(result['error']['code'], 'SAMPLE_SOURCE_CHANGED')
        self.assertNotIn('stop', self.host.calls)

    def test_reference_failure_persists_the_actual_child_parent_and_evidence_without_values(self):
        built = self.build()
        original_sql = self.host.sql
        for evidence in (None, 'feature_ownership_policy'):
            with self.subTest(evidence=evidence):
                def model(_profile, raw, *_args):
                    data = copy.deepcopy(raw)
                    fk = next(t for t in data if t['name'] == 'items')['fks'][0]
                    fk['name'] = 'DO_NOT_LOG_CONSTRAINT'
                    if evidence:
                        fk['sample_evidence'] = evidence
                    return data, [], []
                def orphan(database, query):
                    if query.startswith('SELECT EXISTS') and 'FROM "public"."items" c' in query:
                        return 't'
                    return original_sql(database, query)
                with patch('app.modules.contrack_environments.sample_runner.effective_metadata', side_effect=model), patch.object(self.host, 'sql', side_effect=orphan):
                    result = self.action('validate', {'dataset_id': built['run_id']})
                expected = 'SAMPLE_SAMPLING_REFERENCE_INVALID' if evidence else 'SAMPLE_FOREIGN_KEY_INVALID'
                self.assertEqual(result['error']['code'], expected, result)
                self.assertEqual(result['error']['reference']['table'], 'public.items')
                self.assertEqual(result['error']['reference']['columns'], ['project_id'])
                self.assertEqual(result['error']['reference']['parent'], 'public.projects')
                self.assertIn('public.items(project_id) -> public.projects(id)', result['error']['message'])
                self.assertIn('public.items(project_id) -> public.projects(id)', result['log'])
                self.assertNotIn('DO_NOT_LOG_CONSTRAINT', result['log'])
                self.assertEqual(self.s.runtime.get_current_environment(), self.original)

    def test_preview_reports_retained_baseline_orphans_before_build(self):
        imported = self.s.import_profile(profile(), 'user')
        original_sql = self.host.sql
        def orphan(database, query):
            if database == 'ct_source' and query.startswith('SELECT EXISTS') and 'FROM "public"."items" c' in query:
                return 't'
            return original_sql(database, query)
        with patch.object(self.host, 'sql', side_effect=orphan):
            result = self.action('preview', {'profile_id': imported['id'], 'scale': 100, 'seed': 1})
        self.assertEqual(result['status'], 'SUCCESS', result)
        plan = result['result']['plan']
        self.assertTrue(any('Baseline rows have an invalid reference' in issue for issue in plan['issues']))
        self.assertEqual(plan['diagnostics']['baseline_reference_issues'][0]['table'], 'public.items')
        with self.assertRaises(EnvironmentError) as error:
            self.s.begin('build', {'preview_id': result['run_id']}, 'user')
        self.assertEqual(error.exception.code, 'SAMPLE_PREVIEW_REQUIRED')
        self.assertEqual(list(self.host.databases), ['ct_source'])

    def test_build_rechecks_cloned_baseline_before_any_generation(self):
        imported = self.s.import_profile(profile(), 'user')
        preview = self.action('preview', {'profile_id': imported['id'], 'scale': 100, 'seed': 1})
        original_sql = self.host.sql
        def orphan(database, query):
            if database.startswith('ct_ds_') and query.startswith('SELECT EXISTS') and 'FROM "public"."items" c' in query:
                return 't'
            return original_sql(database, query)
        with patch.object(self.host, 'sql', side_effect=orphan):
            result = self.action('build', {'preview_id': preview['run_id']})
        self.assertEqual(result['error']['code'], 'SAMPLE_FOREIGN_KEY_INVALID', result)
        self.assertEqual(result['step'], 'baseline_references')
        self.assertFalse(any('INSERT INTO' in query for _, query in self.host.queries))
        self.assertEqual(self.s.runtime.get_current_environment(), self.original)

    def test_diversion_cleanup_workflow_preserves_source_dump_and_activates_only_repaired_clone(self):
        from test_contrack_source_model import table, root
        keys = ['project_id', 'branch_uuid', 'product_uuid']
        self.host.databases['ct_source'] = [root(), table('branch', keys[:2], keys[:2], 1),
            table('product', keys, keys, 20), table('diversion_situation', keys, keys, 17)]
        orphans, writes = {'ct_source': 17}, []
        original_sql = self.host.sql
        def sql(database, query):
            if '"diversion_situation" c' in query and query.startswith('SELECT count(*)'):
                return str(orphans.get(database, 17))
            if '"diversion_situation" c' in query and query.startswith('SELECT EXISTS'):
                return 'f' if ' AND NOT(c."project_id"' in query else ('t' if orphans.get(database, 17) else 'f')
            if query.startswith('WITH removed AS'):
                self.assertNotEqual(database, 'ct_source')
                removed = orphans.get(database, 17)
                next(t for t in self.host.databases[database] if t['name'] == 'diversion_situation')['count'] -= removed
                orphans[database] = 0
                writes.append(database)
                return str(removed)
            if 'INSERT INTO "public"."diversion_situation"' in query:
                next(t for t in self.host.databases[database] if t['name'] == 'diversion_situation')['count'] = 17
                writes.append(database)
                return ''
            return original_sql(database, query)
        with patch.object(self.host, 'sql', side_effect=sql):
            imported = self.s.import_profile({'format_version': 1, 'name': 'Diversion cleanup', 'schema_version': '5.2.0',
                'tables': [{'schema': 'public', 'name': 'diversion_situation', 'rows': 17}]}, 'user')
            preview = self.action('preview', {'profile_id': imported['id'], 'scale': 100, 'seed': 1})
            self.assertEqual(preview['result']['plan']['issues'], [], preview)
            self.assertEqual(preview['result']['plan']['tables'][0]['baseline_excluded'], 17)
            self.assertEqual(writes, [])
            built = self.action('build', {'preview_id': preview['run_id']})
            self.assertEqual(built['status'], 'SUCCESS', built)
            data = read_yaml(self.s.job_dir(built['run_id']) / 'dataset.json')
            self.assertEqual(data['baseline_cleanup'], [{'table': 'public.diversion_situation', 'excluded_rows': 17, 'reason': 'missing_project'}])
            self.assertEqual(set(writes), {built['working_database']})
            snapshot = json.loads((self.s.job_dir(built['run_id']) / 'source.dump').read_bytes())
            self.assertEqual(next(t['count'] for t in snapshot if t['name'] == 'diversion_situation'), 17)
            self.assertEqual(orphans['ct_source'], 17)
            self.assertEqual(self.s.runtime.get_current_environment(), self.original)
            self.assertEqual(self.action('validate', {'dataset_id': built['run_id']})['status'], 'SUCCESS')
            self.assertEqual(self.action('activate', {'dataset_id': built['run_id']})['status'], 'SUCCESS')
            self.assertEqual(self.s.runtime.get_current_environment()['database'], built['working_database'])
            self.assertEqual(orphans['ct_source'], 17)

    def test_changed_counts_and_schema_are_not_activated(self):
        built = self.build()
        self.action('validate', {'dataset_id': built['run_id']})
        database = built['result']['database']
        self.host.databases[database][0]['count'] += 1
        result = self.action('activate', {'dataset_id': built['run_id']})
        self.assertEqual(result['error']['code'], 'SAMPLE_ROW_COUNT_MISMATCH')
        self.assertNotIn('stop', self.host.calls)

    def test_restore_failure_does_not_mutate_live_db_or_jdbc(self):
        self.host.fail_restore = True
        built = self.build()
        self.assertEqual(built['status'], 'FAILED')
        self.assertEqual(self.s.runtime.get_current_environment(), self.original)
        self.host.assert_jdbc('ct_source')

    def test_failed_activation_and_failed_rollback_leave_unknown_and_block_more_builds(self):
        built = self.build()
        self.action('validate', {'dataset_id': built['run_id']})
        with patch.object(self.host, 'health', side_effect=RunnerError('APPLICATION_HEALTH_FAILED')):
            result = self.action('activate', {'dataset_id': built['run_id']})
        self.assertEqual(result['status'], 'FAILED')
        self.assertEqual(self.s.runtime.get_current_environment()['status'], 'UNKNOWN')
        self.assertIn('[rollback] FAILED', result['log'])
        with self.assertRaises(EnvironmentError): self.s.ready()

    def test_modified_validated_archive_is_not_published(self):
        built = self.build()
        self.action('validate', {'dataset_id': built['run_id']})
        (self.s.job_dir(built['run_id']) / 'validated.dump').write_bytes(b'modified archive')
        result = self.action('publish', {'dataset_id': built['run_id']})
        self.assertEqual(result['error']['code'], 'SAMPLE_NOT_VALIDATED')
        self.assertEqual(len(VersionCatalogService(self.settings, war_database_only=True).databases), 2)

    def test_source_change_after_preview_blocks_clone_before_any_database_is_created(self):
        p = self.s.import_profile(profile(), 'user')
        preview = self.action('preview', {'profile_id': p['id'], 'scale': 100, 'seed': 1})
        self.jdbc.write_text(self.jdbc.read_text() + '# externally changed\n')
        result = self.action('build', {'preview_id': preview['run_id']})
        self.assertEqual(result['error']['code'], 'SAMPLE_SOURCE_CHANGED')
        self.assertEqual(list(self.host.databases), ['ct_source'])

    def test_manual_war_replacement_cannot_be_treated_as_the_successful_switched_version(self):
        self.host.target.write_bytes(b'unrecorded replacement')
        p = self.s.import_profile(profile(), 'user')
        result = self.action('preview', {'profile_id': p['id'], 'scale': 100, 'seed': 1})
        self.assertEqual(result['error']['code'], 'SAMPLE_SOURCE_WAR_CHANGED')
        self.assertEqual(list(self.host.databases), ['ct_source'])

    def test_published_snapshot_is_idempotent_and_does_not_reexport_live_test_mutations(self):
        built = self.build()
        self.action('validate', {'dataset_id': built['run_id']})
        first = self.action('publish', {'dataset_id': built['run_id']})
        second = self.action('publish', {'dataset_id': built['run_id']})
        self.assertEqual(first['result'], second['result'])
        self.assertEqual(len(VersionCatalogService(self.settings, war_database_only=True).databases), 3)

    def test_profile_import_is_idempotent_and_invalid_profiles_cannot_queue(self):
        first = self.s.import_profile(profile(), 'user')
        second = self.s.import_profile(profile(), 'user')
        self.assertEqual(first['id'], second['id'])
        p = profile()
        p['tables'][0]['columns'] = {'name': {'kind': 'constant', 'value': float('nan')}}
        with self.assertRaises(EnvironmentError): self.s.import_profile(p, 'user')

    def test_builtin_project_profile_expands_model_and_csv_uses_only_matching_version(self):
        path = Path(__file__).resolve().parents[2] / 'deploy/contrack-environments/contrack-5.2.2-sample.example.json'
        imported = self.s.import_profile(json.loads(path.read_text(encoding='utf-8')), 'user')
        self.assertEqual(imported['profile']['source_model']['id'], 'contrack-5.2.2')
        self.assertFalse(imported['profile']['source_model']['provenance']['live_database_verified'])
        self.assertEqual(imported['profile']['target_mode'], 'minimum')
        self.assertNotIn('source_model', self.s.import_csv(CSV_DATA, 'Older DB', 'user')['profile'])
        save_json(self.settings.path('current') / 'version.yaml', {**self.original, 'schema_version': '5.2.2'})
        csv = self.s.import_csv(CSV_DATA.replace('public,items,', 'public,attribute,'), 'Current DB', 'user')
        self.assertEqual(csv['profile']['source_model']['id'], 'contrack-5.2.2')
        generic = self.s.import_csv(CSV_DATA, 'Generic DB tables', 'user')
        self.assertNotIn('source_model', generic['profile'])
        preview = self.action('preview', {'profile_id': generic['id'], 'scale': 100, 'seed': 1})
        self.assertEqual(preview['status'], 'SUCCESS', preview)
        self.assertFalse(any(t['protected'] for t in preview['result']['plan']['tables']))
        self.assertEqual([t['count'] for t in self.host.databases['ct_source']], [1, 1])

    def test_521_csv_and_zip_imports_attach_the_matching_model_and_keep_old_profiles_immutable(self):
        from test_contrack_customer_profile import zip_bytes
        old = self.s.import_profile({**profile(), 'schema_version': '5.2.1'}, 'user')
        save_json(self.settings.path('current') / 'version.yaml', {**self.original, 'schema_version': '5.2.1'})
        known = CSV_DATA.replace('public,items,', 'public,attribute,').replace(',TRUE,', ',FALSE,')
        for imported in (self.s.import_csv(known, '5.2.1 CSV', 'user'),
                         self.s.import_zip(zip_bytes(content=known), '5.2.1 ZIP', None, 'user')):
            self.assertEqual(imported['profile']['source_model']['id'], 'contrack-5.2.1')
            self.assertEqual(imported['profile']['source_model']['schema_version'], '5.2.1')
            self.assertNotEqual(imported['id'], old['id'])
        self.assertNotIn('source_model', self.s.profile(old['id'])['profile'])

    def test_520_inputs_attach_exact_model_and_new_preview_upgrades_legacy_input_without_rewriting_it(self):
        from test_contrack_customer_profile import zip_bytes
        known = CSV_DATA.replace('public,items,', 'public,branch,').replace(',TRUE,', ',FALSE,')
        for imported in (self.s.import_csv(known, '5.2.0 CSV', 'user'),
                         self.s.import_zip(zip_bytes(content=known), '5.2.0 ZIP', None, 'user'),
                         self.s.import_profile({'format_version': 1, 'name': '5.2.0 JSON', 'schema_version': '5.2.0',
                             'tables': [{'schema': 'public', 'name': 'branch', 'rows': 4}]}, 'user')):
            self.assertEqual(imported['profile']['source_model']['id'], 'contrack-5.2.0')
        legacy = {'format_version': 1, 'name': 'Old input without model', 'schema_version': '5.2.0',
                  'tables': [{'schema': 'public', 'name': 'branch', 'rows': 4}]}
        legacy = validate_profile(legacy)
        from app.modules.contrack_environments.sample_profile import fingerprint
        legacy_id = 'profile-' + fingerprint(legacy)[:24]
        path = self.s.profiles / (legacy_id + '.json')
        save_json(path, {'id': legacy_id, 'profile': legacy, 'actor': 'old-backend', 'imported_at': '2026-12-01'})
        original_bytes = path.read_bytes()
        state, lock = self.s.begin('preview', {'profile_id': legacy_id, 'scale': 100, 'seed': 1}, 'user')
        lock.release()
        self.assertEqual(state['input_profile_id'], legacy_id)
        self.assertEqual(state['resolved_profile']['source_model'], 'contrack-5.2.0')
        self.assertNotEqual(state['resolved_profile']['id'], legacy_id)
        request = read_yaml(self.s.job_dir(state['run_id']) / 'host-request.json')
        self.assertEqual(request['payload']['profile']['source_model']['schema_version'], '5.2.0')
        self.assertEqual(path.read_bytes(), original_bytes)

    def test_preview_does_not_apply_a_model_from_the_war_label_to_a_different_db_schema(self):
        imported = self.s.import_profile(profile(), 'user')
        save_json(self.settings.path('current') / 'version.yaml', {**self.original, 'schema_version': '5.2.1'})
        with self.assertRaisesRegex(EnvironmentError, 'does not match'):
            self.s.begin('preview', {'profile_id': imported['id'], 'scale': 100, 'seed': 1}, 'user')

    def test_csv_profile_uses_running_schema_and_builds_only_in_staging(self):
        imported = self.s.import_csv(CSV_DATA, 'Customer CSV', 'user')
        self.assertEqual(imported['profile']['schema_version'], '5.2.0')
        self.assertEqual(self.s.import_csv(CSV_DATA, 'Customer CSV', 'user')['id'], imported['id'])
        preview = self.action('preview', {'profile_id': imported['id'], 'scale': 100, 'seed': 1})
        self.assertEqual(preview['status'], 'SUCCESS', preview)
        self.assertEqual(preview['result']['plan']['tables'][0]['statistics']['index_bytes'], 32768)
        build = self.action('build', {'preview_id': preview['run_id']})
        self.assertEqual(build['status'], 'SUCCESS', build)
        self.assertEqual([t['count'] for t in self.host.databases[build['working_database']]], [3, 6])
        self.assertEqual([t['count'] for t in self.host.databases['ct_source']], [1, 1])
        self.assertNotIn('stop', self.host.calls)
        self.assertFalse(any(q.startswith('CREATE INDEX') for _, q in self.host.queries))

    def test_csv_import_requires_current_environment_and_leaves_no_partial_profile_on_error(self):
        with self.assertRaisesRegex(EnvironmentError, 'CSV row 2'):
            self.s.import_csv(CSV_HEADER + 'Estimated,None,FALSE,public,items,-1,0,0,0,0', 'Customer', 'user')
        self.assertFalse(self.s.profiles.exists())
        save_json(self.settings.path('current') / 'version.yaml', {**self.original, 'status': 'UNKNOWN'})
        with self.assertRaises(EnvironmentError) as caught:
            self.s.import_csv(CSV_DATA, 'Customer', 'user')
        self.assertEqual(caught.exception.code, 'SAMPLE_ENVIRONMENT_NOT_READY')

    def test_metadata_only_rows_survive_import_build_and_validation_without_insertion(self):
        imported = self.s.import_csv(CSV_METADATA_ONLY, 'Metadata measurements', 'user')
        preview = self.action('preview', {'profile_id': imported['id'], 'scale': 100, 'seed': 1})
        self.assertEqual(preview['status'], 'SUCCESS', preview)
        build = self.action('build', {'preview_id': preview['run_id']})
        self.assertEqual(build['status'], 'SUCCESS', build)
        self.assertEqual([t['count'] for t in self.host.databases[build['working_database']]], [1, 6])
        self.assertFalse(any('INSERT INTO "public"."projects"' in query for _, query in self.host.queries))
        validated = self.action('validate', {'dataset_id': build['run_id']})
        self.assertEqual(validated['status'], 'SUCCESS', validated)
        self.assertEqual([t['count'] for t in self.host.databases['ct_source']], [1, 1])
        self.assertNotIn('stop', self.host.calls)

    def test_old_host_is_rejected_before_queueing_profiles_with_statistics(self):
        imported = self.s.import_csv(CSV_DATA, 'Customer CSV', 'user')
        actual = self.host.check()
        actual['data_samples_protocol'] = 4
        with patch.object(self.host, 'check', return_value=actual), self.assertRaises(EnvironmentError) as caught:
            self.s.begin('preview', {'profile_id': imported['id'], 'scale': 100, 'seed': 1}, 'user')
        self.assertEqual(caught.exception.code, 'SAMPLE_HOST_UPDATE_REQUIRED')
        self.assertFalse(EnvironmentLock.busy(self.settings.path('lock')))

    def test_existing_host_lock_blocks_sample_jobs_and_host_request_cannot_replay(self):
        p = self.s.import_profile(profile(), 'user')
        lock_path = self.settings.path('lock')
        with file_lock(lock_path.with_name(lock_path.name + '.host')), self.assertRaises(EnvironmentError):
            self.s.begin('preview', {'profile_id': p['id'], 'scale': 100, 'seed': 1}, 'user')
        state, lock = self.s.begin('preview', {'profile_id': p['id'], 'scale': 100, 'seed': 1}, 'user')
        try:
            self.host.run(state['run_id'])
            with self.assertRaises(FileExistsError): self.host.run(state['run_id'])
        finally:
            lock.release()

    def test_interrupted_job_is_reported_without_destroying_host_progress(self):
        p = self.s.import_profile(profile(), 'user')
        state, lock = self.s.begin('preview', {'profile_id': p['id'], 'scale': 100, 'seed': 1}, 'user')
        lock.release()
        self.assertEqual(self.s.get_job(state['run_id'])['status'], 'INTERRUPTED')
        self.assertEqual(read_yaml(self.s.job_dir(state['run_id']) / 'state.yaml')['status'], 'QUEUED')

    def test_api_permission_validation_and_background_job_roundtrip(self):
        from app.modules.contrack_environments.router import router
        from app.modules.contrack_environments.sample_api import service
        app = FastAPI()
        app.include_router(router, prefix='/api')
        app.dependency_overrides[service] = lambda: self.s
        client = TestClient(app)
        base = '/api/contrack-environments/data-samples'
        self.assertEqual(client.get(base).status_code, 401)
        self.assertEqual(client.post(base + '/profiles/parent-targets', json={'preview_id': '20261202T010101-aaaaaaaaaaaa',
            'targets': [{'schema': 'public', 'table': 'attribute_setting', 'rows': 1}]}).status_code, 401)
        self.assertEqual(client.post(base + '/profiles/csv', json={'name': 'Customer', 'content': CSV_DATA}).status_code, 401)
        from test_contrack_customer_profile import zip_bytes
        self.assertEqual(client.post(base + '/profiles/zip', files={'file': ('collection.zip', zip_bytes(), 'application/zip')}).status_code, 401)
        for route in router.routes:
            for dependency in route.dependant.dependencies:
                if dependency.call is not service:
                    app.dependency_overrides[dependency.call] = lambda: SimpleNamespace(username='api-user')
        imported = client.post(base + '/profiles', json={'profile': profile()})
        self.assertEqual(imported.status_code, 200, imported.text)
        invalid_target = client.post(base + '/profiles/parent-targets', json={'preview_id': '20261202T010101-aaaaaaaaaaaa',
            'targets': [{'schema': 'public', 'table': 'attribute_setting', 'rows': 0}]})
        self.assertEqual(invalid_target.status_code, 422)
        zipped = client.post(base + '/profiles/zip', files={'file': ('collection.zip', zip_bytes(), 'application/zip')})
        self.assertEqual(zipped.status_code, 200, zipped.text)
        self.assertEqual(zipped.json()['profile']['schema_version'], '5.2.0')
        self.assertEqual(zipped.json()['collection']['table_count'], 2)
        staged = client.post(base + '/profiles/zip', data={'schema_version': '5.2.2'}, files={'file': ('collection.zip', zip_bytes(content=CSV_DATA.replace('public,items,', 'public,attribute,').replace(',TRUE,', ',FALSE,')), 'application/zip')})
        self.assertEqual(staged.status_code, 200, staged.text)
        self.assertEqual(staged.json()['profile']['source_model']['id'], 'contrack-5.2.2')
        rejected = client.post(base + '/profiles/zip', files={'file': ('bad.zip', b'bad zip', 'application/zip')})
        self.assertEqual(rejected.status_code, 400)
        self.assertIn('ZIP', rejected.json()['detail'])
        imported_csv = client.post(base + '/profiles/csv', json={'name': 'Customer CSV', 'content': CSV_DATA})
        self.assertEqual(imported_csv.status_code, 200, imported_csv.text)
        self.assertEqual(imported_csv.json()['profile']['schema_version'], '5.2.0')
        metadata_csv = client.post(base + '/profiles/csv', json={'name': 'Metadata only', 'content': CSV_METADATA_ONLY})
        self.assertEqual(metadata_csv.status_code, 200, metadata_csv.text)
        self.assertIsNone(metadata_csv.json()['profile']['tables'][1]['rows'])
        self.assertTrue(metadata_csv.json()['profile']['tables'][1]['protected'])
        self.assertEqual(client.post(base + '/profiles/csv', json={'name': 'Customer', 'content': CSV_DATA, 'schema_version': 'other'}).status_code, 422)
        invalid_csv = client.post(base + '/profiles/csv', json={'name': 'Customer', 'content': CSV_HEADER + 'bad'})
        self.assertEqual(invalid_csv.status_code, 400, invalid_csv.text)
        self.assertIn('CSV row 2', invalid_csv.json()['detail'])
        payload = {'profile_id': imported.json()['id']}
        self.assertEqual(client.post(base + '/preview', json={**payload, 'sql': 'DROP DATABASE postgres'}).status_code, 422)
        queued = client.post(base + '/preview', json=payload)
        self.assertEqual(queued.status_code, 202, queued.text)
        job = client.get(base + '/jobs/' + queued.json()['run_id'])
        self.assertEqual(job.json()['status'], 'SUCCESS', job.text)
        self.assertEqual(job.json()['result']['plan']['scale'], 100)
        self.assertEqual(job.json()['result']['plan']['seed'], 1)
        self.assertEqual([t['target'] for t in job.json()['result']['plan']['tables']], [6, 3])
        queued_csv = client.post(base + '/preview', json={**payload, 'profile_id': imported_csv.json()['id']})
        self.assertEqual(queued_csv.status_code, 202, queued_csv.text)
        csv_job = client.get(base + '/jobs/' + queued_csv.json()['run_id'])
        self.assertEqual(csv_job.json()['status'], 'SUCCESS', csv_job.text)
        self.assertEqual(csv_job.json()['result']['plan']['tables'][0]['statistics']['dead_tuples'], 30)
