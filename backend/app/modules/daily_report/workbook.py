"""Read source cells without guessing missing values or aggregating ambiguous work."""
from __future__ import annotations

from datetime import date, datetime
from io import BytesIO
import math
import re
import unicodedata
from uuid import NAMESPACE_URL, uuid5
from zipfile import BadZipFile, ZipFile

from openpyxl import load_workbook
from openpyxl.utils.cell import column_index_from_string
from openpyxl.utils.exceptions import InvalidFileException
from xml.etree.ElementTree import ParseError

from .schemas import METRICS, SourceConfig, STAGES
from .estimate import matches_layout, read_estimate
from .test_progress import attach_test_progress, matches_test_layout, read_test_progress

MAX_BYTES = 20 * 1024 * 1024


def raw_value(value):
    return value.isoformat() if isinstance(value, (date, datetime)) else value


def identifiers(value, side):
    if value is None:
        return []
    text = str(int(value)) if isinstance(value, (int, float)) and float(value).is_integer() else str(value)
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"(VSJP|VSVN|JP|VN)\s*[-:#]?\s*#?\s*(\d+)", r"\1:\2", text, flags=re.I)
    text = re.sub(r"#\s+(\d+)", r"#\1", text)
    # Require the entire cell to consist of identifiers and known delimiters.
    parts = re.split(r"[,;/\n、]+|\s+(?=(?:VSJP|VSVN|JP|VN|#|\d))", text, flags=re.I)
    result = []
    for part in parts:
        if not part.strip():
            continue
        match = re.fullmatch(r"\s*(?:(VSJP|VSVN|JP|VN)\s*[-:#]?\s*)?#?\s*(\d+)\s*", part, re.I)
        if not match:
            raise ValueError(f"Mã ticket không hợp lệ: {text}")
        prefix = match[1].upper().replace("VS", "") if match[1] else side
        result.append(f"{prefix}:{int(match[2])}")
    return sorted(set(result))


def issue(code, reason, source, raw=None, ticket_key=None):
    identity = f"{code}:{source}:{ticket_key or ''}"
    return {"id": str(uuid5(NAMESPACE_URL, identity)), "code": code, "reason": reason,
            "source": source, "raw": raw, "ticket_key": ticket_key}


