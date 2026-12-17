# Data samples after Switch Version

Tree samples now allocate unused product keys with coherent file/repository mappings and audit the tree-files response under scoped user/tag projections. Retained tag versions are not flattened or deleted. See [tree-files duplicate diagnosis and deployment evidence](contrack-tree-files-integrity-vi.md).

File sample timestamps now preserve valid source `file.created_at`, repair missing values only in mapped clone destinations and gate Build/Validate/Activate on client-compatible dates. See [Vietnamese repair and verification steps](contrack-file-created-at-vi.md).

Project/branch ZIP measurements now use explicit mappings to existing baseline destinations, scoped parent/seed selection and per-scope validation. Whole-database counts remain reference information for these inputs. See [Vietnamese scoped ZIP workflow and assessment](contrack-scoped-zip-samples-vi.md).

Approved cleanup for project-scoped rows with missing projects runs only on the new sample clone, retaining the source DB and dump. Physical children are processed before parents; protected/external dependencies remain blockers. Preview shows exclusions and valid replacement targets. See [baseline cleanup and optional lookup semantics](contrack-baseline-cleanup-vi.md).

The Datasets table shows up to five newest completed builds, numbered from 1, with the build completion time and latest Validate attempt/status. Times use the browser's local timezone. Clicking a validation status opens that job's log. A failed revalidation is shown even if the dataset retains its earlier VALIDATED state; no validation history is represented by a dash. Older datasets and job files are retained. This display update needs only backend/frontend deployment; host helper files are unchanged.

Failed reference checks now show the child/parent tables, complete column mapping and evidence in both the job error and log. See [reference failure diagnostics](contrack-sample-reference-diagnostics-vi.md); an existing dataset can be validated again without rebuilding solely to obtain these details.

Risk levels use the full project-scoped risk type key; element risk levels use the full project/type/level key. See [risk relationship mapping and deployment](contrack-sample-risk-relations-vi.md).

Repository-aware samples retain existing file paths and enforce one repository registration per project/branch. Missing paths receive single-level sample filenames in the cloned DB during Build, unless file rows are explicitly protected. Duplicate registrations and exhausted branch/repository combinations still block validation or generation. See [repository integrity and filename handling](contrack-sample-repository-integrity-vi.md).

When measurements omit required parent data, Preview now provides [parent target editing and recipe audit](contrack-required-parent-targets-vi.md). It creates a new generation recipe without altering customer measurements or the live DB. Backend/host helper fingerprints must match even when both advertise protocol 6.

Sampling protocol 6 fixes overly broad contained-key inference and adds complete trace/domain links, the verified file-flag user/key/action mapping and nullable optional references. See [Vietnamese migration and seven-table regression details](contrack-sampling-relations-vi.md). Deploy all four host helpers together and run a fresh Preview; protocol-5 previews cannot be used for Build.

Customer collection ZIPs can be imported before switching and linked to that run, or imported after a successful switch. See [Vietnamese ZIP workflow and client prerequisites](contrack-customer-zip-samples-vi.md). The export format version is separate from the selected ConTrack schema. ZIP input converts to the existing declarative profile; Preview/Build/Validate/Activate remain explicit steps.

**Switch Version READY → Import DB statistics → Preview → Build staging DB → Validate → Activate dataset.**

The existing WAR deployment, baseline preparation and version switch operations retain their behavior. Build does not change the current JDBC file or WAR. Only Activate stops/starts Tomcat and changes the database name in the selected JDBC URL. The old DB remains available for rollback.

## Deployment

Update the backend/frontend source and rebuild using the existing switch-version launcher. Update these four files together on the target host, beside the configured runner:

- `backend/app/modules/contrack_environments/host_runner.py`
- `backend/app/modules/contrack_environments/sample_runner.py`
- `backend/app/modules/contrack_environments/sample_profile.py`
- `backend/app/modules/contrack_environments/source_model.py`

SSH still accepts only `check` and `run <run-id>`. Password and restricted-key authentication use the existing transport. No additional SSH action, Docker socket mount, Python package or PostgreSQL extension is required. `check` advertises `data_samples_protocol: 6` (source-informed sampling and logical-reference validation); the backend refuses to queue sample jobs if the host helper has not been updated. After updating these helpers, run a new Preview before Build.

