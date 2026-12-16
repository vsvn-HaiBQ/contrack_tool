"""Saved discovery connections, independent of deployment settings and browser localhost."""
from __future__ import annotations

import hashlib
import json
import ssl
from contextlib import contextmanager
from typing import Literal
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, model_validator

from app.core.security import decrypt_secret, encrypt_secret
from .config import EnvironmentError, contained
from .state import EnvironmentLock, now, read_yaml, write_atomic_text

KINDS = ('server', 'database', 'repository')
Kind = Literal['server', 'database', 'repository']


def endpoint(value):
    parsed = urlsplit(value)
    try:
        port = parsed.port
    except ValueError:
        port = -1
    if (parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password or
            parsed.query or parsed.fragment or port == -1 or any(c.isspace() or ord(c) < 32 for c in value)):
        raise ValueError('Use an HTTP(S) collector address without credentials, query or fragment.')
    return value.rstrip('/')


class Connection(BaseModel):
    model_config = ConfigDict(extra='forbid')
    location: Literal['same_machine', 'other_machine'] = 'same_machine'
    endpoint: str = Field(default='', max_length=2048)
    database: str = Field(default='', max_length=63, pattern=r'^(?:[A-Za-z_][A-Za-z0-9_$-]{0,62})?$')
    token: SecretStr = SecretStr('')
    clear_token: bool = False

    @model_validator(mode='after')
    def valid(self):
        if self.location == 'other_machine':
            endpoint(self.endpoint)
        elif self.endpoint or self.token.get_secret_value() or self.clear_token:
            raise ValueError('Same-machine connections use the Tool host collector configured by the administrator.')
        value = self.token.get_secret_value()
        if value and (not 32 <= len(value) <= 512 or not value.isascii() or any(c.isspace() for c in value)):
            raise ValueError('Collector token must be 32-512 ASCII characters without whitespace.')
        return self


class SaveConnection(Connection):
    revision: str = Field(max_length=64)


class CollectRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    revision: str = Field(max_length=64)


