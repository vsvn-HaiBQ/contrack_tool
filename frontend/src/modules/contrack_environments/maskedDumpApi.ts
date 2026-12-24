import { http } from "../../shared/http";

export type MaskedScope = { project_id: string; branch_uuid: string; project_name?: string; branch_name?: string };
export type RepositoryMode = 'preserve' | 'github_to_svn';
export type MaskedError = {
  code: string; message: string; exception_type?: string; os_error?: string; timeout_seconds?: number;
  svn?: { category: string; tool: string; operation: string; access: string; stage?: string; exit_code: number; svn_codes: string[]; private_log?: string };
  restore?: { category: string; private_log: string; table?: string; column?: string; constraint?: string; extension?: string; role?: string };
};
export type MaskedJob = {
  run_id: string; environment_id: string; action: string; status: string; step?: string;
  created_at: string; completed_at?: string; log?: string; error?: MaskedError;
};
export type MaskedPlan = {
  repository_mode?: RepositoryMode;
  scopes: MaskedScope[]; issues: string[]; warnings: string[];
  summary: { branches: number; repositories: number; file_records: number; physical_files: number; timestamp_repairs: number; unprepared_branches: number; converted_repositories?: number };
  repositories: Array<{ key: string; repo_name: string; repository: string; source_type?: string; target_type?: string; converted?: boolean; target_url: string; selected: boolean }>;
  bindings?: Array<{ project_id: string; branch_uuid: string; repository_key: string; source_path: string; path: string; converted: boolean; is_branch_tag?: boolean }>;
  files: Array<{ repository_key: string; path: string; file_uuid: string; bytes: number }>;
  file_preview_limit: number;
};
export type MaskedEnvironment = {
  id: string; name: string; filename: string; bytes: number; status: string; database: string;
  schema_version?: string | null; is_active?: boolean; created_at: string; built_at?: string; activated_at?: string;
  postgres?: { source_version?: string; dump_version?: string; postgres_major?: number };
  inventory?: { scopes: MaskedScope[]; repositories: Array<{ repository: string; repo_name: string }> };
  summary?: { projects: number; branches: number; repositories: number; files: number };
  plan_job_id?: string; plan?: MaskedPlan; last_job_id?: string; job?: MaskedJob;
  last_error?: MaskedError; build_started?: boolean;
  war?: { id: string; schema: string }; latest_validation?: { status: string; checked_at: string; client_test?: string; parse_jump?: string };
  application_url?: string;
};
export type MaskedOverview = {
  enabled: boolean; busy: boolean; configuration_error: string | null; catalog_error?: string | null; max_upload_bytes: number;
  host: { enabled: boolean; public_url: string; postgres_major: number; max_files: number } | null;
  items: MaskedEnvironment[]; total: number; offset: number; limit: number; jobs: MaskedJob[];
  wars: Array<{ id: string; name: string; schema: string }>;
};
const base = "/contrack-environments/masked-dumps";
const post = <T>(action: string, body: unknown) => http<T>(`${base}/${action}`, { method: "POST", body: JSON.stringify(body) });
export const maskedDumpApi = {
  overview: (offset = 0, checkHost = false) => http<MaskedOverview>(`${base}?offset=${offset}&check_host=${checkHost}`),
  environment: (id: string) => http<MaskedEnvironment>(`${base}/environments/${encodeURIComponent(id)}`),
  job: (id: string) => http<MaskedJob>(`${base}/jobs/${encodeURIComponent(id)}`),
  import: (file: File, name: string) => {
    const body = new FormData(); body.append("file", file); body.append("name", name);
    return http<MaskedJob>(`${base}/import`, { method: "POST", body });
  },
  plan: (id: string, scopes: MaskedScope[], repositoryMode: RepositoryMode = 'preserve') => post<MaskedJob>("plan", { environment_id: id, scopes, repository_mode: repositoryMode }),
  prepare: (id: string, planId: string, warId: string) => post<MaskedJob>("prepare", { environment_id: id, plan_id: planId, war_id: warId }),
  activate: (id: string) => post<MaskedJob>("activate", { environment_id: id }),
  rollback: (id: string) => post<MaskedJob>("rollback", { environment_id: id }),
};
