from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime, timezone
from uuid import uuid4

from fastapi import HTTPException
import httpx
from sqlalchemy.orm import Session

from app.models import User, UserSettings
from app.modules.box import service as box

from .comparison import compare, presentation, spent_comparison
from .models import DailyAnalysisJob, DailyFollowUp, DailyReport, DailyReportSource, DailyTicketAlias
from .schemas import SourceConfig, default_config
from .workbook import MAX_BYTES, read_workbook


def now():
    return datetime.now(timezone.utc)


def source_config(db, user_id):
    row = db.get(DailyReportSource, user_id)
    return SourceConfig.model_validate(row.config).model_dump() if row else default_config()


def get_report(db: Session, user_id: int, day: date, *, lock=False):
    if lock:
        # Serialize all report mutations for the single PM, including first creation.
        db.query(User).filter_by(id=user_id).with_for_update().one()
    row = db.query(DailyReport).filter_by(user_id=user_id, report_date=day).first()
    if row:
        return row
    if not lock:
        return None
    row = DailyReport(user_id=user_id, report_date=day, revision=0,
                      draft={"report_date": day.isoformat(), "tickets": [], "issues": [], "editorials": {}, "acknowledgements": {}})
    db.add(row)
    db.flush()
    return row


def check_revision(row, revision):
    if row.revision != revision:
        raise HTTPException(409, "Bản nháp đã thay đổi. Tải lại trước khi tiếp tục")


def baseline(db, user_id, day, *, weekly=False):
    query = db.query(DailyReport).filter(DailyReport.user_id == user_id, DailyReport.report_date < day,
                                        DailyReport.published_at.is_not(None), DailyReport.published.is_not(None))
    if weekly:
        # The day marker can be changed without rewriting its finalized snapshot.
        query = query.filter(DailyReport.draft["is_weekly"].as_boolean().is_(True))
    return query.order_by(DailyReport.report_date.desc()).first()


def recompare(db, user_id, day, draft):
    base = baseline(db, user_id, day, weekly=bool(draft.get("is_weekly")))
    if draft.get("tickets"):
        config = SourceConfig.model_validate(draft["config"])
        draft = compare(draft, base.published["snapshot"] if base else None, day.isoformat(), config.remain_is_effort)
    draft["baseline_date"] = base.report_date.isoformat() if base else None
    draft["editorials"] = {k: {**v, "approved": False} for k, v in draft.get("editorials", {}).items()}
    draft["acknowledgements"] = {}
    return draft


def enrich_saved_comparison(db, user_id, draft):
    if "member_work" not in draft or any("previous_spent" not in ticket or "task_changes" not in ticket for ticket in draft.get("tickets", [])):
        base_date = draft.get("baseline_date")
        base = get_report(db, user_id, date.fromisoformat(base_date)) if base_date else None
        spent_comparison(draft, base.published["snapshot"] if base and base.published else None)
    return draft


def published_presentation(db, row):
    stored = deepcopy(row.published["presentation"])
    tickets = [ticket for group in stored["groups"].values() for ticket in group]
    if "member_work" not in stored or any("previous_spent" not in ticket or "task_changes" not in ticket for ticket in tickets):
        # Older reports gain derived fields from their frozen sources, preserving
        # the saved grouping, ordering, percentages and approved narrative.
        snapshot = enrich_saved_comparison(db, row.user_id, deepcopy(row.published["snapshot"]))
        safe_presentation = presentation(snapshot)
        stored["member_work"] = safe_presentation["member_work"]
        safe = {ticket["key"]: ticket for group in safe_presentation["groups"].values() for ticket in group}
        for ticket in tickets:
            source = safe.get(ticket["key"])
            if not source:
                continue
            for field in ("previous_spent", "spent_delta", "task_changes"):
                ticket[field] = source[field]
            stages = {stage["key"]: stage for stage in source["stages"]}
            for stage in ticket.get("stages", []):
                if stage["key"] in stages:
                    for field in ("previous_spent", "spent_delta"):
                        stage[field] = stages[stage["key"]][field]
    return stored


def followup_dict(row):
    return {"id": row.id, "ticket_key": row.ticket_key, "question": row.question, "responsible": row.responsible,
            "due_date": row.due_date.isoformat() if row.due_date else None, "status": row.status,
            "outcome": row.outcome, "updated_at": row.updated_at.isoformat() if row.updated_at else None}


def followups(db, user_id):
    aliases = {}
    for row in db.query(DailyTicketAlias).filter_by(user_id=user_id).all():
        aliases.setdefault(row.ticket_key, []).append(row.alias)
    return [{**followup_dict(r), "ticket_codes": sorted(aliases.get(r.ticket_key, []))} for r in
            db.query(DailyFollowUp).filter_by(user_id=user_id).order_by(DailyFollowUp.id).all()]


