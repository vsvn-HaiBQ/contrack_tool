"""Masked-dump boundaries, physical mappings and actual SVN fixtures (synthetic data only)."""
import copy
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET
import zipfile
import errno
import sys
import importlib.util

from fastapi import FastAPI
from fastapi.testclient import TestClient

from test_contrack_environments import EnvironmentTestCase
from test_contrack_version_switch import LocalBridge
from app.modules.contrack_environments.config import EnvironmentError
from app.modules.contrack_environments.host_runner import HostRunner, RunnerError, save_json, sha256
from app.modules.contrack_environments.masked_database import MaskedDatabase, MaskedRestoreError, archive_versions, restore_failure
from app.modules.contrack_environments.masked_fixtures import SUPPORTED, document, relative_path
from app.modules.contrack_environments.masked_repository import MaskedSVNError, SVNRepositories, make_repository_plan
from app.modules.contrack_environments.masked_runner import MASKED_PROTOCOL, MaskedRunner, demo_jdbc, failure_details, masked_fingerprint
from app.modules.contrack_environments.masked_service import MaskedDumpService
from app.modules.contrack_environments.state import EnvironmentLock, RuntimeStateService, read_yaml, write_yaml
from app.modules.contrack_environments.version_switch import SwitchVersionRequest, VersionSwitchService

ENV_ID = '20261224T010101-aaaaaaaaaaaa'
SCOPE = {'project_id': 'p1', 'branch_uuid': 'b1'}
PRIVATE_HOST = '172.29.0.2'


def bridge_inspection(environment_id):
    network = 'ct-md-' + environment_id.lower() + '-net'
    network_id = 'network-' + environment_id.lower()
    return ({network: {'IPAddress': PRIVATE_HOST, 'NetworkID': network_id}},
            {'Id': network_id, 'Driver': 'bridge', 'Internal': True, 'Options': None,
             'Labels': {'contrack.masked.environment': environment_id},
             'IPAM': {'Config': [{'Subnet': '172.29.0.0/16'}]}})


class SVNDiagnosticTests(unittest.TestCase):
    def test_svn_errors_expose_fixed_diagnostics_without_credentials_or_paths(self):
        for message, category in (
            ('Connection refused', 'CONNECTION_REFUSED'),
            ('Name or service not known', 'NAME_RESOLUTION_FAILED'),
            ('Connection timed out', 'CONNECTION_TIMEOUT'),
            ('Authorization failed', 'AUTHENTICATION_FAILED'),
            ('Permission denied', 'PERMISSION_DENIED'),
            ('No space left on device', 'STORAGE_FULL'),
            ('Unable to open repository', 'REPOSITORY_UNAVAILABLE'),
            ('File not found: revision 1', 'PATH_NOT_FOUND'),
            ('Unknown failure', 'OPERATION_FAILED'),
        ):
            with self.subTest(category=category):
                stderr = ('svn: E170013: ' + message + " 'svn://user:secret-password@demo/private-customer-path'\n").encode()
                error = MaskedSVNError(['svn', 'info', 'svn://demo/private-customer-path'], stderr, 1)
                code, diagnostic = failure_details(error)
                self.assertEqual(code, 'MASKED_SVN_' + category)
                self.assertEqual(diagnostic['svn']['category'], category)
                self.assertEqual(diagnostic['svn']['svn_codes'], ['E170013'])
                self.assertEqual(diagnostic['svn']['access'], 'network')
                self.assertNotIn('secret-password', json.dumps(diagnostic))
                self.assertNotIn('private-customer-path', json.dumps(diagnostic))
                self.assertNotIn('secret-password', str(error))
                self.assertEqual(error.stderr, stderr)

    def test_local_import_failure_has_its_own_stage_and_keeps_exit_status(self):
        result = SimpleNamespace(returncode=1, stdout=b'', stderr=b'svn: E000013: Permission denied\n')
        with tempfile.TemporaryDirectory() as temporary:
            manager = SVNRepositories(Path(temporary), {'public_url': 'svn://demo'})
            with patch('app.modules.contrack_environments.masked_repository.subprocess.run', return_value=result) as run:
                with self.assertRaises(MaskedSVNError) as caught:
                    manager._run(['svn', 'import', 'private-path', 'file:///private-repo'], 'repository_import')
            self.assertEqual(run.call_args.kwargs['stderr'], subprocess.PIPE)
            diagnostic = caught.exception.svn_diagnostic
            self.assertEqual(diagnostic['stage'], 'repository_import')
            self.assertEqual(diagnostic['access'], 'local')
            self.assertEqual(diagnostic['exit_code'], 1)

    def test_svn_code_extraction_is_bounded_and_raw_error_is_private(self):
        stderr = b'svn: E170013: first\nsvn: E170013: duplicate\nsecret E000001: ignored\n' + b'x' * 100000
        error = MaskedSVNError(['svnlook', 'cat', 'private-repo'], stderr, 1)
        self.assertEqual(error.svn_diagnostic['svn_codes'], ['E170013'])
        self.assertLessEqual(len(error.stderr), 65536)

    def test_unsupported_fs_format_is_specific_even_with_generic_or_localized_wrapper(self):
        for stderr in (
            b"svn: E170013: Unable to open repository 'svn://demo/private-repo'\nsvn: E160043: Expected FS format between '1' and '7'; found format '8'\n",
            'svn: E170013: localized wrapper\nsvn: E160043: 非対応の形式 private-repo\n'.encode(),
        ):
            with self.subTest(stderr=stderr):
                error = MaskedSVNError(['svn', 'info', 'svn://demo/private-repo'], stderr, 1)
                code, details = failure_details(error)
                self.assertEqual(code, 'MASKED_SVN_FORMAT_UNSUPPORTED')
                self.assertEqual(details['svn']['category'], 'FORMAT_UNSUPPORTED')
                self.assertEqual(details['svn']['svn_codes'], ['E160043', 'E170013'])
                self.assertNotIn('private-repo', json.dumps(details))


