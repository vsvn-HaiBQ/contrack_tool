#!/usr/bin/env python3
"""Convert repositories of one failed, pre-mapping masked-dump job to FSFS 7.

Run as the SSH runner user on the host. No database commands, application state
edits, UUID remapping, raw db/format edits, or deletion of original repositories.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import uuid

HELPERS = Path(__file__).resolve().parents[2] / 'backend/app/modules/contrack_environments'
sys.path.insert(0, str(HELPERS))
from host_runner import RUN_ID, RunnerError, file_lock, inside, save_json  # noqa: E402
from masked_repository import SVNRepositories  # noqa: E402


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def checked_id(value):
    if not isinstance(value, str) or not RUN_ID.fullmatch(value):
        raise ValueError('Invalid masked-dump job/environment ID.')
    return value


def command(args, *, source=None, destination=None, private_log=None):
    environment = dict(os.environ)
    if os.name == 'posix':
        environment['LC_ALL'] = 'C.UTF-8'
    result = subprocess.run(args, stdin=source, stdout=destination if destination is not None else subprocess.PIPE,
        stderr=private_log if private_log is not None else subprocess.PIPE, timeout=1800, env=environment)
    if result.returncode:
        raise ValueError('SVN command failed: ' + args[0] + ' ' + args[1] + '; inspect the private conversion log if present.')
    return result.stdout or b''


def identity(repo):
    return (command(['svnlook', 'uuid', str(repo)]).strip(), command(['svnlook', 'youngest', str(repo)]).strip())


def verify_files(repo, nodes):
    for node in nodes:
        data = command(['svnlook', 'cat', str(repo), node['path']])
        if hashlib.sha256(data).hexdigest() != node['sha256']:
            raise ValueError('Repository bytes differ from the reviewed plan; conversion stopped.')


def convert_one(root, source, nodes, maintenance):
    # Verify complete resolved targets before moving a directory, on either OS.
    source = source.resolve(strict=True)
    if not source.is_relative_to(root) or source == root:
        raise ValueError('Repository is outside the managed root.')
    if (source / 'db/fs-type').read_text().strip() != 'fsfs':
        raise ValueError('Only FSFS repositories are supported.')
    current_format = (source / 'db/format').read_text().splitlines()[0]
    if current_format not in ('7', '8'):
        raise ValueError('Expected an existing FSFS format 7 or 8 repository.')
    verify_files(source, nodes)
    before = identity(source)
    if current_format == '7':
        return {'repository': str(source), 'status': 'ALREADY_FORMAT_7'}
    if os.name == 'posix' and source.stat().st_uid != os.geteuid():
        raise ValueError('Run as the user owning the generated repository, not a different user/root.')
    work = maintenance / (source.name + '-' + uuid.uuid4().hex[:12])
    work.mkdir(mode=0o700)
    replacement, backup = work / 'compatible-repository', work / 'original-repository'
    if any(not p.resolve().is_relative_to(root) for p in (work, replacement, backup)):
        raise ValueError('Conversion targets are outside the managed root.')
    if source.parent.stat().st_dev != work.stat().st_dev:
        raise ValueError('Repository and backup storage must be on the same filesystem; nothing was moved.')
    journal = {'source': str(source), 'backup': str(backup), 'replacement': str(replacement), 'stage': 'PREPARING'}
    save_json(work / 'conversion.json', journal)
    with (work / 'svn.stderr.log').open('wb') as errors:
        os.chmod(work / 'svn.stderr.log', 0o600)
        with (work / 'repository.dump').open('wb') as output:
            os.chmod(work / 'repository.dump', 0o600)
            command(['svnadmin', 'dump', '--quiet', str(source)], destination=output, private_log=errors)
        command(['svnadmin', 'create', str(replacement), '--compatible-version', '1.9'], private_log=errors)
        with (work / 'repository.dump').open('rb') as dump:
            command(['svnadmin', 'load', '--quiet', '--force-uuid', str(replacement)], source=dump, private_log=errors)
        for name in ('conf', 'hooks'):
            shutil.copytree(source / name, replacement / name, dirs_exist_ok=True)
        os.chmod(replacement, stat.S_IMODE(source.stat().st_mode))
        command(['svnadmin', 'verify', '--quiet', str(replacement)], private_log=errors)
    if (replacement / 'db/format').read_text().splitlines()[0] != '7' or identity(replacement) != before:
        raise ValueError('Format, UUID or revision verification failed; original repository retained.')
    if command(['svnlook', 'tree', '--full-paths', str(source)]) != command(['svnlook', 'tree', '--full-paths', str(replacement)]):
        raise ValueError('Repository tree verification failed; original repository retained.')
    verify_files(replacement, nodes)
    if identity(source) != before:
        raise ValueError('The original repository changed during conversion; original retained.')
    # The backup remains private, outside the directory published by svnserve.
    journal['stage'] = 'SWAPPING'
    save_json(work / 'conversion.json', journal)
    source.rename(backup)
    try:
        replacement.rename(source)
    except OSError:
        backup.rename(source)
        journal['stage'] = 'ROLLED_BACK'
        save_json(work / 'conversion.json', journal)
        raise
    journal['stage'] = 'COMPLETED'
    save_json(work / 'conversion.json', journal)
    return {'repository': str(source), 'status': 'CONVERTED_TO_FORMAT_7', 'backup': str(backup),
            'uuid': before[0].decode(), 'revision': before[1].decode()}


def convert_job(config, job_id):
    root = Path(config['root']).resolve(strict=True)
    settings = config['masked_dumps']
    if settings.get('svn_compatible_version') != '1.9':
        raise ValueError('Set masked_dumps.svn_compatible_version to the string "1.9" first.')
    manager = SVNRepositories(root, settings)
    runs = inside(inside(root, config.get('runs', 'runs')), 'masked-dumps')
    lock = inside(root, config.get('lock', 'runtime/environment.lock'))
    # Same locks and ordering as the host worker; active/queued tool jobs block conversion.
    with file_lock(lock.with_name(lock.name + '.host')), file_lock(lock):
        job = read(inside(runs, checked_id(job_id)) / 'state.yaml')
        diagnostic = (job.get('error') or {}).get('svn') or {}
        if (job.get('action') != 'prepare' or job.get('status') != 'FAILED'
                or not (job.get('error', {}).get('code') == 'MASKED_SVN_FORMAT_UNSUPPORTED'
                        or 'E160043' in diagnostic.get('svn_codes', []))):
            raise ValueError('Select a failed prepare job reporting E160043.')
        directory = inside(runs, checked_id(job['environment_id']))
        environment = read(directory / 'environment.json')
        if (environment.get('status') != 'BUILD_FAILED' or environment.get('last_job_id') != job_id
                or (directory / 'mapping-applied.json').exists()):
            raise ValueError('Only the latest failed, pre-mapping build is eligible; READY/ACTIVE or already-mapped environments are blocked.')
        plan = read(inside(runs, checked_id(environment['plan_job_id'])) / 'plan.json')
        if plan.get('environment_id') != environment.get('id') or plan.get('issues'):
            raise ValueError('A valid unchanged plan for this environment is required.')
        selected, pending = [], []
        parent = inside(manager.storage, environment['id'])
        if not parent.is_dir():
            raise ValueError('Environment repository directory is missing: ' + str(parent)
                + '. Check host-switch.json root/repositories_root and the job environment ID.')
        for repo in plan['repositories']:
            if not repo['selected']:
                continue
            key = repo['key']
            if not re.fullmatch(r'repo-[a-f0-9]{20}', key):
                raise ValueError('Invalid managed repository key.')
            source = inside(parent, key)
            marker_path = inside(parent, key + '.json')
            try:
                source_status = source.lstat()
            except FileNotFoundError:
                source_status = None
            try:
                marker_status = marker_path.lstat()
            except FileNotFoundError:
                marker_status = None
            if source_status is None:
                if marker_status is not None:
                    raise ValueError('Repository directory is missing but its ownership marker exists: '
                        + str(source) + '. Inspect conversion backups/journal; the repository was not recreated.')
                # Provision stops at the first failed endpoint. Later repositories
                # can legitimately have neither a directory nor an ownership marker.
                pending.append({'repository': str(source), 'status': 'NOT_CREATED_YET',
                    'next_action': 'CREATE_ON_RETRY', 'url': repo['target_url']})
                continue
            if not stat.S_ISDIR(source_status.st_mode):
                raise ValueError('Expected an ordinary repository directory: ' + str(source))
            if marker_status is None or not stat.S_ISREG(marker_status.st_mode):
                raise ValueError('Repository ownership marker is missing or invalid: ' + str(marker_path))
            marker = read(marker_path)
            if marker != {'plan_signature': plan['signature'], 'repository_key': key}:
                raise ValueError('Repository marker does not match this plan; nothing was converted.')
            selected.append((source, [n for n in plan['nodes'] if n['repository_key'] == key], repo['target_url']))
        if not selected:
            raise ValueError('No existing planned repositories were found in ' + str(parent)
                + '. Check the configured storage and job before converting; no repository was created.')
        maintenance = inside(runs, 'svn-compat19-backups')
        if maintenance.resolve().is_relative_to(manager.storage.resolve()):
            raise ValueError('Backup storage must not be published by svnserve.')
        maintenance.mkdir(mode=0o700, exist_ok=True)
        os.chmod(maintenance, 0o700)
        return [convert_one(root, source, nodes, maintenance) | {'url': url} for source, nodes, url in selected] + pending


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host-config', required=True)
    parser.add_argument('--job-id', required=True, help='Failed prepare run ID from the UI, not an environment ID.')
    args = parser.parse_args()
    try:
        results = convert_job(read(Path(args.host_config)), args.job_id)
    except (RunnerError, ValueError, KeyError, OSError, subprocess.TimeoutExpired) as exc:
        print('STOPPED: ' + str(exc), file=sys.stderr)
        return 1
    print(json.dumps({'ok': True, 'repositories': results, 'database_changed': False}, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
