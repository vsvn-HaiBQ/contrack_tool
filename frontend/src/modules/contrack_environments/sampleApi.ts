import { http } from "../../shared/http";

export type SampleTable = { schema: string; name: string; existing: number; target: number; additional: number; protected: boolean };
export type SamplePlan = { tables: SampleTable[]; issues: string[]; warnings: string[]; additional_rows: number; estimated_growth_bytes?: number | null; profile: { name: string; schema_version: string } };
export type SampleJob = {
  run_id: string; action: string; status: string; created_at: string; working_database: string;
  step?: string; error?: { code: string; message: string }; log?: string;
  result?: { plan?: SamplePlan; dataset_id?: string; baseline_id?: string; status?: string };
};
export type SampleDataset = {
  id: string; database: string; status: "BUILT" | "VALIDATED" | "ACTIVE";
  source: { signature: string; database: string; schema_version: string; war: string; run_id: string };
  plan: { profile: { name: string; schema_version: string } }; created_at: string; published_baseline_id?: string;
};
export type SampleProfile = { id: string; profile: { name: string; schema_version: string; tables?: unknown[] }; imported_at: string; table_count?: number };
export type SamplesOverview = { enabled: boolean; ready: boolean; busy?: boolean; profiles: SampleProfile[]; datasets: SampleDataset[]; jobs: SampleJob[] };
const base = "/contrack-environments/data-samples";
const post = <T>(path: string, body: unknown) => http<T>(`${base}/${path}`, { method: "POST", body: JSON.stringify(body) });
export const samplesApi = {
  overview: () => http<SamplesOverview>(base),
  job: (id: string) => http<SampleJob>(`${base}/jobs/${encodeURIComponent(id)}`),
  importProfile: (profile: unknown) => post<SampleProfile>("profiles", { profile }),
  preview: (profile_id: string, scale: number, seed: number) => post<SampleJob>("preview", { profile_id, scale, seed }),
  build: (preview_id: string) => post<SampleJob>("build", { preview_id }),
  action: (action: "validate" | "activate" | "publish", dataset_id: string) => post<SampleJob>(action, { dataset_id }),
};
