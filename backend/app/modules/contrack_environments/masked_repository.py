"""Non-executable repository plans and isolated SVN materialization for masked dumps."""
from __future__ import annotations

import hashlib
import configparser
import json
import os
from pathlib import Path
import re
import subprocess
import shutil
import uuid
from urllib.parse import quote, urlsplit
import xml.etree.ElementTree as ET

if __package__:
    from .host_runner import RunnerError, atomic, inside, save_json, sha256
    from .masked_fixtures import FIXTURE_VERSION, SUPPORTED, collision_key, document, relative_path
else:
    from host_runner import RunnerError, atomic, inside, save_json, sha256
    from masked_fixtures import FIXTURE_VERSION, SUPPORTED, collision_key, document, relative_path


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def scope_key(row):
    return str(row.get('project_id', '')), str(row.get('branch_uuid', ''))


def repository_key(row):
    return str(row.get('project_id', '')), str(row.get('repository_uuid', ''))


def repository_compatible_version(config):
    value = config.get('svn_compatible_version')
    if value not in (None, '', '1.9'):
        raise RunnerError('MASKED_REPOSITORY_CONFIG_INVALID', field='masked_dumps.svn_compatible_version')
    return value or None


DEFAULT_SVN_DEMO_USERNAME = 'demo'
DEFAULT_SVN_DEMO_PASSWORD = 'ConTrackDemo@2026!'
DEMO_AUTH_MARKER = 'contrack-demo-auth.json'
DEMO_PASSWD = 'contrack-demo.passwd'
DEMO_AUTHZ = 'contrack-demo.authz'
READ_ONLY_GENERAL = {'anon-access': 'read', 'auth-access': 'none'}
DEMO_GENERAL = {'anon-access': 'read', 'auth-access': 'write',
                'password-db': DEMO_PASSWD, 'authz-db': DEMO_AUTHZ}


def repository_demo_account(config):
    # An explicit administrator-managed password DB retains its existing policy.
    if config.get('svn_password_file'):
        return None
    value = config.get('svn_demo_account', {})
    if not isinstance(value, dict) or set(value) - {'enabled', 'username', 'password'}:
        raise RunnerError('MASKED_REPOSITORY_CONFIG_INVALID', field='masked_dumps.svn_demo_account')
    enabled = value.get('enabled', True)
    if type(enabled) is not bool:
        raise RunnerError('MASKED_REPOSITORY_CONFIG_INVALID', field='masked_dumps.svn_demo_account.enabled')
    if not enabled:
        return None
    username = value.get('username', DEFAULT_SVN_DEMO_USERNAME)
    password = value.get('password', DEFAULT_SVN_DEMO_PASSWORD)
    if not isinstance(username, str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,64}', username):
        raise RunnerError('MASKED_REPOSITORY_CONFIG_INVALID', field='masked_dumps.svn_demo_account.username')
    if (not isinstance(password, str) or not password or password != password.strip()
            or any(ord(c) < 32 or ord(c) == 127 for c in password)):
        raise RunnerError('MASKED_REPOSITORY_CONFIG_INVALID', field='masked_dumps.svn_demo_account.password')
    return username, password


