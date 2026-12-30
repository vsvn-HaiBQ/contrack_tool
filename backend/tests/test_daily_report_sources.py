"""Invented multi-sheet source contracts plus an optional read-only real file check."""
from io import BytesIO
import os
from pathlib import Path
import unittest
import warnings

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from daily_report_harness import WebHarness
from test_daily_report_estimate import estimate_bytes
from app.modules.daily_report.comparison import compare
from app.modules.daily_report.member_work import assignees
from app.modules.daily_report.schemas import SourceConfig, default_config
from app.modules.daily_report.workbook import read_workbook


def multisheet_bytes(*, defect_name="Defects", checklist_spent=4, execute_percent=.25, reverse=False, extra=None):
    wb = load_workbook(BytesIO(estimate_bytes()))
    wb.active.title = "TempBase"
    wb.active.title = "Estimate"
    wb.active["O8"] = None  # Saving this invented copy cannot retain an empty formula cache.
    defect = wb.copy_worksheet(wb.active)
    defect.title = defect_name
    for cell, value in {"A4": "#190001", "B4": "#9001", "C4": "Fixture defect", "A8": "#190002", "B8": "#9002"}.items():
        defect[cell] = value
    wb["Estimate"]["S8"] = "DeveloperFallback"
    test = wb.create_sheet("Est_Test")
    for cell, value in {"B1": "User Story", "D1": "Estimation", "G1": "Progress", "I1": "Spent", "L1": "Remaining",
                        "O1": "Assignee\nCL", "P1": "Assignee\nExcute", "D2": "Study & Est", "E2": "Checklist", "F2": "Execute ",
                        "G2": "% Checklist", "H2": "% Execute ", "I2": "Study", "J2": "Checklist", "K2": "Execute"}.items():
        test[cell] = value
    rows = [
        {"B": "#8001, #8002", "C": "Fixture base test", "D": 3, "E": 10, "F": 20, "G": .5, "H": execute_percent,
         "I": 2, "J": checklist_spent, "K": 5, "L": 1, "M": 5, "N": 15, "O": "TesterA + TesterB", "P": "OldTester => TesterC"},
        {"B": "#9001", "C": "Fixture defect test", "E": 8, "F": 16, "G": .75, "H": .1, "J": 3, "K": 2, "O": "TesterD", "P": "TesterD"},
        {"B": "#8003", "E": 1, "G": 0, "J": 0, "O": "TesterA"},
    ]
    if extra:
        rows.append(extra)
    if reverse:
        rows.reverse()
    for row_num, values in enumerate(rows, 4):
        for col, value in values.items():
            test[f"{col}{row_num}"] = value
        for col in ("G", "H"):
            test[f"{col}{row_num}"].number_format = "0%"
    # Formula-only template and subtotal rows must not become work or warnings.
    test["B3"], test["J3"] = "Total", 99999
    test["C40"], test["M40"] = '=IF(FALSE,"unused","")', 0
    other = wb.create_sheet("Ignored")
    other["A1"], other["A2"] = "JP", 999999
    output = BytesIO()
    wb.save(output)
    return output.getvalue()


def read(content=None, **config):
    settings = SourceConfig.model_validate({**default_config(), **config})
    return read_workbook(content or multisheet_bytes(), settings, {})[0]


