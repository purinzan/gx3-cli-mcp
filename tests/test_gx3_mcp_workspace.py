from __future__ import annotations

"""MCP SQLite workspace: actual tool calls, persistence, and isolation."""

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from gx3cli.gx3_cli import index_db_for_root
from gx3cli.gx3_index_lite import default_db_path as lite_db_path
from gx3cli.gx3_mcp_workspace_path import mcp_workspace_dir
from gx3cli.gx3_synthetic_project import create_demo_line_project
from gx3cli.gx3_workspace import candidate_dirs, index_paths
from gx3cli.gx3_xref import default_db_path as xref_db_path


REPO = Path(__file__).resolve().parents[1]
OUTPUT_ENV = "GX3_MCP_OUTPUT_DIR"
SANDBOX_ENV = "GX3_MCP_SANDBOX_ROOT"


@contextmanager
def isolated_environment(output: Path | None, sandbox: Path | None):
    previous = {name: os.environ.get(name) for name in (OUTPUT_ENV, SANDBOX_ENV)}
    try:
        for name, value in ((OUTPUT_ENV, output), (SANDBOX_ENV, sandbox)):
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = str(value)
        yield
    finally:
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def test_regular_cli_keeps_existing_locations() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "project"
        root.mkdir()
        with isolated_environment(None, None):
            assert candidate_dirs(root)[0] == root.parent / ".gx3_index"
            assert index_db_for_root(str(root)) == str(Path(".gx3_index") / "project.sqlite")
            assert lite_db_path(root) == str(Path(".gx3_index") / "project.sqlite")
            assert xref_db_path(root) == Path(".gx3_index") / "project_xref.sqlite"


def test_mcp_consumers_agree_on_an_isolated_directory() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        output = work / "mcp-output"
        root1 = work / "one" / "project"
        root2 = work / "two" / "project"
        root1.mkdir(parents=True)
        root2.mkdir(parents=True)
        with isolated_environment(output, output):
            assert mcp_workspace_dir(root1) != mcp_workspace_dir(root2)
            assert candidate_dirs(root1) == [mcp_workspace_dir(root1)]
            index, xref = index_paths(root1)
            assert index == Path(index_db_for_root(str(root1)))
            assert index == Path(lite_db_path(root1))
            assert xref == xref_db_path(root1)
            previous = Path.cwd()
            try:
                os.chdir(work / "two")
                assert index_paths(root1) == (index, xref)
            finally:
                os.chdir(previous)


def test_untrusted_mcp_environment_or_symlink_fails_closed() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        output = work / "out"
        outside = work / "outside"
        root = work / "project"
        root.mkdir()
        outside.mkdir()
        with isolated_environment(output, None):
            assert mcp_workspace_dir(root) is None  # regular CLI, no sandbox
        with isolated_environment(output, work / "different"):
            try:
                mcp_workspace_dir(root)
            except PermissionError:
                pass
            else:
                raise AssertionError("mismatched output/sandbox was accepted")
        output.mkdir()
        try:
            (output / "workspaces").symlink_to(outside, target_is_directory=True)
        except (OSError, NotImplementedError):
            return  # symlinks may need Windows Developer Mode
        with isolated_environment(output, output):
            try:
                mcp_workspace_dir(root)
            except PermissionError:
                pass
            else:
                raise AssertionError("workspace symlink escape was accepted")



def test_in_sandbox_symlinks_cannot_alias_another_project() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        output = work / "mcp-output"
        other = output / "other"
        root = work / "project"
        output.mkdir()
        other.mkdir()
        root.mkdir()
        workspace_base = output / "workspaces"
        try:
            workspace_base.symlink_to(other, target_is_directory=True)
        except (OSError, NotImplementedError):
            return  # Windows may require Developer Mode for symlinks
        with isolated_environment(output, output):
            try:
                mcp_workspace_dir(root)
            except PermissionError:
                pass
            else:
                raise AssertionError("in-sandbox workspace alias accepted")
        workspace_base.unlink()
        workspace_base.mkdir()
        with isolated_environment(output, output):
            project_dir = mcp_workspace_dir(root)
        assert project_dir is not None
        project_dir.symlink_to(other, target_is_directory=True)
        with isolated_environment(output, output):
            try:
                mcp_workspace_dir(root)
            except PermissionError:
                pass
            else:
                raise AssertionError("in-sandbox project-ID alias accepted")



