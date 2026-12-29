import { dailyApi, type Report } from "./api";
import { HttpError } from "../../shared/http";
import { localServerApi } from "../../shared/localServer";
import type { DocumentTranslationSettings } from "../../shared/types";

export async function startLocalReview(day: string, revision: number, saved: DocumentTranslationSettings) {
  let health;
  try { health = await localServerApi.dailyReport.health(); }
  catch (error) {
    if (error instanceof HttpError && error.status === 404) throw new Error("Cập nhật Local Server để dùng Rà soát cùng Codex.");
    throw new Error("Không kết nối được Local Server. Khởi động Local Server đã thiết lập Codex rồi thử lại.");
  }
  if (!health.ok) throw new Error("Codex CLI trên Local Server chưa sẵn sàng. Kiểm tra kết nối Codex đã thiết lập trên máy chạy Local Server.");
  const request = await dailyApi.analyze(day, revision, "local");
  try {
    await localServerApi.dailyReport.start({
      id: request.job_id, prompt: request.prompt, schema: request.schema, timeout_seconds: request.timeout_seconds,
      model: saved.model || undefined, reasoning_effort: saved.reasoning_effort || undefined
    });
  } catch (error) {
    await dailyApi.completeAnalysis(day, request.job_id, { status: "failed", error: "unavailable" });
    throw error;
  }
}

export async function syncLocalReviews(day: string, jobs: Report["jobs"]) {
  for (const job of jobs.filter(job => job.executor === "local" && ["queued", "running"].includes(job.status))) {
    try {
      const local = await localServerApi.dailyReport.job(job.id);
      if (local.status === "running") continue;
      try {
        await dailyApi.completeAnalysis(day, job.id, { status: local.status, result: local.result, error: local.error || "cli_failed" });
      } catch (error) {
        if (!(error instanceof HttpError) || error.status !== 422) throw error;
        await dailyApi.completeAnalysis(day, job.id, { status: "failed", error: "invalid_result" });
      }
    } catch (error) {
      if (!(error instanceof HttpError) || error.status !== 404) throw error;
      await dailyApi.completeAnalysis(day, job.id, { status: "failed", error: "unavailable" });
    }
  }
}
