"""Optional execution of production SQL using an isolated embedded PostgreSQL engine.

Set CT_SAMPLE_SQL_ENGINE to the installed @electric-sql/pglite package directory.
No running PostgreSQL server, customer data, Docker socket or application DB is used.
"""
import json
import hashlib
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from app.modules.contrack_environments.sample_profile import make_plan, table_key, validate_profile
from app.modules.contrack_environments.source_model import builtin_model, effective_metadata
from app.modules.contrack_environments.sample_runner import SampleRunner, SCHEMA_SQL, SampleReferenceError
from app.modules.contrack_environments.resource_probe import DATABASE_SQL
from app.modules.contrack_environments.host_runner import RunnerError

NODE = r"""
const fs = require('node:fs');
const {PGlite} = require(process.argv[1]);
(async()=>{
 const input=JSON.parse(fs.readFileSync(0,'utf8'));
 const db=new PGlite();
 await db.exec(input.setup);
 for(const sql of input.statements || []) await db.exec(sql);
 const rows=(await db.query(input.query)).rows;
 console.log(JSON.stringify(rows,(_k,v)=>typeof v==='bigint'?Number(v):v));
 await db.close();
})().catch(e=>{console.error(e.message);process.exitCode=1;});
"""

SETUP = """
CREATE TABLE projects(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 name text NOT NULL UNIQUE,tenant_id bigint NOT NULL,UNIQUE(id,tenant_id));
CREATE TABLE items(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 name text NOT NULL,project_id bigint NOT NULL,tenant_id bigint NOT NULL,
 external_id uuid NOT NULL UNIQUE,enabled boolean NOT NULL,
 FOREIGN KEY(project_id,tenant_id) REFERENCES projects(id,tenant_id));
INSERT INTO projects(name,tenant_id) VALUES('seed',7);
INSERT INTO items(name,project_id,tenant_id,external_id,enabled)
 VALUES('seed',1,7,'11111111-1111-1111-1111-111111111111',true);
"""

COMPOSITE_SETUP = """
CREATE TABLE project(project_id text PRIMARY KEY);
CREATE TABLE contrack_user(user_id bigint PRIMARY KEY);
CREATE TABLE branch(project_id text REFERENCES project,branch_uuid varchar(36),label text NOT NULL,
 PRIMARY KEY(project_id,branch_uuid));
CREATE TABLE attribute(project_id text,branch_uuid varchar(36),attribute_uuid varchar(36),value text NOT NULL,
 PRIMARY KEY(project_id,branch_uuid,attribute_uuid),FOREIGN KEY(project_id,branch_uuid) REFERENCES branch);
CREATE TABLE project_member(project_id text REFERENCES project,user_id bigint REFERENCES contrack_user,
 PRIMARY KEY(project_id,user_id));
CREATE TABLE domain_reference(project_id text,branch_uuid varchar(36),user_id bigint,
 PRIMARY KEY(project_id,branch_uuid,user_id),
 FOREIGN KEY(project_id,branch_uuid) REFERENCES branch,
 FOREIGN KEY(project_id,user_id) REFERENCES project_member);
CREATE TABLE audit_log(id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,occurred_at timestamp NOT NULL,
 message text NOT NULL DEFAULT 'sample');
CREATE TABLE floating_waiting_user(connect_start_time timestamp PRIMARY KEY,user_tag text NOT NULL DEFAULT 'demo');
INSERT INTO project VALUES('p1'),('p2'); INSERT INTO contrack_user VALUES(1),(2);
INSERT INTO branch VALUES('p1','00000000-0000-0000-0000-000000000001','p1 branch'),
 ('p2','00000000-0000-0000-0000-000000000002','p2 branch');
INSERT INTO attribute VALUES('p1','00000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-000000000003','seed');
INSERT INTO project_member VALUES('p1',1);
"""

REPOSITORY_SETUP = '''
CREATE TABLE project(project_seq_no bigint PRIMARY KEY,project_id text NOT NULL UNIQUE);
CREATE TABLE branch(project_id text,branch_uuid text,PRIMARY KEY(project_id,branch_uuid));
CREATE TABLE repository_setting(project_id text,repository_uuid text,PRIMARY KEY(project_id,repository_uuid));
CREATE TABLE branch_in_repository(project_id text,branch_uuid text,repository_uuid text,branch_in_repository_uuid text,
 PRIMARY KEY(project_id,branch_uuid,repository_uuid,branch_in_repository_uuid));
CREATE TABLE file(project_id text,branch_uuid text,file_uuid text,repository_uuid text NOT NULL,repository_path text,
 PRIMARY KEY(project_id,branch_uuid,file_uuid));
INSERT INTO project VALUES(1,'p1'),(2,'p2');
INSERT INTO branch VALUES('p1','b1'),('p1','b2'),('p2','b1');
INSERT INTO repository_setting VALUES('p1','r1'),('p1','r2'),('p2','r1');
INSERT INTO branch_in_repository VALUES('p1','b1','r1','existing');
INSERT INTO file VALUES('p1','b1','f1','r1','real/model.xlsx');
'''


