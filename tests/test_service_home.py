from pathlib import Path

from data_ontology_graph import home as core_home


def test_default_home_is_private_and_holds_every_file(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("DOG_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("DOG_SOCKET", raising=False)
    home = core_home.ensure_service_home()
    assert (home.stat().st_mode & 0o777) == 0o700
    assert core_home.default_socket() == home / "graph.sock"
    assert core_home.default_artifact() == home / "current-graph"
    assert core_home.default_plist() == home / "service.plist"
    assert core_home.default_logs() == home / "logs"


def test_default_socket_path_fits_the_socket_limit() -> None:
    assert len(str(Path(core_home.DEFAULT_HOME).expanduser() / "graph.sock").encode()) <= 100
