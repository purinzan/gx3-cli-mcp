from __future__ import annotations

"""MCP-only, project-isolated directory for persistent SQLite indexes.

Never inspect cwd or project-adjacent indexes in an MCP sandbox. An explicit
sandbox root is required: setting GX3_MCP_OUTPUT_DIR alone leaves the regular
CLI's historical defaults unchanged.
"""

import hashlib
import os
from pathlib import Path


MCP_OUTPUT_ENV = "GX3_MCP_OUTPUT_DIR"
MCP_SANDBOX_ENV = "GX3_MCP_SANDBOX_ROOT"


def mcp_workspace_dir(root: Path) -> Path | None:
    """Return the only permitted MCP index directory, or None outside MCP."""
    sandbox_name = os.environ.get(MCP_SANDBOX_ENV)
    if sandbox_name is None:
        return None
    output_name = os.environ.get(MCP_OUTPUT_ENV)
    if not sandbox_name or not output_name:
        raise PermissionError("MCP index requires sandbox and output directory")

    sandbox = Path(sandbox_name).expanduser().resolve(strict=False)
    output = Path(output_name).expanduser().resolve(strict=False)
    if sandbox != output:
        raise PermissionError("MCP index output must match the active sandbox")

    canonical_root = Path(root).expanduser().resolve(strict=False)
    identity = os.path.normcase(str(canonical_root)).encode("utf-8")
    project_id = hashlib.sha256(identity).hexdigest()
    result = output / "workspaces" / project_id
    # A pre-existing workspaces symlink or project-id symlink must not redirect
    # even read-only index lookups out of the sandbox.
    if not result.resolve(strict=False).is_relative_to(output):
        raise PermissionError("MCP index path escapes the output sandbox")
    return result
