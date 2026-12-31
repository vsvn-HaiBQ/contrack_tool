import re
from contextvars import ContextVar

from mcp.server.fastmcp.exceptions import ToolError
from starlette.datastructures import Headers

PROJECT_HEADERS = {"jp": "X-Redmine-JP-API-Key", "vn": "X-Redmine-VN-API-Key"}
KEY_FORMAT = re.compile(r"[!-~]{1,256}")
request_headers: ContextVar[Headers] = ContextVar("request_headers")


def redmine_key(project: str) -> str:
    name = PROJECT_HEADERS[project]
    headers = request_headers.get(None)
    values = headers.getlist(name) if headers is not None else []
    if not values:
        raise ToolError(f"Set {name} in your MCP client headers")
    if len(values) != 1 or "," in values[0] or not KEY_FORMAT.fullmatch(values[0]):
        raise ToolError(f"{name} must contain exactly one valid key")
    return values[0]
