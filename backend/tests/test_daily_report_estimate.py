"""Regression tests for the supplied three-header Estimate layout.

The committed fixture uses invented labels/IDs. The user's temporary workbook is
read only when DAILY_REPORT_TEST_WORKBOOK is explicitly supplied; it is not copied.
"""
from copy import deepcopy
from io import BytesIO
import os
from pathlib import Path
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED

from fastapi.testclient import TestClient
from openpyxl import Workbook

from daily_report_harness import WebHarness
from app.modules.daily_report.comparison import compare, presentation
from app.modules.daily_report.schemas import SourceConfig, default_config
from app.modules.daily_report.workbook import read_workbook


def estimate_bytes(*, reverse=False, empty_boundary=False, invalid_cell=False):
    wb = Workbook()
    ws = wb.active
    ws.title = "estimate"
    for address, value in {"A1": "Redmine", "D1": "User Story", "E1": "Task", "F1": "Estimation", "J1": "Progress",
                           "L1": "Spent", "O1": "Remaining", "S1": "Assignee", "T1": "Status", "U1": "Push code date",
                           "V1": "Push code dự kiến", "W1": "Note", "Y1": "Note (JP)", "G2": "Dev", "H2": "Fixbug",
                           "I2": "Test", "J2": "% Dev", "K2": "%Test", "A3": "VN", "B3": "JP", "G3": 9999}.items():
        ws[address] = value
    for address, value in {"A4": "#120001", "B4": "#8001, #8002", "C4": "Fixture report", "F4": 4, "G4": 40,
                           "H4": 8, "I4": 16, "J4": .68, "L4": 6, "M4": 14, "N4": 10, "O4": -2, "P4": 12.8, "Q4": -2,
                           "S4": "Fixture PM", "T4": "Pending", "V4": "2027-01-06", "W4": "Waiting for a decision",
                           "Y4": "判断待ち", "D5": "Fixture story", "B8": "#8003", "C8": "Fixture testing", "G8": 10,
                           "J8": 1, "M8": 10, "P8": 0, "T8": "Testing", "O8": '=IF(F8<>"",F8-L8,"")'}.items():
        ws[address] = value
    tasks = ["Fixture task A", "Fixture task B"]
    if reverse:
        tasks.reverse()
    for row, name in zip([5, 6], tasks):
        for col, value in {"E": name, "G": 20, "J": .68, "M": 7, "P": 6.4}.items():
            ws[f"{col}{row}"] = value
    ws.merge_cells("D5:D6")
    if invalid_cell:
        ws["O6"] = "AI"
    if empty_boundary:
        ws.merge_cells("C12:E12")
        ws["T12"] = "Open"
        ws["E13"] = "Unowned task"
    for row in range(4, 14):
        ws[f"J{row}"].number_format = "0%"
    stream = BytesIO()
    wb.save(stream)
    # Preserve the explicit cached empty-string form seen in the real workbook.
    source = ZipFile(BytesIO(stream.getvalue()))
    out = BytesIO()
    with ZipFile(out, "w", ZIP_DEFLATED) as target:
        for item in source.infolist():
            content = source.read(item.filename)
            if item.filename == "xl/worksheets/sheet1.xml":
                xml = ET.fromstring(content)
                ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
                xml.find('.//s:c[@r="O8"]', ns).set("t", "str")
                content = ET.tostring(xml, encoding="utf-8")
            target.writestr(item, content)
    return out.getvalue()


