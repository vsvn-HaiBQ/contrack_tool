"""Regression: ordinary code rebuilds retain the switch deployment and its state mounts."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('configure_switch', REPO / 'deploy/contrack-environments/configure-version-switch.py')
CONFIG = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(CONFIG)


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        self.project = self.home / 'contrack_tool'
        self.project.mkdir()
        self.root = self.home / 'Contrack-Recreate/contrack-env'
        (self.root / 'runtime/server/webapps').mkdir(parents=True)
        (self.root / 'runtime/server/conf').mkdir()
        (self.root / 'runtime/server/conf/server.xml').write_text('<Server/>')
        self.config = self.root.parent / 'config/environment.yaml'
        self.config.parent.mkdir()
        self.config.write_text('enabled: true\noperation_mode: switch_version\n')
        self.ssh = self.root.parent / 'secrets/switch-ssh'
        self.ssh.mkdir(parents=True)
        (self.ssh / 'known_hosts').write_text('verified test host key')
        override = self.project / CONFIG.SWITCH
        override.parent.mkdir(parents=True)
        shutil.copyfile(REPO / CONFIG.SWITCH, override)
        shutil.copyfile(REPO / 'docker-compose.yml', self.project / 'docker-compose.yml')

    def saved(self):
        return {k: v for k, v, _start, _end in CONFIG.records((self.project / '.env').read_text())[1]}

    def test_paths_and_compose_selection_survive_repeated_updates_without_reexporting_variables(self):
        state = self.root / 'runtime/current/version.yaml'
        state.parent.mkdir()
        state.write_text('status: RUNNING\ndatabase: ct_existing\n')
        history = self.root / 'runs/20261202T100000-aaaaaaaaaaaa/state.yaml'
        history.parent.mkdir(parents=True)
        history.write_text('status: READY\n')
        before = {p: p.read_bytes() for p in (state, history, self.config)}
        first = CONFIG.configure(self.project, {})
        env_bytes = (self.project / '.env').read_bytes()
        self.assertEqual(first, CONFIG.configure(self.project, {}))
        self.assertEqual((self.project / '.env').read_bytes(), env_bytes)
        self.assertEqual(self.saved()['CT_ENV_CONFIG'], str(self.config.resolve()))
        files = first['COMPOSE_FILE'].split(first['COMPOSE_PATH_SEPARATOR'])
        self.assertEqual(files, ['docker-compose.yml', CONFIG.SWITCH])
        for path, data in before.items():
            self.assertEqual(path.read_bytes(), data)

    def test_existing_env_values_and_multiline_secrets_remain_intact_with_private_backup(self):
        text = """# Existing settings
