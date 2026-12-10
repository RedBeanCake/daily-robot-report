"""Use only alphaXiv's public MCP Hot Feed tool."""
import json

from .http_utils import SourceError, utc_now
from .resources import arxiv_identity, links_from_fields, text

URL = "https://api.alphaxiv.org/mcp/v1"
LIMIT = 200
PROTOCOL = "2025-03-26"
SUPPORTED = {PROTOCOL, "2025-06-18", "2025-11-25"}
FIELDS = {"project_url": "project", "github_url": "github_repository", "model_urls": "model",
          "dataset_urls": "dataset"}


def sse_message(body, request_id):
    data = []
    # A blank line completes an event. Ignore an unfinished trailing event.
    lines = body.decode("utf-8", errors="replace").split("\n")
    for line in lines[:-1]:
        line = line.rstrip("\r")
        if line.startswith("data:"):
            data.append(line[5:].lstrip())
        if not line and data:
            message = json.loads("\n".join(data))
            if isinstance(message, dict) and message.get("id") == request_id:
                return message
            data = []
    return None


def rpc_payload(body, headers, request_id):
    try:
        if "text/event-stream" in headers.get("Content-Type", ""):
            message = sse_message(body, request_id)
        else:
            message = json.loads(body)
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or message.get("id") != request_id:
            raise SourceError("invalid_payload")
        if "error" in message:
            raise SourceError("mcp_error")
        if not isinstance(message.get("result"), dict):
            raise SourceError("invalid_payload")
        return message["result"]
    except (UnicodeError, ValueError, RecursionError):
        raise SourceError("invalid_payload") from None


def call(http, method, params, headers, request_id=None):
    message = {"jsonrpc": "2.0", "method": method}
    if params is not None:
        message["params"] = params
    if request_id is not None:
        message["id"] = request_id
    # A failed POST can have changed server-side session state, so do not replay it.
    def complete_event(body):
        try:
            return sse_message(body, request_id) is not None
        except (ValueError, RecursionError):
            return False

    body, received = http.request(URL, method="POST", payload=message, headers=headers, retries=0,
                                  stop_when=complete_event if request_id is not None else None)
    if request_id is None:
        return None, received
    return rpc_payload(body, received, request_id), received


def parse_feed(result):
    if result.get("isError"):
        raise SourceError("mcp_tool_error")
    value = result.get("structuredContent")
    if value is None:
        content = result.get("content")
        if not isinstance(content, list):
            raise SourceError("invalid_payload")
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                try:
                    value = json.loads(block["text"])
                    break
                except (ValueError, TypeError, KeyError):
                    continue
    coverage_flags = ("nextCursor", "next_cursor", "hasMore", "has_more", "partial", "isPartial", "truncated")
    partial = any(container.get("complete") is False or container.get("status") == "partial"
                  or any(container.get(key) for key in coverage_flags)
                  for container in (result, value) if isinstance(container, dict))
    if isinstance(value, dict):
        for key in ("items", "papers", "results", "entries", "feed"):
            if key in value:
                value = value[key]
                break
    if not isinstance(value, list):
        raise SourceError("invalid_payload")
    return value, partial


def feed_items(result):
    return parse_feed(result)[0]


