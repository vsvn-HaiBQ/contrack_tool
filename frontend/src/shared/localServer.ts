import { HttpError } from "./http";
import { nodeServerBase, openXmlBase, fileHandlerBase } from "./runtimeConfig";
import type { DocumentFileProcessor, FileHandlerMetadata, FileHandlerSheet, FileHandlerSlide, FileHandlerUnit, LocalServerHealth, LocalServerUpdateCheck, LocalServerUpdateInstallResult } from "./types";

export const localServerBase = nodeServerBase;

type SettingResponse<T> = {
  key: string;
  value: T | null;
};

type DefaultPaths = {
  sourceFolder: string;
  buildFolder: string;
};

export type LocalPathValidation = {
  path: string;
  exists: boolean;
  is_directory: boolean;
  is_file: boolean;
  valid: boolean;
  message: string;
};

export type CodexModelOption = {
  slug: string;
  display_name: string;
  description?: string;
  default_reasoning_level?: string;
  supported_reasoning_levels?: Array<{ effort: string; description?: string }>;
  additional_speed_tiers?: string[];
};

function messageFromBody(body: unknown, fallback: string): string {
  if (body && typeof body === "object") {
    const message = (body as { message?: unknown }).message;
    if (typeof message === "string" && message.trim()) {
      return message;
    }
  }
  return fallback;
}