def serialize(db, user_id, day):
    row = get_report(db, user_id, day)
    base = baseline(db, user_id, day, weekly=bool(row and row.draft.get("is_weekly")))
    jobs = db.query(DailyAnalysisJob).filter_by(report_id=row.id).order_by(DailyAnalysisJob.created_at.desc()).limit(8).all() if row else []
    from app.core.config import settings
    job_data = []
    for job in jobs:
        created = job.created_at.replace(tzinfo=timezone.utc) if job.created_at.tzinfo is None else job.created_at
        if job.status in {"queued", "running"} and (now() - created).total_seconds() > settings.daily_codex_timeout + 120:
            job.status, job.error, job.finished_at = "failed", "Tác vụ quá hạn hoặc server đã khởi động lại. Có thể chạy lại", now()
            db.commit()
        job_data.append({"id": job.id, "revision": job.revision, "status": job.status, "error": job.error,
                         "result": job.result, "stale": not row or job.revision != row.revision,
                         "executor": job.input.get("_executor", "server"), "created_at": job.created_at.isoformat()})
    draft = deepcopy(row.draft) if row else {"report_date": day.isoformat(), "tickets": [], "issues": [], "editorials": {}, "acknowledgements": {}}
    draft.setdefault("is_weekly", False)
    enrich_saved_comparison(db, user_id, draft)
    return {"id": row.id if row else None, "revision": row.revision if row else 0, "draft": draft,
            "published_at": row.published_at.isoformat() if row and row.published_at else None,
            "last_error": row.last_error if row else None, "followups": followups(db, user_id), "jobs": job_data,
            "available_baseline_date": base.report_date.isoformat() if base else None,
            "codex_configured": bool(settings.daily_codex_command and settings.daily_codex_model)}


def import_content(db, user_id, day, revision, content, metadata, config):
    row = get_report(db, user_id, day, lock=True)
    check_revision(row, revision)
    aliases = {r.alias: r.ticket_key for r in db.query(DailyTicketAlias).filter_by(user_id=user_id).all()}
    snapshot, new_aliases = read_workbook(content, config, aliases)
    metadata = {**metadata, "sheets": snapshot.get("source_sheets", []), "layouts": snapshot.get("layouts", [])}
    if len(metadata["sheets"]) == 1:
        metadata["sheet"] = metadata["sheets"][0]
    else:
        metadata.pop("sheet", None)
    weekly = bool(row.draft.get("is_weekly"))
    latest = baseline(db, user_id, day)
    base = baseline(db, user_id, day, weekly=True) if weekly else latest
    old = base.published["snapshot"] if base else None
    draft = compare(snapshot, old, day.isoformat(), config.remain_is_effort)
    editorials = row.draft.get("editorials", {}) or (latest.published["snapshot"] if latest else {}).get("editorials", {})
    draft.update({"report_date": day.isoformat(), "is_weekly": weekly,
                  "baseline_date": base.report_date.isoformat() if base else None,
                  "source": {**metadata, "fetched_at": now().isoformat()}, "config": config.model_dump(),
                  "editorials": {k: {**v, "approved": False} for k, v in editorials.items()}, "acknowledgements": {}})
    for alias, key in new_aliases.items():
        if alias not in aliases:
            db.add(DailyTicketAlias(user_id=user_id, alias=alias, ticket_key=key))
    row.draft, row.revision, row.last_error = draft, row.revision + 1, None
    db.commit()
    return serialize(db, user_id, day)


def fetch_box(db, user, config: SourceConfig):
    if not config.box_file_id:
        raise ValueError("Chưa cấu hình Box file ID")
    prefs = db.get(UserSettings, user.id)
    if not prefs:
        raise ValueError("Chưa có kết nối Box trong Settings")
    token, _, _ = box.get_verified_access_token(db, prefs)
    with httpx.Client(headers={"Authorization": f"Bearer {token}"}, timeout=60, follow_redirects=True) as client:
        response = client.get(f"{box.BOX_API_BASE}/files/{config.box_file_id}", params={"fields": "id,name,size,file_version,modified_at"})
        response.raise_for_status()
        metadata = response.json()
        if not metadata.get("name", "").lower().endswith((".xlsx", ".xlsm")):
            raise ValueError("Nguồn Box phải là workbook .xlsx/.xlsm")
        if metadata.get("size", 0) > MAX_BYTES:
            raise ValueError("Workbook vượt quá 20 MB")
        version = (metadata.get("file_version") or {}).get("id")
        params = {"version": version} if version else {}
        # Pin the download to the same version returned by metadata.
        with client.stream("GET", f"{box.BOX_API_BASE}/files/{config.box_file_id}/content", params=params) as download:
            download.raise_for_status()
            if download.status_code != 200:
                raise ValueError("Box chưa sẵn sàng tải file; thử lại sau")
            chunks, size = [], 0
            for chunk in download.iter_bytes():
                size += len(chunk)
                if size > MAX_BYTES:
                    raise ValueError("Workbook vượt quá 20 MB")
                chunks.append(chunk)
        return b"".join(chunks), {"provider": "box", "file_id": config.box_file_id,
                                  "name": metadata["name"], "version": version, "modified_at": metadata.get("modified_at")}


def import_failure(db, user_id, day, message):
    db.rollback()
    row = get_report(db, user_id, day, lock=True)
    row.last_error = message
    db.commit()