@unittest.skipUnless(os.getenv('CT_SAMPLE_SQL_ENGINE'), 'Set CT_SAMPLE_SQL_ENGINE to run embedded PostgreSQL SQL checks')
class NativeSQLTests(unittest.TestCase):
    def test_multi_table_project_cleanup_deletes_physical_children_first_and_preserves_real_rows(self):
        setup = '''
          CREATE TABLE project(project_seq_no bigint PRIMARY KEY,project_id text UNIQUE NOT NULL);
          INSERT INTO project VALUES(1,'p1');
          CREATE TABLE branch(project_id text,branch_uuid text,PRIMARY KEY(project_id,branch_uuid));
          INSERT INTO branch VALUES('p1','b1');
          CREATE TABLE repository_setting(project_id text,repository_uuid text,PRIMARY KEY(project_id,repository_uuid));
          INSERT INTO repository_setting VALUES('p1','r1');
          CREATE TABLE product_domain(project_id text,product_domain_uuid text,PRIMARY KEY(project_id,product_domain_uuid));
          INSERT INTO product_domain VALUES('p1','d1');
          CREATE TABLE file(project_id text,branch_uuid text,file_uuid text,repository_uuid text,repository_path text,
            PRIMARY KEY(project_id,branch_uuid,file_uuid));
          INSERT INTO file VALUES('deleted','old','bad','old','bad.xlsx'),('p1','b1','f1','r1',NULL),('p1','b1','f2','r1','keep.xlsx');
          CREATE TABLE product(project_id text,branch_uuid text,product_uuid text,file_uuid text,
            PRIMARY KEY(project_id,branch_uuid,product_uuid),
            FOREIGN KEY(project_id,branch_uuid,file_uuid) REFERENCES file(project_id,branch_uuid,file_uuid));
          INSERT INTO product VALUES('deleted','old','bad','bad'),('p1','b1','p1','f1'),('p1','b1','p2','f2');
          CREATE TABLE tree(project_id text,branch_uuid text,domain_uuid text,tree_uuid text,product_uuid text,repository_uuid text,
            PRIMARY KEY(project_id,branch_uuid,domain_uuid,tree_uuid),
            FOREIGN KEY(project_id,branch_uuid,product_uuid) REFERENCES product(project_id,branch_uuid,product_uuid));
          INSERT INTO tree VALUES('deleted','old','old','bad','bad','old'),('p1','b1','d1','t1','p1',''),('p1','b1','d1','t2','p2','r1');
        '''
        p = validate_profile({'format_version': 1, 'name': 'Scoped cleanup graph', 'schema_version': '5.2.0',
            'source_model': builtin_model('contrack-5.2.0'), 'tables': [
                {'schema': 'public', 'name': name, 'rows': 2} for name in ('file', 'product', 'tree')]})
        raw = json.loads(next(iter(self.engine(SCHEMA_SQL, setup=setup)[0].values())))
        for t in raw:
            t['count'] = 3 if t['name'] in ('file', 'product', 'tree') else 1
            if t['name'] in ('file', 'product', 'tree'):
                t['orphan_project_rows'] = 1
            if t['name'] == 'file':
                t.update(file_path_seed_rows=2, retained_file_path_seed_rows=1)
        plan = make_plan(p, raw, 100, 1)
        self.assertEqual(plan['issues'], [], plan['issues'])
        modeled, issues, _ = effective_metadata(p, raw)
        self.assertEqual(issues, [])
        writes, checks = [], []
        with tempfile.TemporaryDirectory() as directory:
            runner = SampleRunner(SimpleNamespace(root=Path(directory), layout={'runs': 'runs'}, config={}))
            def actual(_db, query):
                if query.startswith('WITH removed AS'):
                    count = next(iter(self.engine(query, writes, setup)[0].values()))
                    writes.append(query)
                    return str(count)
                writes.append(query)
                return ''
            runner.sql = actual
            report = runner.clean_baseline_orphans('ct_ds_graph', modeled)
            self.assertEqual([r['table'] for r in report], ['public.tree', 'public.product', 'public.file'])
            self.assertEqual([r['excluded_rows'] for r in report], [1, 1, 1])
            catalog = {table_key(t): t for t in modeled}
            runner.fill_missing_file_names('ct_ds_graph', catalog['public.file'])
            for t in raw:
                t['count'] = 2 if t['name'] in ('file', 'product', 'tree') else 1
                if t['name'] in ('file', 'product', 'tree'):
                    t['orphan_project_rows'] = 0
            runner.inspect = lambda _db: raw
            def validate(_db, query):
                checks.append(query)
                return 'f'
            runner.sql = validate
            runner.validate_database('ct_ds_graph', {'plan': plan, 'built_schema': runner.schema_hash(raw)})
        invalid = ' OR '.join('(' + q.removeprefix('SELECT ') + ')' for q in checks)
        result = self.engine('''SELECT (SELECT count(*) FROM file) AS files,(SELECT count(*) FROM product) AS products,
            (SELECT count(*) FROM tree) AS trees,(SELECT repository_path FROM file WHERE file_uuid='f2') AS kept,
            (SELECT repository_path LIKE 'sample_%.dat' FROM file WHERE file_uuid='f1') AS filled,
            (''' + invalid + ') AS invalid', writes, setup)
        self.assertEqual(result, [{'files': 2, 'products': 2, 'trees': 2, 'kept': 'keep.xlsx', 'filled': True, 'invalid': False}])
        self.assertEqual(self.engine("SELECT count(*) AS original FROM file WHERE project_id='deleted'", setup=setup), [{'original': 1}])

    def test_deleted_status_is_a_soft_lookup_but_nonempty_tree_repository_is_checked(self):
        setup = '''
          CREATE TABLE project(project_seq_no bigint PRIMARY KEY,project_id text UNIQUE NOT NULL);
          INSERT INTO project VALUES(1,'p1');
          CREATE TABLE product_status(project_id text,status_uuid text,PRIMARY KEY(project_id,status_uuid));
          CREATE TABLE product_status_transaction(project_id text,branch_uuid text,product_uuid text,element_uuid text,status_uuid text,
            PRIMARY KEY(project_id,branch_uuid,product_uuid,element_uuid));
          INSERT INTO product_status_transaction VALUES('p1','b1','prod','0','deleted-status');
          CREATE TABLE repository_setting(project_id text,repository_uuid text,PRIMARY KEY(project_id,repository_uuid));
          CREATE TABLE tree(project_id text,branch_uuid text,domain_uuid text,tree_uuid text,repository_uuid text,
            PRIMARY KEY(project_id,branch_uuid,domain_uuid,tree_uuid));
          INSERT INTO tree VALUES('p1','b1','d1','t1','');
        '''
        p = validate_profile({'format_version': 1, 'name': 'Optional lookups', 'schema_version': '5.2.0',
            'source_model': builtin_model('contrack-5.2.0'), 'tables': [
                {'schema': 'public', 'name': name, 'rows': 1} for name in ('tree', 'product_status_transaction')]})
        raw = json.loads(next(iter(self.engine(SCHEMA_SQL, setup=setup)[0].values())))
        for t in raw:
            t['count'] = 0 if t['name'] in ('product_status', 'repository_setting') else 1
        modeled, issues, _ = effective_metadata(p, raw)
        self.assertEqual(issues, [])
        with tempfile.TemporaryDirectory() as directory:
            runner = SampleRunner(SimpleNamespace(root=Path(directory), layout={'runs': 'runs'}, config={}))
            runner.sql = lambda _db, query: 't' if next(iter(self.engine(query, setup=setup)[0].values())) else 'f'
            self.assertEqual(runner.reference_errors('ct_source', modeled), [])
            changed = "UPDATE tree SET repository_uuid='unknown-repository'"
            runner.sql = lambda _db, query: 't' if next(iter(self.engine(query, [changed], setup)[0].values())) else 'f'
            errors = runner.reference_errors('ct_source', modeled)
            self.assertEqual(len(errors), 1)
            self.assertEqual(errors[0].reference['parent'], 'public.repository_setting')

    def test_only_sample_clone_drops_missing_project_diversion_rows_and_generates_valid_replacements(self):
        setup = '''
          CREATE TABLE project(project_seq_no bigint PRIMARY KEY,project_id text NOT NULL UNIQUE);
          INSERT INTO project VALUES(1,'p1');
          CREATE TABLE branch(project_id text,branch_uuid text,PRIMARY KEY(project_id,branch_uuid));
          INSERT INTO branch VALUES('p1','b1');
          CREATE TABLE product(project_id text,branch_uuid text,product_uuid text,PRIMARY KEY(project_id,branch_uuid,product_uuid));
          INSERT INTO product SELECT 'p1','b1','product-'||g.i::text FROM generate_series(1,20) g(i);
          CREATE TABLE diversion_situation(project_id text,branch_uuid text,product_uuid text,PRIMARY KEY(project_id,branch_uuid,product_uuid));
          INSERT INTO diversion_situation SELECT 'deleted','old','old-'||g.i::text FROM generate_series(1,17) g(i);
        '''
        p = validate_profile({'format_version': 1, 'name': 'Approved clone cleanup', 'schema_version': '5.2.0',
            'source_model': builtin_model('contrack-5.2.0'),
            'tables': [{'schema': 'public', 'name': 'diversion_situation', 'rows': 17}]})
        raw = json.loads(next(iter(self.engine(SCHEMA_SQL, setup=setup)[0].values())))
        for t in raw:
            t['count'] = {'project': 1, 'branch': 1, 'product': 20, 'diversion_situation': 17}[t['name']]
            if t['name'] == 'diversion_situation':
                t['orphan_project_rows'] = 17
        plan = make_plan(p, raw, 100, 1)
        self.assertEqual(plan['issues'], [])
        modeled, issues, _ = effective_metadata(p, raw)
        self.assertEqual(issues, [])
        writes = []
        with tempfile.TemporaryDirectory() as directory:
            runner = SampleRunner(SimpleNamespace(root=Path(directory), layout={'runs': 'runs'}, config={}))
            def actual(database, query):
                statements = writes if database.startswith('ct_ds_') else []
                if query.startswith('WITH removed AS'):
                    count = next(iter(self.engine(query, statements, setup)[0].values()))
                    writes.append(query)
                    return str(count)
                if query.startswith('SELECT'):
                    result = next(iter(self.engine(query, statements, setup)[0].values()))
                    return ('t' if result else 'f') if isinstance(result, bool) else str(result)
                writes.append(query)
                return ''
            runner.sql = actual
            self.assertEqual(runner.reference_errors('ct_source', modeled, exclude_planned_cleanup=True), [])
            with self.assertRaises(RunnerError) as error:
                runner.clean_baseline_orphans('ct_source', modeled)
            self.assertEqual(error.exception.code, 'INVALID_SAMPLE_DATASET')
            self.assertEqual(writes, [])
            blocked = [{**t} for t in modeled]
            next(t for t in blocked if t['name'] == 'diversion_situation')['source_model_cleanup_blocked'] = True
            with self.assertRaises(RunnerError) as error:
                runner.clean_baseline_orphans('ct_ds_cleanup', blocked)
            self.assertEqual(error.exception.code, 'SAMPLE_BASELINE_CLEANUP_BLOCKED')
            self.assertEqual(writes, [])
            report = runner.clean_baseline_orphans('ct_ds_cleanup', modeled)
            self.assertEqual(report, [{'table': 'public.diversion_situation', 'excluded_rows': 17, 'reason': 'missing_project'}])
            catalog = {table_key(t): t for t in modeled}
            self.assertEqual(catalog['public.diversion_situation']['count'], 0)
            runner.generate_table('ct_ds_cleanup', catalog['public.diversion_situation'], plan['tables'][0], catalog, 1)
        candidate = self.engine('''SELECT count(*) AS total,
            count(*) FILTER(WHERE project_id='deleted') AS old,
            count(*) FILTER(WHERE EXISTS(SELECT 1 FROM product p WHERE p.project_id=d.project_id
              AND p.branch_uuid=d.branch_uuid AND p.product_uuid=d.product_uuid)) AS valid FROM diversion_situation d''', writes, setup)
        self.assertEqual(candidate, [{'total': 17, 'old': 0, 'valid': 17}])
        self.assertEqual(self.engine("SELECT count(*) AS original FROM diversion_situation WHERE project_id='deleted'", setup=setup), [{'original': 17}])

    def test_diversion_rows_use_real_product_keys_and_report_existing_orphan_projects(self):
        base = '''
          CREATE TABLE project(project_seq_no bigint PRIMARY KEY,project_id text NOT NULL UNIQUE);
          INSERT INTO project VALUES(1,'p1'),(2,'p2');
          CREATE TABLE branch(project_id text,branch_uuid text,PRIMARY KEY(project_id,branch_uuid));
          INSERT INTO branch VALUES('p1','b1'),('p2','b1');
          CREATE TABLE product(project_id text,branch_uuid text,product_uuid text,PRIMARY KEY(project_id,branch_uuid,product_uuid));
          INSERT INTO product VALUES('p1','b1','a'),('p1','b1','b'),('p2','b1','a'),('p2','b1','b');
          CREATE TABLE diversion_situation(project_id text,branch_uuid text,product_uuid text,revision text,
            PRIMARY KEY(project_id,branch_uuid,product_uuid));
          INSERT INTO diversion_situation VALUES('p1','b1','a','original');
        '''
        p = validate_profile({'format_version': 1, 'name': 'Diversion regression', 'schema_version': '5.2.0',
            'source_model': builtin_model('contrack-5.2.0'),
            'tables': [{'schema': 'public', 'name': 'diversion_situation', 'rows': 4}]})
        raw = json.loads(next(iter(self.engine(SCHEMA_SQL, setup=base)[0].values())))
        counts = {'project': 2, 'branch': 2, 'product': 4, 'diversion_situation': 1}
        for t in raw:
            t['count'] = counts[t['name']]
        plan = make_plan(p, raw, 100, 1)
        self.assertEqual(plan['issues'], [])
        metadata, issues, _ = effective_metadata(p, raw)
        self.assertEqual(issues, [])
        catalog = {table_key(t): t for t in metadata}
        statements = []
        with tempfile.TemporaryDirectory() as directory:
            runner = SampleRunner(SimpleNamespace(root=Path(directory), layout={'runs': 'runs'}, config={}))
            def record(_db, query):
                if query.startswith('SELECT count(*)'):
                    return '4'
                statements.append(query)
                return ''
            runner.sql = record
            runner.generate_table('ct_ds_diversion', catalog['public.diversion_situation'], plan['tables'][0], catalog, 1)
            self.assertEqual(self.engine('''SELECT count(*) AS total,
              (SELECT count(*) FROM diversion_situation d WHERE NOT EXISTS(
                SELECT 1 FROM product p WHERE p.project_id=d.project_id AND p.branch_uuid=d.branch_uuid AND p.product_uuid=d.product_uuid)) AS invalid,
              (SELECT revision FROM diversion_situation WHERE project_id='p1' AND product_uuid='a') AS retained
              FROM diversion_situation''', statements, base), [{'total': 4, 'invalid': 0, 'retained': 'original'}])
            old = "INSERT INTO diversion_situation SELECT 'deleted','old','old-'||g.i::text,'0' FROM generate_series(1,17) g(i);"
            catalog['public.diversion_situation']['count'] = 18
            queries = []
            def actual(_db, query):
                queries.append(query)
                return 't' if next(iter(self.engine(query, [old], base)[0].values())) else 'f'
            runner.sql = actual
            errors = runner.reference_errors('ct_source', metadata)
            self.assertTrue(any(e.reference['table'] == 'public.diversion_situation' and e.reference['parent'] == 'public.project' for e in errors))
            self.assertTrue(all(q.startswith('SELECT EXISTS') for q in queries))
            self.assertEqual(self.engine("SELECT count(*) AS total FROM diversion_situation WHERE project_id='deleted'", [old], base), [{'total': 17}])

    def test_real_risk_orphan_reports_its_full_reference_without_exposing_uuid_values(self):
        setup = '''
          CREATE TABLE project(project_seq_no bigint PRIMARY KEY,project_id text NOT NULL UNIQUE);
          INSERT INTO project VALUES(1,'PRIVATE_PROJECT_VALUE');
          CREATE TABLE risk_type(project_id text,risk_type_uuid text,PRIMARY KEY(project_id,risk_type_uuid));
          INSERT INTO risk_type VALUES('PRIVATE_PROJECT_VALUE','PRIVATE_REAL_TYPE');
          CREATE TABLE risk_level(project_id text,risk_type_uuid text,risk_level_uuid text,
            PRIMARY KEY(project_id,risk_type_uuid,risk_level_uuid));
          INSERT INTO risk_level VALUES('PRIVATE_PROJECT_VALUE','PRIVATE_MISSING_TYPE','PRIVATE_LEVEL');
        '''
        p = validate_profile({'format_version': 1, 'name': 'Orphan diagnostic', 'schema_version': '5.2.0',
            'source_model': builtin_model('contrack-5.2.0'), 'tables': [
                {'schema': 'public', 'name': 'risk_type', 'rows': 1},
                {'schema': 'public', 'name': 'risk_level', 'rows': 1}]})
        raw = json.loads(next(iter(self.engine(SCHEMA_SQL, setup=setup)[0].values())))
        for t in raw:
            t['count'] = 1
        plan = make_plan(p, raw, 100, 1)
        self.assertEqual(plan['issues'], [])
        with tempfile.TemporaryDirectory() as directory:
            runner = SampleRunner(SimpleNamespace(root=Path(directory), layout={'runs': 'runs'}, config={}))
            runner.inspect = lambda _db: raw
            runner.sql = lambda _db, query: 't' if next(iter(self.engine(query, setup=setup)[0].values())) else 'f'
            with self.assertRaises(SampleReferenceError) as caught:
                runner.validate_database('ct_ds_orphan', {'plan': plan, 'built_schema': runner.schema_hash(raw)})
        error = caught.exception
        self.assertEqual(error.code, 'SAMPLE_SAMPLING_REFERENCE_INVALID')
        self.assertEqual(error.reference['table'], 'public.risk_level')
        self.assertEqual(error.reference['columns'], ['project_id', 'risk_type_uuid'])
        self.assertEqual(error.reference['parent'], 'public.risk_type')
        self.assertEqual(error.reference['evidence'], 'feature_ownership_policy')
        self.assertNotIn('PRIVATE_', json.dumps(error.reference))

    def test_risk_type_level_and_element_links_generate_and_validate_in_the_same_project(self):
        base = '''
          CREATE TABLE project(project_seq_no bigint PRIMARY KEY,project_id text UNIQUE NOT NULL);
          INSERT INTO project VALUES(1,'p1'),(2,'p2');
          CREATE TABLE risk_type(project_id text,risk_type_uuid text,PRIMARY KEY(project_id,risk_type_uuid));
          CREATE TABLE risk_level(project_id text,risk_type_uuid text,risk_level_uuid text,
            PRIMARY KEY(project_id,risk_type_uuid,risk_level_uuid));
          CREATE TABLE element(project_id text,branch_uuid text,product_uuid text,element_uuid text,
            PRIMARY KEY(project_id,branch_uuid,product_uuid,element_uuid));
          INSERT INTO element VALUES('p1','b1','product','element'),('p2','b1','product','element');
          CREATE TABLE element_risk_level(project_id text,branch_uuid text,product_uuid text,element_uuid text,
            risk_type_uuid text,risk_level_uuid text NOT NULL,
            PRIMARY KEY(project_id,branch_uuid,product_uuid,element_uuid,risk_type_uuid));
        '''
        for seeded in (False, True):
            with self.subTest(seeded=seeded):
                setup = base + ("INSERT INTO risk_type VALUES('p1','same-type'),('p2','same-type');" if seeded else '')
                targets = {'risk_type': 2 if seeded else 1, 'risk_level': 3, 'element_risk_level': 2 if seeded else 1}
                p = validate_profile({'format_version': 1, 'name': 'Risk project scopes', 'schema_version': '5.2.0',
                    'source_model': builtin_model('contrack-5.2.0'), 'tables': [
                        {'schema': 'public', 'name': name, 'rows': count} for name, count in targets.items()]})
                raw = json.loads(next(iter(self.engine(SCHEMA_SQL, setup=setup)[0].values())))
                counts = {'project': 2, 'element': 2, 'risk_type': 2 if seeded else 0, 'risk_level': 0, 'element_risk_level': 0}
                for t in raw:
                    t['count'] = counts[t['name']]
                plan = make_plan(p, raw, 100, 1)
                self.assertEqual(plan['issues'], [], plan['issues'])
                metadata, issues, _ = effective_metadata(p, raw)
                self.assertEqual(issues, [])
                catalog = {table_key(t): t for t in metadata}
                entries = {table_key(t): t for t in plan['tables']}
                statements, checks = [], []
                active = ''
                with tempfile.TemporaryDirectory() as directory:
                    runner = SampleRunner(SimpleNamespace(root=Path(directory), layout={'runs': 'runs'}, config={}))
                    def record(_db, query):
                        if query.endswith(' SELECT count(*) FROM ds_values'):
                            return str(2 if active == 'risk_type' else targets['risk_type'])
                        if query.startswith('SELECT count(*)'):
                            return str(counts[re.search(r'FROM "public"\."([^\"]+)"', query)[1]])
                        if query.startswith('SELECT EXISTS'):
                            checks.append(query)
                            return 'f'
                        statements.append(query)
                        inserted = re.search(r'INSERT INTO "public"\."([^\"]+)"', query)
                        if inserted:
                            counts[inserted[1]] = targets[inserted[1]]
                        return ''
                    runner.sql = record
                    for key in plan['order']:
                        active = catalog[key]['name']
                        runner.generate_table('ct_ds_risk', catalog[key], entries[key], catalog, 1)
                        catalog[key]['count'] = counts[active]
                    for t in raw:
                        t['count'] = counts[t['name']]
                    runner.inspect = lambda _db: raw
                    runner.validate_database('ct_ds_risk', {'plan': plan, 'built_schema': runner.schema_hash(raw)})
                invalid = ' OR '.join('(' + q.removeprefix('SELECT ') + ')' for q in checks)
                query = '''SELECT (SELECT count(*) FROM risk_type) AS risk_type,
                    (SELECT count(*) FROM risk_level) AS risk_level,
                    (SELECT count(*) FROM element_risk_level) AS element_risk_level,(''' + invalid + ') AS invalid'
                self.assertEqual(self.engine(query, statements, setup), [{**targets, 'invalid': False}])
                if seeded:
                    corrupt = "UPDATE element_risk_level SET risk_level_uuid=(SELECT risk_level_uuid FROM risk_level WHERE project_id='p2' LIMIT 1) WHERE project_id='p1'"
                    self.assertEqual(self.engine('SELECT ' + invalid + ' AS invalid', [*statements, corrupt], setup), [{'invalid': True}])

    def repository_plan(self, target=5):
        p = validate_profile({'format_version': 1, 'name': 'Real seed paths and repository uniqueness',
            'schema_version': '5.2.0', 'source_model': builtin_model('contrack-5.2.0'), 'tables': [
                {'schema': 'public', 'name': 'file', 'rows': 4},
                {'schema': 'public', 'name': 'branch_in_repository', 'rows': target}]})
        raw = json.loads(next(iter(self.engine(SCHEMA_SQL, setup=REPOSITORY_SETUP)[0].values())))
        counts = {'project': 2, 'branch': 3, 'repository_setting': 3, 'branch_in_repository': 1, 'file': 1}
        for t in raw:
            t['count'] = counts[t['name']]
        plan = make_plan(p, raw, 100, 1)
        self.assertEqual(plan['issues'], [], plan['issues'])
        metadata, issues, _ = effective_metadata(p, raw)
        self.assertEqual(issues, [])
        return p, raw, plan, metadata, counts

    def test_seed_file_paths_and_unique_branch_repository_pairs_are_preserved_in_postgres(self):
        _p, raw, plan, metadata, counts = self.repository_plan()
        catalog = {table_key(t): t for t in metadata}
        entries = {table_key(t): t for t in plan['tables']}
        statements, checks = [], []
        with tempfile.TemporaryDirectory() as directory:
            runner = SampleRunner(SimpleNamespace(root=Path(directory), layout={'runs': 'runs'}, config={}))
            def record(_db, query):
                if ' ds_seed)' in query:
                    return 't'
                if query.startswith('SELECT EXISTS'):
                    checks.append(query)
                    return 'f'
                if query.startswith('SELECT count(*)'):
                    name = re.search(r'FROM "public"\."([^\"]+)"', query)[1]
                    return str(counts[name])
                statements.append(query)
                inserted = re.search(r'INSERT INTO "public"\."([^\"]+)"', query)
                if inserted:
                    counts[inserted[1]] = entries['public.' + inserted[1]]['target']
                return ''
            runner.sql = record
            for key in plan['order']:
                runner.generate_table('ct_ds_repositories', catalog[key], entries[key], catalog, 1)
                catalog[key]['count'] = counts[catalog[key]['name']]
            for t in raw:
                t['count'] = counts[t['name']]
            runner.inspect = lambda _db: raw
            runner.validate_database('ct_ds_repositories', {'plan': plan, 'built_schema': runner.schema_hash(raw)})
        invalid = ' OR '.join('(' + q.removeprefix('SELECT ') + ')' for q in checks)
        query = '''SELECT (SELECT count(*) FROM file) AS files,
            (SELECT count(*) FROM file WHERE repository_path='real/model.xlsx') AS real_paths,
            (SELECT count(*) FROM branch_in_repository) AS registrations,
            (SELECT count(DISTINCT (project_id,branch_uuid,repository_uuid)) FROM branch_in_repository) AS unique_registrations,
            EXISTS(SELECT 1 FROM branch_in_repository WHERE branch_in_repository_uuid='existing') AS seed_retained,
            (''' + invalid + ') AS invalid'
        self.assertEqual(self.engine(query, statements, REPOSITORY_SETUP), [{
            'files': 4, 'real_paths': 4, 'registrations': 5, 'unique_registrations': 5, 'seed_retained': True, 'invalid': False}])
        duplicate = "INSERT INTO branch_in_repository VALUES('p1','b1','r1','another-uuid')"
        self.assertTrue(any(self.engine(q, [*statements, duplicate], REPOSITORY_SETUP)[0]['exists']
                            for q in checks if 'HAVING count(*)>1' in q))
        missing = "UPDATE file SET repository_path=NULL WHERE file_uuid='f1'"
        self.assertTrue(any(self.engine(q, [*statements, missing], REPOSITORY_SETUP)[0]['exists']
                            for q in checks if 'btrim(' in q))

    def test_repository_pair_capacity_exhaustion_stops_instead_of_reusing_a_pair(self):
        _p, _raw, plan, metadata, _counts = self.repository_plan(target=6)
        catalog = {table_key(t): t for t in metadata}
        entry = next(t for t in plan['tables'] if t['name'] == 'branch_in_repository')
        statements = []
        with tempfile.TemporaryDirectory() as directory:
            runner = SampleRunner(SimpleNamespace(root=Path(directory), layout={'runs': 'runs'}, config={}))
            def actual(_db, query):
                if query.startswith('SELECT'):
                    value = next(iter(self.engine(query, statements, REPOSITORY_SETUP)[0].values()))
                    return ('t' if value else 'f') if isinstance(value, bool) else str(value)
                statements.append(query)
                return ''
            runner.sql = actual
            with self.assertRaises(RunnerError) as error:
                runner.generate_table('ct_ds_capacity', catalog['public.branch_in_repository'], entry, catalog, 1)
            self.assertEqual(error.exception.code, 'SAMPLE_KEY_SPACE_EXHAUSTED')
            self.assertEqual(error.exception.key_space['table'], 'public.branch_in_repository')
            self.assertEqual((error.exception.key_space['target'], error.exception.key_space['actual']), (6, 5))
        result = self.engine('SELECT count(*) AS total,count(DISTINCT (project_id,branch_uuid,repository_uuid)) AS distinct_pairs FROM branch_in_repository', statements, REPOSITORY_SETUP)
        self.assertEqual(result, [{'total': 5, 'distinct_pairs': 5}])

    def test_file_seed_selection_skips_null_paths_and_rejects_missing_seed_at_runtime(self):
        _p, _raw, plan, metadata, _counts = self.repository_plan()
        f = next(t for t in metadata if t['name'] == 'file')
        f.pop('source_model_filename_fallback', None)  # Reviewed strict path mode still rejects a missing seed.
        entry = next(t for t in plan['tables'] if t['name'] == 'file')
        bad_first = "INSERT INTO file VALUES('p1','b1','a-null','r1',NULL)"
        with tempfile.TemporaryDirectory() as directory:
            runner = SampleRunner(SimpleNamespace(root=Path(directory), layout={'runs': 'runs'}, config={}))
            query = runner.seed_query(f, entry['generation'], entry)
            self.assertEqual(self.engine('SELECT repository_path FROM (' + query + ') s', [bad_first], REPOSITORY_SETUP),
                             [{'repository_path': 'real/model.xlsx'}])
            def no_seed(_db, sql):
                self.assertIn(' ds_seed)', sql)
                return 't' if next(iter(self.engine(sql, ["UPDATE file SET repository_path=NULL"], REPOSITORY_SETUP)[0].values())) else 'f'
            runner.sql = no_seed
            with self.assertRaises(RunnerError) as error:
                runner.generate_table('ct_ds_no_file', f, entry, {table_key(t): t for t in metadata}, 1)
            self.assertEqual(error.exception.code, 'SAMPLE_FILE_PATH_REQUIRED')

    def test_missing_file_paths_are_filled_only_in_clone_and_existing_paths_are_retained(self):
        _p, _raw, plan, metadata, _counts = self.repository_plan()
        f = next(t for t in metadata if t['name'] == 'file')
        setup = REPOSITORY_SETUP + "INSERT INTO file VALUES('p1','b1','f/unsafe-id','r1',NULL),('p1','b1','blank','r1','   ');"
        statements = []
        with tempfile.TemporaryDirectory() as directory:
            runner = SampleRunner(SimpleNamespace(root=Path(directory), layout={'runs': 'runs'}, config={}))
            runner.sql = lambda db, query: statements.append(query)
            with self.assertRaises(RunnerError) as error:
                runner.fill_missing_file_names('ct_source', f)
            self.assertEqual(error.exception.code, 'INVALID_SAMPLE_DATASET')
            self.assertEqual(statements, [])
            with self.assertRaises(RunnerError) as blocked:
                runner.fill_missing_file_names('ct_ds_names', {**f, 'triggers': 1})
            self.assertEqual(blocked.exception.code, 'SAMPLE_PREVIEW_REQUIRED')
            self.assertEqual(statements, [])
            runner.fill_missing_file_names('ct_ds_names', f)
        result = self.engine('''SELECT repository_path FROM file ORDER BY file_uuid''', statements, setup)
        self.assertEqual(result[0]['repository_path'], 'sample_' + hashlib.md5(b'blank').hexdigest() + '.dat')
        self.assertEqual(result[1]['repository_path'], 'sample_' + hashlib.md5(b'f/unsafe-id').hexdigest() + '.dat')
        self.assertEqual(result[2]['repository_path'], 'real/model.xlsx')
        untouched = self.engine('SELECT count(*) AS missing FROM file WHERE repository_path IS NULL OR btrim(repository_path)=\'\'', setup=setup)
        self.assertEqual(untouched, [{'missing': 2}])

    def test_empty_file_table_gets_single_level_names_for_nullable_and_required_path_columns(self):
        for nullable in (True, False):
            with self.subTest(nullable=nullable):
                _p, _raw, plan, metadata, _counts = self.repository_plan()
                f = next(t for t in metadata if t['name'] == 'file')
                f['count'] = 0
                path = next(c for c in f['columns'] if c['name'] == 'repository_path')
                path['nullable'] = nullable
                entry = next(t for t in plan['tables'] if t['name'] == 'file')
                key = next(c for c in f['columns'] if c['name'] == 'file_uuid')
                with tempfile.TemporaryDirectory() as directory:
                    runner = SampleRunner(SimpleNamespace(root=Path(directory), layout={'runs': 'runs'}, config={}))
                    uuid = runner.column_expression(f, key, entry, 1, 0, False, ['file_uuid'])
                    filename = runner.column_expression(f, path, entry, 1, 0, False, ['file_uuid'])
                result = self.engine('SELECT ' + uuid + ' AS uuid,' + filename + ' AS name FROM generate_series(1,3) g(i)')
                self.assertEqual(len({r['name'] for r in result}), 3)
                for row in result:
                    self.assertEqual(row['name'], 'sample_' + hashlib.md5(row['uuid'].encode()).hexdigest() + '.dat')
                    self.assertNotRegex(row['name'], r'[/\\]')

    def test_h2_zero_task_target_and_empty_ai_schedule_build_with_application_defaults(self):
        from app.modules.contrack_environments.customer_profile import collection_profile
        from app.modules.contrack_environments.source_model import attach_builtin_model
        from test_contrack_customer_profile import h2_members, zip_bytes
        setup = '''
          CREATE TABLE project(project_seq_no bigint PRIMARY KEY,project_id text UNIQUE NOT NULL);
          INSERT INTO project VALUES(1,'p1'),(2,'p2');
          CREATE TABLE client_processing_task(project_id text,branch_uuid text,client_processing_id text,
            client_processing_mode integer,PRIMARY KEY(project_id,branch_uuid,client_processing_id));
          CREATE TABLE ai_training_schedule_setting(project_id text PRIMARY KEY REFERENCES project(project_id),
            ai_training_day varchar(1000) NOT NULL,ai_training_time_from integer,ai_training_time_to integer,
            ai_training_max_time integer NOT NULL CHECK(ai_training_max_time>0));
        '''
        content = 'status,reason,is_sample,schema,table,estimated_rows\nEstimated,None,false,PUBLIC,CLIENT_PROCESSING_TASK,0\nEstimated,None,false,PUBLIC,AI_TRAINING_SCHEDULE_SETTING,1\n'
        p, _ = collection_profile(zip_bytes(h2_members(content)), 'H2 settings regression', '5.2.0')
        p = attach_builtin_model(p)
        raw = json.loads(next(iter(self.engine(SCHEMA_SQL, setup=setup)[0].values())))
        for t in raw:
            t['count'] = 2 if t['name'] == 'project' else 0
        plan = make_plan(p, raw, 100, 1)
        self.assertEqual(plan['issues'], [], plan['issues'])
        metadata, issues, _ = effective_metadata(p, raw)
        self.assertEqual(issues, [])
        catalog = {table_key(t): t for t in metadata}
        statements = []
        with tempfile.TemporaryDirectory() as directory:
            runner = SampleRunner(SimpleNamespace(root=Path(directory), layout={'runs': 'runs'}, config={}))
            def record(_database, query):
                if query.startswith('SELECT count(*)'):
                    return '1'
                statements.append(query)
                return ''
            runner.sql = record
            for entry in plan['tables']:
                if entry['additional']:
                    runner.generate_table('ct_ds_h2_settings', catalog[table_key(entry)], entry, catalog, 1)
        result = self.engine('''SELECT ai_training_day,ai_training_time_from,ai_training_time_to,ai_training_max_time,
            (SELECT count(*) FROM client_processing_task) AS untouched_tasks,
            EXISTS(SELECT 1 FROM project p WHERE p.project_id=s.project_id) AS valid_project
            FROM ai_training_schedule_setting s''', statements, setup)
        self.assertEqual(result, [{'ai_training_day': '0,6', 'ai_training_time_from': 1200,
            'ai_training_time_to': 480, 'ai_training_max_time': 20, 'untouched_tasks': 0, 'valid_project': True}])

    def test_evidence_analysis_and_fmea_own_keys_and_parent_targets_execute_in_postgres(self):
        fixtures = Path(__file__).parent / 'fixtures'
        setup = (fixtures / 'contrack_522_core.sql').read_text(encoding='utf-8') + (fixtures / 'contrack_520_feature_parents.sql').read_text(encoding='utf-8')
        setup += "INSERT INTO branch VALUES('p1','b2','Seed branch 2',false),('p1','b3','Seed branch 3',false);"
        parent_rows = {'analysis_task': 2, 'attribute_evidence_setting': 2, 'fmea_set': 1,
                       'fmea_vendor': 2, 'fmea_display_column': 1, 'fmea_guideword': 1, 'fmea_rating': 2}
        child_rows = {'attribute_evidence_enum': 3, 'diffs_analysis_result': 4, 'element_analysis_result': 4,
                      'fmea': 3, 'fmea_action_priority': 4, 'fmea_display_column_detail': 4,
                      'fmea_failure_mode': 3, 'fmea_rating_involuntary': 3, 'branch_in_repository': 3}
        p = validate_profile({'format_version': 1, 'name': 'Feature dependency regression', 'schema_version': '5.2.0',
            'source_model': builtin_model('contrack-5.2.0'),
            'tables': [{'schema': 'public', 'name': name, 'rows': rows} for name, rows in {**parent_rows, **child_rows}.items()]})
        raw = json.loads(next(iter(self.engine(SCHEMA_SQL, setup=setup)[0].values())))
        initial = {'project', 'branch', 'repository_setting', 'file', 'product', 'contrack_user', 'user_role'}
        counts = {t['name']: int(t['name'] in initial) for t in raw}
        counts['branch'] = 3
        for t in raw:
            t['count'] = counts[t['name']]
        missing = {**p, 'tables': [t for t in p['tables'] if t['name'] in child_rows]}
        missing_plan = make_plan(missing, raw, 100, 1)
        self.assertEqual(missing_plan['diagnostics']['unseeded_tables'], [])
        needs = missing_plan['diagnostics']['required_seed_tables']
        self.assertTrue(all(t['can_set_target'] for t in needs))
        self.assertIn('public.fmea_set', [t['table'] for t in needs])
        plan = make_plan(p, raw, 100, 1)
        self.assertEqual(plan['issues'], [], plan['issues'])
        metadata, issues, _notes = effective_metadata(p, raw)
        self.assertEqual(issues, [])
        catalog = {table_key(t): t for t in metadata}
        entries = {table_key(t): t for t in plan['tables']}
        self.assertFalse(any(fk['table'] == 'tag' for fk in catalog['public.branch_in_repository']['fks']))
        pools = {**{name: 1 for name in parent_rows}, 'attribute_evidence_enum': 2, 'diffs_analysis_result': 2,
                 'element_analysis_result': 2, 'fmea': 1, 'fmea_action_priority': 2, 'fmea_display_column_detail': 1,
                 'fmea_failure_mode': 1, 'branch_in_repository': 1}
        statements, checks = [], []
        active = ''
        with tempfile.TemporaryDirectory() as directory:
            runner = SampleRunner(SimpleNamespace(root=Path(directory), layout={'runs': 'runs'}, config={}))
            def record(_db, query):
                if query.endswith(' SELECT count(*) FROM ds_values'):
                    return str(pools[active])
                if query.startswith('SELECT count(*)') or query.startswith('SELECT COALESCE(max('):
                    return str(counts[re.search(r'FROM "public"\."([^\"]+)"', query)[1]])
                if query.startswith('SELECT EXISTS'):
                    checks.append(query)
                    return 'f'
                statements.append(query)
                inserted = re.search(r'INSERT INTO "public"\."([^\"]+)"', query)
                if inserted:
                    counts[inserted[1]] = entries['public.' + inserted[1]]['target']
                return ''
            runner.sql = record
            for key in plan['order']:
                active = catalog[key]['name']
                runner.generate_table('ct_ds_features', catalog[key], entries[key], catalog, 1)
                catalog[key]['count'] = counts[active]
            for t in raw:
                t['count'] = counts[t['name']]
            runner.inspect = lambda _db: raw
            runner.validate_database('ct_ds_features', {'plan': plan, 'built_schema': runner.schema_hash(raw)})
        invalid = ' OR '.join('(' + q.removeprefix('SELECT ') + ')' for q in checks)
        columns = [f'(SELECT count(*) FROM "{name}") AS "{name}"' for name in child_rows]
        result = self.engine('SELECT ' + ','.join(columns) + ',(' + invalid + ') AS invalid_references', statements, setup)
        self.assertEqual(result, [{**child_rows, 'invalid_references': False}])

    def test_520_remaining_trace_domain_and_file_flags_build_with_valid_references(self):
        fixtures = Path(__file__).parent / 'fixtures'
        setup = (fixtures / 'contrack_522_core.sql').read_text(encoding='utf-8')
        setup += (fixtures / 'contrack_520_trace.sql').read_text(encoding='utf-8')
        path = Path(__file__).resolve().parents[2] / 'deploy/contrack-environments/contrack-5.2.0-sample.example.json'
        p = json.loads(path.read_text(encoding='utf-8'))
        p['source_model'] = builtin_model(p['source_model'])
        p['tables'] += [{'schema': 'public', 'name': name, 'rows': count} for name, count in [
            ('product_domain', 4), ('branch_in_repository', 4), ('auto_trace_destination_setting', 6), ('auto_trace_element_id_setting', 6),
            ('file_flag_edit', 8), ('in_process_trace', 10), ('inter_process_trace', 10),
            ('in_process_trace_status', 5), ('inter_process_trace_status', 5)]]
        p = validate_profile(p)
        raw = json.loads(next(iter(self.engine(SCHEMA_SQL, setup=setup)[0].values())))
        counts = {t['name']: (1 if t['name'] in ('contrack_user', 'user_role') else 0) for t in raw}
        for t in raw:
            t['count'] = counts[t['name']]
        plan = make_plan(p, raw, 100, 1)
        self.assertEqual(plan['issues'], [], plan['issues'])
        metadata, issues, _notes = effective_metadata(p, raw)
        self.assertEqual(issues, [])
        catalog = {table_key(t): t for t in metadata}
        entries = {table_key(t): t for t in plan['tables']}
        self.assertFalse(any(fk['table'] in ('trace_line_type_llm', 'attribute_datatype') for t in metadata for fk in t['fks']))
        self.assertEqual(entries['public.file_flag_edit']['generation']['allocation_key'], ['file_uuid'])
        pools = {'branch': 2, 'repository_setting': 2, 'file': 4, 'product': 20, 'element': 20,
                 'attribute_setting': 4, 'product_domain': 2, 'branch_in_repository': 4,
                 'auto_trace_destination_setting': 8, 'auto_trace_element_id_setting': 8}
        statements, validations = [], []
        active = ''
        with tempfile.TemporaryDirectory() as directory:
            runner = SampleRunner(SimpleNamespace(root=Path(directory), layout={'runs': 'runs'}, config={}))
            def record(_database, query):
                if query.endswith(' SELECT count(*) FROM ds_values'):
                    return str(pools[active])
                if query.startswith('SELECT count(*)') or query.startswith('SELECT COALESCE(max('):
                    name = re.search(r'FROM "public"\."([^\"]+)"', query)[1]
                    return str(counts[name])
                if query.startswith('SELECT EXISTS'):
                    validations.append(query)
                    return 'f'
                statements.append(query)
                match = re.search(r'INSERT INTO "public"\."([^\"]+)"', query)
                if match:
                    counts[match[1]] = entries['public.' + match[1]]['target']
                return ''
            runner.sql = record
            for key in plan['order']:
                active = catalog[key]['name']
                runner.generate_table('ct_ds_520_links', catalog[key], entries[key], catalog, 1)
                catalog[key]['count'] = counts[active]
            for t in raw:
                t['count'] = counts[t['name']]
            runner.inspect = lambda _db: raw
            runner.validate_database('ct_ds_520_links', {'plan': plan, 'built_schema': runner.schema_hash(raw)})
        invalid = ' OR '.join('(' + query.removeprefix('SELECT ') + ')' for query in validations)
        result = self.engine('''SELECT
          (SELECT count(*) FROM auto_trace_destination_setting) AS domain_settings,
          (SELECT count(*) FROM auto_trace_element_id_setting) AS id_settings,
          (SELECT count(*) FROM file_flag_edit) AS flags,
          (SELECT count(DISTINCT file_uuid) FROM file_flag_edit) AS unique_flag_files,
          (SELECT count(*) FROM file_flag_edit WHERE action NOT IN(1,2) OR user_id<>'existing-user') AS invalid_flags,
          (SELECT count(*) FROM in_process_trace) AS in_traces,
          (SELECT count(*) FROM inter_process_trace) AS inter_traces,
          (SELECT count(*) FROM in_process_trace_status) AS in_statuses,
          (SELECT count(*) FROM inter_process_trace_status) AS inter_statuses,
          (SELECT count(*) FROM in_process_trace WHERE upper_product_uuid=lower_product_uuid AND upper_element_uuid=lower_element_uuid) AS self_links,
          (SELECT count(*) FROM trace_line_type_llm) AS untouched_optional_feature,
          (SELECT count(*) FROM tag) AS untouched_empty_tag,
          (SELECT count(*) FROM branch_in_repository WHERE tag_uuid IS NULL) AS optional_tag_references,
          (''' + invalid + ') AS invalid_references', statements, setup)
        self.assertEqual(result, [{'domain_settings': 6, 'id_settings': 6, 'flags': 8, 'unique_flag_files': 8,
                                  'invalid_flags': 0, 'in_traces': 10, 'inter_traces': 10,
                                  'in_statuses': 5, 'inter_statuses': 5, 'self_links': 0, 'untouched_optional_feature': 0,
                                  'untouched_empty_tag': 0, 'optional_tag_references': 4,
                                  'invalid_references': False}])
        key = 'project_id,branch_uuid,upper_product_uuid,upper_element_uuid,lower_product_uuid,lower_element_uuid'
        corrupted = self.engine('SELECT ' + invalid + ' AS invalid_references', [*statements,
            "UPDATE in_process_trace_status SET lower_element_uuid='missing' WHERE (" + key + ') IN(SELECT ' + key + ' FROM in_process_trace_status LIMIT 1)'], setup)
        self.assertEqual(corrupted, [{'invalid_references': True}])

    def test_customer_zip_targets_generate_real_postgres_rows_with_valid_links_and_preserved_seed(self):
        from app.modules.contrack_environments.customer_profile import collection_profile
        from test_contrack_customer_profile import zip_bytes
        profile, _report = collection_profile(zip_bytes(), 'Customer collection', '5.2.0')
        rows = self.engine(SCHEMA_SQL)
        metadata = json.loads(next(iter(rows[0].values())))
        for table in metadata:
            table['count'] = 1
        plan = make_plan(profile, metadata, 100, 1)
        self.assertEqual(plan['issues'], [], plan)
        statements = []
        catalog = {table_key(t): t for t in metadata}
        with tempfile.TemporaryDirectory() as directory:
            runner = SampleRunner(SimpleNamespace(root=Path(directory), layout={'runs': 'runs'}, config={}))
            def record(_database, query):
                if query.startswith('SELECT count(*)') or query.startswith('SELECT COALESCE(max('):
                    name = re.search(r'FROM "public"\."([^\"]+)"', query)[1]
                    return str(catalog['public.' + name]['count'])
                statements.append(query)
                return ''
            runner.sql = record
            entries = {table_key(t): t for t in plan['tables']}
            for key in plan['order']:
                runner.generate_table('ct_ds_zip', catalog[key], entries[key], catalog, 1)
                catalog[key]['count'] = entries[key]['target']
        result = self.engine('''SELECT (SELECT count(*) FROM projects) AS projects,
          (SELECT count(*) FROM items) AS items,
          (SELECT count(*) FROM items i LEFT JOIN projects p ON i.project_id=p.id AND i.tenant_id=p.tenant_id
           WHERE p.id IS NULL) AS orphans,
          (SELECT name FROM projects WHERE id=1) AS preserved_seed,
          (SELECT count(DISTINCT external_id) FROM items) AS unique_uuids''', statements)
        self.assertEqual(result, [{'projects': 3, 'items': 6, 'orphans': 0, 'preserved_seed': 'seed', 'unique_uuids': 6}])

    def test_source_informed_core_sample_joins_projects_and_checks_references_without_db_fks(self):
        self.assert_core_model_sql('5.2.2')

    def test_521_model_generates_linked_empty_core_tables_and_retains_login_seed_in_postgres(self):
        self.assert_core_model_sql('5.2.1')

    def test_520_model_generates_linked_empty_core_tables_and_retains_login_seed_in_postgres(self):
        self.assert_core_model_sql('5.2.0')

    def assert_core_model_sql(self, version):
        fixture = Path(__file__).parent / 'fixtures/contrack_522_core.sql'
        setup = fixture.read_text(encoding='utf-8')
        sample = Path(__file__).resolve().parents[2] / ('deploy/contrack-environments/contrack-' + version + '-sample.example.json')
        p = json.loads(sample.read_text(encoding='utf-8'))
        p['schema_version'] = version
        p['source_model'] = builtin_model('contrack-' + version)
        p = validate_profile(p)
        rows = self.engine(SCHEMA_SQL, setup=setup)
        raw = json.loads(next(iter(rows[0].values())))
        counts = {t['name']: (1 if t['name'] in ('contrack_user', 'user_role') else 0) for t in raw}
        for t in raw:
            t['count'] = counts[t['name']]
        self.assertTrue(all(not t['fks'] for t in raw))
        plan = make_plan(p, raw, 100, 1)
        self.assertEqual(plan['issues'], [], plan)
        metadata, issues, _notes = effective_metadata(p, raw)
        self.assertEqual(issues, [])
        catalog = {table_key(t): t for t in metadata}
        entries = {table_key(t): t for t in plan['tables']}
        pools = {'branch': 2, 'repository_setting': 2, 'file': 4, 'product': 20, 'element': 20, 'attribute_setting': 4}
        statements, validations = [], []
        active = ''
        with tempfile.TemporaryDirectory() as directory:
            runner = SampleRunner(SimpleNamespace(root=Path(directory), layout={'runs': 'runs'}, config={}))
            def record(_database, query):
                if query.endswith(' SELECT count(*) FROM ds_values'):
                    return str(pools[active])
                if query.startswith('SELECT count(*)') or query.startswith('SELECT COALESCE(max('):
                    name = re.search(r'FROM "public"\."([^"]+)"', query)[1]
                    return str(counts[name])
                if query.startswith('SELECT EXISTS'):
                    validations.append(query)
                    return 'f'
                statements.append(query)
                match = re.search(r'INSERT INTO "public"\."([^"]+)"', query)
                if match:
                    counts[match[1]] = entries['public.' + match[1]]['target']
                return ''
            runner.sql = record
            for key in plan['order']:
                active = catalog[key]['name']
                runner.generate_table('ct_ds_model', catalog[key], entries[key], catalog, 1)
                catalog[key]['count'] = counts[active]
            for t in raw:
                t['count'] = counts[t['name']]
            runner.inspect = lambda _db: raw
            dataset = {'plan': plan, 'built_schema': runner.schema_hash(raw)}
            report = runner.validate_database('ct_ds_model', dataset)
            self.assertGreater(report['sampling_references_checked'], 0)
        validation = ' OR '.join('(' + q.removeprefix('SELECT ') + ')' for q in validations)
        query = '''SELECT (SELECT count(*) FROM project) AS projects,
          (SELECT count(*) FROM branch) AS branches,(SELECT count(*) FROM repository_setting) AS repositories,
          (SELECT count(*) FROM file) AS files,(SELECT count(*) FROM product) AS products,
          (SELECT count(*) FROM element) AS elements,(SELECT count(*) FROM attribute_setting) AS settings,
          (SELECT count(*) FROM attribute) AS attributes,(SELECT count(*) FROM project_member) AS memberships,
          (SELECT password_hash FROM contrack_user) AS unchanged_password,
          (SELECT count(*) FROM pg_constraint WHERE contype='f') AS physical_fks, (''' + validation + ') AS invalid_references'
        result = self.engine(query, statements, setup)
        self.assertEqual(result, [{'projects': 2, 'branches': 4, 'repositories': 2, 'files': 20, 'products': 20,
                                  'elements': 200, 'settings': 8, 'attributes': 400, 'memberships': 2,
                                  'unchanged_password': 'UNCHANGED_HASH', 'physical_fks': 0, 'invalid_references': False}])
        corrupted = self.engine('SELECT ' + validation + ' AS invalid_references',
                                [*statements, "UPDATE product SET file_uuid='missing'"], setup)
        self.assertEqual(corrupted, [{'invalid_references': True}])
        with tempfile.TemporaryDirectory() as directory:
            runner = SampleRunner(SimpleNamespace(root=Path(directory), layout={'runs': 'runs'}, config={}))
            expression = runner.column_expression(
                {'schema': 'public', 'name': 'project', 'count': 2, 'source_model_active': True},
                {'name': 'project_name', 'type': 'varchar', 'sql_type': 'varchar(100)'},
                {'columns': {'project_name': {'kind': 'text', 'prefix': 'Sample project '}}}, 1, 2, True)
        initial_names = "INSERT INTO project(project_id,project_name) VALUES('p1','Sample project 1'),('p2','Sample project 2');"
        insertion = "INSERT INTO project(project_id,project_name) SELECT 'p3'," + expression + ' FROM generate_series(1,1) g(i)'
        appended = self.engine("SELECT project_name FROM project WHERE project_id='p3'", [insertion], setup + initial_names)
        self.assertEqual(appended, [{'project_name': 'Sample project 3'}])

    def test_resource_metadata_query_executes_and_returns_table_and_index_statistics(self):
        result = self.engine(DATABASE_SQL)
        value = json.loads(next(iter(result[0].values())))
        self.assertTrue(value['version'])
        self.assertEqual({t['table'] for t in value['tables']}, {'items', 'projects'})
        self.assertTrue(all(t['schema'] == 'public' and t['table_bytes'] > 0 and t['index_bytes'] > 0 for t in value['tables']))

    def engine(self, query, statements=(), setup=SETUP):
        result = subprocess.run(['node', '-e', NODE, os.environ['CT_SAMPLE_SQL_ENGINE']],
            input=json.dumps({'setup': setup, 'query': query, 'statements': statements}),
            capture_output=True, text=True, timeout=90, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def capture_composite(self, targets, capacities=None):
        rows = self.engine(SCHEMA_SQL, setup=COMPOSITE_SETUP)
        metadata = json.loads(next(iter(rows[0].values())))
        counts = {'project': 2, 'contrack_user': 2, 'branch': 2, 'attribute': 1,
                  'project_member': 1, 'domain_reference': 0, 'audit_log': 0, 'floating_waiting_user': 0}
        for table in metadata:
            table['count'] = counts[table['name']]
        profile = {'format_version': 1, 'name': 'ConTrack composite fixtures', 'schema_version': '5.2.2',
                   'tables': [{'schema': 'public', 'name': name, 'rows': count} for name, count in targets.items()]}
        plan = make_plan(profile, metadata, 100, 1)
        self.assertEqual(plan['issues'], [], plan)
        catalog = {table_key(t): t for t in metadata}
        entries = {table_key(t): t for t in plan['tables']}
        statements = []
        with tempfile.TemporaryDirectory() as directory:
            runner = SampleRunner(SimpleNamespace(root=Path(directory), layout={'runs': 'runs'}, config={}))
            def record(_database, query):
                if query.startswith('SELECT count(*)') or query.startswith('SELECT COALESCE(max('):
                    name = re.search(r'FROM "public"\."([^"]+)"', query)[1]
                    return str(counts[name])
                statements.append(query)
                match = re.search(r'INSERT INTO "public"\."([^"]+)"', query)
                if match:
                    name = match[1]
                    counts[name] = min(targets[name], (capacities or {}).get(name, targets[name]))
                return ''
            runner.sql = record
            try:
                for key in plan['order']:
                    runner.generate_table('ct_ds_test', catalog[key], entries[key], catalog, plan['seed'])
                    catalog[key]['count'] = entries[key]['target']
            except RunnerError as exc:
                return plan, statements, exc.code
        return plan, statements, None

    def test_composite_keys_shared_fk_context_unused_pairs_and_empty_timestamps_execute_in_postgres(self):
        plan, statements, failure = self.capture_composite({'branch': 3, 'attribute': 5, 'project_member': 4,
                                                           'domain_reference': 4, 'audit_log': 2, 'floating_waiting_user': 3})
        self.assertIsNone(failure)
        result = self.engine("""SELECT (SELECT count(*) FROM branch) AS branches,
          (SELECT count(*) FROM attribute) AS attributes,
          (SELECT count(*) FROM project_member) AS members,
          (SELECT count(*) FROM domain_reference) AS refs,
          (SELECT count(*) FROM audit_log WHERE occurred_at IS NOT NULL) AS dated_audits,
          (SELECT count(DISTINCT connect_start_time) FROM floating_waiting_user) AS temporal_keys,
          (SELECT count(DISTINCT project_id) FROM attribute) AS attribute_projects,
          (SELECT count(*) FROM branch WHERE length(branch_uuid)=36) AS valid_uuid_length,
          (SELECT count(*) FROM domain_reference r LEFT JOIN branch b USING(project_id,branch_uuid)
            LEFT JOIN project_member m ON m.project_id=r.project_id AND m.user_id=r.user_id
            WHERE b.branch_uuid IS NULL OR m.user_id IS NULL) AS orphans""", statements, COMPOSITE_SETUP)
        self.assertEqual(result, [{'branches': 3, 'attributes': 5, 'members': 4, 'refs': 4, 'dated_audits': 2, 'temporal_keys': 3,
                                  'attribute_projects': 1, 'valid_uuid_length': 3, 'orphans': 0}])
        self.assertTrue(any(t['generation']['strategy'] == 'combinations' for t in plan['tables']))

    def test_exhausted_fk_key_space_stops_instead_of_claiming_the_requested_count(self):
        _, statements, failure = self.capture_composite({'project_member': 5}, {'project_member': 4})
        self.assertEqual(failure, 'SAMPLE_KEY_SPACE_EXHAUSTED')
        result = self.engine('SELECT count(*) AS members FROM project_member', statements, COMPOSITE_SETUP)
        self.assertEqual(result, [{'members': 4}])

    def test_production_catalog_query_and_generator_execute_with_fk_uuid_identity_choices_and_indexes(self):
        rows = self.engine(SCHEMA_SQL)
        metadata = json.loads(next(iter(rows[0].values())))
        for table in metadata:
            table['count'] = 1
        profile = {'format_version': 1, 'name': 'SQL execution check', 'schema_version': '5.2.0', 'tables': [
            {'schema': 'public', 'name': 'projects', 'rows': 4, 'columns': {'name': {'kind': 'text', 'prefix': "P'\\"}}},
            {'schema': 'public', 'name': 'items', 'rows': 13, 'columns': {'enabled': {'kind': 'choice', 'values': [True, False]},
                'name': {'kind': 'constant', 'value': "Test ' quoted \\ text"}},
             'indexes': [{'name': 'sample_item_project_idx', 'columns': ['project_id']}]}
        ]}
        plan = make_plan(profile, metadata, 100, 42)
        self.assertEqual(plan['issues'], [], plan)
        statements = []
        catalog = {table_key(t): t for t in metadata}
        with tempfile.TemporaryDirectory() as directory:
            runner = SampleRunner(SimpleNamespace(root=Path(directory), layout={'runs': 'runs'}, config={}))
            def record(database, query):
                if query.startswith('SELECT count(*)') or query.startswith('SELECT COALESCE(max('):
                    name = re.search(r'FROM "public"\."([^"]+)"', query)[1]
                    return str(catalog['public.' + name]['count'])
                statements.append(query)
                return ''
            runner.sql = record
            entries = {table_key(t): t for t in plan['tables']}
            for key in plan['order']:
                runner.generate_table('ct_ds_test', catalog[key], entries[key], catalog, plan['seed'])
                catalog[key]['count'] = entries[key]['target']
            runner.add_indexes('ct_ds_test', plan, catalog)
        result = self.engine("""SELECT (SELECT count(*) FROM projects) AS projects,
          (SELECT count(*) FROM items) AS items,
          (SELECT count(DISTINCT external_id) FROM items) AS unique_uuids,
          (SELECT count(*) FROM items i LEFT JOIN projects p ON i.project_id=p.id AND i.tenant_id=p.tenant_id
           WHERE p.id IS NULL) AS orphans,
          (SELECT count(*) FROM pg_indexes WHERE indexname='sample_item_project_idx') AS custom_indexes,
          nextval(pg_get_serial_sequence('items','id')) AS next_item_id""", statements)
        self.assertEqual(result, [{'projects': 4, 'items': 13, 'unique_uuids': 13, 'orphans': 0,
                                   'custom_indexes': 1, 'next_item_id': 14}])
