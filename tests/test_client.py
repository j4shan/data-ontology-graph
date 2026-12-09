"""Unit tests for the unified `data-ontology-graph-client` CLI."""

from __future__ import annotations

import asyncio
import io
import json
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from data_ontology_graph.rpc import client
from data_ontology_graph.rpc.protocol import MAX_BATCH_SIZE, JsonRpcDispatcher
from data_ontology_graph.rpc.server import GraphUnixServer
from data_ontology_graph.service.read import GraphReadService
from testkit import snapshot_of
from testkit.rpc import temporary_socket_path

LOAN = "sqlite:lending.loan"


@pytest.fixture
def graph_transport(monkeypatch):
    dispatcher = JsonRpcDispatcher(GraphReadService(snapshot_of()))
    calls = []

    def fake_call(socket_path: Path, method: str, params: dict, request_id: object = 1):
        calls.append((socket_path, method, params))
        return dispatcher.dispatch({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})

    def fake_call_batch(socket_path: Path, requests):
        calls.append((socket_path, "batch", list(requests)))
        batch = [
            {"jsonrpc": "2.0", "id": idx, "method": method, "params": params}
            for idx, (method, params) in enumerate(requests, start=1)
        ]
        return dispatcher.dispatch(batch)

    monkeypatch.setattr(client, "call", fake_call)
    monkeypatch.setattr(client, "call_batch", fake_call_batch)
    return calls


def test_importing_client_does_not_import_heavy_runtime_dependencies() -> None:
    probe = (
        "import sys; "
        "import data_ontology_graph.rpc.client; "
        "heavy = [m for m in ('pydantic', 'marisa_trie', 'yaml') if m in sys.modules]; "
        "assert not heavy, heavy"
    )
    completed = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=False)
    assert completed.returncode == 0, completed.stderr


def test_positional_and_flag_params_and_optional_graph_prefix(graph_transport, capsys) -> None:
    assert client.main(["snapshot_info", "--inline"]) == 0
    out1 = json.loads(capsys.readouterr().out)
    assert out1["result"]["api_version"] == "1"
    assert graph_transport[-1][1] == "graph.snapshot_info"

    assert client.main(["search", '{"query":"loan"}', "--inline"]) == 0
    out2 = json.loads(capsys.readouterr().out)
    assert "groups" in out2["result"]

    assert client.main(["graph.get_dataset", "--params", json.dumps({"node_id": LOAN}), "--inline"]) == 0
    out3 = json.loads(capsys.readouterr().out)
    assert out3["result"]["node_id"] == LOAN


@pytest.mark.parametrize(
    "argv",
    [
        ["search", "[]"],
        ["search", "{broken"],
        ["search", "{}", "--params", "{}"],
        ["   "],
        ["snapshot_info", "--stash-threshold", "-1"],
    ],
)
def test_invalid_local_input_exits_2_without_calling_service(monkeypatch, capsys, argv: list[str]) -> None:
    def unexpected(*args, **kwargs):
        pytest.fail("invalid local input reached the service")

    monkeypatch.setattr(client, "call", unexpected)
    assert client.main(argv) == 2
    assert "error" in json.loads(capsys.readouterr().out)


def test_rpc_error_returns_unwrapped_error_and_exits_1(graph_transport, capsys) -> None:
    assert client.main(["get_dataset", '{"node_id":"missing"}']) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload == {"error": {"code": -32004, "message": "unknown dataset missing"}}


def test_oversized_response_stashes_to_disk_and_returns_compact_pointer(
    graph_transport, capsys, tmp_path: Path
) -> None:
    stash_dir = tmp_path / "stash"
    assert (
        client.main(
            [
                "get_dataset",
                json.dumps({"node_id": LOAN}),
                "--stash-threshold",
                "100",
                "--stash-dir",
                str(stash_dir),
            ]
        )
        == 0
    )
    pointer = json.loads(capsys.readouterr().out)
    assert pointer["stashed"] is True
    assert pointer["method"] == "graph.get_dataset"
    assert pointer["bytes"] > 100
    assert pointer["summary"]["node_id"] == LOAN
    stashed = Path(pointer["path"])
    assert stashed.exists()
    assert stat.S_IMODE(stashed.stat().st_mode) == 0o600
    full = json.loads(stashed.read_text(encoding="utf-8"))
    assert full["result"]["node_id"] == LOAN