class MaskedSVNError(RunnerError):
    """Expose fixed diagnostics only; raw SVN errors can contain paths or credentials."""
    def __init__(self, args, stderr, returncode):
        text = stderr.decode('utf-8', errors='replace')
        message = text.lower()
        codes = sorted(set(re.findall(r'^svn(?:admin|look)?:\s*([EW]\d{6}):', text, flags=re.M)))
        category = 'OPERATION_FAILED'
        for name, phrases in (
            ('CONNECTION_REFUSED', ('connection refused', 'actively refused')),
            ('NAME_RESOLUTION_FAILED', ('name or service not known', 'temporary failure in name resolution', 'no such host is known', 'could not resolve hostname')),
            ('CONNECTION_TIMEOUT', ('connection timed out', 'operation timed out')),
            ('AUTHENTICATION_FAILED', ('authentication failed', 'authorization failed', 'not authorized', 'no more credentials', 'no access allowed')),
            ('PERMISSION_DENIED', ('permission denied', 'access is denied')),
            ('STORAGE_FULL', ('no space left on device', 'disk quota exceeded')),
            ('REPOSITORY_UNAVAILABLE', ('no repository found', 'unable to open repository', 'could not open the requested svn filesystem')),
            ('PATH_NOT_FOUND', ('non-existent in revision', 'path not found', 'does not exist', 'not found', 'no such file or directory')),
        ):
            if any(phrase in message for phrase in phrases):
                category = name
                break
        # SVN_ERR_FS_UNSUPPORTED_FORMAT is more specific than the surrounding
        # "unable to open repository" errors and is independent of server locale.
        if 'E160043' in codes:
            category = 'FORMAT_UNSUPPORTED'
        super().__init__('MASKED_SVN_' + category)
        self.stderr = stderr[-65536:]
        self.svn_diagnostic = {
            'category': category,
            'tool': args[0] if args[0] in ('svn', 'svnadmin', 'svnlook') else 'unknown',
            'operation': args[1] if len(args) > 1 and args[1] in ('create', 'youngest', 'import', 'info', 'cat') else 'unknown',
            'access': 'network' if any(str(a).startswith('svn://') for a in args) else 'local',
            'exit_code': returncode,
            'svn_codes': codes[:10],
        }


def public_base(value):
    uri = urlsplit(value)
    if (uri.scheme != 'svn' or not uri.hostname or uri.username or uri.password or uri.query or uri.fragment
            or uri.hostname.lower() == 'localhost' or uri.hostname.startswith('127.') or uri.hostname == '::1'
            or any(ord(c) < 33 for c in value) or '..' in uri.path.split('/')):
        raise RunnerError('MASKED_REPOSITORY_CONFIG_INVALID')
    return value.rstrip('/')


