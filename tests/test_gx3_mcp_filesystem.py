from __future__ import annotations

"""#94: an MCP analysis command may not become an arbitrary local file writer.

The important boundary is tested through ``handle()`` rather than by calling
one output helper directly.  The generic runner has many commands/subcommands
and output spellings, so the assertions below pin the common execution path.
"""

import os
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from gx3cli.gx3_mcp_server import handle
from test_gx3_shared_reach import coil, write_program


@contextmanager
def mcp_output(path: Path):
    old = os.environ.get("GX3_MCP_OUTPUT_DIR")
    old_cwd = Path.cwd()
    os.environ["GX3_MCP_OUTPUT_DIR"] = str(path)
    try:
        # Isolate filesystem-boundary tests from checkout artifacts named
        # "build"; MCP's existing-argument path normalization is a separate
        # contract and must not turn the subcommand into a packaging path.
        os.chdir(path.parent)
        yield
    finally:
        os.chdir(old_cwd)
        if old is None:
            os.environ.pop("GX3_MCP_OUTPUT_DIR", None)
        else:
            os.environ["GX3_MCP_OUTPUT_DIR"] = old


def project(work: Path) -> Path:
    root = work / "project"
    write_program(root, [("_guid/a", coil("a", 1, 100))])
    (root / "UnitConfig.dat").write_bytes(b"fixture")
    return root


def generic(command: str, args: list[str], root: Path) -> dict[str, object]:
    response = handle(
        {
            "jsonrpc": "2.0",
            "id": 94,
            "method": "tools/call",
            "params": {
                "name": "gx3_run_command",
                "arguments": {
                    "command": command,
                    "args": args,
                    "root": str(root),
                },
            },
        }
    )
    assert response is not None
    return response["result"]


def text(result: dict[str, object]) -> str:
    content = result["content"]
    assert isinstance(content, list) and content
    return str(content[0]["text"])


def test_support_bundle_cannot_overwrite_an_outside_file() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        sandbox = work / "mcp-output"
        protected = work / "do-not-touch.txt"
        protected.write_text("keep me", encoding="utf-8")
        root = project(work)

        with mcp_output(sandbox):
            result = generic("support-bundle", ["-o", str(protected)], root)

        assert result["isError"] is True, result
        assert "sandbox blocked" in text(result), text(result)
        assert protected.read_text(encoding="utf-8") == "keep me"


def test_relative_traversal_cannot_escape_the_output_directory() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        sandbox = work / "mcp-output"
        escaped = work / "escaped.zip"
        root = project(work)

        with mcp_output(sandbox):
            result = generic("support-bundle", ["-o", "../escaped.zip"], root)

        assert result["isError"] is True, result
        assert not escaped.exists()


def test_symlink_escape_is_rejected_after_resolution() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        sandbox = work / "mcp-output"
        outside = work / "outside"
        sandbox.mkdir()
        outside.mkdir()
        link = sandbox / "escape"
        try:
            link.symlink_to(outside, target_is_directory=True)
        except (OSError, NotImplementedError):
            # Windows may require Developer Mode/admin for Python symlink
            # creation. The platform limitation is documented separately.
            return
        root = project(work)

        with mcp_output(sandbox):
            result = generic("support-bundle", ["-o", "escape/bundle.zip"], root)

        assert result["isError"] is True, result
        assert not (outside / "bundle.zip").exists()


def test_normal_relative_output_is_created_inside_the_sandbox() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        sandbox = work / "mcp-output"
        root = project(work)

        with mcp_output(sandbox):
            result = generic("support-bundle", ["-o", "support.zip"], root)

        assert result["isError"] is False, text(result)
        assert (sandbox / "support.zip").is_file()
        assert not (work / "support.zip").exists()


def test_xref_build_cannot_create_an_outside_database() -> None:
    # This is the subcommand case from #94. ``xref`` is allowed, and --db is
    # an input for some verbs and an output for ``build``. Flag-name filtering
    # cannot represent that distinction; the filesystem boundary can.
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        sandbox = work / "mcp-output"
        outside_db = work / "xref.sqlite"
        root = project(work)

        with mcp_output(sandbox):
            result = generic("xref", ["build", "--db", str(outside_db)], root)

        assert result["isError"] is True, result
        assert "sandbox blocked" in text(result), text(result)
        assert not outside_db.exists()


def test_index_lite_out_alias_cannot_escape() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        sandbox = work / "mcp-output"
        outside_db = work / "index.sqlite"
        root = project(work)

        with mcp_output(sandbox):
            result = generic("index-lite", ["build", "--out", str(outside_db)], root)

        assert result["isError"] is True, result
        assert "sandbox blocked" in text(result), text(result)
        assert not outside_db.exists()


