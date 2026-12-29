from copy import deepcopy
from io import BytesIO
import json
import unittest

from fastapi.testclient import TestClient
from openpyxl import load_workbook

from daily_report_harness import WebHarness
from test_daily_report_estimate import estimate_bytes
from app.modules.daily_report.comparison import compare, presentation
from app.modules.daily_report.member_work import assignment_status, assignees
from app.modules.daily_report.models import DailyReport
from app.modules.daily_report.schemas import SourceConfig, default_config
from app.modules.daily_report.workbook import read_workbook


def member_bytes(*, first=7, second=7, percent=.68, reverse=False, owner="An", second_owner="An", merged=False):
    wb = load_workbook(BytesIO(estimate_bytes(reverse=reverse)))
    sheet = wb.active
    for cell, value in {"S5": owner, "S6": second_owner, "M5": first, "M6": second, "J5": percent,
                        "O8": None, "W5": "PRIVATE CHILD NOTE", "Y5": "PRIVATE CHILD JP NOTE"}.items():
        sheet[cell] = value
    if merged:
        sheet.merge_cells("S5:S6")
    output = BytesIO()
    wb.save(output)
    return output.getvalue()


def read(content=None):
    return read_workbook(content or member_bytes(), SourceConfig.model_validate(default_config()), {})[0]


class MemberWorkTests(unittest.TestCase):
    def test_task_assignee_and_merged_assignee_preserve_ticket_owner(self):
        ticket = read(member_bytes(owner="An", second_owner="Binh"))["tickets"][0]
        self.assertEqual(ticket["assignee"], "Fixture PM")
        self.assertEqual([task["assignee"] for task in ticket["tasks"]], ["An", "Binh"])
        source = next(row for row in ticket["rows"] if row.get("task", {}).get("name") == "Fixture task A")
        self.assertEqual(source["raw"]["S"]["value"], "An")
        merged = read(member_bytes(merged=True))["tickets"][0]
        self.assertEqual([task["assignee"] for task in merged["tasks"]], ["An", "An"])

    def test_multiple_tasks_for_member_use_child_metrics_and_spent_only_changes(self):
        base = read()
        result = compare(read(member_bytes(first=9)), base, "2026-12-25")
        tasks = [item for item in result["member_work"] if item["assignee"] == "An"]
        self.assertEqual(len(tasks), 2)
        self.assertEqual({item["task_name"]: item["status"] for item in tasks}, {"Fixture task A": "in_progress", "Fixture task B": "pending"})
        first = next(item for item in tasks if item["task_name"] == "Fixture task A")
        self.assertEqual((first["metrics"][0]["previous_spent"], first["metrics"][0]["spent"]), (7, 9))
        self.assertEqual(first["assignment_source"], "task")
        self.assertEqual(len([item for item in result["member_work"] if item["ticket_key"] == result["tickets"][0]["key"]]), 2)
        fallback = next(item for item in result["member_work"] if item["kind"] == "ticket")
        self.assertEqual(fallback["task_name"], "Fixture testing")
        self.assertIsNone(fallback["assignee"])

    def test_percent_uses_unrounded_numbers_and_reordering_does_not_create_changes(self):
        base = read()
        result = compare(read(member_bytes(percent=.6801)), base, "2026-12-25")
        first = next(item for item in result["member_work"] if item["task_name"] == "Fixture task A")
        self.assertEqual(first["status"], "in_progress")
        self.assertTrue(first["metrics"][0]["percent_changed"])
        reordered = compare(read(member_bytes(reverse=True)), base, "2026-12-25")
        self.assertTrue(all(item["status"] == "pending" for item in reordered["member_work"]))

    def test_missing_zero_and_initial_import_do_not_claim_no_change(self):
        for before, after, expected in [(None, 0, "uncompared"), (0, None, "uncompared"), (0, 0, "pending"), (0, 1, "in_progress"), (7, 5, "in_progress")]:
            with self.subTest(before=before, after=after):
                metric = {"previous_percent": None, "percent": None, "previous_spent": before, "spent": after}
                self.assertEqual(assignment_status([metric]), expected)
        self.assertEqual(assignment_status([]), "uncompared")
        self.assertTrue(all(item["status"] == "uncompared" for item in compare(read(), None, "2026-12-25")["member_work"]))

    def test_stage_assignment_precedence_and_reassignment_do_not_invent_activity(self):
        base = read()
        current = read(member_bytes(owner="Binh", second_owner="An"))
        result = compare(current, base, "2026-12-25")
        reassigned = next(item for item in result["member_work"] if item["task_name"] == "Fixture task A")
        self.assertEqual((reassigned["assignee"], reassigned["status"]), ("Binh", "pending"))
        old_task = base["tickets"][0]["tasks"][0]
        task = current["tickets"][0]["tasks"][0]
        task["stages"][0]["assignee"] = "An"
        old_test = {"key": "test-stage", "name": "Test", "source": "estimate!5", "percent": 50, "spent": None, "assignee": "Binh"}
        old_task["stages"].append(old_test)
        task["stages"].append({**old_test, "percent": 60})
        result = compare(current, base, "2026-12-25")
        assignments = {item["assignee"]: item for item in result["member_work"] if item["task_name"] == "Fixture task A"}
        self.assertEqual(assignments["An"]["status"], "pending")
        self.assertEqual(assignments["Binh"]["status"], "in_progress")
        self.assertEqual(assignments["Binh"]["metrics"][0]["name"], "Test")

    def test_shared_assignments_and_fallback_are_explicit_and_private_fields_are_filtered(self):
        self.assertEqual(assignees(" An; an, Binh\nBinh "), ["An", "Binh"])
        current = read(member_bytes(owner="An; Binh", second_owner=None))
        result = compare(current, read(), "2026-12-25")
        first = [item for item in result["member_work"] if item["task_name"] == "Fixture task A"]
        self.assertEqual({item["assignee"] for item in first}, {"An", "Binh"})
        fallback = next(item for item in result["member_work"] if item["task_name"] == "Fixture task B")
        self.assertEqual((fallback["assignee"], fallback["assignment_source"]), ("Fixture PM", "ticket"))
        result["member_work"][0]["internal_note"] = "PRIVATE EXTRA"
        result["member_work"][0]["metrics"][0]["raw"] = "PRIVATE ROW"
        result.update(report_date="2026-12-25", editorials={})
        safe = presentation(result)
        self.assertNotIn("PRIVATE", json.dumps(safe))
        self.assertNotIn("tasks", safe["member_work"][0])


