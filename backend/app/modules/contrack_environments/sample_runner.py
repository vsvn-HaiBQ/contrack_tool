"""Isolated data-sample jobs for the existing host runner. Standard library only."""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import uuid
from pathlib import Path

SAMPLE_PROTOCOL = 6

if __package__:
    from .host_runner import DB_NAME, RUN_ID, RunnerError, atomic, change_jdbc, health_diagnostic, inside, sampling_helper_fingerprint, save_json, sha256, stamp
    from .sample_profile import ProfileError, TEMPORAL_TYPES, fingerprint, generation_spec, literal, make_plan, qi, relation, table_key
    from .source_model import effective_metadata
else:
    from host_runner import DB_NAME, RUN_ID, RunnerError, atomic, change_jdbc, health_diagnostic, inside, sampling_helper_fingerprint, save_json, sha256, stamp
    from sample_profile import ProfileError, TEMPORAL_TYPES, fingerprint, generation_spec, literal, make_plan, qi, relation, table_key
    from source_model import effective_metadata


SCHEMA_SQL = r"""
SELECT COALESCE(json_agg(t ORDER BY t.schema,t.name),'[]'::json)::text FROM (
 SELECT n.nspname AS schema,c.relname AS name,c.relkind AS kind,c.relispartition AS partition,c.relrowsecurity AS rls,
 pg_total_relation_size(c.oid) AS bytes,
 COALESCE((SELECT json_agg(json_build_object('name',a.attname,'type',ty.typname,
 'sql_type',format_type(a.atttypid,a.atttypmod),'nullable',NOT a.attnotnull,
 'generated',a.attgenerated <> '','identity',a.attidentity <> '',
 'default',pg_get_expr(d.adbin,d.adrelid)) ORDER BY a.attnum)
 FROM pg_attribute a JOIN pg_type ty ON ty.oid=a.atttypid
 LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum
 WHERE a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped),'[]'::json) AS columns,
 COALESCE((SELECT json_agg(a.attname ORDER BY k.ord) FROM pg_constraint co,
 unnest(co.conkey) WITH ORDINALITY k(num,ord),pg_attribute a
 WHERE co.conrelid=c.oid AND co.contype='p' AND a.attrelid=c.oid AND a.attnum=k.num),'[]'::json) AS pk,
 COALESCE((SELECT json_agg(u.cols) FROM (SELECT array_agg(a.attname ORDER BY k.ord) AS cols
 FROM pg_constraint co,unnest(co.conkey) WITH ORDINALITY k(num,ord),pg_attribute a
 WHERE co.conrelid=c.oid AND co.contype='u' AND a.attrelid=c.oid AND a.attnum=k.num GROUP BY co.oid) u),'[]'::json) AS unique,
 COALESCE((SELECT json_agg(json_build_object('name',co.conname,'schema',pn.nspname,'table',pc.relname,'match',co.confmatchtype,
 'columns',(SELECT json_agg(a.attname ORDER BY k.ord) FROM unnest(co.conkey) WITH ORDINALITY k(num,ord)
 JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum=k.num),
 'references',(SELECT json_agg(a.attname ORDER BY k.ord) FROM unnest(co.confkey) WITH ORDINALITY k(num,ord)
 JOIN pg_attribute a ON a.attrelid=pc.oid AND a.attnum=k.num)) ORDER BY co.conname)
 FROM pg_constraint co JOIN pg_class pc ON pc.oid=co.confrelid JOIN pg_namespace pn ON pn.oid=pc.relnamespace
 WHERE co.conrelid=c.oid AND co.contype='f'),'[]'::json) AS fks,
 COALESCE((SELECT json_agg(json_build_object('name',ic.relname,'unique',i.indisunique,'method',am.amname,
 'simple',i.indexprs IS NULL AND i.indpred IS NULL AND i.indnatts=i.indnkeyatts
          AND NOT EXISTS(SELECT 1 FROM unnest(i.indoption::smallint[]) opt WHERE opt<>0),
 'columns',(SELECT json_agg(a.attname ORDER BY k.ord) FROM unnest(i.indkey::smallint[]) WITH ORDINALITY k(num,ord)
 LEFT JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum=k.num),
 'definition',pg_get_indexdef(i.indexrelid)) ORDER BY ic.relname)
 FROM pg_index i JOIN pg_class ic ON ic.oid=i.indexrelid JOIN pg_am am ON am.oid=ic.relam
 WHERE i.indrelid=c.oid),'[]'::json) AS indexes,
 (SELECT count(*) FROM pg_trigger tr WHERE tr.tgrelid=c.oid AND NOT tr.tgisinternal AND tr.tgenabled <> 'D') AS triggers,
 COALESCE((SELECT json_agg(pg_get_constraintdef(co.oid) ORDER BY co.conname) FROM pg_constraint co
 WHERE co.conrelid=c.oid AND co.contype='c'),'[]'::json) AS checks
 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
 WHERE c.relkind IN ('r','p') AND n.nspname NOT LIKE 'pg_%' AND n.nspname <> 'information_schema'
) t
"""


def safe_reference(table, fk):
    """Only schema identifiers and known evidence labels, never row values or SQL."""
    valid = lambda value: isinstance(value, str) and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_$]{0,62}', value)
    if (not all(valid(value) for value in (table.get('schema'), table.get('name'), fk.get('schema'), fk.get('table')))
            or not isinstance(fk.get('columns'), list) or not isinstance(fk.get('references'), list)
            or not 1 <= len(fk['columns']) == len(fk['references']) <= 32
            or not all(valid(value) for value in [*fk['columns'], *fk['references']])):
        return None
    result = {'table': table_key(table), 'columns': list(fk['columns']),
              'parent': fk['schema'] + '.' + fk['table'], 'parent_columns': list(fk['references']),
              'kind': 'sampling' if fk.get('sample_evidence') else 'database_fk',
              'match': 'FULL' if fk.get('match') == 'f' else 'SIMPLE'}
    evidence = fk.get('sample_evidence')
    if isinstance(evidence, str) and evidence in {'declared_orm', 'inferred_query', 'feature_ownership_policy', 'project_scope',
                    'scoped_key_policy', 'domain_scope_policy', 'trace_endpoint_policy', 'trace_status_policy', 'file_flag_user_policy',
                    'scoped_repository_policy', 'tree_product_file_policy'}:
        result['evidence'] = evidence
    return result


class SampleReferenceError(RunnerError):
    def __init__(self, table, fk):
        super().__init__('SAMPLE_SAMPLING_REFERENCE_INVALID' if fk.get('sample_evidence') else 'SAMPLE_FOREIGN_KEY_INVALID')
        self.reference = safe_reference(table, fk)


class SampleKeySpaceError(RunnerError):
    def __init__(self, table, entry, actual):
        super().__init__('SAMPLE_KEY_SPACE_EXHAUSTED')
        spec = entry['generation']
        self.key_space = {'table': table_key(table), 'allocation_key': spec.get('allocation_key', spec['key']),
                          'existing': entry['existing'], 'target': entry['target'], 'actual': actual,
                          'missing_rows': max(0, entry['target'] - actual), 'scope': table.get('sample_scope', {})}


class TreeFilesError(RunnerError):
    def __init__(self, report):
        super().__init__('SAMPLE_TREE_FILES_INVALID')
        self.tree_files = report


def tree_files_diagnostic(exc):
    if not isinstance(exc, TreeFilesError):
        return ''
    report = exc.tree_files
    rows = [*report['unfiltered_duplicates'], *report['same_tag_duplicates'], *report['user_tag_duplicates'], *report['current_mapping_conflicts']]
    keys = sorted({str(row.get('product_uuid')) for row in rows})[:10]
    return (' tree-files: ' + report['table'] + '; destination=' + json.dumps(report['where'], sort_keys=True)
            + '; affected product UUIDs=' + json.dumps(keys, ensure_ascii=False)
            + '. Inspect tree-files-audit.json; tag versions were retained.')


def key_space_diagnostic(exc):
    if not isinstance(exc, SampleKeySpaceError):
        return ''
    data = exc.key_space
    return (' Table: ' + data['table'] + '; existing=' + str(data['existing']) + '; target=' + str(data['target'])
            + '; actual=' + str(data['actual']) + '; missing=' + str(data['missing_rows'])
            + '; allocation_key=(' + ', '.join(data['allocation_key']) + ')'
            + ('; destination=' + json.dumps(data['scope'], ensure_ascii=False, sort_keys=True) if data['scope'] else '') + '.')


def reference_diagnostic(exc):
    if not isinstance(exc, SampleReferenceError) or not exc.reference:
        return ''
    ref = exc.reference
    return (' Reference: ' + ref['table'] + '(' + ', '.join(ref['columns']) + ') -> '
            + ref['parent'] + '(' + ', '.join(ref['parent_columns']) + '); kind=' + ref['kind']
            + ('; evidence=' + ref['evidence'] if ref.get('evidence') else '') + '; match=' + ref['match'] + '.')


