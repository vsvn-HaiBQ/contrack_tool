import json
import unittest
from unittest.mock import patch

import httpx
from starlette.testclient import TestClient

from service.server import create_app
from service.tools import matches_jp_code


class ServiceTest(unittest.TestCase):
    def setUp(self):
        app = create_app()
        self.client = self.enterContext(TestClient(app, base_url="http://10.166.136.7:8010"))
        self.calls = []
        self.vn_titles = ["#7824: Example", "BUG_78240"]
        self.real_client = httpx.Client
        self.enterContext(patch("service.projects.httpx.Client", side_effect=self.mock_client))

    def mock_client(self, **kwargs):
        return self.real_client(**kwargs, transport=httpx.MockTransport(self.redmine))

    def redmine(self, request):
        self.calls.append(request)
        host = request.url.host
        vn = host.startswith("vsvn_redmine")
        project_id = 20 if vn else 10
        slug = "ct_contrack" if vn else "w-scms"
        path = request.url.path
        if path == f"/projects/{slug}.json":
            return httpx.Response(200, json={"project": {"id": project_id, "identifier": slug}})
        if path == "/issues.json" and request.method == "GET":
            offset = int(request.url.params["offset"])
            self.assertEqual(request.url.params["project_id"], "20")
            self.assertEqual(request.url.params["subproject_id"], "!*")
            self.assertEqual(request.url.params["op[status_id]"], "*")
            self.assertEqual(request.url.params["op[subproject_id]"], "!*")
            self.assertIn("status_id", request.url.params.get_list("f[]"))
            return httpx.Response(200, json={
                "total_count": len(self.vn_titles), "issues": [{
                    "id": 100 + offset, "project": {"id": project_id},
                    "subject": self.vn_titles[offset],
                }] if offset < len(self.vn_titles) else [],
            })
        if path == "/issues/100.json" and request.method == "PUT":
            self.assertTrue(vn)
            if request.headers["x-redmine-api-key"] == "read-only-vn-key":
                return httpx.Response(403)
            self.assertEqual(json.loads(request.content), {"issue": {"notes": "Test"}})
            return httpx.Response(204)
        if path == "/issues.json" and request.method == "POST":
            self.assertTrue(vn)
            return httpx.Response(201, json={"issue": {"id": 400}})
        if path == "/issues/100/relations.json" and request.method == "POST":
            self.assertTrue(vn)
            return httpx.Response(201)
        if path in ("/issues/100.json", "/issues/101.json", "/issues/7824.json"):
            issue_id = int(path.split("/")[-1].split(".")[0])
            return httpx.Response(200, json={"issue": {
                "id": issue_id, "project": {"id": project_id},
                "subject": self.vn_titles[1 if issue_id == 101 else 0], "journals": [],
            }})
        self.fail(f"Unexpected mock request: {request.method} {request.url}")

    def rpc(self, method, params=None, who="reader"):
        headers = {"Accept": "application/json, text/event-stream"}
        if who == "reader":
            headers["X-Redmine-JP-API-Key"] = "reader-jp-key"
        elif who == "writer":
            headers["X-Redmine-VN-API-Key"] = "writer-vn-key"
        elif isinstance(who, dict):
            headers.update(who)
        return self.client.post("/mcp", headers=headers, json={
            "jsonrpc": "2.0", "id": 1, "method": method, "params": params or {},
        })

    def tool(self, name, arguments, who="reader"):
        response = self.rpc("tools/call", {"name": name, "arguments": arguments}, who)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["result"]

    def test_discovery_is_public_but_issue_access_requires_a_key(self):
        self.assertEqual(self.client.get("/healthz").text, "ok")
        self.assertEqual(self.rpc("tools/list", who=None).status_code, 200)
        result = self.tool("get_issue", {"project": "jp", "issue_id": 7824}, None)
        self.assertTrue(result["isError"])
        self.assertEqual(self.calls, [])

    def test_rejects_untrusted_hosts_and_browser_origins(self):
        self.assertEqual(self.rpc("tools/list", who={"Host": "untrusted.test"}).status_code, 421)
        self.assertEqual(self.rpc("tools/list", who={"Origin": "http://untrusted.test"}).status_code, 403)
        self.assertEqual(self.rpc("tools/list", who={"Host": "localhost:8010"}).status_code, 200)

    def test_initialize_and_list_all_tools(self):
        response = self.rpc("initialize", {
            "protocolVersion": "2025-11-25", "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        }, who=None)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("JP supplies", response.json()["result"]["instructions"])
        response = self.rpc("tools/list")
        self.assertEqual({item["name"] for item in response.json()["result"]["tools"]}, {
            "list_issues", "search_issues", "get_issue", "get_issue_tree", "find_vn_by_jp",
            "list_members", "get_issue_metadata", "create_vn_issue", "update_vn_issue",
            "comment_vn_issue", "create_vn_subtask", "relate_vn_issues",
        })

    def test_personal_keys_and_exact_matches_across_pages(self):
        issue = self.tool("get_issue", {"project": "jp", "issue_id": 7824})
        self.assertEqual(issue["structuredContent"]["project"], "jp")
        result = self.tool("find_vn_by_jp", {"jp_issue_id": 7824}, {
            "X-Redmine-JP-API-Key": "reader-jp-key", "X-Redmine-VN-API-Key": "writer-vn-key",
        })
        self.assertEqual([row["id"] for row in result["structuredContent"]["issues"]], [100])
        self.assertEqual([req.headers["x-redmine-api-key"] for req in self.calls], [
            "reader-jp-key", "reader-jp-key", "writer-vn-key", "writer-vn-key", "writer-vn-key",
        ])

    def test_missing_vn_key_and_ambiguous_write_never_modify_redmine(self):
        args = {"target": {"jp_issue_id": 7824}, "notes": "Test"}
        self.assertTrue(self.tool("comment_vn_issue", args)["isError"])
        self.assertEqual(self.calls, [])
        self.vn_titles[1] = "_7824 Another issue"
        result = self.tool("comment_vn_issue", args, "writer")
        self.assertEqual(result["structuredContent"]["status"], "selection_required")
        self.assertFalse(any(request.method != "GET" for request in self.calls))

    def test_one_match_writes_only_vn_and_once(self):
        args = {"target": {"jp_issue_id": 7824}, "notes": "Test"}
        result = self.tool("comment_vn_issue", args, "writer")
        self.assertEqual(result["structuredContent"]["issue_id"], 100)
        writes = [request for request in self.calls if request.method != "GET"]
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0].headers["x-redmine-api-key"], "writer-vn-key")

    def test_no_match_never_creates_an_issue(self):
        result = self.tool("comment_vn_issue", {"target": {"jp_issue_id": 111}, "notes": "Test"}, "writer")
        self.assertEqual(result["structuredContent"]["status"], "no_vn_match")
        self.assertFalse(any(request.method != "GET" for request in self.calls))

    def test_combined_header_values_rejected_without_outbound_requests(self):
        result = self.tool("get_issue", {"project": "jp", "issue_id": 7824}, {
            "X-Redmine-JP-API-Key": "first-key,second-key",
        })
        self.assertTrue(result["isError"])
        self.assertEqual(self.calls, [])

    def test_vn_write_permission_is_checked_by_redmine(self):
        result = self.tool("comment_vn_issue", {"target": {"jp_issue_id": 7824}, "notes": "Test"}, {
            "X-Redmine-VN-API-Key": "read-only-vn-key",
        })
        self.assertTrue(result["isError"])
        self.assertIn("Redmine denied permission", result["content"][0]["text"])
        self.assertEqual([req.method for req in self.calls].count("PUT"), 1)

    def test_subtask_and_relation_write_scoped_payloads(self):
        self.vn_titles[1] = "#2222: Second issue"
        target = {"jp_issue_id": 7824}
        subtask = self.tool("create_vn_subtask", {"parent": target, "fields": {"subject": "Test"}}, "writer")
        relation = self.tool(
            "relate_vn_issues", {"source": target, "destination": {"jp_issue_id": 2222}}, "writer",
        )
        self.assertEqual(subtask["structuredContent"]["issue_id"], 400)
        self.assertEqual(relation["structuredContent"]["status"], "related")
        self.assertEqual([json.loads(req.content) for req in self.calls if req.method == "POST"], [
            {"issue": {"subject": "Test", "parent_issue_id": 100, "project_id": 20}},
            {"relation": {"issue_to_id": 101, "relation_type": "relates"}},
        ])

    def test_complete_number_must_fit_first_fifteen_characters(self):
        for title in ("7824.", "#7824", "_7824", "JP7824", "不具合7824対応", "x" * 11 + "7824"):
            self.assertTrue(matches_jp_code(title, 7824), title)
        for title in ("17824", "78240", "x" * 12 + "7824", "x" * 11 + "78240"):
            self.assertFalse(matches_jp_code(title, 7824), title)
