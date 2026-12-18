from __future__ import annotations

import argparse
import importlib
import inspect
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
import sqlite3

from gx3cli.gx3_project_paths import (
    LEGACY_ROOT_ENV,
    candidate_roots,
    first_env,
    is_extracted_gx3_root,
    REPORT_URL,
    ROOT_ENV,
    ProjectRootError,
    default_comm_prefix,
    default_output_prefix,
    default_project_root,
    project_root_error_message,
    resolve_project_root,
)
from gx3cli.gx3_version import version_line
from gx3cli.gx3_mcp_workspace_path import mcp_workspace_dir


PACKAGE = "gx3cli"
BASE_DIR = Path(__file__).resolve().parent
PACKAGE_PARENT = BASE_DIR.parent


@dataclass(frozen=True)
class CommandSpec:
    script: str
    summary: str
    category: str = "Other"


COMMAND_CATEGORIES = [
    ("Getting Started", "First commands to confirm a project and create reusable evidence."),
    ("Search", "Look up devices, comments, external boundaries, and device ranges."),
    ("Analysis", "Trace logic, xref, graphs, timing, safety, and static risks."),
    ("Reports", "Produce review, survey, support, and AI handoff artifacts."),
    ("Diagnostics", "Inspect formats, parser coverage, versions, and failure cases."),
    ("Utilities", "Lower-level probes and conversion helpers."),
]


