"""Backend orchestration for isolated sample jobs; existing switch operations are unchanged."""
from __future__ import annotations

import json
import logging
import os
import re
import uuid
from datetime import datetime, timezone

from .config import EnvironmentError, contained
from .sample_profile import ProfileError, canonical, csv_profile, fingerprint, validate_profile
from .source_model import SAMPLE_PROTOCOL, attach_builtin_model, builtin_model
from .state import EnvironmentLock, RuntimeStateService, now, read_yaml, write_atomic_text
from .version_switch import SSHHostRunner, VersionSwitchService

logger = logging.getLogger(__name__)
JOB_ID = re.compile(r'\d{8}T\d{6}-[a-f0-9]{12}')


class SampleService:
    def __init__(self, settings, runner=None):
        self.settings = settings
        self.runner = runner or SSHHostRunner(settings)
        self.root = contained(settings.path('runs'), 'data-samples')
        self.profiles = contained(self.root, 'profiles')
        self.runtime = RuntimeStateService(settings)

    def enabled(self):
        if not self.settings.enabled or self.settings.operation_mode != 'switch_version':
            raise EnvironmentError('Data samples require enabled Switch Version mode.', 'SAMPLE_DISABLED', 409)

    def ready(self):
        self.enabled()
        current = self.runtime.get_current_environment()
        if not current or current.get('status') != 'RUNNING' or not current.get('database'):
            raise EnvironmentError('Switch an environment successfully before building sample data.', 'SAMPLE_ENVIRONMENT_NOT_READY', 409)
        return current

    def job_dir(self, job_id):
        if not isinstance(job_id, str) or not JOB_ID.fullmatch(job_id):
            raise EnvironmentError('Invalid sample job ID.', 'INVALID_SAMPLE_JOB')
        return contained(self.root, job_id)

    def profile(self, profile_id):
        if not re.fullmatch(r'profile-[a-f0-9]{24}', profile_id or ''):
            raise EnvironmentError('Invalid sample profile.', 'INVALID_SAMPLE_PROFILE')
        profile = read_yaml(contained(self.profiles, profile_id + '.json'))
        if not profile:
            raise EnvironmentError('Sample profile not found.', 'SAMPLE_PROFILE_NOT_FOUND', 404)
        return profile

    def import_profile(self, value, actor, *, collection=None):
        self.enabled()
        try:
            if isinstance(value, dict) and isinstance(value.get('source_model'), str):
                value = {**value, 'source_model': builtin_model(value['source_model'])}
            if len(canonical(value).encode()) > 1_000_000:
                raise ProfileError('Profile must be at most 1 MB.')
            profile = attach_builtin_model(validate_profile(value))
            if len(canonical(profile).encode()) > 1_000_000:
                raise ProfileError('Profile including its sampling model must be at most 1 MB.')
        except (ProfileError, TypeError, ValueError) as exc:
            message = str(exc) if isinstance(exc, ProfileError) else 'Invalid profile JSON.'
            raise EnvironmentError(message, 'INVALID_SAMPLE_PROFILE') from exc
        profile_id = 'profile-' + fingerprint(profile if collection is None else {'profile': profile, 'collection': collection})[:24]
        self.profiles.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = contained(self.profiles, profile_id + '.json')
        if not path.exists():
            record = {'id': profile_id, 'profile': profile, 'actor': actor, 'imported_at': now()}
            if collection is not None:
                record['collection'] = collection
            write_atomic_text(path, canonical(record))
        return self.profile(profile_id)

    def import_zip(self, content, name, schema_version, actor):
        from .customer_profile import collection_profile
        self.enabled()
        # Before Switch Version the caller supplies the selected WAR's schema. After a switch,
        # the Data samples form uses the current schema. The export format version is never used.
        if schema_version is None:
            schema_version = self.ready().get('schema_version')
        try:
            profile, collection = collection_profile(content, name, schema_version)
        except ProfileError as exc:
            raise EnvironmentError(str(exc), 'INVALID_CUSTOMER_ZIP') from exc
        return self.import_profile(profile, actor, collection=collection)

    def switch_profile(self, current):
        if not current or current.get('status') != 'RUNNING' or not JOB_ID.fullmatch(current.get('run_id', '')):
            return None
        request = read_yaml(contained(self.settings.path('runs'), current['run_id']) / 'request.yaml') or {}
        profile_id = request.get('sample_profile_id')
        if not profile_id:
            return None
        try:
            imported = self.profile(profile_id)
        except EnvironmentError:
            return {'run_id': current['run_id'], 'error': 'The customer ZIP profile linked to this switch is missing or invalid. Import the ZIP again.'}
        if imported['profile']['schema_version'] != current.get('schema_version'):
            return {'run_id': current['run_id'], 'error': 'The linked customer ZIP profile does not match the active schema. Import a matching ZIP again.'}
        return {'run_id': current['run_id'], 'imported': imported}

    def import_csv(self, content, name, actor):
        current = self.ready()
        try:
            profile = csv_profile(content, name, current.get('schema_version'))
        except ProfileError as exc:
            raise EnvironmentError(str(exc), 'INVALID_SAMPLE_PROFILE') from exc
        return self.import_profile(profile, actor)

    def get_job(self, job_id, include_log=True):
        directory = self.job_dir(job_id)
        state = read_yaml(directory / 'state.yaml')
        if not state:
            raise EnvironmentError('Sample job not found.', 'SAMPLE_JOB_NOT_FOUND', 404)
        if state['status'] in ('QUEUED', 'RUNNING') and not EnvironmentLock.busy(self.settings.path('lock')):
            state = {**state, 'status': 'INTERRUPTED', 'error': {'code': 'SAMPLE_INTERRUPTED',
                     'message': 'Job no longer holds its lock. Inspect retained staging DB/backups before retrying.'}}
        if include_log:
            path = directory / 'run.log'
            state['log'] = ''
            if path.exists():
                with path.open('rb') as source:
                    source.seek(max(0, path.stat().st_size - 65536))
                    state['log'] = source.read().decode('utf-8', errors='replace')
        return state

    def overview(self):
        enabled = self.settings.enabled and self.settings.operation_mode == 'switch_version'
        if not enabled:
            return {'enabled': False, 'ready': False, 'profiles': [], 'datasets': [], 'jobs': []}
        current = self.runtime.get_current_environment()
        profiles = []
        if self.profiles.exists():
            for path in sorted(self.profiles.glob('*.json'), key=lambda p: p.stat().st_mtime, reverse=True)[:100]:
                imported = read_yaml(path)
                profiles.append({k: imported[k] for k in ('id', 'imported_at')} | {
                    'profile': {k: imported['profile'][k] for k in ('name', 'schema_version')},
                    'table_count': len(imported['profile']['tables'])})
        jobs, datasets = [], []
        if self.root.exists():
            directories = sorted((p for p in self.root.iterdir() if p.is_dir() and JOB_ID.fullmatch(p.name)), reverse=True)
            for directory in directories[:100]:
                state = self.get_job(directory.name, include_log=False)
                jobs.append({k: v for k, v in state.items() if k != 'result'})
                data = read_yaml(directory / 'dataset.json')
                if data:
                    datasets.append({k: data[k] for k in ('id', 'database', 'status', 'created_at')} | {
                        'source': {k: data['source'][k] for k in ('signature', 'database', 'schema_version', 'war', 'run_id')},
                        'plan': {'profile': {k: data['plan']['profile'][k] for k in ('name', 'schema_version')}},
                        'published_baseline_id': data.get('published_baseline_id')})
        return {'enabled': True, 'ready': bool(current and current.get('status') == 'RUNNING'),
                'busy': EnvironmentLock.busy(self.settings.path('lock')), 'profiles': profiles,
                'datasets': datasets, 'jobs': jobs, 'switch_profile': self.switch_profile(current)}

    def begin(self, action, payload, actor):
        self.enabled()
        lock = EnvironmentLock(self.settings.path('lock')).acquire()
        try:
            current = self.ready()
            preview_input = None
            # Same SSH transport and same root identity as a normal switch. No new SSH permission is needed.
            actual = VersionSwitchService(self.settings, self.runner)._check_host()
            if actual.get('data_samples_protocol') != SAMPLE_PROTOCOL:
                raise EnvironmentError(f'Update host_runner.py, sample_runner.py, sample_profile.py and source_model.py together on the target host to protocol {SAMPLE_PROTOCOL} (host reports {actual.get("data_samples_protocol", 0)}).',
                                       'SAMPLE_HOST_UPDATE_REQUIRED', 503)
            if action == 'preview':
                imported = self.profile(payload['profile_id'])
                if imported['profile']['schema_version'] != current.get('schema_version'):
                    raise EnvironmentError('Imported profile does not match the active schema version.', 'SAMPLE_SCHEMA_VERSION_MISMATCH')
                original_profile_id = imported['id']
                # Old switch-linked inputs can predate a bundled model. Resolve a fresh,
                # immutable input for this new Preview; never rewrite old profiles/jobs.
                if attach_builtin_model(imported['profile']) is not imported['profile']:
                    imported = self.import_profile(imported['profile'], actor, collection=imported.get('collection'))
                preview_input = {'input_profile_id': original_profile_id, 'resolved_profile': {
                    'id': imported['id'], 'name': imported['profile']['name'],
                    'schema_version': imported['profile']['schema_version'],
                    'source_model': imported['profile'].get('source_model', {}).get('id')}}
                payload = {'profile': imported['profile'], 'scale': payload['scale'], 'seed': payload['seed']}
            elif action == 'build':
                preview = self.get_job(payload['preview_id'], False)
                if preview['status'] != 'SUCCESS' or preview.get('action') != 'preview' or preview['result']['plan']['issues']:
                    raise EnvironmentError('A successful preview without blockers is required.', 'SAMPLE_PREVIEW_REQUIRED', 409)
                if preview.get('sample_protocol') != SAMPLE_PROTOCOL:
                    raise EnvironmentError('Run a new Preview with the updated sampling helpers before Build.', 'SAMPLE_PREVIEW_OUTDATED', 409)
            elif action in ('validate', 'activate', 'publish'):
                dataset = read_yaml(self.job_dir(payload['dataset_id']) / 'dataset.json')
                if not dataset:
                    raise EnvironmentError('Dataset not found.', 'SAMPLE_DATASET_NOT_FOUND', 404)
            else:
                raise EnvironmentError('Invalid sample action.', 'INVALID_SAMPLE_ACTION')
            job_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S-') + uuid.uuid4().hex[:12]
            database = ('ct_ds_' + job_id.lower().replace('-', '_')) if action == 'build' else current['database']
            directory = self.job_dir(job_id)
            directory.mkdir(parents=True, mode=0o700)
            state = {'run_id': job_id, 'operation_mode': 'data_sample', 'action': action, 'actor': actor,
                     'sample_protocol': SAMPLE_PROTOCOL,
                     'status': 'QUEUED', 'working_database': database, 'created_at': now(), 'updated_at': now()}
            if preview_input:
                state.update(preview_input)
            request = {'action': action, 'payload': payload, 'state': state, 'recipe': {'working_database': database}}
            write_atomic_text(directory / 'host-request.json', canonical(request))
            write_atomic_text(directory / 'state.yaml', canonical(state))
            if os.name == 'posix':
                uid, gid = actual['uid'], actual['gid']
                # The directory tree is private, shared with the configured SSH user only.
                for path in (self.root, directory, *directory.iterdir()):
                    if path.is_symlink():
                        raise EnvironmentError('Invalid sample state path.', 'INVALID_PATH')
                    os.chown(path, uid, gid)
            return state, lock
        except BaseException:
            lock.release()
            raise

    def execute(self, state, lock):
        try:
            self.runner.call('run', state['run_id'])
        except Exception:
            # The host may continue after SSH disconnect. Never rewrite its state or release its host lock.
            logger.error('Data sample transport ended for job %s; inspect persisted job progress.', state['run_id'])
        finally:
            lock.release()
