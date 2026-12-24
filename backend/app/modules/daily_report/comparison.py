from copy import deepcopy

from .workbook import issue


def status_kind(value):
    value = (value or "").strip().lower()
    if value in {"done", "closed", "resolved", "完了", "đã hoàn thành"}:
        return "done"
    if value in {"pending", "blocked", "保留", "chờ"}:
        return "pending"
    if value in {"new", "open", "not started", "未着手", "chưa bắt đầu"}:
        return "new"
    return "active"


def compare(snapshot, baseline, report_date, remain_is_effort=True):
    data = deepcopy(snapshot)
    previous = {t["key"]: t for t in (baseline or {}).get("tickets", [])}
    data["issues"] = [x for x in data.get("issues", []) if x["code"] not in {"pending_reason", "remain_zero", "remain_negative", "done_incomplete"}]
    for t in data.get("tickets", []):
        before = previous.get(t["key"])
        old_stages = {s["key"]: s for s in (before or {}).get("stages", [])}
        changes = []
        pairs = [(s, old_stages.get(s["key"]), None) for s in t["stages"]]
        old_tasks = {task["key"]: task for task in (before or {}).get("tasks", [])}
        for task in t.get("tasks", []):
            old_task = old_tasks.get(task["key"], {})
            old_task_stages = {s["key"]: s for s in old_task.get("stages", [])}
            pairs.extend((s, old_task_stages.get(s["key"]), task["name"]) for s in task["stages"])
            for old_stage in old_task.get("stages", []):
                if old_stage["key"] not in {s["key"] for s in task["stages"]}:
                    changes.append({"task": task["name"], "stage": old_stage["name"], "field": "stage", "before": old_stage, "after": None})
            if old_task:
                for field in ("name", "story", "notes", "notes_jp"):
                    if task.get(field) != old_task.get(field):
                        changes.append({"task": task["name"], "field": field, "before": old_task.get(field), "after": task.get(field)})
        for old_task in (before or {}).get("tasks", []):
            if old_task["key"] not in {task["key"] for task in t.get("tasks", [])}:
                changes.append({"task": old_task["name"], "field": "task", "before": old_task["name"], "after": None})
        for stage, old, task_name in pairs:
            a, b = (old or {}).get("percent"), stage.get("percent")
            stage["previous_percent"] = a
            stage["delta"] = round(b - a, 6) if a is not None and b is not None else None
            stage["comparison"] = "Chưa có số để so sánh" if stage["delta"] is None else ("Chưa thấy thay đổi" if stage["delta"] == 0 else "Có cập nhật")
            if before and not old:
                changes.append({"task": task_name, "stage": stage["name"], "field": "stage", "before": None, "after": {k: stage.get(k) for k in ("name", "percent", "est", "spent", "remain")}})
            for metric in ("percent", "est", "spent", "remain", "expected_date", "actual_date", "push_date", "expected_push_date", "notes", "notes_jp", "assignee", "updated_at"):
                if old and old.get(metric) != stage.get(metric):
                    changes.append({"task": task_name, "stage": stage["name"], "field": metric, "before": old.get(metric), "after": stage.get(metric)})
            has_work = b is not None and (b > 0 or (stage.get("est") or 0) > 0 or (stage.get("spent") or 0) > 0)
            if remain_is_effort and stage.get("remain_kind") != "budget" and has_work and b < 100 and stage.get("remain") == 0:
                data["issues"].append(issue("remain_zero", "Công đoạn chưa hoàn tất nhưng công sức còn lại bằng 0h", stage["source"], {"percent": b, "remain": 0}, t["key"]))
            if remain_is_effort and stage.get("remain_kind") != "budget" and stage.get("remain") is not None and stage["remain"] < 0:
                data["issues"].append(issue("remain_negative", "Công sức còn lại mang giá trị âm; PM cần xác minh ý nghĩa cột Remain", stage["source"], {"percent": b, "remain": stage["remain"]}, t["key"]))
        for stage in (before or {}).get("stages", []):
            if stage["key"] not in {s["key"] for s in t["stages"]}:
                changes.append({"stage": stage["name"], "field": "stage", "before": stage, "after": None})
        for field in ("aliases", "title", "group", "status", "assignee", "percent", "est", "spent", "remain", "expected_date", "actual_date", "push_date", "expected_push_date", "notes", "notes_jp", "updated_at"):
            if before and before.get(field) != t.get(field):
                changes.append({"field": field, "before": before.get(field), "after": t.get(field)})
        t["previous_percent"] = (before or {}).get("percent")
        t["delta"] = round(t["percent"] - before["percent"], 6) if before and before.get("percent") is not None and t.get("percent") is not None else None
        t["changes"] = changes
        t["is_new"] = before is None
        t["newly_done"] = status_kind(t.get("status")) == "done" and before is not None and status_kind(before.get("status")) != "done"
        t["update_state"] = "Có cập nhật" if changes else "Chưa thấy thay đổi" if before else "Chưa có bản so sánh"
        # Only a mapped source timestamp is evidence of an old update.
        t["update_checks"] = []
        for source in [t, *t["stages"]]:
            updated = source.get("updated_at")
            if updated and updated[:10] < report_date and status_kind(t.get("status")) != "done":
                t["update_checks"].append({"stage": source.get("name"), "assignee": source.get("assignee") or t.get("assignee"), "updated_at": updated, "reason": "Dấu cập nhật trong nguồn trước ngày báo cáo; PM cần xác nhận"})
        kind = status_kind(t.get("status"))
        if kind == "pending" and not (t.get("notes") or t.get("notes_jp") or "").strip():
            data["issues"].append(issue("pending_reason", "Pending thiếu lý do trong nguồn; PM bổ sung tình hình trước khi chốt", t["key"], {"status": t["status"], "notes": t.get("notes")}, t["key"]))
        incomplete = [s for s, _, _ in pairs if s.get("required") and s.get("percent") != 100]
        if kind == "done" and incomplete:
            data["issues"].append(issue("done_incomplete", "Done nhưng công đoạn bắt buộc đang áp dụng còn dở hoặc thiếu %", t["key"], [{"stage": s["name"], "percent": s.get("percent"), "source": s["source"]} for s in incomplete], t["key"]))
        if remain_is_effort and t.get("remain") == 0 and any(s.get("percent") is not None and s["percent"] < 100 for s in t["stages"]):
            data["issues"].append(issue("remain_zero", "Công sức còn lại của ticket bằng 0h nhưng còn công đoạn dở", t["key"], {"remain": 0, "stages": [{"name": s["name"], "percent": s.get("percent")} for s in t["stages"]]}, t["key"]))
    data["missing_tickets"] = [{"key": t["key"], "aliases": t["aliases"], "title": t.get("title")} for t in previous.values() if t["key"] not in {x["key"] for x in data.get("tickets", [])}]
    return data