class SampleRunner:
    def __init__(self, host):
        self.h = host
        self.root = host.root
        self.jobs = inside(inside(self.root, host.layout['runs']), 'data-samples')

    def job(self, job_id):
        if not isinstance(job_id, str) or not RUN_ID.fullmatch(job_id):
            raise RunnerError('INVALID_SAMPLE_JOB')
        return inside(self.jobs, job_id)

    def read(self, path):
        return json.loads(path.read_text(encoding='utf-8'))

    def sql(self, database, query):
        return self.h.pg_command('psql', ['-X', '-qAt', '--no-password', '-U', self.h.pg['user'],
            '--set=ON_ERROR_STOP=1', '--dbname=' + database, '--command=' + query], capture=True,
            timeout=self.h.config.get('command_timeout', 1800))

    def source(self):
        current = inside(inside(self.root, self.h.layout['current']), 'version.yaml')
        raw = current.read_bytes()
        value = json.loads(raw)
        database = value.get('database', '')
        run_id = value.get('run_id', '')
        if value.get('operation_mode') != 'switch_version' or value.get('status') != 'RUNNING' or \
                not isinstance(database, str) or not DB_NAME.fullmatch(database) or not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id):
            raise RunnerError('SAMPLE_ENVIRONMENT_NOT_READY')
        previous_dir = inside(inside(self.root, self.h.layout['runs']), run_id)
        previous = self.read(previous_dir / 'state.yaml')
        if previous.get('status') != 'READY' or not self.h.target.is_file():
            raise RunnerError('SAMPLE_ENVIRONMENT_NOT_READY')
        expected_war = self.read(previous_dir / 'host-request.json')['recipe']['war_sha256']
        if sha256(self.h.target) != expected_war or self.h.parallel_apps():
            raise RunnerError('SAMPLE_SOURCE_WAR_CHANGED')
        # Replacing the selected URL with its recorded name must be a no-op.
        jdbc = self.h.jdbc.read_bytes()
        if change_jdbc(jdbc.decode('utf-8'), self.h.config['jdbc'], database).encode('utf-8') != jdbc:
            raise RunnerError('SAMPLE_JDBC_DATABASE_MISMATCH')
        signature = fingerprint({'current': raw.hex(), 'jdbc': jdbc.hex(), 'war': sha256(self.h.target)})
        return {'signature': signature, 'database': database, 'schema_version': value.get('schema_version'),
                'war': value.get('war'), 'run_id': run_id, 'current': value}

    def require_source(self, expected):
        source = self.source()
        if source['signature'] != expected['signature']:
            raise RunnerError('SAMPLE_SOURCE_CHANGED')
        return source

    def inspect(self, database):
        metadata = json.loads(self.sql(database, SCHEMA_SQL))
        if not isinstance(metadata, list) or len(metadata) > 2000:
            raise RunnerError('SAMPLE_SCHEMA_UNSUPPORTED')
        for table in metadata:
            table['count'] = int(self.sql(database, 'SELECT count(*) FROM ' + relation(table)))
            if table['name'] == 'tree' and {'project_id', 'branch_uuid', 'product_uuid', 'file_uuid'}.issubset(c['name'] for c in table['columns']):
                table['tree_allocated_products'] = int(self.sql(database, self.tree_allocations_query(table)))
            if table['name'] == 'file' and any(c['name'] == 'repository_path' and c['type'] in ('text', 'varchar', 'bpchar') for c in table['columns']):
                table['file_path_seed_rows'] = int(self.sql(database, 'SELECT count(*) FROM ' + relation(table)
                    + ' WHERE "repository_path" IS NOT NULL AND btrim("repository_path")<>\'\''))
            if table['name'] != 'project' and any(c['name'] == 'project_id' for c in table['columns']):
                child_type = next((c['type'] for c in table['columns'] if c['name'] == 'project_id'), None)
                parent = next((t for t in metadata if t['schema'] == table['schema'] and t['name'] == 'project'), None)
                parent_type = next((c['type'] for c in (parent or {}).get('columns', []) if c['name'] == 'project_id'), None)
                if child_type and parent_type and (child_type == parent_type or {child_type, parent_type}.issubset({'text', 'varchar', 'bpchar', 'name'})
                                                   or {child_type, parent_type}.issubset({'int2', 'int4', 'int8'})):
                    table['orphan_project_rows'] = int(self.sql(database, 'SELECT count(*) FROM ' + relation(table) + ' c WHERE ' + self.project_orphan_condition(table)))
                    if table['name'] == 'file' and table['orphan_project_rows'] and 'file_path_seed_rows' in table:
                        table['retained_file_path_seed_rows'] = int(self.sql(database, 'SELECT count(*) FROM ' + relation(table)
                            + ' c WHERE "repository_path" IS NOT NULL AND btrim("repository_path")<>\'\' AND NOT('
                            + self.project_orphan_condition(table) + ')'))
        return metadata

    @staticmethod
    def schema_hash(metadata):
        return fingerprint([{k: v for k, v in t.items() if k not in ('count', 'bytes', 'file_path_seed_rows', 'orphan_project_rows', 'retained_file_path_seed_rows', 'tree_allocated_products')} for t in metadata])

    @staticmethod
    def tree_allocations_query(table, where=None):
        return ('SELECT count(DISTINCT ("project_id","branch_uuid","product_uuid")) FROM ' + relation(table)
                + ' WHERE "product_uuid" IS NOT NULL AND "product_uuid"::text NOT IN (\'\',\'0\')'
                + (' AND (' + SampleRunner.scope_condition(table, where) + ')' if where else ''))

    @staticmethod
    def scope_condition(table, where=None):
        columns = {c['name'] for c in table['columns']}
        return ' AND '.join(qi(c) + '::text=' + literal(value) for c, value in (where or table.get('sample_scope', {})).items()
                            if c in columns) or 'TRUE'

    def inspect_scopes(self, database, profile, metadata):
        if 'distribution' not in profile:
            return None
        contexts, counts, issues, tree_allocations = [], {}, [], {}
        catalog = {table_key(t): t for t in metadata}
        for table in metadata:
            if table['name'] != 'branch' or not {'project_id', 'branch_uuid'}.issubset(c['name'] for c in table['columns']):
                continue
            project = catalog.get(table['schema'] + '.project')
            if not project or not any(c['name'] == 'project_id' for c in project['columns']):
                continue
            project_name = 'p."project_name"::text' if any(c['name'] == 'project_name' for c in project['columns']) else 'p."project_id"::text'
            branch_name = 'b."branch_name"::text' if any(c['name'] == 'branch_name' for c in table['columns']) else 'b."branch_uuid"::text'
            retained = ' AND b."removed" IS NOT TRUE' if any(c['name'] == 'removed' and c['type'] == 'bool' for c in table['columns']) else ''
            query = ('SELECT COALESCE(json_agg(x),\'[]\'::json)::text FROM (SELECT '
                + literal(table['schema']) + ' AS schema,b."project_id"::text AS project,b."branch_uuid"::text AS branch,'
                + project_name + ' AS project_name,' + branch_name + ' AS branch_name FROM ' + relation(table)
                + ' b JOIN ' + relation(project) + ' p ON p."project_id"=b."project_id"'
                + ' WHERE b."project_id" IS NOT NULL AND b."branch_uuid" IS NOT NULL'
                + retained
                + ' ORDER BY b."project_id",b."branch_uuid" LIMIT 2001) x')
            contexts.extend(json.loads(self.sql(database, query)))
        if len(contexts) > 2000:
            issues.append('More than 2000 baseline branches; use a smaller demo baseline before choosing destinations.')
            contexts = contexts[:2000]
        # Project-only destinations also include valid projects without branches.
        for table in metadata:
            if table['name'] == 'project' and any(c['name'] == 'project_id' for c in table['columns']):
                query = ('SELECT COALESCE(json_agg(x),\'[]\'::json)::text FROM (SELECT '
                    + literal(table['schema']) + ' AS schema,"project_id"::text AS project,\'\'::text AS branch,'
                    + '"project_id"::text AS project_name,\'\'::text AS branch_name FROM ' + relation(table)
                    + ' WHERE "project_id" IS NOT NULL ORDER BY "project_id" LIMIT 2001) x')
                projects = json.loads(self.sql(database, query))
                if len(projects) > 2000:
                    issues.append('More than 2000 baseline projects; use a smaller demo baseline.')
                contexts.extend(projects[:2000])
        available = {(c['schema'], c['project'], c['branch']) for c in contexts}
        distribution = profile['distribution']
        for mapping in distribution['mappings']:
            schemas = {r['schema'] for r in distribution['measurements']
                       if (r['project'], r['branch']) == (mapping['project'], mapping['branch'])}
            if not all((schema, mapping['target_project'], mapping['target_branch']) in available for schema in schemas):
                issues.append('A mapped destination does not exist in every selected schema. Run Preview and choose an existing destination.')
                continue
            where = {'project_id': mapping['target_project']}
            if mapping['branch']:
                where['branch_uuid'] = mapping['target_branch']
            scoped_counts = {}
            allocated = {}
            for table in metadata:
                columns = {c['name'] for c in table['columns']}
                if 'project_id' in columns:
                    scoped_counts[table_key(table)] = int(self.sql(database, 'SELECT count(*) FROM ' + relation(table)
                                                              + ' WHERE ' + self.scope_condition(table, where)))
                    if table['name'] == 'tree' and {'branch_uuid', 'product_uuid', 'file_uuid'}.issubset(columns):
                        allocated[table_key(table)] = int(self.sql(database, self.tree_allocations_query(table, where)))
            counts[fingerprint(where)] = scoped_counts
            tree_allocations[fingerprint(where)] = allocated
        for row in distribution['measurements']:
            table = catalog.get(table_key(row))
            required = {'project_id', 'branch_uuid'} if row['scope'] == 'branch' else {'project_id'}
            if table and not required.issubset(c['name'] for c in table['columns']):
                issues.append(table_key(row) + ': collected scope is incompatible with the live table columns; correct the collector mapping.')
        return {'contexts': contexts, 'counts': counts, 'issues': issues, 'tree_allocations': tree_allocations}

    @staticmethod
    def seed_query(table, spec, entry=None):
        predicates = []
        if table.get('sample_scope'):
            predicates.append(SampleRunner.scope_condition(table))
        for name in table.get('source_model_required_paths', []):
            if name not in (entry or {}).get('columns', {}) and not table.get('source_model_filename_fallback'):
                predicates.append(qi(name) + ' IS NOT NULL AND btrim(' + qi(name) + ')<>\'\'')
        return ('SELECT * FROM ' + relation(table) + (' WHERE ' + ' AND '.join(predicates) if predicates else '')
                + ' ORDER BY ' + ','.join(qi(c) for c in spec['key']) + ' LIMIT 1')

    def check_business_values(self, database, table):
        for group in table.get('source_model_unique_groups', []):
            query = ('SELECT EXISTS(SELECT 1 FROM ' + relation(table) + ' GROUP BY '
                     + ','.join(qi(c) for c in group) + ' HAVING count(*)>1)')
            if self.sql(database, query) == 't':
                raise RunnerError('SAMPLE_DUPLICATE_REPOSITORY_IN_BRANCH')

    @staticmethod
    def reference_query(table, fk, retained_only=False):
        present = ' AND '.join('c.' + qi(c) + ' IS NOT NULL' for c in fk['columns'])
        for column in fk.get('sample_empty_optional', []) if fk.get('sample_evidence') else []:
            present += ' AND c.' + qi(column) + "<>''"
        match = ' AND '.join('p.' + qi(p) + '=c.' + qi(c) for c, p in zip(fk['columns'], fk['references']))
        parent = qi(fk['schema']) + '.' + qi(fk['table'])
        invalid = f'({present} AND NOT EXISTS (SELECT 1 FROM {parent} p WHERE {match}))'
        if fk.get('match') == 'f':
            some_null = ' OR '.join('c.' + qi(c) + ' IS NULL' for c in fk['columns'])
            some_present = ' OR '.join('c.' + qi(c) + ' IS NOT NULL' for c in fk['columns'])
            invalid += f' OR (({some_null}) AND ({some_present}))'
        retained = ' AND NOT(' + SampleRunner.project_orphan_condition(table) + ')' if retained_only else ''
        return f'SELECT EXISTS(SELECT 1 FROM {relation(table)} c WHERE ({invalid}){retained})'

    @staticmethod
    def project_orphan_condition(table):
        parent = qi(table['schema']) + '."project"'
        return 'c."project_id" IS NOT NULL AND NOT EXISTS(SELECT 1 FROM ' + parent + ' p WHERE p."project_id"=c."project_id")'

    def clean_baseline_orphans(self, database, metadata):
        reports, pending = [], {}
        for table in metadata:
            expected = table.get('orphan_project_rows', 0)
            if not table.get('source_model_orphan_cleanup') or not expected:
                continue
            if not DB_NAME.fullmatch(database) or not database.startswith('ct_ds_'):
                raise RunnerError('INVALID_SAMPLE_DATASET')
            incoming = any(not fk.get('sample_evidence') and fk['schema'] == table['schema'] and fk['table'] == table['name']
                           and child['count'] and (('project_id', 'project_id') not in zip(fk['columns'], fk['references']) or
                           (child.get('orphan_project_rows', child['count']) > 0 and not child.get('source_model_orphan_cleanup')))
                           for child in metadata for fk in child['fks'])
            if (table.get('source_model_cleanup_blocked') or incoming
                    or table.get('triggers') or table.get('partition') or table.get('rls') or table.get('kind') != 'r'):
                raise RunnerError('SAMPLE_BASELINE_CLEANUP_BLOCKED')
            pending[table_key(table)] = table
        ordered = []
        while pending:
            referenced = {fk['schema'] + '.' + fk['table'] for child in pending.values() for fk in child['fks'] if not fk.get('sample_evidence')}
            leaves = sorted(set(pending) - referenced)
            if not leaves:
                raise RunnerError('SAMPLE_BASELINE_CLEANUP_BLOCKED')
            for key in leaves:
                ordered.append(pending.pop(key))
        for table in ordered:
            expected = table['orphan_project_rows']
            query = ('WITH removed AS (DELETE FROM ' + relation(table) + ' c WHERE '
                     + self.project_orphan_condition(table) + ' RETURNING 1) SELECT count(*) FROM removed')
            removed = int(self.sql(database, query))
            if removed != expected or removed > table['count']:
                raise RunnerError('SAMPLE_PLAN_CHANGED')
            table['count'] -= removed
            table['orphan_project_rows'] = 0
            if table['name'] == 'file' and 'file_path_seed_rows' in table:
                table['file_path_seed_rows'] = table.get('retained_file_path_seed_rows', -1)
            reports.append({'table': table_key(table), 'excluded_rows': removed, 'reason': 'missing_project'})
        return reports

    def reference_errors(self, database, metadata, maximum=20, exclude_planned_cleanup=False):
        errors = []
        for table in metadata:
            if not table['count']:
                continue
            for fk in table['fks']:
                if fk.get('sample_evidence') and fk.get('sample_soft_reference'):
                    continue
                retained_only = bool(exclude_planned_cleanup and table.get('source_model_orphan_cleanup')
                                     and table.get('orphan_project_rows') and not table.get('source_model_cleanup_blocked'))
                if self.sql(database, self.reference_query(table, fk, retained_only)) == 't':
                    errors.append(SampleReferenceError(table, fk))
                    if len(errors) >= maximum:
                        return errors
        return errors

    @staticmethod
    def sample_filename(value):
        # The label is deterministic, one level, and independent of unsafe ID characters.
        return "E'sample_'||md5((" + value + ")::text)||E'.dat'"

    def fill_missing_file_names(self, database, table):
        if not table.get('source_model_filename_fallback') or not table['count']:
            return
        if not DB_NAME.fullmatch(database) or not database.startswith('ct_ds_'):
            raise RunnerError('INVALID_SAMPLE_DATASET')
        if table.get('file_path_seed_rows', -1) >= table['count']:
            return
        if table.get('triggers') or table.get('kind') != 'r' or table.get('partition') or table.get('rls'):
            raise RunnerError('SAMPLE_PREVIEW_REQUIRED')
        self.sql(database, 'UPDATE ' + relation(table) + ' SET "repository_path"='
                 + self.sample_filename('"file_uuid"') + ' WHERE "repository_path" IS NULL OR btrim("repository_path")=\'\'')

    @staticmethod
    def file_created_at_column(table):
        if table['name'] == 'file':
            return next((c for c in table['columns'] if c['name'] == 'created_at'), None)
        return None

    @staticmethod
    def valid_file_created_at(column, expression):
        if column['type'] not in TEMPORAL_TYPES or column.get('generated'):
            raise RunnerError('SAMPLE_FILE_CREATED_AT_UNSUPPORTED')
        typ = column['sql_type']
        # PostgreSQL also accepts infinity and dates outside System.DateTime's range.
        return (f'({expression}) IS NOT NULL AND isfinite(({expression}))'
                + f" AND ({expression})>='0001-01-01'::{typ} AND ({expression})<'10000-01-01'::{typ}")

    def file_created_at_expression(self, table, column, entry=None, seed=1, has_seed=False, ordinal='g.i'):
        candidates = ['s."created_at"'] if has_seed else []
        if entry and 'created_at' in entry['columns']:
            raw_table = {**table, 'sample_raw_created_at': True}
            candidates.append(self.column_expression(raw_table, column, entry, seed, table['count'], False, [], ordinal))
        if column.get('default'):
            candidates.append('(' + column['default'] + ')::' + column['sql_type'])
        checked = ['CASE WHEN ' + self.valid_file_created_at(column, candidate)
                   + ' THEN (' + candidate + ') END' for candidate in candidates]
        checked.append('CURRENT_TIMESTAMP::' + column['sql_type'])
        return 'COALESCE(' + ','.join(checked) + ')' if candidates else checked[0]

    def fill_missing_file_created_at(self, database, table, entry):
        column = self.file_created_at_column(table)
        if not column or entry.get('protected'):
            return []
        reports = []
        for scoped in entry.get('scope_targets', []):
            if not scoped['existing']:
                continue
            where = scoped['where']
            # Never broaden a destination repair because a scope column is missing.
            names = {c['name'] for c in table['columns']}
            if (not where or 'project_id' not in where or not set(where).issubset({'project_id', 'branch_uuid'})
                    or not set(where).issubset(names)):
                raise RunnerError('SAMPLE_FILE_CREATED_AT_SCOPE_REQUIRED')
            if not DB_NAME.fullmatch(database) or not database.startswith('ct_ds_'):
                raise RunnerError('INVALID_SAMPLE_DATASET')
            if table.get('triggers') or table.get('kind') != 'r' or table.get('partition') or table.get('rls'):
                raise RunnerError('SAMPLE_PREVIEW_REQUIRED')
            valid = self.valid_file_created_at(column, '"created_at"')
            query = ('WITH repaired AS (UPDATE ' + relation(table) + ' SET "created_at"='
                     + self.file_created_at_expression(table, column, entry)
                     + ' WHERE (' + self.scope_condition(table, where) + ') AND NOT(' + valid
                     + ') RETURNING 1) SELECT count(*) FROM repaired')
            count = int(self.sql(database, query))
            reports.append({'table': table_key(table), 'where': where, 'column': 'created_at', 'repaired_rows': count})
        return reports

    def check_file_created_at(self, database, plan, catalog):
        checked = []
        for entry in plan['tables']:
            table = catalog[table_key(entry)]
            column = self.file_created_at_column(table)
            if not column:
                continue
            valid = self.valid_file_created_at(column, '"created_at"')
            scopes = [t['where'] for t in entry['scope_targets']] if 'scope_targets' in entry else [None]
            for where in scopes:
                if where and not set(where).issubset(c['name'] for c in table['columns']):
                    raise RunnerError('SAMPLE_FILE_CREATED_AT_SCOPE_REQUIRED')
                query = ('SELECT EXISTS(SELECT 1 FROM ' + relation(table) + ' WHERE ('
                         + self.scope_condition(table, where) + ') AND NOT(' + valid + '))')
                if self.sql(database, query) == 't':
                    raise RunnerError('SAMPLE_FILE_CREATED_AT_REQUIRED')
                checked.append({'table': table_key(table), 'where': where, 'invalid_rows': 0})
        return checked

    @staticmethod
    def tree_files_audit_query(tree, file, catalog, where=None):
        names = {c['name'] for c in tree['columns']}
        field = lambda name: 't.' + qi(name) + '::text' if name in names else 'NULL::text'
        scope = ' AND '.join('t.' + qi(c) + '::text=' + literal(v) for c, v in (where or {}).items()) or 'TRUE'
        tf = ('tf AS MATERIALIZED (SELECT t."project_id"::text AS project_id,t."branch_uuid"::text AS branch_uuid,'
              't."product_uuid"::text AS product_uuid,t."tree_uuid"::text AS tree_uuid,t."domain_uuid"::text AS domain_uuid,'
              'f."file_uuid"::text AS file_uuid,f."repository_uuid"::text AS repository_uuid,'
              + field('repository_uuid') + ' AS tree_repository_uuid,' + field('tag_uuid') + ' AS tag_uuid FROM '
              + relation(tree) + ' t JOIN ' + relation(file) + ' f ON t."project_id"=f."project_id"'
              ' AND t."branch_uuid"=f."branch_uuid" AND t."file_uuid"=f."file_uuid" WHERE (' + scope
              + ') AND t."domain_uuid"::text<>\'unmanaged\')')
        identity = 'project_id,branch_uuid,product_uuid,tree_uuid,domain_uuid,file_uuid,repository_uuid'
        ctes = [tf, 'response AS (SELECT DISTINCT ' + identity + ' FROM tf)']
        schema = tree['schema']
        bir, ut = catalog.get(schema + '.branch_in_repository'), catalog.get(schema + '.user_tag')
        tagged = (bir and ut and {'project_id', 'branch_uuid', 'repository_uuid'}.issubset(c['name'] for c in bir['columns'])
                  and {'project_id', 'branch_uuid', 'repository_uuid', 'user_id', 'tag_uuid'}.issubset(c['name'] for c in ut['columns']))
        if tagged:
            viewer_where = ' AND '.join(qi(c) + '::text=' + literal(v) for c, v in (where or {}).items()) or 'TRUE'
            ctes.append('viewers AS (SELECT DISTINCT "user_id"::text AS user_id FROM ' + relation(ut)
                        + ' WHERE ' + viewer_where + ' UNION SELECT NULL::text)')
            ctes.append('filtered_raw AS (SELECT tf.*,v.user_id FROM tf CROSS JOIN viewers v LEFT JOIN '
                + relation(bir) + ' bir ON bir."project_id"::text=tf.project_id AND bir."branch_uuid"::text=tf.branch_uuid'
                ' AND bir."repository_uuid"::text=tf.repository_uuid LEFT JOIN ' + relation(ut)
                + ' ut ON ut."project_id"=bir."project_id" AND ut."branch_uuid"=bir."branch_uuid"'
                ' AND ut."repository_uuid"=bir."repository_uuid" AND ut."user_id"::text=v.user_id'
                ' WHERE CASE WHEN ut."tag_uuid" IS NOT NULL THEN tf.tag_uuid=ut."tag_uuid"::text ELSE tf.tag_uuid IS NULL END)')
            ctes.append('filtered AS (SELECT DISTINCT user_id,' + identity + ' FROM filtered_raw)')
            ut_names = {c['name'] for c in ut['columns']}
            ut_bir = 'u."branch_in_repository_uuid"::text' if 'branch_in_repository_uuid' in ut_names else 'NULL::text'
            selection_rows = ('SELECT DISTINCT u."user_id"::text AS user_id,u."project_id"::text AS project_id,'
                'u."branch_uuid"::text AS branch_uuid,u."repository_uuid"::text AS repository_uuid,'
                + ut_bir + ' AS branch_in_repository_uuid,u."tag_uuid"::text AS tag_uuid FROM ' + relation(ut)
                + ' u WHERE EXISTS(SELECT 1 FROM tf WHERE tf.project_id=u."project_id"::text'
                ' AND tf.branch_uuid=u."branch_uuid"::text AND tf.repository_uuid=u."repository_uuid"::text) LIMIT 301')
        else:
            ctes += ['filtered_raw AS (SELECT tf.*,NULL::text AS user_id FROM tf WHERE tag_uuid IS NULL)',
                     'filtered AS (SELECT DISTINCT user_id,' + identity + ' FROM filtered_raw)']
            selection_rows = 'SELECT NULL::text AS user_id WHERE FALSE'

        def duplicates(source, keys):
            return ('COALESCE((SELECT json_agg(x) FROM (SELECT ' + keys + ',count(*) AS response_rows FROM '
                    + source + ' GROUP BY ' + keys + ' HAVING count(*)>1 ORDER BY ' + keys + ' LIMIT 101) x),\'[]\'::json)')

        ctes.append('per_tag AS (SELECT DISTINCT tag_uuid,' + identity + ' FROM tf)')
        product = catalog.get(schema + '.product')
        if product and {'project_id', 'branch_uuid', 'product_uuid', 'file_uuid'}.issubset(c['name'] for c in product['columns']):
            mismatch = ('SELECT tf.*,p."file_uuid"::text AS product_file_uuid FROM tf JOIN ' + relation(product)
                + ' p ON p."project_id"::text=tf.project_id AND p."branch_uuid"::text=tf.branch_uuid'
                ' AND p."product_uuid"::text=tf.product_uuid WHERE tf.tag_uuid IS NULL AND ('
                'p."file_uuid"::text IS DISTINCT FROM tf.file_uuid OR (tf.tree_repository_uuid IS NOT NULL'
                ' AND tf.tree_repository_uuid<>\'\' AND tf.tree_repository_uuid<>tf.repository_uuid)) LIMIT 101')
        else:
            mismatch = 'SELECT * FROM tf WHERE FALSE'
        ctes.append('mapping_conflicts AS (' + mismatch + ')')
        return ('WITH ' + ','.join(ctes) + " SELECT json_build_object('unfiltered_duplicates',"
                + duplicates('response', 'project_id,branch_uuid,product_uuid')
                + ",'same_tag_duplicates'," + duplicates('per_tag', 'project_id,branch_uuid,tag_uuid,product_uuid')
                + ",'user_tag_duplicates'," + duplicates('filtered', 'user_id,project_id,branch_uuid,product_uuid')
                + ",'current_mapping_conflicts',COALESCE((SELECT json_agg(x) FROM mapping_conflicts x),'[]'::json)"
                + ",'user_tag_selections',COALESCE((SELECT json_agg(x) FROM (" + selection_rows + ") x),'[]'::json)"
                + ",'selection_join_includes_branch_in_repository_uuid',false"
                + ",'bindings',COALESCE((SELECT json_agg(x) FROM (SELECT DISTINCT * FROM tf WHERE (project_id,branch_uuid,product_uuid) IN ("
                  'SELECT project_id,branch_uuid,product_uuid FROM response GROUP BY project_id,branch_uuid,product_uuid HAVING count(*)>1'
                  ') LIMIT 301) x),\'[]\'::json),\'user_tag_filter_available\',' + ('true' if tagged else 'false') + ')::text')

    def audit_tree_files(self, database, plan, catalog):
        reports = []
        query_mode = self.h.config.get('data_samples', {}).get('tree_files_query_mode', 'unknown')
        if query_mode not in ('unknown', 'unfiltered', 'user_tag'):
            raise RunnerError('SAMPLE_TREE_FILES_QUERY_MODE_INVALID')
        for entry in plan['tables']:
            tree, file = catalog[table_key(entry)], catalog.get(entry['schema'] + '.file')
            if tree['name'] != 'tree' or not file:
                continue
            if not {'project_id', 'branch_uuid', 'product_uuid', 'file_uuid', 'tree_uuid', 'domain_uuid'}.issubset(c['name'] for c in tree['columns']):
                continue
            if not {'project_id', 'branch_uuid', 'file_uuid', 'repository_uuid'}.issubset(c['name'] for c in file['columns']):
                continue
            file_keys = [file['pk'], *file['unique'], *(i['columns'] for i in file['indexes'] if i.get('unique') and i.get('simple', True))]
            if not any(set(key) == {'project_id', 'branch_uuid', 'file_uuid'} for key in file_keys):
                raise RunnerError('SAMPLE_SOURCE_MODEL_MISMATCH')
            for where in ([s['where'] for s in entry['scope_targets']] if 'scope_targets' in entry else [None]):
                if where and not set(where).issubset(c['name'] for c in tree['columns']):
                    raise RunnerError('SAMPLE_SCOPE_ROW_COUNT_MISMATCH')
                report = json.loads(self.sql(database, self.tree_files_audit_query(tree, file, catalog, where)))
                needs_query_check = bool(query_mode == 'unknown' and report['unfiltered_duplicates'] and not report['user_tag_duplicates'])
                unsupported_filter = query_mode == 'user_tag' and not report['user_tag_filter_available']
                visible_duplicates = report['unfiltered_duplicates'] if query_mode == 'unfiltered' else report['user_tag_duplicates']
                report.update(table=table_key(tree), where=where, query_mode=query_mode,
                    requires_query_verification=needs_query_check or unsupported_filter,
                    blocking=bool(visible_duplicates or report['current_mapping_conflicts'] or needs_query_check or unsupported_filter))
                reports.append(report)
        return reports

    def dump(self, database, destination):
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open('wb') as output:
            os.chmod(destination, 0o600)
            result = subprocess.run(['docker', 'exec', '-i', self.h.pg['container'], 'pg_dump', '--no-password',
                                     '-U', self.h.pg['user'], '--format=custom', '--no-owner', '--dbname=' + database],
                                    cwd=self.h.cwd, stdout=output, stderr=subprocess.DEVNULL,
                                    timeout=self.h.config.get('command_timeout', 1800), check=False)
            output.flush()
            os.fsync(output.fileno())
        if result.returncode or not destination.stat().st_size:
            raise RunnerError('SAMPLE_DUMP_FAILED')

    def clone(self, source, database, directory):
        info = json.loads(self.sql(source, "SELECT json_build_object('encoding',pg_encoding_to_char(encoding),"
            "'collate',datcollate,'ctype',datctype,'provider',datlocprovider,'icu',daticulocale)::text "
            "FROM pg_database WHERE datname=current_database()"))
        archive = directory / 'source.dump'
        self.dump(source, archive)
        options = ['--no-password', '-U', self.h.pg['user'], '--template=template0', '--encoding=' + info['encoding'],
                   '--lc-collate=' + info['collate'], '--lc-ctype=' + info['ctype']]
        if info['provider'] == 'i':
            options += ['--locale-provider=icu', '--icu-locale=' + info['icu']]
        self.h.pg_command('createdb', [*options, '--', database])
        with archive.open('rb') as data:
            # Same PostgreSQL cluster: preserve grants to the existing application role.
            self.h.pg_command('pg_restore', ['--no-password', '-U', self.h.pg['user'], '--exit-on-error',
                '--single-transaction', '--no-owner', '--no-tablespaces', '--dbname=' + database], source=data)

    def column_expression(self, table, column, entry, seed, maximum, has_seed, generated=None, ordinal='g.i'):
        name, typ = column['name'], column['type']
        if name == 'created_at' and table['name'] == 'file' and not table.get('sample_raw_created_at'):
            self.valid_file_created_at(column, '"created_at"')
            return self.file_created_at_expression(table, column, entry, seed, has_seed, ordinal)
        if name in table.get('sample_scope', {}):
            return literal(table['sample_scope'][name]) + '::' + column['sql_type']
        # Stable namespace prevents generated IDs in two destinations sharing a UUID/label sequence.
        key_seed = str(seed) + ('_' + fingerprint(table['sample_scope'])[:16] if table.get('sample_scope') else '')
        if name in table.get('source_model_null_columns', []):
            return 'NULL::' + column['sql_type']
        rule = entry['columns'].get(name) or entry.get('auto_columns', {}).get(name)
        serial = f'({maximum}+{ordinal})'
        if rule:
            kind = rule['kind']
            if kind == 'constant':
                return literal(rule['value']) + '::' + column['sql_type']
            if kind == 'choice':
                vals = ','.join(literal(v) for v in rule['values'])
                return f'(ARRAY[{vals}]::' + column['sql_type'] + f'[])[1+(({ordinal}-1+{seed})%{len(rule["values"])})::int]'
            if kind == 'sequence':
                return f'({rule["start"]}+{ordinal}-1)::' + column['sql_type']
            if kind == 'text':
                text_ordinal = f'({table["count"]}+{ordinal})' if table.get('source_model_active') else ordinal
                return '(' + literal(rule.get('prefix', '')) + f'||{text_ordinal}::text||' + literal(rule.get('suffix', '')) + ')::' + column['sql_type']
            if kind == 'uuid':
                return 'md5(' + literal(f'{key_seed}:{table_key(table)}:{name}:') + f'||{ordinal}::text)::uuid'
        if name == 'repository_path' and table.get('source_model_filename_fallback'):
            key = next(c for c in table['columns'] if c['name'] == 'file_uuid')
            value = self.column_expression(table, key, entry, seed, maximum, has_seed, generated, ordinal)
            fallback = self.sample_filename(value)
            if has_seed:
                return ('(CASE WHEN s."repository_path" IS NULL OR btrim(s."repository_path")=\'\' THEN '
                        + fallback + ' ELSE s."repository_path" END)::' + column['sql_type'])
            return '(' + fallback + ')::' + column['sql_type']
        unique = name in (generated if generated is not None else generation_spec(table, entry)['generated_columns'])
        if unique:
            if typ in ('int2', 'int4', 'int8'):
                return serial + '::' + column['sql_type']
            if typ == 'uuid':
                return 'md5(' + literal(f'{key_seed}:{table_key(table)}:{name}:') + f'||{serial}::text)::uuid'
            if typ in ('text', 'varchar', 'bpchar'):
                if name.lower().endswith('uuid'):
                    return '(md5(' + literal(f'{key_seed}:{table_key(table)}:{name}:') + f'||{serial}::text)::uuid)::' + column['sql_type']
                if table.get('sample_scope'):
                    return 'md5(' + literal(f'{key_seed}:{table_key(table)}:{name}:') + f'||{serial}::text)::' + column['sql_type']
                return '(' + literal(f'ds{key_seed}_') + f'||{serial}::text)::' + column['sql_type']
            if typ in TEMPORAL_TYPES:
                return self.temporal_expression(column, ordinal, maximum)
            raise RunnerError('SAMPLE_COLUMN_RULE_REQUIRED')
        if has_seed:
            return 's.' + qi(name)
        if column.get('default'):
            return column['default']  # Trusted expression from this source database, never from the import.
        if not column['nullable'] and typ in TEMPORAL_TYPES:
            return self.temporal_expression(column, ordinal)
        if column['nullable']:
            return 'NULL::' + column['sql_type']
        raise RunnerError('SAMPLE_COLUMN_RULE_REQUIRED')

    @staticmethod
    def temporal_expression(column, ordinal, base=None):
        typ = column['type']
        base = base or ("date '2000-01-01'" if typ == 'date' else f"'2000-01-01 00:00:00+00'::{column['sql_type']}")
        step = f'({ordinal})::int' if typ == 'date' else f"({ordinal}) * interval '1 microsecond'"
        return f'({base} + {step})::{column["sql_type"]}'

    def parent_pool(self, table, catalog, endpoint_limit=None):
        ctes, joins, values = [], [], {}
        foreign_keys = []
        generation_fks = table.get('generation_fks', table['fks'])
        for fk in generation_fks:
            redundant = False
            if fk.get('sample_evidence'):
                expected = set(zip(fk['columns'], fk['references']))
                for other in generation_fks:
                    if len(other['columns']) <= len(fk['columns']):
                        continue
                    mapping = dict(zip(other['references'], other['columns']))
                    parent = catalog[other['schema'] + '.' + other['table']]
                    for inherited in parent['fks']:
                        if (inherited['schema'], inherited['table']) != (fk['schema'], fk['table']):
                            continue
                        if all(c in mapping for c in inherited['columns']):
                            composed = {(mapping[c], r) for c, r in zip(inherited['columns'], inherited['references'])}
                            if composed == expected:
                                redundant = True
            if not redundant:
                foreign_keys.append(fk)
        for index, fk in enumerate(foreign_keys):
            parent = catalog[fk['schema'] + '.' + fk['table']]
            alias = 'ds_parent' + str(index)
            refs = ','.join(qi(c) for c in fk['references'])
            present = ' AND '.join(qi(c) + ' IS NOT NULL' for c in fk['references'])
            if table.get('sample_scope'):
                present += ' AND ' + self.scope_condition(parent, table['sample_scope'])
            if endpoint_limit and fk.get('sample_evidence') == 'trace_endpoint_policy':
                rank = '__sample_endpoint_rank'
                while rank in fk['references']:
                    rank += '_'
                scoped = (f'SELECT {refs},row_number() OVER (PARTITION BY "project_id","branch_uuid" '
                          f'ORDER BY "product_uuid","element_uuid") AS {qi(rank)} FROM {relation(parent)} WHERE {present}')
                ctes.append(f'{alias} AS MATERIALIZED (SELECT {refs} FROM ({scoped}) ds_endpoints WHERE {qi(rank)}<={endpoint_limit})')
            else:
                ctes.append(f'{alias} AS MATERIALIZED (SELECT DISTINCT {refs} FROM {relation(parent)} WHERE {present})')
            conditions = [values[c] + '=' + alias + '.' + qi(ref) for c, ref in zip(fk['columns'], fk['references']) if c in values]
            joins.append(('JOIN ' + alias + ' ON ' + ' AND '.join(conditions)) if conditions else ('CROSS JOIN ' + alias) if joins else ('FROM ' + alias))
            for name, ref in zip(fk['columns'], fk['references']):
                values.setdefault(name, alias + '.' + qi(ref))
        for index, (name, choices) in enumerate(sorted(table.get('source_model_value_pools', {}).items())):
            column = next(c for c in table['columns'] if c['name'] == name)
            alias = 'ds_choice' + str(index)
            rows = ','.join('(' + literal(value) + '::' + column['sql_type'] + ')' for value in choices)
            ctes.append(alias + ' AS MATERIALIZED (SELECT * FROM (VALUES ' + rows + ') v(' + qi(name) + '))')
            condition = values.get(name)
            joins.append(('JOIN ' + alias + ' ON ' + condition + '=' + alias + '.' + qi(name)) if condition
                         else ('CROSS JOIN ' + alias) if joins else ('FROM ' + alias))
            values.setdefault(name, alias + '.' + qi(name))
        return ctes, joins, values

    def generate_joined(self, database, table, entry, catalog, seed, progress):
        """Generate free keys over coherent parent tuples, including source-informed references."""
        spec = entry['generation']
        target = relation(table)
        ctes, joins, values = self.parent_pool(table, catalog)
        selected = ','.join(expression + ' AS ' + qi(name) for name, expression in values.items())
        pool = ('ds_values AS MATERIALIZED (SELECT DISTINCT ' + selected + ' ' + ' '.join(joins) + ' LIMIT 100000)')
        pool_ctes = ','.join([*ctes, pool])
        pool_count = int(self.sql(database, 'WITH ' + pool_ctes + ' SELECT count(*) FROM ds_values'))
        if not pool_count:
            raise RunnerError('SAMPLE_PARENT_EMPTY')
        rank = '__sample_rank'
        while rank in values:
            rank += '_'
        ranked = ('ds_pool AS MATERIALIZED (SELECT *,row_number() OVER (ORDER BY ' + ','.join(qi(c) for c in values)
                  + f')-1 AS {qi(rank)} FROM ds_values)')
        columns, expressions = [], []
        for column in table['columns']:
            if column.get('generated'):
                continue
            name = column['name']
            maximum = table['count']
            if name in spec['generated_columns'] and column['type'] in ('int2', 'int4', 'int8'):
                maximum = int(self.sql(database, f'SELECT COALESCE(max({qi(name)}),0) FROM {target}'))
            if name in spec['generated_columns'] and column['type'] in TEMPORAL_TYPES:
                baseline = "date '2000-01-01'" if column['type'] == 'date' else f"'2000-01-01 00:00:00+00'::{column['sql_type']}"
                maximum = f'(SELECT COALESCE(max({qi(name)}),{baseline}) FROM {target})'
            expression = ('p.' + qi(name) if name in values else self.column_expression(
                table, column, entry, seed, maximum, bool(table['count']), spec['generated_columns']))
            columns.append(qi(name)); expressions.append(expression)
        seed_join = (' CROSS JOIN (' + self.seed_query(table, spec, entry) + ') s') if table['count'] else ''
        batch = max(1000, min(int(self.h.config.get('data_samples', {}).get('batch_rows', 100_000)), 1_000_000))
        for start in range(1, entry['additional'] + 1, batch):
            end = min(entry['additional'], start + batch - 1)
            sql = 'WITH ' + pool_ctes + ',' + ranked + f' INSERT INTO {target} ({",".join(columns)}) OVERRIDING SYSTEM VALUE SELECT '
            sql += ','.join(expressions) + f' FROM generate_series({start},{end}) g(i) JOIN ds_pool p ON p.{qi(rank)}=((g.i-1+{seed})%{pool_count})' + seed_join
            self.sql(database, sql)
            if progress:
                progress(table_key(table) + ': ' + str(end) + '/' + str(entry['additional']) + ' model-linked rows loaded')

    def generate_combinations(self, database, table, entry, catalog, seed, progress):
        """Unused FK-backed keys; shared local FK columns are equality joins, never independent draws."""
        spec = entry['generation']
        target = relation(table)
        trace = table.get('source_model_active') and table['name'].lower() in {'in_process_trace', 'inter_process_trace'}
        # Enough endpoints in any one context to cover the total target; otherwise retain
        # every endpoint in that context. This avoids sorting the full customer-sized square.
        endpoint_limit = math.isqrt(max(1, entry['target'])) + 2 if trace else None
        ctes, joins, values = self.parent_pool(table, catalog, endpoint_limit)
        allocation = spec.get('allocation_key', spec['key'])
        keys = [values[c] for c in allocation]
        present_key = ' AND '.join('old.' + qi(c) + '=' + values[c] for c in allocation)
        valid_pair = ''
        if trace:
            valid_pair = (' AND NOT (' + values['upper_product_uuid'] + '=' + values['lower_product_uuid']
                          + ' AND ' + values['upper_element_uuid'] + '=' + values['lower_element_uuid'] + ')')
        selected = ','.join(expression + ' AS ' + qi(name) for name, expression in values.items())
        ordering = ','.join(dict.fromkeys([*keys, *values.values()]))
        ordinal_name = '__ds_ordinal'
        while ordinal_name in {c['name'] for c in table['columns']}:
            ordinal_name += '_'
        ordinal = 'g.' + qi(ordinal_name)
        columns, expressions = [], []
        for column in table['columns']:
            if column.get('generated'):
                continue
            name = column['name']
            maximum = table['count']
            if name in spec['generated_columns'] and column['type'] in ('int2', 'int4', 'int8'):
                maximum = int(self.sql(database, f'SELECT COALESCE(max({qi(name)}),0) FROM {target}'))
            if name in spec['generated_columns'] and column['type'] in TEMPORAL_TYPES:
                baseline = "date '2000-01-01'" if column['type'] == 'date' else f"'2000-01-01 00:00:00+00'::{column['sql_type']}"
                maximum = f'(SELECT COALESCE(max({qi(name)}),{baseline}) FROM {target})'
            expression = ('g.' + qi(name) if name in values else
                          self.column_expression(table, column, entry, seed, maximum, bool(table['count']), spec['generated_columns'], ordinal))
            columns.append(qi(name)); expressions.append(expression)
        batch_size = max(1000, min(int(self.h.config.get('data_samples', {}).get('batch_rows', 100_000)), 1_000_000))
        seed_join = (' CROSS JOIN (' + self.seed_query(table, spec, entry) + ') s') if table['count'] else ''
        for start in range(1, entry['additional'] + 1, batch_size):
            end = min(entry['additional'], start + batch_size - 1)
            candidates = (f'ds_candidates AS MATERIALIZED (SELECT DISTINCT ON ({",".join(keys)}) {selected} '
                          + ' '.join(joins) + f' WHERE NOT EXISTS(SELECT 1 FROM {target} old WHERE {present_key}){valid_pair} '
                          + f'ORDER BY {ordering} LIMIT {end - start + 1})')
            ranked = ('ds_ranked AS (SELECT *,row_number() OVER (ORDER BY ' + ','.join(qi(c) for c in allocation)
                      + f')+{start - 1} AS {qi(ordinal_name)} FROM ds_candidates)')
            sql = 'WITH ' + ','.join([*ctes, candidates, ranked])
            sql += f' INSERT INTO {target} ({",".join(columns)}) OVERRIDING SYSTEM VALUE SELECT '
            sql += ','.join(expressions) + ' FROM ds_ranked g' + seed_join
            self.sql(database, sql)
            actual = int(self.sql(database, 'SELECT count(*) FROM ' + target
                             + (' WHERE ' + self.scope_condition(table) if table.get('sample_scope') else '')))
            if actual != entry['existing'] + end:
                raise SampleKeySpaceError(table, entry, actual)
            if progress:
                progress(table_key(table) + ': ' + str(end) + '/' + str(entry['additional']) + ' new key combinations loaded')

    def generate_table(self, database, table, entry, catalog, seed, progress=None):
        if 'scope_targets' in entry:
            for scoped in entry['scope_targets']:
                if not scoped['additional']:
                    continue
                scope_table = {**table, **scoped.get('sampling_policy', {}),
                               'count': scoped['existing'], 'sample_scope': scoped['where']}
                if progress:
                    progress(table_key(table) + ': destination ' + str(scoped['where']))
                self.generate_table(database, scope_table, scoped, catalog, seed, progress)
            return
        additional = entry['additional']
        if not additional:
            return
        spec = entry.get('generation') or generation_spec(table, entry)
        entry = {**entry, 'generation': spec}
        if spec['problems']:
            raise RunnerError('SAMPLE_PREVIEW_REQUIRED')
        self.check_business_values(database, table)
        for name in table.get('source_model_required_paths', []):
            if name not in entry['columns'] and table['count'] and not table.get('source_model_filename_fallback'):
                query = 'SELECT EXISTS(SELECT 1 FROM (' + self.seed_query(table, spec, entry) + ') ds_seed)'
                if self.sql(database, query) != 't':
                    raise RunnerError('SAMPLE_FILE_PATH_REQUIRED')
        if spec['strategy'] == 'combinations':
            self.generate_combinations(database, table, entry, catalog, seed, progress)
            self.sync_sequences(database, table)
            return
        if spec['strategy'] == 'joined_fk':
            self.generate_joined(database, table, entry, catalog, seed, progress)
            self.sync_sequences(database, table)
            return
        target = relation(table)
        ctes, joins, fk_values = [], [], {}
        for index, fk in enumerate(table.get('generation_fks', table['fks']) if spec['strategy'] != 'seed' else []):
            parent = catalog[fk['schema'] + '.' + fk['table']]
            present = ' AND '.join(qi(c) + ' IS NOT NULL' for c in fk['references'])
            if table.get('sample_scope'):
                present += ' AND ' + self.scope_condition(parent, table['sample_scope'])
            parent_count = int(self.sql(database, 'SELECT count(*) FROM ' + relation(parent) + ' WHERE ' + present))
            if not parent_count:
                raise RunnerError('SAMPLE_PARENT_EMPTY')
            alias = 'p' + str(index)
            rank = '__ds_rank'
            while rank in {c['name'] for c in parent['columns']}:
                rank += '_'
            refs = ','.join(qi(c) for c in fk['references'])
            ctes.append(f'{alias} AS MATERIALIZED (SELECT {refs},row_number() OVER (ORDER BY {refs})-1 AS {qi(rank)} FROM {relation(parent)} WHERE {present})')
            joins.append(f'JOIN {alias} ON {alias}.{qi(rank)}=((g.i-1+{seed})%{parent_count})')
            for column, ref in zip(fk['columns'], fk['references']):
                fk_values[column] = alias + '.' + qi(ref)
        columns, expressions = [], []
        maximums = {}
        for column in table['columns']:
            name = column['name']
            if column.get('generated'):
                continue
            unique = name in spec['generated_columns']
            if unique and column['type'] in ('int2', 'int4', 'int8'):
                maximums[name] = int(self.sql(database, f'SELECT COALESCE(max({qi(name)}),0) FROM {target}'))
            if unique and column['type'] in TEMPORAL_TYPES:
                baseline = "date '2000-01-01'" if column['type'] == 'date' else f"'2000-01-01 00:00:00+00'::{column['sql_type']}"
                maximums[name] = f'(SELECT COALESCE(max({qi(name)}),{baseline}) FROM {target})'
            if name in fk_values:
                expression = fk_values[name]
            else:
                expression = self.column_expression(table, column, entry, seed, maximums.get(name, table['count']), bool(table['count']), spec['generated_columns'])
            columns.append(qi(name))
            expressions.append(expression)
        # Bounded batches keep FK trigger queues and transaction sizes bounded. Parent ranks are
        # materialized by PostgreSQL; no table/ID list is held in Python memory.
        batch_size = int(self.h.config.get('data_samples', {}).get('batch_rows', 100_000))
        batch_size = max(1000, min(batch_size, 1_000_000))
        for start in range(1, additional + 1, batch_size):
            end = min(additional, start + batch_size - 1)
            seed_join = ('CROSS JOIN (' + self.seed_query(table, spec, entry) + ') s') if table['count'] else ''
            sql = ('WITH ' + ','.join(ctes) + ' ' if ctes else '') + f'INSERT INTO {target} ({",".join(columns)}) OVERRIDING SYSTEM VALUE SELECT '
            sql += ','.join(expressions) + f' FROM generate_series({start},{end}) g(i) {seed_join} ' + ' '.join(joins)
            self.sql(database, sql)
            if progress:
                progress(table_key(table) + ': ' + str(end) + '/' + str(additional) + ' new rows loaded')
        self.sync_sequences(database, table)

    def sync_sequences(self, database, table):
        target = relation(table)
        for column in table['columns']:
            if column.get('identity') or (column.get('default') or '').startswith('nextval('):
                col = qi(column['name'])
                self.sql(database, f'SELECT setval(pg_get_serial_sequence({literal(target)},{literal(column["name"])}),'
                           f'GREATEST(COALESCE(max({col}),1),1),count(*)>0) FROM {target}')

    def add_indexes(self, database, plan, metadata):
        for entry in plan['tables']:
            existing = {i['name'] for i in metadata[table_key(entry)]['indexes']}
            for index in entry['indexes']:
                if index['name'] not in existing:
                    self.sql(database, 'CREATE ' + ('UNIQUE ' if index['unique'] else '') + 'INDEX ' + qi(index['name']) +
                               ' ON ' + relation(entry) + ' USING btree (' + ','.join(qi(c) for c in index['columns']) + ')')

    def validate_database(self, database, dataset):
        metadata = self.inspect(database)
        if self.schema_hash(metadata) != dataset['built_schema']:
            raise RunnerError('SAMPLE_SCHEMA_CHANGED')
        metadata, model_issues, _notes = effective_metadata(dataset['plan']['profile'], metadata)
        if model_issues:
            raise RunnerError('SAMPLE_SOURCE_MODEL_MISMATCH')
        catalog = {table_key(t): t for t in metadata}
        file_timestamp_checks = self.check_file_created_at(database, dataset['plan'], catalog)
        tree_files_audit = self.audit_tree_files(database, dataset['plan'], catalog)
        for report in tree_files_audit:
            if report['blocking']:
                raise TreeFilesError(report)
        for entry in dataset['plan']['tables']:
            if catalog[table_key(entry)]['count'] != entry['target']:
                raise RunnerError('SAMPLE_ROW_COUNT_MISMATCH')
            for scoped in entry.get('scope_targets', []):
                actual = int(self.sql(database, 'SELECT count(*) FROM ' + relation(entry) + ' WHERE '
                                      + self.scope_condition(catalog[table_key(entry)], scoped['where'])))
                if actual != scoped['target']:
                    raise RunnerError('SAMPLE_SCOPE_ROW_COUNT_MISMATCH')
        for table in metadata:
            self.check_business_values(database, table)
            for name in table.get('source_model_required_paths', []):
                if self.sql(database, 'SELECT EXISTS(SELECT 1 FROM ' + relation(table) + ' WHERE '
                            + qi(name) + ' IS NULL OR btrim(' + qi(name) + ')=\'\')') == 't':
                    raise RunnerError('SAMPLE_FILE_PATH_REQUIRED')
            for name, choices in table.get('source_model_value_pools', {}).items():
                allowed = ','.join(literal(value) for value in choices)
                if self.sql(database, f'SELECT EXISTS(SELECT 1 FROM {relation(table)} WHERE {qi(name)} NOT IN ({allowed}))') == 't':
                    raise RunnerError('SAMPLE_VALUE_DOMAIN_INVALID')
            for fk in table['fks']:
                if fk.get('sample_evidence') and fk.get('sample_soft_reference'):
                    continue
                if self.sql(database, self.reference_query(table, fk)) == 't':
                    raise SampleReferenceError(table, fk)
        return {'row_counts': {table_key(t): t['count'] for t in metadata}, 'foreign_keys_valid': True,
                'file_created_at_checks': file_timestamp_checks,
                'tree_files_audit': tree_files_audit,
                'sampling_references_checked': sum(bool(fk.get('sample_evidence')) for t in metadata for fk in t['fks']),
                'business_validation': 'Application smoke test required when activating the dataset.'}

    def dataset(self, job_id):
        directory = self.job(job_id)
        data = self.read(directory / 'dataset.json')
        if data.get('id') != job_id or not DB_NAME.fullmatch(data.get('database', '')) or not data['database'].startswith('ct_ds_'):
            raise RunnerError('INVALID_SAMPLE_DATASET')
        return directory, data

    def activate(self, directory, dataset, log):
        source = self.require_source(dataset['source'])
        self.validate_database(dataset['database'], dataset)
        self.h.check()
        if not self.h.running():
            raise RunnerError('SAMPLE_ENVIRONMENT_NOT_READY')
        current = inside(inside(self.root, self.h.layout['current']), 'version.yaml')
        original_state, original_jdbc = current.read_bytes(), self.h.jdbc.read_bytes()
        atomic(directory / 'jdbc.original', original_jdbc)
        atomic(directory / 'previous-version.yaml', original_state)
        changed = False
        try:
            save_json(current, {**source['current'], 'status': 'SWITCHING', 'attempt_run_id': directory.name})
            changed = True
            self.h.stop()
            atomic(self.h.jdbc, change_jdbc(original_jdbc.decode(), self.h.config['jdbc'], dataset['database']).encode(),
                   self.h.jdbc.stat().st_mode & 0o777)
            self.h.command(self.h.config['start_command'], timeout=120)
            self.h.health(dataset['database'])
            dataset.update(status='ACTIVE', activated_at=stamp(), previous_database=source['database'])
            save_json(self.job(dataset['id']) / 'dataset.json', dataset)
            save_json(current, {**source['current'], 'status': 'RUNNING', 'database': dataset['database'],
                                'dataset_id': dataset['id'], 'dataset_profile': dataset['plan']['profile']['name'],
                                'checked_at': stamp(), 'dataset_activation_job': directory.name})
            return {'dataset_id': dataset['id'], 'database': dataset['database'], 'status': 'ACTIVE'}
        except Exception:
            if changed:
                try:
                    self.h.stop()
                    atomic(self.h.jdbc, original_jdbc, self.h.jdbc.stat().st_mode & 0o777)
                    self.h.command(self.h.config['start_command'], timeout=120)
                    self.h.health(source['database'])
                    dataset['status'] = 'VALIDATED'
                    dataset.pop('activated_at', None)
                    dataset.pop('previous_database', None)
                    save_json(self.job(dataset['id']) / 'dataset.json', dataset)
                    atomic(current, original_state)
                    log('rollback', 'Previous JDBC/database restored; WAR was not modified.')
                except Exception:
                    save_json(current, {'status': 'UNKNOWN', 'operation_mode': 'switch_version', 'attempt_run_id': directory.name,
                                        'sample_activation': True})
                    log('rollback', 'FAILED; inspect sample job backups and Tomcat before retrying.')
            raise

    def publish(self, dataset):
        directory = self.job(dataset['id'])
        archive = directory / 'validated.dump'
        if dataset['status'] not in ('VALIDATED', 'ACTIVE') or sha256(archive) != dataset.get('snapshot_sha256'):
            raise RunnerError('SAMPLE_NOT_VALIDATED')
        schema = dataset['source']['schema_version']
        if not isinstance(schema, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,59}', schema) or '..' in schema:
            raise RunnerError('SAMPLE_SCHEMA_UNSUPPORTED')
        parent = inside(inside(self.root, self.h.layout['databases']), schema)
        parent.mkdir(parents=True, exist_ok=True)
        target = inside(parent, 'sample-' + dataset['id'])
        baseline_id = 'SAMPLE-' + dataset['id']
        if target.exists():
            manifest = self.read(target / 'manifest.yaml')
            if manifest.get('database_id') != baseline_id or sha256(target / 'baseline.dump') != dataset['snapshot_sha256']:
                raise RunnerError('SAMPLE_PUBLISH_CONFLICT')
            dataset['published_baseline_id'] = baseline_id
            save_json(directory / 'dataset.json', dataset)
            return {'baseline_id': baseline_id}
        # Keep manifests outside the recursively scanned database catalog until rename commits publication.
        temporary = inside(directory, 'publish-' + uuid.uuid4().hex)
        temporary.mkdir(mode=0o700)
        try:
            shutil.copyfile(archive, temporary / 'baseline.dump')
            os.chmod(temporary / 'baseline.dump', 0o600)
            if sha256(temporary / 'baseline.dump') != dataset['snapshot_sha256']:
                raise RunnerError('SAMPLE_SNAPSHOT_CHANGED')
            save_json(temporary / 'manifest.yaml', {'database_id': baseline_id, 'schema_version': schema,
                'profile_type': dataset['plan']['profile']['name'], 'artifact': {'file': 'baseline.dump', 'sha256': dataset['snapshot_sha256']},
                'status': 'available'})
            # Catalog visibility is atomic; an incomplete archive is never advertised.
            temporary.rename(target)
        finally:
            if temporary.exists():
                for path in temporary.iterdir():
                    path.unlink()
                temporary.rmdir()
        dataset['published_baseline_id'] = baseline_id
        save_json(directory / 'dataset.json', dataset)
        return {'baseline_id': baseline_id}

    def execute(self, directory, request, state):
        def save():
            state['updated_at'] = stamp()
            save_json(directory / 'state.yaml', state)

        def log(step, message):
            state['step'] = step
            save()
            with (directory / 'run.log').open('a', encoding='utf-8') as output:
                os.chmod(directory / 'run.log', 0o600)
                output.write(f'{stamp()} [{step}] {message}\n')

        try:
            state['status'] = 'RUNNING'
            action, payload = request['action'], request['payload']
            log(action, 'Started')
            if state.get('sample_protocol') != SAMPLE_PROTOCOL:
                raise RunnerError('SAMPLE_HOST_UPDATE_REQUIRED')
            if state.get('sampling_helper_fingerprint') != sampling_helper_fingerprint(Path(__file__).parent):
                raise RunnerError('SAMPLE_HOST_UPDATE_REQUIRED')
            if action == 'preview':
                source = self.source()
                if payload['profile']['schema_version'] != source['schema_version']:
                    raise RunnerError('SAMPLE_SCHEMA_VERSION_MISMATCH')
                metadata = self.inspect(source['database'])
                plan = make_plan(payload['profile'], metadata, payload['scale'], payload['seed'],
                                 self.h.config.get('data_samples', {}).get('max_rows', 50_000_000),
                                 scope_data=self.inspect_scopes(source['database'], payload['profile'], metadata))
                modeled, _issues, _notes = effective_metadata(plan['profile'], metadata, plan['scale'])
                tree_audit = self.audit_tree_files(source['database'], plan, {table_key(t): t for t in modeled})
                save_json(directory / 'tree-files-audit.json', tree_audit)
                plan['diagnostics']['tree_files_audit'] = tree_audit
                for report in tree_audit:
                    if report['blocking']:
                        plan['issues'].append(('Baseline tree-files query requires verification.' if report.get('requires_query_verification')
                            else 'Baseline tree-files response is invalid.') + tree_files_diagnostic(TreeFilesError(report)))
                    elif report['unfiltered_duplicates']:
                        plan['warnings'].append(report['table'] + ': tag-filtered projections are unique, but an unfiltered tree-files query returns duplicate product UUIDs. Verify the deployed WAR query; tag versions were retained. See tree-files-audit.json.')
                if not plan['issues']:
                    log('baseline_references', 'Checking retained source rows before generation; source DB is read-only.')
                    modeled, _issues, _notes = effective_metadata(plan['profile'], metadata, plan['scale'])
                    baseline_errors = self.reference_errors(source['database'], modeled, exclude_planned_cleanup=True)
                    if baseline_errors:
                        plan['diagnostics']['baseline_reference_issues'] = [e.reference for e in baseline_errors if e.reference]
                        plan['issues'].extend('Baseline rows have an invalid reference.' + reference_diagnostic(e) for e in baseline_errors)
                self.require_source(source)
                state['result'] = {'plan': plan, 'source': source, 'schema_hash': self.schema_hash(metadata)}
            elif action == 'build':
                preview = self.read(self.job(payload['preview_id']) / 'state.yaml')
                if preview.get('action') != 'preview' or preview.get('status') != 'SUCCESS' or preview['result']['plan']['issues']:
                    raise RunnerError('SAMPLE_PREVIEW_REQUIRED')
                if preview.get('sample_protocol') != SAMPLE_PROTOCOL or preview.get('sampling_helper_fingerprint') != state.get('sampling_helper_fingerprint'):
                    raise RunnerError('SAMPLE_PREVIEW_OUTDATED')
                source = self.require_source(preview['result']['source'])
                database = state['working_database']
                expected_database = 'ct_ds_' + directory.name.lower().replace('-', '_')
                if database != expected_database or database == source['database']:
                    raise RunnerError('INVALID_SAMPLE_DATASET')
                log('clone', 'Snapshotting the active DB and restoring a new staging DB; application remains running.')
                self.clone(source['database'], database, directory)
                metadata = self.inspect(database)
                if self.schema_hash(metadata) != preview['result']['schema_hash']:
                    raise RunnerError('SAMPLE_SCHEMA_CHANGED')
                old_plan = preview['result']['plan']
                plan = make_plan(old_plan['profile'], metadata, old_plan['scale'], old_plan['seed'],
                                 self.h.config.get('data_samples', {}).get('max_rows', 50_000_000),
                                 scope_data=self.inspect_scopes(database, old_plan['profile'], metadata))
                if plan['issues']:
                    raise RunnerError('SAMPLE_PLAN_CHANGED')
                generation_metadata, _issues, _notes = effective_metadata(plan['profile'], metadata, plan['scale'])
                log('baseline_cleanup', 'Checking approved missing-project cleanup on staging DB only; source.dump retains the original rows.')
                cleanup = self.clean_baseline_orphans(database, generation_metadata)
                for excluded in cleanup:
                    log('baseline_cleanup', excluded['table'] + ': excluded ' + str(excluded['excluded_rows']) + ' rows with no project from staging DB.')
                if cleanup:
                    generation_metadata, retained_issues, _notes = effective_metadata(plan['profile'], generation_metadata, plan['scale'])
                    if retained_issues:
                        raise RunnerError('SAMPLE_SOURCE_MODEL_MISMATCH')
                log('baseline_references', 'Checking retained rows in the cloned DB before inserting sample data.')
                baseline_errors = self.reference_errors(database, generation_metadata)
                if baseline_errors:
                    raise baseline_errors[0]
                catalog = {table_key(t): t for t in generation_metadata}
                entries = {table_key(t): t for t in plan['tables']}
                tree_audit = self.audit_tree_files(database, plan, catalog)
                save_json(directory / 'tree-files-audit.json', tree_audit)
                for report in tree_audit:
                    if report['blocking']:
                        raise TreeFilesError(report)
                timestamp_repairs = []
                for key, entry in entries.items():
                    for repaired in self.fill_missing_file_created_at(database, catalog[key], entry):
                        timestamp_repairs.append(repaired)
                        log('file_created_at', key + ': repaired ' + str(repaired['repaired_rows'])
                            + ' missing/invalid timestamps in destination ' + json.dumps(repaired['where'], sort_keys=True)
                            + '; valid source timestamps retained.')
                    if catalog[key].get('source_model_filename_fallback') and catalog[key]['count']:
                        log('file_names', key + ': filling missing paths with sample filenames in staging DB; existing paths are retained.')
                        self.fill_missing_file_names(database, catalog[key])
                for key in plan['order']:
                    log('generate', key + ': adding ' + str(entries[key]['additional']) + ' rows')
                    self.generate_table(database, catalog[key], entries[key], catalog, plan['seed'], lambda msg: log('generate', msg))
                log('indexes', 'Checking and adding requested indexes on staging DB.')
                self.add_indexes(database, plan, catalog)
                self.check_file_created_at(database, plan, catalog)
                tree_audit = self.audit_tree_files(database, plan, catalog)
                save_json(directory / 'tree-files-audit.json', tree_audit)
                for report in tree_audit:
                    if report['blocking']:
                        raise TreeFilesError(report)
                self.sql(database, 'ANALYZE')
                metadata = self.inspect(database)
                dataset = {'id': directory.name, 'database': database, 'source': source, 'plan': plan,
                           'built_schema': self.schema_hash(metadata), 'status': 'BUILT', 'created_at': stamp(), 'baseline_cleanup': cleanup,
                           'file_created_at_repairs': timestamp_repairs, 'tree_files_audit': tree_audit}
                save_json(directory / 'dataset.json', dataset)
                state['result'] = {'dataset_id': directory.name, 'database': database, 'status': 'BUILT'}
            elif action in ('validate', 'activate', 'publish'):
                target_dir, dataset = self.dataset(payload['dataset_id'])
                if action == 'validate':
                    if dataset['status'] not in ('BUILT', 'VALIDATED'):
                        raise RunnerError('SAMPLE_NOT_BUILT')
                    self.require_source(dataset['source'])
                    report = self.validate_database(dataset['database'], dataset)
                    # Freeze an immutable validated snapshot for later publication, even after activation.
                    self.dump(dataset['database'], target_dir / 'validated.dump')
                    dataset.update(status='VALIDATED', validation=report, validated_at=stamp(),
                                   snapshot_sha256=sha256(target_dir / 'validated.dump'))
                    save_json(target_dir / 'dataset.json', dataset)
                    state['result'] = {'dataset_id': dataset['id'], 'status': 'VALIDATED', 'report': report}
                elif action == 'activate':
                    if dataset['status'] != 'VALIDATED':
                        raise RunnerError('SAMPLE_NOT_VALIDATED')
                    state['result'] = self.activate(directory, dataset, log)
                else:
                    state['result'] = self.publish(dataset)
            else:
                raise RunnerError('INVALID_SAMPLE_ACTION')
            state.update(status='SUCCESS', completed_at=stamp())
            log(action, 'Completed')
        except Exception as exc:
            code = exc.code if isinstance(exc, RunnerError) else 'SAMPLE_OPERATION_FAILED'
            hints = {'SAMPLE_KEY_SPACE_EXHAUSTED': ' There are not enough unused valid parent-key combinations for the requested count; add parent seed data or lower this table target.',
                     'SAMPLE_COLUMN_RULE_REQUIRED': ' Supply a valid baseline row or explicit column rule for required business/reference values.',
                     'SAMPLE_VALUE_DOMAIN_INVALID': ' A generated or baseline value is outside the source-verified business value domain.',
                     'SAMPLE_HOST_UPDATE_REQUIRED': ' This job was queued with older sampling helpers. Update all helpers and run a new Preview/job.',
                     'SAMPLE_PREVIEW_OUTDATED': ' Run a new Preview with the current sampling policy before Build.',
                     'SAMPLE_PARENT_EMPTY': ' No coherent parent tuples are available. Seed the required parent/lookup records or include their generation targets.',
                     'SAMPLE_SCOPE_ROW_COUNT_MISMATCH': ' Destination project/branch counts changed or generation did not match the scoped plan. Run a fresh Preview and Build.',
                     'SAMPLE_BASELINE_CLEANUP_BLOCKED': ' Baseline orphan cleanup is blocked by table dependencies or unsupported table features. Reconcile the source baseline before retrying.',
                     'SAMPLE_DUPLICATE_REPOSITORY_IN_BRANCH': ' A repository is registered more than once in the same project/branch. Rebuild from a corrected baseline; rows were not deduplicated automatically.',
                     'SAMPLE_FILE_PATH_REQUIRED': ' File repository_path is missing. Run a fresh Preview and Build to fill sample filenames, or supply paths for explicitly protected file rows. Repository files are not created by sampling.',
                     'SAMPLE_FILE_CREATED_AT_REQUIRED': ' file.created_at is missing or outside the client date range in the selected destination. Build a new sample with explicit project/branch mappings to repair missing timestamps before Validate/Activate.',
                     'SAMPLE_FILE_CREATED_AT_UNSUPPORTED': ' file.created_at must be a writable date/timestamp column; reconcile this baseline schema.',
                     'SAMPLE_FILE_CREATED_AT_SCOPE_REQUIRED': ' Choose explicit existing project/branch destinations before repairing file.created_at.',
                     'SAMPLE_TREE_FILES_INVALID': ' tree-files integrity is not confirmed: duplicate products, inconsistent current mapping or unverified query/tag semantics. Inspect the scoped audit; no baseline tag rows were removed.',
                     'SAMPLE_TREE_FILES_QUERY_MODE_INVALID': ' data_samples.tree_files_query_mode must be unknown, unfiltered or user_tag and match the verified deployed WAR query.',
                     'SAMPLE_SOURCE_MODEL_MISMATCH': ' The selected DB no longer matches the sampling model. Run a new Preview and reconcile the schema.',
                     'SAMPLE_SAMPLING_REFERENCE_INVALID': ' A source-model sampling reference has no matching parent. Inspect the baseline and the model policy.'}
            state.update(status='FAILED', completed_at=stamp(), error={'code': code,
                'message': 'Sample job failed; inspect this job and host configuration.' + hints.get(code, '') + health_diagnostic(exc) + reference_diagnostic(exc) + key_space_diagnostic(exc) + tree_files_diagnostic(exc)})
            if isinstance(exc, SampleReferenceError) and exc.reference:
                state['error']['reference'] = exc.reference
            if isinstance(exc, SampleKeySpaceError):
                state['error']['key_space'] = exc.key_space
            if isinstance(exc, TreeFilesError):
                state['error']['tree_files'] = exc.tree_files
            log(state.get('step', 'sample'), 'FAILED ' + code + health_diagnostic(exc) + reference_diagnostic(exc) + key_space_diagnostic(exc) + tree_files_diagnostic(exc) + '; staging DB and backups retained.')
        return {'ok': state['status'] == 'SUCCESS', 'code': (state.get('error') or {}).get('code', 'SAMPLE_OPERATION_FAILED')}
