"""CLI and Unix-socket client for the local Data Ontology Graph service.

Standard library only (plus ``data_ontology_graph.home``) so CLI startup stays fast.
Supports long Unix socket paths via ``chdir`` + basename connect, optional on-demand
``launchd`` auto-start, unwrapped ``result``/``error`` output with meaningful exit codes,
and MemEx-style stashing of oversized responses to temporary JSON files.
"""

from __future__ import annotations

import argparse
import json
import os
import plistlib
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Sequence

from data_ontology_graph.home import default_plist, default_socket

DEFAULT_STASH_THRESHOLD = 16_384
DEFAULT_AUTO_START_WAIT = 30.0
MAX_BATCH_SIZE = 50
_SUMMARY_SCALAR_KEYS = (
    "snapshot",
    "query",
    "normalized_query",
    "node_id",
    "identity_id",
    "name",
    "source_identity_id",
    "target_identity_id",
    "edge_id",
    "detail",
    "filtered",
    "threshold",
    "detail_omitted",
    "column_count",
    "entity_definition_count",
    "dataset_count",
    "primary_definition_count",
    "qualifying_definition_count",
    "edge_count",
    "fan_out_count",
    "related_entity_count",
    "link_count",
    "link_threshold",
    "distinct_link_count",
    "links_omitted",
    "total",
    "total_is_lower_bound",
    "tie_group_count",
    "truncated",
)
_SUMMARY_BLOCK_KEYS = ("filter_report", "relaxations")


def _send_payload(socket_path: Path, payload: object) -> Any:
    """Send one newline-terminated JSON-RPC 2.0 payload (object or batch array) and parse the reply."""
    resolved = Path(socket_path).expanduser().resolve()
    encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8") + b"\n"
    previous_cwd = os.getcwd()
    os.chdir(resolved.parent)
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.connect(resolved.name)
            connection.sendall(encoded)
            response = _receive_line(connection)
    finally:
        os.chdir(previous_cwd)
    return json.loads(response)


def call(socket_path: Path, method: str, params: dict[str, Any], request_id: object = 1) -> Any:
    """Send one JSON-RPC 2.0 request over a Unix-domain socket and return the parsed envelope."""
    request = {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": method,
        "params": params,
    }
    return _send_payload(socket_path, request)


def call_batch(
    socket_path: Path,
    requests: Sequence[tuple[str, dict[str, Any]] | dict[str, Any]],
) -> Any:
    """Send an ordered JSON-RPC 2.0 batch over a Unix-domain socket and return the parsed response."""
    batch: list[dict[str, Any]] = []
    for index, item in enumerate(requests, start=1):
        if isinstance(item, dict):
            method = normalize_method(str(item["method"]))
            params = item.get("params", {})
            request_id = item.get("id", index)
        else:
            raw_method, params = item
            method = normalize_method(raw_method)
            request_id = index
        batch.append(
            {
                "jsonrpc": "2.0",
                "id": request_id,
                "method": method,
                "params": params,
            }
        )
    return _send_payload(socket_path, batch)


def _receive_line(connection: socket.socket) -> bytes:
    chunks: list[bytes] = []
    while True:
        chunk = connection.recv(64 * 1024)
        if not chunk:
            raise ConnectionError("graph service closed before returning a response")
        newline = chunk.find(b"\n")
        if newline != -1:
            chunks.append(chunk[:newline])
            return b"".join(chunks)
        chunks.append(chunk)


def normalize_method(method: str) -> str:
    stripped = method.strip()
    if not stripped:
        raise ValueError("method must be a nonempty string")
    return stripped if stripped.startswith("graph.") else f"graph.{stripped}"