For the supplied ConTrack 5.2.2 analysis, use the ready [linked-project profile](../deploy/contrack-environments/contrack-5.2.2-sample.example.json) and [Vietnamese instructions](contrack-5.2.2-data-sample-vi.md). The source model is compiled into `backend/app/modules/contrack_environments/sample_models/contrack-5.2.2.json`; it is packaged with the backend. The normalized model is included in private job requests, so the host needs the Python helpers but not the original external analysis folder or a second copy of the JSON model.

Schemas 5.2.0, 5.2.1 and 5.2.2 have separate bundled models checked against their local source evidence. See [5.2.0 missing-model diagnosis and update steps](contrack-5.2.0-data-sample-vi.md) and [5.2.1 empty-table diagnostics](contrack-5.2.1-data-sample-vi.md). Recognizable ConTrack ZIP/CSV/JSON inputs attach the exact model for their database schema label. A new Preview can derive a modeled input from an older model-free profile without rewriting old files/jobs; its state records the original and resolved profile IDs. Explicit model choices are retained, and a schema mismatch still blocks Preview. Generic custom-table profiles retain their constraint/seed behavior.

The panel is shown in switch_version mode. Preview/build actions and imports that infer the current schema require Current environment RUNNING backed by a successful READY version-switch record. ZIP imports with an explicit target schema can be staged before the first switch. They do not repair a failed deployment. Existing `contrack_environments` permission protects every sample API.

The target is PostgreSQL 16 in the existing Docker container. pg_dump, pg_restore and createdb run inside it. Clone preserves source encoding/locale and object grants within the same cluster. The PostgreSQL role needs CREATE DATABASE, dump/restore and privileges to restore existing application-role grants.

## CSV statistics import

Use **Import DB statistics (.csv / .json)** after a successful Switch Version. CSV imports use the current RUNNING environment's schema version and the filename (without `.csv`) as the profile name. The same file can be imported again after switching versions to create a profile for that schema version. Import and preview do not insert data.

The UI uses the selected input directly. There are no Customer profile, Target scale or Random seed controls. Counts/rules come from the input without rescaling; generation uses the backend defaults (scale 100%, seed 1). Explicit inputs and adjusted parent recipes are remembered for the current run/DB/WAR and restored after reload. A ZIP staged before a switch is linked to that switch's request. Arbitrary historical profiles are never auto-selected, and inputs from another active DB are not reused.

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

Unavailable tables present in the active DB appear as **Not available / Unavailable (protected)**, with target equal to the actual baseline count and additional rows = 0. Even a numeric placeholder in an Unavailable count cell is not treated as a measured target. Internally these entries have `rows: null`, `protected: true` and `statistics.status: "Unavailable"`; retain this combination when editing an advanced JSON profile. Empty/noninteger counts on Estimated or Exact rows still reject the entire import. Missing measured tables and an empty parent table needed by growing FK children can still block preview; the tool cannot infer missing data volumes.

For an `Estimated` count below the baseline count, preview retains all baseline rows and reports the adjustment; the estimate is approximate and no rows are deleted. Exact/ordinary JSON targets below the baseline still block: use a cleaner baseline or `protected: true` for reference/configuration tables. Missing tables marked `Unavailable`, with no explicit rules/indexes, are listed separately as skipped metadata-only entries. Missing tables with measured targets remain blockers, since the source CSV may describe a different application version. A CSV with volume statistics alone may need seeds/rules for empty required columns or application constraints.

Backend endpoint: `POST /api/contrack-environments/data-samples/profiles/csv` with JSON body `{ "name": "Customer DB", "content": "<CSV text>" }`. The server selects schema_version from the current environment; the caller cannot supply a DB name or override the schema version. The original JSON endpoint remains available.

## Advanced JSON profile format

Use `deploy/contrack-environments/data-sample-profile.example.json` as a format example. **Its table/column names are illustrative: replace them with actual names in your schema.**

Advanced JSON files are at most 1 MB, with format_version 1, name, schema_version and tables. schema_version must match the switched environment. Each table supplies schema, name and rows. Only listed tables have targets; other tables are cloned and retained. CSV imports produce the same normalized profile format internally.