def make_repository_plan(inventory, scopes, base_url, environment_id, *, max_files=10000, repository_mode='preserve'):
    if repository_mode not in ('preserve', 'github_to_svn'):
        raise RunnerError('MASKED_REPOSITORY_MODE_INVALID')
    base_url = public_base(base_url)
    selected = {scope_key(s) for s in scopes}
    available = {scope_key(s) for s in inventory['scopes']}
    if not selected or not selected.issubset(available) or len(scopes) != len(selected):
        raise RunnerError('MASKED_SCOPE_INVALID')
    issues, warnings, repositories, nodes, bindings = [], [], [], {}, []
    repo_index = {}
    for repo in inventory['repositories']:
        key = repository_key(repo)
        if key in repo_index:
            issues.append('Duplicate repository_setting identity: ' + str(key))
            continue
        target = 'repo-' + digest(key)[:20]
        source_type = repo.get('repository')
        target_type = 'Subversion' if repository_mode == 'github_to_svn' and source_type == 'GitHub' else source_type
        item = {**repo, 'key': target, 'source_type': source_type, 'target_type': target_type,
                'converted': target_type != source_type, 'target_url': base_url + '/' + environment_id + '/' + target,
                'selected': False, 'files': 0}
        repo_index[key] = item
        repositories.append(item)
    branch_map = {}
    for binding in inventory['bindings']:
        if scope_key(binding) not in selected:
            continue
        key = (*scope_key(binding), str(binding.get('repository_uuid', '')))
        branch_map.setdefault(key, []).append(binding)
    for key, choices in sorted(branch_map.items()):
        if len(choices) != 1:
            issues.append('Ambiguous branch_in_repository mapping: ' + str(key) + '; rows were retained.')
            continue
        source = choices[0]
        repo = repo_index.get(repository_key(source))
        if not repo:
            issues.append('branch_in_repository references a missing repository: ' + str(key))
            continue
        repo['selected'] = True
        if repo['target_type'] != 'Subversion':
            issues.append('Unsupported repository type for ' + repo['key'] + ': ' + str(repo.get('repository')))
        try:
            source_path = source.get('branch_in_reporitory_path')
            if repo['converted']:
                if source.get('is_branch_tag') not in (None, True, False):
                    raise ValueError('is_branch_tag must be a boolean for GitHub conversion.')
                if not isinstance(source_path, str) or not source_path.strip():
                    raise ValueError('A GitHub branch/tag reference is required; no default branch is guessed.')
                tag = source.get('is_branch_tag') is True or source_path.startswith('refs/tags/')
                ref = source_path[len('refs/heads/'):] if source_path.startswith('refs/heads/') else source_path[len('refs/tags/'):] if source_path.startswith('refs/tags/') else source_path
                path = ('tags/' if tag else 'branches/') + relative_path(ref)
            else:
                path = relative_path(source_path, folder=True)
        except ValueError as exc:
            issues.append('Invalid branch path for ' + repo['key'] + ': ' + str(exc))
            continue
        bindings.append({**source, 'path': path, 'source_path': source_path,
                         'converted': repo['converted'], 'repository_key': repo['key']})
    binding_index = {(*scope_key(b), str(b.get('repository_uuid', ''))): b for b in bindings}
    files = [f for f in inventory['files'] if scope_key(f) in selected]
    if len(files) > max_files:
        issues.append(f'Selected scope exceeds the configured {max_files} file limit.')
    repaired_timestamps = 0
    seen_file_ids = set()
    for file in files:
        file_key = (*scope_key(file), str(file.get('file_uuid', '')))
        if file_key in seen_file_ids:
            issues.append('Duplicate file identity: ' + str(file_key))
            continue
        seen_file_ids.add(file_key)
        key = (*scope_key(file), str(file.get('repository_uuid', '')))
        binding = binding_index.get(key)
        if not binding:
            issues.append('File has no unique branch/repository mapping: ' + str(file_key))
            continue
        try:
            path = relative_path(file.get('repository_path'))
        except ValueError as exc:
            issues.append('Invalid file path for ' + str(file_key) + ': ' + str(exc))
            continue
        if Path(path).suffix.lower() not in SUPPORTED:
            issues.append('No valid demo document template: ' + path)
            continue
        target_path = '/'.join(p for p in (binding['path'], path) if p)
        node_key = binding['repository_key'] + '/' + collision_key(target_path)
        # One physical file can contain multiple logical products. Never allocate by tree row.
        labels = ['File ID: ' + str(file['file_uuid'])]
        data = document(path, labels)
        node = nodes.get(node_key)
        ref = {k: file[k] for k in ('project_id', 'branch_uuid', 'file_uuid', 'repository_uuid')}
        if node:
            if node['path'] != target_path or node['file_uuid'] != file['file_uuid'] or node['sha256'] != hashlib.sha256(data).hexdigest():
                issues.append('Conflicting physical file mapping: ' + binding['repository_key'] + '/' + target_path)
                continue
            node['references'].append(ref)
        else:
            nodes[node_key] = {'repository_key': binding['repository_key'], 'path': target_path, 'file_path': path,
                'file_uuid': file['file_uuid'], 'labels': labels, 'sha256': hashlib.sha256(data).hexdigest(),
                'bytes': len(data), 'references': [ref]}
        if not file.get('created_at_valid', False):
            repaired_timestamps += 1
    # File-vs-directory and Windows case/normalization conflicts, including empty branch roots.
    node_paths = {(n['repository_key'], collision_key(n['path'])) for n in nodes.values()}
    directory_spellings = {}
    for key, path in [*((n['repository_key'], n['path']) for n in nodes.values()),
                       *((b['repository_key'], b['path'] + '/__branch__') for b in bindings if b['path'])]:
        parts = path.split('/')
        for i in range(1, len(parts)):
            parent = '/'.join(parts[:i])
            identity = key, collision_key(parent)
            if identity in node_paths:
                issues.append('A file is also required as a directory: ' + key + '/' + parent)
            if identity in directory_spellings and directory_spellings[identity] != parent:
                issues.append('Conflicting directory case/Unicode spelling: ' + key + '/' + parent)
            directory_spellings[identity] = parent
    omitted = len(available - selected)
    if omitted:
        warnings.append(f'{omitted} branches remain in the restored DB without prepared demo files. Only selected scopes are ready for testing.')
    if repaired_timestamps:
        warnings.append(f'{repaired_timestamps} selected file.created_at values will be repaired; valid source timestamps are retained.')
    converted = sum(r['converted'] and r['selected'] for r in repositories)
    if converted:
        warnings += [f'{converted} selected GitHub repositories will become Subversion in the staging DB. Repository types are shared within a project; unselected branches are not prepared.',
            'GitHub refs become SVN branches/<ref> or tags/<ref> folders. File/base revisions use the actual SVN revision and Git file commit hashes are cleared.',
            'Git tag checkout flags are disabled for converted bindings; existing read-only intent is retained. Tag/user_tag/tree snapshot rows and business UUIDs are not deleted or remapped.',
            'Git commits, tags and their original history cannot be replayed in the synthetic SVN repository. Use a fresh client working copy for the converted repository.']
    warnings += ['Document contents are synthetic. Original contents and SVN history are unavailable.',
                 'Parsing rules, product XML, element positions and parsed hashes are retained. Parse/jump compatibility requires a ConTrack client test.',
                 'All customer repository URLs are replaced in the staging DB. Unprepared repositories use an unreachable .invalid address.']
    plan = {'environment_id': environment_id, 'fixture_version': FIXTURE_VERSION, 'scopes': scopes, 'repository_mode': repository_mode,
        'repositories': repositories, 'bindings': bindings, 'nodes': sorted(nodes.values(), key=lambda n: (n['repository_key'], n['path'])),
        'issues': sorted(set(issues)), 'warnings': warnings,
        'summary': {'branches': len(selected), 'repositories': sum(r['selected'] for r in repositories),
                    'file_records': len(files), 'physical_files': len(nodes), 'timestamp_repairs': repaired_timestamps,
                    'unprepared_branches': omitted, 'converted_repositories': converted}}
    plan['signature'] = digest({'inventory': inventory, 'plan': plan})
    return plan


