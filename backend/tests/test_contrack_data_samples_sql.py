"""Optional execution of production SQL using an isolated embedded PostgreSQL engine.

Set CT_SAMPLE_SQL_ENGINE to the installed @electric-sql/pglite package directory.
No running PostgreSQL server, customer data, Docker socket or application DB is used.
"""
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from app.modules.contrack_environments.sample_profile import make_plan, table_key
from app.modules.contrack_environments.sample_runner import SampleRunner, SCHEMA_SQL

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


@unittest.skipUnless(os.getenv('CT_SAMPLE_SQL_ENGINE'), 'Set CT_SAMPLE_SQL_ENGINE to run embedded PostgreSQL SQL checks')
class NativeSQLTests(unittest.TestCase):
    def engine(self, query, statements=()):
        result = subprocess.run(['node', '-e', NODE, os.environ['CT_SAMPLE_SQL_ENGINE']],
            input=json.dumps({'setup': SETUP, 'query': query, 'statements': statements}),
            capture_output=True, text=True, timeout=90, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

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
