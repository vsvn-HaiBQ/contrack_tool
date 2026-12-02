# Data samples after Switch Version

**Switch Version READY → Import DB statistics → Preview → Build staging DB → Validate → Activate dataset.**

The existing WAR deployment, baseline preparation and version switch operations retain their behavior. Build does not change the current JDBC file or WAR. Only Activate stops/starts Tomcat and changes the database name in the selected JDBC URL. The old DB remains available for rollback.

## Deployment

Update the backend/frontend source and rebuild using the existing switch-version launcher. Update these three files together on the Linux host, beside the configured runner:

- `backend/app/modules/contrack_environments/host_runner.py`
- `backend/app/modules/contrack_environments/sample_runner.py`
- `backend/app/modules/contrack_environments/sample_profile.py`

SSH still accepts only `check` and `run <run-id>`. Password and restricted-key authentication use the existing transport. No additional SSH action, Docker socket mount, Python package or PostgreSQL extension is required. `check` advertises `data_samples_protocol: 1`; the backend refuses to queue sample jobs if the host helper has not been updated.

The panel is shown in switch_version mode. Import/build actions require Current environment RUNNING backed by a successful READY version-switch record. It does not repair a failed WAR deployment. Existing `contrack_environments` permission protects every sample API.

The target is PostgreSQL 16 in the existing Docker container. pg_dump, pg_restore and createdb run inside it. Clone preserves source encoding/locale and object grants within the same cluster. The PostgreSQL role needs CREATE DATABASE, dump/restore and privileges to restore existing application-role grants.

## Profile format

Use `deploy/contrack-environments/data-sample-profile.example.json` as a format example. **Its table/column names are illustrative: replace them with actual names in your schema.**

The file is JSON, at most 1 MB, with format_version 1, name, schema_version and tables. schema_version must match the switched environment. Each table supplies schema, name and rows. Only listed tables have targets; other tables are cloned and retained.

- `rows` is the desired total, not an append count. Target = round(rows × scale / 100). Lower targets block preview rather than deleting existing records.
- `protected: true` keeps existing rows irrespective of scale/imported count; use for configuration/reference tables.
- PK/FK metadata comes from the real schema. Profiles cannot supply SQL, FK definitions, shell commands or a DB name.
- `columns` contains optional generation rules. FK columns are assigned together from actual parent keys, including composite FK tuples; do not assign independent rules to these columns.
- `indexes` contains optional additional btree definitions: name, columns, unique (default false), method (btree). Existing indexes stay. A conflicting same-name definition blocks preview. Version 1 does not accept expression/partial index definitions.
- `index_count` records an observed count. It does not fabricate index definitions; preview notes differences when definitions are missing.

| Rule kind | Parameters | Behavior |
|---|---|---|
| constant | value | Scalar cast to the existing type. For JSON/JSONB, supply valid JSON text as a string. |
| choice | values | Deterministically cycle through scalar values using the seed. |
| sequence | start | start + new-row ordinal - 1; choose a start not colliding with retained rows. |
| text | prefix, suffix | prefix + new-row ordinal + suffix; respect column length/check constraints. |
| uuid | none | Deterministic UUID based on table, column, seed and ordinal. |

Single-column numeric/UUID/text keys get values automatically when no rule is supplied. Identity/serial sequences are synchronized. Non-key columns without rules reuse a source seed row; an empty table requires explicit rules or schema defaults for required columns. Business states, tenant dependencies not expressed as constraints, password hashes, licenses and repository/file references need valid seeds/reviewed rules. SQL integrity does not guarantee customer-equivalent behavior or performance.

The seed makes generated keys, FK assignment and choices reproducible for the same source snapshot/plan. Volatile schema defaults such as current timestamps can still differ; supply constant rules when exact repeatability of those fields is needed.

## User workflow

