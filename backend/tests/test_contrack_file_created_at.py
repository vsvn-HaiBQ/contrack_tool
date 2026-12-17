"""ConTrack FileResponse.createdAt requires a parseable, non-null file.created_at."""
import copy
import json
import os
import tempfile
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.modules.contrack_environments.host_runner import RunnerError
from app.modules.contrack_environments.sample_profile import ProfileError, make_plan, table_key, validate_profile
from app.modules.contrack_environments.sample_runner import SampleRunner, SCHEMA_SQL
from app.modules.contrack_environments.source_model import effective_metadata
import test_contrack_data_samples as workflows
import test_contrack_data_samples_sql as sql_checks
from test_contrack_scoped_samples import scoped_profile


def file_metadata():
    table = workflows.metadata_table('file')
    table['columns'] += [{'name': 'created_at', 'type': 'timestamp', 'sql_type': 'timestamp without time zone',
                         'nullable': True, 'generated': False, 'identity': False, 'default': None}]
    table['columns'] += [{'name': name, 'type': 'text', 'sql_type': 'text', 'nullable': False,
                         'generated': False, 'identity': False, 'default': None} for name in ('project_id', 'branch_uuid')]
    return table


class FileTimestampTests(unittest.TestCase):
    def test_import_rejects_null_unparseable_or_unsupported_created_at_rules(self):
        for rule in ({'kind': 'constant', 'value': None}, {'kind': 'constant', 'value': 'infinity'},
                     {'kind': 'constant', 'value': '2026-02-30'}, {'kind': 'constant', 'value': '10000-01-01'},
                     {'kind': 'choice', 'values': ['2026-01-01', None]}, {'kind': 'sequence', 'start': 1}):
            with self.subTest(rule=rule), self.assertRaisesRegex(ProfileError, 'file.created_at'):
                validate_profile({'format_version': 1, 'name': 'Invalid timestamp', 'schema_version': '5.2.0',
                    'tables': [{'schema': 'public', 'name': 'file', 'rows': 1, 'columns': {'created_at': rule}}]})
        for value in ('2026-01-02', '2026-01-02T03:04:05.123456Z', '2026-01-02 03:04:05+09:00'):
            validate_profile({'format_version': 1, 'name': 'Timestamp', 'schema_version': '5.2.0',
                'tables': [{'schema': 'public', 'name': 'file', 'rows': 1,
                            'columns': {'created_at': {'kind': 'constant', 'value': value}}}]})

    def test_preview_rejects_unsupported_types_and_generated_creation_columns(self):
        profile = {'format_version': 1, 'name': 'Timestamps', 'schema_version': 'custom',
                   'tables': [{'schema': 'public', 'name': 'file', 'rows': 1}]}
        for typ, generated in [('text', False), ('timestamp', True)]:
            table = file_metadata(); next(c for c in table['columns'] if c['name'] == 'created_at').update(type=typ, generated=generated)
            self.assertTrue(any('file.created_at' in issue for issue in make_plan(profile, [table], 100, 1)['issues']))

    def test_repair_never_broadens_scope_or_mutates_source_database_and_protected_rows(self):
        table = file_metadata()
        entry = {'protected': False, 'scope_targets': [{'where': {'project_id': 'demo', 'branch_uuid': 'main'}, 'existing': 1}]}
        with tempfile.TemporaryDirectory() as directory:
            runner = SampleRunner(SimpleNamespace(root=Path(directory), layout={'runs': 'runs'}, config={}))
            runner.sql = lambda *_: self.fail('No mutation is permitted')
            with self.assertRaises(RunnerError) as caught:
                runner.fill_missing_file_created_at('ct_source', table, entry)
            self.assertEqual(caught.exception.code, 'INVALID_SAMPLE_DATASET')
            with self.assertRaises(RunnerError) as caught:
                runner.fill_missing_file_created_at('ct_ds_safe', table, {**entry, 'scope_targets': [{'where': {}, 'existing': 1}]})
            self.assertEqual(caught.exception.code, 'SAMPLE_FILE_CREATED_AT_SCOPE_REQUIRED')
            with self.assertRaises(RunnerError):
                runner.fill_missing_file_created_at('ct_ds_safe', table, {**entry, 'scope_targets': [
                    {'where': {'project_id': 'demo', 'missing_column': 'x'}, 'existing': 1}]})
            self.assertEqual(runner.fill_missing_file_created_at('ct_ds_safe', table, {**entry, 'protected': True}), [])
            self.assertEqual(runner.fill_missing_file_created_at('ct_ds_safe', table, {'protected': False}), [])

    def test_validate_reports_missing_created_at_and_activate_stops_before_tomcat_changes(self):
        fixture = workflows.SampleWorkflowTests('test_required_parent_targets_create_a_reviewable_recipe_keep_measurements_and_reload_selection')
        fixture.setUp(); self.addCleanup(fixture.doCleanups)
        built = fixture.build()
        fixture.host.databases[built['working_database']].append(file_metadata())
        directory, dataset = SampleRunner(fixture.host).dataset(built['run_id'])
        file = validate_profile({'format_version': 1, 'name': 'File contract', 'schema_version': '5.2.0',
                                 'tables': [{'schema': 'public', 'name': 'file', 'rows': 1}]})['tables'][0]
        dataset['plan']['tables'].append({**file, 'target': 1})
        runner = SampleRunner(fixture.host)
        dataset['built_schema'] = runner.schema_hash(runner.inspect(built['working_database']))
        base = fixture.host.sql
        def missing(db, query):
            if query.startswith('SELECT EXISTS') and 'isfinite' in query and 'created_at' in query:
                return 't'
            return base(db, query)
        with patch.object(fixture.host, 'sql', side_effect=missing):
            with self.assertRaises(RunnerError) as caught:
                runner.activate(directory, dataset, lambda *_: None)
        self.assertEqual(caught.exception.code, 'SAMPLE_FILE_CREATED_AT_REQUIRED')
        self.assertNotIn('stop', fixture.host.calls)
        self.assertEqual(fixture.s.runtime.get_current_environment(), fixture.original)