def _mcp_call(output: Path, cwd: Path, name: str, arguments: dict[str, object]) -> str:
    """Start a fresh real stdio MCP server for every request."""
    env = dict(os.environ)
    env.pop(SANDBOX_ENV, None)  # parent is not the sandboxed CLI child
    env[OUTPUT_ENV] = str(output)
    env["PYTHONPATH"] = str(REPO) + os.pathsep + env.get("PYTHONPATH", "")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }
    completed = subprocess.run(
        [sys.executable, "-m", "gx3cli.gx3_mcp_server"],
        input=json.dumps(request) + "\n",
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    lines = [line for line in completed.stdout.splitlines() if line.strip()]
    assert len(lines) == 1, completed.stdout
    result = json.loads(lines[0])["result"]
    body = result["content"][0]["text"]
    assert not result.get("isError"), body
    assert body.startswith("exit_code=0"), body
    return body


def _prepare(output: Path, cwd: Path, root: Path) -> dict[str, object]:
    body = _mcp_call(
        output, cwd, "gx3_run_command",
        {"command": "workspace", "root": str(root),
         "args": ["--root", str(root), "--prepare", "--format", "json"]},
    )
    # The outer MCP runner prefixes exit_code; workspace produces JSON.
    return json.JSONDecoder().raw_decode(body[body.index("{"):])[0]


def _source_hashes(root: Path) -> dict[str, str]:
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in root.rglob("*") if path.is_file()
    }


def test_real_mcp_cold_start_reuse_and_stale_refresh() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        root = create_demo_line_project(work / "project", overwrite=True)
        output = work / "mcp-output"
        first_cwd = work / "cwd1"
        second_cwd = work / "cwd2"
        first_cwd.mkdir()
        second_cwd.mkdir()
        original = _source_hashes(root)

        first = _prepare(output, first_cwd, root)
        assert first["index"]["state"] == first["xref"]["state"] == "ready", first
        assert first["built"] == ["index", "xref"], first
        index = Path(first["index"]["path"])
        xref = Path(first["xref"]["path"])
        assert index.is_file() and xref.is_file()
        assert index.parent == xref.parent
        assert index.is_relative_to(output / "workspaces")
        assert not (root.parent / ".gx3_index").exists()
        assert not (root / ".gx3_index").exists()
        assert _source_hashes(root) == original

        # Both analysis tools must find actual data via the same saved indexes.
        where_used = _mcp_call(
            output, second_cwd, "gx3_xref_where_used",
            {"device": "M100", "root": str(root)},
        )
        assert "M100" in where_used and "Any alarm active" in where_used, where_used
        device_map = _mcp_call(
            output, second_cwd, "gx3_device_map",
            {"root": str(root), "types": "M"},
        )
        assert "device_type" in device_map and "density_pct" in device_map and "no rows" not in device_map.lower(), device_map

        # A different server process, different cwd and unchanged input reuse both.
        second = _prepare(output, second_cwd, root)
        assert second["index"]["state"] == second["xref"]["state"] == "ready", second
        assert second["built"] == [] and second["reused"] == ["index", "xref"], second
        assert Path(second["index"]["path"]) == index
        assert _source_hashes(root) == original

        # Changing input invalidates both artifacts; the original project is
        # deliberately modified here to simulate a new GX Works3 save.
        comment_db = next(root.glob("*_DC.db"))
        with sqlite3.connect(comment_db) as con:
            con.execute(
                "update COMMENT_DATA set CmtData = CmtData || ' updated' "
                "where rowid = (select min(rowid) from COMMENT_DATA)"
            )
        changed = _prepare(output, first_cwd, root)
        assert changed["built"] == ["index", "xref"], changed
        assert changed["index"]["state"] == changed["xref"]["state"] == "ready"

        # Old decoder alone must rebuild xref, not index-lite.
        with sqlite3.connect(xref) as con:
            con.execute("update meta set value='obsolete' where key='decoder'")
        repaired = _prepare(output, second_cwd, root)
        assert repaired["built"] == ["xref"], repaired
        assert repaired["reused"] == ["index"], repaired
        assert repaired["xref"]["state"] == "ready"


def main() -> int:
    test_regular_cli_keeps_existing_locations()
    test_mcp_consumers_agree_on_an_isolated_directory()
    test_untrusted_mcp_environment_or_symlink_fails_closed()
    test_in_sandbox_symlinks_cannot_alias_another_project()
    test_real_mcp_cold_start_reuse_and_stale_refresh()
    print("MCP SQLite workspace checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