COMMANDS: dict[str, CommandSpec] = {
    "csv-export": CommandSpec("gx3_csv_export.py", "export saved GX Works3 instruction CSV or analysis tables", "Reports"),
    "review": CommandSpec("review_gx3_project.py", "generate static review CSV reports", "Reports"),
    "trace-device": CommandSpec("trace_gx3_device_dependencies.py", "trace upstream dependencies for one device", "Analysis"),
    "data-flow": CommandSpec("gx3_data_flow.py", "build argument-level source-to-destination value-flow edges", "Analysis"),
    "dependency-flow": CommandSpec("gx3_dependency_flow.py", "render upstream coil dependencies as a Mermaid flow graph", "Analysis"),
    "graph": CommandSpec("gx3_graph.py", "generate GX3 structure and device-flow graphs", "Analysis"),
    "ladder-diagram": CommandSpec("gx3_ladder_diagram.py", "render target device driver rows as ASCII ladder diagrams", "Analysis"),
    "ladder-export-svg": CommandSpec("gx3_ladder_export_svg.py", "export GX Works3 ladder diagrams as SVG images", "Analysis"),
    "ladder-layout": CommandSpec("gx3_ladder_layout.py", "export coordinate JSON (default) or SVG; see ladder-export-svg for images", "Analysis"),
    "ladder-print": CommandSpec("gx3_ladder_print.py", "render a whole program in GX Works3 print-text layout (matches GX print output)", "Analysis"),
    "rung-text": CommandSpec("gx3_rung_text.py", "print a program as one line per rung: condition -> driven device (compact, for reading and for agents)", "Analysis"),
    "metrics": CommandSpec("gx3_metrics.py", "project size per program, and the rungs carrying the most logic", "Getting Started"),
    "matiec-st": CommandSpec("gx3_matiec_export.py", "export target device enable logic as MATIEC Structured Text", "Utilities"),
    "project-survey": CommandSpec("gx3_project_survey.py", "generate ordered project survey package", "Reports"),
    "external-inputs": CommandSpec("gx3_external_inputs.py", "extract external/terminal contact inputs and trace boundaries", "Analysis"),
    "hmi-build-info": CommandSpec("extract_hmi_build_info.py", "extract I/O, monitor, manual-output, and single-action candidates", "Utilities"),
    "gtx-probe": CommandSpec("gtx_probe.py", "probe GT Designer3 GTX HMI project containers", "Utilities"),
    "comm-refresh": CommandSpec("extract_comm_refresh_areas.py", "extract communication units and refresh areas", "Utilities"),
    "comm-detail": CommandSpec("gx3_comm_detail.py", "extract detailed communication source candidates and AJ65BT-R2N settings", "Utilities"),
    "project-config": CommandSpec("gx3_project_config.py", "CPU, units, addresses, module settings and motion in one report", "Getting Started"),
    "module-params": CommandSpec("gx3_module_params.py", "what each intelligent function module was set to", "Reports"),
    "w3pa-probe": CommandSpec("gx3_w3pa_probe.py", "probe *.w3pa parameter strings, modules, IPs, and device candidates", "Utilities"),
    "link-map": CommandSpec("gx3_link_map.py", "build/query cross-project communication device links", "Analysis"),
    "live-read": CommandSpec("gx3_live_read.py", "read current PLC values, or explain/replay a capture offline (live-read modes)", "Analysis"),
    "device-dictionary": CommandSpec("gx3_device_dictionary.py", "export GX3 comments and xref usage as a device dictionary", "Reports"),
    "used-devices": CommandSpec("extract_used_devices_without_comments.py", "extract used devices without comments", "Search"),
    "extended-instructions": CommandSpec("extract_gx3_extended_instruction_knowledge.py", "extract instruction/device usage knowledge", "Utilities"),
    "dm-probe": CommandSpec("gx3_dm_probe.py", "decode *_DM.db device-memory initial/retained values", "Utilities"),
    "label-probe": CommandSpec("gx3_label_probe.py", "extract LabelData/SourceInfo labels, comments, arrays, and device assignments", "Utilities"),
    "mildb-probe": CommandSpec("gx3_mildb_probe.py", "extract *_MilDB.db rows and MIL device references", "Utilities"),
    "parse-gaps": CommandSpec("analyze_gx3_intermediate_parse_gaps.py", "summarize intermediate parse gaps", "Diagnostics"),
    "index-lite": CommandSpec("gx3_index_lite.py", "build/query lightweight SQLite index", "Getting Started"),
    "ladder-report": CommandSpec("gx3_ladder_report.py", "one offline HTML page: rungs, devices, and where each is read and written", "Reports"),
    "explore": CommandSpec("gx3_explore.py", "answer one of four questions: overview | why <device> | concerns | changed", "Getting Started"),
    "workspace": CommandSpec("gx3_workspace.py", "where this project's index lives, and whether it still answers for it", "Getting Started"),
    "lint": CommandSpec("gx3_lint.py", "static lint checks: coils, writers, alarms, unused/comment issues, links, math/type", "Analysis"),
    "xref": CommandSpec("gx3_xref.py", "full read/write cross-reference: build/where-used/downstream/export", "Getting Started"),
    "alarm-map": CommandSpec("gx3_alarm_map.py", "alarm/fault inventory with trigger, hold, and reset conditions", "Analysis"),
    "exec-config": CommandSpec("gx3_exec_config.py", "program execution order, POU groups, and unit configuration", "Reports"),
    "motion-rd77": CommandSpec("gx3_motion_rd77.py", "RD77 simple-motion buffer access map with official G labels", "Utilities"),
    "iut-probe": CommandSpec("gx3_iut_probe.py", "probe RD77 *.iut motion-setting container strings and paths", "Utilities"),
    "convertdata": CommandSpec("gx3_convertdata_probe.py", "probe ConvertData qpg and PouPCode record layout", "Utilities"),
    "change-impact": CommandSpec("gx3_change_impact.py", "what each change between two versions writes, and what that reaches", "Analysis"),
    "semantic-diff": CommandSpec("gx3_semantic_diff.py", "rung-level diff between two projects (folders or .gx3)", "Analysis"),
    "interlock-check": CommandSpec("gx3_interlock.py", "check if two coils' ON conditions can be true simultaneously (static SAT)", "Analysis"),
    "dead-logic": CommandSpec("gx3_dead_logic.py", "constant-OFF branches, unread coils/words, SET without RST", "Analysis"),
    "program-map": CommandSpec("gx3_program_map.py", "LDDB -> POU name / program file / step mapping", "Reports"),
    "timing-chart": CommandSpec("gx3_timing_chart.py", "generate generic handoff timing drafts from link-map and xref DBs", "Analysis"),
    "scan-order": CommandSpec("gx3_scan_order.py", "find writer/reader scan-order stale-read candidates", "Analysis"),
    "doctor": CommandSpec("gx3_doctor.py", "check CLI scripts, project root, indexes, xref DB, and link-map readiness", "Getting Started"),
    "doctor-acceptance": CommandSpec("gx3_doctor_acceptance.py", "show Doctor project-health acceptance status for Issue #135", "Diagnostics"),
    "guide": CommandSpec("gx3_guide.py", "read the project and name the commands that follow from what is in it", "Getting Started"),
    "support-bundle": CommandSpec("gx3_support_bundle.py", "create a redacted support ZIP without ladder body data", "Reports"),
    "failure-corpus": CommandSpec("gx3_failure_corpus.py", "capture failed GX3 parses and rerun them as regression fixtures", "Diagnostics"),
    "validation-ledger": CommandSpec("gx3_validation_ledger.py", "show GX Works3 independent-validation evidence and missing groups", "Diagnostics"),
    "synthetic-project": CommandSpec("gx3_synthetic_project.py", "generate a non-confidential synthetic GX3 fixture for tests and demos", "Getting Started"),
    "reliability-report": CommandSpec("gx3_reliability_report.py", "one-page parse-gap and decoder coverage report", "Reports"),
    "audit": CommandSpec("gx3_audit.py", "generate a read-only audit bundle: doctor, index, xref, lint, dead-logic", "Reports"),
    "ai-context": CommandSpec("gx3_ai_context.py", "bundle compact evidence for GPT review or handoff", "Reports"),
    "evidence-bundle": CommandSpec("gx3_ai_context.py", "alias of ai-context", "Reports"),
    "tools": CommandSpec("gx3_tools.py", "extra GX3 inspection utilities", "Search"),
    "inspect": CommandSpec("gx3_tools.py", "classify readable/editable project files", "Diagnostics"),
    "sourceinfo": CommandSpec("gx3_tools.py", "dump SourceInfo.CAB entries", "Utilities"),
    "version": CommandSpec("gx3_tools.py", "show GX Works3 save/convert/write versions", "Diagnostics"),
    "ip-map": CommandSpec("gx3_tools.py", "extract registered IP address map", "Reports"),
    "scon-map": CommandSpec("gx3_tools.py", "extract IAI/SCON axis maps and POS values", "Reports"),
    "network-map": CommandSpec("gx3_network_map.py", "aggregate IP, CC-Link, SCON, and safety relationship map", "Reports"),
    "roundtrip": CommandSpec("gx3_roundtrip.py", "verify reading by rebuilding each rung and comparing it to the original", "Diagnostics"),
    "coverage": CommandSpec("gx3_coverage.py", "report instruction/device knowledge covered by the CLI", "Diagnostics"),
    "instruction-coverage": CommandSpec("gx3_coverage.py", "alias: coverage instructions", "Diagnostics"),
    "device-coverage": CommandSpec("gx3_coverage.py", "alias: coverage devices", "Diagnostics"),
    "query-instruction": CommandSpec("gx3_tools.py", "search LadderBlocks.data by instruction/text", "Search"),
    "diff": CommandSpec("gx3_tools.py", "compare two .gx3 ZIP files", "Analysis"),
    "block-context": CommandSpec("gx3_tools.py", "show nearby ladder rows around a device occurrence", "Analysis"),
    "same-row": CommandSpec("gx3_tools.py", "show outputs and conditions that share rows with a device", "Analysis"),
    "signal-classify": CommandSpec("gx3_tools.py", "classify a device as pulse/hold/state/command", "Analysis"),
    "impact-add-nc": CommandSpec("gx3_tools.py", "show static impact of adding an NC contact", "Analysis"),
    "state-chain": CommandSpec("gx3_tools.py", "search state/mode chain candidates by text", "Analysis"),
}