class ResourceConnections:
    def __init__(self, settings):
        self.settings = settings
        self.directory = contained(settings.root, 'runtime/resource-connections')
        self.path = self.directory / 'connections.json'
        self.lock = self.directory / 'connections.lock'

    @contextmanager
    def edit_lock(self):
        lock = EnvironmentLock(self.lock).acquire()
        try:
            yield
        finally:
            lock.release()

    def read(self):
        value = read_yaml(self.path)
        if not value:
            return {'revision': 'initial', 'connections': {k: {'location': 'same_machine', 'endpoint': '', 'database': '', 'token_enc': None} for k in KINDS}}
        if not isinstance(value, dict) or not isinstance(value.get('connections'), dict) or set(value['connections']) != set(KINDS):
            raise EnvironmentError('Saved resource connections are invalid.', 'RESOURCE_STORAGE_INVALID', 503)
        return value

    @staticmethod
    def signature(value):
        return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()

    def connection_signature(self, value):
        binding = {'connection': value}
        if value['location'] == 'same_machine':
            binding.update(collector=self.settings.resource_agent_url,
                           credential=hashlib.sha256(self.settings.resource_agent_token.get_secret_value().encode()).hexdigest())
        return self.signature(binding)

    def view(self, editable=False):
        saved = self.read()
        connections, reports = {}, {}
        for kind, value in saved['connections'].items():
            same = value['location'] == 'same_machine'
            connections[kind] = {k: value[k] for k in ('location', 'endpoint', 'database')}
            connections[kind]['token_configured'] = bool(self.settings.resource_agent_token.get_secret_value()) if same else bool(value.get('token_enc'))
            report = read_yaml(self.directory / (kind + '.json'))
            reports[kind] = report if report and report.get('connection_signature') == self.connection_signature(value) else None
        return {'revision': saved['revision'], 'connections': connections, 'reports': reports, 'editable': editable,
                'same_machine_available': bool(self.settings.resource_agent_url and self.settings.resource_agent_token.get_secret_value())}

    def save(self, kind, body, actor):
        if kind not in KINDS:
            raise EnvironmentError('Unknown resource.', 'INVALID_RESOURCE')
        if kind != 'database' and body.database:
            raise EnvironmentError('Only Database accepts a database name.', 'INVALID_RESOURCE')
        with self.edit_lock():
            saved = self.read()
            self.check_revision(saved, body.revision)
            old = saved['connections'][kind]
            value = {k: getattr(body, k) for k in ('location', 'endpoint', 'database')}
            value['endpoint'] = endpoint(body.endpoint) if body.endpoint else ''
            # Changing machines must never silently reuse the previous machine's credentials.
            keep = old.get('token_enc') if old['location'] == body.location and old['endpoint'] == value['endpoint'] else None
            value['token_enc'] = (encrypt_secret(body.token.get_secret_value()) if body.token.get_secret_value() else
                                  None if body.clear_token or body.location == 'same_machine' else keep)
            saved['connections'][kind] = value
            saved.update(revision=self.signature({'connections': saved['connections'], 'at': now()}), updated_at=now(), actor=actor)
            write_atomic_text(self.path, json.dumps(saved))
            (self.directory / (kind + '.json')).unlink(missing_ok=True)
        return self.view(editable=True)

    @staticmethod
    def check_revision(saved, revision):
        if saved['revision'] != revision:
            raise EnvironmentError('Connections changed. Reload them before saving or collecting.', 'RESOURCE_CONNECTION_CHANGED', 409)

    def fetch(self, address, token, resource, database):
        try:
            address = endpoint(address)
            context = ssl.create_default_context(cafile=self.settings.resource_agent_ca_file or None)
            with httpx.Client(verify=context, follow_redirects=False, trust_env=False, timeout=httpx.Timeout(25, connect=5)) as client:
                with client.stream('POST', address + '/collect', headers={'Authorization': 'Bearer ' + token},
                                   json={'resource': resource, 'database': database}) as response:
                    if response.status_code != 200:
                        code = 'RESOURCE_AUTHENTICATION_FAILED' if response.status_code == 401 else 'RESOURCE_COLLECTION_FAILED'
                        raise EnvironmentError('Cannot collect this resource. Check the collector connection, configured resource and access permissions.', code, 503)
                    data = bytearray()
                    for chunk in response.iter_bytes():
                        data.extend(chunk)
                        if len(data) > 1_000_000:
                            raise ValueError()
            value = json.loads(data)
            return validate_report(value, resource)
        except EnvironmentError:
            raise
        except (httpx.HTTPError, ValueError, OSError, ValidationError) as exc:
            raise EnvironmentError('Collector unavailable or returned invalid information. Check its address, TLS trust and service status.',
                                   'RESOURCE_COLLECTOR_UNAVAILABLE', 503) from exc

    def collect(self, kind, revision):
        if kind not in KINDS:
            raise EnvironmentError('Unknown resource.', 'INVALID_RESOURCE')
        saved = self.read()
        self.check_revision(saved, revision)
        value = saved['connections'][kind]
        same = value['location'] == 'same_machine'
        address = self.settings.resource_agent_url if same else value['endpoint']
        try:
            token = self.settings.resource_agent_token.get_secret_value() if same else decrypt_secret(value.get('token_enc'))
        except ValueError as exc:
            raise EnvironmentError('Cannot read the saved collector credential. Ask an administrator to save it again.', 'RESOURCE_CREDENTIAL_UNAVAILABLE', 503) from exc
        if not address or not token:
            raise EnvironmentError('Configure the collector on the Tool host.' if same else 'Save the other machine collector address and token first.',
                                   'RESOURCE_COLLECTOR_NOT_CONFIGURED', 409)
        result = self.fetch(address, token, kind, value['database'])
        with self.edit_lock():
            if self.read()['connections'][kind] != value:
                raise EnvironmentError('Connection changed while collecting. Collect again.', 'RESOURCE_CONNECTION_CHANGED', 409)
            result.update(checked_at=now(), location=value['location'], connection_signature=self.connection_signature(value))
            write_atomic_text(self.directory / (kind + '.json'), json.dumps(result, ensure_ascii=False))
        return result


class ReportModel(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Connector(ReportModel):
    port: int = Field(ge=1, le=65535)
    protocol: str = Field(max_length=200)
    secure: bool
    listening: bool


class ServerDetails(ReportModel):
    path: str = Field(max_length=4096)
    connectors: list[Connector] = Field(max_length=20)
    applications: list[str] = Field(max_length=100)
    startup_available: bool
    shutdown_available: bool


class TableInfo(ReportModel):
    schema_name: str = Field(alias='schema', max_length=63)
    table: str = Field(max_length=63)
    estimated_rows: int = Field(ge=0)
    table_bytes: int = Field(ge=0)
    index_bytes: int = Field(ge=0)


class DatabaseDetails(ReportModel):
    database: str = Field(max_length=63)
    version: str = Field(max_length=200)
    databases: list[str] = Field(max_length=100)
    tables: list[TableInfo] = Field(max_length=500)
    table_limit: Literal[500]
    row_counts: Literal['estimated']


class RepoEntry(ReportModel):
    name: str = Field(max_length=255)
    kind: Literal['git', 'svn_working_copy', 'svn_repository', 'directory']


class RepositoryDetails(ReportModel):
    path: str = Field(max_length=4096)
    kind: Literal['git', 'svn_working_copy', 'svn_repository', 'directory']
    entries: list[RepoEntry] = Field(max_length=100)
    entry_limit: Literal[100]


def validate_report(value, kind):
    if not isinstance(value, dict) or set(value) != {'resource', 'host', 'platform', 'details'} or value['resource'] != kind:
        raise ValueError('Invalid collector report.')
    if any(not isinstance(value[k], str) or not value[k] or len(value[k]) > 255 for k in ('host', 'platform')):
        raise ValueError('Invalid collector host.')
    model = {'server': ServerDetails, 'database': DatabaseDetails, 'repository': RepositoryDetails}[kind]
    return {**value, 'details': model.model_validate(value['details']).model_dump(by_alias=True)}