async function localHttp<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${localServerBase}${path}`, {
      headers: {
        "Content-Type": "application/json",
        ...(init?.headers ?? {})
      },
      ...init
    });
  } catch (error) {
    throw new Error(`Node processing server is not reachable at ${localServerBase}. Start the Node server and retry.`);
  }

  let body: unknown = null;
  const text = await response.text();
  if (text) {
    try {
      body = JSON.parse(text);
    } catch {
      body = text;
    }
  }

  if (!response.ok) {
    throw new HttpError(response.status, messageFromBody(body, response.statusText || "Local server request failed"));
  }
  return body as T;
}

function jsonBody(payload: unknown): RequestInit {
  return {
    method: "POST",
    body: JSON.stringify(payload)
  };
}

function withDocumentProcessor(payload: unknown): Record<string, unknown> {
  const body = payload && typeof payload === "object" && !Array.isArray(payload)
    ? { ...(payload as Record<string, unknown>) }
    : {};
  const configured = body.openxml_base_url ?? body.openXmlBaseUrl;
  const configuredFileHandler = body.filehandler_base_url ?? body.fileHandlerBaseUrl;
  return {
    ...body,
    file_processor: body.file_processor ?? body.fileProcessor ?? "openxml",
    filehandler_base_url: typeof configuredFileHandler === "string" && configuredFileHandler.trim() ? configuredFileHandler : fileHandlerBase,
    openxml_base_url: typeof configured === "string" && configured.trim() ? configured : openXmlBase
  };
}

function documentHealthQuery(fileProcessor: DocumentFileProcessor): string {
  const query = new URLSearchParams({
    file_processor: fileProcessor, openxml_base_url: openXmlBase, filehandler_base_url: fileHandlerBase
  });
  return `/document-translation/health?${query}`;
}

export const localServerApi = {
  health: () => localHttp<LocalServerHealth>("/health"),
  updates: {
    status: () => localHttp<LocalServerUpdateCheck>("/updates/status"),
    check: (payload: unknown) => localHttp<LocalServerUpdateCheck>("/updates/check", jsonBody(payload)),
    install: (payload: unknown) => localHttp<LocalServerUpdateInstallResult>("/updates/install", jsonBody(payload))
  },
  defaultPaths: () => localHttp<DefaultPaths>("/settings/default-paths"),
  getSetting: async <T = unknown>(key: string) => {
    const response = await localHttp<SettingResponse<T>>(`/settings/${encodeURIComponent(key)}`);
    return response.value;
  },
  setSetting: async <T = unknown>(key: string, value: T) => {
    const response = await localHttp<SettingResponse<T>>(`/settings/${encodeURIComponent(key)}`, {
      method: "PUT",
      body: JSON.stringify({ value })
    });
    return response.value;
  },
  selectDirectory: async (currentPath?: string) => {
    const response = await localHttp<{ path: string | null }>("/dialog/select-directory", jsonBody({ currentPath }));
    return response.path;
  },
  selectFile: async (currentPath?: string) => {
    const response = await localHttp<{ path: string | null }>("/dialog/select-file", jsonBody({ currentPath }));
    return response.path;
  },
  selectFiles: async (currentPath?: string) => {
    const response = await localHttp<{ paths: string[] }>("/dialog/select-files", jsonBody({ currentPath }));
    return response.paths ?? [];
  },
  openPath: (targetPath: string) => localHttp<{ ok: boolean }>("/shell/open-path", jsonBody({ path: targetPath })),
  openContainingFolder: (targetPath: string) =>
    localHttp<{ ok: boolean }>("/shell/open-containing-folder", jsonBody({ path: targetPath })),
  validatePath: (targetPath: string, mustBeDirectory = true) =>
    localHttp<LocalPathValidation>("/filesystem/validate-path", jsonBody({ path: targetPath, mustBeDirectory })),
  createDirectory: (targetPath: string) =>
    localHttp<{ ok: boolean; path: string; message: string }>("/filesystem/create-directory", jsonBody({ path: targetPath })),
  build: {
    start: (payload: unknown) => localHttp<import("./types").BuildJob>("/build/start", jsonBody(payload)),
    getJob: (jobId: string) => localHttp<import("./types").BuildJob>(`/build/jobs/${encodeURIComponent(jobId)}`),
    cancelJob: (jobId: string) =>
      localHttp<import("./types").BuildJob>(`/build/jobs/${encodeURIComponent(jobId)}/cancel`, jsonBody({}))
  },
  box: {
    uploadArtifacts: (payload: unknown) => localHttp<import("./types").BoxUploadResult>("/box/upload-artifacts", jsonBody(payload))
  },
  dailyReport: {
    health: (model = "", reasoning = "") => localHttp<{ ok: boolean; message: string; error?: LocalDailyReview["error"]; model?: string; reasoning_effort?: string }>(`/daily-report/codex/health?${new URLSearchParams({ model, reasoning_effort: reasoning })}`),
    start: (payload: unknown) => localHttp<LocalDailyReview>("/daily-report/codex/review", jsonBody(payload)),
    job: (id: string) => localHttp<LocalDailyReview>(`/daily-report/codex/jobs/${encodeURIComponent(id)}`)
  },
  documentTranslation: {
    health: (fileProcessor: DocumentFileProcessor = "openxml") =>
      localHttp<{
        ok: boolean;
        file_processor: DocumentFileProcessor;
        processor: { ok: boolean; base_url: string; message: string };
        codex: { ok: boolean; command: string; message: string; version?: string };
        defaults: Record<string, unknown>;
      }>(documentHealthQuery(fileProcessor)),
    models: async () => {
      const response = await localHttp<{ models: CodexModelOption[] }>("/document-translation/models");
      return response.models;
    },
    sheets: async (payload: unknown) => {
      const response = await localHttp<{ sheets: string[] | FileHandlerSheet[] }>("/document-translation/sheets", jsonBody(withDocumentProcessor(payload)));
      return response.sheets;
    },
    slides: async (payload: unknown) => {
      const response = await localHttp<{ slides: FileHandlerSlide[] }>("/document-translation/slides", jsonBody(withDocumentProcessor(payload)));
      return response.slides;
    },
    extract: (payload: unknown) =>
      localHttp<{ file_path: string; extension: string; file_type?: string; sheets: string[]; segment_count: number; segments: string[]; metadata?: FileHandlerMetadata; units?: FileHandlerUnit[] }>(
        "/document-translation/extract",
        jsonBody(withDocumentProcessor(payload))
      ),
    start: (payload: unknown) =>
      localHttp<import("./types").DocumentTranslationJob>("/document-translation/translate", jsonBody(withDocumentProcessor(payload))),
    getJob: (jobId: string) =>
      localHttp<import("./types").DocumentTranslationJob>(`/document-translation/jobs/${encodeURIComponent(jobId)}`),
    cancelJob: (jobId: string) =>
      localHttp<import("./types").DocumentTranslationJob>(`/document-translation/jobs/${encodeURIComponent(jobId)}/cancel`, jsonBody({}))
  },
  gitEol: {
    previewWorkingTree: (payload: unknown) =>
      localHttp<import("./types").GitEolPreview>("/git-eol/working-tree/preview", jsonBody(payload)),
    startWorkingTreePreview: (payload: unknown) =>
      localHttp<{ job_id: string; status: string }>("/git-eol/working-tree/preview/start", jsonBody(payload)),
    startBranchPreview: (payload: unknown) =>
      localHttp<{ job_id: string; status: string }>("/git-eol/branch/preview/start", jsonBody(payload)),
    previewJob: (jobId: string) =>
      localHttp<{
        job_id: string;
        status: "running" | "succeeded" | "failed" | string;
        current: number;
        total: number;
        path: string;
        message?: string;
        result: import("./types").GitEolPreview | null;
        error: string | null;
      }>(`/git-eol/preview/jobs/${encodeURIComponent(jobId)}`),
    workingTreePreviewJob: (jobId: string) =>
      localHttp<{
        job_id: string;
        status: "running" | "succeeded" | "failed" | string;
        current: number;
        total: number;
        path: string;
        result: import("./types").GitEolPreview | null;
        error: string | null;
      }>(`/git-eol/working-tree/preview/jobs/${encodeURIComponent(jobId)}`),
    structuredDiff: (payload: unknown) =>
      localHttp<import("./types").GitEolStructuredDiff>("/git-eol/working-tree/structured-diff", jsonBody(payload)),
    fixWorkingTree: (payload: unknown) =>
      localHttp<import("./types").GitEolFixResult>("/git-eol/working-tree/fix", jsonBody(payload)),
    commitWorkingTree: (payload: unknown) =>
      localHttp<import("./types").GitEolCommitResult>("/git-eol/working-tree/commit", jsonBody(payload)),
    pushWorkingTree: (payload: unknown) =>
      localHttp<import("./types").GitEolPushResult>("/git-eol/working-tree/push", jsonBody(payload))
  }
};

export type LocalDailyReview = {
  id: string; status: "running" | "succeeded" | "failed";
  result: { suggestions: import("../modules/daily_report/api").Suggestion[] } | null;
  error: "authentication" | "timeout" | "invalid_result" | "model_unavailable" | "reasoning_unsupported" | "input_too_large" | "cli_failed" | null;
};
