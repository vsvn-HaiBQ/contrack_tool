from copy import deepcopy
from datetime import date
from io import BytesIO

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
import httpx
from sqlalchemy.orm import Session

from app.db import get_db
from app.dependencies import get_current_user, require_menu_permission
from app.models import User
from app.modules.audit.service import write_audit_log
from app.modules.box.service import BoxClientError, BoxConfigError

from . import service
from .analysis import AnalysisResult, execute_job, review_prompt
from .models import DailyFollowUp, DailyReport, DailyReportSource
from .schemas import AnalyzeRequest, EditDraft, FollowUpIn, LocalAnalysisCompletion, Revision, SourceConfig
from .workbook import MAX_BYTES

actor = require_menu_permission("daily_report")
router = APIRouter(prefix="/daily-reports", tags=["daily-reports"], dependencies=[Depends(get_current_user)])


@router.get("/shared/history")
def shared_history(db: Session = Depends(get_db)):
    rows = (db.query(DailyReport, User.username).join(User, DailyReport.user_id == User.id)
            .filter(DailyReport.published_at.is_not(None), DailyReport.published.is_not(None))
            .order_by(DailyReport.report_date.desc(), DailyReport.published_at.desc(), DailyReport.id.desc()).limit(180).all())
    return [{"id": report.id, "report_date": report.report_date.isoformat(), "published_at": report.published_at.isoformat(),
             "is_weekly": bool(report.draft.get("is_weekly")),
             "author": {"id": report.user_id, "username": username}} for report, username in rows]


@router.get("/shared/{report_id}/presentation")
def shared_presentation(report_id: int, db: Session = Depends(get_db)):
    report = db.get(DailyReport, report_id)
    if not report or not report.published_at or not report.published:
        raise HTTPException(404, "Ngày này chưa có bản đã chốt")
    return service.published_presentation(db, report)


@router.get("/config")
def get_config(db: Session = Depends(get_db), user: User = Depends(actor)):
    return service.source_config(db, user.id)


@router.put("/config")
def save_config(body: SourceConfig, db: Session = Depends(get_db), user: User = Depends(actor)):
    row = db.get(DailyReportSource, user.id)
    if not row:
        row = DailyReportSource(user_id=user.id)
        db.add(row)
    row.config = body.model_dump()
    db.commit()
    return row.config


@router.get("/history")
def history(db: Session = Depends(get_db), user: User = Depends(actor)):
    return [{"date": r.report_date.isoformat(), "published": bool(r.published_at), "is_weekly": bool(r.draft.get("is_weekly"))} for r in
            db.query(DailyReport).filter_by(user_id=user.id).order_by(DailyReport.report_date.desc()).limit(180)]


@router.get("/sample-workbook")
def sample_workbook(_: User = Depends(actor)):
    from .sample import sample_bytes
    return StreamingResponse(BytesIO(sample_bytes()), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                             headers={"Content-Disposition": 'attachment; filename="daily-report-sample.xlsx"'})


@router.get("/{day}")
def get_report(day: date, db: Session = Depends(get_db), user: User = Depends(actor)):
    return service.serialize(db, user.id, day)


@router.post("/{day}/fetch")
def fetch(day: date, body: Revision, db: Session = Depends(get_db), user: User = Depends(actor)):
    try:
        config = SourceConfig.model_validate(service.source_config(db, user.id))
        content, metadata = service.fetch_box(db, user, config)
        return service.import_content(db, user.id, day, body.revision, content, metadata, config)
    except (BoxClientError, BoxConfigError, httpx.HTTPError, ValueError) as exc:
        message = str(exc) if isinstance(exc, (ValueError, BoxConfigError)) else "Không lấy được file Box. Kiểm tra kết nối/quyền đọc trong Settings rồi thử lại"
        service.import_failure(db, user.id, day, message)
        return service.serialize(db, user.id, day)


@router.post("/{day}/upload")
def upload(day: date, revision: int = Form(ge=0), file: UploadFile = File(...),
           db: Session = Depends(get_db), user: User = Depends(actor)):
    try:
        content = file.file.read(MAX_BYTES + 1)
        if not (file.filename or "").lower().endswith((".xlsx", ".xlsm")):
            raise ValueError("Chỉ hỗ trợ .xlsx/.xlsm")
        config = SourceConfig.model_validate(service.source_config(db, user.id))
        estimate = [mapping for mapping in config.sheets if mapping.sheet.strip().casefold() == "estimate"]
        if not estimate:
            raise ValueError("Chưa có ánh xạ sheet Estimate. Mở Cấu hình nguồn để chọn đúng sheet và cột")
        config = config.model_copy(update={"sheets": [mapping for mapping in config.sheets
            if mapping.sheet.strip().casefold() in {"estimate", "defect", "defects", "est_test"}]})
        return service.import_content(db, user.id, day, revision, content,
                                      {"provider": "upload", "name": file.filename, "version": None}, config)
    except ValueError as exc:
        service.import_failure(db, user.id, day, str(exc))
        return service.serialize(db, user.id, day)
    finally:
        file.file.close()


