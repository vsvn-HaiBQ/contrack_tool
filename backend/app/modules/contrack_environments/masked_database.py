"""Quarantined PostgreSQL restore. Never restores customer archives into the tool cluster."""
from __future__ import annotations

import json
from pathlib import Path
import re
import secrets
import ipaddress
import time
import tempfile
import subprocess
import os

if __package__:
    from .host_runner import RunnerError, atomic, inside, save_json
    from .sample_profile import literal, qi
    from .sample_runner import SCHEMA_SQL
else:
    from host_runner import RunnerError, atomic, inside, save_json
    from sample_profile import literal, qi
    from sample_runner import SCHEMA_SQL

ADMIN = 'ct_masked_admin'
APP_USER = 'contrack_demo'
LABEL = 'contrack.masked.environment'


class MaskedRestoreError(RunnerError):
    def __init__(self, code, diagnostic):
        super().__init__(code)
        self.restore_diagnostic = diagnostic


def restore_failure(stderr):
    """Classify without exposing SQL, DETAIL/CONTEXT, connection strings or row values."""
    # Restrict matching to ERROR/FATAL lines: a data value or Command was: body must
    # not masquerade as a different PostgreSQL failure category.
    error_lines = [line[:4096] for line in stderr.splitlines()
        if re.match(r'^(?:pg_restore: (?:error: )?(?:could not execute query: |COPY failed for table "[^"\r\n]{1,128}": )?)?(?:ERROR|FATAL|PANIC):', line.lstrip())]
    errors = error_lines[0] if error_lines else ''
    candidates = [
        ('VALUE_INVALID', r'^invalid input syntax for type|^invalid input value for enum'),
        ('STORAGE_FULL', r'no space left on device|disk quota exceeded'),
        ('EXTENSION_MISSING', r'extension ".*?" is not available|could not open extension control file|could not access file "\$libdir/'),
        ('COLLATION_MISSING', r'collation ".*?".*does not exist|invalid locale name|could not create locale|locale .*not supported'),
        ('ROLE_MISSING', r'role ".*?" does not exist'),
        ('FOREIGN_KEY_INVALID', r'violates foreign key constraint'),
        ('DUPLICATE_KEY', r'duplicate key value violates unique constraint|could not create unique index'),
        ('NOT_NULL_INVALID', r'null value in column .*violates not-null constraint'),
        ('CHECK_INVALID', r'violates check constraint'),
        ('VERSION_INCOMPATIBLE', r'unrecognized configuration parameter|unsupported version .*file header'),
        ('SCHEMA_MISSING', r'(?:relation|schema) ".*?" does not exist'),
        ('OBJECT_EXISTS', r'(?:relation|schema|type|function|extension) ".*?" already exists'),
        ('PERMISSION_DENIED', r'permission denied|must be (?:owner|superuser)')]
    message = re.sub(r'^.*?\b(?:ERROR|FATAL|PANIC):\s*(?:[A-Z0-9]{5}:\s*)?', '', errors)
    category = next((name for name, pattern in candidates if re.search(pattern, message, re.I)), 'FAILED')
    # Client-side archive/connection failures often have no server ERROR prefix.
    client_errors = '\n'.join(line[:4096] for line in stderr.splitlines() if line.startswith('pg_restore: error:'))
    if category == 'FAILED':
        if re.search(r'unexpected end of file|input file is too short|could not (?:uncompress|decompress|read from input file)', client_errors, re.I):
            category = 'ARCHIVE_DAMAGED'
        elif re.search(r'server closed the connection unexpectedly|connection to server .*failed|could not connect to server|connection .*lost', client_errors, re.I):
            category = 'CONNECTION_LOST'
    diagnostic = {'category': category, 'private_log': 'restore.stderr.log'}
    # Only conventional metadata identifiers can cross into the API; never copy an error line.
    for label, pattern in (
        ('table', r'(?:table|relation) "([A-Za-z_][A-Za-z0-9_$]{0,62})"'),
        ('constraint', r'constraint "([A-Za-z_][A-Za-z0-9_$]{0,62})"'),
        ('column', r'column "([A-Za-z_][A-Za-z0-9_$]{0,62})"'),
        ('extension', r'extension "([A-Za-z_][A-Za-z0-9_$]{0,62})"'),
        ('role', r'role "([A-Za-z_][A-Za-z0-9_$]{0,62})"')):
        relevant = ((label == 'extension' and category == 'EXTENSION_MISSING')
                    or (label == 'role' and category == 'ROLE_MISSING')
                    or (label == 'column' and category == 'NOT_NULL_INVALID')
                    or (label in ('table', 'constraint') and category in ('FOREIGN_KEY_INVALID', 'DUPLICATE_KEY', 'NOT_NULL_INVALID', 'CHECK_INVALID')))
        found = re.search(pattern, errors) if relevant else None
        if found:
            diagnostic[label] = found[1]
    code = 'MASKED_RESTORE_' + category if category != 'FAILED' else 'MASKED_DATABASE_RESTORE_FAILED'
    return code, diagnostic


