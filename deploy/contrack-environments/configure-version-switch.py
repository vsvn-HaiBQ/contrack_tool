"""Persist the opt-in Compose selection across rebuilds; never read/write application state.

Run with Python 3.9+ on the Linux host. No third-party dependencies or shell evaluation.
Only deployment paths and Compose selectors are managed in the git-ignored project .env.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import stat
import sys
import tempfile

KEYS = ('CT_ENV_ROOT', 'CT_ENV_CONFIG', 'CT_SWITCH_SSH_DIR', 'COMPOSE_FILE', 'COMPOSE_PATH_SEPARATOR')
START = '# ConTrack switch deployment (managed; keep across code updates)'
END = '# End ConTrack switch deployment'
SWITCH = 'deploy/contrack-environments/compose.switch-version.override.yaml'
OLD = ('deploy/contrack-environments/compose.override.yaml', 'deploy/contrack-environments/compose.war-deploy.override.yaml')


def records(text):
    """Find assignment spans, including quoted multiline values; unrelated bytes are preserved."""
    lines = text.splitlines(keepends=True)
    found, index = [], 0
    while index < len(lines):
        start = index
        match = re.match(r'^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*[=:]\s*(.*)', lines[index].rstrip('\r\n'))
        index += 1
        if not match:
            continue
        key, value = match.groups()
        if value.startswith(("'", '"')):
            quote, position, end = value[0], 1, None
            while True:
                while position < len(value):
                    if value[position] == quote:
                        slashes, before = 0, position - 1
                        while before >= 0 and value[before] == '\\':
                            slashes += 1
                            before -= 1
                        if slashes % 2 == 0:
                            end = position
                            break
                    position += 1
                if end is not None:
                    break
                if index >= len(lines):
                    raise ValueError('Existing .env has an unterminated quoted value; correct its syntax before deploying.')
                value += '\n' + lines[index].rstrip('\r\n')
                index += 1
            inner = value[1:end]
            if quote == "'":
                value = inner.replace("\\'", "'")
            else:
                escapes = {'n': '\n', 'r': '\r', 't': '\t', '\\': '\\', '"': '"'}
                value = re.sub(r'\\([nrt\\"])', lambda m: escapes[m[1]], inner)
        else:
            value = re.split(r'\s+#', value, maxsplit=1)[0].strip()
        found.append((key, value, start, index))
    return lines, found


def quote(value):
    if any(c in value for c in ('\r', '\n', '\0')):
        raise ValueError('Deployment paths and Compose file names must be single-line values.')
    return "'" + value.replace("'", "\\'") + "'"


def configure(project, environment=None):
    project = Path(project).resolve(strict=True)
    environment = os.environ if environment is None else environment
    env_file = project / '.env'
    if env_file.is_symlink():
        raise ValueError('Refusing to replace a symlinked .env; use a regular project .env for Compose deployment settings.')
    original = env_file.read_bytes() if env_file.exists() else b''
    text = original.decode('utf-8-sig')
    lines, assignments = records(text)
    saved = {key: value for key, value, _start, _end in assignments}

    def path_value(key, default):
        value = environment.get(key) or saved.get(key) or str(default)
        quote(value)
        path = Path(value)
        path = path if path.is_absolute() else project / path
        if not path.exists():
            raise ValueError('Missing deployment path for ' + key + ': ' + str(path))
        return path.resolve(strict=True)

    root = path_value('CT_ENV_ROOT', project.parent / 'Contrack-Recreate/contrack-env')
    default_config = root.parent / 'config/environment.yaml'
    if not default_config.exists():
        default_config = root.parent / 'config/switch-version.yaml'
    config = path_value('CT_ENV_CONFIG', default_config)
    ssh_dir = path_value('CT_SWITCH_SSH_DIR', root.parent / 'secrets/switch-ssh')
    for path, directory in ((root / 'runtime/server/webapps', True), (root / 'runtime/server/conf/server.xml', False),
                            (config, False), (ssh_dir / 'known_hosts', False), (project / SWITCH, False),
                            (project / 'docker-compose.yml', False)):
        if not (path.is_dir() if directory else path.is_file()):
            raise ValueError('Missing required deployment path: ' + str(path))
    separator = environment.get('COMPOSE_PATH_SEPARATOR') or saved.get('COMPOSE_PATH_SEPARATOR') or os.pathsep
    if len(separator) != 1 or separator in '\r\n\0':
        raise ValueError('COMPOSE_PATH_SEPARATOR must be one separator character.')
    selected = environment.get('COMPOSE_FILE') or saved.get('COMPOSE_FILE', '')
    if re.search(r'\$\{?[A-Za-z_]', selected):
        raise ValueError('Use explicit file paths in COMPOSE_FILE before enabling persistent switch deployment.')
    files = selected.split(separator) if selected else ['docker-compose.yml']
    # Preserve an automatically loaded local override when making the selection explicit.
    if not selected:
        for name in ('compose.override.yaml', 'compose.override.yml', 'docker-compose.override.yml', 'docker-compose.override.yaml'):
            if (project / name).is_file():
                files.append(name)
                break
    excluded = {(project / name).resolve() for name in (*OLD, SWITCH)}
    normalized = []
    for name in ['docker-compose.yml', *files, SWITCH]:
        if not name.strip():
            continue
        path = Path(name)
        path = (path if path.is_absolute() else project / path).resolve()
        if path in excluded and path != (project / SWITCH).resolve():
            continue
        if path == (project / SWITCH).resolve():
            continue  # Mandatory managed override is appended last.
        if path not in normalized:
            normalized.append(path)
    normalized.append((project / SWITCH).resolve())
    file_names = [path.relative_to(project).as_posix() if path.is_relative_to(project) else str(path) for path in normalized]
    values = dict(zip(KEYS, (str(root), str(config), str(ssh_dir), separator.join(file_names), separator)))
    removed = {i for key, _value, start, end in assignments if key in KEYS for i in range(start, end)}
    assigned = {i for _key, _value, start, end in assignments for i in range(start, end)}
    retained = ''.join(line for i, line in enumerate(lines) if i not in removed and
                       (line.strip() not in (START, END) or i in assigned))
    newline = '\r\n' if b'\r\n' in original else '\n'
    if retained and not retained.endswith(('\n', '\r')):
        retained += newline
    updated = retained + START + newline + ''.join(key + '=' + quote(values[key]) + newline for key in KEYS) + END + newline
    data = updated.encode('utf-8')
    if data != original:
        if original:
            backup = project / '.env.contrack-switch.bak'
            try:
                with backup.open('xb') as output:
                    os.chmod(backup, 0o600)
                    output.write(original)
            except FileExistsError:
                pass
        fd, temporary = tempfile.mkstemp(prefix='.contrack-env-', suffix='.tmp', dir=project)
        try:
            with os.fdopen(fd, 'wb') as output:
                os.chmod(temporary, stat.S_IMODE(env_file.stat().st_mode) if env_file.exists() else 0o600)
                output.write(data)
                output.flush()
                os.fsync(output.fileno())
            os.replace(temporary, env_file)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    return values


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--project', required=True)
    parser.add_argument('--print-nul', action='store_true')
    args = parser.parse_args()
    try:
        values = configure(args.project)
        if args.print_nul:
            sys.stdout.buffer.write(b''.join(values[key].encode('utf-8') + b'\0' for key in KEYS))
        else:
            print('Persistent switch deployment saved to project .env. Existing history/configuration files were not modified.')
        return 0
    except (OSError, ValueError) as exc:
        # Never print .env contents; it may contain unrelated credentials.
        print('Cannot configure switch deployment: ' + (str(exc) if isinstance(exc, ValueError) else type(exc).__name__), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
