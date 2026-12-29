"""The supplied Estimate layout: ticket rollups followed by story/task rows.

Read cached Excel results only. Parent totals and their child rows are separate;
neither progress nor missing test/fixbug completion is reconstructed.
"""
from datetime import date, datetime
import math
import re
from uuid import NAMESPACE_URL, uuid5

from openpyxl.utils.cell import column_index_from_string
from .schemas import METRICS


def matches_layout(sheet):
    expected = {"A1": "Redmine", "D1": "User Story", "E1": "Task", "F1": "Estimation",
                "J1": "Progress", "L1": "Spent", "O1": "Remaining", "A3": "VN", "B3": "JP",
                "G2": "Dev", "J2": "% Dev", "K2": "%Test"}
    return all(str(sheet[cell].value or "").strip().casefold() == value.casefold() for cell, value in expected.items())


class EstimateCells:
    def __init__(self, sheet, cached, errors, issue):
        self.sheet, self.cached, self.errors, self.issue = sheet, cached, errors, issue
        self.merged = {}
        for region in sheet.merged_cells.ranges:
            if region.min_col == region.max_col:
                for row in range(region.min_row, region.max_row + 1):
                    self.merged[(row, region.min_col)] = (region.min_row, region.min_col)

    def begin(self, row):
        self.row, self.raw = row, {}

    def get(self, col, kind="text"):
        number = column_index_from_string(col)
        row, number = self.merged.get((self.row, number), (self.row, number))
        formula = self.sheet.cell(row, number)
        cached = self.cached.cell(row, number)
        value = cached.value
        encoded = value.isoformat() if isinstance(value, (datetime, date)) else value
        expression = getattr(formula.value, "text", formula.value) if formula.data_type == "f" else None
        self.raw[col] = {"value": encoded, "formula": expression, "format": formula.number_format, "cell": formula.coordinate}
        source = f"{self.sheet.title}!{formula.coordinate}"
        # t="str" with an empty cached result is Excel's legitimate formula result "".
        if formula.data_type == "f" and value is None and cached.data_type != "str":
            self.errors.append(self.issue("formula_cache", "Công thức chưa có kết quả đã lưu; mở và lưu lại bằng Excel", source, expression))
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        try:
            if cached.data_type == "e":
                raise ValueError("Excel error")
            if kind in {"number", "percent", "remain"}:
                if isinstance(value, str) and value.strip().lower() in {"n/a", "na", "-"}:
                    return None
                explicit_percent = isinstance(value, str) and value.strip().endswith("%")
                result = float(str(value).strip().removesuffix("%"))
                if kind == "percent" and not explicit_percent:
                    fmt = re.sub(r'"[^\"]*"|\\.|\[[^\]]*\]', "", formula.number_format)
                    if "%" in fmt:
                        result *= 100
                if not math.isfinite(result) or (kind != "remain" and result < 0) or (kind == "percent" and result > 100):
                    raise ValueError("Invalid number")
                return round(result, 6)
            if kind == "date":
                return value.isoformat() if isinstance(value, (date, datetime)) else datetime.fromisoformat(str(value).replace("Z", "+00:00")).isoformat()
            return str(value).strip()
        except (ValueError, TypeError, OverflowError):
            self.errors.append(self.issue("cell_value", "Không đọc được giá trị; cần kiểm tra giá trị và định dạng ô", source, encoded))
            return None


PHASES = {
    "Study & Est": {"est": "F", "spent": "L", "remain": "O"},
    "Dev": {"est": "G", "percent": "J", "spent": "M", "remain": "P"},
    "Fixbug": {"est": "H", "spent": "N", "remain": "Q"},
    "Test": {"est": "I", "percent": "K", "remain": "R"},
}


def read_estimate(sheet, cached, config, identifiers, issue):
    rows, errors = [], []
    cells = EstimateCells(sheet, cached, errors, issue)
    parent = None
    boundaries = {region.min_row for region in sheet.merged_cells.ranges if region.min_col == 3 and region.max_col >= 5}
    for row in range(4, sheet.max_row + 1):
        cells.begin(row)
        vn, jp = cells.get("A"), cells.get("B")
        has_ids = bool(vn or jp)
        story, task = cells.get("D"), cells.get("E")
        if not has_ids and row in boundaries:
            parent = None  # Empty template ticket blocks must not inherit the last ticket.
        if not has_ids and not story and not task:
            # Ignore formatted empty template rows, including default 0% / subtotal formulas.
            continue
        if has_ids:
            try:
                ids = sorted(set(identifiers(vn, "VN") + identifiers(jp, "JP")))
            except ValueError as exc:
                errors.append(issue("identifier", str(exc), f"{sheet.title}!{row}", dict(cells.raw)))
                parent = None
                continue
            parent = {"ids": ids}
            fields = {"vn": vn, "jp": jp, "title": cells.get("C"), "assignee": cells.get("S"), "status": cells.get("T"),
                      "push_date": cells.get("U", "date"), "expected_push_date": cells.get("V", "date"),
                      "notes": cells.get("W"), "notes_jp": cells.get("Y")}
        elif parent:
            fields = {"notes": cells.get("W"), "notes_jp": cells.get("Y")}
        else:
            errors.append(issue("identifier_missing", "Dòng có dữ liệu nhưng thiếu mã ticket; chưa đưa vào báo cáo", f"{sheet.title}!{row}", dict(cells.raw)))
            continue
        phases = {}
        for name, mapping in PHASES.items():
            metrics = {metric: cells.get(col, "percent" if metric == "percent" else "remain" if metric == "remain" else "number") for metric, col in mapping.items()}
            if not any(value is not None for value in metrics.values()):
                continue
            metrics["remain_kind"] = "budget" if name in {"Study & Est", "Fixbug"} else "effort"
            # The workbook has no completion column for Study/Fixbug; their remaining
            # budget is not evidence that a Done ticket still has unfinished work.
            metrics["required"] = name in config.required_stages and "percent" in mapping
            phases[name] = metrics
        task_assignee = cells.get("S") if not has_ids else None
        entry = {"ids": parent["ids"], "fields": fields, "stages": phases if has_ids else {},
                 "source": f"{sheet.title}!{row}", "raw": dict(cells.raw)}
        if not has_ids:
            name = task or story
            task_key = str(uuid5(NAMESPACE_URL, f"estimate-task:{story or ''}|{name}"))
            entry["task"] = {"key": task_key, "name": name, "story": story, "source": entry["source"],
                             "assignee": task_assignee,
                             "notes": fields.get("notes"), "notes_jp": fields.get("notes_jp"),
                             "stages": [{"key": f"{task_key}:{phase}", "name": phase, "source": entry["source"], **{key: None for key in METRICS}, **metrics} for phase, metrics in phases.items()]}
        rows.append(entry)
    return rows, errors
