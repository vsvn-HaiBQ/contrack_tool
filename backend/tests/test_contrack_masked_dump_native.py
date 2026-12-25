"""Opt-in real PostgreSQL + SVN test. A fresh local PG cluster emulates Docker exec only.

No existing database/server is contacted. Set CT_MASKED_PG_BIN to installed PostgreSQL binaries.
Docker's resource/isolation arguments have separate unit contract tests.
"""
import io
import importlib.util
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_contrack_masked_dump as unit
from test_contrack_version_switch import LocalBridge
from app.modules.contrack_environments.host_runner import RunnerError, save_json
from app.modules.contrack_environments.masked_database import ADMIN, MaskedDatabase, MaskedRestoreError
from app.modules.contrack_environments.masked_repository import MaskedSVNError, SVNRepositories
from app.modules.contrack_environments.masked_runner import MaskedRunner
from app.modules.contrack_environments.masked_service import MaskedDumpService
from app.modules.contrack_environments.state import RuntimeStateService, read_yaml

PG_BIN = os.environ.get('CT_MASKED_PG_BIN')


@unittest.skipUnless(PG_BIN and all(shutil.which(t) for t in ('svn', 'svnadmin', 'svnlook')), 'Set CT_MASKED_PG_BIN and install SVN to run native integration')
class NativeMaskedTests(unittest.TestCase):
    def setUp(self):
        self.case = unit.MaskedServiceCase()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.root, self.settings, self.host = self.case.root, self.case.settings, self.case.host

    def test_native_restore_mapping_activation_failure_recovery_and_explicit_rollback(self):
        self.run_workflow('preserve')

    def test_native_github_to_svn_keeps_ids_tags_and_source_dump(self):
        self.run_workflow('github_to_svn')

    def run_workflow(self, repository_mode):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parents[2] / '.tmp') as temporary:
            directory = Path(temporary).resolve()
            data = directory / 'pgdata'
            flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
            def run(tool, args, source=None, capture=True, stderr_file=None):
                if tool == 'pg_ctl':
                    # Windows postmaster can inherit pipe handles from pg_ctl. A real file
                    # avoids communicate() waiting for the lifetime of the background server.
                    output_path = directory / 'pg-ctl-output.log'
                    with output_path.open('ab') as output:
                        result = subprocess.run([str(Path(PG_BIN) / tool), *args], stdin=source,
                            stdout=output, stderr=output, timeout=120, creationflags=flags)
                    if result.returncode:
                        self.fail('pg_ctl: ' + output_path.read_text(errors='replace'))
                    return ''
                result = subprocess.run([str(Path(PG_BIN) / tool), *args], stdin=source,
                    stdout=subprocess.PIPE, stderr=stderr_file if stderr_file is not None else subprocess.PIPE,
                    timeout=120, creationflags=flags)
                if result.returncode:
                    if stderr_file is not None:
                        raise RunnerError('HOST_COMMAND_FAILED')
                    self.fail(tool + ': ' + result.stderr.decode('utf-8', errors='replace'))
                return result.stdout.decode('utf-8').strip() if capture else None
            run('initdb', ['-D', str(data), '-U', ADMIN, '-A', 'trust', '--encoding=UTF8', '--locale=C'])
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0))
                port = sock.getsockname()[1]
            run('pg_ctl', ['-D', str(data), '-l', str(directory / 'postgres.log'), '-o', f'-h 127.0.0.1 -p {port}', '-w', 'start'])
            try:
                connection = ['-h', '127.0.0.1', '-p', str(port), '-U', ADMIN]
                run('createdb', [*connection, 'synthetic_source'])
                fixture = (Path(__file__).parent / 'fixtures/contrack_masked_demo.sql').read_text(encoding='utf-8')
                fixture += '''
ALTER TABLE branch_in_repository ADD COLUMN is_branch_tag boolean DEFAULT false;
ALTER TABLE branch_in_repository ADD COLUMN is_direct_push_prohibition boolean DEFAULT false;
CREATE TABLE tag(project_id text, branch_uuid text, repository_uuid text, branch_in_repository_uuid text,
 tag_uuid text, commit_hash text, contrack_revision bigint, PRIMARY KEY(project_id,branch_uuid,repository_uuid,branch_in_repository_uuid,tag_uuid));
'''
                if repository_mode == 'github_to_svn':
                    fixture += '''
UPDATE repository_setting SET repository='GitHub',repository_uri='https://github.example.invalid/customer/repo' WHERE project_id='p1';
UPDATE branch_in_repository SET branch_in_reporitory_path='refs/tags/v1',is_branch_tag=true WHERE project_id='p1';
UPDATE file SET hash_commit='SOURCE_GIT_COMMIT' WHERE project_id='p1';
'''
                if os.name == 'nt':
                    fixture = fixture.replace('仕様', 'requirements')
                script = directory / 'fixture.sql'
                script.write_text(fixture, encoding='utf-8')
                run('psql', [*connection, '-X', '--set=ON_ERROR_STOP=1', '-d', 'synthetic_source', '-f', str(script)])
                archive = directory / 'source.dump'
                run('pg_dump', [*connection, '-Fc', '-f', str(archive), 'synthetic_source'])
                host = self.host
                original_command = host.command
                docker_calls = []
                def command(argv, **kwargs):
                    if argv[0] != 'docker':
                        return original_command(argv, **kwargs)
                    docker_calls.append(argv)
                    if argv[1] in ('info', 'image'):
                        return 'local-test-image'
                    if argv[1:3] == ['run', '--rm']:
                        return run('pg_restore', ['--list'], kwargs.get('source'))
                    if argv[1:3] == ['network', 'inspect']:
                        environment_id = argv[-1].removeprefix('ct-md-').removesuffix('-net')
                        environment_id = environment_id[:15].upper() + environment_id[15:]
                        return json.dumps(unit.bridge_inspection(environment_id)[1])
                    if argv[1] in ('network', 'volume') or argv[1:3] == ['run', '-d']:
                        return 'new-resource'
                    if argv[1] == 'inspect':
                        environment_id = argv[-1].removeprefix('ct-md-')
                        environment_id = environment_id[:15].upper() + environment_id[15:]
                        if 'Networks' in argv[3]: return json.dumps(unit.bridge_inspection(environment_id)[0])
                        return environment_id
                    if argv[1] == 'exec':
                        self.assertTrue(argv[3].startswith('ct-md-'))
                        tool, args = argv[4], argv[5:]
                        if tool == 'pg_isready':
                            # Route only to this native test cluster, never the machine's port 5432.
                            args = [a for a in args if not a.startswith(('--host=', '--port='))]
                        return run(tool, [*connection[:4], *args], kwargs.get('source'), kwargs.get('capture', False), kwargs.get('stderr_file'))
                    raise AssertionError(argv)
                host.command = command
                self.s = MaskedDumpService(self.settings, LocalBridge(host))
                actual_svn = SVNRepositories._command
                fail_svn_endpoint = repository_mode == 'github_to_svn'
                legacy_reader = repository_mode == 'github_to_svn'
                def svn_command(args):
                    nonlocal fail_svn_endpoint
                    prefix = 'svn://demo.internal:3690/'
                    if fail_svn_endpoint and args[:2] == ['svn', 'info'] and any(str(a).startswith(prefix) for a in args):
                        fail_svn_endpoint = False
                        raise MaskedSVNError(args, b'svn: E170013: Unable to connect\nsvn: E000111: Connection refused private-customer-path\n', 1)
                    if legacy_reader and args[:2] == ['svn', 'info']:
                        for value in args:
                            if str(value).startswith(prefix):
                                relative = str(value)[len(prefix):].rstrip('@')
                                repository = self.root / 'runtime/repositories/masked-dumps' / Path(*relative.split('/')[:2])
                                if (repository / 'db/format').read_text().splitlines()[0] != '7':
                                    raise MaskedSVNError(args, b"svn: E170013: Cannot open repository\nsvn: E160043: Expected FS format between '1' and '7'; found format '8'\n", 1)
                    translated = [str(a).replace(prefix, (self.root / 'runtime/repositories/masked-dumps').as_uri() + '/') for a in args]
                    return actual_svn(translated)
                with patch.object(SVNRepositories, '_command', staticmethod(svn_command)):
                    with archive.open('rb') as source:
                        state, lock = self.s.import_dump(source, 'masked.dump', 'Native demo', 'qa')
                    self.s.execute(state, lock)
                    env_id = state['environment_id']
                    env_dir = self.s.job_dir(env_id)
                    environment = self.s.detail(env_id)
                    self.assertEqual(environment['status'], 'ANALYZED', environment)
                    self.assertEqual(environment['summary']['files'], 3)
                    db = self.s.get_environment(env_id)['database']
                    def sql(query, database=db):
                        return run('psql', [*connection, '-X', '-qAt', '-d', database, '-c', query])
                    def action(name, **payload):
                        job, lock = self.s.begin(name, {'environment_id': env_id, **payload}, 'qa')
                        self.s.execute(job, lock)
                        return self.s.get_job(job['run_id'])
                    # A valid historical tag is retained; the verified WAR query uses user_tag.
                    sql("INSERT INTO tree SELECT project_id,branch_uuid,'tag-tree',domain_uuid,product_uuid,file_uuid,repository_uuid,tree_path,'tag-1' FROM tree WHERE tree_uuid='tree1'; INSERT INTO user_tag VALUES('p1','b1','r1','viewer','tag-1')")
                    sql("INSERT INTO tag VALUES('p1','b1','r1','binding1','tag-1','KEEP_TAG_COMMIT',42)")
                    if repository_mode == 'github_to_svn':
                        blocked_source = action('plan', scopes=[unit.SCOPE])
                        self.assertIn('Unsupported repository type', '\n'.join(blocked_source['result']['plan']['issues']))
                        self.assertEqual(sql("SELECT repository FROM repository_setting WHERE project_id='p1'"), 'GitHub')
                    sql("INSERT INTO product VALUES('p1','b1','orphan','missing-file','orphan',NULL,NULL)")
                    blocked = action('plan', scopes=[unit.SCOPE])
                    self.assertTrue(any('orphan' in issue for issue in blocked['result']['plan']['issues']))
                    sql("DELETE FROM product WHERE product_uuid='orphan'")
                    planned = action('plan', scopes=[unit.SCOPE], repository_mode=repository_mode)
                    self.assertEqual(planned['status'], 'SUCCESS', planned)
                    self.assertEqual(planned['result']['plan']['issues'], [])
                    if repository_mode == 'github_to_svn':
                        failed_svn = action('prepare', plan_id=planned['run_id'], war_id='WAR-520-release')
                        self.assertEqual(failed_svn['status'], 'FAILED', failed_svn)
                        self.assertEqual(failed_svn['error']['code'], 'MASKED_SVN_CONNECTION_REFUSED')
                        self.assertEqual(failed_svn['step'], 'repository_endpoint')
                        self.assertEqual(failed_svn['error']['svn']['stage'], 'repository_endpoint')
                        self.assertEqual(failed_svn['error']['svn']['private_log'], 'svn.stderr.log')
                        self.assertNotIn('private-customer-path', json.dumps(failed_svn))
                        failed_dir = self.s.job_dir(failed_svn['run_id'])
                        self.assertIn('private-customer-path', (failed_dir / 'svn.stderr.log').read_text())
                        self.assertEqual(json.loads((failed_dir / 'svn-diagnostic.json').read_text())['category'], 'CONNECTION_REFUSED')
                        if os.name == 'posix':
                            self.assertEqual((failed_dir / 'svn.stderr.log').stat().st_mode & 0o777, 0o600)
                        self.assertEqual(sql("SELECT repository FROM repository_setting WHERE project_id='p1'"), 'GitHub')
                        incompatible = action('prepare', plan_id=planned['run_id'], war_id='WAR-520-release')
                        self.assertEqual(incompatible['error']['code'], 'MASKED_SVN_FORMAT_UNSUPPORTED')
                        host.config['masked_dumps']['svn_compatible_version'] = '1.9'
                        script = Path(__file__).parents[2] / 'deploy/contrack-environments/convert-masked-svn-19.py'
                        spec = importlib.util.spec_from_file_location('native_svn_conversion', script)
                        converter = importlib.util.module_from_spec(spec)
                        spec.loader.exec_module(converter)
                        converted = converter.convert_job(host.config, incompatible['run_id'])
                        self.assertEqual(converted[0]['status'], 'CONVERTED_TO_FORMAT_7')
                        self.assertEqual(sql("SELECT repository FROM repository_setting WHERE project_id='p1'"), 'GitHub')
                    prepared = action('prepare', plan_id=planned['run_id'], war_id='WAR-520-release')
                    self.assertEqual(prepared['status'], 'SUCCESS', prepared)
                    self.assertEqual(self.s.detail(env_id)['status'], 'READY')
                    self.assertEqual(sql("SELECT count(*) FROM file WHERE project_id='p1' AND created_at IS NULL"), '0')
                    self.assertEqual(sql("SELECT count(*) FROM file WHERE project_id='p2' AND created_at IS NULL"), '1')
                    self.assertEqual(sql("SELECT created_at::date FROM file WHERE file_uuid='f2'"), '2019-01-01')
                    self.assertEqual(sql("SELECT created_at::date FROM file WHERE file_uuid='f1'"), '2020-01-02')
                    self.assertEqual(sql("SELECT count(*) FROM product WHERE xml LIKE 'KEEP_XML_%' AND file_hash LIKE 'KEEP_HASH_%'"), '3')
                    self.assertEqual(sql("SELECT count(*) FROM tree WHERE tag_uuid='tag-1'"), '1')
                    self.assertEqual(sql("SELECT count(*) FROM user_tag WHERE tag_uuid='tag-1'"), '1')
                    self.assertEqual(sql("SELECT commit_hash || ':' || contrack_revision FROM tag WHERE tag_uuid='tag-1'"), 'KEEP_TAG_COMMIT:42')
                    self.assertEqual(sql("SELECT repository FROM repository_setting WHERE project_id='p1'"), 'Subversion')
                    if repository_mode == 'github_to_svn':
                        self.assertEqual(sql("SELECT branch_in_reporitory_path || ':' || is_branch_tag::text || ':' || is_direct_push_prohibition::text FROM branch_in_repository WHERE project_id='p1'"), 'tags/v1:false:true')
                        self.assertEqual(sql("SELECT count(*) FROM file WHERE project_id='p1' AND hash_commit IS NOT NULL"), '0')
                        self.assertEqual(sql("SELECT string_agg(product_uuid || ':' || file_uuid,',' ORDER BY product_uuid) FROM product"), 'product1:f1,product2:f1,product3:f2')
                        self.assertEqual(sql("SELECT repository FROM repository_setting WHERE project_id='p1'", database='synthetic_source'), 'GitHub')
                        self.assertEqual(sql("SELECT branch_in_reporitory_path || ':' || is_branch_tag::text FROM branch_in_repository WHERE project_id='p1'", database='synthetic_source'), 'refs/tags/v1:true')
                        self.assertEqual(sql("SELECT count(*) FROM file WHERE hash_commit='SOURCE_GIT_COMMIT'", database='synthetic_source'), '2')
                    sql('BEGIN; SET LOCAL ROLE contrack_demo; ALTER TABLE project ADD COLUMN client_smoke text; INSERT INTO demo_sequence_check(value) VALUES (\'app role insert\'); ROLLBACK')
                    self.assertEqual(sql('SELECT count(DISTINCT revision) FROM file WHERE project_id=\'p1\''), '1')
                    self.assertEqual(sql("SELECT base_revision FROM branch_in_repository WHERE project_id='p1'"), '1')
                    self.assertTrue(sql("SELECT repository_uri FROM repository_setting WHERE project_id='p2'").startswith('https://unprepared.invalid/'))
                    self.assertEqual(sql("SELECT count(*) FROM file WHERE created_at IS NULL", database='synthetic_source'), '2')
                    source_uri = 'https://github.example.invalid/customer/repo' if repository_mode == 'github_to_svn' else 'svn://customer.invalid/repo'
                    self.assertEqual(sql("SELECT repository_uri FROM repository_setting WHERE project_id='p1'", database='synthetic_source'), source_uri)
                    original_jdbc = host.jdbc.read_bytes()
                    original_war = host.target.read_bytes()
                    # Drift is detected before touching Tomcat.
                    sql("UPDATE file SET revision=999 WHERE file_uuid='f2'")
                    events = len(host.events)
                    drift = action('activate')
                    self.assertEqual(drift['error']['code'], 'MASKED_DATABASE_CHANGED')
                    self.assertEqual(len(host.events), events)
                    sql("UPDATE file SET revision=1 WHERE file_uuid='f2'")
                    host.fail_health = True
                    failed = action('activate')
                    self.assertEqual(failed['status'], 'FAILED', failed)
                    self.assertEqual(host.jdbc.read_bytes(), original_jdbc)
                    self.assertEqual(host.target.read_bytes(), original_war)
                    self.assertTrue((host.exploded / 'original.txt').exists())
                    self.assertEqual(self.s.detail(env_id)['status'], 'READY')
                    # Health executes on a copied host with the isolated PG identity.
                    host.fail_health = False
                    activated = action('activate')
                    self.assertEqual(activated['status'], 'SUCCESS', activated)
                    self.assertEqual(RuntimeStateService(self.settings).get_current_environment()['status'], 'RUNNING')
                    self.assertIn(unit.PRIVATE_HOST + ':5432/' + db, host.jdbc.read_text())
                    self.assertNotIn('SECRET', host.jdbc.read_text())
                    self.assertTrue(self.s.detail(env_id)['is_active'])
                    rolled = action('rollback')
                    self.assertEqual(rolled['status'], 'SUCCESS', rolled)
                    self.assertEqual(host.jdbc.read_bytes(), original_jdbc)
                    self.assertEqual(host.target.read_bytes(), original_war)
                    self.assertTrue((host.exploded / 'original.txt').exists())
                    self.assertFalse(self.s.detail(env_id)['is_active'])
                    self.assertEqual(len(self.s.overview()['items']), 1)
                    self.assertTrue(any('--internal' in args for args in docker_calls))
                    self.assertFalse(any('existing-pg' in args for args in docker_calls))
                    # Reproduce a masking export with broken FK values, using actual pg_restore.
                    sql('ALTER TABLE file ADD CONSTRAINT fk_file_branch FOREIGN KEY(project_id,branch_uuid) REFERENCES branch(project_id,branch_uuid)', database='synthetic_source')
                    sql("ALTER TABLE file DISABLE TRIGGER ALL; INSERT INTO file(project_id,branch_uuid,file_uuid,repository_uuid,repository_path) VALUES ('p1','MASKED_PRIVATE_BRANCH','bad-file','r1','bad.txt'); ALTER TABLE file ENABLE TRIGGER ALL", database='synthetic_source')
                    bad_archive = directory / 'invalid-masking.dump'
                    run('pg_dump', [*connection, '-Fc', '-f', str(bad_archive), 'synthetic_source'])
                    run('createdb', [*connection, '--template=template0', 'ct_md_failed_restore'])
                    bad_dir = directory / 'failed-job'
                    bad_dir.mkdir()
                    bad_db = MaskedDatabase(host, bad_dir, {'id': env_id, 'database': 'ct_md_failed_restore'})
                    with self.assertRaises(MaskedRestoreError) as caught:
                        bad_db.restore_archive(bad_archive)
                    self.assertEqual(caught.exception.code, 'MASKED_RESTORE_FOREIGN_KEY_INVALID')
                    self.assertEqual(caught.exception.restore_diagnostic['table'], 'file')
                    self.assertEqual(caught.exception.restore_diagnostic['constraint'], 'fk_file_branch')
                    self.assertNotIn('MASKED_PRIVATE_BRANCH', json.dumps(caught.exception.restore_diagnostic))
                    self.assertIn('MASKED_PRIVATE_BRANCH', (bad_dir / 'restore.stderr.log').read_text())
                    self.assertEqual(sql("SELECT to_regclass('public.file') IS NULL", database='ct_md_failed_restore'), 't')
            finally:
                run('pg_ctl', ['-D', str(data), '-m', 'immediate', '-w', 'stop'])
