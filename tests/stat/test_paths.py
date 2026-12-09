from __future__ import annotations

from pathlib import Path

from ccs.stat import paths


def test_paths_follow_env_overrides(tmp_path):
    env = {"HOME": str(tmp_path / "home")}
    assert paths.config_dir(env) == tmp_path / "home" / ".claude"
    assert paths.data_dir(env) == tmp_path / "home" / ".local" / "share" / "ccstat"
    assert paths.cache_dir(env) == tmp_path / "home" / ".cache" / "ccstat"

    env.update({"CLAUDE_CONFIG_DIR": str(tmp_path / "cfg"), "XDG_DATA_HOME": str(tmp_path / "xdg-data"),
                "XDG_CACHE_HOME": str(tmp_path / "xdg-cache")})
    assert paths.config_dir(env) == tmp_path / "cfg"
    assert paths.data_dir(env) == tmp_path / "xdg-data" / "ccstat"
    assert paths.cache_dir(env) == tmp_path / "xdg-cache" / "ccstat"

    env["CCSTAT_DATA_DIR"] = str(tmp_path / "own")
    assert paths.data_dir(env) == tmp_path / "own"


def test_archive_name_depends_on_config_dir(tmp_path):
    data = tmp_path / "data"
    a = paths.archive_path(tmp_path / "claude-a", data)
    b = paths.archive_path(tmp_path / "claude-b", data)
    assert a != b
    assert a.parent == data and a.name.startswith("archive-") and a.suffix == ".db"
    assert paths.archive_path(tmp_path / "claude-a", data) == a


def test_snapshot_and_import_folders_live_in_the_data_folder():
    data = Path("/x/data")
    assert paths.statusline_dir(data) == data / "statusline"
    assert paths.imports_dir(data) == data / "imports"