class ArchiveDiagnosticTests(unittest.TestCase):
    def test_restore_errors_distinguish_copy_constraints_dependencies_and_corrupt_archives(self):
        cases = [
            ('pg_restore: error: could not execute query: ERROR:  extension "postgis" is not available\n', 'EXTENSION_MISSING'),
            ('pg_restore: error: could not execute query: ERROR:  role "customer_role" does not exist\n', 'ROLE_MISSING'),
            ('pg_restore: error: could not execute query: ERROR:  collation "Japanese_Japan.932" for encoding "UTF8" does not exist\n', 'COLLATION_MISSING'),
            ('pg_restore: error: could not execute query: ERROR:  insert or update on table "file" violates foreign key constraint "fk_file_branch"\n', 'FOREIGN_KEY_INVALID'),
            ('pg_restore: error: COPY failed for table "file": ERROR:  duplicate key value violates unique constraint "file_pkey"\n', 'DUPLICATE_KEY'),
            ('pg_restore: error: could not execute query: ERROR:  could not create unique index "file_pkey"\n', 'DUPLICATE_KEY'),
            ('pg_restore: error: COPY failed for table "file": ERROR:  null value in column "created_at" of relation "file" violates not-null constraint\n', 'NOT_NULL_INVALID'),
            ('pg_restore: error: COPY failed for table "file": ERROR:  invalid input syntax for type uuid: "secret-value"\n', 'VALUE_INVALID'),
            ('pg_restore: error: could not execute query: ERROR:  unrecognized configuration parameter "transaction_timeout"\n', 'VERSION_INCOMPATIBLE'),
            ('pg_restore: error: could not read from input file: end of file\n', 'ARCHIVE_DAMAGED'),
            ('pg_restore: error: could not execute query: server closed the connection unexpectedly\n', 'CONNECTION_LOST')]
        for stderr, category in cases:
            with self.subTest(category=category):
                code, diagnostic = restore_failure(stderr + 'DETAIL: secret-password\nCommand was: CREATE ROLE x PASSWORD \'secret-password\';\n')
                self.assertEqual(code, 'MASKED_RESTORE_' + category)
                self.assertEqual(diagnostic['category'], category)
                self.assertNotIn('secret-', json.dumps(diagnostic))
        code, diagnostic = restore_failure('pg_restore: error: COPY failed for table "file": ERROR:  null value in column "created_at" of relation "file" violates not-null constraint\n')
        self.assertEqual(diagnostic['table'], 'file')
        self.assertEqual(diagnostic['column'], 'created_at')

    def test_restore_diagnostic_ignores_sql_rows_detail_context_and_unrecognized_messages(self):
        code, details = restore_failure('pg_restore: error: unknown failure\nDETAIL: extension "secret" is not available\nCommand was: SELECT 1;\n')
        self.assertEqual(code, 'MASKED_DATABASE_RESTORE_FAILED')
        self.assertEqual(details, {'category': 'FAILED', 'private_log': 'restore.stderr.log'})
        code, details = restore_failure('pg_restore: error: COPY failed for table "file": ERROR:  invalid input syntax for type uuid: \'extension "secret" is not available\'\n')
        self.assertEqual(code, 'MASKED_RESTORE_VALUE_INVALID')
        self.assertNotIn('extension', details)
    def test_standalone_ssh_entrypoint_and_helpers_share_the_same_runner_error(self):
        helpers = Path(__file__).parents[1] / 'app/modules/contrack_environments'
        script = r'''
import json, runpy, sys
from pathlib import Path
helpers = Path(sys.argv[1])
sys.path.insert(0, str(helpers))
sys.argv = [str(helpers / 'host_runner.py'), '--config', str(helpers / 'missing-test-config.json'), 'check']
def finished(code):
    import host_runner, masked_database, masked_runner, sample_runner
    print(json.dumps({'shared': host_runner.RunnerError.__module__ == '__main__'
        and masked_database.RunnerError is host_runner.RunnerError
        and masked_runner.RunnerError is host_runner.RunnerError
        and sample_runner.RunnerError is host_runner.RunnerError}))
sys.exit = finished
runpy.run_path(str(helpers / 'host_runner.py'), run_name='__main__')
'''
        result = subprocess.run([sys.executable, '-c', script, str(helpers)], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(json.loads(result.stdout.splitlines()[-1])['shared'], result.stdout)

    def test_version_headers_support_lf_crlf_and_reject_blank_or_newer_versions(self):
        for newline in ('\n', '\r\n'):
            toc = newline.join(['; Dumped from database version: 16.3', '; Dumped by pg_dump version: 16.4', ';'])
            self.assertEqual(archive_versions(toc, 16), {'source_version': '16.3', 'dump_version': '16.4'})
        for header in ('', 'not-a-version'):
            with self.subTest(header=header), self.assertRaises(RunnerError) as caught:
                archive_versions('; Dumped from database version: ' + header + '\n; Dumped by pg_dump version: 16.3\n', 16)
            self.assertEqual(caught.exception.code, 'MASKED_ARCHIVE_HEADER_INVALID')
        for toc in ('; Dumped from database version: 17.1\n', '; Dumped by pg_dump version: 17.1\n'):
            with self.assertRaises(RunnerError) as caught:
                archive_versions(toc, 16)
            self.assertEqual(caught.exception.code, 'MASKED_POSTGRES_VERSION_UNSUPPORTED')

    def test_error_diagnostics_never_include_raw_arguments_or_exception_messages(self):
        secret = 'secret-sql-and-password'
        cases = [
            (subprocess.TimeoutExpired(['docker', secret], 300), 'MASKED_COMMAND_TIMEOUT'),
            (PermissionError(errno.EACCES, secret), 'MASKED_STORAGE_PERMISSION_DENIED'),
            (OSError(errno.ENOSPC, secret), 'MASKED_STORAGE_FULL'),
            (OSError(errno.EROFS, secret), 'MASKED_STORAGE_READ_ONLY'),
            (FileNotFoundError(errno.ENOENT, secret), 'MASKED_FILE_NOT_FOUND'),
            (UnicodeDecodeError('utf-8', b'\xff', 0, 1, secret), 'MASKED_OUTPUT_ENCODING_INVALID'),
            (ValueError(secret), 'MASKED_OPERATION_FAILED')]
        for exc, expected in cases:
            with self.subTest(code=expected):
                code, details = failure_details(exc)
                self.assertEqual(code, expected)
                self.assertNotIn(secret, json.dumps(details))
                self.assertEqual(details['exception_type'], type(exc).__name__)


def inventory():
    return {'projects': [{'project_id': 'p1', 'project_name': 'Demo'}], 'scopes': [SCOPE, {'project_id': 'p1', 'branch_uuid': 'b2'}],
        'repositories': [{'project_id': 'p1', 'repository_uuid': 'r1', 'repository': 'Subversion', 'repo_name': 'Demo repo'},
                         {'project_id': 'p1', 'repository_uuid': 'r2', 'repository': 'Git', 'repo_name': 'Not selected'}],
        'bindings': [{**SCOPE, 'repository_uuid': 'r1', 'branch_in_reporitory_path': 'branches/demo'}],
        'files': [{**SCOPE, 'file_uuid': 'f1', 'repository_uuid': 'r1', 'repository_path': 'docs/要件 @ demo.xlsx', 'created_at_valid': False}]}


class RepositoryPlanTests(unittest.TestCase):
    def plan(self, data=None):
        return make_repository_plan(data or inventory(), [SCOPE], 'svn://demo.internal:3690', ENV_ID)

    def test_paths_mapping_counts_and_deterministic_content(self):
        data = inventory()
        plan = self.plan(data)
        self.assertEqual(plan['issues'], [])
        self.assertEqual(plan['summary']['physical_files'], 1)
        self.assertEqual(plan['summary']['timestamp_repairs'], 1)
        self.assertEqual(plan['nodes'][0]['path'], 'branches/demo/docs/要件 @ demo.xlsx')
        self.assertEqual(plan['nodes'][0]['references'], [{**SCOPE, 'file_uuid': 'f1', 'repository_uuid': 'r1'}])
        self.assertEqual(plan['signature'], self.plan(data)['signature'])
        self.assertEqual(data, inventory(), 'Planning must not mutate input.')
        self.assertEqual(len(plan['repositories']), 2, 'Keep unselected/empty repository inventory.')
        self.assertFalse(plan['repositories'][1]['selected'])

    def test_duplicate_physical_path_is_not_silently_deduplicated_by_file_uuid(self):
        data = inventory()
        data['files'].append({**data['files'][0], 'file_uuid': 'another-file'})
        self.assertIn('Conflicting physical file mapping', '\n'.join(self.plan(data)['issues']))

    def test_ambiguous_binding_is_blocked_without_removing_rows(self):
        data = inventory()
        data['bindings'].append({**data['bindings'][0], 'branch_in_reporitory_path': 'tags/release'})
        self.assertIn('Ambiguous branch_in_repository', '\n'.join(self.plan(data)['issues']))
        self.assertEqual(len(data['bindings']), 2)

    def test_unsupported_repository_type_and_document_are_explicit(self):
        data = inventory()
        data['repositories'][0]['repository'] = 'Git'
        data['files'][0]['repository_path'] = 'file.pptx'
        messages = '\n'.join(self.plan(data)['issues'])
        self.assertIn('Unsupported repository type', messages)
        self.assertIn('No valid demo document template', messages)

    def test_github_conversion_is_explicit_and_retains_business_identities(self):
        data = inventory()
        data['repositories'][0]['repository'] = 'GitHub'
        data['bindings'][0].update(branch_in_reporitory_path='refs/heads/feature/demo', is_branch_tag=False)
        original = json.loads(json.dumps(data))
        self.assertIn('Unsupported repository type', '\n'.join(self.plan(data)['issues']))
        converted = make_repository_plan(data, [SCOPE], 'svn://demo.internal:3690', ENV_ID, repository_mode='github_to_svn')
        self.assertEqual(converted['issues'], [])
        repo = converted['repositories'][0]
        self.assertEqual((repo['source_type'], repo['target_type'], repo['converted']), ('GitHub', 'Subversion', True))
        self.assertEqual(converted['bindings'][0]['path'], 'branches/feature/demo')
        self.assertEqual(converted['bindings'][0]['source_path'], 'refs/heads/feature/demo')
        self.assertEqual(converted['nodes'][0]['references'], self.plan(data)['nodes'][0]['references'])
        self.assertEqual(converted['summary']['converted_repositories'], 1)
        self.assertNotEqual(converted['signature'], self.plan(data)['signature'])
        self.assertEqual(data, original, 'Planning must not alter source metadata or IDs.')
        self.assertIn('fresh client working copy', '\n'.join(converted['warnings']))
        data['repositories'][0]['repository'] = 'GitLab'
        blocked = make_repository_plan(data, [SCOPE], 'svn://demo.internal:3690', ENV_ID, repository_mode='github_to_svn')
        self.assertIn('Unsupported repository type', '\n'.join(blocked['issues']))

    def test_github_refs_tags_and_unsafe_paths(self):
        for ref, tag, expected in [('main', False, 'branches/main'), ('refs/tags/v1', False, 'tags/v1'),
                                   ('v1', True, 'tags/v1'), ('refs/heads/refs/tags/v1', False, 'branches/refs/tags/v1')]:
            with self.subTest(ref=ref):
                data = inventory()
                data['repositories'][0]['repository'] = 'GitHub'
                data['bindings'][0].update(branch_in_reporitory_path=ref, is_branch_tag=tag)
                plan = make_repository_plan(data, [SCOPE], 'svn://demo.internal:3690', ENV_ID, repository_mode='github_to_svn')
                self.assertEqual(plan['issues'], [])
                self.assertEqual(plan['bindings'][0]['path'], expected)
        for ref in ('', '../main', 'refs/heads/../main', '/main', 'refs/heads/'):
            with self.subTest(ref=ref):
                data = inventory()
                data['repositories'][0]['repository'] = 'GitHub'
                data['bindings'][0]['branch_in_reporitory_path'] = ref
                plan = make_repository_plan(data, [SCOPE], 'svn://demo.internal:3690', ENV_ID, repository_mode='github_to_svn')
                self.assertIn('Invalid branch path', '\n'.join(plan['issues']))
        with self.assertRaises(RunnerError) as caught:
            make_repository_plan(inventory(), [SCOPE], 'svn://demo.internal:3690', ENV_ID, repository_mode='automatic')
        self.assertEqual(caught.exception.code, 'MASKED_REPOSITORY_MODE_INVALID')

    def test_path_traversal_windows_names_and_case_conflicts(self):
        for path in ('../x.xlsx', '/x.xlsx', 'C:/x.xlsx', 'a//b.xlsx', 'NUL.xlsx', 'a./x.xlsx', '.svn/x.xlsx', 'x\x00.xlsx'):
            with self.subTest(path=path), self.assertRaises(ValueError):
                relative_path(path)
        data = inventory()
        data['files'][0]['repository_path'] = 'Readme.txt'
        data['files'].append({**data['files'][0], 'file_uuid': 'f2', 'repository_path': 'README.txt'})
        self.assertIn('Conflicting physical', '\n'.join(self.plan(data)['issues']))

    def test_file_directory_collision_is_blocked(self):
        data = inventory()
        data['files'][0]['repository_path'] = 'folder.txt'
        data['files'].append({**data['files'][0], 'file_uuid': 'f2', 'repository_path': 'folder.txt/child.txt'})
        self.assertIn('also required as a directory', '\n'.join(self.plan(data)['issues']))

    def test_directory_case_conflict_is_blocked_even_with_distinct_filenames(self):
        data = inventory()
        data['files'][0]['repository_path'] = 'Docs/a.txt'
        data['files'].append({**data['files'][0], 'file_uuid': 'f2', 'repository_path': 'docs/b.txt'})
        self.assertIn('directory case/Unicode', '\n'.join(self.plan(data)['issues']))

    def test_scope_and_public_url_boundaries(self):
        for url in ('svn://127.0.0.1', 'svn://user:secret@host', 'https://host', 'svn://host/../original'):
            with self.subTest(url=url), self.assertRaises(RunnerError):
                make_repository_plan(inventory(), [SCOPE], url, ENV_ID)
        with self.assertRaises(RunnerError):
            make_repository_plan(inventory(), [{'project_id': 'other', 'branch_uuid': 'b1'}], 'svn://demo', ENV_ID)

    def test_documents_are_deterministic_real_containers_and_xml(self):
        for suffix in SUPPORTED:
            with self.subTest(suffix=suffix):
                result = document('demo' + suffix, ['Product A', 'Product B'])
                self.assertEqual(result, document('demo' + suffix, ['Product A', 'Product B']))
                if suffix in ('.docx', '.xlsx'):
                    with zipfile.ZipFile(io.BytesIO(result)) as archive:
                        self.assertIsNone(archive.testzip())
                        for name in archive.namelist():
                            ET.fromstring(archive.read(name))
                elif suffix == '.pdf':
                    self.assertTrue(result.startswith(b'%PDF-'))
                    offset = int(result.split(b'startxref\n')[1].splitlines()[0])
                    self.assertTrue(result[offset:].startswith(b'xref\n'))
                elif suffix == '.json':
                    self.assertTrue(json.loads(result)['synthetic'])
                elif suffix == '.xml':
                    ET.fromstring(result)


class MaskedHost(HostRunner):
    def __init__(self, config):
        super().__init__(config)
        self.active = True
        self.events = []
        self.fail_health = False

    def running(self): return self.active
    def port_open(self): return self.active

    def sql(self, database, query):
        if query == 'SELECT 1':
            return '1'
        raise AssertionError('Existing PostgreSQL must not receive masked DB queries: ' + query)

    def check(self):
        value = super().check()
        value['masked_dumps'] = {'enabled': True, 'protocol': MASKED_PROTOCOL,
            'fingerprint': masked_fingerprint(Path(__file__).parents[1] / 'app/modules/contrack_environments')}
        return value

    def command(self, argv, **kwargs):
        if argv == self.config['start_command']:
            self.active = True
            self.events.append('start')
        elif argv == self.config['stop_command']:
            self.active = False
            self.events.append('stop')
        else:
            raise AssertionError(argv)

    def health(self, database=None):
        self.events.append(('health', database))
        if database and self.fail_health:
            raise RunnerError('APPLICATION_HEALTH_FAILED')


class MaskedServiceCase(EnvironmentTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory
        workspace_tmp = Path(__file__).parents[2] / '.tmp'
        workspace_tmp.mkdir(exist_ok=True)
        with patch.object(tempfile, 'TemporaryDirectory', lambda *a, **kw: temporary(*a, dir=workspace_tmp, **kw)):
            super().setUp()
        self.settings = self.settings.model_copy(update={'operation_mode': 'switch_version'})
        server = self.settings.path('server')
        for folder in ('bin', 'conf', 'webapps/app'):
            (server / folder).mkdir(parents=True, exist_ok=True)
        (server / 'conf/server.xml').write_text('<Server/>')
        (server / 'webapps/app.war').write_bytes(b'previous WAR')
        (server / 'webapps/app/original.txt').write_text('previous exploded')
        (server / 'conf/application.properties').write_text('hibernate.connection.url=jdbc:postgresql://original/customer\nhibernate.connection.username=original\nhibernate.connection.password=SECRET\n')
        folder = self.root / 'catalog/wars/5.2.0/release'
        manifest = read_yaml(folder / 'manifest.yaml')
        manifest['artifact']['file'] = 'app.war'
        write_yaml(folder / 'manifest.yaml', manifest)
        (folder / 'app.war').write_bytes(b'new WAR')
        self.config = {'root': str(self.root), 'postgres': {'container': 'existing-pg', 'user': 'postgres'},
            'jdbc': {'file': 'runtime/server/conf/application.properties', 'format': 'properties', 'property': 'hibernate.connection.url'},
            'start_command': ['start-demo'], 'stop_command': ['stop-demo'], 'stop_timeout': 0,
            'health_url': 'http://localhost:8080/app/', 'masked_dumps': {'enabled': True,
                'public_url': 'svn://demo.internal:3690', 'tree_files_query_mode': 'user_tag'}}
        self.host = MaskedHost(self.config)
        self.s = MaskedDumpService(self.settings, LocalBridge(self.host))

    def add_environment(self, name='Demo', status='ANALYZED', environment_id=ENV_ID):
        folder = self.s.job_dir(environment_id)
        folder.mkdir(parents=True, exist_ok=True)
        value = {'id': environment_id, 'name': name, 'filename': 'customer.dump', 'bytes': 20, 'status': status,
            'database': 'ct_md_' + environment_id.lower().replace('-', '_'), 'created_at': '2026-12-24T01:01:01Z'}
        save_json(folder / 'environment.json', value)
        return folder, value

    def activate_masked(self):
        folder, value = self.add_environment(status='READY')
        war = 'catalog/wars/5.2.0/release/app.war'
        value.update(schema_version='5.2.0', postgres={'port': 5432, 'host': PRIVATE_HOST},
                     war={'id': 'WAR-520-release', 'schema': '5.2.0', 'file': war, 'sha256': sha256(self.root / war)})
        save_json(folder / 'environment.json', value)
        save_json(folder / 'built-plan.json', {})
        save_json(folder / 'credentials.json', {'application_password': 'masked-fixture'})
        with patch.object(MaskedRunner, 'validate', return_value={}):
            job, lock = self.s.begin('activate', {'environment_id': ENV_ID}, 'qa')
            self.s.execute(job, lock)
        self.assertEqual(self.s.get_job(job['run_id'])['status'], 'SUCCESS')

    def collection_switch(self):
        service = VersionSwitchService(self.settings, self.s.runner)
        payload = SwitchVersionRequest(war_id='WAR-520-release', database_profile_id='DB-520')
        return service, payload

    def run_collection(self, *, omit_source_mode=False):
        service, payload = self.collection_switch()
        state, lock = service.begin(payload, 'qa')
        if omit_source_mode:
            path = service.history.directory(state['run_id']) / 'host-request.json'
            request = read_yaml(path)
            request['recipe'].pop('source_mode')
            save_json(path, request)
        command = self.host.command
        def simulate_postgres(argv, **kwargs):
            if argv[:3] == ['docker', 'exec', '-i']:
                self.assertEqual(argv[3], 'existing-pg')
                self.host.events.append(argv[4])
                return None
            return command(argv, **kwargs)
        with patch.object(self.host, 'command', side_effect=simulate_postgres):
            service.execute(state, lock)
        return service.history.get(state['run_id'])

    def set_collection_profile(self):
        path = self.root / 'collection-jdbc.json'
        save_json(path, {'url': 'jdbc:postgresql://baseline.internal:5439/original?sslmode=require',
                         'username': 'collection_app', 'password': 'collection-fixture'})
        self.config['collection_jdbc_profile_file'] = str(path)
        return path

    def test_collection_switch_after_masked_activation_uses_separate_jdbc_profile(self):
        self.assertEqual(self.run_collection()['status'], 'READY')
        self.activate_masked()
        masked_jdbc = self.host.jdbc.read_bytes()
        with self.host.jdbc.open('ab') as jdbc:
            jdbc.write(b'other.setting=KEEP\n')
        self.set_collection_profile()
        run = self.run_collection()
        self.assertEqual(run['status'], 'READY', run['log'])
        self.assertEqual(run['steps']['database_restore'], 'SUCCESS')
        self.assertEqual(self.s.runtime.get_current_environment()['database'], run['working_database'])
        updated = self.host.jdbc.read_text()
        self.assertIn(f'baseline.internal:5439/{run["working_database"]}?sslmode=require', updated)
        self.assertIn('hibernate.connection.username=collection_app', updated)
        self.assertIn('hibernate.connection.password=collection-fixture', updated)
        self.assertIn('other.setting=KEEP', updated)
        self.assertNotIn(PRIVATE_HOST, updated)
        self.assertNotIn('collection-fixture', json.dumps(run))
        backup = VersionSwitchService(self.settings).history.directory(run['run_id']) / 'backup/jdbc.original'
        self.assertEqual(backup.read_bytes(), masked_jdbc + b'other.setting=KEEP\n')

    def test_missing_or_invalid_collection_profile_cannot_touch_masked_environment(self):
        self.activate_masked()
        masked_jdbc = self.host.jdbc.read_bytes()
        self.host.events.clear()
        missing = self.run_collection(omit_source_mode=True)
        self.assertEqual(missing['error']['code'], 'COLLECTION_JDBC_PROFILE_REQUIRED')
        path = self.set_collection_profile()
        save_json(path, {'url': 'not-jdbc', 'username': 'collection_app', 'password': 'collection-fixture'})
        invalid = self.run_collection()
        self.assertEqual(invalid['error']['code'], 'COLLECTION_JDBC_PROFILE_INVALID')
        self.assertEqual(self.host.events, [])
        self.assertEqual(self.host.jdbc.read_bytes(), masked_jdbc)
        self.assertEqual(self.s.runtime.get_current_environment()['operation_mode'], 'masked_dump')
        service, payload = self.collection_switch()
        old_check = self.host.check()
        del old_check['collection_jdbc_profile_supported']
        with patch.object(self.host, 'check', return_value=old_check), self.assertRaises(EnvironmentError) as caught:
            service.validate(payload)
        self.assertEqual(caught.exception.code, 'COLLECTION_JDBC_HOST_UPDATE_REQUIRED')

    def test_failed_collection_health_restores_masked_jdbc_and_runtime(self):
        self.activate_masked()
        self.set_collection_profile()
        masked_jdbc = self.host.jdbc.read_bytes()
        current = self.s.runtime.get_current_environment()
        self.host.fail_health = True
        run = self.run_collection()
        self.assertEqual((run['failed_step'], run['rollback_status']), ('health_check', 'SUCCESS'))
        self.assertEqual(self.host.jdbc.read_bytes(), masked_jdbc)
        self.assertEqual(self.s.runtime.get_current_environment(), current)

    def test_failed_manual_masked_rollback_marks_shared_runtime_unknown(self):
        previous = self.run_collection()
        self.assertEqual(previous['status'], 'READY')
        self.activate_masked()
        with patch.object(self.host, 'health', side_effect=RunnerError('APPLICATION_HEALTH_FAILED')):
            job, lock = self.s.begin('rollback', {'environment_id': ENV_ID}, 'qa')
            self.s.execute(job, lock)
        self.assertEqual(self.s.get_job(job['run_id'])['status'], 'FAILED')
        self.assertEqual(self.s.get_environment(ENV_ID)['status'], 'UNCERTAIN')
        current = self.s.runtime.get_current_environment()
        self.assertEqual((current['status'], current['attempt_run_id']), ('UNKNOWN', job['run_id']))
        service, payload = self.collection_switch()
        with self.assertRaises(EnvironmentError) as caught:
            service.begin(payload, 'qa')
        self.assertEqual(caught.exception.code, 'PREVIOUS_SWITCH_UNCERTAIN')

    def test_manual_masked_rollback_restores_collection_runtime_and_jdbc(self):
        previous = self.run_collection()
        self.assertEqual(previous['status'], 'READY')
        collection_jdbc = self.host.jdbc.read_bytes()
        self.activate_masked()
        job, lock = self.s.begin('rollback', {'environment_id': ENV_ID}, 'qa')
        self.s.execute(job, lock)
        self.assertEqual(self.s.get_job(job['run_id'])['status'], 'SUCCESS')
        self.assertEqual(self.s.get_environment(ENV_ID)['status'], 'READY')
        current = self.s.runtime.get_current_environment()
        self.assertEqual((current['status'], current['run_id']), ('RUNNING', previous['run_id']))
        self.assertEqual(self.host.jdbc.read_bytes(), collection_jdbc)

    def test_upload_is_streamed_header_checked_limited_and_not_using_input_path(self):
        with self.assertRaises(EnvironmentError):
            self.s.import_dump(io.BytesIO(b'not postgres'), 'input.dump', 'Demo', 'qa')
        self.assertFalse(EnvironmentLock.busy(self.settings.path('lock')))
        self.s.settings = self.settings.model_copy(update={'masked_dump_max_bytes': 1024})
        with self.assertRaises(EnvironmentError) as caught:
            self.s.import_dump(io.BytesIO(b'PGDMP' + b'x' * 2000), 'input.dump', 'Demo', 'qa')
        self.assertEqual(caught.exception.status_code, 413)
        self.s.settings = self.settings
        state, lock = self.s.import_dump(io.BytesIO(b'PGDMP' + b'x' * 100), '../../customer.dump', 'Demo', 'qa')
        try:
            value = self.s.get_environment(state['environment_id'])
            self.assertEqual(value['filename'], 'customer.dump')
            self.assertEqual(value['bytes'], 105)
            self.assertTrue(EnvironmentLock.busy(self.settings.path('lock')))
            with self.assertRaises(EnvironmentError):
                self.s.import_dump(io.BytesIO(b'PGDMP'), 'other.dump', 'Other', 'qa')
        finally:
            lock.release()
        self.assertEqual(self.s.get_job(state['run_id'])['status'], 'INTERRUPTED')
        restored = MaskedDumpService(self.settings, self.s.runner).detail(state['environment_id'])
        self.assertEqual(restored['job']['run_id'], state['run_id'])
        self.assertEqual(restored['job']['status'], 'INTERRUPTED', 'A reload must retain a job that never reached the host.')

    def test_overview_retains_history_when_disabled_and_limits_to_five(self):
        for index in range(7):
            self.add_environment(environment_id=f'20261224T01010{index}-aaaaaaaaaaaa')
        self.s.settings = self.settings.model_copy(update={'enabled': False})
        result = self.s.overview()
        self.assertFalse(result['enabled'])
        self.assertEqual(result['total'], 7)
        self.assertEqual(len(result['items']), 5)
        self.assertEqual(len(self.s.overview(5)['items']), 2)

    def test_catalog_failure_does_not_hide_saved_environments(self):
        self.add_environment()
        (self.root / 'catalog/wars/5.2.0/release/manifest.yaml').write_text('invalid: [yaml')
        result = self.s.overview()
        self.assertEqual(result['total'], 1)
        self.assertEqual(result['items'][0]['id'], ENV_ID)
        self.assertTrue(result['catalog_error'])

    def test_server_requires_valid_plan_and_matching_war_schema(self):
        folder, value = self.add_environment(status='PLANNED')
        value.update(plan_job_id=ENV_ID, schema_version='5.2.0')
        save_json(folder / 'environment.json', value)
        save_json(folder / 'plan.json', {'issues': []})
        with self.assertRaises(EnvironmentError) as caught:
            self.s.begin('prepare', {'environment_id': ENV_ID, 'plan_id': ENV_ID, 'war_id': 'WAR-510-release'}, 'qa')
        self.assertEqual(caught.exception.code, 'SCHEMA_MISMATCH')
        value['status'] = 'ANALYZED'
        save_json(folder / 'environment.json', value)
        with self.assertRaises(EnvironmentError):
            self.s.begin('activate', {'environment_id': ENV_ID}, 'qa')

    def test_jdbc_replacement_is_atomic_as_text_and_preserves_unrelated_properties(self):
        original = self.host.jdbc.read_text() + 'other.password=KEEP\n'
        result = demo_jdbc(original, self.config['jdbc'], 54321, 'ct_md_demo', 'new-secret')
        self.assertIn('127.0.0.1:54321/ct_md_demo', result)
        self.assertIn('hibernate.connection.username=contrack_demo', result)
        self.assertIn('hibernate.connection.password=new-secret', result)
        self.assertIn('other.password=KEEP', result)
        self.assertNotIn('original/customer', result)
        with self.assertRaises(RunnerError):
            demo_jdbc('hibernate.connection.url=jdbc:postgresql://old/db\n', self.config['jdbc'], 1, 'db', 'secret')
        xml = """<Context><!--keep--><Resource name="jdbc/ConTrack" description='keep username="u"' url="old" username="u" password="p"/><Resource name="other" url="KEEP"/></Context>"""
        changed = demo_jdbc(xml, {'format': 'xml_resource', 'resource_name': 'jdbc/ConTrack'}, 54321, 'ct_md_demo', 'new&"secret')
        self.assertIn('<!--keep-->', changed)
        selected, other = ET.fromstring(changed).findall('Resource')
        self.assertIn('127.0.0.1:54321/ct_md_demo', selected.attrib['url'])
        self.assertEqual(selected.attrib['username'], 'contrack_demo')
        self.assertEqual(selected.attrib['password'], 'new&"secret')
        self.assertEqual(selected.attrib['description'], 'keep username="u"')
        self.assertEqual(other.attrib['url'], 'KEEP')
        private = demo_jdbc(original, self.config['jdbc'], 5432, 'ct_md_demo', 'new-secret', host=PRIVATE_HOST)
        self.assertIn(PRIVATE_HOST + ':5432/ct_md_demo', private)
        with self.assertRaises(RunnerError):
            demo_jdbc(original, self.config['jdbc'], 5432, 'ct_md_demo', 'new-secret', host='host/other?password=secret')

    def test_runtime_state_accepts_only_a_committed_masked_activation(self):
        directory, value = self.add_environment()
        current = {'status': 'RUNNING', 'operation_mode': 'masked_dump', 'run_id': ENV_ID,
                   'masked_environment_id': ENV_ID, 'database': value['database']}
        self.settings.path('current').mkdir(parents=True)
        save_json(self.settings.path('current') / 'version.yaml', current)
        save_json(directory / 'state.yaml', {'status': 'RUNNING', 'action': 'activate', 'environment_id': ENV_ID,
            'working_database': value['database']})
        self.assertEqual(RuntimeStateService(self.settings).get_current_environment()['status'], 'UNKNOWN')
        state = read_yaml(directory / 'state.yaml')
        save_json(directory / 'state.yaml', {**state, 'status': 'SUCCESS'})
        self.assertEqual(RuntimeStateService(self.settings).get_current_environment()['status'], 'RUNNING')
        save_json(directory / 'state.yaml', {**state, 'status': 'SUCCESS', 'action': 'prepare'})
        self.assertEqual(RuntimeStateService(self.settings).get_current_environment()['status'], 'UNKNOWN')

    def test_api_permissions_schema_and_path_boundaries(self):
        from app.modules.contrack_environments.router import router
        from app.modules.contrack_environments.masked_api import service
        app = FastAPI()
        app.include_router(router, prefix='/api')
        app.dependency_overrides[service] = lambda: self.s
        client = TestClient(app)
        base = '/api/contrack-environments/masked-dumps'
        for method, url, kwargs in [('get', base, {}), ('post', base + '/import', {'data': {'name': 'Demo'}, 'files': {'file': ('input.dump', b'PGDMP')}}),
                                    ('post', base + '/activate', {'json': {'environment_id': ENV_ID}})]:
            self.assertEqual(getattr(client, method)(url, **kwargs).status_code, 401)
        for route in router.routes:
            for dependency in route.dependant.dependencies:
                if dependency.call is not service:
                    app.dependency_overrides[dependency.call] = lambda: SimpleNamespace(username='qa')
        self.assertEqual(client.post(base + '/plan', json={'environment_id': ENV_ID, 'scopes': [SCOPE], 'sql': 'DROP DATABASE postgres'}).status_code, 422)
        self.assertEqual(client.post(base + '/plan', json={'environment_id': ENV_ID, 'scopes': [SCOPE], 'repository_mode': 'automatic'}).status_code, 422)
        from app.modules.contrack_environments.masked_api import Plan
        self.assertEqual(Plan(environment_id=ENV_ID, scopes=[SCOPE]).repository_mode, 'preserve')
        self.assertEqual(Plan(environment_id=ENV_ID, scopes=[SCOPE], repository_mode='github_to_svn').repository_mode, 'github_to_svn')
        self.assertEqual(client.get(base + '/jobs/not-an-id').status_code, 400)
        self.assertEqual(client.post(base + '/import', data={'name': 'Demo'}, files={'file': ('input.dump', b'invalid')}).status_code, 400)

    def test_restore_contract_isolated_resources_and_secrets_never_enter_argv(self):
        folder, environment = self.add_environment()
        archive = folder / 'input.dump'
        archive.write_bytes(b'PGDMPsynthetic')
        calls = []
        def command(argv, **kwargs):
            calls.append((argv, kwargs['source'].read() if kwargs.get('source') else None))
            if argv[1:4] == ['run', '--rm', '--network']:
                return '; Dumped from database version: 16.3\n; Dumped by pg_dump version: 16.3\n1; 1259 16000 TABLE public file ct_admin\n2; 0 16000 TABLE DATA public file ct_admin\n'
            if argv[1:3] == ['network', 'inspect']:
                return json.dumps(bridge_inspection(ENV_ID)[1])
            if argv[1] == 'inspect':
                return json.dumps(bridge_inspection(ENV_ID)[0]) if 'Networks' in argv[3] else ENV_ID
            if 'pg_isready' in argv:
                if sum('pg_isready' in args for args, _ in calls) == 1:
                    raise RunnerError('HOST_COMMAND_FAILED')  # Unix initdb server is up, final TCP server is not.
                return ''
            if 'psql' in argv:
                query = calls[-1][1].decode()
                if query == 'SELECT 1':
                    if sum(data == b'SELECT 1' for _args, data in calls) == 1:
                        raise RunnerError('HOST_COMMAND_FAILED')  # Normal first probe before initdb finishes.
                    return '1'
                return '["public"]' if 'json_agg(nspname)' in query else ''
            return ''
        self.host.command = command
        db = MaskedDatabase(self.host, folder, environment)
        with patch('app.modules.contrack_environments.masked_database.time.sleep'):
            info = db.restore(archive, lambda *_: None)
        self.assertEqual(sum(data == b'SELECT 1' for _args, data in calls), 2)
        self.assertEqual(sum('pg_isready' in args for args, _ in calls), 3)
        credentials = read_yaml(folder / 'credentials.json')
        args = '\n'.join(' '.join(argv) for argv, _ in calls)
        self.assertNotIn('existing-pg', args)
        self.assertNotIn(credentials['admin_password'], args)
        self.assertNotIn(credentials['application_password'], args)
        self.assertTrue(any(argv[1:4] == ['network', 'create', '--internal'] for argv, _ in calls))
        start = next(argv for argv, _ in calls if argv[1:3] == ['run', '-d'])
        self.assertIn('--read-only', start)
        self.assertIn('no-new-privileges:true', start)
        self.assertNotIn('--publish', start, 'Internal-only networks must not depend on published host ports.')
        self.assertNotIn('HostPort', args)
        self.assertIn('unless-stopped', start)
        self.assertEqual(info['host'], PRIVATE_HOST)
        self.assertEqual(info['port'], 5432)
        restore = next(argv for argv, _ in calls if 'pg_restore' in argv and 'exec' in argv)
        self.assertTrue({'--no-owner', '--no-privileges', '--no-tablespaces', '--exit-on-error', '--single-transaction'}.issubset(restore))

    def test_private_endpoint_rejects_an_external_or_mismatched_network(self):
        folder, environment = self.add_environment()
        original_networks, original_meta = bridge_inspection(ENV_ID)
        for change in ('external', 'foreign-label', 'wrong-subnet', 'extra-network', 'missing-ip'):
            networks, metadata = copy.deepcopy(original_networks), copy.deepcopy(original_meta)
            if change == 'external': metadata['Internal'] = False
            elif change == 'foreign-label': metadata['Labels']['contrack.masked.environment'] = 'another-job'
            elif change == 'wrong-subnet': metadata['IPAM']['Config'][0]['Subnet'] = '10.1.0.0/24'
            elif change == 'extra-network': networks['bridge'] = {}
            else: next(iter(networks.values()))['IPAddress'] = ''
            def command(argv, **kwargs):
                if argv[1:3] == ['network', 'inspect']: return json.dumps(metadata)
                return json.dumps(networks) if 'Networks' in argv[3] else ENV_ID
            self.host.command = command
            with self.subTest(change=change), self.assertRaises(RunnerError) as caught:
                MaskedDatabase(self.host, folder, environment).connection_info()
            self.assertEqual(caught.exception.code, 'MASKED_DATABASE_ENDPOINT_INVALID')

    def test_archive_preflight_reports_missing_docker_image_and_list_timeout_before_allocating_db(self):
        folder, environment = self.add_environment()
        archive = folder / 'input.dump'
        archive.write_bytes(b'PGDMPsynthetic')
        for failed_action, error, expected in (
            ('info', RunnerError('HOST_COMMAND_FAILED'), 'MASKED_DOCKER_UNAVAILABLE'),
            ('image', RunnerError('HOST_COMMAND_FAILED'), 'MASKED_POSTGRES_IMAGE_MISSING'),
            ('run', RunnerError('HOST_COMMAND_FAILED'), 'MASKED_ARCHIVE_LIST_FAILED'),
            ('run', subprocess.TimeoutExpired(['docker', 'private-value'], 300), 'MASKED_ARCHIVE_LIST_TIMEOUT')):
            calls, stages = [], []
            def command(argv, **kwargs):
                calls.append(argv)
                if argv[1] == failed_action:
                    raise error
                return 'local-image'
            self.host.command = command
            with self.subTest(expected=expected), self.assertRaises(RunnerError) as caught:
                MaskedDatabase(self.host, folder, environment).restore(archive, lambda step, _text: stages.append(step))
            self.assertEqual(caught.exception.code, expected)
            self.assertFalse(any(argv[1] in ('network', 'volume', 'exec') for argv in calls))
            self.assertEqual(stages[0], 'archive_tools')

    def test_failed_archive_job_persists_safe_exception_kind_and_actionable_storage_error(self):
        state, lock = self.s.import_dump(io.BytesIO(b'PGDMPsynthetic'), 'customer.dump', 'Demo', 'qa')
        secret = 'do-not-log-this-password'
        with patch.object(MaskedDatabase, 'restore', side_effect=PermissionError(errno.EACCES, secret)):
            self.s.execute(state, lock)
        job = self.s.get_job(state['run_id'])
        self.assertEqual(job['status'], 'FAILED')
        self.assertEqual(job['error']['code'], 'MASKED_STORAGE_PERMISSION_DENIED')
        self.assertEqual(job['error']['exception_type'], 'PermissionError')
        self.assertEqual(job['error']['os_error'], 'EACCES')
        self.assertIn('PermissionError', job['log'])
        self.assertNotIn(secret, json.dumps(job))

    def test_restore_stderr_is_private_and_only_safe_metadata_reaches_job_error(self):
        folder, environment = self.add_environment()
        archive = folder / 'input.dump'
        archive.write_bytes(b'PGDMPsynthetic')
        secret = 'do-not-expose-row-values'
        def command(argv, **kwargs):
            kwargs['stderr_file'].write(('pg_restore: error: could not execute query: ERROR:  insert or update on table "file" violates foreign key constraint "fk_file_branch"\nDETAIL: Key (id)=(' + secret + ') is not present.\n').encode())
            raise RunnerError('HOST_COMMAND_FAILED')
        self.host.command = command
        with self.assertRaises(MaskedRestoreError) as caught:
            MaskedDatabase(self.host, folder, environment).restore_archive(archive)
        self.assertEqual(caught.exception.code, 'MASKED_RESTORE_FOREIGN_KEY_INVALID')
        code, detail = failure_details(caught.exception)
        self.assertEqual(detail['restore']['constraint'], 'fk_file_branch')
        self.assertNotIn(secret, json.dumps(detail))
        self.assertIn(secret, (folder / 'restore.stderr.log').read_text())
        self.assertNotIn(secret, (folder / 'restore-diagnostic.json').read_text())
        if os.name == 'posix':
            self.assertEqual((folder / 'restore.stderr.log').stat().st_mode & 0o777, 0o600)

    def test_host_command_writes_stderr_only_to_the_explicit_private_file(self):
        folder, _environment = self.add_environment()
        host = HostRunner(self.config)
        with (folder / 'private.log').open('wb') as private:
            with self.assertRaises(RunnerError) as caught:
                host.command([sys.executable, '-c', 'import sys; sys.stderr.write("private-restore-detail"); sys.exit(1)'], stderr_file=private)
        self.assertEqual(caught.exception.code, 'HOST_COMMAND_FAILED')
        self.assertEqual((folder / 'private.log').read_text(), 'private-restore-detail')
        self.assertNotIn('private-restore-detail', str(caught.exception))


@unittest.skipUnless(all(shutil.which(t) for t in ('svn', 'svnadmin', 'svnlook')), 'Subversion CLI is required')
class ActualSVNTests(unittest.TestCase):
    def conversion_case(self, *, pending_repository=False):
        case = MaskedServiceCase()
        case.setUp()
        self.addCleanup(case.doCleanups)
        folder, environment = case.add_environment(status='BUILD_FAILED')
        data = inventory()
        data['files'][0]['repository_path'] = 'docs/demo.txt'
        if pending_repository:
            data['repositories'][1]['repository'] = 'Subversion'
            data['bindings'].append({**SCOPE, 'repository_uuid': 'r2', 'branch_in_reporitory_path': 'branches/later'})
        plan = make_repository_plan(data, [SCOPE], case.config['masked_dumps']['public_url'], ENV_ID)
        manager = SVNRepositories(case.root, case.config['masked_dumps'])
        original = manager._command
        def local(args):
            if pending_repository and args[:2] == ['svn', 'info'] and any(str(a).startswith('svn://') for a in args):
                raise MaskedSVNError(args, b'svn: E160043: Unsupported FS format\n', 1)
            prefix = 'svn://demo.internal:3690/' + ENV_ID
            target = (manager.storage / ENV_ID).as_uri()
            return original([str(a).replace(prefix, target) for a in args])
        manager.command = local
        if pending_repository:
            with self.assertRaises(MaskedSVNError):
                manager.provision(folder, plan, lambda *_: None)
        else:
            manager.provision(folder, plan, lambda *_: None)
        plan_id, job_id = '20261225T080000-aaaaaaaaaaaa', '20261225T090133-feab1e58346d'
        for run in (plan_id, job_id):
            case.s.job_dir(run).mkdir()
        environment.update(plan_job_id=plan_id, last_job_id=job_id, build_started=True)
        save_json(folder / 'environment.json', environment)
        save_json(case.s.job_dir(plan_id) / 'plan.json', plan)
        save_json(case.s.job_dir(job_id) / 'state.yaml', {'run_id': job_id, 'environment_id': ENV_ID,
            'action': 'prepare', 'status': 'FAILED', 'error': {'code': 'MASKED_SVN_FORMAT_UNSUPPORTED'}})
        script = Path(__file__).parents[2] / 'deploy/contrack-environments/convert-masked-svn-19.py'
        spec = importlib.util.spec_from_file_location('masked_svn_conversion', script)
        converter = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(converter)
        source = manager.storage / ENV_ID / plan['repositories'][0]['key']
        case.config['masked_dumps']['svn_compatible_version'] = '1.9'
        return case, folder, plan, source, job_id, converter

    def test_create_compatible_repository_and_reject_invalid_version(self):
        case, folder, plan, source, job_id, converter = self.conversion_case()
        self.assertEqual((source / 'db/format').read_text().splitlines()[0], '8')
        for version in ('1.8', '1.14', 1.9, False):
            with self.subTest(version=version), self.assertRaises(RunnerError):
                SVNRepositories(case.root, {**case.config['masked_dumps'], 'svn_compatible_version': version})
        manager = SVNRepositories(case.root, case.config['masked_dumps'])
        original = manager.command
        # Exercise real creation through provision, with a fresh managed environment.
        fresh_id = '20261225T100000-bbbbbbbbbbbb'
        data = inventory()
        data['files'][0]['repository_path'] = 'demo.txt'
        fresh = make_repository_plan(data, [SCOPE], case.config['masked_dumps']['public_url'], fresh_id)
        prefix = 'svn://demo.internal:3690/' + fresh_id
        manager.command = lambda args: original([str(a).replace(prefix, (manager.storage / fresh_id).as_uri()) for a in args])
        fresh_directory = case.s.job_dir(fresh_id)
        fresh_directory.mkdir()
        manager.provision(fresh_directory, fresh, lambda *_: None)
        created = manager.storage / fresh_id / fresh['repositories'][0]['key']
        self.assertEqual((created / 'db/format').read_text().splitlines()[0], '7')

    def test_failed_job_conversion_preserves_identity_plan_bytes_and_configuration(self):
        case, folder, plan, source, job_id, converter = self.conversion_case()
        before = converter.identity(source)
        state_files = [folder / 'environment.json', case.s.job_dir(job_id) / 'state.yaml', case.host.jdbc]
        saved = {p: p.read_bytes() for p in state_files}
        config = (source / 'conf/svnserve.conf').read_bytes()
        report = converter.convert_job(case.config, job_id)[0]
        self.assertEqual(report['status'], 'CONVERTED_TO_FORMAT_7')
        self.assertEqual(converter.identity(source), before)
        self.assertEqual((source / 'db/format').read_text().splitlines()[0], '7')
        self.assertEqual((source / 'conf/svnserve.conf').read_bytes(), config)
        self.assertEqual((Path(report['backup']) / 'db/format').read_text().splitlines()[0], '8')
        self.assertFalse(Path(report['backup']).is_relative_to(source.parent))
        self.assertEqual({p: p.read_bytes() for p in state_files}, saved)
        self.assertEqual(converter.convert_job(case.config, job_id)[0]['status'], 'ALREADY_FORMAT_7')
        with converter.file_lock(case.root / 'runtime/environment.lock.host'):
            with self.assertRaises(converter.RunnerError):
                converter.convert_job(case.config, job_id)
        save_json(folder / 'mapping-applied.json', {'plan_signature': plan['signature']})
        with self.assertRaises(ValueError):
            converter.convert_job(case.config, job_id)

    def test_conversion_restores_original_directory_if_publish_fails(self):
        case, folder, plan, source, job_id, converter = self.conversion_case()
        before = converter.identity(source)
        original = Path.rename
        def fail_publish(path, target):
            if path.name == 'compatible-repository':
                raise PermissionError('Synthetic publish failure')
            return original(path, target)
        with patch.object(Path, 'rename', fail_publish), self.assertRaises(PermissionError):
            converter.convert_job(case.config, job_id)
        self.assertTrue(source.is_dir())
        self.assertEqual(converter.identity(source), before)
        self.assertEqual((source / 'db/format').read_text().splitlines()[0], '8')

    def test_conversion_handles_repositories_not_reached_before_endpoint_failure(self):
        case, folder, plan, source, job_id, converter = self.conversion_case(pending_repository=True)
        pending_key = plan['repositories'][1]['key']
        pending_path = source.parent / pending_key
        self.assertFalse(pending_path.exists())
        self.assertFalse((source.parent / (pending_key + '.json')).exists())
        before = converter.identity(source)
        saved_state = (folder / 'environment.json').read_bytes()
        report = converter.convert_job(case.config, job_id)
        self.assertEqual([r['status'] for r in report], ['CONVERTED_TO_FORMAT_7', 'NOT_CREATED_YET'])
        self.assertEqual(report[1]['next_action'], 'CREATE_ON_RETRY')
        self.assertEqual(report[1]['repository'], str(pending_path))
        self.assertEqual(converter.identity(source), before)
        self.assertFalse(pending_path.exists(), 'Conversion must not create an empty repository or marker for a later repo.')
        self.assertFalse((source.parent / (pending_key + '.json')).exists())
        self.assertEqual((folder / 'environment.json').read_bytes(), saved_state)
        manager = SVNRepositories(case.root, case.config['masked_dumps'])
        original = manager._command
        prefix = 'svn://demo.internal:3690/' + ENV_ID
        manager.command = lambda args: original([str(a).replace(prefix, (manager.storage / ENV_ID).as_uri()) for a in args])
        ready = manager.provision(folder, plan, lambda *_: None)
        self.assertEqual(len(ready), 2)
        self.assertEqual(converter.identity(source), before)
        self.assertEqual((pending_path / 'db/format').read_text().splitlines()[0], '7')
        self.assertEqual(original(['svnlook', 'youngest', str(pending_path)]).strip(), b'1')

    def test_conversion_does_not_skip_a_missing_repository_with_an_existing_marker(self):
        case, folder, plan, source, job_id, converter = self.conversion_case()
        saved = source.with_name(source.name + '.saved')
        self.assertTrue(source.resolve().is_relative_to(case.root.resolve()))
        self.assertTrue(saved.resolve().is_relative_to(case.root.resolve()))
        source.rename(saved)
        with self.assertRaisesRegex(ValueError, 'ownership marker exists') as caught:
            converter.convert_job(case.config, job_id)
        self.assertIn(str(source), str(caught.exception))
        self.assertFalse(source.exists())
        self.assertTrue(saved.is_dir())

    def test_conversion_reports_the_expected_storage_directory_when_it_is_missing(self):
        case, folder, plan, source, job_id, converter = self.conversion_case()
        case.config['masked_dumps']['repositories_root'] = 'runtime/repositories/other-location'
        with self.assertRaisesRegex(ValueError, 'Environment repository directory is missing') as caught:
            converter.convert_job(case.config, job_id)
        self.assertIn('other-location', str(caught.exception))
        self.assertEqual((source / 'db/format').read_text().splitlines()[0], '8')

    def test_materialize_validate_retry_and_detect_changed_bytes(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parents[2] / '.tmp') as temporary:
            root = Path(temporary).resolve()
            job = root / 'job'
            job.mkdir()
            config = {'public_url': 'svn://demo.internal:3690'}
            data = inventory()
            if os.name == 'nt':
                # Installed svnlook.exe uses an ANSI argv entrypoint; Linux supports raw UTF-8 paths.
                data['files'][0]['repository_path'] = 'docs/requirements @ demo.xlsx'
            plan = make_repository_plan(data, [SCOPE], config['public_url'], ENV_ID)
            original = SVNRepositories._command
            def local_endpoint(args):
                # Only the network boundary is translated. Actual SVN creates, commits, lists and reads bytes.
                translated = [str(a).replace('svn://demo.internal:3690/' + ENV_ID,
                    (root / 'runtime/repositories/masked-dumps' / ENV_ID).as_uri()) for a in args]
                result = subprocess.run(translated, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr.decode('utf-8', errors='replace'))
                return result.stdout
            manager = SVNRepositories(root, config, local_endpoint)
            report = manager.provision(job, plan, lambda *_: None)
            self.assertEqual(report[0]['revision'], 1)
            self.assertEqual(report[0]['files'][0]['revision'], 1)
            self.assertEqual(report, manager.provision(job, plan, lambda *_: None), 'Retry must not add a second revision.')
            repo = root / 'runtime/repositories/masked-dumps' / ENV_ID / plan['repositories'][0]['key']
            youngest = original(['svnlook', 'youngest', str(repo)]).decode().strip()
            self.assertEqual(youngest, '1')
            with zipfile.ZipFile(io.BytesIO(original(['svnlook', 'cat', str(repo), plan['nodes'][0]['path']]))) as archive:
                self.assertIn('xl/workbook.xml', archive.namelist())
            original(['svn', 'mkdir', repo.as_uri() + '/added-later', '-m', 'external change', '--non-interactive'])
            with self.assertRaises(RunnerError) as caught:
                manager.validate(plan, report)
            self.assertEqual(caught.exception.code, 'MASKED_REPOSITORY_CHANGED')
