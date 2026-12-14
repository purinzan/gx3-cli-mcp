from __future__ import annotations

"""Explicit fail-closed entrypoint for every MCP-launched Python interpreter."""

import os
import runpy
import sys

from gx3cli.gx3_mcp_fs_guard import SANDBOX_ENV, guard_installed, install_from_env


def main() -> int:
    if not os.environ.get(SANDBOX_ENV):
        raise RuntimeError("MCP child missing its filesystem sandbox")
    install_from_env()
    if not guard_installed():
        raise RuntimeError("MCP child failed to install filesystem write guard")

    args = list(sys.argv[1:])
    if args and args[0] in {"--module", "--code"}:
        if len(args) < 2:
            raise RuntimeError("MCP child missing Python module or code")
        mode, target, *rest = args
        if mode == "--module":
            sys.argv = [target, *rest]
            runpy.run_module(target, run_name="__main__", alter_sys=True)
        else:
            sys.argv = ["-c", *rest]
            exec(compile(target, "<string>", "exec"), {"__name__": "__main__"})
        return 0

    from gx3cli.gx3_cli import main as cli_main

    return cli_main(args)


if __name__ == "__main__":
    raise SystemExit(main())