class MemberWorkWebTests(unittest.TestCase):
    def test_weekly_baseline_toggle_finalization_legacy_and_reader_share_same_assignments(self):
        harness = WebHarness()
        try:
            with TestClient(harness.app) as client:
                root = "/api/daily-reports"
                client.post("/api/auth/login", json={"username": "daily-pm", "password": "DailyReport-test-123!"})

                def get(day):
                    return client.get(f"{root}/{day}").json()

                def upload(day, content):
                    response = client.post(f"{root}/{day}/upload", data={"revision": get(day)["revision"]}, files={"file": ("estimate.xlsx", content)})
                    self.assertEqual(response.status_code, 200, response.text)
                    return response.json()

                def mark(day, weekly):
                    report = get(day)
                    response = client.put(f"{root}/{day}/draft", json={"revision": report["revision"], "editorials": report["draft"]["editorials"], "is_weekly": weekly})
                    self.assertEqual(response.status_code, 200, response.text)
                    return response.json()

                def publish(day):
                    response = client.post(f"{root}/{day}/publish", json={"revision": get(day)["revision"]})
                    self.assertEqual(response.status_code, 200, response.text)
                    return response.json()

                upload("2026-12-18", member_bytes())
                mark("2026-12-18", True)
                publish("2026-12-18")
                upload("2026-12-24", member_bytes(first=9))
                publish("2026-12-24")
                current = upload("2026-12-25", member_bytes(first=9, second=8))
                daily = {item["task_name"]: item["status"] for item in current["draft"]["member_work"]}
                self.assertEqual(daily["Fixture task A"], "pending")
                weekly = mark("2026-12-25", True)
                self.assertEqual(weekly["draft"]["baseline_date"], "2026-12-18")
                self.assertTrue(all(item["status"] == "in_progress" for item in weekly["draft"]["member_work"] if item["kind"] == "task"))
                self.assertEqual(mark("2026-12-25", False)["draft"]["member_work"], current["draft"]["member_work"])
                mark("2026-12-25", True)
                frozen = publish("2026-12-25")
                self.assertNotIn("PRIVATE", json.dumps(frozen))
                upload("2026-12-25", member_bytes(first=99, second=99))
                self.assertEqual(client.get(f"{root}/2026-12-25/presentation").json(), frozen)
                with harness.sessions() as db:
                    row = db.get(DailyReport, current["id"])
                    saved = deepcopy(row.published)
                    saved["snapshot"].pop("member_work", None)
                    saved["presentation"].pop("member_work", None)
                    row.published = saved
                    db.commit()
                self.assertEqual(client.get(f"{root}/2026-12-25/presentation").json(), frozen)
                with TestClient(harness.app) as reader:
                    reader.post("/api/auth/login", json={"username": "daily-member", "password": "DailyReport-test-123!"})
                    self.assertEqual(reader.get(f"{root}/shared/{current['id']}/presentation").json(), frozen)
                    self.assertEqual(reader.get(f"{root}/2026-12-25").status_code, 403)
                with harness.sessions() as db:
                    self.assertEqual(db.get(DailyReport, current["id"]).published, saved)
        finally:
            harness.close()


if __name__ == "__main__":
    unittest.main()
