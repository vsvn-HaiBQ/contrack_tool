"""Managed demo accounts, including real loopback svnserve authentication/commit."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import time
import unittest

import test_contrack_masked_dump as base
from app.modules.contrack_environments.host_runner import RunnerError, save_json
from app.modules.contrack_environments.masked_repository import (
    DEFAULT_SVN_DEMO_PASSWORD, DEFAULT_SVN_DEMO_USERNAME, DEMO_AUTHZ, DEMO_AUTH_MARKER, DEMO_PASSWD,
    SVNRepositories, make_repository_plan, repository_demo_account,
)


@unittest.skipUnless(all(shutil.which(t) for t in ('svn', 'svnadmin', 'svnlook', 'svnserve')), 'SVN tools required')
class DemoSVNAccountTests(unittest.TestCase):
    def setUp(self):
        self.case = base.MaskedServiceCase()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.config = self.case.config
        self.config['masked_dumps']['svn_compatible_version'] = '1.9'
        self.directory, self.environment = self.case.add_environment(status='READY')
        data = base.inventory()
        data['files'][0]['repository_path'] = 'docs/demo.txt'
        self.plan = make_repository_plan(data, [base.SCOPE], self.config['masked_dumps']['public_url'], base.ENV_ID)
        self.manager = SVNRepositories(self.case.root, self.config['masked_dumps'])
        self.original = self.manager._command
        prefix = 'svn://demo.internal:3690/' + base.ENV_ID
        self.manager.command = lambda args: self.original([str(a).replace(prefix, (self.manager.storage / base.ENV_ID).as_uri()) for a in args])
        self.logs = []
        self.reports = self.manager.provision(self.directory, self.plan, lambda step, message: self.logs.append(message))
        self.repo = self.manager.storage / base.ENV_ID / self.plan['repositories'][0]['key']
        plan_id = '20261228T010101-aaaaaaaaaaaa'
        self.case.s.job_dir(plan_id).mkdir()
        self.environment.update(plan_job_id=plan_id)
        save_json(self.directory / 'environment.json', self.environment)
        save_json(self.case.s.job_dir(plan_id) / 'plan.json', self.plan)
        script = Path(__file__).parents[2] / 'deploy/contrack-environments/apply-masked-svn-auth.py'
        spec = importlib.util.spec_from_file_location('test_svn_account_apply', script)
        self.admin = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.admin)

    def test_defaults_are_local_private_and_not_in_plan_report_or_logs(self):
        conf = (self.repo / 'conf/svnserve.conf').read_text()
        self.assertIn('password-db = ' + DEMO_PASSWD, conf)
        self.assertIn('authz-db = ' + DEMO_AUTHZ, conf)
        self.assertNotIn(str(self.case.root), conf)
        self.assertIn('demo = rw', (self.repo / 'conf' / DEMO_AUTHZ).read_text())
        self.assertIn(DEFAULT_SVN_DEMO_PASSWORD, (self.repo / 'conf' / DEMO_PASSWD).read_text())
        self.assertNotIn(DEFAULT_SVN_DEMO_PASSWORD, json.dumps([self.plan, self.reports, self.logs]))
        self.assertEqual((self.repo / 'db/format').read_text().splitlines()[0], '7')
        if os.name == 'posix':
            for name in (DEMO_PASSWD, DEMO_AUTHZ, DEMO_AUTH_MARKER, 'svnserve.conf'):
                self.assertEqual((self.repo / 'conf' / name).stat().st_mode & 0o777, 0o600)

    def test_existing_read_only_repo_gets_account_without_state_or_revision_changes(self):
        conf = self.repo / 'conf'
        (conf / 'svnserve.conf').write_text('[general]\nanon-access = read\nauth-access = none\n')
        (conf / DEMO_AUTH_MARKER).unlink()
        state_paths = [self.directory / 'environment.json', self.case.s.job_dir(self.environment['plan_job_id']) / 'plan.json', self.case.host.jdbc]
        before = {p: p.read_bytes() for p in state_paths}
        identity = self.original(['svnlook', 'uuid', str(self.repo)]), self.original(['svnlook', 'youngest', str(self.repo)])
        result = self.admin.apply_account(self.config, self.plan['repositories'][0]['target_url'])
        self.assertEqual(result['username'], DEFAULT_SVN_DEMO_USERNAME)
        self.assertTrue(result['changed'])
        self.assertNotIn(DEFAULT_SVN_DEMO_PASSWORD, json.dumps(result))
        self.assertEqual({p: p.read_bytes() for p in state_paths}, before)
        self.assertEqual(identity, (self.original(['svnlook', 'uuid', str(self.repo)]), self.original(['svnlook', 'youngest', str(self.repo)])))
        self.assertFalse(self.admin.apply_account(self.config, self.plan['repositories'][0]['target_url'])['changed'])

    def test_custom_auth_is_retained_and_invalid_credentials_do_not_leak(self):
        conf = self.repo / 'conf'
        (conf / DEMO_AUTH_MARKER).unlink()
        custom = '[general]\nanon-access = read\nauth-access = write\npassword-db = custom-users\n'
        (conf / 'svnserve.conf').write_text(custom)
        with self.assertRaises(ValueError):
            self.admin.apply_account(self.config, self.plan['repositories'][0]['target_url'])
        self.assertEqual((conf / 'svnserve.conf').read_text(), custom)
        for account in ({'password': 'private\nvalue'}, {'username': '*'}, {'enabled': 'yes'}, {'password': ''}):
            with self.subTest(account=account), self.assertRaises(RunnerError) as caught:
                repository_demo_account({'svn_demo_account': account})
            self.assertNotIn('private', str(caught.exception))

    def test_disable_and_reenable_managed_account(self):
        self.manager.config['svn_demo_account'] = {'enabled': False}
        self.assertEqual(self.manager.configure_auth(self.repo)['mode'], 'disabled')
        self.assertIn('auth-access = none', (self.repo / 'conf/svnserve.conf').read_text())
        self.manager.config['svn_demo_account'] = {'username': 'tester', 'password': 'Synthetic%#=Local!42'}
        self.assertEqual(self.manager.configure_auth(self.repo)['username'], 'tester')
        self.assertIn('tester = rw', (self.repo / 'conf' / DEMO_AUTHZ).read_text())

    def test_real_svnserve_allows_anonymous_read_and_authenticated_commit_only(self):
        with socket.socket() as candidate:
            candidate.bind(('127.0.0.1', 0))
            port = candidate.getsockname()[1]
        flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
        with (self.directory / 'svnserve-test.log').open('wb') as output:
            server = subprocess.Popen(['svnserve', '--daemon', '--foreground', '--listen-host=127.0.0.1',
                '--listen-port=' + str(port), '--root=' + str(self.manager.storage)], stdout=output, stderr=output, creationflags=flags)
            try:
                for attempt in range(100):
                    if server.poll() is not None:
                        self.fail('Test-only svnserve exited before accepting connections.')
                    try:
                        with socket.create_connection(('127.0.0.1', port), timeout=0.1):
                            break
                    except OSError:
                        time.sleep(0.05)
                else:
                    self.fail('Test-only svnserve did not start.')
                url = f'svn://127.0.0.1:{port}/' + base.ENV_ID + '/' + self.repo.name
                def svn(args):
                    return subprocess.run(['svn', *args, '--non-interactive', '--no-auth-cache'], capture_output=True, timeout=20, creationflags=flags)
                self.assertEqual(svn(['list', url]).returncode, 0)
                self.assertNotEqual(svn(['mkdir', url + '/anonymous-denied', '-m', 'Anonymous write must fail']).returncode, 0)
                self.assertNotEqual(svn(['mkdir', url + '/wrong-password', '-m', 'Wrong password must fail', '--username', 'demo', '--password', 'InvalidSyntheticPassword']).returncode, 0)
                created = svn(['mkdir', url + '/demo-write', '-m', 'Authenticated demo write', '--username', 'demo', '--password', DEFAULT_SVN_DEMO_PASSWORD])
                self.assertEqual(created.returncode, 0, created.stderr.decode(errors='replace'))
                self.assertEqual(self.original(['svnlook', 'youngest', str(self.repo)]).strip(), b'2')
                with self.assertRaises(RunnerError) as changed:
                    self.manager.validate(self.plan, self.reports)
                self.assertEqual(changed.exception.code, 'MASKED_REPOSITORY_CHANGED')
                custom_password = 'Synthetic%#=Local!42'
                self.manager.config['svn_demo_account'] = {'username': 'tester', 'password': custom_password}
                self.manager.configure_auth(self.repo)
                rotated = svn(['mkdir', url + '/configured-user-write', '-m', 'Configured demo account', '--username', 'tester', '--password', custom_password])
                self.assertEqual(rotated.returncode, 0, rotated.stderr.decode(errors='replace'))
                self.assertNotEqual(svn(['mkdir', url + '/old-user-denied', '-m', 'Old demo account removed', '--username', 'demo', '--password', DEFAULT_SVN_DEMO_PASSWORD]).returncode, 0)
            finally:
                server.terminate()
                server.wait(timeout=10)