1. Complete Switch Version and confirm RUNNING.
2. Import profile JSON in **Data samples**, then choose scale/seed.
3. Select **Preview generation plan**. Inspect existing/target/additional counts, estimates, notes and blockers. Preview does not insert anything.
4. **Build Data Sample** captures a pg_dump snapshot, restores a fresh `ct_ds_*` DB, generates parent-first, adds indexes and runs ANALYZE. The application continues using the old DB.
5. **Validate** checks exact targets, schema fingerprint and orphan FK tuples. A validated dump is frozen for reuse.
6. **Activate dataset** shows the concrete DB name and restart confirmation. The host rejects source/JDBC/WAR drift, revalidates the candidate, stops Tomcat, changes only JDBC, starts and checks the application plus a client connection to the new DB.
7. Activation failure restores previous JDBC/current state and checks the previous DB. Rollback failure records UNKNOWN. Inspect backups before another switch. DBs are not automatically dropped.
8. **Save validated snapshot as baseline** publishes the validated snapshot, not later edits made during application testing. It appears in the normal Database Profile catalog after Refresh.

Build is a snapshot in time. Writes to the old DB after that point are not merged; the old DB stays. A version switch or manual JDBC/WAR edit invalidates stale activation. Each build has a new DB/job ID, so retry does not append into a prior candidate/live DB. The sample history is separate from switch history.

## Version 1 boundaries

Preview blocks generation for composite/missing PKs, shared-PK FKs, unique FK combinations, cyclic/self-referencing growing tables, overlapping FK columns, partitions/RLS and enabled user triggers. Triggers need a reviewed generator because they may write additional rows or have external effects. Protected/non-growing tables can stay in the snapshot.

FK selection is deterministic and approximately uniform. This release models row volumes and declared relational integrity; counts alone do not infer customer hot-key skew, cross-column correlations or bug scenarios. Complex unique/check constraints may reject values; failure affects only the staging DB. Supply application-specific rules and smoke-test activation.

After clone the schema/counts are read again and the plan is recalculated on the actual snapshot. Changes since preview can therefore block an impossible target rather than silently trim rows.

The growth estimate extrapolates existing table/index allocated bytes per row. Empty tables have no estimate. Clone storage, retained dumps, WAL and index-build workspace are additional. Measure the actual PostgreSQL volume before large jobs. Default additional-row budget is 50 million; optional host-switch.json settings:

```json
"data_samples": { "max_rows": 50000000, "batch_rows": 100000 }
```

Batch size is bounded to 1000–1000000. No cluster-wide durability, constraint or trigger settings are weakened. Database-native INSERT…SELECT/generate_series avoids transferring millions of generated Python objects. No third-party generator is needed.

## Storage and audit

Private profiles/jobs live below `<root>/runs/data-samples/`. Jobs contain host-request.json, state.yaml and run.log. Build jobs retain source.dump, dataset.json and validated.dump. Activation jobs retain jdbc.original and previous-version.yaml, which may contain credentials and must stay private.

Publication stages outside the recursively scanned catalog and commits by directory rename. Incomplete baselines are not advertised. Output is `<root>/catalog/databases/<schema-version>/sample-<dataset-id>/`, with the existing manifest and SHA-256. Jobs/catalog must support same-filesystem rename; cross-filesystem publication fails without a partial baseline appearing.

All jobs use the existing orchestration/host locks. Host progress survives an SSH disconnect; backend does not overwrite it. An abandoned job without either lock appears INTERRUPTED. Failed DBs/backups/dumps stay; use an administrator retention policy for capacity. Polling returns up to 100 recent sample jobs and 64 KiB of selected log.

## Verification

Backend tests exercise real file state, host dispatch/locks, preview, staging-only writes, activation rollback, source drift, validation and catalog publication; Docker/PG/Tomcat boundaries are simulated. Frontend tests cover invalidation, duplicate-click locks, import failures and activation confirmation.

`test_contrack_data_samples_sql.py` optionally executes production catalog/generated SQL in an isolated PGlite PostgreSQL engine. Set `CT_SAMPLE_SQL_ENGINE` to an installed `@electric-sql/pglite` package directory. This is development-only, not an application dependency, and does not replace Docker PostgreSQL 16/SSH/Tomcat verification on the target server.
