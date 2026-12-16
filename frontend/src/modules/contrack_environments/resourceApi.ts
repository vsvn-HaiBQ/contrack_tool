import { http } from "../../shared/http";

export type ResourceKind = "server" | "database" | "repository";
export type ResourceLocation = "same_machine" | "other_machine";
export type ResourceConnection = { location: ResourceLocation; endpoint: string; database: string; token_configured: boolean };
export type ResourceDraft = Omit<ResourceConnection, "token_configured"> & { token: string; clear_token: boolean };
export type ResourceReport = {
  resource: ResourceKind; host: string; platform: string; checked_at: string; location: ResourceLocation;
  details: {
    path?: string; database?: string; version?: string; databases?: string[]; row_counts?: string;
    connectors?: Array<{ port: number; protocol: string; secure: boolean; listening: boolean }>;
    applications?: string[]; startup_available?: boolean; shutdown_available?: boolean;
    tables?: Array<{ schema: string; table: string; estimated_rows: number; table_bytes: number; index_bytes: number }>;
    entries?: Array<{ name: string; kind: string }>; kind?: string;
  };
};
export type ResourceState = {
  revision: string; editable: boolean; same_machine_available: boolean;
  connections: Record<ResourceKind, ResourceConnection>; reports: Record<ResourceKind, ResourceReport | null>;
};
const base = "/contrack-environments/resources";
export const resourceApi = {
  get: () => http<ResourceState>(base),
  save: (kind: ResourceKind, value: ResourceDraft, revision: string) => http<ResourceState>(`${base}/${kind}`, {
    method: "PUT", body: JSON.stringify({ ...value, revision }),
  }),
  collect: (kind: ResourceKind, revision: string) => http<ResourceReport>(`${base}/${kind}/collect`, {
    method: "POST", body: JSON.stringify({ revision }),
  }),
};