class MultiSheetSourcesTests(unittest.TestCase):
    def test_defects_add_tickets_but_test_only_enriches_existing_ticket(self):
        for name in ["Defects", "Defect", " defects "]:
            with self.subTest(name=name):
                data = read(multisheet_bytes(defect_name=name))
                self.assertEqual(data["source_sheets"], ["Estimate", name, "Est_Test"])
                self.assertEqual(len(data["tickets"]), 4)
                self.assertEqual(data["issues"], [])
                base = next(ticket for ticket in data["tickets"] if "JP:8001" in ticket["aliases"])
                self.assertEqual(base["aliases"], ["JP:8001", "JP:8002", "VN:120001"])
                stages = {stage["name"]: stage for stage in base["stages"]}
                self.assertEqual((stages["Dev"]["percent"], stages["Dev"]["spent"]), (68, 14))
                self.assertEqual((stages["Checklist"]["percent"], stages["Checklist"]["spent"]), (50, 4))
                self.assertEqual((stages["Run test"]["percent"], stages["Run test"]["spent"]), (25, 5))
                self.assertNotIn("Test", stages)
                self.assertEqual(base["title"], "Fixture report")
                self.assertEqual(base["status"], "Pending")
                self.assertEqual(base["rows"][-1]["source"], "Est_Test!4")
                self.assertIsNone(base["spent"])

    def test_test_owners_shared_names_handover_and_missing_owner(self):
        data = compare(read(), None, "2026-12-29")
        base = next(ticket for ticket in data["tickets"] if "JP:8001" in ticket["aliases"])
        work = [item for item in data["member_work"] if item["ticket_key"] == base["key"] and item["task_name"] == "Est_Test"]
        self.assertEqual({item["assignee"] for item in work}, {None, "TesterA", "TesterB", "TesterC"})
        self.assertEqual(next(item for item in work if item["assignee"] is None)["phases"], ["Study & Est"])
        self.assertEqual(next(item for item in work if item["assignee"] == "TesterC")["phases"], ["Run test"])
        self.assertEqual(assignees("Old => An + Binh"), ["An", "Binh"])
        self.assertEqual(assignees("OldA => An; OldB => Binh"), ["An", "Binh"])
        self.assertTrue(all(item["status"] == "uncompared" for item in work))

    def test_parent_only_developer_work_survives_test_task_and_does_not_duplicate_testers(self):
        data = compare(read(), read(), "2026-12-29")
        parent = next(ticket for ticket in data["tickets"] if "JP:8003" in ticket["aliases"])
        work = [item for item in data["member_work"] if item["ticket_key"] == parent["key"]]
        self.assertEqual(len([item for item in work if item["assignee"] == "DeveloperFallback"]), 1)
        tester = [item for item in work if item["assignee"] == "TesterA"]
        self.assertEqual(len(tester), 1)
        self.assertEqual(tester[0]["kind"], "task")

    def test_unchanged_reordered_sources_and_test_percent_spent_deltas(self):
        before = read()
        same = compare(read(multisheet_bytes(reverse=True)), before, "2026-12-29")
        self.assertTrue(all(not ticket["changes"] for ticket in same["tickets"]))
        changed = compare(read(multisheet_bytes(checklist_spent=6, execute_percent=.35)), before, "2026-12-29")
        parent = next(ticket for ticket in changed["tickets"] if "JP:8001" in ticket["aliases"])
        stages = {stage["name"]: stage for stage in parent["stages"]}
        self.assertEqual((stages["Checklist"]["previous_spent"], stages["Checklist"]["spent_delta"]), (4, 2))
        self.assertEqual((stages["Run test"]["previous_percent"], stages["Run test"]["delta"]), (25, 10))
        self.assertEqual(stages["Dev"]["delta"], 0)
        self.assertEqual(len(parent["task_changes"]), 2)
        active = [item for item in changed["member_work"] if item["ticket_key"] == parent["key"] and item["status"] == "in_progress"]
        self.assertEqual({item["assignee"] for item in active}, {"TesterA", "TesterB", "TesterC"})

    def test_unmatched_or_ambiguous_test_links_never_create_or_merge_tickets(self):
        for ids in ["#999999", "#8001, #9001", "#8001, #999999"]:
            data = read(multisheet_bytes(extra={"B": ids, "G": .9, "J": 90}))
            self.assertEqual(len(data["tickets"]), 4)
            self.assertEqual([issue["code"] for issue in data["issues"]], ["test_ticket_link"])
            self.assertFalse(any("JP:999999" in ticket["aliases"] for ticket in data["tickets"]))
            self.assertFalse(any("JP:8001" in ticket["aliases"] and "JP:9001" in ticket["aliases"] for ticket in data["tickets"]))

    def test_duplicate_test_rows_warn_without_choosing_or_summing_values(self):
        data = read(multisheet_bytes(extra={"B": "#8002", "G": .9, "J": 90}))
        base = next(ticket for ticket in data["tickets"] if "JP:8001" in ticket["aliases"])
        self.assertEqual([issue["code"] for issue in data["issues"]], ["test_duplicate"])
        self.assertFalse(any(stage["key"].startswith("Est_Test:") for stage in base["stages"]))
        self.assertFalse(any(task.get("source_kind") == "est_test" for task in base["tasks"]))

    def test_missing_sheet_and_disabling_sources_preserve_estimate_only_workflow(self):
        only = read(estimate_bytes())
        self.assertEqual(only["source_sheets"], ["estimate"])
        disabled = read(include_defects=False, include_test=False)
        self.assertEqual(disabled["source_sheets"], ["Estimate"])
        self.assertEqual(len(disabled["tickets"]), 2)
        self.assertTrue(any(stage["name"] == "Test" for stage in disabled["tickets"][0]["stages"]))
        no_defects = read(include_defects=False)
        self.assertEqual(len(no_defects["tickets"]), 2)
        self.assertIn("test_ticket_link", [issue["code"] for issue in no_defects["issues"]])

    def test_blank_test_metrics_do_not_use_prefilled_remaining_zero_or_stale_estimate_progress(self):
        wb = load_workbook(BytesIO(multisheet_bytes()))
        for col in "DEFGHIJKLOP":
            wb["Est_Test"][f"{col}4"] = None
        wb["Est_Test"]["M4"] = 0
        output = BytesIO(); wb.save(output)
        data = read(output.getvalue())
        base = next(ticket for ticket in data["tickets"] if "JP:8001" in ticket["aliases"])
        self.assertFalse(any(stage["name"] in {"Test", "Checklist", "Run test"} for stage in base["stages"]))
        self.assertFalse(any(task.get("source_kind") == "est_test" for task in base["tasks"]))

    def test_authenticated_upload_and_finalize_freeze_supplemental_sources(self):
        harness = WebHarness()
        try:
            with TestClient(harness.app) as client:
                client.post("/api/auth/login", json={"username": "daily-pm", "password": "DailyReport-test-123!"})
                root = "/api/daily-reports/2026-12-29"
                report = client.post(root + "/upload", data={"revision": 0}, files={"file": ("fixture.xlsx", multisheet_bytes())}).json()
                self.assertIsNone(report["last_error"])
                self.assertEqual(report["draft"]["source"]["sheets"], ["Estimate", "Defects", "Est_Test"])
                self.assertNotIn("sheet", report["draft"]["source"])
                frozen = client.post(root + "/publish", json={"revision": report["revision"]}).json()
                self.assertEqual(sum(len(group) for group in frozen["groups"].values()), 4)
                self.assertNotIn("raw", str(frozen))
                self.assertNotIn("assignment_unassigned", str(frozen))
                client.post(root + "/upload", data={"revision": report["revision"]}, files={"file": ("later.xlsx", multisheet_bytes(checklist_spent=99))})
                self.assertEqual(client.get(root + "/presentation").json(), frozen)
        finally:
            harness.close()


@unittest.skipUnless(os.environ.get("DAILY_REPORT_MULTI_WORKBOOK"), "Set DAILY_REPORT_MULTI_WORKBOOK for the user-provided multi-sheet workbook")
class SuppliedSourcesTests(unittest.TestCase):
    def test_supplied_sources_join_without_new_test_tickets(self):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            data = read(Path(os.environ["DAILY_REPORT_MULTI_WORKBOOK"]).read_bytes())
        self.assertEqual(len(data["tickets"]), 32)
        self.assertEqual(data["source_sheets"], ["Estimate", "Defects", "Est_Test"])
        self.assertFalse(any(issue["code"] in {"test_ticket_link", "test_duplicate"} for issue in data["issues"]))
        base = next(ticket for ticket in data["tickets"] if "JP:8568" in ticket["aliases"])
        stage = next(stage for stage in base["stages"] if stage["name"] == "Run test")
        self.assertEqual((stage["percent"], stage["spent"]), (30, 8))
        defect = next(ticket for ticket in data["tickets"] if "JP:8387" in ticket["aliases"])
        self.assertEqual(next(stage for stage in defect["stages"] if stage["name"] == "Checklist")["spent"], 41)