@unittest.skipUnless(os.getenv('CT_SAMPLE_SQL_ENGINE'), 'Set CT_SAMPLE_SQL_ENGINE for embedded PostgreSQL')
class FileTimestampSQLTests(unittest.TestCase):
    engine = sql_checks.NativeSQLTests.engine

    def test_insert_prefers_source_then_rule_default_and_current_time_for_all_native_timestamp_types(self):
        with tempfile.TemporaryDirectory() as directory:
            runner = SampleRunner(SimpleNamespace(root=Path(directory), layout={'runs': 'runs'}, config={}))
            cases, expected = [], {}
            for typ in ('timestamp', 'timestamptz', 'date'):
                for mode in ('source', 'null_seed', 'empty', 'default', 'null_default', 'rule', 'infinity_seed'):
                    table = file_metadata(); column = next(c for c in table['columns'] if c['name'] == 'created_at')
                    column.update(type=typ, sql_type=typ, default="'2021-04-05'::" + typ if mode == 'default' else 'NULL' if mode == 'null_default' else None)
                    entry = {'columns': {'created_at': {'kind': 'constant', 'value': '2020-02-03'}} if mode in ('source', 'rule') else {}, 'auto_columns': {}}
                    seed = mode in ('source', 'null_seed', 'infinity_seed')
                    expr = runner.column_expression(table, column, entry, 1, 0, seed, [])
                    value = "'2019-01-02'" if mode == 'source' else "'infinity'" if mode == 'infinity_seed' else 'NULL'
                    check = runner.valid_file_created_at(column, expr)
                    label = typ + '_' + mode
                    cases.append("SELECT '" + label + "' AS label,(" + check + ') AS valid,(' + expr
                        + ')::text AS serialized,(' + expr + ")::date::text AS value FROM (SELECT " + value + '::' + typ + ' AS created_at) s')
                    expected[label] = '2019-01-02' if mode == 'source' else '2021-04-05' if mode == 'default' else '2020-02-03' if mode == 'rule' else None
            rows = self.engine(' UNION ALL '.join(cases))
            self.assertEqual(len(rows), 21)
            for row in rows:
                self.assertTrue(row['valid'], row)
                if expected[row['label']]: self.assertEqual(row['value'], expected[row['label']])
            if os.name == 'nt':
                parsed = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command',
                    '$values = [Console]::In.ReadToEnd() | ConvertFrom-Json; foreach ($value in $values) {'
                    ' if ([string]::IsNullOrWhiteSpace($value)) { throw "Missing created_at" };'
                    ' [void][DateTime]::Parse($value) }; "CLIENT_TIMESTAMP_PARSE_OK"'],
                    input=json.dumps([row['serialized'] for row in rows]), text=True, capture_output=True, timeout=30)
                self.assertEqual(parsed.returncode, 0, parsed.stderr)
                self.assertIn('CLIENT_TIMESTAMP_PARSE_OK', parsed.stdout)

    def test_scoped_build_repairs_existing_nulls_even_at_zero_growth_and_leaves_other_branches_unchanged(self):
        from test_contrack_data_samples_sql import REPOSITORY_SETUP
        setup = REPOSITORY_SETUP + '''
          INSERT INTO branch_in_repository VALUES('p1','b2','r1','other-registration'),('p2','b1','r1','other-project-registration');
          CREATE TABLE tree(id int PRIMARY KEY,created_at timestamp);
          INSERT INTO tree VALUES(1,NULL);
          ALTER TABLE file ADD COLUMN created_at timestamp;
          ALTER TABLE file ADD COLUMN updated_at timestamp DEFAULT '2010-01-01';
          INSERT INTO file(project_id,branch_uuid,file_uuid,repository_uuid,repository_path,created_at) VALUES
            ('p1','b1','source-date','r1','keep.xlsx','2018-02-03'),
            ('p1','b2','other-branch','r1','other.xlsx',NULL),
            ('p2','b1','other-project','r1','other.xlsx',NULL);
        '''
        raw = json.loads(next(iter(self.engine(SCHEMA_SQL, setup=setup)[0].values())))
        for table in raw:
            table['count'] = {'project': 2, 'branch': 3, 'repository_setting': 3, 'branch_in_repository': 3, 'file': 4, 'tree': 1}[table['name']]
        profile = scoped_profile()
        profile['tables'][0]['rows'] = 2
        profile['distribution']['measurements'] = [{**profile['distribution']['measurements'][0], 'rows': 2}]
        profile['distribution']['mappings'] = [{**profile['distribution']['mappings'][0], 'target_branch': 'b1'}]
        writes = []
        with tempfile.TemporaryDirectory() as directory:
            runner = SampleRunner(SimpleNamespace(root=Path(directory), layout={'runs': 'runs'}, config={}))
            def execute(_db, query):
                if query.startswith('WITH repaired AS'):
                    result = next(iter(self.engine(query, writes, setup)[0].values()))
                    writes.append(query); return str(result)
                if query.startswith('INSERT') or ' INSERT INTO ' in query:
                    writes.append(query); return ''
                value = next(iter(self.engine(query, writes, setup)[0].values()))
                return 't' if value is True else 'f' if value is False else str(value)
            runner.sql = execute
            scope = runner.inspect_scopes('source', profile, raw)
            plan = make_plan(profile, raw, 100, 1, scope_data=scope)
            self.assertEqual(plan['issues'], [], plan['issues'])
            self.assertEqual(plan['additional_rows'], 0)
            modeled, issues, _ = effective_metadata(profile, raw)
            self.assertEqual(issues, [])
            catalog = {table_key(t): t for t in modeled}
            report = runner.fill_missing_file_created_at('ct_ds_repair', catalog['public.file'], plan['tables'][0])
            self.assertEqual(report[0]['repaired_rows'], 1)
            self.assertEqual(runner.fill_missing_file_created_at('ct_ds_repair', catalog['public.file'], plan['tables'][0])[0]['repaired_rows'], 0)
            checks = runner.check_file_created_at('ct_ds_repair', plan, catalog)
            self.assertEqual(checks[0]['invalid_rows'], 0)
            runner.inspect = lambda _db: copy.deepcopy(raw)
            validation = runner.validate_database('ct_ds_repair', {'plan': plan, 'built_schema': runner.schema_hash(raw)})
            self.assertEqual(validation['file_created_at_checks'][0]['invalid_rows'], 0)
            # Source created_at takes precedence on new inserts after the scoped repair.
            entry = copy.deepcopy(plan['tables'][0]); entry['scope_targets'][0].update(additional=1, target=3)
            runner.generate_table('ct_ds_repair', catalog['public.file'], entry, catalog, 1)
        result = self.engine('''SELECT
          count(*) FILTER(WHERE project_id='p1' AND branch_uuid='b1' AND created_at IS NULL)::int AS relevant_nulls,
          count(*) FILTER(WHERE NOT(project_id='p1' AND branch_uuid='b1') AND created_at IS NULL)::int AS untouched_nulls,
          (SELECT created_at::date::text FROM file WHERE file_uuid='source-date') AS preserved,
          bool_and(updated_at='2010-01-01'::timestamp) AS updated_at_unchanged FROM file''', writes, setup)
        self.assertEqual(result, [{'relevant_nulls': 0, 'untouched_nulls': 2, 'preserved': '2018-02-03', 'updated_at_unchanged': True}])
        self.assertEqual(self.engine("SELECT count(*)::int AS source_nulls FROM file WHERE project_id='p1' AND branch_uuid='b1' AND created_at IS NULL", setup=setup), [{'source_nulls': 1}])
        self.assertEqual(self.engine('SELECT created_at FROM tree', writes, setup), [{'created_at': None}])
