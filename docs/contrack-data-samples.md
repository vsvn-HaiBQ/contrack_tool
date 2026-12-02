# Data samples after Switch Version

**Switch Version READY → Import DB statistics → Preview → Build staging DB → Validate → Activate dataset.**

The existing WAR deployment, baseline preparation and version switch operations retain their behavior. Build does not change the current JDBC file or WAR. Only Activate stops/starts Tomcat and changes the database name in the selected JDBC URL. The old DB remains available for rollback.

## Deployment

Update the backend/frontend source and rebuild using the existing switch-version launcher. Update these three files together on the Linux host, beside the configured runner:

- `backend/app/modules/contrack_environments/host_runner.py`
- `backend/app/modules/contrack_environments/sample_runner.py`
- `backend/app/modules/contrack_environments/sample_profile.py`

SSH still accepts only `check` and `run <run-id>`. Password and restricted-key authentication use the existing transport. No additional SSH action, Docker socket mount, Python package or PostgreSQL extension is required. `check` advertises `data_samples_protocol: 3` (including unavailable row-count measurements); the backend refuses to queue sample jobs if the host helper has not been updated.

The panel is shown in switch_version mode. Import/build actions require Current environment RUNNING backed by a successful READY version-switch record. It does not repair a failed WAR deployment. Existing `contrack_environments` permission protects every sample API.

The target is PostgreSQL 16 in the existing Docker container. pg_dump, pg_restore and createdb run inside it. Clone preserves source encoding/locale and object grants within the same cluster. The PostgreSQL role needs CREATE DATABASE, dump/restore and privileges to restore existing application-role grants.

## CSV statistics import

Use **Import DB statistics (.csv / .json)** after a successful Switch Version. CSV imports use the current RUNNING environment's schema version and the filename (without `.csv`) as the profile name. The same file can be imported again after switching versions to create a profile for that schema version. Import and preview do not insert data.

The UI uses the file just imported directly. There are no Customer profile, Target scale or Random seed controls. Counts/rules come from the input without rescaling; generation uses the backend defaults (scale 100%, seed 1). The imported filename is shown for reference. Import again after reloading the page or switching environments; saved profiles and job history remain available for audit.

Example: [`data-sample-statistics.example.csv`](../deploy/contrack-environments/data-sample-statistics.example.csv), matching the supplied customer measurements:

```csv
status,reason,is_sample,schema,table,estimated_rows,table_bytes,index_bytes,dead_tuples,index_scans
Estimated,None,FALSE,public,admin_user,2,8192,49152,6,0
Estimated,None,FALSE,public,ai,6,8192,32768,30,0
Estimated,None,FALSE,public,ai_booking_training,204,40960,49152,0,0
```

UTF-8 CSV (optional BOM), comma separated, at most 1 MB / 500 distinct schema/table rows. Headers may be reordered, but all ten headers are required with no extras or duplicates. CRLF and quoted fields containing commas are accepted. Use whole nonnegative integers without thousands separators or decimals. `estimated_rows` is limited to 1 billion per table; other counters are limited to signed 64-bit integers. Errors identify the CSV line; invalid files do not create a partial profile.

If import fails, the UI stops the import flow, clears the previous file/preview and disables Preview/Build. The error includes the filename and CSV line and stays visible across automatic/manual refresh and other request errors. Only a successful new import clears it; reloading the whole page resets UI messages.

| CSV column | Meaning in the tool |
|---|---|
| `schema`, `table` | Match tables in the actual active schema; preview blocks missing tables. |
| `estimated_rows` | Desired **total** rows, not the number to append. Preview shows imported, existing, target and additional rows. |
| `status` | `Estimated`, `Exact` or `Unavailable`, case insensitive. Estimated counts remain labeled approximate. Unavailable counts are not generation targets: keep that table's existing baseline rows. |
| `reason` | Optional collection note, shown in source statistics. Empty, `None` or `null` is stored as no note. |
| `is_sample` | Source metadata, TRUE/FALSE (case insensitive). FALSE rows are still imported and can grow; this flag does not protect a table or indicate a source seed row. |
| `table_bytes`, `index_bytes` | Observed storage in bytes, retained for comparison. They do not define index count/columns or impose an exact resulting DB size. |
| `dead_tuples`, `index_scans` | Observed activity counters, retained for comparison. Generation does not reproduce dead tuples or past workload statistics. |

All statistics remain in the saved profile and generation plan. Preview exposes them under **Source statistics**. Existing indexes are retained. Bytes/scans cannot reconstruct index definitions; supply additional definitions or application-specific column rules using the advanced JSON profile below. JSON can retain CSV observations in each table's optional `statistics` object (`status`, `reason`, `is_sample`, `table_bytes`, `index_bytes`, `dead_tuples`, `index_scans`).

`Unavailable / MetadataOnly` rows can have an empty `estimated_rows` cell (also `None`, `null` or `N/A`). Keep the empty CSV cell and its comma, so the storage counters stay in their original columns:

```csv
status,reason,is_sample,schema,table,estimated_rows,table_bytes,index_bytes,dead_tuples,index_scans
Estimated,None,FALSE,public,admin_user,3,8192,49152,4,0
Unavailable,MetadataOnly,FALSE,public,ai,,0,16384,0,0
Unavailable,MetadataOnly,FALSE,public,ai_training_schedule_setting,,8192,16384,0,44
```

Unavailable tables appear as **Not available / Unavailable (protected)**, with target equal to the actual baseline count and additional rows = 0. Even a numeric placeholder in an Unavailable count cell is not treated as a measured target. Internally these entries have `rows: null`, `protected: true` and `statistics.status: "Unavailable"`; retain this combination when editing an advanced JSON profile. Empty/noninteger counts on Estimated or Exact rows still reject the entire import. Missing tables and an empty parent table needed by growing FK children can still block preview; the tool cannot infer missing data volumes.

If the baseline already has more rows than the imported target, preview blocks generation for that table: use a cleaner baseline or an advanced JSON profile with `protected: true` for reference/configuration tables. A CSV with volume statistics alone may need seeds/rules for empty required columns or application constraints; preview explains blockers before build.

Backend endpoint: `POST /api/contrack-environments/data-samples/profiles/csv` with JSON body `{ "name": "Customer DB", "content": "<CSV text>" }`. The server selects schema_version from the current environment; the caller cannot supply a DB name or override the schema version. The original JSON endpoint remains available.

## Advanced JSON profile format

Use `deploy/contrack-environments/data-sample-profile.example.json` as a format example. **Its table/column names are illustrative: replace them with actual names in your schema.**

Advanced JSON files are at most 1 MB, with format_version 1, name, schema_version and tables. schema_version must match the switched environment. Each table supplies schema, name and rows. Only listed tables have targets; other tables are cloned and retained. CSV imports produce the same normalized profile format internally.

- `rows` is the desired total, not an append count. The UI uses this target directly. Lower targets block preview rather than deleting existing records.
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
2. Import customer CSV (or advanced profile JSON) in **Data samples**. The file is used automatically with its original row counts/rules. The example targets totals of 2 admin_user, 6 ai and 204 ai_booking_training rows.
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
