from datetime import datetime
from io import BytesIO
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
import httpx
from openpyxl import load_workbook

from daily_report_harness import WebHarness
from app.core.config import settings
from app.models import Role, User
from app.modules.daily_report.models import DailyReport
from app.modules.daily_report.schemas import SourceConfig, default_config
from app.modules.daily_report.sample import sample_bytes
from app.modules.daily_report.workbook import identifiers, read_workbook
from app.modules.daily_report.comparison import presentation, report_group
from app.modules.users.service import ensure_default_roles, role_permissions


def workbook_with(changes, dev=0.68):
    wb = load_workbook(BytesIO(sample_bytes(dev)))
    for address, value in changes.items():
        wb.active[address] = value
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


class DailyReportWebTests(unittest.TestCase):
    def setUp(self):
        self.harness = WebHarness()
        self.client = TestClient(self.harness.app)
        self.root = "/api/daily-reports"
        response = self.client.post("/api/auth/login", json={"username": "daily-pm", "password": "DailyReport-test-123!"})
        self.assertEqual(response.status_code, 200, response.text)

    def tearDown(self):
        self.client.close()
        self.harness.close()

    def read(self, day):
        r = self.client.get(f"{self.root}/{day}")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def upload(self, day, content=None):
        r = self.client.post(f"{self.root}/{day}/upload", data={"revision": self.read(day)["revision"]},
                             files={"file": ("progress.xlsx", content or sample_bytes())})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def save(self, day, report):
        r = self.client.put(f"{self.root}/{day}/draft", json={"revision": report["revision"],
                            "editorials": report["draft"]["editorials"], "acknowledgements": report["draft"]["acknowledgements"]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def publish(self, day):
        r = self.client.post(f"{self.root}/{day}/publish", json={"revision": self.read(day)["revision"]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def legacy_spent_draft(self, report_id):
        with self.harness.sessions() as db:
            row = db.get(DailyReport, report_id)
            draft = json.loads(json.dumps(row.draft))
            for ticket in draft["tickets"]:
                ticket.pop("task_changes", None)
                for metric in [ticket, *ticket["stages"], *(stage for task in ticket.get("tasks", []) for stage in task["stages"])]:
                    metric.pop("previous_spent", None)
                    metric.pop("spent_delta", None)
            row.draft = draft
            db.commit()

    def test_existing_draft_gains_spent_comparison_without_reimport_or_revision_change(self):
        self.upload("2026-12-23")
        frozen = self.publish("2026-12-23")
        current = self.upload("2026-12-25", workbook_with({"K2": 47}))
        key = current["draft"]["tickets"][0]["key"]
        current["draft"]["editorials"][key] = {"approved": True, "summary_vi": "Giữ nội dung đã duyệt"}
        saved = self.save("2026-12-25", current)
        self.legacy_spent_draft(saved["id"])
        refreshed = self.read("2026-12-25")
        ticket = refreshed["draft"]["tickets"][0]
        self.assertEqual((ticket["previous_spent"], ticket["spent"], ticket["spent_delta"]), (40, 47, 7))
        self.assertEqual(refreshed["revision"], saved["revision"])
        self.assertEqual(refreshed["draft"]["editorials"], saved["draft"]["editorials"])
        self.assertEqual(refreshed["draft"]["source"], saved["draft"]["source"])
        with self.harness.sessions() as db:
            self.assertNotIn("previous_spent", db.get(DailyReport, saved["id"]).draft["tickets"][0])
        published = self.publish("2026-12-25")
        safe = next(ticket for group in published["groups"].values() for ticket in group if ticket["key"] == key)
        self.assertEqual((safe["previous_spent"], safe["spent"], safe["spent_delta"]), (40, 47, 7))
        self.assertEqual(self.client.get(f"{self.root}/2026-12-23/presentation").json(), frozen)

    def test_legacy_spent_enrichment_uses_stored_baseline_before_backfill_review(self):
        self.upload("2026-12-23")
        self.publish("2026-12-23")
        current = self.upload("2026-12-25", workbook_with({"K2": 47}))
        self.legacy_spent_draft(current["id"])
        self.upload("2026-12-24", workbook_with({"K2": 44}))
        self.publish("2026-12-24")
        refreshed = self.read("2026-12-25")
        self.assertEqual(refreshed["available_baseline_date"], "2026-12-24")
        self.assertEqual(refreshed["draft"]["baseline_date"], "2026-12-23")
        self.assertEqual(refreshed["draft"]["tickets"][0]["previous_spent"], 40)
        changed = self.client.post(f"{self.root}/2026-12-25/publish", json={"revision": refreshed["revision"]})
        self.assertEqual(changed.status_code, 409)
        updated = self.read("2026-12-25")["draft"]
        self.assertEqual(updated["baseline_date"], "2026-12-24")
        self.assertEqual((updated["tickets"][0]["previous_spent"], updated["tickets"][0]["spent_delta"]), (44, 3))

    def test_older_finalized_report_derives_spent_from_frozen_snapshot_and_keeps_legacy_groups(self):
        self.upload("2026-12-23")
        self.publish("2026-12-23")
        current = self.upload("2026-12-24", workbook_with({"K2": 47}))
        self.publish("2026-12-24")
        with self.harness.sessions() as db:
            row = db.get(DailyReport, current["id"])
            saved = json.loads(json.dumps(row.published))
            for ticket in [*saved["snapshot"]["tickets"], *(ticket for group in saved["presentation"]["groups"].values() for ticket in group)]:
                ticket.pop("task_changes", None)
                for metric in [ticket, *ticket["stages"]]:
                    metric.pop("previous_spent", None)
                    metric.pop("spent_delta", None)
            groups = saved["presentation"]["groups"]
            saved["presentation"]["groups"] = {"detail": groups["pending"], "updated": groups["active"], "unchanged": [], "done": groups["done"], "new": groups["new"]}
            row.published = saved
            db.commit()
        self.upload("2026-12-24", workbook_with({"K2": 99}))
        rendered = self.client.get(f"{self.root}/2026-12-24/presentation").json()
        self.assertEqual(list(rendered["groups"]), ["detail", "updated", "unchanged", "done", "new"])
        ticket = rendered["groups"]["detail"][0]
        self.assertEqual((ticket["previous_spent"], ticket["spent"], ticket["spent_delta"]), (40, 47, 7))
        self.assertEqual(self.client.get(f"{self.root}/shared/{current['id']}/presentation").json(), rendered)
        with self.harness.sessions() as db:
            self.assertEqual(db.get(DailyReport, current["id"]).published, saved)

    def mark_weekly(self, day, weekly=True):
        report = self.read(day)
        r = self.client.put(f"{self.root}/{day}/draft", json={"revision": report["revision"], "is_weekly": weekly,
                            "editorials": report["draft"]["editorials"], "acknowledgements": report["draft"]["acknowledgements"]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_weekly_baseline_skips_daily_drafts_future_and_uses_latest_week(self):
        self.mark_weekly("2026-12-11")
        self.upload("2026-12-11", sample_bytes(.50))
        self.publish("2026-12-11")
        self.mark_weekly("2026-12-18")
        self.upload("2026-12-18", sample_bytes(.68))
        first_week = self.publish("2026-12-18")
        self.assertTrue(first_week["is_weekly"])
        self.assertEqual(first_week["baseline_date"], "2026-12-11")

        self.mark_weekly("2027-01-08")
        self.upload("2027-01-08", sample_bytes(.99))
        self.publish("2027-01-08")
        self.mark_weekly("2026-12-23")
        self.upload("2026-12-23", sample_bytes(.72))  # Unfinalized weekly draft is not a baseline.
        daily = self.upload("2026-12-24", sample_bytes(.74))
        key = daily["draft"]["tickets"][0]["key"]
        daily["draft"]["editorials"][key] = {"summary_vi": "Nội dung PM mới nhất", "approved": True}
        self.save("2026-12-24", daily)
        self.assertFalse(self.publish("2026-12-24")["is_weekly"])

        self.mark_weekly("2026-12-25")  # Mark before import; it must survive import and legacy saves.
        current = self.upload("2026-12-25", sample_bytes(.76))
        self.assertTrue(current["draft"]["is_weekly"])
        self.assertEqual(current["draft"]["baseline_date"], "2026-12-18")
        self.assertEqual(current["available_baseline_date"], "2026-12-18")
        self.assertEqual(current["draft"]["tickets"][0]["stages"][0]["previous_percent"], 68)
        self.assertEqual(current["draft"]["tickets"][0]["stages"][0]["delta"], 8)
        self.assertEqual(current["draft"]["editorials"][key]["summary_vi"], "Nội dung PM mới nhất")
        self.save("2026-12-25", current)
        self.assertTrue(self.read("2026-12-25")["draft"]["is_weekly"])
        weekly = self.publish("2026-12-25")
        self.assertEqual(list(weekly["groups"]), list(first_week["groups"]))
        self.assertTrue(weekly["is_weekly"])

        following_daily = self.upload("2026-12-26", sample_bytes(.80))
        self.assertFalse(following_daily["draft"]["is_weekly"])
        self.assertEqual(following_daily["draft"]["baseline_date"], "2026-12-25")
        self.assertEqual(following_daily["draft"]["tickets"][0]["stages"][0]["previous_percent"], 76)
        self.publish("2026-12-26")
        self.mark_weekly("2027-01-01")
        next_week = self.upload("2027-01-01", sample_bytes(.90))
        self.assertEqual(next_week["draft"]["baseline_date"], "2026-12-25")
        self.assertEqual(next_week["draft"]["tickets"][0]["stages"][0]["delta"], 14)
        history = self.client.get(f"{self.root}/history").json()
        self.assertTrue(next(h for h in history if h["date"] == "2026-12-25")["is_weekly"])
        shared = self.client.get(f"{self.root}/shared/history").json()
        self.assertTrue(next(h for h in shared if h["report_date"] == "2026-12-25")["is_weekly"])

    def test_weekly_without_previous_week_does_not_fall_back_to_daily(self):
        self.upload("2026-12-24", sample_bytes(.74))
        self.publish("2026-12-24")
        before = self.upload("2026-12-25", sample_bytes(.76))
        key = before["draft"]["tickets"][0]["key"]
        before["draft"]["editorials"][key] = {"pinned": True, "approved": True, "summary_vi": "Giữ nội dung đã nhập"}
        saved = self.save("2026-12-25", before)
        weekly = self.mark_weekly("2026-12-25")
        self.assertIsNone(weekly["draft"]["baseline_date"])
        self.assertIsNone(weekly["available_baseline_date"])
        self.assertIsNone(weekly["draft"]["tickets"][0]["stages"][0]["previous_percent"])
        self.assertIsNone(weekly["draft"]["tickets"][0]["stages"][0]["delta"])
        self.assertFalse(weekly["draft"]["editorials"][key]["approved"])
        self.assertEqual(weekly["draft"]["editorials"][key]["summary_vi"], "Giữ nội dung đã nhập")
        self.assertEqual(weekly["draft"]["source"], before["draft"]["source"])
        self.assertEqual(weekly["draft"]["config"], before["draft"]["config"])
        stale = self.client.put(f"{self.root}/2026-12-25/draft", json={"revision": saved["revision"], "is_weekly": False, "editorials": {}})
        self.assertEqual(stale.status_code, 409)
        self.assertTrue(self.read("2026-12-25")["draft"]["is_weekly"])
        daily = self.mark_weekly("2026-12-25", False)
        self.assertEqual(daily["draft"]["baseline_date"], "2026-12-24")
        self.assertEqual(daily["draft"]["tickets"][0]["stages"][0]["previous_percent"], 74)
        self.assertEqual(daily["draft"]["tickets"][0]["stages"][0]["delta"], 2)

    def test_marking_finalized_day_as_weekly_uses_frozen_snapshot_not_later_draft(self):
        first = self.upload("2026-12-18", sample_bytes(.68))
        frozen = self.publish("2026-12-18")
        self.upload("2026-12-18", sample_bytes(.95))
        self.mark_weekly("2026-12-18")
        self.assertEqual(self.client.get(f"{self.root}/2026-12-18/presentation").json(), frozen)
        self.assertEqual(self.client.get(f"{self.root}/shared/{first['id']}/presentation").json(), frozen)
        self.upload("2026-12-24", sample_bytes(.74))
        self.publish("2026-12-24")
        self.mark_weekly("2026-12-25")
        weekly = self.upload("2026-12-25", sample_bytes(.76))
        self.assertEqual(weekly["draft"]["baseline_date"], "2026-12-18")
        self.assertEqual(weekly["draft"]["tickets"][0]["stages"][0]["previous_percent"], 68)
        self.assertEqual(weekly["draft"]["tickets"][0]["stages"][0]["delta"], 8)

        self.mark_weekly("2026-12-18", False)
        blocked = self.client.post(f"{self.root}/2026-12-25/publish", json={"revision": weekly["revision"]})
        self.assertEqual(blocked.status_code, 409)
        refreshed = self.read("2026-12-25")
        self.assertIsNone(refreshed["draft"]["baseline_date"])
        self.assertIsNone(refreshed["draft"]["tickets"][0]["stages"][0]["previous_percent"])
        self.mark_weekly("2026-12-18")
        blocked = self.client.post(f"{self.root}/2026-12-25/publish", json={"revision": refreshed["revision"]})
        self.assertEqual(blocked.status_code, 409)
        self.assertEqual(self.read("2026-12-25")["draft"]["baseline_date"], "2026-12-18")
        self.publish("2026-12-25")

    def test_two_days_delta_pending_once_followup_and_immutable_presentation(self):
        first = self.upload("2026-12-23")
        pending = first["draft"]["tickets"][0]
        key = pending["key"]
        first["draft"]["editorials"][key] = {"pinned": True, "approved": True, "position": 0,
            "summary_vi": "Chờ VSJP quyết định bổ sung 40h", "summary_jp": "VSJPの追加40時間の判断待ち", "internal_note": "PM PRIVATE"}
        self.save("2026-12-23", first)
        follow = {"ticket_key": key, "question": "Phần bổ sung 40h có tiếp tục?", "responsible": "VSJP", "due_date": None, "status": "open", "outcome": ""}
        created = self.client.post(f"{self.root}/2026-12-23/followups", json=follow)
        self.assertEqual(created.status_code, 201, created.text)
        published = self.publish("2026-12-23")
        self.assertEqual(list(published["groups"]), ["confirm", "active", "pending", "new", "done"])
        self.assertEqual(published["groups"]["confirm"][0]["status"], "Pending")
        all_tickets = [t for group in published["groups"].values() for t in group]
        self.assertEqual(sum(t["key"] == key for t in all_tickets), 1)
        self.assertNotIn("PM PRIVATE", json.dumps(published))
        self.assertNotIn('"rows"', json.dumps(published))
        self.assertNotIn('"issues"', json.dumps(published))

        second = self.upload("2026-12-24", sample_bytes(0.76))
        current = second["draft"]["tickets"][0]
        self.assertEqual(second["draft"]["baseline_date"], "2026-12-23")
        self.assertEqual(current["key"], key)
        self.assertEqual(current["stages"][0]["previous_percent"], 68)
        self.assertEqual(current["stages"][0]["percent"], 76)
        self.assertEqual(current["stages"][0]["delta"], 8)
        self.assertEqual(current["stages"][1]["delta"], 0)
        self.assertFalse(second["draft"]["editorials"][key]["approved"])
        self.assertEqual(second["followups"][0]["status"], "open")
        follow.update({"status": "resolved", "outcome": "VSJP đồng ý bổ sung 40h"})
        closed = self.client.put(f"{self.root}/2026-12-24/followups/{created.json()['id']}", json=follow)
        self.assertEqual(closed.status_code, 200, closed.text)
        self.assertEqual(self.read("2026-12-24")["followups"][0]["outcome"], follow["outcome"])
        self.upload("2026-12-23", sample_bytes(0.95))
        frozen = self.client.get(f"{self.root}/2026-12-23/presentation").json()
        self.assertEqual(frozen, published)
        self.assertEqual(frozen["groups"]["confirm"][0]["stages"][0]["percent"], 68)
        # Later finalized days are never used as a baseline for earlier dates.
        past = self.upload("2026-12-22")
        self.assertIsNone(past["draft"]["baseline_date"])

    def test_star_priority_persists_and_removing_it_restores_pending_group(self):
        report = self.upload("2026-12-24")
        key = report["draft"]["tickets"][0]["key"]
        report["draft"]["editorials"][key] = {"pinned": True, "approved": True, "summary_vi": "Chờ quyết định"}
        self.save("2026-12-24", report)
        reloaded = self.read("2026-12-24")
        self.assertTrue(reloaded["draft"]["editorials"][key]["pinned"])
        self.assertEqual(presentation(reloaded["draft"])["groups"]["confirm"][0]["key"], key)
        reloaded["draft"]["editorials"][key]["pinned"] = False
        self.save("2026-12-24", reloaded)
        published = self.publish("2026-12-24")
        self.assertEqual(published["groups"]["confirm"], [])
        self.assertEqual(published["groups"]["pending"][0]["key"], key)
        self.assertEqual(published["groups"]["pending"][0]["status"], "Pending")

    def test_unchanged_does_not_imply_missed_update_and_testing_dev_100_is_valid(self):
        self.upload("2026-12-23")
        self.publish("2026-12-23")
        result = self.upload("2026-12-24")
        testing = result["draft"]["tickets"][1]
        self.assertEqual(testing["status"], "Testing")
        self.assertEqual(testing["stages"][0]["percent"], 100)
        self.assertEqual(testing["update_state"], "Chưa thấy thay đổi")
        self.assertEqual(testing["update_checks"], [])  # mapped date is today
        self.assertFalse(any(w["ticket_key"] == testing["key"] for w in result["draft"]["issues"]))

    def test_box_and_invalid_workbook_errors_preserve_saved_draft(self):
        initial = self.upload("2026-12-24")
        with patch("app.modules.daily_report.service.fetch_box", side_effect=httpx.ConnectError("offline")):
            result = self.client.post(f"{self.root}/2026-12-24/fetch", json={"revision": initial["revision"]}).json()
        self.assertEqual(result["draft"], initial["draft"])
        self.assertTrue(result["last_error"])
        invalid = self.upload("2026-12-24", b"not an excel file")
        self.assertEqual(invalid["draft"], initial["draft"])
        invalid["draft"]["editorials"][initial["draft"]["tickets"][0]["key"]] = {"summary_vi": "PM vẫn chỉnh được"}
        self.assertIn("PM vẫn chỉnh được", json.dumps(self.save("2026-12-24", invalid), ensure_ascii=False))

    def test_box_download_uses_existing_credentials_and_pins_metadata_version(self):
        self.client.get("/api/users/me/settings")
        config = default_config()
        config["box_file_id"] = "123"
        self.client.put(f"{self.root}/config", json=config)
        requested = []

        def provider(request):
            requested.append(request)
            if request.url.path == "/2.0/files/123":
                return httpx.Response(200, json={"id": "123", "name": "progress.xlsx", "size": 5000, "file_version": {"id": "456"}})
            if request.url.path == "/2.0/files/123/content":
                self.assertEqual(request.url.params["version"], "456")
                return httpx.Response(302, headers={"Location": "https://dl.boxcloud.com/test-download"})
            return httpx.Response(200, content=sample_bytes())

        client_type = httpx.Client
        with patch("app.modules.daily_report.service.box.get_verified_access_token", return_value=("box-secret-token", None, "Ready")) as token, patch("app.modules.daily_report.service.httpx.Client", side_effect=lambda **kw: client_type(transport=httpx.MockTransport(provider), **kw)):
            response = self.client.post(f"{self.root}/2026-12-24/fetch", json={"revision": 0})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["draft"]["source"]["version"], "456")
        self.assertEqual(len(response.json()["draft"]["tickets"]), 3)
        self.assertEqual(requested[0].headers["Authorization"], "Bearer box-secret-token")
        self.assertNotIn("Authorization", requested[-1].headers)
        self.assertNotIn("box-secret-token", response.text)
        token.assert_called_once()

    def test_upload_reads_only_estimate_without_box(self):
        config = default_config()
        config["sheets"].append({"sheet": "Other", "columns": {"jp": "A"}})
        self.client.put(f"{self.root}/config", json=config)
        wb = load_workbook(BytesIO(sample_bytes()))
        other = wb.create_sheet("Other")
        other.append(["JP"])
        other.append([9999])
        content = BytesIO(); wb.save(content)
        with patch("app.modules.daily_report.service.fetch_box") as box:
            result = self.upload("2026-12-24", content.getvalue())
        box.assert_not_called()
        self.assertEqual(len(result["draft"]["tickets"]), 3)
        self.assertEqual(result["draft"]["source"]["sheet"], "Estimate")
        self.assertEqual([m["sheet"] for m in result["draft"]["config"]["sheets"]], ["Estimate"])
        self.assertTrue(all(row["source"].startswith("Estimate!") for t in result["draft"]["tickets"] for row in t["rows"]))

    def test_upload_missing_estimate_preserves_saved_draft(self):
        initial = self.upload("2026-12-24")
        wb = load_workbook(BytesIO(sample_bytes()))
        wb.active.title = "Other"
        content = BytesIO(); wb.save(content)
        result = self.upload("2026-12-24", content.getvalue())
        self.assertIn("Estimate", result["last_error"])
        self.assertEqual(result["draft"], initial["draft"])

    def test_missing_percentage_on_one_side_does_not_become_zero_delta(self):
        config = default_config()
        config["sheets"][0]["stages"]["Dev"]["est"] = "J"
        self.client.put(f"{self.root}/config", json=config)
        self.upload("2026-12-23", workbook_with({"F2": None}))
        self.publish("2026-12-23")
        result = self.upload("2026-12-24", sample_bytes(.76))
        stage = result["draft"]["tickets"][0]["stages"][0]
        self.assertIsNone(stage["previous_percent"])
        self.assertIsNone(stage["delta"])
        self.assertEqual(stage["comparison"], "Chưa có số để so sánh")

    def test_source_warnings_do_not_block_finalize_but_pinned_content_requires_approval(self):
        result = self.upload("2026-12-24", workbook_with({"E2": "Done", "L2": 0}))
        self.assertIn("done_incomplete", [w["code"] for w in result["draft"]["issues"]])
        self.assertIn("remain_zero", [w["code"] for w in result["draft"]["issues"]])
        self.assertEqual(result["draft"]["acknowledgements"], {})
        key = result["draft"]["tickets"][0]["key"]
        result["draft"]["editorials"][key] = {"pinned": True, "summary_vi": "Nội dung chưa duyệt"}
        result = self.save("2026-12-24", result)
        blocked = self.client.post(f"{self.root}/2026-12-24/publish", json={"revision": result["revision"]})
        self.assertEqual(blocked.status_code, 400)
        self.assertIn("Ticket ưu tiên chưa được PM duyệt", blocked.json()["detail"])
        self.assertIn("Duyệt toàn bộ", blocked.json()["detail"])
        self.assertIn("JP:8568", blocked.json()["detail"])
        result["draft"]["editorials"][key]["approved"] = True
        self.save("2026-12-24", result)
        published = self.publish("2026-12-24")
        self.assertNotIn('"issues"', json.dumps(published))
        finalized = self.read("2026-12-24")
        self.assertEqual(finalized["draft"]["acknowledgements"], {})
        self.assertEqual(finalized["draft"]["issues"], result["draft"]["issues"])
        self.assertEqual(self.client.post(f"{self.root}/2026-12-24/publish", json={"revision": self.read("2026-12-24")["revision"]}).status_code, 409)

    def test_bulk_approved_priority_without_summary_can_finalize_and_become_baseline(self):
        for day, percent in [("2026-12-23", .68), ("2026-12-24", .76)]:
            report = self.upload(day, sample_bytes(percent))
            report["draft"]["editorials"] = {
                ticket["key"]: {"pinned": True, "approved": False, "summary_vi": " ", "summary_jp": "",
                                "internal_note": "PRIVATE PM NOTE"}
                for ticket in report["draft"]["tickets"]
            }
            report = self.save(day, report)
            blocked = self.client.post(f"{self.root}/{day}/publish", json={"revision": report["revision"]})
            self.assertEqual(blocked.status_code, 400)
            self.assertIsNone(self.read(day)["published_at"])

            for edit in report["draft"]["editorials"].values():
                edit["approved"] = True
            self.save(day, report)
            published = self.publish(day)
            self.assertEqual(len(published["groups"]["confirm"]), len(report["draft"]["tickets"]))
            pending = next(ticket for ticket in published["groups"]["confirm"] if "JP:8568" in ticket["aliases"])
            self.assertFalse(pending["editorial"]["summary_vi"].strip())
            self.assertFalse(pending["editorial"]["summary_jp"].strip())
            self.assertEqual(pending["stages"][0]["percent"], round(percent * 100))
            self.assertNotIn("PRIVATE PM NOTE", json.dumps(published))
            self.assertEqual(self.client.get(f"{self.root}/{day}/presentation").json(), published)
            if day == "2026-12-24":
                self.assertEqual(published["baseline_date"], "2026-12-23")
                self.assertEqual(pending["stages"][0]["previous_percent"], 68)
                self.assertEqual(pending["stages"][0]["delta"], 8)

    def test_codex_background_failure_success_and_revision_binding(self):
        initial = self.upload("2026-12-24")
        with patch.object(settings, "daily_codex_command", "missing-codex"), patch.object(settings, "daily_codex_model", "test-model"), patch("app.modules.daily_report.analysis.subprocess.run", side_effect=FileNotFoundError):
            response = self.client.post(f"{self.root}/2026-12-24/analyze", json={"revision": initial["revision"]})
            self.assertEqual(response.status_code, 202, response.text)
        result = self.read("2026-12-24")
        self.assertEqual(result["jobs"][0]["status"], "failed")
        self.assertEqual(result["draft"], initial["draft"])
        ticket = initial["draft"]["tickets"][0]
        suggestion = {"ticket_key": ticket["key"], "ticket_codes": ticket["aliases"], "recommend_pin": True, "reason": "Quyết định VSJP", "evidence": ["Estimate!2: notes chờ VSJP"], "verify": [], "summary_vi": "Chờ quyết định", "summary_jp": "判断待ち", "next_step": "Hỏi VSJP"}

        def fake_cli(args, **kwargs):
            self.assertIn('"followups"', kwargs["input"])
            self.assertEqual(args[args.index("--sandbox") + 1], "read-only")
            Path(args[args.index("--output-last-message") + 1]).write_text(json.dumps({"suggestions": [suggestion]}), encoding="utf-8")
            return SimpleNamespace(returncode=0)

        with patch.object(settings, "daily_codex_command", "codex"), patch.object(settings, "daily_codex_model", "test-model"), patch("app.modules.daily_report.analysis.subprocess.run", side_effect=fake_cli):
            self.client.post(f"{self.root}/2026-12-24/analyze", json={"revision": initial["revision"]})
        result = self.read("2026-12-24")
        self.assertEqual(result["jobs"][0]["status"], "succeeded")
        self.assertFalse(result["jobs"][0]["stale"])
        self.assertEqual(result["draft"]["editorials"], {})  # Never auto-approve AI text
        updated = self.upload("2026-12-24", sample_bytes(0.9))
        self.assertTrue(updated["jobs"][0]["stale"])

    def test_local_codex_reuses_connection_without_server_config_and_validates_result(self):
        initial = self.upload("2026-12-24")
        ticket = initial["draft"]["tickets"][0]
        suggestion = {"ticket_key": ticket["key"], "ticket_codes": ticket["aliases"], "recommend_pin": True,
                      "reason": "Review", "evidence": ["Estimate!2"], "verify": [],
                      "summary_vi": "Kiểm tra", "summary_jp": "確認", "next_step": "Confirm"}
        with patch.object(settings, "daily_codex_command", ""), patch.object(settings, "daily_codex_model", ""), patch("app.modules.daily_report.router.execute_job") as server_cli:
            queued = self.client.post(f"{self.root}/2026-12-24/analyze", json={"revision": initial["revision"], "executor": "local"})
            self.assertEqual(queued.status_code, 202, queued.text)
            request = queued.json()
            self.assertIn('"followups"', request["prompt"])
            self.assertNotIn('"_executor"', request["prompt"])
            self.assertEqual(request["schema"]["properties"]["suggestions"]["type"], "array")
            server_cli.assert_not_called()
        job_id = request["job_id"]
        complete = f"{self.root}/2026-12-24/analysis/{job_id}/complete"
        self.assertEqual(self.read("2026-12-24")["jobs"][0]["executor"], "local")
        duplicate = self.client.post(f"{self.root}/2026-12-24/analyze", json={"revision": initial["revision"], "executor": "local"})
        self.assertEqual(duplicate.status_code, 409)
        invalid = {**suggestion, "ticket_codes": ["JP:999999999"]}
        self.assertEqual(self.client.post(complete, json={"status": "succeeded", "result": {"suggestions": [invalid]}}).status_code, 422)
        other = TestClient(self.harness.app)
        other.post("/api/auth/login", json={"username": "daily-member", "password": "DailyReport-test-123!"})
        self.assertEqual(other.post(complete, json={"status": "failed"}).status_code, 403)
        other.close()
        # Another editor cannot complete a job belonging to this account.
        editor = TestClient(self.harness.app)
        with self.harness.sessions() as db:
            from app.core.security import hash_password
            db.add(User(username="other-pm", password_hash=hash_password("DailyReport-test-123!"), role="pm"))
            db.commit()
        editor.post("/api/auth/login", json={"username": "other-pm", "password": "DailyReport-test-123!"})
        self.assertEqual(editor.post(complete, json={"status": "failed"}).status_code, 404)
        editor.close()
        updated = self.upload("2026-12-24", sample_bytes(0.9))
        self.assertEqual(self.client.post(complete, json={"status": "succeeded", "result": {"suggestions": [suggestion]}}).status_code, 200)
        result = self.read("2026-12-24")
        self.assertEqual(result["jobs"][0]["status"], "succeeded")
        self.assertTrue(result["jobs"][0]["stale"])
        self.assertEqual(result["draft"], updated["draft"])
        self.assertEqual(self.client.post(complete, json={"status": "failed"}).status_code, 200)
        self.assertEqual(self.read("2026-12-24")["jobs"][0]["status"], "succeeded")

    def test_local_codex_failure_does_not_change_report_and_server_jobs_reject_local_completion(self):
        initial = self.upload("2026-12-24")
        queued = self.client.post(f"{self.root}/2026-12-24/analyze", json={"revision": initial["revision"], "executor": "local"}).json()
        complete = f"{self.root}/2026-12-24/analysis/{queued['job_id']}/complete"
        self.assertEqual(self.client.post(complete, json={"status": "failed", "error": "timeout"}).status_code, 200)
        result = self.read("2026-12-24")
        self.assertEqual(result["jobs"][0]["status"], "failed")
        self.assertEqual(result["draft"], initial["draft"])
        with patch.object(settings, "daily_codex_command", "test-cli"), patch.object(settings, "daily_codex_model", "test-model"), patch("app.modules.daily_report.router.execute_job"):
            server = self.client.post(f"{self.root}/2026-12-24/analyze", json={"revision": initial["revision"]}).json()
        self.assertEqual(self.client.post(f"{self.root}/2026-12-24/analysis/{server['job_id']}/complete", json={"status": "failed"}).status_code, 404)

    def test_local_codex_specific_failures_are_saved_without_raw_cli_output(self):
        initial = self.upload("2026-12-24")
        for code, expected in [("model_unavailable", "Model đang chọn"), ("reasoning_unsupported", "Reasoning"), ("input_too_large", "giới hạn đầu vào")]:
            with self.subTest(code=code):
                queued = self.client.post(f"{self.root}/2026-12-24/analyze", json={"revision": initial["revision"], "executor": "local"}).json()
                completed = self.client.post(f"{self.root}/2026-12-24/analysis/{queued['job_id']}/complete", json={"status": "failed", "error": code})
                self.assertEqual(completed.status_code, 200, completed.text)
                report = self.read("2026-12-24")
                self.assertEqual(report["jobs"][0]["status"], "failed")
                self.assertIn(expected, report["jobs"][0]["error"])
                self.assertEqual(report["draft"], initial["draft"])

    def test_auth_permissions_and_revision_conflicts(self):
        guest = TestClient(self.harness.app)
        self.assertEqual(guest.get(f"{self.root}/config").status_code, 401)
        guest.post("/api/auth/login", json={"username": "daily-member", "password": "DailyReport-test-123!"})
        self.assertEqual(guest.get(f"{self.root}/config").status_code, 403)
        result = self.upload("2026-12-24")
        conflict = self.client.put(f"{self.root}/2026-12-24/draft", json={"revision": 0, "editorials": {}, "acknowledgements": {}})
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(self.read("2026-12-24")["revision"], result["revision"])

    def test_all_roles_can_view_shared_finalized_reports_but_not_drafts_or_mutations(self):
        report = self.upload("2026-12-24")
        key = report["draft"]["tickets"][0]["key"]
        report["draft"]["editorials"][key] = {"pinned": True, "approved": True, "summary_vi": "Nội dung chia sẻ đã duyệt", "internal_note": "PRIVATE PM NOTE"}
        self.save("2026-12-24", report)
        published = self.publish("2026-12-24")
        draft = self.upload("2026-12-25")
        self.upload("2026-12-24", sample_bytes(.95))
        config = self.client.get(f"{self.root}/config").json()
        followup = {"ticket_key": key, "question": "Question", "responsible": "VSJP", "status": "open", "outcome": ""}
        with self.harness.sessions() as db:
            db.add(Role(name="read-only-reviewer", permissions=[]))
            member_id = db.query(User).filter_by(username="daily-member").one().id
            db.commit()
        with TestClient(self.harness.app) as viewer:
            self.assertEqual(viewer.get(f"{self.root}/shared/history").status_code, 401)
            self.assertEqual(viewer.get(f"{self.root}/shared/{report['id']}/presentation").status_code, 401)
            viewer.post("/api/auth/login", json={"username": "daily-member", "password": "DailyReport-test-123!"})
            for role in ["dev", "qa", "read-only-reviewer"]:
                with self.subTest(role=role):
                    with self.harness.sessions() as db:
                        db.get(User, member_id).role = role
                        db.commit()
                    history = viewer.get(f"{self.root}/shared/history")
                    self.assertEqual(history.status_code, 200, history.text)
                    self.assertEqual([item["id"] for item in history.json()], [report["id"]])
                    self.assertEqual(history.json()[0]["author"]["username"], "daily-pm")
                    response = viewer.get(f"{self.root}/shared/{report['id']}/presentation")
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(response.json(), published)
                    self.assertNotIn("PRIVATE PM NOTE", response.text)
                    self.assertEqual(viewer.get(f"{self.root}/shared/{draft['id']}/presentation").status_code, 404)
                    for endpoint in ["config", "history", "2026-12-24", "2026-12-24/presentation", "sample-workbook"]:
                        self.assertEqual(viewer.get(f"{self.root}/{endpoint}").status_code, 403, endpoint)
                    requests = [
                        ("PUT", "config", config),
                        ("PUT", "2026-12-24/draft", {"revision": 0, "is_weekly": True, "editorials": {}, "acknowledgements": {}}),
                        *[("POST", f"2026-12-24/{action}", {"revision": 0}) for action in ["fetch", "publish", "analyze"]],
                        ("POST", "2026-12-24/followups", followup),
                        ("PUT", "2026-12-24/followups/1", followup),
                    ]
                    for method, endpoint, body in requests:
                        self.assertEqual(viewer.request(method, f"{self.root}/{endpoint}", json=body).status_code, 403, endpoint)
                    response = viewer.post(f"{self.root}/2026-12-24/upload", data={"revision": 0}, files={"file": ("estimate.xlsx", sample_bytes())})
                    self.assertEqual(response.status_code, 403)
        with self.harness.sessions() as db:
            self.assertEqual(db.query(DailyReport).filter_by(user_id=member_id).count(), 0)

    def test_pm_pa_roles_are_seeded_and_existing_permissions_are_preserved(self):
        roles = {role["name"]: role["permissions"] for role in self.client.get("/api/users/roles").json()["items"]}
        self.assertEqual(roles["pm"], ["daily_report"])
        self.assertEqual(roles["pa"], ["daily_report"])
        with self.harness.sessions() as db:
            db.get(Role, "pm").permissions = ["notes"]
            db.get(Role, "pa").permissions = []
            db.commit()
            self.assertEqual(role_permissions(db, "pm"), ["notes", "daily_report"])
            self.assertEqual(role_permissions(db, "pa"), ["daily_report"])
            ensure_default_roles(db)
            ensure_default_roles(db)
            self.assertEqual(db.get(Role, "pm").permissions, ["notes", "daily_report"])
            self.assertEqual(db.get(Role, "pa").permissions, ["daily_report"])
        for role in ["pm", "pa"]:
            updated = self.client.put(f"/api/users/roles/{role}", json={"name": role.upper(), "permissions": ["notes"]})
            self.assertEqual(updated.status_code, 200, updated.text)
            self.assertEqual(updated.json()["permissions"], ["notes", "daily_report"])

    def test_pm_and_pa_can_be_assigned_and_use_full_daily_report_workflow(self):
        for role in ["pm", "pa"]:
            with self.subTest(role=role):
                username = f"report-editor-{role}"
                created = self.client.post("/api/users", json={"username": username, "password": "DailyReport-test-123!", "role": "dev"})
                self.assertEqual(created.status_code, 200, created.text)
                assigned = self.client.put(f"/api/users/{created.json()['id']}/role", json={"role": role.upper()})
                self.assertEqual(assigned.status_code, 200, assigned.text)
                self.assertEqual(assigned.json()["role"], role)
                with TestClient(self.harness.app) as editor:
                    self.assertEqual(editor.post("/api/auth/login", json={"username": username, "password": "DailyReport-test-123!"}).status_code, 200)
                    self.assertEqual(editor.get("/api/auth/me").json()["user"]["permissions"], ["daily_report"])
                    self.assertEqual(editor.get("/api/users/roles").status_code, 403)
                    config = editor.get(f"{self.root}/config")
                    self.assertEqual(config.status_code, 200)
                    self.assertEqual(editor.put(f"{self.root}/config", json=config.json()).status_code, 200)
                    uploaded = editor.post(f"{self.root}/2026-12-25/upload", data={"revision": 0}, files={"file": ("estimate.xlsx", sample_bytes())})
                    self.assertEqual(uploaded.status_code, 200, uploaded.text)
                    report = uploaded.json()
                    key = report["draft"]["tickets"][0]["key"]
                    saved = editor.put(f"{self.root}/2026-12-25/draft", json={"revision": report["revision"], "editorials": {key: {"pinned": True, "approved": True, "summary_vi": f"Báo cáo của {role}", "summary_jp": f"{role}の報告"}}, "acknowledgements": {}})
                    self.assertEqual(saved.status_code, 200, saved.text)
                    followup = {"ticket_key": key, "question": "Xác nhận 40h?", "responsible": "VSJP", "status": "open", "outcome": ""}
                    follow = editor.post(f"{self.root}/2026-12-25/followups", json=followup)
                    self.assertEqual(follow.status_code, 201, follow.text)
                    followup.update(status="resolved", outcome="Đã xác nhận")
                    self.assertEqual(editor.put(f"{self.root}/2026-12-25/followups/{follow.json()['id']}", json=followup).status_code, 200)
                    revision = editor.get(f"{self.root}/2026-12-25").json()["revision"]
                    with patch.object(settings, "daily_codex_command", "test-only-no-provider"), patch.object(settings, "daily_codex_model", "test-only"), patch("app.modules.daily_report.router.execute_job"):
                        self.assertEqual(editor.post(f"{self.root}/2026-12-25/analyze", json={"revision": revision}).status_code, 202)
                    fetched = editor.post(f"{self.root}/2026-12-25/fetch", json={"revision": revision})
                    self.assertEqual(fetched.status_code, 200, fetched.text)
                    finalized = editor.post(f"{self.root}/2026-12-25/publish", json={"revision": fetched.json()["revision"]})
                    self.assertEqual(finalized.status_code, 200, finalized.text)
                    self.assertEqual(finalized.json()["groups"]["confirm"][0]["editorial"]["summary_vi"], f"Báo cáo của {role}")
                    self.assertEqual(editor.get(f"{self.root}/2026-12-25/presentation").json(), finalized.json())

    def test_backfilled_baseline_is_recomputed_before_finalize(self):
        first = self.upload("2026-12-24", sample_bytes(0.76))
        self.upload("2026-12-23", sample_bytes(0.68))
        self.publish("2026-12-23")
        response = self.client.post(f"{self.root}/2026-12-24/publish", json={"revision": first["revision"]})
        self.assertEqual(response.status_code, 409, response.text)
        refreshed = self.read("2026-12-24")
        self.assertEqual(refreshed["draft"]["baseline_date"], "2026-12-23")
        self.assertEqual(refreshed["draft"]["tickets"][0]["stages"][0]["delta"], 8)
        self.publish("2026-12-24")

    def test_followup_retains_ticket_codes_when_ticket_disappears_from_source(self):
        initial = self.upload("2026-12-23")
        key = initial["draft"]["tickets"][0]["key"]
        initial["draft"]["editorials"][key] = {"summary_vi": "Ghi chú PM cần giữ"}
        self.save("2026-12-23", initial)
        self.client.post(f"{self.root}/2026-12-23/followups", json={"ticket_key": key, "question": "Quyết định 40h", "responsible": "VSJP", "status": "open", "outcome": ""})
        later = self.upload("2026-12-24", workbook_with({"A2": "9999", "B2": "19999"}))
        followup = later["followups"][0]
        self.assertNotIn(key, [t["key"] for t in later["draft"]["tickets"]])
        self.assertEqual(followup["ticket_codes"], ["JP:8568", "VN:12001"])

    def test_saved_pm_notes_survive_ticket_disappearing_and_reappearing(self):
        initial = self.upload("2026-12-24")
        key = initial["draft"]["tickets"][0]["key"]
        initial["draft"]["editorials"][key] = {"summary_vi": "Giữ ghi chú của PM"}
        self.save("2026-12-24", initial)
        missing = self.upload("2026-12-24", workbook_with({"A2": "9999", "B2": "19999"}))
        self.assertEqual(missing["draft"]["editorials"][key]["summary_vi"], "Giữ ghi chú của PM")
        self.save("2026-12-24", missing)
        restored = self.upload("2026-12-24")
        self.assertEqual(restored["draft"]["editorials"][key]["summary_vi"], "Giữ ghi chú của PM")

    def test_blank_zero_percent_dates_multiple_codes_and_stable_partial_identifiers(self):
        result = self.upload("2026-12-23", workbook_with({"A2": "#8568 / VSJP 8570", "N2": datetime(2026, 12, 23), "O2": datetime(2026, 12, 24)}))
        first = result["draft"]["tickets"][0]
        self.assertEqual(first["aliases"], ["JP:8568", "JP:8570", "VN:12001"])
        self.assertNotEqual(first["actual_date"], first["push_date"])
        new_ticket = result["draft"]["tickets"][2]
        self.assertEqual(new_ticket["spent"], 0)
        self.assertIsNone(new_ticket["actual_date"])
        self.assertEqual(new_ticket["stages"][0]["percent"], 0)
        later = self.upload("2026-12-24", workbook_with({"A2": None}))
        self.assertEqual(later["draft"]["tickets"][0]["key"], first["key"])

    def test_config_invalid_mapping_preserves_draft_and_stage_rows_are_distinct(self):
        initial = self.upload("2026-12-24")
        config = default_config()
        config["sheets"][0]["sheet"] = "Missing"
        self.assertEqual(self.client.put(f"{self.root}/config", json=config).status_code, 200)
        result = self.upload("2026-12-24")
        self.assertEqual(result["draft"], initial["draft"])
        self.assertIn("Estimate", result["last_error"])
        config["sheets"][0]["columns"]["jp"] = "A1"
        self.assertEqual(self.client.put(f"{self.root}/config", json=config).status_code, 422)

    def test_newly_done_sorted_first_and_unapproved_editorial_never_presented(self):
        self.upload("2026-12-23", workbook_with({"E4": "Done", "F4": 1}))
        self.publish("2026-12-23")
        result = self.upload("2026-12-24", workbook_with({"E3": "Done", "H3": 1, "E4": "Done", "F4": 1}))
        key = result["draft"]["tickets"][0]["key"]
        result["draft"]["editorials"][key] = {"summary_vi": "UNAPPROVED SECRET", "approved": False}
        self.save("2026-12-24", result)
        result = self.publish("2026-12-24")
        self.assertEqual(result["groups"]["done"][0]["aliases"][0], "JP:8569")
        self.assertNotIn("UNAPPROVED SECRET", json.dumps(result))


class ReportGroupingTests(unittest.TestCase):
    def test_open_and_equivalent_statuses_are_not_started_regardless_of_progress(self):
        for status in ["Open", " OPEN ", "open", "New", "Not started", "未着手", "Chưa bắt đầu", "Chưa tiến hành"]:
            with self.subTest(status=status):
                ticket = {"status": status, "percent": 85}
                self.assertEqual(report_group(ticket, {}), "new")
                self.assertEqual(report_group(ticket, {"pinned": True}), "confirm")
                self.assertEqual(report_group(ticket, {"pinned": False}), "new")

    def test_group_order_priority_override_and_stable_in_group_order(self):
        statuses = ["Done", "New", "保留", "Testing", "Pending", "Closed", "In Progress", "Done"]
        tickets = [{"key": str(i), "aliases": [f"JP:{i}"], "status": status, "stages": [], "newly_done": i == 7}
                   for i, status in enumerate(statuses)]
        edits = {"0": {"pinned": True, "position": 2}, "4": {"pinned": True, "position": 1}}
        draft = {"report_date": "2026-12-24", "tickets": tickets, "editorials": edits}
        groups = presentation(draft)["groups"]
        self.assertEqual(list(groups), ["confirm", "active", "pending", "new", "done"])
        self.assertEqual([t["key"] for t in groups["confirm"]], ["4", "0"])
        self.assertEqual([t["key"] for t in groups["active"]], ["3", "6"])
        self.assertEqual([t["key"] for t in groups["pending"]], ["2"])
        self.assertEqual([t["key"] for t in groups["new"]], ["1"])
        self.assertEqual([t["key"] for t in groups["done"]], ["7", "5"])
        self.assertEqual(sum(map(len, groups.values())), len(tickets))
        # Source status and source order are never changed by priority selection.
        self.assertEqual(groups["confirm"][0]["status"], "Pending")
        self.assertEqual([t["key"] for t in draft["tickets"]], list(map(str, range(8))))
        edits["4"]["pinned"] = False
        edits["0"]["pinned"] = False
        groups = presentation(draft)["groups"]
        self.assertEqual(groups["confirm"], [])
        self.assertEqual([t["key"] for t in groups["pending"]], ["2", "4"])
        self.assertEqual([t["key"] for t in groups["done"]], ["7", "5", "0"])


class WorkbookTests(unittest.TestCase):
    def test_unformatted_fraction_mode_and_literal_percent_format(self):
        wb = load_workbook(BytesIO(sample_bytes()))
        wb.active["F2"].number_format = '0"%"'
        output = BytesIO(); wb.save(output)
        config = SourceConfig.model_validate(default_config())
        data, _ = read_workbook(output.getvalue(), config, {})
        self.assertEqual(data["tickets"][0]["stages"][0]["percent"], .68)
        config.percent_scale = "fraction"
        data, _ = read_workbook(output.getvalue(), config, {})
        self.assertEqual(data["tickets"][0]["stages"][0]["percent"], 68)

    def test_percent_format_unformatted_scale_and_missing_formula_cache(self):
        content = workbook_with({"F2": "=50+10", "G2": 0})
        result, _ = read_workbook(content, SourceConfig.model_validate(default_config()), {})
        self.assertIn("formula_cache", [i["code"] for i in result["issues"]])
        self.assertEqual(result["tickets"][0]["stages"][0]["percent"], 0)

    def test_ambiguous_identity_and_duplicate_stage_are_visible(self):
        config = SourceConfig.model_validate(default_config())
        result, aliases = read_workbook(sample_bytes(), config, {"JP:8568": "existing-A", "VN:12001": "existing-B"})
        self.assertIn("ambiguous_identity", [i["code"] for i in result["issues"]])
        self.assertNotIn("JP:8568", aliases)
        wb = load_workbook(BytesIO(sample_bytes()))
        ws = wb.active
        ws.append([c.value for c in ws[2]])
        output = BytesIO(); wb.save(output)
        result, _ = read_workbook(output.getvalue(), config, {})
        self.assertIn("ambiguous_stage", [i["code"] for i in result["issues"]])

    def test_long_form_and_stable_task_ids(self):
        wb = load_workbook(BytesIO(sample_bytes()))
        ws = wb.active
        ws.delete_rows(1, ws.max_row)
        ws.append(["JP", "Stage", "Task", "%", "Remain"])
        ws.append([8568, "開発", "dev-main", 68, 8])
        ws.append(["#8568", "チェック", "check-main", 50, 0])
        output = BytesIO(); wb.save(output)
        config = SourceConfig(sheets=[{"sheet": "Estimate", "columns": {"jp": "A", "stage": "B", "task_id": "C", "percent": "D", "remain": "E"}}], stage_names={"開発": "Dev", "チェック": "Checklist"})
        data, _ = read_workbook(output.getvalue(), config, {})
        self.assertEqual(len(data["tickets"]), 1)
        self.assertEqual([s["percent"] for s in data["tickets"][0]["stages"]], [68, 50])


if __name__ == "__main__":
    unittest.main()