class EstimateLayoutTests(unittest.TestCase):
    def read(self, content=None, config=None):
        data, _ = read_workbook(content or estimate_bytes(), config or SourceConfig.model_validate(default_config()), {})
        return compare(data, None, "2026-12-24")

    def test_spent_and_child_changes_match_stable_keys_without_summing_rollups(self):
        previous = self.read()
        current = self.read(estimate_bytes(reverse=True))
        ticket = current["tickets"][0]
        parent = next(stage for stage in ticket["stages"] if stage["name"] == "Dev")
        parent.update(spent=22, percent=76.4)
        task = next(task for task in ticket["tasks"] if task["name"] == "Fixture task A")
        stage = next(stage for stage in task["stages"] if stage["name"] == "Dev")
        stage.update(spent=10.25, percent=79.4)
        compared = compare(current, previous, "2026-12-25")
        result = compared["tickets"][0]
        parent = next(stage for stage in result["stages"] if stage["name"] == "Dev")
        self.assertEqual((parent["previous_spent"], parent["spent"], parent["spent_delta"]), (14, 22, 8))
        self.assertIsNone(result["spent"])  # No invented ticket total from parent/child rows.
        self.assertEqual(len(result["task_changes"]), 1)
        change = result["task_changes"][0]
        self.assertEqual((change["task_key"], change["task_name"], change["stage"]), (task["key"], "Fixture task A", "Dev"))
        self.assertEqual((change["previous_percent"], change["percent"]), (68, 79.4))
        self.assertEqual((change["previous_spent"], change["spent"], change["spent_delta"]), (7, 10.25, 3.25))
        self.assertTrue(change["percent_changed"])
        self.assertTrue(change["spent_changed"])
        self.assertEqual(next(stage for stage in previous["tickets"][0]["stages"] if stage["name"] == "Dev")["spent"], 14)
        self.assertEqual(compare(previous, previous, "2026-12-25")["tickets"][0]["task_changes"], [])

    def test_spent_missing_zero_decrease_and_spent_only_task_change(self):
        for before, after, expected in [(None, 0, None), (0, None, None), (0, 2.5, 2.5), (7, 5, -2)]:
            with self.subTest(before=before, after=after):
                previous = self.read()
                current = deepcopy(previous)
                previous["tickets"][0]["tasks"][0]["stages"][0]["spent"] = before
                current["tickets"][0]["tasks"][0]["stages"][0]["spent"] = after
                result = compare(current, previous, "2026-12-25")["tickets"][0]
                change = result["task_changes"][0]
                self.assertEqual((change["previous_spent"], change["spent"], change["spent_delta"]), (before, after, expected))
                self.assertFalse(change["percent_changed"])
                self.assertTrue(change["spent_changed"])
        first = self.read()["tickets"][0]
        self.assertIsNone(first["stages"][0]["previous_spent"])
        self.assertEqual(first["task_changes"], [])

    def test_added_missing_task_and_presentation_only_include_safe_change_fields(self):
        previous = self.read()
        current = deepcopy(previous)
        ticket = current["tickets"][0]
        removed = ticket["tasks"].pop()
        added = deepcopy(ticket["tasks"][0])
        added.update(key="new-task", name="Fixture new task", notes="PRIVATE TASK NOTE")
        for stage in added["stages"]:
            stage["key"] = "new-task:" + stage["name"]
            if stage["name"] == "Dev":
                stage.update(percent=0, spent=0)
        ticket["tasks"].append(added)
        result = compare(current, previous, "2026-12-25")
        changes = result["tickets"][0]["task_changes"]
        new = next(change for change in changes if change["task_key"] == "new-task" and change["stage"] == "Dev")
        missing = next(change for change in changes if change["task_key"] == removed["key"] and change["stage"] == "Dev")
        self.assertEqual((new["kind"], new["previous_spent"], new["spent"], new["spent_delta"]), ("added", None, 0, None))
        self.assertEqual((missing["kind"], missing["previous_spent"], missing["spent"], missing["spent_delta"]), ("missing", 7, None, None))
        new.update(notes="PRIVATE CHANGE NOTE", source="PRIVATE SOURCE", rows=["PRIVATE ROW"])
        result.update(report_date="2026-12-25", editorials={})
        shared = presentation(result)
        safe = next(ticket for group in shared["groups"].values() for ticket in group if ticket["key"] == result["tickets"][0]["key"])
        self.assertEqual(len(safe["task_changes"]), len(changes))
        self.assertNotIn("tasks", safe)
        self.assertNotIn("PRIVATE", str(shared))
        self.assertIn("previous_spent", safe["stages"][0])

    def test_parent_totals_child_tasks_case_insensitive_sheet_and_budget(self):
        data = self.read()
        self.assertEqual(data["source_sheets"], ["estimate"])
        self.assertEqual(data["layouts"], ["estimate"])
        self.assertEqual(len(data["tickets"]), 2)
        first = data["tickets"][0]
        self.assertEqual(first["aliases"], ["JP:8001", "JP:8002", "VN:120001"])
        self.assertEqual(len(first["tasks"]), 2)
        dev = next(s for s in first["stages"] if s["name"] == "Dev")
        self.assertEqual((dev["est"], dev["spent"], dev["percent"]), (40, 14, 68))
        self.assertIsNone(first["est"])  # No fabricated ticket grand total.
        fix = next(s for s in first["stages"] if s["name"] == "Fixbug")
        self.assertEqual(fix["remain"], -2)
        self.assertEqual(fix["remain_kind"], "budget")
        self.assertFalse(fix["required"])
        self.assertEqual(first["notes_jp"], "判断待ち")
        self.assertTrue(first["expected_push_date"].startswith("2027-01-06"))
        self.assertIsNone(first["actual_date"])
        self.assertIsNone(first["push_date"])
        self.assertEqual(data["issues"], [])

    def test_missing_test_progress_is_not_renamed_or_invented(self):
        ticket = self.read()["tickets"][0]
        test = next(s for s in ticket["stages"] if s["name"] == "Test")
        self.assertIsNone(test["percent"])
        self.assertIsNone(test["delta"])
        self.assertFalse(any(s["name"] in {"Checklist", "Run test"} for s in ticket["stages"]))

    def test_task_comparison_survives_reordering_and_computes_its_own_delta(self):
        previous = self.read()
        current = self.read(estimate_bytes(reverse=True))
        same = compare(current, previous, "2026-12-25")
        self.assertEqual(same["tickets"][0]["changes"], [])
        task = next(t for t in current["tickets"][0]["tasks"] if t["name"] == "Fixture task A")
        task["stages"][0]["percent"] = 76
        changed = compare(current, previous, "2026-12-25")
        task = next(t for t in changed["tickets"][0]["tasks"] if t["name"] == "Fixture task A")
        self.assertEqual(task["stages"][0]["delta"], 8)
        parent_dev = next(s for s in changed["tickets"][0]["stages"] if s["name"] == "Dev")
        self.assertEqual(parent_dev["delta"], 0)

    def test_empty_template_block_does_not_attach_tasks_to_prior_ticket(self):
        data = self.read(estimate_bytes(empty_boundary=True))
        self.assertEqual(sum(len(t["tasks"]) for t in data["tickets"]), 2)
        self.assertEqual([i["code"] for i in data["issues"]], ["identifier_missing"])

    def test_bad_numeric_cell_retains_its_source_and_value(self):
        data = self.read(estimate_bytes(invalid_cell=True))
        self.assertEqual(len(data["issues"]), 1)
        self.assertEqual((data["issues"][0]["source"], data["issues"][0]["raw"]), ("estimate!O6", "AI"))
        self.assertEqual(data["issues"][0]["code"], "cell_value")

    def test_done_with_unfinished_child_work_needs_verification(self):
        data = self.read()
        data["tickets"][0]["status"] = "Done"
        next(s for s in data["tickets"][0]["stages"] if s["name"] == "Dev")["percent"] = 100
        checked = compare(data, None, "2026-12-24")
        self.assertIn("done_incomplete", [i["code"] for i in checked["issues"]])