def summarize_result(method: str, result: Any) -> dict[str, Any]:
    """Build a compact control summary for a stashed graph API response."""
    if not isinstance(result, dict):
        return {"type": type(result).__name__}
    summary: dict[str, Any] = {}
    for key in _SUMMARY_SCALAR_KEYS:
        if key in result:
            summary[key] = result[key]
    for key in _SUMMARY_BLOCK_KEYS:
        if key in result:
            summary[key] = result[key]
    if "groups" in result and isinstance(result["groups"], list):
        if result["groups"] and isinstance(result["groups"][0], dict) and "kind" in result["groups"][0]:
            summary["groups"] = [
                {
                    "kind": group.get("kind"),
                    "subject_count": len(group.get("subject_rows") or ()),
                    "match_count": len(group.get("match_rows") or ()),
                    "truncated": group.get("truncated"),
                }
                for group in result["groups"]
                if isinstance(group, dict)
            ]
        else:
            summary["returned_groups"] = len(result["groups"])
    if "summary" in result and isinstance(result["summary"], list):
        summary["returned_summary"] = len(result["summary"])
    if "results" in result and isinstance(result["results"], list):
        summary["returned_results"] = len(result["results"])
    if "datasets" in result:
        datasets = result["datasets"]
        if isinstance(datasets, dict) and "rows" in datasets:
            summary["returned_datasets"] = len(datasets["rows"])
        elif isinstance(datasets, list):
            summary["returned_datasets"] = len(datasets)
    if "columns" in result and isinstance(result["columns"], list):
        summary["returned_columns"] = len(result["columns"])
    if "entity_definitions" in result and isinstance(result["entity_definitions"], list):
        summary["returned_entity_definitions"] = len(result["entity_definitions"])
    summary["top_level_keys"] = list(result.keys())
    return summary


def stash_payload(method: str, response: dict[str, Any], stash_dir: Path) -> Path:
    """Write the exact unwrapped response JSON to an owner-only temporary file."""
    stash_dir.mkdir(parents=True, exist_ok=True)
    try:
        stash_dir.chmod(0o700)
    except OSError:
        pass
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    short_method = method.removeprefix("graph.").replace("/", "_")
    prefix = f"{stamp}-{short_method}-"
    fd, raw_path = tempfile.mkstemp(prefix=prefix, suffix=".json", dir=str(stash_dir))
    path = Path(raw_path)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(response, indent=2, ensure_ascii=False) + "\n")
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return path


def _try_auto_start(socket_path: Path, wait_seconds: float) -> bool:
    """Start the user-owned launchd job when the default service-home plist is configured."""
    plist = default_plist()
    if not plist.exists():
        return False
    try:
        payload = plistlib.loads(plist.read_bytes())
        label = payload["Label"]
        arguments = payload["ProgramArguments"]
        configured_socket = Path(arguments[arguments.index("--socket") + 1]).expanduser().resolve()
    except (OSError, KeyError, ValueError, plistlib.InvalidFileException):
        return False
    if configured_socket != socket_path.expanduser().resolve():
        return False
    domain = f"gui/{os.getuid()}"
    service_target = f"{domain}/{label}"
    try:
        probe_job = subprocess.run(
            ["launchctl", "print", service_target],
            check=False,
            capture_output=True,
            text=True,
        )
        if probe_job.returncode == 0:
            subprocess.run(["launchctl", "kickstart", service_target], check=True, capture_output=True, text=True)
        else:
            subprocess.run(["launchctl", "bootstrap", domain, str(plist.resolve())], check=True, capture_output=True, text=True)
    except (OSError, subprocess.CalledProcessError):
        return False
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        try:
            answer = call(socket_path, "graph.snapshot_info", {})
            if "result" in answer:
                return True
        except (OSError, ValueError):
            time.sleep(0.2)
    return False


def _read_raw_json(positional: str | None, flag: str | None, default: str | None = "{}") -> str:
    if positional is not None and flag is not None:
        raise ValueError("supply parameters either positionally or via --params, not both")
    raw = positional if positional is not None else (flag if flag is not None else default)
    if raw is None:
        raise ValueError("batch requires a JSON array of request items (or '-' for stdin)")
    if raw == "-":
        return sys.stdin.read()
    return raw


def _parse_params(positional: str | None, flag: str | None) -> dict[str, Any]:
    parsed = json.loads(_read_raw_json(positional, flag, default="{}"))
    if not isinstance(parsed, dict):
        raise ValueError("params must decode to a JSON object")
    return parsed


