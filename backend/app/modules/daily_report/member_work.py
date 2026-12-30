"""Customer-safe assignments and update signals from the selected report baseline."""
import re
import unicodedata


def current_assignee(value):
    return re.split(r"=>|->|→", str(value or ""))[-1].strip() or None


def assignees(value):
    names = {}
    for assignment in re.split(r"[,;\n\r、]+", str(value or "")):
        for part in (current_assignee(assignment) or "").split("+"):
            name = " ".join(unicodedata.normalize("NFC", part).split())
            if name:
                names.setdefault(name.casefold(), name)
    return list(names.values()) or [None]


def assignment_status(metrics):
    known, missing, changed = False, False, False
    for metric in metrics:
        for field in ("percent", "spent"):
            before, after = metric["previous_" + field], metric[field]
            if before is None and after is None:
                continue
            if before is None or after is None:
                missing = True
            else:
                known = True
                changed = changed or before != after
    return "in_progress" if changed else "pending" if known and not missing else "uncompared"


def member_work(snapshot, baseline):
    previous = {ticket["key"]: ticket for ticket in (baseline or {}).get("tickets", [])}
    items, member_names = [], {}
    for ticket in snapshot.get("tickets", []):
        old_ticket = previous.get(ticket["key"])
        old_tasks = {task["key"]: task for task in (old_ticket or {}).get("tasks", [])}
        # When child tasks exist, never count the ticket rollup as another task.
        tasks = ticket.get("tasks") or [ticket]
        test_tasks = [task for task in tasks if task.get("source_kind") == "est_test"]
        if test_tasks and len(test_tasks) == len(tasks):
            tasks = [ticket, *tasks]  # Preserve the developer's parent-only work.
        for task in tasks:
            is_ticket = task is ticket
            old_task = old_ticket if is_ticket else old_tasks.get(task["key"])
            old_stages = {stage["key"]: stage for stage in (old_task or {}).get("stages", [])}
            groups = {}
            stages = list(task.get("stages", []))
            if is_ticket and test_tasks:
                stages = [stage for stage in stages if not stage["key"].startswith("Est_Test:")]
            if is_ticket and any(task.get(field) is not None for field in ("percent", "spent")):
                stages.append({**task, "key": "__total", "name": "Tiến độ chung", "assignee": None})
            if not stages:
                stages = [{"key": "__task", "name": ""}]
            for stage in stages:
                owner = stage.get("assignee") or task.get("assignee") or ticket.get("assignee")
                source = "stage" if stage.get("assignee") else "task" if not is_ticket and task.get("assignee") else "ticket" if ticket.get("assignee") else "unassigned"
                if stage.get("assignment_unassigned"):
                    owner, source = None, "unassigned"
                old = old_task if stage["key"] == "__total" else old_stages.get(stage["key"])
                for name in assignees(owner):
                    member_key = name.casefold() if name else ""
                    if name:
                        member_names.setdefault(member_key, name)
                    item = groups.setdefault(member_key, {
                        "key": f"{ticket['key']}:{task['key']}:{member_key}", "assignee": member_names.get(member_key),
                        "assignment_source": source, "kind": "ticket" if is_ticket else "task",
                        "ticket_key": ticket["key"], "aliases": list(ticket.get("aliases", [])), "ticket_title": ticket.get("title"),
                        "ticket_status": ticket.get("status"),
                        "task_key": None if is_ticket else task["key"],
                        "task_name": (ticket.get("title") if is_ticket else task.get("name")) or "",
                        "task_story": None if is_ticket else task.get("story"), "phases": [], "metrics": [],
                    })
                    if stage["name"] and stage["name"] not in item["phases"]:
                        item["phases"].append(stage["name"])
                    metric = {"key": stage["key"], "name": stage["name"],
                              "percent": stage.get("percent"), "previous_percent": (old or {}).get("percent"),
                              "spent": stage.get("spent"), "previous_spent": (old or {}).get("spent")}
                    if not any(metric[field] is not None for field in ("percent", "previous_percent", "spent", "previous_spent")):
                        continue
                    for field in ("percent", "spent"):
                        before, after = metric["previous_" + field], metric[field]
                        metric[field + "_changed"] = before is not None and after is not None and before != after
                    a, b = metric["previous_spent"], metric["spent"]
                    metric["spent_delta"] = round(b - a, 6) if a is not None and b is not None else None
                    item["metrics"].append(metric)
            for item in groups.values():
                item["status"] = assignment_status(item["metrics"])
                items.append(item)
    return items


def public_member_work(items):
    item_fields = ("key", "assignee", "assignment_source", "kind", "ticket_key", "aliases", "ticket_title", "ticket_status",
                   "task_key", "task_name", "task_story", "phases", "status")
    metric_fields = ("key", "name", "percent", "previous_percent", "percent_changed", "spent", "previous_spent", "spent_changed", "spent_delta")
    return [{**{field: item.get(field) for field in item_fields},
             "metrics": [{field: metric.get(field) for field in metric_fields} for metric in item.get("metrics", [])]}
            for item in items]
