"""Unit tests for the unified `data-ontology-graph-client` CLI."""

from __future__ import annotations

import json
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from data_ontology_graph.rpc import client
from data_ontology_graph.rpc.protocol import JsonRpcDispatcher
from data_ontology_graph.service.read import GraphReadService
from testkit import snapshot_of

LOAN = "sqlite:lending.loan"


@pytest.fixture
def graph_transport(monkeypatch):
    dispatcher = JsonRpcDispatcher(GraphReadService(snapshot_of()))
    calls = []

    def fake_call(socket_path: Path, method: str, params: dict, request_id: object = 1):
        calls.append((socket_path, method, params))
        return dispatcher.dispatch({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})

    monkeypatch.setattr(client, "call", fake_call)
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