def archive_versions(toc, target_major):
    versions = {}
    for key, label in (('source_version', 'Dumped from database'), ('dump_version', 'Dumped by pg_dump')):
        # Do not let \s* cross a blank header into the following comment line.
        match = re.search(r'^;[ \t]*' + label + r' version:[ \t]*([^\r\n]*)\r?$', toc, flags=re.M)
        value = match[1].strip() if match else None
        if value is not None:
            major = re.match(r'^(\d{1,3})(?:\.|\s|$)', value)
            if not major:
                raise RunnerError('MASKED_ARCHIVE_HEADER_INVALID')
            if int(major[1]) > target_major:
                raise RunnerError('MASKED_POSTGRES_VERSION_UNSUPPORTED')
        versions[key] = value
    return versions


class MaskedDatabase:
    def __init__(self, host, directory, environment):
        self.h, self.directory, self.environment = host, directory, environment
        self.config = host.config.get('masked_dumps', {})
        self.database = environment['database']
        token = environment['id'].lower()
        self.container = 'ct-md-' + token
        self.network = self.container + '-net'
        self.volume = self.container + '-data'
        if self.container == host.pg['container']:
            raise RunnerError('MASKED_DATABASE_IDENTITY_INVALID')

    def docker(self, args, **kwargs):
        return self.h.command(['docker', *args], **kwargs)

    def pg_command(self, tool, args, **kwargs):
        # Adapter used by the existing SQL inspector/audit; all calls remain inside this container.
        return self.docker(['exec', '-i', self.container, tool, *args], **kwargs)

    def sql(self, query, *, database=None):
        # SQL can contain the generated role password. Feed an anonymous temporary file,
        # never --command/argv, and discard it as soon as psql exits.
        with tempfile.TemporaryFile(dir=self.directory) as source:
            source.write(query.encode('utf-8'))
            source.seek(0)
            return self.pg_command('psql', ['-X', '-qAt', '--no-password', '-U', ADMIN,
                '--set=ON_ERROR_STOP=1', '--dbname=' + (database or self.database), '--file=-'],
                source=source, capture=True, timeout=self.h.config.get('command_timeout', 1800))

    def restore_archive(self, archive):
        error_path = inside(self.directory, 'restore.stderr.log')
        with error_path.open('wb') as error_file:
            os.chmod(error_path, 0o600)
            with archive.open('rb') as source:
                try:
                    self.pg_command('pg_restore', ['--no-password', '-U', ADMIN, '--exit-on-error', '--single-transaction',
                        '--no-owner', '--no-privileges', '--no-tablespaces', '--dbname=' + self.database], source=source,
                        timeout=self.h.config.get('command_timeout', 1800), stderr_file=error_file)
                except RunnerError as exc:
                    error_file.flush()
                    # Bound memory even if PostgreSQL prints a large rejected INSERT statement.
                    with error_path.open('rb') as incoming:
                        first = incoming.read(65536)
                        incoming.seek(max(65536, error_path.stat().st_size - 65536))
                        tail = incoming.read(65536)
                    code, diagnostic = restore_failure((first + b'\n' + tail).decode('utf-8', errors='replace'))
                    save_json(self.directory / 'restore-diagnostic.json', {'code': code, **diagnostic})
                    raise MaskedRestoreError(code, diagnostic) from exc

    def require_identity(self):
        label = self.docker(['inspect', '--format', '{{index .Config.Labels "' + LABEL + '"}}', self.container], capture=True)
        if label != self.environment['id']:
            raise RunnerError('MASKED_DATABASE_IDENTITY_INVALID')

    def connection_info(self):
        """Linux host Tomcat reaches the dedicated internal bridge directly.

        Docker need not publish a port for a container whose only network is internal.
        Do not add an external network merely to obtain a host port mapping.
        """
        self.require_identity()
        try:
            networks = json.loads(self.docker(['inspect', '--format', '{{json .NetworkSettings.Networks}}', self.container], capture=True))
            network = json.loads(self.docker(['network', 'inspect', '--format', '{{json .}}', self.network], capture=True))
            if (set(networks) != {self.network} or network.get('Driver') != 'bridge' or network.get('Internal') is not True
                    or network.get('Labels', {}).get(LABEL) != self.environment['id']
                    or (network.get('Options') or {}).get('com.docker.network.bridge.gateway_mode_ipv4') == 'isolated'):
                raise ValueError()
            endpoint = networks[self.network]
            address = ipaddress.IPv4Address(endpoint['IPAddress'])
            subnets = [ipaddress.ip_network(item['Subnet']) for item in network['IPAM']['Config'] if item.get('Subnet')]
            if (not endpoint.get('NetworkID') or endpoint['NetworkID'] != network['Id']
                    or address.is_loopback or address.is_unspecified or address.is_multicast
                    or not any(address in subnet for subnet in subnets if subnet.version == 4)):
                raise ValueError()
            return {'host': str(address), 'port': 5432, 'connection_type': 'internal_bridge'}
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise RunnerError('MASKED_DATABASE_ENDPOINT_INVALID') from exc

    def restore(self, archive, log):
        image = self.config.get('postgres_image', 'postgres:16')
        major = self.config.get('postgres_major', 16)
        if major not in (16, 17) or not isinstance(image, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_./:@-]{0,250}', image):
            raise RunnerError('MASKED_DATABASE_CONFIG_INVALID')
        log('archive_tools', 'Checking Docker daemon and the configured local PostgreSQL image; no image is downloaded by this job.')
        try:
            self.docker(['info', '--format', '{{.ServerVersion}}'], capture=True, timeout=30)
        except RunnerError as exc:
            raise RunnerError('MASKED_DOCKER_UNAVAILABLE') from exc
        try:
            self.docker(['image', 'inspect', '--format', '{{.Id}}', image], capture=True, timeout=30)
        except RunnerError as exc:
            raise RunnerError('MASKED_POSTGRES_IMAGE_MISSING') from exc
        log('archive_list', 'Reading archive contents with pg_restore --list in a temporary container.')
        with archive.open('rb') as source:
            try:
                toc = self.docker(['run', '--rm', '--network', 'none', '--pull=never', '-i', '--entrypoint', 'pg_restore', image, '--list'],
                                  source=source, capture=True, timeout=300)
            except RunnerError as exc:
                raise RunnerError('MASKED_ARCHIVE_LIST_FAILED') from exc
            except subprocess.TimeoutExpired as exc:
                raise RunnerError('MASKED_ARCHIVE_LIST_TIMEOUT') from exc
        log('archive_header', 'Checking archive version headers and schema/data entries.')
        (self.directory / 'archive-list.txt').write_text(toc, encoding='utf-8')
        versions = archive_versions(toc, major)
        if (not re.search(r'^\d+;\s+\d+\s+\d+\s+TABLE DATA\b', toc, flags=re.M)
                or not re.search(r'^\d+;\s+\d+\s+\d+\s+TABLE\s+(?!DATA\b)', toc, flags=re.M)):
            raise RunnerError('MASKED_FULL_DUMP_REQUIRED')
        credentials = {'admin_password': secrets.token_hex(24), 'application_password': secrets.token_hex(24)}
        log('database_credentials', 'Writing private credentials for the isolated PostgreSQL instance.')
        save_json(self.directory / 'credentials.json', credentials)
        envfile = self.directory / 'postgres.env'
        atomic(envfile, ('POSTGRES_USER=' + ADMIN + '\nPOSTGRES_DB=postgres\nPOSTGRES_PASSWORD='
                        + credentials['admin_password'] + '\n').encode())
        # These are new, per-environment resources. No host/customer paths are mounted in PostgreSQL.
        log('database_network', 'Creating a private Docker network.')
        self.docker(['network', 'create', '--internal', '--label', LABEL + '=' + self.environment['id'], self.network])
        log('database_volume', 'Creating an isolated PostgreSQL data volume.')
        self.docker(['volume', 'create', '--label', LABEL + '=' + self.environment['id'], self.volume])
        log('database_start', 'Starting the isolated PostgreSQL container.')
        self.docker(['run', '-d', '--pull=never', '--name', self.container, '--label', LABEL + '=' + self.environment['id'],
            '--network', self.network, '--restart', 'unless-stopped', '--env-file', str(envfile),
            '--mount', 'type=volume,src=' + self.volume + ',dst=/var/lib/postgresql/data',
            '--read-only', '--tmpfs', '/tmp', '--tmpfs', '/var/run/postgresql',
            '--security-opt', 'no-new-privileges:true', '--pids-limit', '512', '--memory', '2g', '--cpus', '2', image])
        self.require_identity()
        log('database_wait', 'Waiting for PostgreSQL to accept local connections.')
        deadline = time.monotonic() + 90
        while True:
            try:
                # The Docker entrypoint briefly runs a Unix-socket-only temporary server.
                # Require TCP readiness so we never restore into that server just before it stops.
                self.pg_command('pg_isready', ['--host=127.0.0.1', '--port=5432', '--username=' + ADMIN,
                    '--dbname=postgres', '--timeout=2'], timeout=10)
                if self.sql('SELECT 1', database='postgres') == '1':
                    break
            except RunnerError:
                pass
            if time.monotonic() >= deadline:
                raise RunnerError('MASKED_POSTGRES_START_FAILED')
            time.sleep(1)
        log('database_endpoint', 'Resolving the private PostgreSQL bridge address for the Linux Tomcat host.')
        connection = self.connection_info()
        log('database_create', 'Creating the empty staging database.')
        self.pg_command('createdb', ['--no-password', '-U', ADMIN, '--template=template0', '--', self.database])
        log('restore', 'Restoring into a dedicated PostgreSQL container on an internal network.')
        self.restore_archive(archive)
        # Customer roles/credentials are not imported. The application gets a dedicated non-superuser role.
        log('database_role', 'Creating the dedicated non-superuser application role.')
        password = literal(credentials['application_password'])
        self.sql('CREATE ROLE ' + qi(APP_USER) + ' LOGIN PASSWORD ' + password + '; GRANT CONNECT ON DATABASE '
                 + qi(self.database) + ' TO ' + qi(APP_USER))
        log('database_grants', 'Granting the application role access to restored schemas, tables and sequences.')
        for schema in json.loads(self.sql("SELECT COALESCE(json_agg(nspname),'[]') FROM pg_namespace WHERE nspname NOT LIKE 'pg_%' AND nspname<>'information_schema'")):
            self.sql('GRANT USAGE,CREATE ON SCHEMA ' + qi(schema) + ' TO ' + qi(APP_USER)
                     + '; GRANT ALL PRIVILEGES ON ALL TABLES IN SCHEMA ' + qi(schema) + ' TO ' + qi(APP_USER)
                     + '; GRANT ALL PRIVILEGES ON ALL SEQUENCES IN SCHEMA ' + qi(schema) + ' TO ' + qi(APP_USER))
        info = {'container': self.container, 'network': self.network, 'volume': self.volume, **connection,
                'postgres_major': major, **versions}
        self.environment['postgres'] = info
        log('database_ready', 'Restore and application grants completed; private PostgreSQL endpoint recorded.')
        return info

    def metadata(self):
        self.require_identity()
        metadata = json.loads(self.sql(SCHEMA_SQL))
        public = {t['name']: t for t in metadata if t['schema'] == 'public'}
        required = {
            'project': {'project_id'}, 'branch': {'project_id', 'branch_uuid'},
            'repository_setting': {'project_id', 'repository_uuid', 'repository', 'repository_uri'},
            'branch_in_repository': {'project_id', 'branch_uuid', 'repository_uuid', 'branch_in_reporitory_path', 'base_revision'},
            'file': {'project_id', 'branch_uuid', 'file_uuid', 'repository_uuid', 'repository_path', 'created_at', 'revision'},
            'product': {'project_id', 'branch_uuid', 'product_uuid', 'file_uuid'},
            'tree': {'project_id', 'branch_uuid', 'product_uuid', 'file_uuid', 'tree_uuid', 'domain_uuid'}}
        for name, columns in required.items():
            table = public.get(name)
            if not table or table['kind'] != 'r' or not columns.issubset(c['name'] for c in table['columns']):
                raise RunnerError('MASKED_CONTRACK_SCHEMA_UNSUPPORTED', field='public.' + name)
        created = next(c for c in public['file']['columns'] if c['name'] == 'created_at')
        if created['type'] not in ('date', 'timestamp', 'timestamptz') or created['generated']:
            raise RunnerError('MASKED_FILE_TIMESTAMP_UNSUPPORTED')
        return metadata

    def rows(self, table, fields, *, where='TRUE', limit=10001):
        # Identifier lists are fixed by our caller; imported identifiers are quoted separately.
        query = "SELECT COALESCE(json_agg(x),'[]'::json)::text FROM (SELECT " + fields + ' FROM public.' + qi(table)
        query += ' WHERE ' + where + ' ORDER BY 1,2 LIMIT ' + str(limit) + ') x'
        rows = json.loads(self.sql(query))
        if len(rows) >= limit:
            raise RunnerError('MASKED_INVENTORY_LIMIT_EXCEEDED', field=table)
        rows.sort(key=lambda row: json.dumps(row, sort_keys=True, ensure_ascii=False))
        return rows

    def inventory(self, metadata, scopes=None, *, include_binding_flags=False):
        tables = {t['name']: t for t in metadata if t['schema'] == 'public'}
        def active(table):
            return '"removed" IS NOT TRUE' if any(c['name'] == 'removed' for c in tables[table]['columns']) else 'TRUE'
        names = lambda table, column, fallback: qi(column) + '::text' if any(c['name'] == column for c in tables[table]['columns']) else qi(fallback) + '::text'
        projects = self.rows('project', 'project_id::text, ' + names('project', 'project_name', 'project_id') + ' AS project_name', limit=2001)
        branches = self.rows('branch', 'project_id::text,branch_uuid::text,' + names('branch', 'branch_name', 'branch_uuid') + ' AS branch_name', where=active('branch'), limit=2001)
        by_project = {p['project_id']: p['project_name'] for p in projects}
        for branch in branches:
            branch['project_name'] = by_project.get(branch['project_id'], branch['project_id'])
        repositories = self.rows('repository_setting', 'project_id::text,repository_uuid::text,repository::text,'
            + names('repository_setting', 'repo_name', 'repository_uuid') + ' AS repo_name', limit=2001)
        binding_fields = 'project_id::text,branch_uuid::text,repository_uuid::text,branch_in_reporitory_path::text,base_revision::text'
        if include_binding_flags:
            available = {c['name'] for c in tables['branch_in_repository']['columns']}
            for name in ('branch_in_repository_uuid', 'is_branch_tag', 'is_direct_push_prohibition'):
                if name in available:
                    binding_fields += ',' + qi(name)
        bindings = self.rows('branch_in_repository', binding_fields, limit=10001)
        selected = scopes if scopes is not None else branches
        where = self.scope_sql(selected)
        files = self.rows('file', 'project_id::text,branch_uuid::text,file_uuid::text,repository_uuid::text,repository_path::text,revision::text,'
            + self.valid_timestamp('created_at') + ' AS created_at_valid', where=where, limit=self.config.get('max_files', 10000) + 1)
        return {'projects': projects, 'scopes': branches, 'repositories': repositories, 'bindings': bindings, 'files': files}

    @staticmethod
    def scope_sql(scopes, alias=''):
        prefix = alias + '.' if alias else ''
        return '(' + ' OR '.join('(' + prefix + 'project_id::text=' + literal(s['project_id']) + ' AND '
            + prefix + 'branch_uuid::text=' + literal(s['branch_uuid']) + ')' for s in scopes) + ')' if scopes else 'FALSE'

    @staticmethod
    def valid_timestamp(column):
        col = qi(column)
        return '(' + col + " IS NOT NULL AND isfinite(" + col + ") AND " + col + ">='0001-01-01' AND " + col + "<'10000-01-01')"

    def grant_app_ownership(self):
        # Hibernate may run schema updates; ownership is transferred only after all restore code has run.
        # The app remains non-superuser and has no CREATEDB/CREATEROLE privileges.
        for table in json.loads(self.sql("SELECT COALESCE(json_agg(json_build_object('schema',n.nspname,'name',c.relname,'kind',c.relkind) ORDER BY CASE WHEN c.relkind='S' THEN 1 ELSE 0 END,n.nspname,c.relname),'[]') FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE c.relkind IN ('r','p','S','v','m') AND n.nspname NOT LIKE 'pg_%' AND n.nspname<>'information_schema'")):
            kind = {'S': 'SEQUENCE', 'v': 'VIEW', 'm': 'MATERIALIZED VIEW'}.get(table['kind'], 'TABLE')
            self.sql('ALTER ' + kind + ' ' + qi(table['schema']) + '.' + qi(table['name']) + ' OWNER TO ' + qi(APP_USER))