def command_group_lines() -> list[str]:
    """Every command, under its group.

    This used to be a hand-written list of five groups naming 25 of the
    commands. It fell behind COMMANDS -- the rest were reachable only through
    `list`, and nothing said they existed. Generated from COMMANDS now, so a
    command cannot be added without appearing here.
    """
    order = [name for name, _description in COMMAND_CATEGORIES]
    grouped: dict[str, list[str]] = {}
    for name, spec in COMMANDS.items():
        grouped.setdefault(spec.category or "Other", []).append(name)
    lines = ["Commands:"]
    for category in order + sorted(set(grouped) - set(order)):
        names = sorted(grouped.get(category, []))
        if not names:
            continue
        lines.append(f"  {category}:")
        line = "   "
        for name in names:
            if len(line) + len(name) + 2 > 76:
                lines.append(line)
                line = "   "
            line += f" {name},"
        lines.append(line.rstrip(","))
    return lines


def python_env(root: str | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    existing = env.get("PYTHONPATH", "")
    parent = str(PACKAGE_PARENT)
    if parent not in existing.split(os.pathsep):
        env["PYTHONPATH"] = parent + (os.pathsep + existing if existing else "")
    if root:
        resolved = str(resolve_project_root(root))
        env[ROOT_ENV] = resolved
        env[LEGACY_ROOT_ENV] = resolved
    return env


def module_argv(module: str, args: list[str]) -> list[str]:
    return [sys.executable, "-m", f"{PACKAGE}.{module}", *args]


def cli_argv(args: list[str]) -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, *args]
    return module_argv("gx3_cli", args)


def run_module_in_process(module_name: str, args: list[str]) -> int:
    module = importlib.import_module(f"{PACKAGE}.{module_name}")
    main_func = getattr(module, "main", None)
    if main_func is None:
        print(f"command module has no main(): {module_name}", file=sys.stderr)
        return 2
    old_argv = sys.argv[:]
    sys.argv = [module_name, *args]
    try:
        try:
            sig = inspect.signature(main_func)
            if len(sig.parameters) == 0:
                result = main_func()
            else:
                result = main_func(args)
        except TypeError:
            result = main_func()
    except SystemExit as exc:
        if exc.code is None:
            return 0
        if isinstance(exc.code, int):
            return exc.code
        # Python normally prints a string SystemExit message when run as a
        # subprocess. Preserve it now that MCP dispatches modules in-process;
        # otherwise a blocked write is reduced to a misleading bare exit=1.
        print(str(exc.code), file=sys.stderr)
        return 1
    finally:
        sys.argv = old_argv
    return int(result or 0)