Optional `source_model: "contrack-5.2.2"` resolves the bundled model. Its version must match schema_version. CSV imports on schema 5.2.2 automatically attach this model; older schemas keep generic behavior. `target_mode: "minimum"` means each target is a floor and larger existing counts are retained; the default `total` mode keeps the existing exact-target behavior. Model-based profiles retain baseline users/roles, authentication/OAuth/license/unresolved tables and optional history. Tables outside the current-server model are also protected and reported; requested volumes for protected tables are not applied. Remove the model only when intentionally using a separately reviewed generic profile for those tables.

Source-derived relationships are sampling policies, not new database FK constraints. Preview resolves them against real tables, existing unique/non-null keys and compatible PostgreSQL types. Partial/unscoped/equal-key-direction query evidence is not promoted into an association. Empty business tables can draw coherent parent tuples with matching project/branch keys. Existing seeded tables retain their context to avoid moving opaque business values between projects. Required simple scalars can receive labeled synthetic rules using actual DB types; secrets, unknown identifiers and external paths/URLs are not invented. Validate checks both real FKs and accepted sampling references. No DDL, executable export predicate or instruction from the source documents is executed.

- `rows` is the desired total, not an append count. The UI uses this target directly. Lower Exact/plain JSON targets block preview rather than deleting existing records; Estimated observations use the baseline floor described above.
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

Numeric/UUID/text keys and temporal key types timestamp/timestamptz/date can get values automatically. A non-null unique key can be used if no PK exists. Text columns ending in `uuid` receive UUID-format text. Identity/serial sequences are synchronized. Composite-key expansion varies supported non-FK key/unique components while retaining the baseline seed's other key components and FK tuples. For example, a branch seed keeps its `project_id` while a new `branch_uuid` is generated; attribute rows retain their existing project/branch context. This does not infer customer distribution across newly generated parents.

Tables whose key is entirely composed of FK columns use unused parent-key combinations. Shared local FK columns are joined on equality, so a branch and project membership for different projects are not paired. Existing keys are excluded. The generator stops with `SAMPLE_KEY_SPACE_EXHAUSTED` if there are too few valid combinations; add valid parent seed data or reduce the requested child count. It does not weaken constraints or report a lower count as successful.

Non-key columns without rules reuse a source seed row. For empty tables, schema defaults take precedence; required timestamp/timestamptz/date columns otherwise use deterministic synthetic values starting from 2000-01-01, with microsecond/day increments. Supply an explicit constant rule if a scenario requires a particular business date. Required text/reference values are not invented. Business states, tenant dependencies not expressed as constraints, password hashes, licenses and repository/file references need valid seeds/reviewed rules. SQL integrity does not guarantee customer-equivalent behavior or performance.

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

Preview blocks generation when no PK/non-null unique key is available, when a unique combination cannot be varied safely, for expression/partial unique indexes, for overlapping FKs without a supported seed/combination strategy, partitions/RLS and enabled user triggers. Composite seed expansion retains existing FK tuples, including existing self/cyclic references; generation that needs newly created parents must still have an acyclic dependency order. Triggers need a reviewed generator because they may write additional rows or have external effects. Protected/non-growing tables can stay in the snapshot.

### Troubleshooting ConTrack composite schemas

Many ConTrack entities use keys such as `project_id + branch_uuid + attribute_uuid`, rather than one `id` column. Protocol 4 removes the old blanket single-column restriction. Generation uses constraints from the actual DB; static JPA/source analysis is evidence for design, not a replacement for the installed schema.

- An absent `*_backup`/legacy table with `Unavailable / MetadataOnly` is shown in the skipped-table list; it is not fabricated in the selected application version.
- A missing table with an Estimated/Exact target still requires checking the source/customer version against the selected baseline.
- A smaller Estimated `menu_item` count retains the existing baseline rows and appears as a warning.
- Empty `audit_log.occurred_at` and timestamp keys can use deterministic temporal generation.
- Empty required business fields such as `file.repository_uuid` or `session_token.user_id/user_type/token` still need a valid sample row or explicit rules. Start from a baseline containing a valid application scenario (project, branch, repository and representative records). Do not insert random reference IDs or fabricate authentication/session data simply to meet counts. Tables not needed for the test can be explicitly marked protected in an advanced JSON profile; unrelated profile entries must be retained when editing.

If blockers remain, Preview has not inserted data and Build stays disabled. Inspect the remaining per-column messages; updating the helper does not supply missing business seeds automatically.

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