def publish(db, user_id, day, revision):
    row = get_report(db, user_id, day, lock=True)
    check_revision(row, revision)
    if row.published_at:
        raise HTTPException(409, "Ngày này đã chốt; bản đã chốt được giữ nguyên")
    if not row.draft.get("tickets"):
        raise HTTPException(400, "Lấy dữ liệu trước khi chốt")
    base = baseline(db, user_id, day, weekly=bool(row.draft.get("is_weekly")))
    base_date = base.report_date.isoformat() if base else None
    if row.draft.get("baseline_date") != base_date:
        draft = recompare(db, user_id, day, row.draft)
        row.draft, row.revision = draft, row.revision + 1
        db.commit()
        raise HTTPException(409, "Mốc so sánh vừa thay đổi. Đã tính lại chênh lệch từ dữ liệu đã lưu; tải lại để PM kiểm tra và duyệt trước khi chốt")
    unapproved = []
    for ticket in row.draft["tickets"]:
        edit = row.draft.get("editorials", {}).get(ticket["key"], {})
        if edit.get("pinned") and not edit.get("approved"):
            unapproved.append(" / ".join(ticket.get("aliases") or [ticket["key"]]))
    if unapproved:
        raise HTTPException(400, "Ticket ưu tiên chưa được PM duyệt (bấm Duyệt toàn bộ): " + ", ".join(unapproved))
    snapshot = enrich_saved_comparison(db, user_id, deepcopy(row.draft))
    row.published = {"revision": row.revision, "snapshot": snapshot,
                     "presentation": presentation(snapshot)}
    row.published_at = now()
    db.commit()
    return row.published["presentation"]


def queue_analysis(db, user_id, day, revision, executor="server"):
    from app.core.config import settings
    row = get_report(db, user_id, day, lock=True)
    check_revision(row, revision)
    if not row.draft.get("tickets"):
        raise HTTPException(400, "Lấy dữ liệu trước khi phân tích")
    if executor == "server" and (not settings.daily_codex_command or not settings.daily_codex_model):
        raise HTTPException(503, "Server chưa cấu hình CONTRACK_DAILY_CODEX_COMMAND và CONTRACK_DAILY_CODEX_MODEL")
    active = db.query(DailyAnalysisJob).filter(DailyAnalysisJob.report_id == row.id, DailyAnalysisJob.status.in_(["queued", "running"])).first()
    if active:
        raise HTTPException(409, "Đang có tác vụ phân tích; đợi kết quả hoặc tải lại khi tác vụ quá hạn")
    payload = {"draft": deepcopy(row.draft), "followups": [f for f in followups(db, user_id) if f["status"] == "open"], "_executor": executor}
    job = DailyAnalysisJob(id=str(uuid4()), report_id=row.id, revision=row.revision, status="queued", input=payload, created_at=now())
    db.add(job)
    db.commit()
    return job.id


def local_analysis_job(db, user_id, day, job_id):
    row = get_report(db, user_id, day, lock=True)
    job = db.query(DailyAnalysisJob).filter_by(id=job_id, report_id=row.id).with_for_update().first()
    if not job or job.input.get("_executor") != "local":
        raise HTTPException(404, "Không tìm thấy tác vụ Codex Local")
    return job


def complete_local_analysis(db, user_id, day, job_id, body):
    from .analysis import AnalysisResult, validate_result
    job = local_analysis_job(db, user_id, day, job_id)
    if job.status not in {"queued", "running"}:
        return  # Idempotent when multiple tabs finish the same local task.
    if body.status == "succeeded":
        try:
            job.result = validate_result(job.input, AnalysisResult.model_validate(body.result))
        except ValueError:
            raise HTTPException(422, "Kết quả Codex không hợp lệ hoặc chứa ticket ngoài báo cáo")
        job.status, job.error = "succeeded", None
    else:
        errors = {
            "unavailable": "Không tìm thấy tác vụ trên Local Server. Kiểm tra Local Server rồi chạy phân tích lại.",
            "authentication": "Codex CLI trên Local Server chưa đăng nhập. Dùng tài khoản Codex đã thiết lập trên máy chạy Local Server.",
            "timeout": "Codex phân tích quá thời gian cho phép. Có thể chạy lại; số liệu được giữ nguyên.",
            "invalid_result": "Codex trả kết quả không hợp lệ. Có thể chạy lại; số liệu được giữ nguyên.",
            "cli_failed": "Codex CLI trên Local Server bị lỗi. Kiểm tra model và kết nối Codex rồi chạy lại.",
            "model_unavailable": "Model đang chọn không được tài khoản Codex hiện tại hỗ trợ. Chọn model từ danh sách CLI trong Dịch tài liệu rồi thử lại.",
            "reasoning_unsupported": "Mức Reasoning đang chọn không được model Codex hỗ trợ. Kiểm tra Codex config trong Dịch tài liệu rồi thử lại.",
            "input_too_large": "Dữ liệu báo cáo vượt giới hạn đầu vào của model Codex. Giảm dữ liệu gửi hoặc chọn model có cửa sổ ngữ cảnh lớn hơn.",
        }
        job.status, job.error = "failed", errors[body.error]
    job.finished_at = now()
    db.commit()