GROUPS = ["confirm", "active", "pending", "done"]


def report_group(ticket, edit):
    if edit.get("pinned"):
        return "confirm"
    kind = status_kind(ticket.get("status"))
    return kind if kind in {"pending", "done"} else "active"


def report_sort_key(ticket, editorials):
    edit = editorials.get(ticket["key"], {})
    group = report_group(ticket, edit)
    section_rank = int(not ticket.get("newly_done")) if group == "done" else int(status_kind(ticket.get("status")) == "new") if group == "active" else 0
    return GROUPS.index(group), section_rank, edit.get("position", 0)


def presentation(draft):
    groups = {name: [] for name in GROUPS}
    editorials = draft.get("editorials", {})
    for ticket in sorted(draft.get("tickets", []), key=lambda t: report_sort_key(t, editorials)):
        edit = editorials.get(ticket["key"], {})
        group = report_group(ticket, edit)
        # Explicit allowlist: source notes, raw rows, warnings and AI never reach customers.
        safe = {k: deepcopy(ticket.get(k)) for k in ("key", "aliases", "title", "group", "status", "assignee", "percent", "previous_percent", "delta", "est", "spent", "remain", "expected_date", "actual_date", "push_date", "expected_push_date", "newly_done")}
        safe["stages"] = [{k: s.get(k) for k in ("key", "name", "percent", "previous_percent", "delta", "est", "spent", "remain", "remain_kind", "expected_date", "actual_date", "push_date", "expected_push_date")} for s in ticket["stages"]]
        safe["editorial"] = {k: v for k, v in edit.items() if k not in {"internal_note", "approved"}} if edit.get("approved") else {}
        groups[group].append(safe)
    return {"report_date": draft["report_date"], "baseline_date": draft.get("baseline_date"), "source": draft.get("source"), "groups": groups}