def test_inline_and_zero_threshold_bypass_stashing(graph_transport, capsys, tmp_path: Path) -> None:
    stash_dir = tmp_path / "stash"
    assert (
        client.main(
            [
                "get_dataset",
                json.dumps({"node_id": LOAN}),
                "--stash-threshold",
                "10",
                "--inline",
                "--stash-dir",
                str(stash_dir),
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert "result" in payload and not stash_dir.exists()

    assert (
        client.main(
            [
                "get_dataset",
                json.dumps({"node_id": LOAN}),
                "--stash-threshold",
                "0",
                "--stash-dir",
                str(stash_dir),
            ]
        )
        == 0
    )
    payload2 = json.loads(capsys.readouterr().out)
    assert "result" in payload2 and not stash_dir.exists()


def test_auto_start_retries_once_when_socket_is_not_listening(monkeypatch, capsys, tmp_path: Path) -> None:
    monkeypatch.setenv("DOG_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("DOG_SOCKET", raising=False)
    attempts = {"calls": 0, "started": 0}

    def flaky_call(socket_path: Path, method: str, params: dict, request_id: object = 1):
        attempts["calls"] += 1
        if attempts["calls"] == 1:
            raise FileNotFoundError("no such socket")
        return {"jsonrpc": "2.0", "id": 1, "result": {"api_version": "1"}}

    def fake_start(socket_path: Path, wait_seconds: float) -> bool:
        attempts["started"] += 1
        return True

    monkeypatch.setattr(client, "call", flaky_call)
    monkeypatch.setattr(client, "_try_auto_start", fake_start)
    assert client.main(["snapshot_info", "--inline"]) == 0
    assert attempts == {"calls": 2, "started": 1}
    assert json.loads(capsys.readouterr().out) == {"result": {"api_version": "1"}}


def test_explicit_socket_disables_default_auto_start(monkeypatch, capsys, tmp_path: Path) -> None:
    def missing(*args, **kwargs):
        raise ConnectionRefusedError("refused")

    def unexpected_start(*args, **kwargs):
        pytest.fail("auto-start should not run for explicit --socket unless requested")

    monkeypatch.setattr(client, "call", missing)
    monkeypatch.setattr(client, "_try_auto_start", unexpected_start)
    assert client.main(["snapshot_info", "--socket", str(tmp_path / "other.sock")]) == 1
    assert "refused" in json.loads(capsys.readouterr().out)["error"]["message"]


def test_client_max_batch_size_matches_protocol() -> None:
    assert client.MAX_BATCH_SIZE == MAX_BATCH_SIZE


def test_batch_cli_preserves_order_and_isolates_item_errors(graph_transport, capsys) -> None:
    payload = json.dumps([
        {"method": "snapshot_info"},
        {"method": "get_dataset", "params": {"node_id": "missing"}},
        {"method": "graph.get_dataset", "params": {"node_id": LOAN, "detail": "standard"}},
    ])
    assert client.main(["batch", payload, "--inline"]) == 0
    out = json.loads(capsys.readouterr().out)
    items = out["items"]
    assert [item["index"] for item in items] == [0, 1, 2]
    assert [item["method"] for item in items] == [
        "graph.snapshot_info", "graph.get_dataset", "graph.get_dataset",
    ]
    assert items[0]["result"]["api_version"] == "1"
    assert items[1]["error"]["code"] == -32004
    assert items[2]["result"]["node_id"] == LOAN
    assert items[2]["result"]["filtered"] is True
    assert "columns" not in items[2]["result"]


def test_batch_cli_reads_stdin_when_dash_supplied(graph_transport, monkeypatch, capsys) -> None:
    batch_json = json.dumps([
        {"method": "snapshot_info"},
        {"method": "get_dataset", "params": {"node_id": LOAN, "detail": "essential"}},
    ])
    monkeypatch.setattr(sys, "stdin", io.StringIO(batch_json))
    assert client.main(["batch", "-", "--inline"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert len(out["items"]) == 2
    assert out["items"][1]["result"]["node_id"] == LOAN


@pytest.mark.parametrize(
    "argv",
    [
        ["batch"],
        ["batch", "{}"],
        ["batch", "[]"],
        ["batch", json.dumps([{"method": "snapshot_info"}] * (MAX_BATCH_SIZE + 1))],
        ["batch", json.dumps(["not-an-object"])],
        ["batch", json.dumps([{"params": {}}])],
        ["batch", json.dumps([{"method": "snapshot_info", "extra": 1}])],
        ["batch", json.dumps([{"method": "snapshot_info", "params": []}])],
        ["batch", "[]", "--params", "[]"],
    ],
)
def test_invalid_batch_cli_input_exits_2_without_calling_service(monkeypatch, capsys, argv: list[str]) -> None:
    def unexpected(*args, **kwargs):
        pytest.fail("invalid local batch input reached the service")

    monkeypatch.setattr(client, "call_batch", unexpected)
    assert client.main(argv) == 2
    assert "error" in json.loads(capsys.readouterr().out)


def test_oversized_batch_stashes_with_per_item_summaries(graph_transport, capsys, tmp_path: Path) -> None:
    stash_dir = tmp_path / "stash"
    payload = json.dumps([
        {"method": "get_dataset", "params": {"node_id": LOAN}},
        {"method": "get_dataset", "params": {"node_id": "missing"}},
    ])
    assert (
        client.main(
            ["batch", payload, "--stash-threshold", "100", "--stash-dir", str(stash_dir)]
        )
        == 0
    )
    pointer = json.loads(capsys.readouterr().out)
    assert pointer["stashed"] is True
    assert pointer["method"] == "batch"
    assert pointer["item_count"] == 2
    assert pointer["error_count"] == 1
    assert pointer["items"][0]["index"] == 0
    assert pointer["items"][0]["summary"]["node_id"] == LOAN
    assert pointer["items"][0]["summary"]["column_count"] > 0
    assert pointer["items"][1]["index"] == 1
    assert pointer["items"][1]["error"]["code"] == -32004
    stashed = Path(pointer["path"])
    assert stashed.exists()
    assert stat.S_IMODE(stashed.stat().st_mode) == 0o600
    full = json.loads(stashed.read_text(encoding="utf-8"))
    assert len(full["items"]) == 2
    assert full["items"][0]["result"]["node_id"] == LOAN


def test_call_batch_live_unix_socket_round_trip(lending_service) -> None:
    async def exercise() -> None:
        with temporary_socket_path() as socket_path:
            server = GraphUnixServer(lending_service, socket_path)
            await server.start()
            try:
                envelopes = await asyncio.to_thread(
                    client.call_batch,
                    socket_path,
                    [
                        ("snapshot_info", {}),
                        ("get_dataset", {"node_id": LOAN, "detail": "standard", "column_query": "amount"}),
                    ],
                )
                assert len(envelopes) == 2
                assert envelopes[0]["result"]["api_version"] == "1"
                ds = envelopes[1]["result"]
                assert ds["node_id"] == LOAN
                assert ds["filtered"] is True
                assert [c["name"] for c in ds["columns"]] == ["amount"]
            finally:
                await server.close()

    asyncio.run(exercise())
