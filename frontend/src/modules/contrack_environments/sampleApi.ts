import { http } from "../../shared/http";

export type SampleStatistics = { status: "Estimated" | "Exact" | "Unavailable"; reason: string | null; is_sample: boolean; table_bytes: number | null; index_bytes: number | null; dead_tuples: number | null; index_scans: number | null };
export type SampleTable = { schema: string; name: string; rows: number | null; existing: number; target: number; additional: number; protected: boolean; statistics?: SampleStatistics; recipe_override?: boolean; original_rows?: number | null; source_existing?: number; baseline_excluded?: number; scope_targets?: Array<{ where: { project_id: string; branch_uuid?: string }; rows: number; existing: number; target: number; additional: number }> };
export type ScopeMapping = { project: string; branch: string; target_project: string; target_branch: string };
export type ScopeDistribution = { source_contexts: Array<{ project: string; branch: string }>; available_contexts: Array<{ schema: string; project: string; branch: string; project_name?: string; branch_name?: string }>; mappings: ScopeMapping[] };
export type ParentSeedTarget = { table: string; existing: number; target: number; measurement_status: string | null; can_set_target?: boolean; suggested_rows?: number; required_by: string[] };
export type SampleDiagnostics = { schema_version: string; source_model_id: string | null; physical_foreign_keys: number; sampling_references: number; missing_tables: string[]; unseeded_tables: Array<{ table: string; columns: string[] }>; required_seed_tables?: ParentSeedTarget[]; configured_parent_targets?: ParentSeedTarget[]; scope_distribution?: ScopeDistribution;
  relationship_limits?: Array<{ table: string; parent: string; parent_target: number; requested_target: number; target: number; not_generated_rows: number; baseline_retained: boolean; reason?: string; where?: { project_id: string; branch_uuid?: string } }>;
  tree_files_audit?: Array<{ table: string; where: { project_id: string; branch_uuid?: string } | null; blocking: boolean; query_mode?: string; requires_query_verification?: boolean; unfiltered_duplicates: Array<{ product_uuid: string | null }>; same_tag_duplicates: Array<{ product_uuid: string | null }>; user_tag_duplicates: Array<{ product_uuid: string | null; user_id: string | null }>; current_mapping_conflicts: Array<{ product_uuid: string | null }> }> };
export type SamplePlan = { tables: SampleTable[]; skipped_tables?: Array<{ schema: string; name: string; reason: string }>; diagnostics?: SampleDiagnostics; issues: string[]; warnings: string[]; additional_rows: number; estimated_growth_bytes?: number | null; profile: { name: string; schema_version: string } };
export type SampleJob = {
  run_id: string; action: string; status: string; created_at: string; working_database: string;
  step?: string; error?: { code: string; message: string }; log?: string;
  input_profile_id?: string; resolved_profile?: { id: string; name: string; schema_version: string; source_model: string | null };
  result?: { plan?: SamplePlan; dataset_id?: string; baseline_id?: string; status?: string };
};
export type SampleDataset = {
  id: string; database: string; status: "BUILT" | "VALIDATED" | "ACTIVE";
  source: { signature: string; database: string; schema_version: string; war: string; run_id: string };
  plan: { profile: { name: string; schema_version: string } }; created_at: string; built_at?: string; published_baseline_id?: string;
  latest_validation?: { run_id: string; status: string; created_at: string; completed_at?: string | null } | null;
};
export type CustomerCollection = { name: string; source_database?: "H2" | "PostgreSQL"; format_version: string; sha256: string; created_utc: string; table_count: number; measured_table_count: number; unavailable_table_count: number; requested_rows: number; warnings: string[]; metrics: Record<string, Array<{ metric: string; value: string | null; unit: string; status: string }>>; distribution?: { contexts: Array<{ project: string; branch: string; project_name: string; branch_name: string }>; scope_mode?: string; status: string; reason: string } };
export type SampleProfile = { id: string; profile: { name: string; schema_version: string; tables?: unknown[]; source_model?: { id: string } }; imported_at: string; table_count?: number; collection?: CustomerCollection };
export type SamplesOverview = { enabled: boolean; ready: boolean; busy?: boolean; profiles: SampleProfile[]; datasets: SampleDataset[]; jobs: SampleJob[]; switch_profile?: { run_id: string; imported?: SampleProfile; error?: string } | null };
const base = "/contrack-environments/data-samples";
const post = <T>(path: string, body: unknown) => http<T>(`${base}/${path}`, { method: "POST", body: JSON.stringify(body) });
export const samplesApi = {
  overview: () => http<SamplesOverview>(base),
  job: (id: string) => http<SampleJob>(`${base}/jobs/${encodeURIComponent(id)}`),
  importProfile: (profile: unknown) => post<SampleProfile>("profiles", { profile }),
  importCsv: (name: string, content: string) => post<SampleProfile>("profiles/csv", { name, content }),
  importZip: (file: File, schemaVersion?: string) => {
    const body = new FormData();
    body.append("file", file);
    if (schemaVersion) body.append("schema_version", schemaVersion);
    return http<SampleProfile>(`${base}/profiles/zip`, { method: "POST", body });
  },
  preview: (profile_id: string) => post<SampleJob>("preview", { profile_id }),
  parentTargets: (preview_id: string, targets: Array<{ schema: string; table: string; rows: number }>) => post<SampleProfile>("profiles/parent-targets", { preview_id, targets }),
  scopeMappings: (preview_id: string, mappings: ScopeMapping[]) => post<SampleProfile>("profiles/scope-mappings", { preview_id, mappings }),
  build: (preview_id: string) => post<SampleJob>("build", { preview_id }),
  action: (action: "validate" | "activate" | "publish", dataset_id: string) => post<SampleJob>(action, { dataset_id }),
};