class EstimateUploadTests(unittest.TestCase):
    def test_normal_authenticated_upload_selects_layout_without_box(self):
        harness = WebHarness()
        try:
            client = TestClient(harness.app)
            client.post("/api/auth/login", json={"username": "daily-pm", "password": "DailyReport-test-123!"})
            with patch("app.modules.daily_report.service.fetch_box") as box:
                response = client.post("/api/daily-reports/2026-12-24/upload", data={"revision": 0}, files={"file": ("fixture.xlsx", estimate_bytes())})
            self.assertEqual(response.status_code, 200, response.text)
            body = response.json()
            self.assertEqual(body["draft"]["source"]["sheet"], "estimate")
            self.assertEqual(len(body["draft"]["tickets"]), 2)
            self.assertIsNone(body["last_error"])
            box.assert_not_called()
        finally:
            harness.close()


@unittest.skipUnless(os.environ.get("DAILY_REPORT_TEST_WORKBOOK"), "Set DAILY_REPORT_TEST_WORKBOOK to the temporary user workbook")
class SuppliedEstimateTests(unittest.TestCase):
    def test_supplied_workbook(self):
        content = Path(os.environ["DAILY_REPORT_TEST_WORKBOOK"]).read_bytes()
        data, _ = read_workbook(content, SourceConfig.model_validate(default_config()), {})
        data = compare(data, None, "2026-12-24")
        self.assertEqual(len(data["tickets"]), 19)
        self.assertEqual(sum(len(t["tasks"]) for t in data["tickets"]), 147)
        self.assertEqual([(i["source"], i["raw"]) for i in data["issues"]], [("estimate!O122", "AI")])
        pending = next(t for t in data["tickets"] if "JP:8568" in t["aliases"])
        self.assertEqual(pending["status"], "Pending")
        self.assertEqual(next(s for s in pending["stages"] if s["name"] == "Dev")["remain"], 40)


if __name__ == "__main__":
    unittest.main()
