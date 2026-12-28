#!/usr/bin/env python3
"""Apply configured demo credentials to one existing tool-managed SVN repository."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

HELPERS = Path(__file__).resolve().parents[2] / 'backend/app/modules/contrack_environments'
sys.path.insert(0, str(HELPERS))
try:
    from host_runner import RUN_ID, RunnerError, file_lock, inside  # noqa: E402
    from masked_repository import SVNRepositories, public_base, repository_demo_account  # noqa: E402
except ImportError:
    raise SystemExit('STOPPED: Update the complete backend/host helper source together with this script.') from None


def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def apply_account(config, repository_url):
    root = Path(config['root']).resolve(strict=True)
    settings = config['masked_dumps']
    if repository_demo_account(settings) is None:
        raise ValueError('Enable svn_demo_account and leave svn_password_file empty to use the managed demo account.')
    base = public_base(settings['public_url'])
    value = repository_url.rstrip('/')
    if not value.startswith(base + '/'):
        raise ValueError('The repository URL must use masked_dumps.public_url from this host configuration.')
    parts = value[len(base) + 1:].split('/')
    if len(parts) != 2 or not RUN_ID.fullmatch(parts[0]) or not re.fullmatch(r'repo-[a-f0-9]{20}', parts[1]):
        raise ValueError('Supply the exact repository URL from the plan, without a branch/file suffix.')
    environment_id, key = parts
    manager = SVNRepositories(root, settings)
    runs = inside(inside(root, config.get('runs', 'runs')), 'masked-dumps')
    lock = inside(root, config.get('lock', 'runtime/environment.lock'))
    with file_lock(lock.with_name(lock.name + '.host')), file_lock(lock):
        environment = read(inside(runs, environment_id) / 'environment.json')
        plan_id = environment['plan_job_id']
        if not isinstance(plan_id, str) or not RUN_ID.fullmatch(plan_id) or environment.get('id') != environment_id:
            raise ValueError('Invalid saved environment or plan identity.')
        plan = read(inside(runs, plan_id) / 'plan.json')
        if plan.get('environment_id') != environment_id:
            raise ValueError('Plan does not match this environment.')
        repo = next((r for r in plan['repositories'] if r['key'] == key and r['selected'] and r['target_url'] == value), None)
        if not repo:
            raise ValueError('Repository is not selected in this environment plan.')
        parent = inside(manager.storage, environment_id)
        path = inside(parent, key)
        if not path.is_dir():
            raise ValueError('Repository has not been created: ' + str(path))
        if read(inside(parent, key + '.json')) != {'plan_signature': plan['signature'], 'repository_key': key}:
            raise ValueError('The managed repository marker does not match the saved plan.')
        result = manager.configure_auth(path)
        if result['mode'] != 'demo':
            raise ValueError('This repository uses disabled, external or custom authentication. Its access rules were retained; review host settings/configuration.')
        return {'ok': True, 'url': value, 'username': result['username'], 'changed': result['changed'],
                'repository_revision_changed': False, 'database_changed': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host-config', required=True)
    parser.add_argument('--repository-url', required=True)
    args = parser.parse_args()
    try:
        result = apply_account(read(Path(args.host_config)), args.repository_url)
    except (RunnerError, ValueError, KeyError, OSError) as exc:
        print('STOPPED: ' + str(exc), file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
