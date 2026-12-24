"""Persistent backend orchestration for the separate masked-dump workflow."""
from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path
import uuid
from datetime import datetime, timezone

from .catalog import VersionCatalogService, digest
from .config import EnvironmentError, contained
from .masked_runner import MASKED_PROTOCOL, masked_fingerprint
from .state import EnvironmentLock, RuntimeStateService, now, read_yaml, write_atomic_text
from .version_switch import SSHHostRunner, VersionSwitchService
from .host_runner import RUN_ID

logger = logging.getLogger(__name__)


class MaskedDumpService:
    def __init__(self, settings, runner=None):
        self.settings = settings
        self.runner = runner or SSHHostRunner(settings)
        self.root = contained(settings.path('runs'), 'masked-dumps')
        self.runtime = RuntimeStateService(settings)

    def enabled(self):
        if not self.settings.enabled or self.settings.operation_mode != 'switch_version':
            raise EnvironmentError('Bật Environment Manager ở chế độ switch_version để tái tạo từ DB masking.', 'MASKED_DISABLED', 409)

    def job_dir(self, job_id):
        if not isinstance(job_id, str) or not RUN_ID.fullmatch(job_id):
            raise EnvironmentError('Invalid masked-dump job ID.', 'INVALID_RUN_ID')
        return contained(self.root, job_id)

    def get_environment(self, environment_id):
        value = read_yaml(self.job_dir(environment_id) / 'environment.json')
        if not value or value.get('id') != environment_id:
            raise EnvironmentError('Không tìm thấy môi trường masking.', 'MASKED_NOT_FOUND', 404)
        return value

    @staticmethod
    def public_environment(value):
        keys = ('id', 'name', 'filename', 'bytes', 'sha256', 'created_at', 'updated_at', 'database', 'status',
                'schema_version', 'summary', 'inventory', 'plan_job_id', 'plan_summary', 'plan_issues', 'plan_warnings',
                'last_job_id', 'last_error', 'war', 'built_at', 'activated_at', 'rolled_back_at', 'latest_validation',
                'application_url', 'build_started')
        return {k: value[k] for k in keys if k in value} | {'postgres': {k: v for k, v in value.get('postgres', {}).items()
                if k in ('postgres_major', 'source_version', 'dump_version')}}

    def get_job(self, job_id, include_log=True):
        directory = self.job_dir(job_id)
        value = read_yaml(directory / 'state.yaml')
        if not value:
            raise EnvironmentError('Không tìm thấy job masking.', 'MASKED_JOB_NOT_FOUND', 404)
        if value['status'] in ('QUEUED', 'RUNNING') and not EnvironmentLock.busy(self.settings.path('lock')):
            value = {**value, 'status': 'INTERRUPTED', 'error': {'code': 'MASKED_INTERRUPTED',
                'message': 'Job bị gián đoạn. Dữ liệu tạm được giữ lại; kiểm tra log trước khi thử lại.'}}
        if include_log:
            path = directory / 'run.log'
            if path.is_file():
                with path.open('rb') as source:
                    source.seek(max(0, path.stat().st_size - 65536))
                    value['log'] = source.read().decode('utf-8', errors='replace')
        return value

    def check_host(self):
        self.enabled()
        actual = VersionSwitchService(self.settings, self.runner)._check_host()
        capability = actual.get('masked_dumps') or {}
        if (not capability.get('enabled') or capability.get('protocol') != MASKED_PROTOCOL
                or capability.get('fingerprint') != masked_fingerprint(Path(__file__).parent)):
            raise EnvironmentError(capability.get('message') or 'Cập nhật đầy đủ host helper và bật masked_dumps trong host-switch.json.',
                                   'MASKED_HOST_UPDATE_REQUIRED', 503)
        return actual

    def overview(self, offset=0, check_host=False):
        enabled = self.settings.enabled and self.settings.operation_mode == 'switch_version'
        configuration_error, host = None, None
        if check_host and enabled:
            try:
                host = self.check_host()['masked_dumps']
            except EnvironmentError as exc:
                configuration_error = str(exc)
        current = self.runtime.get_current_environment() if self.settings.enabled else None
        directories = sorted((p for p in self.root.glob('*') if p.is_dir() and RUN_ID.fullmatch(p.name)), reverse=True) if self.root.exists() else []
        records = [read_yaml(p / 'environment.json') for p in directories if (p / 'environment.json').is_file()]
        records.sort(key=lambda e: (e['created_at'], e['id']), reverse=True)
        job_directories = [p for p in directories if (p / 'state.yaml').is_file()][:20]
        for item in records:
            item['is_active'] = bool(current and current.get('status') == 'RUNNING' and current.get('masked_environment_id') == item['id'])
        wars, catalog_error = [], None
        if enabled:
            try:
                catalog = VersionCatalogService(self.settings, wars_only=True)
                wars = [{'id': w.war_id, 'name': f'ConTrack {w.display_version} — {w.build_id}', 'schema': w.compatibility.database_schema}
                        for w in catalog.wars.values() if w.status == 'available']
            except EnvironmentError as exc:
                catalog_error = str(exc)
        return {'enabled': enabled, 'busy': EnvironmentLock.busy(self.settings.path('lock')),
            'configuration_error': configuration_error, 'catalog_error': catalog_error, 'host': host, 'max_upload_bytes': self.settings.masked_dump_max_bytes,
            'items': [self.public_environment(e) | {'is_active': e['is_active']} for e in records[offset:offset + 5]],
            'total': len(records), 'offset': offset, 'limit': 5, 'wars': wars,
            'jobs': [{k: v for k, v in self.get_job(p.name, False).items() if k not in ('result',)}
                     for p in job_directories]}

    def access(self, actual, directory):
        VersionSwitchService(self.settings, self.runner)._host_access(actual, directory)
        if os.name == 'posix':
            for path in [self.root, directory, *directory.iterdir()]:
                if path.is_symlink():
                    raise EnvironmentError('Invalid masked-dump storage path.', 'INVALID_PATH')
                os.chown(path, actual['uid'], actual['gid'])

    def enqueue(self, action, payload, actor, actual, lock, *, job_id=None):
        job_id = job_id or datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S-') + uuid.uuid4().hex[:12]
        directory = self.job_dir(job_id)
        directory.mkdir(parents=True, exist_ok=action == 'analyze', mode=0o700)
        environment = self.get_environment(payload['environment_id'])
        state = {'run_id': job_id, 'environment_id': environment['id'], 'operation_mode': 'masked_dump',
            'action': action, 'status': 'QUEUED', 'actor': actor, 'working_database': environment['database'],
            'created_at': now(), 'updated_at': now(), 'masked_fingerprint': masked_fingerprint(Path(__file__).parent)}
        request = {'action': action, 'payload': payload, 'state': state, 'recipe': {'working_database': environment['database']}}
        write_atomic_text(directory / 'host-request.json', json.dumps(request, ensure_ascii=False))
        write_atomic_text(directory / 'state.yaml', json.dumps(state, ensure_ascii=False))
        environment['last_job_id'] = job_id
        environment['updated_at'] = now()
        environment_directory = self.job_dir(environment['id'])
        write_atomic_text(environment_directory / 'environment.json', json.dumps(environment, ensure_ascii=False))
        self.access(actual, directory)
        if environment_directory != directory:
            self.access(actual, environment_directory)
        return state, lock

    def import_dump(self, source, filename, name, actor):
        self.enabled()
        if not name.strip():
            raise EnvironmentError('Nhập tên môi trường.', 'MASKED_NAME_REQUIRED')
        lock = EnvironmentLock(self.settings.path('lock')).acquire()
        directory = None
        try:
            actual = self.check_host()
            job_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S-') + uuid.uuid4().hex[:12]
            directory = self.job_dir(job_id)
            directory.mkdir(parents=True, mode=0o700)
            filename = filename.replace('\\', '/').rsplit('/', 1)[-1][:255]
            if not filename.lower().endswith('.dump'):
                raise EnvironmentError('Chọn PostgreSQL custom archive có đuôi .dump.', 'MASKED_INVALID_ARCHIVE')
            checksum, size = hashlib.sha256(), 0
            with (directory / 'input.dump').open('xb') as output:
                os.chmod(directory / 'input.dump', 0o600)
                while True:
                    block = source.read(1024 * 1024)
                    if not block:
                        break
                    if not size and block[:5] != b'PGDMP':
                        raise EnvironmentError('File không phải PostgreSQL custom dump (PGDMP). Không nhận H2 hoặc SQL text.', 'MASKED_INVALID_ARCHIVE')
                    size += len(block)
                    if size > self.settings.masked_dump_max_bytes:
                        raise EnvironmentError('File vượt giới hạn upload được quản trị viên cấu hình.', 'MASKED_UPLOAD_TOO_LARGE', 413)
                    output.write(block)
                    checksum.update(block)
                output.flush()
                os.fsync(output.fileno())
            if size < 5:
                raise EnvironmentError('File dump trống hoặc không hợp lệ.', 'MASKED_INVALID_ARCHIVE')
            value = {'id': job_id, 'name': name.strip(), 'filename': filename, 'bytes': size,
                'sha256': checksum.hexdigest(), 'database': 'ct_md_' + job_id.lower().replace('-', '_'),
                'status': 'IMPORTED', 'created_at': now(), 'actor': actor}
            write_atomic_text(directory / 'environment.json', json.dumps(value, ensure_ascii=False))
            return self.enqueue('analyze', {'environment_id': job_id}, actor, actual, lock, job_id=job_id)
        except BaseException:
            # Remove only the unfinished upload we just created, never a restored DB or another job.
            if directory and not (directory / 'state.yaml').exists():
                (directory / 'input.dump').unlink(missing_ok=True)
            lock.release()
            raise

    def begin(self, action, payload, actor):
        self.enabled()
        payload = dict(payload)
        lock = EnvironmentLock(self.settings.path('lock')).acquire()
        try:
            actual = self.check_host()
            environment = self.get_environment(payload['environment_id'])
            if action == 'plan':
                payload['repository_mode'] = payload.get('repository_mode', 'preserve')
                if payload['repository_mode'] not in ('preserve', 'github_to_svn'):
                    raise EnvironmentError('Chọn chế độ repository hợp lệ.', 'MASKED_REPOSITORY_MODE_INVALID')
                if environment['status'] not in ('ANALYZED', 'PLANNED', 'BLOCKED', 'BUILD_FAILED') or environment.get('build_started'):
                    raise EnvironmentError('Môi trường đã bắt đầu tạo. Thử lại job tạo hiện tại hoặc nhập dump thành môi trường mới.', 'MASKED_NOT_READY', 409)
            elif action == 'prepare':
                if environment['status'] not in ('PLANNED', 'BUILD_FAILED') or environment.get('plan_job_id') != payload['plan_id']:
                    raise EnvironmentError('Xem kế hoạch hợp lệ trước khi tạo môi trường.', 'MASKED_PLAN_REQUIRED', 409)
                plan = read_yaml(self.job_dir(payload['plan_id']) / 'plan.json')
                if not plan or plan['issues']:
                    raise EnvironmentError('Kế hoạch còn lỗi cần xử lý.', 'MASKED_PLAN_BLOCKED', 409)
                catalog = VersionCatalogService(self.settings, wars_only=True)
                war = catalog._available(catalog.wars, payload.pop('war_id'), 'WAR')
                if environment.get('schema_version') and environment['schema_version'] != war.compatibility.database_schema:
                    raise EnvironmentError('WAR không tương thích schema đã đọc từ DB.', 'SCHEMA_MISMATCH')
                source = catalog.artifact_path(war, war.war_id)
                if source.name != actual['war_filename']:
                    raise EnvironmentError('Tên WAR phải khớp war_filename của host runner.', 'WAR_FILENAME_MISMATCH')
                payload['war'] = {'id': war.war_id, 'schema': war.compatibility.database_schema,
                    'file': source.relative_to(self.settings.root.resolve()).as_posix(), 'sha256': digest(source)}
            elif action in ('activate', 'rollback'):
                current = self.runtime.get_current_environment()
                if current and current.get('status') in ('UNKNOWN', 'SWITCHING'):
                    raise EnvironmentError('Khôi phục deployment đang gián đoạn trước khi kích hoạt.', 'MASKED_PREVIOUS_SWITCH_UNCERTAIN', 409)
                if action == 'activate' and (environment['status'] not in ('READY', 'ACTIVE')
                        or current and current.get('status') == 'RUNNING' and current.get('masked_environment_id') == environment['id']):
                    raise EnvironmentError('Môi trường chưa tạo và kiểm tra thành công.', 'MASKED_NOT_READY', 409)
                if action == 'rollback' and (environment['status'] != 'ACTIVE' or not current or current.get('masked_environment_id') != environment['id']):
                    raise EnvironmentError('Môi trường này không còn đang được sử dụng.', 'MASKED_ROLLBACK_UNAVAILABLE', 409)
                path = self.settings.path('current') / 'version.yaml'
                payload['current_signature'] = digest(path) if path.exists() else None
            else:
                raise EnvironmentError('Invalid masked-dump action.', 'INVALID_REQUEST')
            return self.enqueue(action, payload, actor, actual, lock)
        except BaseException:
            lock.release()
            raise

    def detail(self, environment_id):
        value = self.get_environment(environment_id)
        result = self.public_environment(value)
        current = self.runtime.get_current_environment() if self.settings.enabled else None
        result['is_active'] = bool(current and current.get('status') == 'RUNNING' and current.get('masked_environment_id') == value['id'])
        if value.get('plan_job_id'):
            from .masked_runner import MaskedRunner
            plan = read_yaml(self.job_dir(value['plan_job_id']) / 'plan.json')
            if plan:
                result['plan'] = MaskedRunner.plan_view(plan)
        if value.get('last_job_id'):
            result['job'] = self.get_job(value['last_job_id'])
        return result

    def execute(self, state, lock):
        try:
            self.runner.call('run', state['run_id'])
        except Exception:
            logger.error('Masked-dump transport ended for job %s; inspect persisted progress.', state['run_id'])
        finally:
            lock.release()
