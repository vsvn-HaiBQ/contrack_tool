"""Host jobs for masked PostgreSQL archives and paired synthetic SVN repositories."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
from types import SimpleNamespace
from urllib.parse import urlsplit
import xml.etree.ElementTree as ET
import errno
import subprocess
import ipaddress

if __package__:
    from .host_runner import RUN_ID, RunnerError, atomic, health_diagnostic, inside, save_json, sha256, stamp
    from .masked_database import ADMIN, APP_USER, MaskedDatabase, MaskedRestoreError
    from .masked_repository import MaskedSVNError, SVNRepositories, digest, make_repository_plan, public_base, repository_compatible_version, repository_demo_account, scope_key
    from .sample_profile import literal, qi
    from .sample_runner import SampleRunner
else:
    from host_runner import RUN_ID, RunnerError, atomic, health_diagnostic, inside, save_json, sha256, stamp
    from masked_database import ADMIN, APP_USER, MaskedDatabase, MaskedRestoreError
    from masked_repository import MaskedSVNError, SVNRepositories, digest, make_repository_plan, public_base, repository_compatible_version, repository_demo_account, scope_key
    from sample_profile import literal, qi
    from sample_runner import SampleRunner

MASKED_PROTOCOL = 1
HELPERS = ('host_runner.py', 'masked_runner.py', 'masked_database.py', 'masked_repository.py', 'masked_fixtures.py',
           'sample_runner.py', 'sample_profile.py', 'source_model.py')
ERRORS = {
    'MASKED_DISABLED': 'Enable masked_dumps in the host configuration.',
    'MASKED_HOST_UPDATE_REQUIRED': 'Update the backend image and the complete host helper set together.',
    'MASKED_REPOSITORY_CONFIG_INVALID': 'Configure an externally reachable svn:// URL and the managed repository directory.',
    'MASKED_REPOSITORY_MODE_INVALID': 'Choose preserve or the explicit GitHub-to-SVN demo conversion and review a fresh plan.',
    'MASKED_DATABASE_CONFIG_INVALID': 'Configure PostgreSQL 16/17 and a locally available matching Docker image.',
    'MASKED_DATABASE_ENDPOINT_INVALID': 'Cannot resolve a valid IPv4 address on the dedicated internal bridge. Check Docker network identity, subnet and host bridge access; no external network was attached.',
    'MASKED_POSTGRES_VERSION_UNSUPPORTED': 'The archive needs a newer PostgreSQL/pg_restore version. Configure a matching image.',
    'MASKED_DOCKER_UNAVAILABLE': 'The SSH runner user cannot contact the Docker daemon. Check that Docker is running and this user has Docker access.',
    'MASKED_POSTGRES_IMAGE_MISSING': 'The configured PostgreSQL image is not available locally. An administrator must pull/load that exact image on the Linux host before importing again.',
    'MASKED_ARCHIVE_LIST_FAILED': 'pg_restore could not read the archive in the configured image, or the inspection container could not start. Check dump/pg_restore compatibility and Docker on the host.',
    'MASKED_ARCHIVE_LIST_TIMEOUT': 'Reading archive contents exceeded 300 seconds. Check Docker and the archive storage on the Linux host.',
    'MASKED_ARCHIVE_HEADER_INVALID': 'The archive has an empty or unrecognized PostgreSQL version header. Check the exporter and pg_restore output; no version was guessed.',
    'MASKED_COMMAND_TIMEOUT': 'A host command timed out. Inspect this job step and Docker/host resources before importing again.',
    'MASKED_STORAGE_PERMISSION_DENIED': 'The SSH runner cannot read/write a required job or runtime file. Check its UID/GID and filesystem permissions.',
    'MASKED_STORAGE_FULL': 'A host filesystem has run out of space or quota. Check the job directory, temporary storage and Docker storage.',
    'MASKED_STORAGE_READ_ONLY': 'A required host filesystem is read-only. Check the managed root and temporary storage mounts.',
    'MASKED_FILE_NOT_FOUND': 'A required host file or executable is missing. Check this job step and the host helper/dependency installation.',
    'MASKED_OUTPUT_ENCODING_INVALID': 'A host command returned non-UTF-8 output. Check the dump encoding and SSH host locale.',
    'MASKED_DATABASE_RESTORE_FAILED': 'pg_restore or its container failed. The administrator can inspect this job\'s private restore.stderr.log; the staging database remains unactivated.',
    'MASKED_RESTORE_EXTENSION_MISSING': 'The PostgreSQL image is missing an extension/library required by the dump. Use an image with the required compatible extension installed.',
    'MASKED_RESTORE_COLLATION_MISSING': 'The dump requires a collation/locale unavailable in this Linux PostgreSQL image. Review source/target collation compatibility.',
    'MASKED_RESTORE_ROLE_MISSING': 'A database policy or other dump object references a PostgreSQL role absent in the isolated instance. Review role dependencies before restore.',
    'MASKED_RESTORE_FOREIGN_KEY_INVALID': 'The masked dump contains rows that violate a foreign key. Correct the masking so parent/child keys remain consistent; constraints were not disabled.',
    'MASKED_RESTORE_DUPLICATE_KEY': 'The masked dump contains duplicate values for a primary/unique key. Correct the masking or export; rows were not silently dropped.',
    'MASKED_RESTORE_NOT_NULL_INVALID': 'The masked dump contains NULL in a required column. Correct the masking/export for this schema.',
    'MASKED_RESTORE_CHECK_INVALID': 'A masked value violates a database CHECK constraint. Correct the source data or masking rules.',
    'MASKED_RESTORE_VALUE_INVALID': 'A masked value cannot be converted to the required PostgreSQL type/enum. Inspect the private restore diagnostic.',
    'MASKED_RESTORE_VERSION_INCOMPATIBLE': 'The dump contains settings or archive features unsupported by the target PostgreSQL/pg_restore version.',
    'MASKED_RESTORE_SCHEMA_MISSING': 'The dump refers to a missing table/schema. Verify that the export includes its required schema and dependencies.',
    'MASKED_RESTORE_OBJECT_EXISTS': 'A schema object already exists in the fresh database. Inspect the dump creation options and target template before retrying.',
    'MASKED_RESTORE_PERMISSION_DENIED': 'PostgreSQL rejected an operation for insufficient privileges. Inspect the private restore diagnostic and the required object permissions.',
    'MASKED_RESTORE_ARCHIVE_DAMAGED': 'pg_restore could not read/decompress the archive completely. Verify file size/checksum and export/copy it again if damaged.',
    'MASKED_RESTORE_CONNECTION_LOST': 'The connection to the isolated PostgreSQL instance was lost during restore. Inspect its container status, memory limits and PostgreSQL logs.',
    'MASKED_RESTORE_STORAGE_FULL': 'PostgreSQL ran out of disk space/quota during restore. Check Docker volume and temporary/shared-memory storage.',
    'MASKED_FULL_DUMP_REQUIRED': 'Supply a PostgreSQL custom dump containing both schema and table data.',
    'MASKED_CONTRACK_SCHEMA_UNSUPPORTED': 'The restored DB does not contain the required ConTrack public schema.',
    'MASKED_PLAN_BLOCKED': 'Resolve the mapping/template issues shown in the plan before creating the environment.',
    'MASKED_PLAN_CHANGED': 'The staged DB or repository settings changed. Review a fresh plan before the first build; if creation already started, import the dump as a new environment.',
    'MASKED_REPOSITORY_CONFLICT': 'This environment already has a different SVN layout. Import the dump as a new environment; existing repository history was retained.',
    'MASKED_ALREADY_ACTIVE': 'This environment is already active.',
    'MASKED_SCOPE_INVALID': 'Select existing project/branch destinations from this restored database.',
    'MASKED_NOT_READY': 'Create and validate this environment before activating it.',
    'MASKED_SOURCE_CHANGED': 'The active environment changed. Refresh before retrying.',
    'MASKED_REPOSITORY_ENDPOINT_MISMATCH': 'The demo SVN URL does not reach the repository created for this environment. Check svnserve root, address and port.',
    'MASKED_SVN_OPERATION_FAILED': 'Check SVN tools, svnserve, filesystem access and the demo URL. Customer repositories were not contacted.',
    'MASKED_SVN_FORMAT_UNSUPPORTED': 'The SVN reader does not support this repository filesystem format (E160043). Compare host svnadmin and Docker svnserve versions; use a server that supports the existing repository format. Keep the repository, URL and plan unchanged when retrying; do not edit db/format or run svnadmin upgrade to force compatibility.',
    'MASKED_SVN_CONNECTION_REFUSED': 'The demo SVN endpoint refused the connection. Check svnserve service, listening address/port and firewall on the Linux host.',
    'MASKED_SVN_NAME_RESOLUTION_FAILED': 'The host cannot resolve the demo SVN hostname. Check masked_dumps.public_url and host DNS.',
    'MASKED_SVN_CONNECTION_TIMEOUT': 'The demo SVN connection timed out. Check the configured address, routing and firewall.',
    'MASKED_SVN_AUTHENTICATION_FAILED': 'Demo SVN rejected authentication or authorization. Check svnserve.conf, anonymous read access and demo account configuration.',
    'MASKED_SVN_AUTH_CONFIGURATION_CONFLICT': 'Existing SVN authentication is custom or invalid. Review it before applying the managed demo account; custom access rules were retained.',
    'MASKED_SVN_AUTH_OWNER_MISMATCH': 'Run SVN account setup as the SSH runner user owning this repository, so its private configuration remains readable.',
    'MASKED_SVN_PERMISSION_DENIED': 'SVN could not access a repository or file. Check permissions for both the SSH runner user and svnserve service user, including parent directories.',
    'MASKED_SVN_STORAGE_FULL': 'SVN storage is full or over quota. Check available space and inodes on the repository filesystem.',
    'MASKED_SVN_REPOSITORY_UNAVAILABLE': 'The demo URL does not expose an accessible SVN repository. Check svnserve --root, the environment/repository suffix and filesystem permissions.',
    'MASKED_SVN_PATH_NOT_FOUND': 'SVN could not find a repository or file path. Check the failed stage, svnserve --root and the full demo URL from the plan.',
    'MASKED_REPOSITORY_CONTENT_CHANGED': 'A demo repository file changed after preparation. Create a fresh environment.',
    'MASKED_REPOSITORY_CHANGED': 'The paired repository changed after validation. Create a fresh environment.',
    'MASKED_DATABASE_CHANGED': 'The staged database changed after validation. Review and build a fresh environment.',
    'MASKED_JDBC_UNSUPPORTED': 'Configure readable JDBC URL, username and password properties/attributes for activation.',
    'MASKED_INVENTORY_LIMIT_EXCEEDED': 'This scope exceeds a configured inventory limit. Select a smaller branch or adjust the administrator limit.',
    'MASKED_ROLLBACK_UNAVAILABLE': 'The active deployment no longer matches this activation. Its backups were retained.',
    'MASKED_PREVIOUS_SWITCH_UNCERTAIN': 'Inspect and recover the interrupted deployment before activating another environment.',
    'MASKED_FILE_TIMESTAMP_UNSUPPORTED': 'file.created_at must be a writable PostgreSQL date/timestamp column.',
}


def failure_details(exc):
    """Fixed diagnostics only: exception text/argv/stderr may contain credentials or row values."""
    code = exc.code if isinstance(exc, RunnerError) else 'MASKED_OPERATION_FAILED'
    detail = {'exception_type': type(exc).__name__}
    if isinstance(exc, MaskedRestoreError):
        detail['restore'] = exc.restore_diagnostic
    if isinstance(exc, MaskedSVNError):
        detail['svn'] = dict(exc.svn_diagnostic)
    if isinstance(exc, subprocess.TimeoutExpired):
        code = 'MASKED_COMMAND_TIMEOUT'
        if type(exc.timeout) in (int, float) and 0 < exc.timeout <= 86400:
            detail['timeout_seconds'] = exc.timeout
    elif isinstance(exc, UnicodeError):
        code = 'MASKED_OUTPUT_ENCODING_INVALID'
    elif isinstance(exc, OSError):
        code = {errno.EACCES: 'MASKED_STORAGE_PERMISSION_DENIED', errno.EPERM: 'MASKED_STORAGE_PERMISSION_DENIED',
                errno.ENOSPC: 'MASKED_STORAGE_FULL', getattr(errno, 'EDQUOT', -1): 'MASKED_STORAGE_FULL',
                errno.EROFS: 'MASKED_STORAGE_READ_ONLY', errno.ENOENT: 'MASKED_FILE_NOT_FOUND'}.get(exc.errno, code)
        if exc.errno in errno.errorcode:
            detail['os_error'] = errno.errorcode[exc.errno]
    return code, detail


def masked_fingerprint(directory):
    try:
        return digest({name: hashlib.sha256((Path(directory) / name).read_text(encoding='utf-8-sig').encode()).hexdigest()
                       for name in HELPERS})
    except (OSError, UnicodeError):
        return None


def capabilities(config):
    value = config.get('masked_dumps', {})
    if not isinstance(value, dict) or not value.get('enabled'):
        return {'enabled': False, 'message': 'Quản trị viên cần bật masked_dumps trong host-switch.json.'}
    try:
        public_base(value.get('public_url', ''))
        repository_compatible_version(value)
        repository_demo_account(value)
        limit = value.get('max_files', 10000)
        if type(limit) is not int or not 1 <= limit <= 100000:
            raise ValueError()
        if value.get('postgres_major', 16) not in (16, 17):
            raise ValueError()
        application = value.get('application_url')
        if application:
            parsed = urlsplit(application)
            if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password:
                raise ValueError()
        if not all(shutil.which(tool) for tool in ('svn', 'svnadmin', 'svnlook', 'docker')):
            raise ValueError()
        if not masked_fingerprint(Path(__file__).parent):
            raise ValueError()
    except (RunnerError, ValueError, TypeError):
        return {'enabled': False, 'message': 'Kiểm tra bộ host helper, Docker, svn/svnadmin/svnlook và masked_dumps.public_url.'}
    return {'enabled': True, 'protocol': MASKED_PROTOCOL, 'fingerprint': masked_fingerprint(Path(__file__).parent),
            'public_url': value['public_url'], 'postgres_major': value.get('postgres_major', 16),
            'max_files': value.get('max_files', 10000)}


def _property(text, key, value):
    pattern = re.compile(r'^(\s*' + re.escape(key) + r'\s*[=:]\s*)([^\r\n]*)(\r?)$', re.M)
    found = list(pattern.finditer(text))
    if len(found) != 1 or found[0][2].endswith('\\'):
        raise RunnerError('MASKED_JDBC_UNSUPPORTED')
    return pattern.sub(lambda m: m[1] + value + m[3], text, count=1)


def demo_jdbc(original, jdbc, port, database, password, *, host='127.0.0.1'):
    """Keep unrelated configuration intact; replace credentials and URL as one staged file."""
    try:
        host = str(ipaddress.IPv4Address(host))
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError()
    except (ValueError, TypeError) as exc:
        raise RunnerError('MASKED_DATABASE_ENDPOINT_INVALID') from exc
    url = f'jdbc:postgresql://{host}:{port}/{database}?ApplicationName=ConTrackDemo&sslmode=disable'
    if jdbc['format'] == 'properties':
        key = jdbc['property']
        prefix = key[:-4] if key.endswith('.url') else ''
        user = jdbc.get('user_property') or (prefix + '.username' if prefix else '')
        secret = jdbc.get('password_property') or (prefix + '.password' if prefix else '')
        if not user or not secret:
            raise RunnerError('MASKED_JDBC_UNSUPPORTED')
        for name, value in ((key, url), (user, APP_USER), (secret, password)):
            original = _property(original, name, value)
        return original
    if jdbc['format'] == 'xml_resource':
        root = ET.fromstring(original)
        matches = [n for n in root.iter('Resource') if n.get('name') == jdbc['resource_name']]
        if len(matches) != 1 or not all(k in matches[0].attrib for k in ('url', 'username', 'password')):
            raise RunnerError('MASKED_JDBC_UNSUPPORTED')
        node = matches[0]
        node.set('url', url)
        node.set('username', APP_USER)
        node.set('password', password)
        # Preserve the rest of the document, including comments and unrelated Resources.
        from xml.sax.saxutils import quoteattr
        tags = list(re.finditer(r'''<Resource\b(?:[^>"']|"[^"]*"|'[^']*')*>''', original))
        selected = []
        for tag in tags:
            fragment = tag[0].rstrip()
            item = ET.fromstring(fragment if fragment.endswith('/>') else fragment[:-1] + '/>')
            if item.get('name') == jdbc['resource_name']:
                selected.append(tag)
        if len(selected) != 1:
            raise RunnerError('MASKED_JDBC_UNSUPPORTED')
        tag = selected[0]
        content = tag[0]
        for key, value in (('url', url), ('username', APP_USER), ('password', password)):
            content = re.sub(r'''\b''' + key + r'''\s*=\s*(["'])(.*?)\1''', lambda _m: key + '=' + quoteattr(value), content, count=1, flags=re.S)
        return original[:tag.start()] + content + original[tag.end():]
    raise RunnerError('MASKED_JDBC_UNSUPPORTED')


class MaskedRunner:
    def __init__(self, host):
        self.h, self.root = host, host.root
        self.jobs = inside(inside(host.root, host.layout['runs']), 'masked-dumps')
        self.config = host.config.get('masked_dumps', {})

    def job(self, job_id):
        if not isinstance(job_id, str) or not RUN_ID.fullmatch(job_id):
            raise RunnerError('INVALID_RUN_ID')
        return inside(self.jobs, job_id)

    @staticmethod
    def read(path):
        return json.loads(path.read_text(encoding='utf-8'))

    def environment(self, environment_id):
        directory = self.job(environment_id)
        value = self.read(directory / 'environment.json')
        expected = 'ct_md_' + environment_id.lower().replace('-', '_')
        if value.get('id') != environment_id or value.get('database') != expected:
            raise RunnerError('MASKED_DATABASE_IDENTITY_INVALID')
        return directory, value

    def database(self, directory, environment):
        return MaskedDatabase(self.h, directory, environment)

    def audit(self, db, metadata, scopes):
        adapter = SimpleNamespace(root=self.root, layout=self.h.layout, pg={'container': db.container, 'user': ADMIN},
            pg_command=db.pg_command, config={'data_samples': {'tree_files_query_mode': self.config.get('tree_files_query_mode', 'unknown')}})
        inspector = SampleRunner(adapter)
        plan = {'tables': [{'schema': 'public', 'name': 'tree', 'scope_targets': [{'where': s} for s in scopes]}]}
        reports = inspector.audit_tree_files(db.database, plan, {t['schema'] + '.' + t['name']: t for t in metadata})
        issues = []
        if len(reports) != len(scopes):
            issues.append('The tree-files response could not be audited for every selected project/branch.')
        for report in reports:
            if report['blocking']:
                issues.append('tree-files has duplicate product UUIDs, conflicting mappings or unverified tag semantics in '
                              + json.dumps(report.get('where'), ensure_ascii=False) + '. No tag rows were removed.')
        checks = [
            ('branch → project', 'branch', 'project', ('project_id',)),
            ('file → branch', 'file', 'branch', ('project_id', 'branch_uuid')),
            ('file → repository_setting', 'file', 'repository_setting', ('project_id', 'repository_uuid')),
            ('product → file', 'product', 'file', ('project_id', 'branch_uuid', 'file_uuid')),
            ('tree → product', 'tree', 'product', ('project_id', 'branch_uuid', 'product_uuid'))]
        for name, child, parent, keys in checks:
            meaningful = " AND c.product_uuid IS NOT NULL AND c.product_uuid::text NOT IN ('','0')" if child == 'tree' else ''
            query = 'SELECT count(*) FROM public.' + qi(child) + ' c WHERE ' + db.scope_sql(scopes, 'c') + meaningful
            query += ' AND NOT EXISTS(SELECT 1 FROM public.' + qi(parent) + ' p WHERE '
            query += ' AND '.join('p.' + qi(k) + '::text=c.' + qi(k) + '::text' for k in keys) + ')'
            count = int(db.sql(query))
            if count:
                issues.append(name + ': ' + str(count) + ' orphan rows in the selected scope; masking may have broken a key relationship.')
        return {'tree_files': reports, 'issues': issues, 'client_test': 'NOT_TESTED', 'parse_jump': 'NOT_VERIFIED'}

    @staticmethod
    def plan_inventory(db, metadata, scopes, repository_mode='preserve'):
        return db.inventory(metadata, scopes, include_binding_flags=repository_mode == 'github_to_svn')

    def plan(self, db, metadata, scopes, environment, repository_mode='preserve'):
        inventory = self.plan_inventory(db, metadata, scopes, repository_mode)
        plan = make_repository_plan(inventory, scopes, self.config['public_url'], environment['id'],
                                    max_files=self.config.get('max_files', 10000), repository_mode=repository_mode)
        audit = self.audit(db, metadata, scopes)
        plan['issues'] = sorted(set([*plan['issues'], *audit['issues']]))
        plan['audit'] = audit
        plan['schema_signature'] = self.schema_signature(metadata)
        plan['signature'] = digest(plan)
        return plan

    @staticmethod
    def schema_signature(metadata):
        return digest([{k: v for k, v in t.items() if k not in ('bytes', 'count')} for t in metadata])

    def apply_mapping(self, db, metadata, plan, reports, log):
        tables = {t['name']: t for t in metadata if t['schema'] == 'public'}
        statements = ['BEGIN']
        # Quarantine every source URL, including repositories outside the selected demo scope.
        for repo in plan['repositories']:
            uri = repo['target_url'] if repo['selected'] else 'https://unprepared.invalid/' + plan['environment_id'] + '/' + repo['key']
            target_type = repo.get('target_type', repo.get('repository'))
            updates = 'repository_uri=' + literal(uri)
            if repo.get('converted') and repo['selected']:
                updates += ',repository=' + literal(target_type)
            statements.append('UPDATE public.repository_setting SET ' + updates
                + ' WHERE project_id::text=' + literal(repo['project_id']) + ' AND repository_uuid::text=' + literal(repo['repository_uuid']))
        by_repo = {r['repository_key']: r for r in reports}
        file_columns = {c['name'] for c in tables['file']['columns']}
        for node in plan['nodes']:
            report = by_repo[node['repository_key']]
            file = next(f for f in report['files'] if f['path'] == node['path'])
            for ref in node['references']:
                where = ' AND '.join(qi(k) + '::text=' + literal(v) for k, v in ref.items())
                updates = ['revision=' + str(file['revision'])]
                if 'hash_commit' in file_columns:
                    nullable = next(c for c in tables['file']['columns'] if c['name'] == 'hash_commit')['nullable']
                    updates.append('hash_commit=NULL' if nullable else "hash_commit=''")
                if 'changed_by_repository' in file_columns:
                    updates.append('changed_by_repository=FALSE')
                # SVN GetFileInfo initially reports an empty file hash. Parsed product hashes are untouched.
                if 'file_hash' in file_columns:
                    updates.append("file_hash=''")
                statements.append('UPDATE public.file SET ' + ','.join(updates) + ' WHERE ' + where)
        for binding in plan['bindings']:
            where = ' AND '.join(qi(k) + '::text=' + literal(binding[k]) for k in ('project_id', 'branch_uuid', 'repository_uuid'))
            updates = ['base_revision=' + literal(str(by_repo[binding['repository_key']]['revision']))]
            if binding.get('converted'):
                updates.append('branch_in_reporitory_path=' + literal(binding['path']))
                binding_columns = {c['name'] for c in tables['branch_in_repository']['columns']}
                if 'is_branch_tag' in binding_columns:
                    updates.append('is_branch_tag=FALSE')
                if binding.get('is_branch_tag') is True and 'is_direct_push_prohibition' in binding_columns:
                    updates.append('is_direct_push_prohibition=TRUE')
            statements.append('UPDATE public.branch_in_repository SET ' + ','.join(updates) + ' WHERE ' + where)
        timestamp = literal(stamp())
        if 'updated_at' in file_columns and next(c for c in tables['file']['columns'] if c['name'] == 'updated_at')['type'] in ('date', 'timestamp', 'timestamptz'):
            timestamp = 'CASE WHEN ' + db.valid_timestamp('updated_at') + ' THEN updated_at ELSE ' + timestamp + '::timestamptz END'
        statements.append('UPDATE public.file SET created_at=' + timestamp + ' WHERE ' + db.scope_sql(plan['scopes']) + ' AND NOT ' + db.valid_timestamp('created_at'))
        statements.append('COMMIT')
        db.sql(';\n'.join(statements))
        log('mapping', 'Updated staging repository types/URLs, branch paths, actual SVN revisions and missing selected file timestamps. Business IDs, tag snapshot rows and parsed product data retained.')

    def validate(self, db, environment, plan, *, initial=False):
        # Re-resolve the same labelled container/network in case Docker restarted it.
        environment['postgres'].update(db.connection_info())
        metadata = db.metadata()
        if self.schema_signature(metadata) != plan['schema_signature']:
            raise RunnerError('MASKED_DATABASE_CHANGED')
        audit = self.audit(db, metadata, plan['scopes'])
        if audit['issues']:
            raise RunnerError('MASKED_DATABASE_CHANGED')
        current = self.plan_inventory(db, metadata, plan['scopes'], plan.get('repository_mode', 'preserve'))
        if any(not f['created_at_valid'] for f in current['files']):
            raise RunnerError('MASKED_DATABASE_CHANGED')
        for repo in plan['repositories']:
            expected = repo['target_url'] if repo['selected'] else 'https://unprepared.invalid/' + plan['environment_id'] + '/' + repo['key']
            if db.sql('SELECT EXISTS(SELECT 1 FROM public.repository_setting WHERE project_id::text='
                + literal(repo['project_id']) + ' AND repository_uuid::text=' + literal(repo['repository_uuid'])
                + ' AND (repository_uri IS DISTINCT FROM ' + literal(expected)
                + (' OR repository IS DISTINCT FROM ' + literal(repo.get('target_type', repo.get('repository')))
                   if repo['selected'] else '') + '))') == 't':
                raise RunnerError('MASKED_DATABASE_CHANGED')
        signature = digest(current)
        if not initial and environment.get('built_inventory_signature') != signature:
            raise RunnerError('MASKED_DATABASE_CHANGED')
        SVNRepositories(self.root, self.config).validate(plan, environment['repository_report'])
        return {'status': 'PASSED', 'checked_at': stamp(), 'inventory_signature': signature,
                'database': True, 'repository': True, 'tree_files': audit['tree_files'],
                'client_test': 'NOT_TESTED', 'parse_jump': 'NOT_VERIFIED'}

    def health_host(self, environment):
        host = copy.copy(self.h)
        host.pg = {'container': 'ct-md-' + environment['id'].lower(), 'user': ADMIN}
        return host

    def restore_previous(self, directory, log):
        backup = inside(directory, 'backup')
        saved = self.read(backup / 'deployment.json')
        self.h.stop()
        if saved.get('files_changed'):
            atomic(self.h.jdbc, (backup / 'jdbc.original').read_bytes(), saved['jdbc_mode'])
            if saved['had_war']:
                self.h.replace_war(backup / 'previous.war', self.h.target)
            else:
                self.h.target.unlink(missing_ok=True)
            if self.h.exploded.exists():
                self.h.exploded.rename(inside(directory, 'discarded-exploded-' + str(len(list(directory.glob('discarded-exploded-*'))))))
            if (backup / 'exploded').exists():
                (backup / 'exploded').rename(self.h.exploded)
        for name in saved['parallel']:
            source = inside(backup / 'parallel-webapps', name)
            if source.exists():
                if inside(self.h.webapps, name).exists():
                    raise RunnerError('MASKED_ROLLBACK_UNAVAILABLE')
                source.rename(inside(self.h.webapps, name))
        if saved['was_running']:
            self.h.command(self.h.config['start_command'], timeout=120)
            self.h.health()
        current = inside(self.root, self.h.layout['current'])
        for name in ('version.yaml', 'run-id'):
            previous = backup / name
            if previous.exists():
                atomic(current / name, previous.read_bytes())
            else:
                (current / name).unlink(missing_ok=True)
        log('rollback', 'Previous JDBC, WAR and deployment state restored. Previous repository URLs are in the restored DB connection.')

    def activate(self, directory, environment, log):
        if environment.get('status') not in ('READY', 'ACTIVE'):
            raise RunnerError('MASKED_NOT_READY')
        target_dir = self.job(environment['id'])
        plan = self.read(target_dir / 'built-plan.json')
        db = self.database(target_dir, environment)
        environment['latest_validation'] = self.validate(db, environment, plan)
        recipe = environment['war']
        war = inside(inside(self.root, self.h.layout['wars']), Path(recipe['file']).relative_to(self.h.layout['wars']).as_posix())
        if war.name != self.h.filename or sha256(war) != recipe['sha256']:
            raise RunnerError('ARTIFACT_MISMATCH')
        current = inside(self.root, self.h.layout['current'])
        current.mkdir(parents=True, exist_ok=True, mode=0o700)
        state_path = current / 'version.yaml'
        if state_path.exists():
            previous = self.read(state_path)
            if previous.get('status') in ('UNKNOWN', 'SWITCHING'):
                raise RunnerError('MASKED_PREVIOUS_SWITCH_UNCERTAIN')
            if previous.get('status') == 'RUNNING' and previous.get('masked_environment_id') == environment['id']:
                raise RunnerError('MASKED_ALREADY_ACTIVE')
        expected = directory / 'expected-current.json'
        if expected.exists() and self.read(expected)['signature'] != self.current_signature():
            raise RunnerError('MASKED_SOURCE_CHANGED')
        credentials = self.read(target_dir / 'credentials.json')
        staged = demo_jdbc(self.h.jdbc.read_text(encoding='utf-8'), self.h.config['jdbc'], environment['postgres']['port'],
                           environment['database'], credentials['application_password'],
                           host=environment['postgres'].get('host', '127.0.0.1'))
        backup = inside(directory, 'backup')
        backup.mkdir(mode=0o700)
        saved = {'was_running': self.h.running(), 'had_war': self.h.target.exists(),
                 'jdbc_mode': self.h.jdbc.stat().st_mode & 0o777, 'parallel': []}
        atomic(backup / 'jdbc.original', self.h.jdbc.read_bytes())
        if saved['had_war']:
            shutil.copyfile(self.h.target, backup / 'previous.war')
            os.chmod(backup / 'previous.war', 0o600)
        for name in ('version.yaml', 'run-id'):
            if (current / name).exists():
                atomic(backup / name, (current / name).read_bytes())
        save_json(backup / 'deployment.json', saved)
        touched = False
        try:
            save_json(state_path, {'status': 'SWITCHING', 'operation_mode': 'masked_dump', 'attempt_run_id': directory.name})
            touched = True
            log('server_stop', 'Stopping the shared Tomcat for activation.')
            self.h.stop()
            saved['files_changed'] = True
            save_json(backup / 'deployment.json', saved)
            for item in self.h.parallel_apps():
                dest = backup / 'parallel-webapps'
                dest.mkdir(exist_ok=True, mode=0o700)
                item.rename(dest / item.name)
                saved['parallel'].append(item.name)
                save_json(backup / 'deployment.json', saved)
            if self.h.exploded.exists():
                self.h.exploded.rename(backup / 'exploded')
            atomic(self.h.jdbc, staged.encode(), saved['jdbc_mode'])
            self.h.replace_war(war, self.h.target)
            log('server_start', 'Starting ConTrack with the paired demo database and repositories.')
            self.h.command(self.h.config['start_command'], timeout=120)
            log('health_check', 'Checking application HTTP readiness and its connection to the restored database.')
            self.health_host(environment).health(environment['database'])
            environment['latest_validation'].update(status='PASSED', checked_at=stamp(), application_health=True)
            if self.h.jdbc.read_bytes() != staged.encode():
                raise RunnerError('JDBC_CHANGED_DURING_SWITCH')
            active = {'status': 'RUNNING', 'operation_mode': 'masked_dump', 'run_id': directory.name,
                'masked_environment_id': environment['id'], 'display_name': environment['name'],
                'war': recipe['id'], 'schema_version': recipe['schema'], 'database': environment['database'],
                'database_baseline': 'masked:' + environment['filename'], 'repository': 'paired demo SVN',
                'checked_at': stamp(), 'schema_verified': environment.get('schema_version') == recipe['schema']}
            save_json(state_path, active)
            atomic(current / 'run-id', (directory.name + '\n').encode())
            environment.update(status='ACTIVE', activated_at=stamp(), activation_job_id=directory.name,
                application_url=self.config.get('application_url'), active_signature=self.current_signature(),
                active_jdbc_sha256=sha256(self.h.jdbc), active_war_sha256=sha256(self.h.target))
            return {'status': 'ACTIVE', 'environment_id': environment['id']}
        except Exception:
            if touched:
                try:
                    self.restore_previous(directory, log)
                    environment['status'] = 'READY'
                except Exception:
                    environment['status'] = 'UNCERTAIN'
                    save_json(state_path, {'status': 'UNKNOWN', 'operation_mode': 'masked_dump', 'attempt_run_id': directory.name})
                    log('rollback', 'FAILED. Inspect backups before retrying activation.')
            raise

    def current_signature(self):
        current = inside(inside(self.root, self.h.layout['current']), 'version.yaml')
        return hashlib.sha256(current.read_bytes()).hexdigest() if current.exists() else None

    def execute(self, directory, request, state):
        environment = None
        def persist():
            state['updated_at'] = stamp()
            save_json(directory / 'state.yaml', state)
            if environment:
                environment['updated_at'] = stamp()
                environment['last_job_id'] = directory.name
                save_json(self.job(environment['id']) / 'environment.json', environment)
        def log(step, message):
            state['step'] = step
            persist()
            with (directory / 'run.log').open('a', encoding='utf-8') as output:
                os.chmod(directory / 'run.log', 0o600)
                output.write(f'{stamp()} [{step}] {message}\n')
        try:
            if not self.config.get('enabled'):
                raise RunnerError('MASKED_DISABLED')
            if state.get('masked_fingerprint') != masked_fingerprint(Path(__file__).parent):
                raise RunnerError('MASKED_HOST_UPDATE_REQUIRED')
            state['status'] = 'RUNNING'
            target_dir, environment = self.environment(request['payload']['environment_id'])
            if state.get('environment_id') != environment['id'] or state.get('working_database') != environment['database']:
                raise RunnerError('INVALID_REQUEST')
            db = self.database(target_dir, environment)
            action = request['action']
            log(action, 'Started')
            if action == 'analyze':
                archive = inside(target_dir, 'input.dump')
                with archive.open('rb') as source:
                    magic = source.read(5)
                if sha256(archive) != environment['sha256'] or magic != b'PGDMP':
                    raise RunnerError('ARTIFACT_MISMATCH')
                log('archive_check', 'Checking PostgreSQL custom archive metadata.')
                db.restore(archive, log)
                if sha256(archive) != environment['sha256']:
                    raise RunnerError('ARTIFACT_MISMATCH')
                override = self.config.get('post_restore_sql_file')
                if override:
                    log('database_overrides', 'Applying the administrator-managed post-restore SQL to the staging database.')
                    script = Path(override)
                    if not script.is_absolute() or not script.is_file():
                        raise RunnerError('MASKED_DATABASE_CONFIG_INVALID')
                    db.sql(script.read_text(encoding='utf-8'))
                    environment['post_restore_sha256'] = sha256(script)
                log('analyze', 'Inspecting ConTrack schema, projects, branches and repository types.')
                metadata = db.metadata()
                inventory = db.inventory(metadata, [])
                version = db.sql('BEGIN READ ONLY; SELECT * FROM (' + self.h.schema_query + ') AS ct_schema; COMMIT;') if self.h.schema_query else None
                if version and not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,59}', version):
                    raise RunnerError('SCHEMA_MISMATCH')
                environment.update(status='ANALYZED', schema_version=version, inventory={k: inventory[k] for k in ('projects', 'scopes', 'repositories')},
                    summary={'projects': len(inventory['projects']), 'branches': len(inventory['scopes']),
                             'repositories': len(inventory['repositories']), 'files': int(db.sql('SELECT count(*) FROM public.file'))})
                state['result'] = {'environment_id': environment['id'], 'status': 'ANALYZED'}
            elif action == 'plan':
                if environment['status'] not in ('ANALYZED', 'PLANNED', 'BLOCKED', 'BUILD_FAILED'):
                    raise RunnerError('MASKED_NOT_READY')
                if environment.get('build_started'):
                    raise RunnerError('MASKED_NOT_READY')
                scopes = request['payload']['scopes']
                metadata = db.metadata()
                plan = self.plan(db, metadata, scopes, environment, request['payload'].get('repository_mode', 'preserve'))
                save_json(directory / 'plan.json', plan)
                environment.update(status='BLOCKED' if plan['issues'] else 'PLANNED', plan_job_id=directory.name,
                    plan_summary=plan['summary'], plan_issues=plan['issues'], plan_warnings=plan['warnings'])
                state['result'] = {'environment_id': environment['id'], 'plan_id': directory.name, 'plan': self.plan_view(plan)}
            elif action == 'prepare':
                if environment['status'] not in ('PLANNED', 'BUILD_FAILED'):
                    raise RunnerError('MASKED_NOT_READY')
                plan = self.read(self.job(request['payload']['plan_id']) / 'plan.json')
                if plan['environment_id'] != environment['id'] or plan['issues']:
                    raise RunnerError('MASKED_PLAN_BLOCKED')
                mapping_path = target_dir / 'mapping-applied.json'
                if not mapping_path.exists():
                    fresh = self.plan(db, db.metadata(), plan['scopes'], environment, plan.get('repository_mode', 'preserve'))
                    if fresh['signature'] != plan['signature']:
                        raise RunnerError('MASKED_PLAN_CHANGED')
                elif self.read(mapping_path)['plan_signature'] != plan['signature']:
                    raise RunnerError('MASKED_PLAN_CHANGED')
                environment['build_started'] = True
                environment.update(status='BUILDING', war=request['payload']['war'])
                log('repository', 'Creating isolated SVN repositories and valid synthetic documents.')
                reports = SVNRepositories(self.root, self.config).provision(target_dir, plan, log)
                environment['repository_report'] = reports
                if not mapping_path.exists():
                    log('mapping', 'Applying the reviewed repository mapping to the restored database.')
                    self.apply_mapping(db, db.metadata(), plan, reports, log)
                    save_json(mapping_path, {'plan_signature': plan['signature'], 'inventory_signature': digest(self.plan_inventory(db, db.metadata(), plan['scopes'], plan.get('repository_mode', 'preserve')))})
                elif self.read(mapping_path)['inventory_signature'] != digest(self.plan_inventory(db, db.metadata(), plan['scopes'], plan.get('repository_mode', 'preserve'))):
                    raise RunnerError('MASKED_DATABASE_CHANGED')
                # Freeze the actual post-build schema before granting ownership and checking readiness.
                plan['schema_signature'] = self.schema_signature(db.metadata())
                save_json(target_dir / 'built-plan.json', plan)
                log('validate', 'Checking scoped DB relationships, tree-files projections, timestamps and physical repository files.')
                report = self.validate(db, environment, plan, initial=True)
                db.grant_app_ownership()
                db.sql('ANALYZE')
                environment.update(status='READY', built_at=stamp(), latest_validation=report,
                    built_inventory_signature=report['inventory_signature'])
                state['result'] = {'environment_id': environment['id'], 'status': 'READY'}
            elif action == 'activate':
                # The expected state is captured by the backend under the common environment lock.
                save_json(directory / 'expected-current.json', {'signature': request['payload'].get('current_signature')})
                state['result'] = self.activate(directory, environment, log)
            elif action == 'rollback':
                current = inside(inside(self.root, self.h.layout['current']), 'version.yaml')
                if (environment.get('status') != 'ACTIVE' or not current.exists()
                        or self.current_signature() != environment.get('active_signature')
                        or sha256(self.h.jdbc) != environment.get('active_jdbc_sha256')
                        or not self.h.target.exists() or sha256(self.h.target) != environment.get('active_war_sha256')):
                    raise RunnerError('MASKED_ROLLBACK_UNAVAILABLE')
                self.restore_previous(self.job(environment['activation_job_id']), log)
                environment.update(status='READY', rolled_back_at=stamp())
                state['result'] = {'environment_id': environment['id'], 'status': 'READY'}
            else:
                raise RunnerError('INVALID_REQUEST')
            state.update(status='SUCCESS', completed_at=stamp())
            environment.pop('last_error', None)
            log(action, 'Completed')
        except Exception as exc:
            code, diagnostic = failure_details(exc)
            if isinstance(exc, MaskedSVNError):
                try:
                    atomic(directory / 'svn.stderr.log', exc.stderr, 0o600)
                    diagnostic['svn']['private_log'] = 'svn.stderr.log'
                    save_json(directory / 'svn-diagnostic.json', diagnostic['svn'])
                except OSError:
                    pass  # Keep the SVN failure even when diagnostic storage is unavailable.
            field = (' Field: ' + exc.field + '.') if isinstance(exc, RunnerError) and exc.field and re.fullmatch(r'[A-Za-z0-9_.]{1,100}', exc.field) else ''
            state.update(status='FAILED', completed_at=stamp(), error={'code': code,
                'message': ERRORS.get(code, 'Check this job, Docker resources, dump compatibility and host configuration.') + field + health_diagnostic(exc),
                **diagnostic})
            if environment:
                if request['action'] == 'prepare' and environment['status'] != 'READY':
                    environment['status'] = 'BUILD_FAILED'
                    environment['latest_validation'] = {'status': 'FAILED', 'checked_at': stamp(), 'code': code}
                elif request['action'] == 'analyze':
                    environment['status'] = 'FAILED'
                elif request['action'] == 'rollback' and code != 'MASKED_ROLLBACK_UNAVAILABLE':
                    environment['status'] = 'UNCERTAIN'
                if request['action'] == 'activate':
                    environment['latest_validation'] = {'status': 'FAILED', 'checked_at': stamp(), 'code': code}
                environment['last_error'] = state['error']
            log(diagnostic.get('svn', {}).get('stage', state.get('step', 'failed')), 'FAILED ' + code + ' ' + json.dumps(diagnostic, sort_keys=True)
                + '; isolated DB/repository resources and backups retained.')
        persist()
        return {'ok': state['status'] == 'SUCCESS', 'code': (state.get('error') or {}).get('code', 'MASKED_OPERATION_FAILED')}

    @staticmethod
    def plan_view(plan):
        return {k: plan[k] for k in ('environment_id', 'signature', 'scopes', 'summary', 'issues', 'warnings', 'repositories')} | {
            'repository_mode': plan.get('repository_mode', 'preserve'),
            'bindings': [{k: b.get(k) for k in ('project_id', 'branch_uuid', 'repository_uuid', 'repository_key', 'source_path', 'path', 'converted', 'is_branch_tag')} for b in plan['bindings']],
            'files': [{k: n[k] for k in ('repository_key', 'path', 'file_uuid', 'bytes')} for n in plan['nodes'][:100]],
            'file_preview_limit': 100, 'audit': plan['audit']}
