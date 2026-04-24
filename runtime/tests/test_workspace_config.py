from pathlib import Path

from mas.runtime.workspace_config import WorkspaceConfig


def test_workspace_walk_up_prefers_nearest_file(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()

    ws = repo / "mas-workspace.yaml"
    ws.write_text("mas_runtime:\n  flavour: local\n", encoding="utf-8")

    deep = repo / "a" / "b"
    deep.mkdir(parents=True)

    monkeypatch.chdir(deep)
    loaded = WorkspaceConfig.load()
    assert loaded.found is True
    assert loaded.get("mas_runtime", "flavour") == "local"


def test_workspace_global_fallback(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()

    # No local workspace file under repo tree.
    deep = repo / "x" / "y"
    deep.mkdir(parents=True)

    fake_home = tmp_path / "home"
    global_dir = fake_home / ".mas"
    global_dir.mkdir(parents=True)
    (global_dir / "mas-workspace.yaml").write_text(
        "mas_runtime:\n  flavour: global-local\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.chdir(deep)

    loaded = WorkspaceConfig.load()
    assert loaded.found is True
    assert loaded.get("mas_runtime", "flavour") == "global-local"