def read_workbook(content: bytes, config: SourceConfig, aliases: dict[str, str]):
    if len(content) > MAX_BYTES:
        raise ValueError("Workbook vượt quá 20 MB")
    try:
        with ZipFile(BytesIO(content)) as archive:
            if sum(info.file_size for info in archive.infolist()) > 100 * 1024 * 1024:
                raise ValueError("Workbook giải nén vượt quá 100 MB")
        wb = load_workbook(BytesIO(content), data_only=False, keep_links=False)
        cached = load_workbook(BytesIO(content), data_only=True, keep_links=False)
    except (BadZipFile, KeyError, OSError, InvalidFileException, ParseError) as exc:
        raise ValueError("Không đọc được workbook .xlsx/.xlsm") from exc
    rows, errors, source_sheets, layouts, test_rows = [], [], [], [], []
    try:
        mappings = [mapping for mapping in config.sheets if mapping.sheet.strip().casefold() != "est_test" and
                    (config.include_defects or mapping.sheet.strip().casefold() not in {"defect", "defects"})]
        automatic_defects = set()
        if config.include_defects:
            configured = {mapping.sheet.strip().casefold() for mapping in mappings}
            for name in wb.sheetnames:
                if name.strip().casefold() in {"defect", "defects"} and name.strip().casefold() not in configured:
                    mappings.append(config.sheets[0].model_copy(update={"sheet": name}))
                    automatic_defects.add(name)
                    configured.add(name.strip().casefold())
        for mapping in mappings:
            matches = [name for name in wb.sheetnames if name.strip().casefold() == mapping.sheet.strip().casefold()]
            if not matches:
                raise ValueError(f"Không tìm thấy sheet: {mapping.sheet}")
            if len(matches) != 1:
                raise ValueError(f"Nhiều sheet cùng tên sau khi chuẩn hóa: {mapping.sheet}")
            sheet_name = matches[0]
            source_sheets.append(sheet_name)
            ws, values = wb[sheet_name], cached[sheet_name]
            if ws.max_row > 20000 or ws.max_column > 500:
                raise ValueError("Sheet vượt giới hạn 20.000 dòng / 500 cột")
            if (config.layout != "mapped" or sheet_name in automatic_defects) and matches_layout(ws):
                parsed_rows, parsed_errors = read_estimate(ws, values, config, identifiers, issue)
                rows.extend(parsed_rows)
                errors.extend(parsed_errors)
                layouts.append("estimate")
                continue
            if sheet_name in automatic_defects:
                raise ValueError(f"Sheet {sheet_name} không khớp mẫu Estimate/Defects; cần cấu hình ánh xạ riêng")
            if config.layout == "estimate":
                raise ValueError("Sheet Estimate không khớp mẫu Redmine / User Story / Task / Estimation / Progress")
            layouts.append("mapped")
            mapped = [*mapping.columns.values(), *(v for m in mapping.stages.values() for v in m.values())]
            for col in mapped:
                if column_index_from_string(col.upper()) > ws.max_column:
                    raise ValueError(f"Cột {sheet_name}!{col} nằm ngoài dữ liệu")
            merged = {}
            for region in ws.merged_cells.ranges:
                if region.min_col == region.max_col:
                    for r in range(region.min_row, region.max_row + 1):
                        merged[(r, region.min_col)] = (region.min_row, region.min_col)
            for row_num in range(mapping.header_row + 1, ws.max_row + 1):
                source = f"{sheet_name}!{row_num}"
                original = {}

                def cell(col):
                    col_num = column_index_from_string(col.upper())
                    r, c = merged.get((row_num, col_num), (row_num, col_num))
                    original_cell = ws.cell(r, c)
                    value_cell = values.cell(r, c)
                    original[col.upper()] = {"value": raw_value(value_cell.value), "formula": original_cell.value if original_cell.data_type == "f" else None, "format": original_cell.number_format}
                    if original_cell.data_type == "f" and value_cell.value is None and value_cell.data_type != "str":
                        errors.append(issue("formula_cache", "Công thức chưa có kết quả đã lưu; mở và lưu lại bằng Excel", f"{sheet_name}!{col}{row_num}", original_cell.value))
                    return value_cell

                def read(field, col):
                    c = cell(col)
                    v = c.value
                    if v is None or (isinstance(v, str) and not v.strip()):
                        return None
                    try:
                        if c.data_type == "e":
                            raise ValueError("Lỗi ô Excel")
                        if field in {"percent", "est", "spent", "remain"}:
                            if isinstance(v, str) and v.strip().lower() in {"n/a", "na", "-", "không áp dụng"}:
                                return None
                            explicit = isinstance(v, str) and v.strip().endswith("%")
                            number = float(str(v).strip().removesuffix("%"))
                            number_format = re.sub(r'"[^\"]*"|\\.|\[[^\]]*\]', "", c.number_format)
                            if field == "percent" and not explicit and ("%" in number_format or config.percent_scale == "fraction"):
                                number *= 100
                            if not math.isfinite(number) or (field != "remain" and number < 0) or (field == "percent" and number > 100):
                                raise ValueError("Số ngoài phạm vi")
                            return round(number, 6)
                        if field.endswith("_date") or field == "updated_at":
                            if isinstance(v, (datetime, date)):
                                return v.isoformat()
                            # Avoid locale guesses such as 01/02. ISO strings are unambiguous.
                            return datetime.fromisoformat(str(v).replace("Z", "+00:00")).isoformat()
                        return str(v).strip()
                    except (ValueError, TypeError, OverflowError):
                        errors.append(issue("cell_value", f"Không đọc được {field}; cần kiểm tra giá trị và định dạng ô", f"{sheet_name}!{col}{row_num}", raw_value(v)))
                        return None

                fields = {key: read(key, col) for key, col in mapping.columns.items()}
                stage_values = {stage: {key: read(key, col) for key, col in columns.items()} for stage, columns in mapping.stages.items()}
                if not any(v is not None for v in fields.values()) and not any(v is not None for m in stage_values.values() for v in m.values()):
                    continue
                try:
                    ids = sorted(set(identifiers(fields.get("jp"), "JP") + identifiers(fields.get("vn"), "VN")))
                except ValueError as exc:
                    errors.append(issue("identifier", str(exc), source, original))
                    continue
                if not ids:
                    errors.append(issue("identifier_missing", "Dòng có dữ liệu nhưng thiếu mã ticket; chưa đưa vào báo cáo", source, original))
                    continue
                if fields.get("stage"):
                    name = config.stage_names.get(fields["stage"], fields["stage"])
                    if name not in STAGES:
                        errors.append(issue("stage_name", "Công đoạn chưa được ánh xạ", source, fields["stage"]))
                    else:
                        stage_values[name] = {key: fields.get(key) for key in METRICS}
                rows.append({"ids": ids, "fields": fields, "stages": stage_values, "source": source, "raw": original})
        if config.include_test:
            names = [name for name in wb.sheetnames if name.strip().casefold() == "est_test"]
            if len(names) > 1:
                raise ValueError("Nhiều sheet cùng tên sau khi chuẩn hóa: Est_Test")
            if names:
                sheet = wb[names[0]]
                if sheet.max_row > 20000 or sheet.max_column > 500:
                    raise ValueError("Sheet vượt giới hạn 20.000 dòng / 500 cột")
                if not matches_test_layout(sheet):
                    raise ValueError("Sheet Est_Test không khớp mẫu Checklist / Execute / Spent")
                test_rows, test_errors = read_test_progress(sheet, cached[names[0]], identifiers, issue)
                errors.extend(test_errors)
                source_sheets.append(names[0])
                layouts.append("est_test")
    finally:
        wb.close()
        cached.close()
    if not rows:
        raise ValueError("Không tìm thấy ticket hợp lệ. Kiểm tra sheet, dòng tiêu đề và cột mã ticket")

    # Connected rows represent a work item that may link multiple JP and VN codes.
    parent = {}

    def root(alias):
        parent.setdefault(alias, alias)
        if parent[alias] != alias:
            parent[alias] = root(parent[alias])
        return parent[alias]

    for row in rows:
        for alias in row["ids"]:
            parent[root(alias)] = root(row["ids"][0])
    groups = {}
    for row in rows:
        groups.setdefault(root(row["ids"][0]), []).append(row)
    tickets, new_aliases = [], {}
    for group in groups.values():
        ids = sorted({a for row in group for a in row["ids"]})
        existing = {aliases[a] for a in ids if a in aliases}
        ambiguous = len(existing) > 1
        key = next(iter(existing)) if len(existing) == 1 else str(uuid5(NAMESPACE_URL, "daily-ticket:" + "|".join(ids)))
        if ambiguous:
            errors.append(issue("ambiguous_identity", "Các mã đang thuộc nhiều ticket đã lưu. PM cần xác minh liên kết trước khi chốt", ", ".join(r["source"] for r in group), {"aliases": ids, "existing_keys": sorted(existing)}, key))
        else:
            new_aliases.update({a: key for a in ids})
        ticket = {"key": key, "aliases": ids, "stages": [], "tasks": [], "rows": group}
        # Preserve conflicts instead of silently picking whichever row was last.
        for field in ("title", "group", "assignee", "status", "percent", "est", "spent", "remain", "expected_date", "actual_date", "push_date", "expected_push_date", "updated_at", "notes", "notes_jp"):
            candidates = [row for row in group if not row["fields"].get("stage")] if field in METRICS - {"assignee", "notes", "notes_jp"} else group
            distinct = list(dict.fromkeys(row["fields"].get(field) for row in candidates if row["fields"].get(field) is not None))
            ticket[field] = distinct[0] if distinct else None
            if len(distinct) > 1:
                if field in {"notes", "notes_jp", "assignee"}:
                    ticket[field] = "\n".join(str(x) for x in distinct)
                elif field not in METRICS or not any(row["fields"].get("stage") for row in group):
                    errors.append(issue("conflicting_rows", f"Nhiều giá trị {field}; xem các dòng nguồn", key + ":" + field, distinct, key))
        stage_keys = set()
        task_keys = set()
        for row in group:
            if row.get("task"):
                task = row["task"]
                if task["key"] in task_keys:
                    errors.append(issue("ambiguous_task", "Nhiều công việc có cùng tên và User Story; PM cần xác minh để so sánh ổn định", row["source"], task["name"], key))
                    task["key"] += ":" + row["source"]
                task_keys.add(task["key"])
                ticket["tasks"].append(task)
            for name, metrics in row["stages"].items():
                # Blank or explicit N/A stages do not apply to the ticket.
                if not any(v is not None for v in metrics.values()):
                    continue
                stage_key = f"{name}:{row['fields'].get('task_id') or ''}"
                if stage_key in stage_keys:
                    errors.append(issue("ambiguous_stage", "Nhiều dòng cùng công đoạn/người. Ánh xạ task_id để so sánh ổn định", row["source"], {"stage": name, "values": metrics}, key))
                    stage_key += ":" + row["source"]
                stage_keys.add(stage_key)
                ticket["stages"].append({"key": stage_key, "name": name, "required": name in config.required_stages,
                                         "source": row["source"], **{k: None for k in METRICS}, **metrics,
                                         "assignee": metrics.get("assignee") or row["fields"].get("assignee")})
        tickets.append(ticket)
    errors.extend(attach_test_progress(tickets, test_rows, config, issue))
    locations = {row["source"]: ticket["key"] for ticket in tickets for row in ticket["rows"]}
    for warning in errors:
        if warning.get("ticket_key") or "!" not in warning["source"]:
            continue
        sheet, cell = warning["source"].rsplit("!", 1)
        match = re.fullmatch(r"[A-Za-z]*(\d+)", cell)
        if match:
            warning["ticket_key"] = locations.get(f"{sheet}!{int(match[1])}")
    return {"tickets": tickets, "issues": errors, "source_sheets": source_sheets, "layouts": layouts}, new_aliases
