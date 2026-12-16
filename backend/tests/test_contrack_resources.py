import json
import os
from pathlib import Path
from http.server import ThreadingHTTPServer
import subprocess
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from app.dependencies import get_admin_user, get_current_user
from app.modules.contrack_environments.config import EnvironmentError, EnvironmentSettings
from app.modules.contrack_environments.resource_agent import handler
from app.modules.contrack_environments.resource_connections import Connection, ResourceConnections, SaveConnection, validate_report
from app.modules.contrack_environments.resource_probe import DATABASE_SQL, ProbeError, collect, database_info

TOKEN = 'test-resource-collector-token-0123456789'


class ResourceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        server = self.root / 'runtime/server'
        (server / 'conf').mkdir(parents=True)
        (server / 'bin').mkdir()
        (server / 'webapps/app').mkdir(parents=True)
        (server / 'conf/server.xml').write_text('<Server><Service><Connector port="8282" SSLEnabled="true"/></Service></Server>')
        (server / 'bin/startup.bat').write_text('not executed')
        (server / 'bin/shutdown.bat').write_text('not executed')
        self.repo = self.root / 'runtime/repositories'
        (self.repo / 'git-project/.git').mkdir(parents=True)
        (self.repo / 'svn-project/.svn').mkdir(parents=True)
        self.config = {'root': str(self.root), 'postgres': {'container': 'pg16', 'user': 'postgres'}}
        self.settings = EnvironmentSettings(root=self.root)
        self.service = ResourceConnections(self.settings)

    def save(self, kind='server', **kwargs):
        body = SaveConnection(revision=self.service.read()['revision'], **kwargs)
        return self.service.save(kind, body, 'admin')

    def start_agent(self):
        path = self.root / 'host.json'
        path.write_text(json.dumps(self.config))
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler(path, TOKEN))
        thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f'http://127.0.0.1:{server.server_port}'

    def test_defaults_are_same_machine_independent_of_disabled_deployment_manager(self):
        state = self.service.view()
        self.assertFalse(self.settings.enabled)
        self.assertFalse(state['same_machine_available'])
        self.assertTrue(all(c['location'] == 'same_machine' for c in state['connections'].values()))
        with self.assertRaises(EnvironmentError) as error:
            self.service.collect('server', 'initial')
        self.assertEqual(error.exception.code, 'RESOURCE_COLLECTOR_NOT_CONFIGURED')

    def test_connections_persist_encrypted_and_changed_endpoints_clear_old_credentials(self):
        state = self.save(location='other_machine', endpoint='https://host-a:3220/', token=TOKEN)
        self.assertTrue(state['connections']['server']['token_configured'])
        self.assertNotIn(TOKEN, json.dumps(state))
        self.assertNotIn(TOKEN, self.service.path.read_text())
        reloaded = ResourceConnections(self.settings)
        self.assertEqual(reloaded.view()['revision'], state['revision'])
        state = self.save(location='other_machine', endpoint='https://host-a:3220')
        self.assertTrue(state['connections']['server']['token_configured'])
        state = self.save(location='other_machine', endpoint='https://host-b:3220')
        self.assertFalse(state['connections']['server']['token_configured'])
        if os.name == 'posix':
            self.assertEqual(self.service.path.stat().st_mode & 0o777, 0o600)

    def test_stale_saves_and_reads_are_rejected_and_do_not_move_runtime_paths(self):
        original = self.settings.model_dump()
        self.save(location='same_machine')
        with self.assertRaises(EnvironmentError):
            self.service.save('server', SaveConnection(revision='initial'), 'admin')
        with self.assertRaises(EnvironmentError):
            self.service.collect('server', 'initial')
        self.assertEqual(self.settings.model_dump(), original)
        self.assertFalse(self.settings.path('current').exists())

    def test_location_validation_prevents_overriding_the_tool_host_or_sending_shell_commands(self):
        for body in [{'location': 'same_machine', 'endpoint': 'http://browser:3220'},
                     {'location': 'other_machine', 'endpoint': 'file:///etc/passwd'},
                     {'location': 'other_machine', 'endpoint': 'https://user:password@host'},
                     {'location': 'other_machine', 'endpoint': 'https://host?q=secret'},
                     {'database': 'postgres; DROP DATABASE x'}, {'os': 'windows'},
                     {'location': 'other_machine', 'endpoint': 'https://host', 'token': 'short'}]:
            with self.subTest(body=body), self.assertRaises(ValidationError):
                Connection(**body)

    def test_actual_collector_roundtrip_uses_tool_host_and_persists_reports_without_writing_resources(self):
        address = self.start_agent()
        configured = self.settings.model_copy(update={'resource_agent_url': address, 'resource_agent_token': SecretStr(TOKEN)})
        service = ResourceConnections(configured)
        original = (self.root / 'runtime/server/conf/server.xml').read_bytes()
        with patch('app.modules.contrack_environments.resource_probe.platform.system', return_value='Windows'):
            report = service.collect('server', 'initial')
        self.assertEqual(report['location'], 'same_machine')
        self.assertEqual(report['platform'], 'Windows')
        self.assertTrue(report['details']['startup_available'])
        self.assertEqual(report['details']['applications'], ['app'])
        self.assertEqual(service.view()['reports']['server']['checked_at'], report['checked_at'])
        changed = ResourceConnections(configured.model_copy(update={'resource_agent_url': 'https://different-tool-host:3220'}))
        self.assertIsNone(changed.view()['reports']['server'])
        self.assertEqual((self.root / 'runtime/server/conf/server.xml').read_bytes(), original)
        repo = service.collect('repository', 'initial')
        self.assertEqual([e['kind'] for e in repo['details']['entries']], ['git', 'svn_working_copy'])

    def test_other_machine_uses_its_saved_collector_and_authentication_is_enforced(self):
        address = self.start_agent()
        state = self.save('repository', location='other_machine', endpoint=address, token=TOKEN)
        report = self.service.collect('repository', state['revision'])
        self.assertEqual(report['location'], 'other_machine')
        with httpx.Client(trust_env=False) as client:
            self.assertEqual(client.post(address + '/collect', json={'resource': 'server'}).status_code, 401)
            response = client.post(address + '/collect', headers={'Authorization': 'Bearer ' + TOKEN},
                                   json={'resource': 'server', 'command': 'not allowed'})
            self.assertEqual(response.status_code, 400)
        self.save('repository', location='other_machine', endpoint=address, token='wrong-token-012345678901234567890123')
        with self.assertRaises(EnvironmentError) as error:
            self.service.collect('repository', self.service.read()['revision'])
        self.assertEqual(error.exception.code, 'RESOURCE_AUTHENTICATION_FAILED')

    def test_collection_cannot_publish_a_result_if_connection_changes_during_the_request(self):
        address = self.start_agent()
        state = self.save(location='other_machine', endpoint=address, token=TOKEN)
        report = collect(self.config, 'server')
        def changed(*_args):
            self.save(location='same_machine')
            return report
        with patch.object(self.service, 'fetch', side_effect=changed), self.assertRaises(EnvironmentError) as error:
            self.service.collect('server', state['revision'])
        self.assertEqual(error.exception.code, 'RESOURCE_CONNECTION_CHANGED')
        self.assertIsNone(self.service.view()['reports']['server'])

    def test_database_collection_uses_read_only_bounded_sql_and_keeps_password_out_of_argv(self):
        payload = {'database': 'ct_demo', 'version': '16', 'databases': ['ct_demo'], 'tables': []}
        config = {**self.config, 'postgres': {**self.config['postgres'], 'password': 'PRIVATE'}}
        with patch('app.modules.contrack_environments.resource_probe.subprocess.run', return_value=SimpleNamespace(returncode=0, stdout=json.dumps(payload))) as command:
            report = database_info(config, 'ct_demo')
        args, kwargs = command.call_args
        self.assertNotIn('PRIVATE', json.dumps(args))
        self.assertEqual(kwargs['env']['PGPASSWORD'], 'PRIVATE')
        self.assertIn('default_transaction_read_only=on', kwargs['env']['PGOPTIONS'])
        self.assertEqual(kwargs['timeout'], 20)
        self.assertEqual(report['row_counts'], 'estimated')
        self.assertIn('LIMIT 500', DATABASE_SQL)
        with patch('app.modules.contrack_environments.resource_probe.subprocess.run', side_effect=subprocess.TimeoutExpired('psql', 20)):
            with self.assertRaises(ProbeError):
                collect(config, 'database')

    def test_unexpected_agent_fields_are_rejected(self):
        report = collect(self.config, 'repository')
        report['details']['password'] = 'must not be forwarded'
        with self.assertRaises(ValidationError):
            validate_report(report, 'repository')

    def test_api_requires_permission_and_only_admin_can_edit_connections(self):
        from app.modules.contrack_environments.resource_api import router, service
        app = FastAPI()
        app.include_router(router, prefix='/api')
        app.dependency_overrides[service] = lambda: self.service
        client = TestClient(app)
        base = '/api/resources'
        self.assertEqual(client.get(base).status_code, 401)
        dependency = router.dependencies[0].dependency
        app.dependency_overrides[dependency] = lambda: SimpleNamespace(role='dev')
        app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(role='dev', username='dev')
        self.assertFalse(client.get(base).json()['editable'])
        self.assertEqual(client.put(base + '/server', json={'revision': 'initial'}).status_code, 403)
        app.dependency_overrides[get_admin_user] = lambda: SimpleNamespace(role='admin', username='admin')
        response = client.put(base + '/server', json={'revision': 'initial'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(client.post(base + '/server/collect', json={'revision': response.json()['revision']}).status_code, 409)
        self.assertEqual(client.put(base + '/server', json={'revision': response.json()['revision'], 'os': 'linux'}).status_code, 422)


if __name__ == '__main__':
    unittest.main()