def test_tempfile_refusal_precedes_platform_collision_retry() -> None:
    # Install in a subprocess: the audit hook intentionally lasts for its
    # process lifetime. Prove refusal happens before the low-level operation,
    # regardless of the host's Windows-specific tempfile retry behavior.
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        sandbox = work / "mcp-output"
        sandbox.mkdir()
        code = '''
import os, sys, tempfile
from pathlib import Path
from unittest.mock import patch
from gx3cli.gx3_mcp_fs_guard import install_from_env
os.environ["GX3_MCP_SANDBOX_ROOT"] = sys.argv[1]
install_from_env()
for maker, operation in [(tempfile.mkstemp, "open"), (tempfile.mkdtemp, "mkdir")]:
    with patch.object(os, operation, wraps=getattr(os, operation)) as attempt:
        try:
            maker(dir=sys.argv[2])
        except PermissionError as exc:
            assert "sandbox blocked" in str(exc), exc
        else:
            raise AssertionError("outside temporary output accepted")
        assert attempt.call_count == 0, attempt.call_count
fd, name = tempfile.mkstemp(dir=sys.argv[1])
os.close(fd)
Path(name).unlink()
name = tempfile.mkdtemp(dir=sys.argv[1])
Path(name).rmdir()
'''
        result = subprocess.run(
            [sys.executable, "-c", code, str(sandbox), str(work)],
            capture_output=True, text=True, timeout=10,
        )
        assert result.returncode == 0, result.stderr


def test_typed_tool_uses_the_same_boundary() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        sandbox = work / "mcp-output"
        protected = work / "ladder.txt"
        protected.write_text("keep me", encoding="utf-8")
        root = project(work)

        with mcp_output(sandbox):
            response = handle(
                {
                    "jsonrpc": "2.0",
                    "id": 95,
                    "method": "tools/call",
                    "params": {
                        "name": "gx3_ladder_print",
                        "arguments": {
                            "program": "001_LDDB.db",
                            "root": str(root),
                            "output": str(protected),
                        },
                    },
                }
            )

        assert response is not None
        result = response["result"]
        assert result["isError"] is True, result
        assert protected.read_text(encoding="utf-8") == "keep me"



def test_existing_outside_sqlite_file_cannot_be_overwritten() -> None:
    # A shadowing sitecustomize.py can silently prevent startup bootstrap.
    # Assert the actual MCP invocation protects pre-existing files too, not
    # merely paths that do not exist yet.
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        sandbox = work / "mcp-output"
        outside = work / "existing.sqlite"
        outside.write_bytes(b"DO NOT TOUCH")
        root = project(work)

        with mcp_output(sandbox):
            index = generic("index-lite", ["build", "--out", str(outside)], root)
            xref = generic("xref", ["build", "--db", str(outside)], root)

        assert index["isError"] is True, text(index)
        assert xref["isError"] is True, text(xref)
        assert outside.read_bytes() == b"DO NOT TOUCH"


def test_guarded_python_child_cannot_escape_even_with_shadowed_sitecustomize() -> None:
    # The MCP child installs the guard explicitly, including in Python
    # subprocesses; an unrelated sitecustomize on sys.path cannot disable it.
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        sandbox = work / "mcp-output"
        sandbox.mkdir()
        escaped = work / "nested.txt"
        code = (
            "import subprocess, sys\n"
            "nested = subprocess.run([sys.executable, '-c', "
            + repr("from pathlib import Path; Path(" + repr(str(escaped)) + ").write_text('escaped')")
            + "], capture_output=True, text=True)\n"
            "assert nested.returncode != 0\n"
        )
        env = dict(os.environ)
        env["GX3_MCP_SANDBOX_ROOT"] = str(sandbox)
        env["GX3_MCP_OUTPUT_DIR"] = str(sandbox)
        completed = subprocess.run(
            [sys.executable, "-m", "gx3cli.gx3_mcp_child", "--code", code],
            env=env, capture_output=True, text=True, timeout=20,
        )
        assert completed.returncode == 0, completed.stderr
        assert not escaped.exists()


def main() -> int:
    test_support_bundle_cannot_overwrite_an_outside_file()
    test_relative_traversal_cannot_escape_the_output_directory()
    test_symlink_escape_is_rejected_after_resolution()
    test_normal_relative_output_is_created_inside_the_sandbox()
    test_xref_build_cannot_create_an_outside_database()
    test_index_lite_out_alias_cannot_escape()
    test_tempfile_refusal_precedes_platform_collision_retry()
    test_typed_tool_uses_the_same_boundary()
    test_existing_outside_sqlite_file_cannot_be_overwritten()
    test_guarded_python_child_cannot_escape_even_with_shadowed_sitecustomize()
    print("MCP filesystem sandbox checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
