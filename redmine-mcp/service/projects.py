from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Literal

import httpx
from mcp.server.fastmcp.exceptions import ToolError

from service.credentials import redmine_key

Project = Literal["jp", "vn"]
PROJECTS = {
    "jp": ("https://contrack-redmine.japaneast.cloudapp.azure.com", "w-scms"),
    "vn": ("https://vsvn_redmine.az.veriserve-vietnam.com", "ct_contrack"),
}


@dataclass
class ProjectClient:
    project: Project
    host: str
    http: httpx.Client
    project_id: int = 0

    def request(self, path: str, *, method: str = "GET", **kwargs: Any) -> dict[str, Any]:
        if method != "GET" and self.project != "vn":
            raise ToolError("JP is read-only")
        try:
            response = self.http.request(method, path, **kwargs)
            response.raise_for_status()
            payload = response.json() if response.content else {}
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            message = {
                401: "Check your personal Redmine API key in ConTrack Settings",
                403: "Redmine denied permission",
                404: "Not found in the configured Redmine project",
                422: "Redmine rejected the fields or workflow; check required fields and allowed values",
                429: "Redmine rate limit reached",
            }.get(code, "Unexpected Redmine response")
            if method != "GET" and code >= 500:
                message += "; verify the result in Redmine before retrying"
            raise ToolError(f"{message} (HTTP {code})") from None
        except (httpx.RequestError, ValueError):
            if method != "GET":
                raise ToolError("Write result unknown; verify it in Redmine before retrying") from None
            raise ToolError("Could not read a valid response from Redmine") from None
        if not isinstance(payload, dict):
            raise ToolError("Unexpected Redmine response format")
        return payload

    def issue(self, issue_id: int, include: str | None = None) -> dict[str, Any]:
        params = {"include": include} if include else {}
        issue = self.request(f"/issues/{issue_id}.json", params=params).get("issue") or {}
        if not self.contains(issue):
            raise ToolError("Issue not found in the configured project")
        return issue

    def contains(self, issue: dict[str, Any]) -> bool:
        return (issue.get("project") or {}).get("id") == self.project_id

    def issue_page(self, **params: Any) -> dict[str, Any]:
        return self.request("/issues.json", params={
            **params, "project_id": self.project_id, "subproject_id": "!*",
        })

    def text_matches(
        self, field: Literal["subject", "description"], query: str, parent_id: int | None = None,
    ) -> Iterator[dict[str, Any]]:
        # Redmine ignores short-form filters once f[] is supplied.
        fields = [field, "project_id", "subproject_id", "status_id"]
        params: dict[str, Any] = {
            "set_filter": 1, "f[]": fields, f"op[{field}]": "~", f"v[{field}][]": query,
            "op[project_id]": "=", "v[project_id][]": self.project_id,
            "op[subproject_id]": "!*", "op[status_id]": "*",
        }
        if parent_id is not None:
            fields.append("parent_id")
            params.update({"op[parent_id]": "=", "v[parent_id][]": parent_id})
        return self.pages("/issues.json", "issues", sort="id", **params)

    def pages(self, path: str, key: str, **params: Any) -> Iterator[dict[str, Any]]:
        offset = 0
        while offset < 10000:
            payload = self.issue_page(offset=offset, limit=100, **params) if path == "/issues.json" else (
                self.request(path, params={**params, "offset": offset, "limit": 100})
            )
            rows = payload.get(key)
            total = payload.get("total_count")
            if not isinstance(rows, list) or not isinstance(total, int):
                raise ToolError("Unexpected Redmine pagination response")
            yield from rows
            offset += len(rows)
            if offset >= total:
                return
            if not rows:
                break
        raise ToolError("Redmine results are incomplete; narrow the search before continuing")


@contextmanager
def project_client(project: Project, *, write: bool = False) -> Iterator[ProjectClient]:
    if write and project != "vn":
        raise ToolError("JP is read-only")
    key = redmine_key(project)
    host, slug = PROJECTS[project]
    with httpx.Client(
        base_url=host, headers={"X-Redmine-API-Key": key}, timeout=20.0,
        follow_redirects=False, verify=True, trust_env=False,
    ) as http:
        client = ProjectClient(project, host, http)
        record = client.request(f"/projects/{slug}.json").get("project") or {}
        if record.get("identifier") != slug or not isinstance(record.get("id"), int) or record["id"] <= 0:
            raise ToolError("Redmine did not return the configured project")
        client.project_id = record["id"]
        yield client
