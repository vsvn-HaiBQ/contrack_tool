"""Versioned, declarative sample profiles. Shared with the stdlib-only host runner."""
from __future__ import annotations

import hashlib
import json
import math
import re


class ProfileError(ValueError):
    pass


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]{0,62}", value):
        raise ProfileError("Use PostgreSQL identifiers containing letters, digits, underscore or $. Maximum 63 characters.")
    return value


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def fingerprint(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def fields(value, allowed, required=()):
    if not isinstance(value, dict) or set(value) - set(allowed) or set(required) - set(value):
        raise ProfileError("Profile contains missing or unsupported fields.")


def validate_profile(value):
    fields(value, ("format_version", "name", "schema_version", "tables"), ("format_version", "name", "schema_version", "tables"))
    if type(value["format_version"]) is not int or value["format_version"] != 1:
        raise ProfileError("format_version must be 1.")
    for name in ("name", "schema_version"):
        if not isinstance(value[name], str) or not value[name].strip() or len(value[name]) > 100 or any(ord(c) < 32 for c in value[name]):
            raise ProfileError("Profile name and schema_version must be nonempty text, at most 100 characters.")
    if not isinstance(value["tables"], list) or not 1 <= len(value["tables"]) <= 500:
        raise ProfileError("Supply between 1 and 500 tables.")
    seen, index_names = set(), set()
    result = {"format_version": 1, "name": value["name"], "schema_version": value["schema_version"], "tables": []}
    for table in value["tables"]:
        fields(table, ("schema", "name", "rows", "protected", "columns", "indexes", "index_count"), ("schema", "name", "rows"))
        schema, name = identifier(table["schema"]), identifier(table["name"])
        if schema.startswith("pg_") or schema == "information_schema" or (schema, name) in seen:
            raise ProfileError("Duplicate or system tables are not allowed.")
        seen.add((schema, name))
        if type(table["rows"]) is not int or not 0 <= table["rows"] <= 1_000_000_000:
            raise ProfileError("rows must be an integer between 0 and 1000000000.")
        if type(table.get("protected", False)) is not bool:
            raise ProfileError("protected must be a boolean.")
        columns = table.get("columns", {})
        if not isinstance(columns, dict) or len(columns) > 300:
            raise ProfileError("columns must be a dictionary of generation rules.")
        clean_columns = {}
        for column, rule in columns.items():
            identifier(column)
            fields(rule, ("kind", "value", "values", "prefix", "suffix", "start"), ("kind",))
            kind = rule["kind"]
            expected = {"constant": {"kind", "value"}, "choice": {"kind", "values"},
                        "sequence": {"kind", "start"}, "text": {"kind", "prefix", "suffix"},
                        "uuid": {"kind"}}.get(kind)
            if expected is None or set(rule) - expected:
                raise ProfileError("Supported rules: constant, choice, sequence, text and uuid.")
            if kind == "constant" and ("value" not in rule or isinstance(rule["value"], (list, dict))):
                raise ProfileError("constant requires a scalar value.")
            if kind == "choice" and (not isinstance(rule.get("values"), list) or not 1 <= len(rule["values"]) <= 1000 or
                                     any(isinstance(v, (list, dict)) for v in rule["values"])):
                raise ProfileError("choice requires 1–1000 scalar values.")
            if kind == "sequence" and (type(rule.get("start")) is not int or abs(rule["start"]) > 9_000_000_000_000_000):
                raise ProfileError("sequence requires an integer start.")
            if kind == "text" and any(not isinstance(rule.get(k, ""), str) or len(rule.get(k, "")) > 1000 for k in ("prefix", "suffix")):
                raise ProfileError("text prefix/suffix must be strings of at most 1000 characters.")
            if len(canonical(rule)) > 32_000 or any(isinstance(v, float) and not math.isfinite(v) for v in rule.values()):
                raise ProfileError("Invalid rule value.")
            clean_columns[column] = rule
        indexes = table.get("indexes", [])
        if not isinstance(indexes, list) or len(indexes) > 100:
            raise ProfileError("indexes must contain at most 100 definitions.")
        clean_indexes = []
        for index in indexes:
            fields(index, ("name", "columns", "unique", "method"), ("name", "columns"))
            identifier(index["name"])
            if (schema, index['name']) in index_names:
                raise ProfileError('Index names must be unique within a schema.')
            index_names.add((schema, index['name']))
            if not isinstance(index["columns"], list) or not 1 <= len(index["columns"]) <= 32:
                raise ProfileError("Indexes need 1–32 columns.")
            for col in index["columns"]:
                identifier(col)
            if len(set(index["columns"])) != len(index["columns"]) or type(index.get("unique", False)) is not bool or index.get("method", "btree") != "btree":
                raise ProfileError("Version 1 supports btree indexes with distinct column names.")
            clean_indexes.append({"name": index["name"], "columns": index["columns"], "unique": index.get("unique", False), "method": "btree"})
        if "index_count" in table and (type(table["index_count"]) is not int or not 0 <= table["index_count"] <= 1000):
            raise ProfileError("index_count must be between 0 and 1000.")
        result["tables"].append({"schema": schema, "name": name, "rows": table["rows"],
                                 "protected": table.get("protected", False), "columns": clean_columns,
                                 "indexes": clean_indexes, **({"index_count": table["index_count"]} if "index_count" in table else {})})
    return result


def table_key(table):
    return table["schema"] + "." + table["name"]


def qi(value):
    return '"' + str(value).replace('"', '""') + '"'


def relation(table):
    return qi(table["schema"]) + "." + qi(table["name"])


def literal(value):
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ProfileError("Non-finite numbers are not allowed.")
        return str(value)
    # E strings explicitly escape backslashes, independent of standard_conforming_strings.
    return "E'" + str(value).replace("\\", "\\\\").replace("'", "''").replace("\0", "") + "'"


def make_plan(profile, metadata, scale, seed, max_rows=50_000_000):
    profile = validate_profile(profile)
    if type(scale) not in (int, float) or not math.isfinite(scale) or not 0 < scale <= 1000 or type(seed) is not int or not 0 <= seed <= 2_147_483_647:
        raise ProfileError("Scale must be > 0 and <= 1000 percent; seed must be a nonnegative 32-bit integer.")
    catalog = {table_key(t): t for t in metadata}
    index_owners = {(t['schema'], i['name']): table_key(t) for t in metadata for i in t['indexes']}
    issues, warnings, tables = [], [], []
    for entry in profile["tables"]:
        key = table_key(entry)
        if key not in catalog:
            issues.append(key + ": table not found in the active schema.")
            continue
        table = catalog[key]
        target = table["count"] if entry["protected"] else int(math.floor(entry["rows"] * scale / 100 + 0.5))
        additional = max(0, target - table["count"])
        item = {**entry, "existing": table["count"], "target": target, "additional": additional}
        tables.append(item)
        columns = {c["name"]: c for c in table["columns"]}
        if target < table["count"]:
            issues.append(key + ": target is below existing rows; rebuild from a clean baseline or mark this table protected.")
        if set(entry["columns"]) - set(columns):
            issues.append(key + ": generation rules reference unknown columns.")
        for index in entry["indexes"]:
            if index_owners.get((entry['schema'], index['name']), key) != key:
                issues.append(key + ': index name already belongs to another table in this schema.')
            if set(index["columns"]) - set(columns):
                issues.append(key + ": index references unknown columns.")
            existing = next((i for i in table["indexes"] if i["name"] == index["name"]), None)
            if existing and (not existing.get('simple', True) or any(existing.get(k) != index[k] for k in ("columns", "unique", "method"))):
                issues.append(key + ": an index with that name has a different definition.")
            if index["unique"] and not existing and additional:
                warnings.append(key + ": new unique index will be checked after generation; column rules must produce unique values.")
        if "index_count" in entry and entry["index_count"] != len(table["indexes"]) and not entry["indexes"]:
            warnings.append(key + ": index count is observational; supply definitions to add indexes. Existing indexes are retained.")
        if not additional:
            continue
        if table.get("kind") != "r" or table.get("partition") or table.get("rls"):
            issues.append(key + ": generation into partitions, partitioned tables or RLS tables is not supported in version 1.")
        if len(table["pk"]) != 1:
            issues.append(key + ": generation requires a single-column primary key in version 1.")
        fk_columns = [c for fk in table["fks"] for c in fk["columns"]]
        if len(fk_columns) != len(set(fk_columns)) or set(fk_columns) & set(entry["columns"]):
            issues.append(key + ": overlapping foreign keys or explicit rules on FK columns need a dedicated generator.")
        if set(table["pk"]) & set(fk_columns):
            issues.append(key + ": shared-primary-key relationships need a dedicated generator.")
        all_unique = table['unique'] + [i['columns'] for i in [*table['indexes'], *entry['indexes']] if i.get('unique')]
        if any(set(u) & set(fk_columns) for u in all_unique):
            issues.append(key + ": unique foreign-key combinations need a dedicated generator.")
        for unique in all_unique:
            if len(unique) > 1 and not set(unique) & (set(table['pk']) | set(entry['columns'])):
                issues.append(key + ": composite unique values require an explicit rule on at least one member.")
        if table.get("triggers"):
            issues.append(key + ": user triggers require a reviewed generator; they may write outside the selected table.")
        for col in table["columns"]:
            if col["name"] in fk_columns or col.get("generated"):
                continue
            unique = col["name"] in table["pk"] or any(u == [col["name"]] for u in all_unique)
            if unique and col["name"] not in entry["columns"] and col["type"] not in ("int2", "int4", "int8", "uuid", "text", "varchar", "bpchar"):
                issues.append(key + "." + col["name"] + ": unique column needs an explicit sequence/text/uuid rule.")
            if not table["count"] and not col.get("default") and not col.get("nullable") and col["name"] not in entry["columns"] and not unique:
                issues.append(key + "." + col["name"] + ": empty table needs a column rule or schema default.")
        warnings.append(key + ": unspecified non-key values reuse an existing seed row; business compatibility requires an application smoke test.")
    if sum(t["additional"] for t in tables) > max_rows:
        issues.append("Additional row count exceeds the host data_samples.max_rows budget.")
    growing = {table_key(t) for t in tables if t["additional"]}
    targets = {table_key(t): t["target"] for t in tables}
    dependencies = {}
    for key in growing:
        dependencies[key] = set()
        for fk in catalog[key]["fks"]:
            parent = fk["schema"] + "." + fk["table"]
            if parent not in catalog or targets.get(parent, catalog.get(parent, {}).get("count", 0)) == 0:
                issues.append(key + ": referenced table " + parent + " has no rows.")
            if parent in growing:
                dependencies[key].add(parent)
    order = []
    while dependencies:
        ready = sorted(k for k, parents in dependencies.items() if not parents)
        if not ready:
            issues.append("Growing tables contain cyclic/self foreign keys; a dedicated generator is required.")
            break
        order.extend(ready)
        dependencies = {k: parents - set(ready) for k, parents in dependencies.items() if k not in ready}
    sized = [t for t in tables if t['additional']]
    growth = (sum(round(t['additional'] * catalog[table_key(t)].get('bytes', 0) / max(1, t['existing'])) for t in sized)
              if all(t['existing'] and catalog[table_key(t)].get('bytes', 0) for t in sized) else None)
    return {"tables": tables, "order": order, "issues": list(dict.fromkeys(issues)),
            "warnings": list(dict.fromkeys(warnings)), "scale": scale, "seed": seed,
            "estimated_growth_bytes": growth,
            "additional_rows": sum(t["additional"] for t in tables), "profile": profile}