def run_python_script(script: str, args: list[str], root: str | None = None) -> int:
    module_name = script[:-3] if script.endswith(".py") else script
    if getattr(sys, "frozen", False):
        return run_module_in_process(module_name, args)
    if not (BASE_DIR / f"{module_name}.py").exists():
        print(f"missing command module: {module_name}", file=sys.stderr)
        return 2
    if os.environ.get("GX3_MCP_SANDBOX_ROOT"):
        # The explicit MCP child installed the write guard before importing
        # gx3_cli. Dispatch in-process so nested Python startup hooks cannot
        # skip that guard in another interpreter.
        from gx3cli.gx3_mcp_fs_guard import guard_installed
        if not guard_installed():
            raise RuntimeError("MCP subprocess guard is not installed")
        if not root:
            return run_module_in_process(module_name, args)
        env = python_env(root)
        keys = (ROOT_ENV, LEGACY_ROOT_ENV)
        previous = {key: os.environ.get(key) for key in keys}
        try:
            for key in keys:
                os.environ[key] = env[key]
            return run_module_in_process(module_name, args)
        finally:
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
    completed = subprocess.run(
        [sys.executable, "-m", f"{PACKAGE}.{module_name}", *args],
        env=python_env(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if completed.stdout:
        print(completed.stdout, end="" if completed.stdout.endswith("\n") else "\n")
    if completed.stderr:
        if completed.returncode != 0 and "Traceback (most recent call last)" in completed.stderr:
            print(format_subprocess_failure(completed.stderr), file=sys.stderr)
        else:
            print(completed.stderr, end="" if completed.stderr.endswith("\n") else "\n", file=sys.stderr)
    return int(completed.returncode)


def root_from_index_db(db_path: str) -> str | None:
    path = Path(db_path)
    if not path.exists():
        return None
    try:
        con = sqlite3.connect(str(path))
        row = con.execute("select value from meta where key='root'").fetchone()
        con.close()
        return str(row[0]) if row else None
    except sqlite3.Error:
        return None


def index_db_for_root(root: str) -> str:
    root_path = Path(root)
    name = root_path.name
    if name.startswith("_extracted_"):
        name = name[len("_extracted_") :]
    label = re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("_") or "project"
    mcp_dir = mcp_workspace_dir(root_path)
    if mcp_dir is not None:
        return str(mcp_dir / f"{label}.sqlite")
    return str(Path(".gx3_index") / f"{label}.sqlite")


def pop_option(argv: list[str], option: str) -> tuple[str | None, list[str]]:
    out: list[str] = []
    found: str | None = None
    i = 0
    while i < len(argv):
        if argv[i] == option and i + 1 < len(argv):
            found = argv[i + 1]
            i += 2
        elif argv[i].startswith(option + "="):
            found = argv[i].split("=", 1)[1]
            i += 1
        else:
            out.append(argv[i])
            i += 1
    return found, out


def normalize_root_value(value: str) -> str:
    return str(resolve_project_root(value))


def normalize_root_options(argv: list[str]) -> list[str]:
    out = list(argv)
    i = 0
    while i < len(out):
        if out[i] == "--root" and i + 1 < len(out):
            out[i + 1] = normalize_root_value(out[i + 1])
            i += 2
            continue
        if out[i].startswith("--root="):
            out[i] = "--root=" + normalize_root_value(out[i].split("=", 1)[1])
        i += 1
    return out


def normalize_project_arg(value: str) -> str:
    if "=" not in value:
        return normalize_root_value(value)
    label, root = value.split("=", 1)
    return f"{label}={normalize_root_value(root)}"


def normalize_project_options(argv: list[str]) -> list[str]:
    out = list(argv)
    i = 0
    while i < len(out):
        if out[i] == "--project" and i + 1 < len(out):
            out[i + 1] = normalize_project_arg(out[i + 1])
            i += 2
            continue
        if out[i].startswith("--project="):
            out[i] = "--project=" + normalize_project_arg(out[i].split("=", 1)[1])
        i += 1
    return out


def normalize_positional_project_root(command: str, argv: list[str]) -> list[str]:
    if command not in {"review", "lint"} or not argv or argv[0].startswith("-"):
        return argv
    out = list(argv)
    out[0] = normalize_root_value(out[0])
    return out


SETUP_FAILURE_PATTERNS = (
    "FileNotFoundError",
    "NotADirectoryError",
    "PermissionError",
    "IsADirectoryError",
    "no such table",
    "no such file",
    "unable to open database file",
    "db not found",
    "not found:",
    "ModuleNotFoundError",
    "ImportError",
)


def is_setup_failure(reason: str) -> bool:
    lowered = reason.lower()
    return any(pattern.lower() in lowered for pattern in SETUP_FAILURE_PATTERNS)


def format_subprocess_failure(stderr: str) -> str:
    last_line = next((line for line in reversed(stderr.splitlines()) if line.strip()), "unknown parser failure")
    if is_setup_failure(last_line):
        return "\n".join(
            [
                "ERROR: GX3 command could not read what it was pointed at.",
                f"Reason: {last_line}",
                "",
                "This is a path or setup problem, not a parser gap. Check that:",
                "",
                "1. The project root is the one you meant:",
                "     gx3-cli doctor --root <project>",
                "2. The databases it needs exist and are current:",
                "     gx3-cli index-lite build --root <project>",
                "     gx3-cli xref build --root <project>",
                "3. The output directory you passed exists and is writable.",
            ]
        )
    return "\n".join(
        [
            "ERROR: GX3 command failed while reading this project.",
            f"Reason: {last_line}",
            "",
            "This may be an unsupported GX Works3 format or a parser coverage gap.",
            "",
            "1. See which rows could not be parsed:",
            "     gx3-cli parse-gaps --root <project>",
            "2. Build a redacted bundle (no ladder body, no device comments):",
            "     gx3-cli support-bundle --root <project>",
            "3. Report it, and attach that bundle:",
            f"     {REPORT_URL}",
            "",
            "Reports are what fix parser gaps. Do not paste project data,",
            "device comments, equipment names or addresses -- the bundle is",
            "redacted for exactly that reason.",
        ]
    )


def print_help() -> None:
    print(
        "\n".join(
            [
                "Project analysis CLI",
                "",
                "Usage:",
                "  gx3-cli list",
                "  gx3-cli context [--root ROOT]",
                "  gx3-cli quick-device DEVICE [extra trace args...]",
                "  gx3-cli <command> [command args...]",
                "  gx3-cli help <command>",
                "  gx3-cli guide --root <project>",
                "",
                "Global options:",
                "  --no-color     disable ANSI color output; NO_COLOR is also honored",
                "",
                "Run these first, in order:",
                "  1. doctor --root <project>",
                "       confirm the project reads",
                "  2. xref build --root <project>",
                "       required by almost everything below",
                "  3. rung-text --root <project> --comments",
                "       one line per rung, with / for B contacts and every device comment;",
                "       use this to read logic",
                "  4. trace-device <coil> --root <project> --compact --ja",
                "       walks upstream to physical inputs and states what it could not model",
                "",
                "Then, if needed:",
                "  gx3-cli ladder-export-svg <PROGRAM_OR_LDDB> --root <project> -o ladder.svg",
                "       export a GX Works3 ladder diagram as an SVG image",
                "       ladder-layout still exports coordinate JSON (default) or --format svg",
                "  semantic-diff <old-project> <new-project>",
                "       compare two revisions",
                "  change-impact",
                "       use semantic-diff, xref downstream, or impact-add-nc depending on the change",
                "",
                "For project-specific advice:",
                "  gx3-cli guide --root <project>",
                "",
                *command_group_lines(),
                "",
                "Common examples:",
                "  gx3-cli trace-device <DEVICE> --max-depth 3 --format text -o outputs\\device_trace.txt",
                "  gx3-cli trace-device <DEVICE> --strict-logic --max-depth 3 -o outputs\\device_strict_trace.txt",
                "  gx3-cli dependency-flow <DEVICE> -o outputs\\device_dependency_flow.md",
                "  gx3-cli ladder-diagram <DEVICE> --format markdown -o outputs\\device_ladder.md",
                "  gx3-cli matiec-st <DEVICE> -o outputs\\device_matiec.st",
                "  gx3-cli project-survey --output-dir outputs --prefix project_survey",
                "  gx3-cli external-inputs --output-dir outputs",
                "  gx3-cli review --prefix project_review",
                "  gx3-cli lint .\\_extracted_Project --xref-db .\\.gx3_index\\Project_xref.sqlite",
                "",
                "Use `gx3-cli list` to see available commands.",
            ]
        )
    )


def list_commands() -> None:
    width = max(len(name) for name in [*COMMANDS, "all-reports"])
    print("Available commands:")
    extra = {
        "all-reports": CommandSpec("", "run the main read-only report generators in sequence", "Reports"),
        "context": CommandSpec("", "print compact analysis entry points and ignore rules", "Getting Started"),
        "quick-device": CommandSpec("", "compact strict trace for one device", "Analysis"),
        "query-device": CommandSpec("", "query one device from the lightweight SQLite index", "Search"),
        "query-comment": CommandSpec("", "search comments from the lightweight SQLite index", "Search"),
        "query-external": CommandSpec("", "query external/HMI/communication boundary devices", "Search"),
        "query-cycle": CommandSpec("", "list cycle/step coils from the lightweight SQLite index", "Search"),
        "device-map": CommandSpec("", "device-type usage ranges, density, and free gaps from the SQLite index", "Search"),
    }
    all_specs = {**COMMANDS, **extra}
    for category, description in COMMAND_CATEGORIES:
        names = sorted(name for name, spec in all_specs.items() if spec.category == category)
        if not names:
            continue
        print("")
        print(f"{category}: {description}")
        for name in names:
            print(f"  {name:<{width}}  {all_specs[name].summary}")
    other = sorted(name for name, spec in all_specs.items() if spec.category not in {c[0] for c in COMMAND_CATEGORIES})
    if other:
        print("")
        print("Other: Lower-level commands kept for compatibility.")
        for name in other:
            print(f"  {name:<{width}}  {all_specs[name].summary}")
    print("")
    print("Pass command arguments after the command name. Example:")
    print("  gx3-cli trace-device <DEVICE> --max-depth 3")


def strip_global_flags(argv: list[str]) -> list[str]:
    return [arg for arg in argv if arg != "--no-color"]


def color_enabled(no_color: bool = False) -> bool:
    return not no_color and "NO_COLOR" not in os.environ and bool(getattr(sys.stdout, "isatty", lambda: False)())


def latest_survey_index(output_dir: Path) -> Path:
    candidates = sorted(
        output_dir.glob("*_survey_index.md"),
        key=lambda p: (p.stat().st_mtime, p.name),
        reverse=True,
    )
    if candidates:
        return candidates[0]
    return output_dir / f"{default_output_prefix('survey')}_index.md"


def survey_prefix_from_index(path: Path) -> str:
    suffix = "_index.md"
    return path.name[: -len(suffix)] if path.name.endswith(suffix) else default_output_prefix("survey")


def project_label_from_survey_prefix(prefix: str) -> str:
    return prefix[: -len("_survey")] if prefix.endswith("_survey") else prefix


def project_label_from_root(root: Path) -> str:
    name = root.name
    if name.startswith("_extracted_"):
        name = name[len("_extracted_") :]
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("_") or project_label_from_survey_prefix(default_output_prefix("survey"))


def survey_index_for_root(output_dir: Path, root: Path) -> Path:
    label = project_label_from_root(root)
    return output_dir / f"{label}_survey_index.md"


def latest_comm_prefix(output_dir: Path) -> str:
    candidates = sorted(
        output_dir.glob("*_comm_refresh_areas.csv"),
        key=lambda p: (p.stat().st_mtime, p.name),
        reverse=True,
    )
    if candidates:
        suffix = "_refresh_areas.csv"
        name = candidates[0].name
        return name[: -len(suffix)] if name.endswith(suffix) else default_comm_prefix()
    return default_comm_prefix()


def print_context(root: Path) -> None:
    output_dir = BASE_DIR / "outputs"
    survey_index = survey_index_for_root(output_dir, root)
    survey_prefix = survey_prefix_from_index(survey_index)
    compact_context = output_dir / f"{survey_prefix}_context_compact.md"
    project_label = project_label_from_root(root)
    comm_prefix = latest_comm_prefix(output_dir)
    db_path = Path(".gx3_index") / f"{project_label}.sqlite"
    agent_guide = BASE_DIR / "AGENT_GX3.md"
    print("GX3 compact analysis context")
    print("")
    print(f"Target root: {root}")
    print("")
    print("Read first:")
    for path in [agent_guide, survey_index, compact_context]:
        status = "OK" if path.exists() else "missing"
        try:
            rel = path.relative_to(BASE_DIR)
        except ValueError:
            rel = path
        print(f"  - {rel} [{status}]")
    print("")
    print("Preferred commands:")
    print(f"  gx3-cli index-lite build --root {root} --out {db_path} --comm-dir outputs --comm-prefix {comm_prefix}")
    print("  gx3-cli query-device DEVICE")
    print("  gx3-cli quick-device DEVICE --ja")
    print("  gx3-cli trace-device DEVICE --strict-logic --compact --max-depth 4")
    print("  gx3-cli ladder-diagram DEVICE --format markdown")
    print(f"  gx3-cli project-survey --root {root} --output-dir outputs --prefix {survey_prefix} --comm-dir outputs --comm-prefix {comm_prefix} --compact-md-only")
    print("")
    print("Ignore unless explicitly requested:")
    print("  - _ARCHIVE_DELETE_CANDIDATES_*/")
    print("  - _KEEP_*/")
    print("  - __pycache__/")
    print("")
    print("Answer shape:")
    print("  active ON condition / hold condition / disabled branch / external boundary / uncertainty")


def run_context(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="gx3-cli context")
    parser.add_argument("--root", default=str(default_project_root()), help="extracted project folder or .gx3")
    args = parser.parse_args(argv)
    root = Path(normalize_root_value(args.root))
    print_context(root)
    return 0


def run_quick_device(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="gx3_cli.py quick-device")
    parser.add_argument("device", help="target device")
    parser.add_argument("--root", default=str(default_project_root(BASE_DIR)), help="extracted project folder")
    parser.add_argument("--max-depth", default="4", help="maximum upstream depth")
    parser.add_argument("--max-devices", default="300", help="maximum devices to trace")
    parser.add_argument("--ja", action="store_true", help="use Japanese headings")
    args, extra = parser.parse_known_args(argv)
    args.root = normalize_root_value(args.root)

    trace_args = [
        args.device,
        "--root",
        args.root,
        "--strict-logic",
        "--compact",
        "--max-depth",
        str(args.max_depth),
        "--max-devices",
        str(args.max_devices),
    ]
    if args.ja:
        trace_args.append("--ja")
    trace_args.extend(extra)
    return run_python_script(COMMANDS["trace-device"].script, trace_args, root=args.root)


def run_index_query(subcommand: str, argv: list[str]) -> int:
    root, argv = pop_option(argv, "--root")
    db, argv_without_db = pop_option(argv, "--db")
    if root:
        root = normalize_root_value(root)
    if db:
        argv = [*argv_without_db, "--db", db]
    elif root:
        argv = [*argv_without_db, "--db", index_db_for_root(root)]
    if root:
        argv = [*argv, "--root", root]
    return run_python_script(COMMANDS["index-lite"].script, [subcommand, *argv])


GLOBAL_ROOT_BEFORE_SUBCOMMAND = {"xref", "alarm-map"}

INDEX_QUERY_COMMANDS = {
    "query-device": "device",
    "query-comment": "comment",
    "query-external": "external",
    "query-cycle": "cycle",
    "device-map": "device-map",
}

TOOLS_COMMANDS = {
    "tools",
    "inspect",
    "sourceinfo",
    "version",
    "ip-map",
    "scon-map",
    "query-instruction",
    "diff",
    "block-context",
    "same-row",
    "signal-classify",
    "impact-add-nc",
    "state-chain",
}


def hoist_global_options(argv: list[str]) -> list[str]:
    out = list(argv)
    prefix: list[str] = []
    for option in ("--root", "--db"):
        value, out = pop_option(out, option)
        if value is not None:
            prefix.extend([option, value])
    return [*prefix, *out]


def run_root_command(command: str, spec: CommandSpec, argv: list[str]) -> int:
    if command in GLOBAL_ROOT_BEFORE_SUBCOMMAND:
        argv = hoist_global_options(argv)
    if command in {"doctor", "csv-export"}:
        argv = normalize_project_options(argv)
    else:
        argv = normalize_project_options(normalize_root_options(argv))
    argv = normalize_positional_project_root(command, argv)
    db, stripped = pop_option(argv, "--db")
    if db and command in {"trace-device", "dependency-flow", "ladder-diagram", "matiec-st"}:
        root = root_from_index_db(db)
        if root and "--root" not in stripped and not any(a.startswith("--root=") for a in stripped):
            stripped.extend(["--root", root])
        return run_python_script(spec.script, stripped, root=root)
    requested_root, _ = pop_option(list(argv), "--root")
    return run_python_script(spec.script, argv, root=requested_root)


def run_tools_command(command: str, argv: list[str]) -> int:
    tool_args = argv if command == "tools" else [command, *argv]
    return run_python_script("gx3_tools.py", tool_args)


def with_help_flag(argv: list[str]) -> list[str]:
    return argv if any(arg in {"-h", "--help"} for arg in argv) else [*argv, "--help"]


def run_all_reports(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="gx3_cli.py all-reports")
    parser.add_argument("--root", default=str(default_project_root()))
    parser.add_argument("--prefix", default=default_output_prefix("review"))
    parser.add_argument("--skip-comm", action="store_true")
    parser.add_argument("--skip-hmi", action="store_true")
    parser.add_argument("--skip-used-devices", action="store_true")
    parser.add_argument("--skip-extended-instructions", action="store_true")
    parser.add_argument("--skip-review", action="store_true")
    args = parser.parse_args(argv)
    args.root = normalize_root_value(args.root)

    steps: list[tuple[str, list[str]]] = []
    if not args.skip_comm:
        steps.append(("comm-refresh", ["--root", args.root]))
        steps.append(("comm-detail", ["--root", args.root]))
    if not args.skip_hmi:
        steps.append(("hmi-build-info", []))
    if not args.skip_used_devices:
        steps.append(("used-devices", []))
    if not args.skip_extended_instructions:
        steps.append(("extended-instructions", []))
    if not args.skip_review:
        steps.append(("review", [args.root, "--prefix", args.prefix]))

    for command, command_args in steps:
        spec = COMMANDS[command]
        print(f"\n==> {command}: {spec.summary}")
        code = run_python_script(spec.script, command_args, root=args.root)
        if code != 0:
            print(f"command failed: {command} (exit {code})", file=sys.stderr)
            return code
    print("\nall reports completed")
    return 0


def print_command_help(args: list[str]) -> int:
    if not args:
        print_help()
        return 0
    command = args[0]
    rest = args[1:]
    if command in INDEX_QUERY_COMMANDS:
        return run_python_script(COMMANDS["index-lite"].script, with_help_flag([INDEX_QUERY_COMMANDS[command], *rest]))
    if command == "context":
        return run_context(with_help_flag(rest))
    if command == "quick-device":
        print("Usage: gx3-cli quick-device DEVICE [extra trace args...]")
        print("Runs trace-device with --strict-logic --compact and a bounded default depth.")
        return 0
    if command == "all-reports":
        print("Usage: gx3-cli all-reports [--root ROOT] [--prefix PREFIX] [--skip-comm] [--skip-hmi]")
        print("Runs the main read-only report generators in sequence.")
        return 0
    if command == "mcp-server":
        print("Usage: gx3-cli mcp-server [--version]")
        print("Starts the stdio MCP server.")
        return 0
    if command in TOOLS_COMMANDS:
        return run_tools_command(command, with_help_flag(rest))
    if command in COMMANDS:
        spec = COMMANDS[command]
        return run_python_script(spec.script, with_help_flag(rest))
    print(f"unknown command: {command}", file=sys.stderr)
    print("Run `gx3-cli list` for available commands.", file=sys.stderr)
    return 2


# Commands whose execution does not auto-select one GX3 project from the cwd.
# They either do no project analysis, or require their own explicit input(s).
NO_PROJECT_COMMANDS = {
    "list",
    "help",
    "mcp-server",
    "live-read",
    "synthetic-project",
    "failure-corpus",
    "gtx-probe",
    "link-map",
}

# Only these commands accept GX3 projects as positional arguments. A `.gx3`
# string elsewhere (for example an output file option) must never suppress the
# ambiguity guard for a command that would otherwise auto-detect a root.
POSITIONAL_PROJECT_COUNTS = {
    "review": 1,
    "lint": 1,
    "semantic-diff": 2,
    "change-impact": 2,
    "diff": 2,
}


def _looks_like_explicit_project(value: str) -> bool:
    if value.startswith("-"):
        return False
    path = Path(value)
    if value.lower().endswith(".gx3"):
        return True
    try:
        return is_extracted_gx3_root(path)
    except OSError:
        return False


def _has_explicit_positional_projects(command: str, rest: list[str]) -> bool:
    required = POSITIONAL_PROJECT_COUNTS.get(command)
    if required is None:
        return False
    return sum(1 for item in rest if _looks_like_explicit_project(item)) >= required


def _index_project_roots(base: Path | None = None) -> list[Path]:
    """All existing project roots named by local index/xref metadata.

    `default_project_root()` historically chose the newest index DB. The CLI's
    ambiguity guard must see every distinct root those DBs point at before that
    fallback can happen, otherwise two internally valid indexes still become a
    silent newest-file guess.
    """
    base = (base or Path.cwd()).resolve()
    index_dir = base / ".gx3_index"
    if not index_dir.is_dir():
        return []
    seen: dict[Path, None] = {}
    for db in sorted(index_dir.glob("*.sqlite")):
        con: sqlite3.Connection | None = None
        try:
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            row = con.execute("select value from meta where key='root'").fetchone()
        except sqlite3.Error:
            continue
        finally:
            if con is not None:
                con.close()
        if not row or not row[0]:
            continue
        raw = Path(str(row[0])).expanduser()
        candidate = raw if raw.is_absolute() else base / raw
        if not candidate.exists():
            continue
        try:
            resolved = candidate.resolve()
        except OSError:
            resolved = candidate
        seen.setdefault(resolved, None)
    return list(seen)


def _all_candidate_roots(base: Path | None = None) -> list[Path]:
    seen: dict[Path, None] = {}
    for path in [*candidate_roots(base), *_index_project_roots(base)]:
        try:
            resolved = path.resolve()
        except OSError:
            resolved = path
        seen.setdefault(resolved, None)
    return list(seen)


def ambiguous_project(command: str, rest: list[str]) -> str:
    """Refuse to guess which project, when more than one is in reach."""
    if command in NO_PROJECT_COMMANDS:
        return ""
    if "--root" in rest or any(item.startswith("--root=") for item in rest):
        return ""
    if {"-h", "--help"} & set(rest):
        return ""
    if first_env(ROOT_ENV, LEGACY_ROOT_ENV):
        return ""
    if _has_explicit_positional_projects(command, rest):
        return ""

    candidates = _all_candidate_roots()
    if len(candidates) < 2:
        return ""
    listed = chr(10).join(f"  {path}" for path in candidates[:10])
    more = ""
    if len(candidates) > 10:
        more = chr(10) + f"  ... {len(candidates) - 10} more"
    return (
        "more than one project is here, and picking one for you would be a guess:"
        + chr(10) + listed + more + chr(10)
        + f"Name it: gx3-cli {command} --root <project>   (or set {ROOT_ENV})"
    )


def main(argv: list[str] | None = None) -> int:
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = list(sys.argv[1:] if argv is None else argv)
    no_color = "--no-color" in args
    color_enabled(no_color)
    args = strip_global_flags(args)
    if args and args[0] in {"--version", "-V"}:
        print(version_line("gx3-cli"))
        return 0
    if args and args[0] == "help":
        return print_command_help(args[1:])
    if not args or args[0] in {"-h", "--help"}:
        print_help()
        return 0

    command = args[0]
    rest = args[1:]

    ambiguity = ambiguous_project(command, rest)
    if ambiguity:
        print(ambiguity)
        return 1

    try:
        if command == "list":
            list_commands()
            return 0
        if command == "context":
            return run_context(rest)
        if command == "quick-device":
            return run_quick_device(rest)
        if command == "query-device":
            return run_index_query("device", rest)
        if command == "query-comment":
            return run_index_query("comment", rest)
        if command == "query-external":
            return run_index_query("external", rest)
        if command == "query-cycle":
            return run_index_query("cycle", rest)
        if command == "device-map":
            return run_index_query("device-map", rest)
        if command == "instruction-coverage":
            return run_python_script(COMMANDS["coverage"].script, normalize_root_options(hoist_global_options(["instructions", *rest])))
        if command == "device-coverage":
            return run_python_script(COMMANDS["coverage"].script, normalize_root_options(hoist_global_options(["devices", *rest])))
        if command == "all-reports":
            return run_all_reports(rest)
        if command == "mcp-server":
            from gx3cli.gx3_mcp_server import main as mcp_main

            return mcp_main(rest)
        if command in TOOLS_COMMANDS:
            return run_tools_command(command, normalize_root_options(rest))
        if command in COMMANDS:
            spec = COMMANDS[command]
            return run_root_command(command, spec, rest)
    except ProjectRootError as exc:
        print(project_root_error_message(str(exc)), file=sys.stderr)
        return 2

    print(f"unknown command: {command}", file=sys.stderr)
    print("Run `gx3-cli list` for available commands.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
