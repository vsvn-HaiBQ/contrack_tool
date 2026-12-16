"""Read-only resource collection on the actual Tool/target host. Python stdlib only."""
from __future__ import annotations

import json
import os
import platform
import re
import socket
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path


class ProbeError(ValueError):
    pass


DATABASE_SQL = """SELECT json_build_object(
 'database', current_database(), 'version', current_setting('server_version'),
 'databases', (SELECT COALESCE(json_agg(datname),'[]'::json) FROM
   (SELECT datname FROM pg_database WHERE datallowconn AND NOT datistemplate ORDER BY datname LIMIT 100) d),
 'tables', (SELECT COALESCE(json_agg(t),'[]'::json) FROM
   (SELECT schemaname AS schema,relname AS table,n_live_tup AS estimated_rows,
    pg_table_size(relid) AS table_bytes,pg_indexes_size(relid) AS index_bytes
    FROM pg_stat_user_tables ORDER BY schemaname,relname LIMIT 500) t)
)::text"""


def folder(config, key, default):
    root = Path(config['root']).resolve(strict=True)
    path = Path(config.get(key, default))
    path = path if path.is_absolute() else root / path
    path = path.resolve(strict=True)
    if not path.is_dir():
        raise ProbeError('Configured resource directory is unavailable.')
    return path


def server_info(config):
    server = folder(config, 'server', 'runtime/server')
    xml = server / 'conf/server.xml'
    if xml.stat().st_size > 2_000_000:
        raise ProbeError('Tomcat server.xml is too large.')
    document = ET.parse(xml).getroot()
    connectors = []
    for node in list(document.iter('Connector'))[:20]:
        port = node.get('port', '')
        try:
            number = int(port) + int(document.get('portOffset', '0'))
        except ValueError:
            continue
        if not 1 <= number <= 65535:
            continue
        listening = False
        address = node.get('address', '127.0.0.1')
        if address in ('0.0.0.0', '::'):
            address = '127.0.0.1'
        try:
            with socket.create_connection((address, number), timeout=0.5):
                listening = True
        except OSError:
            pass
        connectors.append({'port': number, 'protocol': node.get('protocol', 'HTTP/1.1'),
                           'secure': node.get('SSLEnabled', '').lower() == 'true', 'listening': listening})
    webapps = server / 'webapps'
    apps = sorted(p.name for p in webapps.iterdir() if not p.name.startswith('.') and
                  (p.is_dir() or p.suffix.lower() == '.war'))[:100] if webapps.is_dir() else []
    return {'path': str(server), 'connectors': connectors, 'applications': apps,
            'startup_available': any((server / 'bin' / n).is_file() for n in ('startup.sh', 'startup.bat')),
            'shutdown_available': any((server / 'bin' / n).is_file() for n in ('shutdown.sh', 'shutdown.bat'))}


def database_info(config, database):
    pg = config.get('postgres', {})
    database = database or pg.get('database', 'postgres')
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_$-]{0,62}', database):
        raise ProbeError('Invalid database name.')
    env = {k: v for k, v in os.environ.items() if not k.startswith('PG')}
    env['PGCONNECT_TIMEOUT'] = '5'
    env['PGOPTIONS'] = '-c default_transaction_read_only=on -c statement_timeout=10000 -c lock_timeout=2000'
    if pg.get('password'):
        env['PGPASSWORD'] = str(pg['password'])
    if pg.get('passfile'):
        env['PGPASSFILE'] = str(pg['passfile'])
    arguments = ['-X', '-qAt', '--no-password', '--set=ON_ERROR_STOP=1', '-U', pg.get('user', 'postgres'),
                 '--dbname=' + database, '--command=' + DATABASE_SQL]
    if pg.get('host'):
        arguments += ['-h', str(pg['host']), '-p', str(pg.get('port', 5432))]
    if pg.get('container'):
        container = pg['container']
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', container):
            raise ProbeError('Invalid PostgreSQL container name.')
        command = ['docker', 'exec', '-e', 'PGOPTIONS', '-e', 'PGCONNECT_TIMEOUT']
        if 'PGPASSWORD' in env:
            command += ['-e', 'PGPASSWORD']
        # A container passfile must already be configured inside the container.
        command += [container, 'psql', *arguments]
    else:
        executable = str(Path(pg['bin']) / ('psql.exe' if os.name == 'nt' else 'psql')) if pg.get('bin') else 'psql'
        command = [executable, *arguments]
    result = subprocess.run(command, env=env, capture_output=True, text=True, encoding='utf-8', timeout=20, check=False)
    if result.returncode or len(result.stdout) > 1_000_000:
        raise ProbeError('Cannot read PostgreSQL metadata. Check the configured connection and read permissions.')
    value = json.loads(result.stdout)
    if not isinstance(value, dict):
        raise ProbeError('PostgreSQL metadata response is invalid.')
    return {**value, 'table_limit': 500, 'row_counts': 'estimated'}


def repository_kind(path):
    if (path / '.git').exists() or ((path / 'HEAD').is_file() and (path / 'objects').is_dir()):
        return 'git'
    if (path / '.svn').is_dir():
        return 'svn_working_copy'
    if (path / 'format').is_file() and (path / 'db').is_dir() and (path / 'conf').is_dir():
        return 'svn_repository'
    return 'directory'


def repository_info(config):
    root = folder(config, 'repository_path', 'runtime/repositories')
    # Report paths/types only: no working-copy modifications, hooks or credential-bearing config reads.
    entries = [{'name': p.name, 'kind': repository_kind(p)} for p in
               sorted(root.iterdir(), key=lambda p: p.name) if p.is_dir() and not p.is_symlink() and not p.name.startswith('.')][:100]
    return {'path': str(root), 'kind': repository_kind(root), 'entries': entries, 'entry_limit': 100}


def collect(config, resource, database=''):
    if resource not in ('server', 'database', 'repository'):
        raise ProbeError('Unsupported resource.')
    try:
        details = (server_info(config) if resource == 'server' else database_info(config, database)
                   if resource == 'database' else repository_info(config))
        return {'resource': resource, 'host': platform.node(), 'platform': platform.system(), 'details': details}
    except ProbeError:
        raise
    except (OSError, ValueError, ET.ParseError, subprocess.SubprocessError) as exc:
        raise ProbeError('Resource collection failed. Check the configured paths, tools and access permissions on this host.') from exc
