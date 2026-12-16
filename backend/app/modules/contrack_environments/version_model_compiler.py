"""Compile a version-specific model from source declarations, without executing Java/SQL.

Reference analysis supplies scope policy and candidate query relationships only. Target-version
ORM keys/columns are authoritative for this compilation; the runtime DB is checked separately.
"""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path
import re

from .source_model import compile_model, validate_model

TOKENS = re.compile(r'"(?:\\.|[^"\\])*"|\x27(?:\\.|[^\x27\\])*\x27|/\*.*?\*/|//[^\r\n]*', re.S)
STRINGS = re.compile(r'"((?:\\.|[^"\\])*)"(?:\s*\+\s*"((?:\\.|[^"\\])*)")*', re.S)


def java_code(text):
    return TOKENS.sub(lambda m: m[0] if m[0][0] in '\"\x27' else '\n' * m[0].count('\n') + ' ', text)


def annotation_names(text, annotation='Column'):
    return re.findall(r'@' + annotation + r'\s*\([^)]*?\bname\s*=\s*"([A-Za-z_][A-Za-z0-9_$]*)"', text, re.S)


def query_reference(text, source_table, target_table, columns, references):
    """Require an entire constant SQL expression containing both aliases and all equalities."""
    for expression in STRINGS.finditer(java_code(text)):
        sql = ' '.join(re.findall(r'"((?:\\.|[^"\\])*)"', expression[0])).lower()
        aliases = {}
        for table, alias in re.findall(r'\b(?:from|join)\s+([a-z_][a-z0-9_]*)\s+(?:as\s+)?([a-z_][a-z0-9_]*)', sql):
            if alias not in {'where', 'on', 'join', 'left', 'right', 'inner', 'outer', 'group', 'order'}:
                aliases.setdefault(table, []).append(alias)
        for left in aliases.get(source_table, []):
            for right in aliases.get(target_table, []):
                pairs = [(re.escape(left + '.' + c), re.escape(right + '.' + r)) for c, r in zip(columns, references)]
                if all(re.search(r'(?<![\w.])(?:' + a + r'\s*=\s*' + b + '|' + b + r'\s*=\s*' + a + r')(?![\w.])', sql)
                       for a, b in pairs):
                    return True
    return False


def compile_version_model(analysis_directory, source_directory, schema_version):
    reference = compile_model(analysis_directory)
    source_directory = Path(source_directory).resolve()
    entity_root = source_directory / 'src-server/src/main/java/com/veriserve/contrack/entity'
    if not entity_root.is_dir():
        raise ValueError('Expected the current src-server entity directory in the version source.')
    evidence, entities, by_class = {}, {}, {}

    def read(path):
        path = path.resolve()
        if not path.is_relative_to(source_directory):
            raise ValueError('Source evidence escapes the selected version directory.')
        content = path.read_bytes()
        evidence[path.relative_to(source_directory).as_posix()] = hashlib.sha256(content).hexdigest()
        return java_code(content.decode('utf-8-sig'))

    for path in sorted(entity_root.glob('*.java')):
        code = read(path)
        table = re.search(r'@Table\s*\(\s*name\s*=\s*"([A-Za-z_][A-Za-z0-9_$]*)"', code)
        cls = re.search(r'\bclass\s+(\w+)', code)
        if not table or not cls or not re.search(r'@Entity\b', code):
            continue
        # This compiler accepts only unquoted identifiers; PostgreSQL folds them to lower case.
        name = table[1].lower()
        if name in entities:
            raise ValueError('Multiple current entity mappings for ' + name + '; reconcile before compiling.')
        key = []
        for id_field in re.finditer(r'@(EmbeddedId|Id)\b(.*?)\b(?:private|protected|public)\s+(\w+)\s+(\w+)\s*;', code, re.S):
            cols = annotation_names(id_field[2])
            if id_field[1] == 'EmbeddedId' and not cols:
                embedded = entity_root / (id_field[3] + '.java')
                if embedded.is_file():
                    cols = annotation_names(read(embedded))
            key.extend(cols)
        cols = sorted(set(annotation_names(code) + annotation_names(code, 'JoinColumn') + key))
        entities[name] = {'name': name, 'primary_key': list(dict.fromkeys(key)), 'columns': cols, 'code': code}
        by_class[cls[1]] = name

    reference_by_name = {t['name']: t for t in reference['tables']}
    tables = []
    for name, entity in sorted(entities.items()):
        hint = reference_by_name.get(name)
        compatible = bool(hint and entity['primary_key'] and set(entity['primary_key']) == set(hint['primary_key']))
        relations = []
        # Parse only explicitly annotated target-version relationships. Query candidates are
        # admitted below only when their complete equality tuple is found in target-version SQL.
        for field in re.finditer(r'@(?:ManyToOne|OneToOne)\b(.*?)\b(?:private|protected|public)\s+(\w+)\s+\w+\s*;', entity['code'], re.S):
            target = by_class.get(field[2])
            pairs = []
            for annotation in re.findall(r'@JoinColumn\s*\(([^)]*)\)', field[1], re.S):
                local = re.search(r'\bname\s*=\s*"(\w+)"', annotation)
                remote = re.search(r'\breferencedColumnName\s*=\s*"(\w+)"', annotation)
                if local and remote:
                    pairs.append((local[1], remote[1]))
            if target and pairs:
                relations.append({'table': target, 'columns': [p[0] for p in pairs],
                                  'references': [p[1] for p in pairs], 'evidence': 'declared_orm'})
        tables.append({'name': name, 'primary_key': entity['primary_key'], 'columns': entity['columns'],
                       'scope': hint['scope'] if compatible else 'unresolved',
                       'generate': bool(compatible and hint['generate']), 'relations': relations})
    by_name = {t['name']: t for t in tables}
    with (Path(analysis_directory) / 'relationships.csv').open(encoding='utf-8-sig', newline='') as stream:
        for row in csv.DictReader(stream):
            if row['module'] != 'server-current' or row['evidence_type'] != 'inferred_query':
                continue
            child, parent = by_name.get(row['source_table']), by_name.get(row['target_table'])
            columns, references = row['source_columns'].split(';'), row['target_columns'].split(';')
            path = source_directory / row['source_file']
            if (not child or not parent or not path.is_file() or not set(columns).issubset(child['columns'])
                    or not set(references).issubset(parent['columns'])):
                continue
            if query_reference(read(path), child['name'], parent['name'], columns, references):
                relation = {'table': parent['name'], 'columns': columns, 'references': references, 'evidence': 'inferred_query'}
                if relation not in child['relations']:
                    child['relations'].append(relation)
    reference['id'] = 'contrack-' + schema_version
    reference['schema_version'] = schema_version
    reference['tables'] = tables
    # The digest covers a deterministic manifest of every source file read. The seven original
    # analysis digests remain visible too; this does not claim a production DB was inspected.
    reference['provenance']['files']['version-source-manifest.json'] = hashlib.sha256(
        json.dumps(evidence, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return validate_model(reference)