def _parse_batch_items(positional: str | None, flag: str | None) -> list[tuple[str, dict[str, Any]]]:
    parsed = json.loads(_read_raw_json(positional, flag, default=None))
    if not isinstance(parsed, list):
        raise ValueError("batch input must decode to a JSON array")
    if not parsed:
        raise ValueError("batch array must not be empty")
    if len(parsed) > MAX_BATCH_SIZE:
        raise ValueError(f"batch size exceeds maximum of {MAX_BATCH_SIZE}")
    items: list[tuple[str, dict[str, Any]]] = []
    for index, entry in enumerate(parsed):
        if not isinstance(entry, dict):
            raise ValueError(f"batch item {index} must be a JSON object")
        unexpected = set(entry) - {"method", "params"}
        if unexpected:
            raise ValueError(f"batch item {index} has unexpected keys: {sorted(unexpected)}")
        raw_method = entry.get("method")
        if not isinstance(raw_method, str):
            raise ValueError(f"batch item {index} requires a string method")
        method = normalize_method(raw_method)
        params = entry.get("params", {})
        if not isinstance(params, dict):
            raise ValueError(f"batch item {index} params must be a JSON object")
        items.append((method, params))
    return items


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Call the local Data Ontology Graph service")
    parser.add_argument(
        "method",
        help="Graph RPC method name (`graph.` prefix optional), or `batch` for an ordered batch array",
    )
    parser.add_argument(
        "params_positional",
        nargs="?",
        default=None,
        help="JSON object of method parameters (or JSON array / '-' for stdin when method is `batch`)",
    )
    parser.add_argument(
        "--params",
        dest="params_flag",
        default=None,
        help="JSON object of method parameters (or JSON array / '-' for stdin when method is `batch`)",
    )
    parser.add_argument(
        "--socket",
        type=Path,
        default=None,
        help="Service socket (default: $DOG_SOCKET or ~/.data-ontology-graph/graph.sock)",
    )
    parser.add_argument(
        "--inline",
        action="store_true",
        help="Always print the full JSON response inline without stashing",
    )
    parser.add_argument(
        "--stash-threshold",
        type=int,
        default=DEFAULT_STASH_THRESHOLD,
        help=f"Stash responses larger than this many bytes (0 disables; default {DEFAULT_STASH_THRESHOLD})",
    )
    parser.add_argument(
        "--stash-dir",
        type=Path,
        default=None,
        help="Directory for stashed large responses (default: $TMPDIR/dog-responses)",
    )
    auto_group = parser.add_mutually_exclusive_group()
    auto_group.add_argument(
        "--auto-start",
        dest="auto_start",
        action="store_true",
        default=None,
        help="Start the local launchd daemon automatically if the socket is not listening",
    )
    auto_group.add_argument(
        "--no-auto-start",
        dest="auto_start",
        action="store_false",
        help="Do not attempt to start the local launchd daemon on connection failure",
    )
    parser.add_argument(
        "--wait",
        type=float,
        default=DEFAULT_AUTO_START_WAIT,
        help="Seconds to wait for auto-start readiness",
    )
    return parser


def _invoke_with_auto_start(
    socket_path: Path,
    should_auto_start: bool,
    wait_seconds: float,
    invoke: Any,
) -> tuple[Any, str | None]:
    try:
        return invoke(), None
    except (FileNotFoundError, ConnectionRefusedError) as error:
        if should_auto_start and _try_auto_start(socket_path, wait_seconds):
            try:
                return invoke(), None
            except (OSError, ValueError) as retry_error:
                return None, str(retry_error)
        return None, str(error)
    except (OSError, ValueError) as error:
        return None, str(error)


