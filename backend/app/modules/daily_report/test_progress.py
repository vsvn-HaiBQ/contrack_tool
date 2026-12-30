"""Attach Est_Test work to existing ticket identities; never create test tickets."""
from collections import defaultdict
from .estimate import EstimateCells
from .member_work import current_assignee
from .schemas import METRICS


PHASES = {
    "Study & Est": {"est": "D", "spent": "I", "remain": "L"},
    "Checklist": {"est": "E", "percent": "G", "spent": "J", "remain": "M"},
    "Run test": {"est": "F", "percent": "H", "spent": "K", "remain": "N"},
}


def matches_test_layout(sheet):
    expected = {"B1": "User Story", "D1": "Estimation", "G1": "Progress", "I1": "Spent", "L1": "Remaining",
                "E2": "Checklist", "F2": "Execute", "G2": "% Checklist", "H2": "% Execute",
                "O1": "Assignee CL", "P1": "Assignee Excute"}
    return all(" ".join(str(sheet[cell].value or "").split()).casefold() == value.casefold() for cell, value in expected.items())


def read_test_progress(sheet, cached, identifiers, issue):
    rows, errors = [], []
    cells = EstimateCells(sheet, cached, errors, issue)
    for row in range(4, sheet.max_row + 1):
        cells.begin(row)
        jp = cells.get("B")
        if not jp:
            continue  # Category headings, totals and formula-only template rows.
        source = f"{sheet.title}!{row}"
        try:
            ids = identifiers(jp, "JP")
        except ValueError as exc:
            errors.append(issue("identifier", str(exc), source, dict(cells.raw)))
            continue
        title = cells.get("C")
        owners = {"Checklist": current_assignee(cells.get("O")), "Run test": current_assignee(cells.get("P"))}
        phases = []
        for name, mapping in PHASES.items():
            values = {metric: cells.get(col, "percent" if metric == "percent" else "remain" if metric == "remain" else "number") for metric, col in mapping.items()}
            # Remaining=0 is prefilled throughout this template, including unused work.
            if not any(values.get(metric) is not None for metric in ("est", "percent", "spent")):
                continue
            owner = owners.get(name)
            phases.append({**{key: None for key in METRICS}, **values, "name": name, "source": source,
                           "assignee": owner, "assignment_unassigned": owner is None,
                           "remain_kind": "budget" if name == "Study & Est" else "effort"})
        rows.append({"ids": ids, "title": title, "source": source, "raw": dict(cells.raw), "stages": phases})
    return rows, errors


def attach_test_progress(tickets, rows, config, issue):
    by_alias = {alias: ticket for ticket in tickets for alias in ticket["aliases"]}
    matches, errors = defaultdict(list), []
    for row in rows:
        found = {by_alias[alias]["key"] for alias in row["ids"] if alias in by_alias}
        if len(found) != 1 or any(alias not in by_alias for alias in row["ids"]):
            errors.append(issue("test_ticket_link", "Est_Test chưa khớp duy nhất một ticket từ Estimate/Defects; không tạo ticket test riêng", row["source"], {"ids": row["ids"], "cells": row["raw"]}))
            continue
        matches[next(iter(found))].append(row)
    for ticket in tickets:
        linked = matches.get(ticket["key"], [])
        if len(linked) > 1:
            errors.append(issue("test_duplicate", "Nhiều dòng Est_Test cùng tham chiếu một ticket; cần xác minh trước khi lấy tiến độ test", ", ".join(row["source"] for row in linked), [row["ids"] for row in linked], ticket["key"]))
            continue
        if not linked:
            continue
        row = linked[0]
        phases = [{**stage, "required": stage["name"] in config.required_stages and stage["name"] != "Study & Est"} for stage in row["stages"]]
        progress = [stage for stage in phases if stage["name"] in {"Checklist", "Run test"}]
        # A matched Est_Test row owns test progress, including missing values.
        # Retain original Estimate cells in rows without summing its Test budget.
        ticket["stages"] = [stage for stage in ticket["stages"] if stage["name"] not in {"Test", "Checklist", "Run test"}]
        ticket["stages"].extend({**stage, "key": f"Est_Test:{stage['name']}"} for stage in progress)
        entry = {"ids": row["ids"], "fields": {}, "stages": {}, "source": row["source"], "raw": row["raw"]}
        if phases:
            task_key = f"est-test:{ticket['key']}"
            task = {"key": task_key, "name": "Est_Test", "story": ticket.get("title"), "source": row["source"], "source_kind": "est_test",
                    "assignee": None, "notes": None, "notes_jp": None,
                    "stages": [{**stage, "key": f"{task_key}:{stage['name']}"} for stage in phases]}
            ticket["tasks"].append(task)
            entry["task"] = task
        ticket["rows"].append(entry)
    return errors