TOKEN='secret value $KEEP # keep'
MULTILINE='first
CT_ENV_ROOT=not-an-assignment
# ConTrack switch deployment (managed; keep across code updates)
last'
CT_ENV_CONFIG='old-path-that-will-be-overridden'
"""
        path = self.project / '.env'
        path.write_bytes(text.encode())
        CONFIG.configure(self.project, {'CT_ENV_CONFIG': str(self.config)})
        saved = path.read_text()
        self.assertIn("TOKEN='secret value $KEEP # keep'", saved)
        self.assertIn("MULTILINE='first\nCT_ENV_ROOT=not-an-assignment\n" + CONFIG.START + "\nlast'", saved)
        self.assertEqual((self.project / '.env.contrack-switch.bak').read_bytes(), text.encode())
        self.assertEqual(len([k for k, *_ in CONFIG.records(saved)[1] if k == 'CT_ENV_ROOT']), 1)
        before = path.read_bytes()
        CONFIG.configure(self.project, {})
        self.assertEqual(path.read_bytes(), before)

    def test_custom_config_paths_are_reused_and_explicit_paths_override_them(self):
        alternate = self.config.with_name('custom.yaml')
        alternate.write_text(self.config.read_text())
        CONFIG.configure(self.project, {'CT_ENV_CONFIG': str(alternate)})
        self.assertEqual(CONFIG.configure(self.project, {})['CT_ENV_CONFIG'], str(alternate.resolve()))
        self.assertEqual(CONFIG.configure(self.project, {'CT_ENV_CONFIG': str(self.config)})['CT_ENV_CONFIG'], str(self.config.resolve()))

    def test_legacy_config_filename_is_used_only_when_environment_yaml_is_absent(self):
        legacy = self.config.with_name('switch-version.yaml')
        self.config.rename(legacy)
        self.assertEqual(CONFIG.configure(self.project, {})['CT_ENV_CONFIG'], str(legacy.resolve()))

    def test_auto_override_and_explicit_custom_compose_files_are_preserved(self):
        (self.project / 'docker-compose.override.yml').write_text('services: {}')
        first = CONFIG.configure(self.project, {})
        self.assertIn('docker-compose.override.yml', first['COMPOSE_FILE'].split(first['COMPOSE_PATH_SEPARATOR']))
        values = CONFIG.configure(self.project, {'COMPOSE_PATH_SEPARATOR': '|',
            'COMPOSE_FILE': 'docker-compose.yml|custom.yml|' + CONFIG.OLD[0]})
        self.assertEqual(values['COMPOSE_FILE'].split('|'), ['docker-compose.yml', 'custom.yml', CONFIG.SWITCH])

    def test_dollar_spaces_and_apostrophe_paths_are_literal_dotenv_values(self):
        path = self.config.with_name("customer's $profile config.yaml")
        path.write_text(self.config.read_text())
        values = CONFIG.configure(self.project, {'CT_ENV_CONFIG': str(path)})
        self.assertEqual(self.saved()['CT_ENV_CONFIG'], str(path.resolve()))
        self.assertEqual(CONFIG.configure(self.project, {}), values)

    def test_missing_required_paths_or_bad_dotenv_fail_before_overwriting_configuration(self):
        path = self.project / '.env'
        path.write_text('KEEP=secret\n')
        (self.ssh / 'known_hosts').unlink()
        with self.assertRaises(ValueError): CONFIG.configure(self.project, {})
        self.assertEqual(path.read_text(), 'KEEP=secret\n')
        self.assertFalse((self.project / '.env.contrack-switch.bak').exists())
        path.write_text("TOKEN='unterminated secret")
        with self.assertRaisesRegex(ValueError, 'unterminated'): CONFIG.configure(self.project, {})

    def test_multiline_managed_values_are_rejected_without_shell_evaluation(self):
        path = self.project / '.env'
        path.write_text("CT_ENV_ROOT='first\nsecond'\n")
        before = path.read_bytes()
        with self.assertRaises(ValueError): CONFIG.configure(self.project, {})
        self.assertEqual(path.read_bytes(), before)

    @unittest.skipUnless(os.getenv('CT_COMPOSE_TEST_BINARY'), 'Set CT_COMPOSE_TEST_BINARY to check actual Docker Compose config without a daemon')
    def test_plain_compose_config_loads_persisted_override_and_preserves_mounts_and_build_args(self):
        CONFIG.configure(self.project, {})
        environment = {k: v for k, v in os.environ.items() if not k.startswith(('COMPOSE_', 'CT_ENV_', 'CT_SWITCH_'))}
        # Simulate the actual Linux container mount target while parsing on a Windows test machine.
        mount_root = '/home/vsvndev/Contrack-Recreate/contrack-env'
        environment['CT_ENV_ROOT'] = mount_root
        result = subprocess.run([os.environ['CT_COMPOSE_TEST_BINARY'], '--project-directory', str(self.project),
            'config', '--format', 'json'], cwd=self.project, env=environment, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr[:400])
        backend = json.loads(result.stdout)['services']['backend']
        self.assertEqual(backend['environment']['CONTRACK_ENV_CONFIG'], '/etc/contrack/environment.yaml')
        self.assertEqual(backend['environment']['CONTRACK_ENV_ROOT'], mount_root)
        self.assertEqual(backend['build']['dockerfile'], 'backend/Dockerfile')
        self.assertEqual(backend['build']['args']['CONTRACK_SWITCH_SSH'], 'true')
        mounts = {v['target']: v for v in backend['volumes']}
        self.assertIn(mount_root, mounts)
        self.assertTrue(mounts['/etc/contrack/environment.yaml']['read_only'])
        self.assertTrue(mounts['/run/contrack-switch']['read_only'])
        self.assertIn('/var/lib/contrack/git', mounts)


if __name__ == '__main__':
    unittest.main()