def _summarize_batch_item(item: dict[str, Any]) -> dict[str, Any]:
    encoded = len(json.dumps(item, indent=2, ensure_ascii=False).encode("utf-8"))
    summary_entry: dict[str, Any] = {
        "index": item["index"],
        "method": item["method"],
        "bytes": encoded,
    }
    if "error" in item:
        summary_entry["error"] = item["error"]
    else:
        summary_entry["summary"] = summarize_result(item["method"], item.get("result"))
    return summary_entry


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2
    is_batch = args.method.strip() == "batch"
    try:
        if args.stash_threshold < 0:
            raise ValueError("--stash-threshold must be non-negative")
        if is_batch:
            batch_items = _parse_batch_items(args.params_positional, args.params_flag)
            method = "batch"
            params: dict[str, Any] = {}
        else:
            method = normalize_method(args.method)
            params = _parse_params(args.params_positional, args.params_flag)
            batch_items = []
    except (ValueError, json.JSONDecodeError) as error:
        print(json.dumps({"error": {"message": str(error)}}, ensure_ascii=False))
        return 2

    explicit_socket = args.socket is not None or bool(os.environ.get("DOG_SOCKET"))
    socket_path = (args.socket or default_socket()).expanduser().resolve()
    should_auto_start = (not explicit_socket) if args.auto_start is None else args.auto_start

    if is_batch:
        envelopes, error_message = _invoke_with_auto_start(
            socket_path,
            should_auto_start,
            args.wait,
            lambda: call_batch(socket_path, batch_items),
        )
        if error_message is not None:
            print(json.dumps({"error": {"message": error_message}}, ensure_ascii=False))
            return 1
        if isinstance(envelopes, dict) and "error" in envelopes:
            print(json.dumps({"error": envelopes["error"]}, indent=2, ensure_ascii=False))
            return 1
        if not isinstance(envelopes, list) or len(envelopes) != len(batch_items):
            print(
                json.dumps(
                    {"error": {"message": "Malformed batch response from service"}},
                    ensure_ascii=False,
                )
            )
            return 1
        unwrapped_items: list[dict[str, Any]] = []
        for idx, ((item_method, _), envelope) in enumerate(zip(batch_items, envelopes)):
            entry: dict[str, Any] = {"index": idx, "method": item_method}
            if isinstance(envelope, dict) and "result" in envelope:
                entry["result"] = envelope["result"]
            elif isinstance(envelope, dict) and "error" in envelope:
                entry["error"] = envelope["error"]
            else:
                entry["error"] = {"message": "Malformed response item from service"}
            unwrapped_items.append(entry)
        response: dict[str, Any] = {"items": unwrapped_items}
        rendered = json.dumps(response, indent=2, ensure_ascii=False)
        encoded_bytes = len(rendered.encode("utf-8"))
        if not args.inline and args.stash_threshold > 0 and encoded_bytes > args.stash_threshold:
            stash_dir = args.stash_dir or (Path(tempfile.gettempdir()) / "dog-responses")
            stashed_path = stash_payload("batch", response, stash_dir)
            pointer = {
                "stashed": True,
                "path": str(stashed_path),
                "bytes": encoded_bytes,
                "method": "batch",
                "item_count": len(unwrapped_items),
                "error_count": sum(1 for item in unwrapped_items if "error" in item),
                "items": [_summarize_batch_item(item) for item in unwrapped_items],
            }
            print(json.dumps(pointer, indent=2, ensure_ascii=False))
            return 0
        print(rendered)
        return 0

    envelope, error_message = _invoke_with_auto_start(
        socket_path,
        should_auto_start,
        args.wait,
        lambda: call(socket_path, method, params),
    )
    if error_message is not None:
        print(json.dumps({"error": {"message": error_message}}, ensure_ascii=False))
        return 1

    response = {key: envelope[key] for key in ("result", "error") if key in envelope}
    if "error" in response:
        print(json.dumps(response, indent=2, ensure_ascii=False))
        return 1

    rendered = json.dumps(response, indent=2, ensure_ascii=False)
    encoded_bytes = len(rendered.encode("utf-8"))
    if not args.inline and args.stash_threshold > 0 and encoded_bytes > args.stash_threshold:
        stash_dir = args.stash_dir or (Path(tempfile.gettempdir()) / "dog-responses")
        stashed_path = stash_payload(method, response, stash_dir)
        pointer = {
            "stashed": True,
            "path": str(stashed_path),
            "bytes": encoded_bytes,
            "method": method,
            "summary": summarize_result(method, response.get("result")),
        }
        print(json.dumps(pointer, indent=2, ensure_ascii=False))
        return 0

    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