@router.put("/{day}/draft")
def save_draft(day: date, body: EditDraft, db: Session = Depends(get_db), user: User = Depends(actor)):
    row = service.get_report(db, user.id, day, lock=True)
    service.check_revision(row, body.revision)
    keys = {t["key"] for t in row.draft.get("tickets", [])} | set(row.draft.get("editorials", {}))
    if set(body.editorials) - keys:
        raise HTTPException(400, "Nội dung tham chiếu ticket chưa có trong dữ liệu đã lưu")
    draft = deepcopy(row.draft)
    draft.update({"editorials": {key: e.model_dump() for key, e in body.editorials.items()},
                  "acknowledgements": body.acknowledgements})
    if body.is_weekly is not None and body.is_weekly != bool(draft.get("is_weekly")):
        draft["is_weekly"] = body.is_weekly
        draft = service.recompare(db, user.id, day, draft)
    row.draft, row.revision = draft, row.revision + 1
    db.commit()
    return service.serialize(db, user.id, day)


@router.post("/{day}/publish")
def publish(day: date, body: Revision, db: Session = Depends(get_db), user: User = Depends(actor)):
    result = service.publish(db, user.id, day, body.revision)
    write_audit_log(db, actor=user, action="publish_daily_report", target_type="daily_report", target_id=str(day),
                    payload_after={"revision": body.revision})
    db.commit()
    return result


@router.get("/{day}/presentation")
def get_presentation(day: date, db: Session = Depends(get_db), user: User = Depends(actor)):
    row = service.get_report(db, user.id, day)
    if not row or not row.published:
        raise HTTPException(404, "Ngày này chưa có bản đã chốt")
    return service.published_presentation(db, row)


@router.post("/{day}/analyze", status_code=202)
def analyze(day: date, body: AnalyzeRequest, tasks: BackgroundTasks, db: Session = Depends(get_db), user: User = Depends(actor)):
    job_id = service.queue_analysis(db, user.id, day, body.revision, body.executor)
    if body.executor == "server":
        tasks.add_task(execute_job, job_id)
        return {"job_id": job_id}
    from app.core.config import settings
    job = service.local_analysis_job(db, user.id, day, job_id)
    return {"job_id": job_id, "prompt": review_prompt(job.input), "schema": AnalysisResult.model_json_schema(),
            "timeout_seconds": settings.daily_codex_timeout}


@router.post("/{day}/analysis/{job_id}/complete")
def complete_analysis(day: date, job_id: str, body: LocalAnalysisCompletion, db: Session = Depends(get_db), user: User = Depends(actor)):
    service.complete_local_analysis(db, user.id, day, job_id, body)
    return {"ok": True}


@router.post("/{day}/followups", status_code=201)
def create_followup(day: date, body: FollowUpIn, db: Session = Depends(get_db), user: User = Depends(actor)):
    report = service.get_report(db, user.id, day, lock=True)
    if body.ticket_key not in {t["key"] for t in report.draft.get("tickets", [])}:
        raise HTTPException(400, "Chọn ticket có trong bản nháp")
    row = DailyFollowUp(user_id=user.id, **body.model_dump())
    db.add(row)
    for r in db.query(DailyReport).filter_by(user_id=user.id).all():
        r.revision += 1  # Every analysis also depends on shared follow-ups.
    db.commit()
    db.refresh(row)
    return service.followup_dict(row)


@router.put("/{day}/followups/{followup_id}")
def update_followup(day: date, followup_id: int, body: FollowUpIn, db: Session = Depends(get_db), user: User = Depends(actor)):
    report = service.get_report(db, user.id, day, lock=True)
    row = db.query(DailyFollowUp).filter_by(id=followup_id, user_id=user.id).first()
    if not row:
        raise HTTPException(404, "Không tìm thấy việc theo dõi")
    if body.ticket_key != row.ticket_key:
        raise HTTPException(400, "Giữ nguyên ticket của việc theo dõi")
    for k, v in body.model_dump().items():
        setattr(row, k, v)
    # Mark every existing draft's analysis obsolete when shared follow-up state changes.
    for r in db.query(DailyReport).filter_by(user_id=user.id).all():
        r.revision += 1
    db.commit()
    db.refresh(row)
    return service.followup_dict(row)