class SVNRepositories:
    def __init__(self, root, config, command=None):
        self.root, self.config = root, config
        self.compatible_version = repository_compatible_version(config)
        repository_demo_account(config)
        self.storage = inside(root, config.get('repositories_root', 'runtime/repositories/masked-dumps'))
        forbidden = [root / p for p in ('catalog', 'runs', 'runtime/server', 'runtime/current', 'runtime/databases')]
        if any(self.storage.resolve().is_relative_to(p.resolve()) or p.resolve().is_relative_to(self.storage.resolve()) for p in forbidden):
            raise RunnerError('MASKED_REPOSITORY_CONFIG_INVALID')
        self.command = command or self._command

    @staticmethod
    def _command(args):
        environment = dict(os.environ)
        if os.name == 'posix':
            # Forced SSH commands can otherwise inherit the C locale and reject Japanese paths.
            environment['LC_ALL'] = 'C.UTF-8'
        result = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=1800, check=False, env=environment)
        if result.returncode:
            raise MaskedSVNError(args, result.stderr, result.returncode)
        return result.stdout

    def _run(self, args, stage):
        try:
            return self.command(args)
        except MaskedSVNError as exc:
            exc.svn_diagnostic['stage'] = stage
            raise

    def configure_auth(self, path, *, new=False):
        """Account files stay inside conf/, so host/Docker mount prefixes may differ.

        Only our own auth files or the previous anonymous/read-only tool default
        are updated on reuse. Never replace an administrator's custom auth policy.
        """
        conf = inside(path, 'conf')
        server_conf = inside(conf, 'svnserve.conf')
        marker = inside(conf, DEMO_AUTH_MARKER)
        passwd = self.config.get('svn_password_file')
        if passwd:
            password_path = Path(passwd)
            if not password_path.is_absolute() or not password_path.is_file() or any(c in passwd for c in '\r\n'):
                raise RunnerError('MASKED_REPOSITORY_CONFIG_INVALID')
            if marker.exists():
                raise RunnerError('MASKED_SVN_AUTH_CONFIGURATION_CONFLICT')
            if new:
                atomic(server_conf, ('[general]\nanon-access = read\nauth-access = write\npassword-db = ' + str(password_path) + '\n').encode(), 0o600)
            return {'mode': 'external', 'changed': new}
        account = repository_demo_account(self.config)
        if not new:
            parser = configparser.ConfigParser(interpolation=None)
            try:
                parser.read_string(server_conf.read_text(encoding='utf-8-sig'))
                general = dict(parser.items('general', raw=True))
                managed = json.loads(marker.read_text()) if marker.exists() else None
            except (configparser.Error, ValueError, UnicodeError):
                raise RunnerError('MASKED_SVN_AUTH_CONFIGURATION_CONFLICT') from None
            expected = DEMO_GENERAL if isinstance(managed, dict) and managed.get('mode') == 'demo' else READ_ONLY_GENERAL
            if (parser.sections() != ['general'] or general != expected
                    or managed is not None and (not isinstance(managed, dict) or managed.get('version') != 1
                                               or managed.get('mode') not in ('demo', 'disabled'))):
                return {'mode': 'custom', 'changed': False}
            if os.name == 'posix' and path.stat().st_uid != os.geteuid():
                raise RunnerError('MASKED_SVN_AUTH_OWNER_MISMATCH')
        mode = 'demo' if account else 'disabled'
        desired = {
            'svnserve.conf': ('[general]\n' + ''.join(k + ' = ' + v + '\n' for k, v in (DEMO_GENERAL if account else READ_ONLY_GENERAL).items())).encode(),
            DEMO_AUTH_MARKER: json.dumps({'version': 1, 'mode': mode, 'username': account[0] if account else None}).encode(),
        }
        if account:
            username, password = account
            desired[DEMO_PASSWD] = ('[users]\n' + username + ' = ' + password + '\n').encode()
            desired[DEMO_AUTHZ] = ('[/]\n* = r\n' + username + ' = rw\n').encode()
        targets = {name: inside(conf, name) for name in desired}
        if all(file.is_file() and file.read_bytes() == desired[name] for name, file in targets.items()):
            return {'mode': mode, 'username': account[0] if account else None, 'changed': False}
        if not new:
            backups = inside(conf, '.contrack-demo-auth-backups')
            backups.mkdir(mode=0o700, exist_ok=True)
            backup = inside(backups, uuid.uuid4().hex)
            backup.mkdir(mode=0o700)
            for name in ('svnserve.conf', DEMO_PASSWD, DEMO_AUTHZ, DEMO_AUTH_MARKER):
                original = inside(conf, name)
                if original.is_file():
                    shutil.copy2(original, backup / name)
                    os.chmod(backup / name, 0o600)
        # Publish the access policy after the password and authorization files.
        for name in (DEMO_PASSWD, DEMO_AUTHZ, 'svnserve.conf', DEMO_AUTH_MARKER):
            if name in desired:
                atomic(targets[name], desired[name], 0o600)
        return {'mode': mode, 'username': account[0] if account else None, 'changed': True}

    def provision(self, directory, plan, log):
        target = inside(self.storage, plan['environment_id'])
        target.mkdir(parents=True, exist_ok=True, mode=0o755)
        local = inside(directory, 'repository-content')
        local.mkdir(exist_ok=True, mode=0o700)
        reports = []
        for repo in plan['repositories']:
            if not repo['selected']:
                continue
            key = repo['key']
            log('repository_files', key + ': preparing synthetic document files.')
            path, content = inside(target, key), inside(local, key)
            content.mkdir(exist_ok=True, mode=0o700)
            expected = [n for n in plan['nodes'] if n['repository_key'] == key]
            for branch in (b for b in plan['bindings'] if b['repository_key'] == key):
                if branch['path']:
                    inside(content, branch['path']).mkdir(parents=True, exist_ok=True)
            for node in expected:
                file = inside(content, node['path'])
                file.parent.mkdir(parents=True, exist_ok=True)
                atomic(file, document(node['file_path'], node['labels']), 0o644)
                if sha256(file) != node['sha256']:
                    raise RunnerError('MASKED_FIXTURE_CHANGED')
            marker = inside(target, key + '.json')
            identity = {'plan_signature': plan['signature'], 'repository_key': key}
            if marker.exists():
                if json.loads(marker.read_text()) != identity:
                    raise RunnerError('MASKED_REPOSITORY_CONFLICT')
            elif path.exists():
                raise RunnerError('MASKED_REPOSITORY_CONFLICT')
            else:
                # Marker is outside the SVN repository and records ownership before first creation.
                save_json(marker, identity)
            new_repository = not path.exists()
            if new_repository:
                log('repository_create', key + ': creating the local SVN repository.')
                args = ['svnadmin', 'create', str(path)]
                if self.compatible_version:
                    args += ['--compatible-version', self.compatible_version]
                # Reader compatibility changes storage only, not plan URLs/content/IDs.
                self._run(args, 'repository_create')
            auth = self.configure_auth(path, new=new_repository)
            log('repository_auth', key + ': SVN authentication policy ready (' + auth['mode'] + ').')
            log('repository_revision', key + ': reading the local repository revision.')
            youngest = self._run(['svnlook', 'youngest', str(path)], 'repository_revision').decode().strip()
            if youngest == '0' and (expected or any(b['path'] for b in plan['bindings'] if b['repository_key'] == key)):
                log('repository_import', key + ': importing demo files into the local repository.')
                self._run(['svn', 'import', str(content), path.as_uri(), '--non-interactive', '--no-ignore',
                           '--no-auto-props', '-m', 'ConTrack synthetic demo ' + plan['environment_id']], 'repository_import')
            report = self.inspect_repository(path, repo['target_url'], expected, log=log)
            reports.append({'repository_key': key, **report})
            log('repository', key + ': ' + str(len(expected)) + ' physical files verified.')
        return reports

    def inspect_repository(self, path, public_url, expected, *, log=None):
        # A literal trailing @ disambiguates filenames containing SVN peg-revision syntax.
        if log:
            log('repository_local_info', path.name + ': checking local repository identity.')
        local = ET.fromstring(self._run(['svn', 'info', '--xml', '--non-interactive', path.as_uri() + '@'], 'repository_local_info'))
        if log:
            log('repository_endpoint', path.name + ': checking the configured demo SVN URL through svnserve.')
        remote = ET.fromstring(self._run(['svn', 'info', '--xml', '--non-interactive', public_url + '@'], 'repository_endpoint'))
        uuid = local.findtext('.//repository/uuid')
        if not uuid or remote.findtext('.//repository/uuid') != uuid:
            raise RunnerError('MASKED_REPOSITORY_ENDPOINT_MISMATCH')
        revision = self._run(['svnlook', 'youngest', str(path)], 'repository_revision').decode().strip()
        if log:
            log('repository_verify_files', path.name + ': checking demo file bytes and published paths.')
        files = []
        for node in expected:
            data = self._run(['svnlook', 'cat', str(path), node['path']], 'repository_file_read')
            if hashlib.sha256(data).hexdigest() != node['sha256']:
                raise RunnerError('MASKED_REPOSITORY_CONTENT_CHANGED')
            url = public_url + '/' + '/'.join(quote(p, safe='') for p in node['path'].split('/'))
            info = ET.fromstring(self._run(['svn', 'info', '--xml', '--non-interactive', url + '@'], 'repository_file_info'))
            entry = info.find('entry')
            commit = info.find('.//commit')
            if entry is None or entry.get('kind') != 'file' or commit is None:
                raise RunnerError('MASKED_REPOSITORY_FILE_MISSING')
            files.append({'path': node['path'], 'revision': int(commit.get('revision')), 'sha256': node['sha256']})
        return {'uuid': uuid, 'revision': int(revision), 'url': public_url, 'files': files}

    def validate(self, plan, previous):
        reports = []
        target = inside(self.storage, plan['environment_id'])
        for repo in (r for r in plan['repositories'] if r['selected']):
            report = self.inspect_repository(inside(target, repo['key']), repo['target_url'],
                [n for n in plan['nodes'] if n['repository_key'] == repo['key']])
            reports.append({'repository_key': repo['key'], **report})
        if reports != previous:
            raise RunnerError('MASKED_REPOSITORY_CHANGED')
        return reports
