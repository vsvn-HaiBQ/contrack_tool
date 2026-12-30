import { http } from "../../shared/http";

const root = "/daily-reports";
export const dailyApi = {
  sharedHistory: () => http<SharedReport[]>(`${root}/shared/history`),
  sharedPresentation: (id: number) => http<Presentation>(`${root}/shared/${id}/presentation`),
  config: () => http<SourceConfig>(`${root}/config`),
  saveConfig: (config: SourceConfig) => http<SourceConfig>(`${root}/config`, { method: "PUT", body: JSON.stringify(config) }),
  history: () => http<{ date: string; published: boolean; is_weekly?: boolean }[]>(`${root}/history`),
  report: (day: string) => http<Report>(`${root}/${day}`),
  save: (day: string, body: unknown) => http<Report>(`${root}/${day}/draft`, { method: "PUT", body: JSON.stringify(body) }),
  fetch: (day: string, revision: number) => http<Report>(`${root}/${day}/fetch`, { method: "POST", body: JSON.stringify({ revision }) }),
  upload: (day: string, body: FormData) => http<Report>(`${root}/${day}/upload`, { method: "POST", body }),
  publish: (day: string, revision: number) => http<Presentation>(`${root}/${day}/publish`, { method: "POST", body: JSON.stringify({ revision }) }),
  presentation: (day: string) => http<Presentation>(`${root}/${day}/presentation`),
  analyze: (day: string, revision: number, executor: "server" | "local" = "server") => http<ReviewRequest>(`${root}/${day}/analyze`, { method: "POST", body: JSON.stringify({ revision, executor }) }),
  completeAnalysis: (day: string, id: string, body: unknown) => http(`${root}/${day}/analysis/${encodeURIComponent(id)}/complete`, { method: "POST", body: JSON.stringify(body) }),
  followup: (day: string, value: FollowUp) => http(`${root}/${day}/followups${value.id ? `/${value.id}` : ""}`, {
    method: value.id ? "PUT" : "POST", body: JSON.stringify(value)
  }),
  sample: async () => {
    const { apiBase } = await import("../../shared/runtimeConfig");
    const a = document.createElement("a");
    a.href = `${apiBase}${root}/sample-workbook`;
    a.download = "daily-report-sample.xlsx";
    a.click();
  }
};

export type Stage = {
  key: string; name: string; percent: number | null; previous_percent: number | null; delta: number | null;
  est: number | null; spent: number | null; remain: number | null;
  previous_spent?: number | null; spent_delta?: number | null;
  expected_date: string | null; actual_date: string | null; push_date: string | null;
  expected_push_date?: string | null; remain_kind?: "budget" | "effort";
};
export type Editorial = {
  pinned: boolean; position: number; approved: boolean; internal_note: string;
  summary_vi: string; summary_jp: string; impact_vi: string; impact_jp: string;
  next_vi: string; next_jp: string; question_vi: string; question_jp: string;
};
export type Ticket = Stage & {
  newly_done?: boolean;
  aliases: string[]; title: string; status: string | null; assignee: string | null; group: string | null;
  stages: Stage[]; notes?: string; notes_jp?: string; editorial?: Partial<Editorial>; update_state?: string;
  tasks?: { key: string; name: string; story?: string; source: string; notes?: string; notes_jp?: string; stages: Stage[] }[];
  task_changes?: TaskProgressChange[];
  changes?: { task?: string; stage?: string; field: string; before: unknown; after: unknown }[];
  update_checks?: { stage?: string; assignee?: string; updated_at: string; reason: string }[];
  rows?: unknown[];
};
export type TaskProgressChange = {
  task_key: string; task_name: string; task_story?: string | null; stage_key: string; stage: string;
  kind: "changed" | "added" | "missing";
  previous_percent: number | null; percent: number | null; percent_changed: boolean;
  previous_spent: number | null; spent: number | null; spent_changed: boolean; spent_delta: number | null;
};
export type MemberWorkItem = {
  key: string; assignee: string | null; assignment_source: "stage" | "task" | "ticket" | "unassigned";
  kind: "task" | "ticket"; ticket_key: string; aliases: string[]; ticket_title: string | null; ticket_status: string | null;
  task_key: string | null; task_name: string; task_story: string | null; phases: string[];
  status: "in_progress" | "pending" | "uncompared";
  metrics: { key: string; name: string; percent: number | null; previous_percent: number | null; percent_changed: boolean;
    spent: number | null; previous_spent: number | null; spent_changed: boolean; spent_delta: number | null }[];
};
export type FollowUp = {
  id?: number; ticket_key: string; question: string; responsible: string; due_date: string | null;
  status: string; outcome: string; ticket_codes?: string[];
};
export type SourceConfig = {
  layout: "auto" | "mapped" | "estimate";
  include_defects: boolean; include_test: boolean;
  box_file_id: string; percent_scale: string; remain_is_effort: boolean; required_stages: string[];
  stage_names: Record<string, string>;
  sheets: { sheet: string; header_row: number; columns: Record<string, string>; stages: Record<string, Record<string, string>> }[];
};
export type Suggestion = {
  ticket_key: string; ticket_codes: string[]; recommend_pin: boolean; reason: string; evidence: string[];
  verify: string[]; summary_vi: string; summary_jp: string; next_step: string;
};
export type Source = { name?: string; fetched_at?: string; version?: string; provider?: string; sheet?: string; sheets?: string[]; layouts?: string[] };
export type ReviewRequest = { job_id: string; prompt?: string; schema?: unknown; timeout_seconds?: number };
export type Report = {
  revision: number; published_at: string | null; last_error: string | null; codex_configured: boolean;
  available_baseline_date: string | null;
  draft: {
    report_date: string; is_weekly?: boolean; baseline_date?: string | null; source?: Source; tickets: Ticket[];
    editorials: Record<string, Editorial>; acknowledgements: Record<string, string>;
    issues: { id: string; code: string; reason: string; source: string; raw: unknown; ticket_key?: string }[];
    missing_tickets?: { key: string; aliases: string[]; title: string }[];
    member_work?: MemberWorkItem[];
  };
  followups: FollowUp[];
  jobs: { id: string; revision: number; status: string; stale: boolean; executor?: "server" | "local"; error?: string; result?: { suggestions: Suggestion[] } }[];
};
export type Presentation = { report_date: string; is_weekly?: boolean; baseline_date: string | null; source: Source; groups: Record<string, Ticket[]>; member_work?: MemberWorkItem[] };
export type SharedReport = { id: number; report_date: string; is_weekly?: boolean; published_at: string; author: { id: number; username: string } };

export const emptyEditorial = (): Editorial => ({
  pinned: false, position: 0, approved: false, internal_note: "", summary_vi: "", summary_jp: "", impact_vi: "", impact_jp: "",
  next_vi: "", next_jp: "", question_vi: "", question_jp: ""
});