def collect(papers, http, *, strict_coverage=False):
    info = {"source_url": URL, "status": "skipped_missing_credentials", "hot_feed_status": "not_checked",
            "requested_limit": LIMIT, "actual_returned_count": None, "feed_window_days": 30,
            "authentication": "configured" if http.token else "missing", "entries": []}
    matched = {}
    outside = {}
    candidates = {p["id"] for p in papers}
    at = None
    coverage = {"feed_complete": None, "identity_complete": None, "unresolved_identity_count": None,
                "duplicate_identity_count": None, "absence_confirmed": False, "rank_comparable": False}
    if http.token:
        try:
            headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
            result, received = call(http, "initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                "clientInfo": {"name": "daily-robot-report-paper-signals", "version": "1"}}, headers, 1)
            version = result.get("protocolVersion")
            if version not in SUPPORTED or not isinstance(result.get("capabilities"), dict):
                raise SourceError("unsupported_mcp_protocol")
            headers["MCP-Protocol-Version"] = version
            if received.get("Mcp-Session-Id"):
                headers["Mcp-Session-Id"] = received["Mcp-Session-Id"]
            call(http, "notifications/initialized", None, headers)
            page_args = {}
            for page in range(3):
                tools, _ = call(http, "tools/list", page_args, headers, 2 + page)
                options = tools.get("tools")
                if not isinstance(options, list):
                    raise SourceError("invalid_payload")
                if any(isinstance(tool, dict) and tool.get("name") == "get_hot_feed" for tool in options):
                    break
                cursor = tools.get("nextCursor")
                if not isinstance(cursor, str) or not cursor:
                    raise SourceError("hot_feed_tool_unavailable")
                page_args = {"cursor": cursor}
            else:
                raise SourceError("hot_feed_tool_unavailable")
            result, _ = call(http, "tools/call", {"name": "get_hot_feed", "arguments": {"limit": LIMIT}}, headers, 5)
            items, incomplete_payload = parse_feed(result)
            at = utc_now()
            for position, entry in enumerate(items, 1):
                item = entry if isinstance(entry, dict) else {}
                raw_id = text(item.get("universal_paper_id"))
                kind = text(item.get("type"))
                explicitly_other = kind in {"blog", "link", "blog_post"}
                identity = arxiv_identity(raw_id) if not explicitly_other else None
                pid, version = identity or (None, None)
                status = ("matched" if pid in candidates else "external") if pid else (
                    "non_arxiv" if explicitly_other or (raw_id and raw_id.startswith(("http://", "https://")))
                    else "unverified_id"
                )
                links = links_from_fields(item, FIELDS, "alphaxiv_hot", at)
                observed = {"universal_paper_id": raw_id, "id": pid, "version": version, "type": kind,
                            "title": text(item.get("title")), "feed_position": position,
                            "hot_rank": position if pid else None, "status": status, "links": links,
                            "requested_limit": LIMIT, "actual_returned_count": len(items), "feed_window_days": 30,
                            "collected_at": at}
                info["entries"].append(observed)
                if pid:
                    (matched if pid in candidates else outside).setdefault(pid, observed)
            unresolved = sum(entry["status"] == "unverified_id" or (
                entry["status"] == "non_arxiv" and entry["type"] not in {"blog", "link", "blog_post"}
            ) for entry in info["entries"])
            duplicates = sum(entry["id"] is not None for entry in info["entries"]) - len(matched) - len(outside)
            coverage = {"feed_complete": not incomplete_payload, "identity_complete": unresolved == 0,
                        "unresolved_identity_count": unresolved, "duplicate_identity_count": duplicates,
                        "absence_confirmed": not (incomplete_payload or unresolved or duplicates),
                        "rank_comparable": not (incomplete_payload or duplicates)}
            partial = strict_coverage and not coverage["absence_confirmed"]
            feed_status = "partial" if partial else "success"
            info.update(status=feed_status, hot_feed_status=feed_status, actual_returned_count=len(items),
                        verified_arxiv_ids=len(matched) + len(outside), collected_at=at, protocol=headers["MCP-Protocol-Version"])
        except SourceError as error:
            info.update(status="error", hot_feed_status=error.status, error=error.status)
            if error.status in {"authentication_error", "permission_error"}:
                info["authentication"] = error.status

    if strict_coverage:
        info.update(coverage)
    results = {}
    for paper in papers:
        hit = matched.get(paper["id"], {})
        status = "not_in_feed" if info["status"] == "success" else "incomplete_feed" if info["status"] == "partial" else (
            "not_checked" if not http.token else "error"
        )
        results[paper["id"]] = {
            "universal_paper_id": None, "hot_rank": None, "feed_position": None, "links": [], **hit,
            "hot_feed_status": "found" if hit else status,
            "likes": None, "views": None, "comments_count": None,
            "collected_at": at, "feed_window_days": 30, "requested_limit": LIMIT,
            "actual_returned_count": info["actual_returned_count"],
        }
        if strict_coverage:
            results[paper["id"]].update(coverage, position_valid=bool(hit))
    return results, info, list(outside.values())
