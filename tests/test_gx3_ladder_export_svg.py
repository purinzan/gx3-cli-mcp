from __future__ import annotations

"""SVG discovery and compatibility through the real CLI and MCP subprocesses.

Fixtures are synthetic LDDB rows or the public demo generator. No renderer or
MCP filesystem guard is replaced: byte equality and rejected writes exercise
the same paths a CLI user or MCP client takes.
"""

import json
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from gx3cli.gx3_mcp_server import handle
from gx3cli.gx3_synthetic_project import _create_demo_comment_db, create_synthetic_gx3_archive
from test_gx3_cli_root_passthrough import run_cli
from test_gx3_mcp_filesystem import mcp_output, text
from test_gx3_mcp_workspace import _mcp_call
from test_gx3_shared_reach import coil, write_program


PROGRAM = "001_LDDB.db"


def project(work: Path) -> Path:
    root = work / "synthetic project"
    write_program(root, [
        ("_guid/one", coil("a", 1, 100)),
        ("_guid/two", coil("b", 2, 101)),
        ("_guid/three", coil("a", 3, 102)),
    ])
    (root / "UnitConfig.dat").write_text("synthetic fixture\n", encoding="utf-8")
    return root


def cli(work: Path, command: str, root: Path, *args: str) -> str:
    result = run_cli(work, [command, PROGRAM, "--root", str(root), *args])
    assert result.returncode == 0, result.stdout
    return result.stdout


def assert_svg(value: str, *devices: str) -> None:
    svg = ET.fromstring(value)
    assert svg.tag == "{http://www.w3.org/2000/svg}svg", svg.tag
    labels = set(svg.itertext())
    for device in devices:
        assert device in labels, (device, labels)


def call(name: str, arguments: dict[str, object]) -> dict[str, object]:
    response = handle({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    })
    assert response is not None
    return response["result"]


def export_call(route: str, root: Path, **options: str) -> dict[str, object]:
    if route == "typed":
        return call("gx3_ladder_export_svg", {"root": str(root), "program": PROGRAM, **options})
    args = [PROGRAM]
    if route == "ladder-layout":
        args += ["--format", "svg"]
    for key, value in options.items():
        args += [{"output": "-o", "pos_range": "--pos-range", "device": "--device"}[key], value]
    return call("gx3_run_command", {"command": route, "root": str(root), "args": args})


def test_cli_help_names_svg_export_and_retains_coordinate_json() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for args in (["--help"], ["list"]):
            result = run_cli(work, args)
            assert result.returncode == 0, result.stdout
            assert "ladder-export-svg" in result.stdout, result.stdout
            assert "ladder-layout" in result.stdout, result.stdout
            assert "SVG" in result.stdout and "JSON" in result.stdout, result.stdout
        for command in ("ladder-export-svg", "ladder-layout"):
            for args in ([command, "--help"], ["help", command]):
                result = run_cli(work, args)
                assert result.returncode == 0, result.stdout
                assert f"gx3-cli {command}" in result.stdout, result.stdout
                assert "ladder-layout" in result.stdout and "ladder-export-svg" in result.stdout
                assert "--device" in result.stdout and "--pos-range" in result.stdout


def test_cli_svg_is_identical_and_old_json_default_is_unchanged() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        root = project(work)
        old_svg = cli(work, "ladder-layout", root, "--format", "svg")
        new_svg = cli(work, "ladder-export-svg", root)
        assert_svg(new_svg, "M100", "M101", "M102")
        assert new_svg == old_svg
        assert cli(work, "ladder-export-svg", root, "--format", "svg") == old_svg
        default_json = cli(work, "ladder-layout", root)
        assert default_json == cli(work, "ladder-layout", root, "--format", "json")
        payload = json.loads(default_json)
        assert payload["program"] == PROGRAM and len(payload["rungs"]) == 3, payload


def test_cli_filters_and_empty_selection_share_the_existing_exporter() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        root = project(work)
        for flags, count in (
            (("--device", "M101"), 1),
            (("--pos-range", "16-16"), 1),
            (("--device", "M101", "--pos-range", "0-16"), 1),
            (("--device", "M999"), 0),
        ):
            old_svg = cli(work, "ladder-layout", root, "--format", "svg", *flags)
            new_svg = cli(work, "ladder-export-svg", root, *flags)
            assert new_svg == old_svg
            assert_svg(new_svg, *("M101",) if count else ())
            payload = json.loads(cli(work, "ladder-layout", root, *flags))
            assert len(payload["rungs"]) == count, payload
            assert "M100" not in new_svg and "M102" not in new_svg


def test_cli_output_files_match_stdout_with_both_output_spellings() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        root = project(work)
        expected = cli(work, "ladder-export-svg", root)
        for command in ("ladder-export-svg", "ladder-layout"):
            for flag in ("-o", "--output"):
                output = work / command / flag.lstrip("-") / "ラダー image.svg"
                extra = ("--format", "svg") if command == "ladder-layout" else ()
                result = cli(work, command, root, *extra, flag, str(output))
                assert "written:" in result and "3 rungs" in result, result
                assert output.read_bytes() == expected.encode("utf-8")


def test_readme_demo_archive_works_with_the_svg_entry() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        archive = work / "demo.gx3"
        generated = run_cli(work, ["synthetic-project", str(archive), "--profile", "demo-line"])
        assert generated.returncode == 0, generated.stdout
        output = work / "ladder.svg"
        cli(work, "ladder-export-svg", archive, "-o", str(output))
        expected = cli(work, "ladder-layout", archive, "--format", "svg")
        assert output.read_bytes() == expected.encode("utf-8")
        assert_svg(expected)
        assert "<text" in expected


def test_svg_entry_rejects_missing_program_bad_filters_and_json() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        root = project(work)
        for args in (
            ["--root", str(root)],
            [PROGRAM, "--root", str(root), "--format", "json"],
            [PROGRAM, "--root", str(root), "--pos-range", "bad"],
            [PROGRAM, "--root", str(root), "--unknown"],
        ):
            result = run_cli(work, ["ladder-export-svg", *args])
            assert result.returncode != 0, result.stdout
            assert "<svg" not in result.stdout, result.stdout
        output = work / "no-json.svg"
        result = run_cli(work, ["ladder-export-svg", PROGRAM, "--root", str(root),
                                "--format", "json", "-o", str(output)])
        assert result.returncode != 0 and not output.exists(), result.stdout


def test_mcp_discovers_dedicated_svg_tool_and_keeps_the_generic_routes() -> None:
    response = handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
    assert response is not None
    tools = {tool["name"]: tool for tool in response["result"]["tools"]}
    svg = tools["gx3_ladder_export_svg"]
    assert "SVG" in svg["description"] and "gx3-cli ladder-export-svg" in svg["description"]
    assert svg["inputSchema"]["required"] == ["program", "root"]
    properties = svg["inputSchema"]["properties"]
    assert "GX3_MCP_OUTPUT_DIR" in properties["output"]["description"]
    assert properties["comments"]["enum"] == ["on", "off", "legacy"]
    assert properties["profile"]["enum"] == ["gxworks3-samples", "legacy"]
    assert [properties["comment_lines"][key] for key in ("type", "minimum", "maximum")] == ["integer", 1, 3]
    assert "gx3_ladder_export_svg" in tools["gx3_ladder_print"]["description"]
    assert "ladder-layout" in tools["gx3_run_command"]["description"]
    commands = text(call("gx3_list_commands", {}))
    assert "ladder-export-svg" in commands and "ladder-layout" in commands, commands
    init = handle({"jsonrpc": "2.0", "id": 2, "method": "initialize", "params": {}})
    assert init is not None
    instructions = init["result"]["instructions"]
    assert "gx3_ladder_export_svg" in instructions and "gx3_ladder_print" in instructions
    assert "NEVER name a device without its device comment" in instructions
    assert "never with JSON" in instructions


def test_mcp_stdout_and_filtering_match_cli_for_all_three_routes() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        root = project(work)
        sandbox = work / "mcp-output"
        for options in ({}, {"device": "M101"}, {"pos_range": "16-16"}):
            flags = [part for key, value in options.items()
                     for part in ({"device": "--device", "pos_range": "--pos-range"}[key], value)]
            expected = cli(work, "ladder-export-svg", root, *flags).strip()
            with mcp_output(sandbox):
                for route in ("typed", "ladder-export-svg", "ladder-layout"):
                    result = export_call(route, root, **options)
                    assert result["isError"] is False, text(result)
                    assert text(result).removeprefix("exit_code=0\n").strip() == expected, text(result)
        expected_json = json.loads(cli(work, "ladder-layout", root))
        with mcp_output(sandbox):
            result = call("gx3_run_command", {"command": "ladder-layout", "root": str(root), "args": [PROGRAM]})
        assert result["isError"] is False, text(result)
        # MCP canonicalizes its root before launching the CLI. On macOS the
        # same temporary folder has /var and /private/var spellings.
        assert json.loads(text(result).removeprefix("exit_code=0\n")) == {
            **expected_json, "root": str(root.resolve()),
        }


def test_mcp_archives_keep_the_existing_extraction_cache_boundary() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        sandbox = work / "mcp-output"
        sandbox.mkdir()
        inside = create_synthetic_gx3_archive(sandbox / "inside.gx3")
        outside = create_synthetic_gx3_archive(work / "outside.gx3")
        with mcp_output(sandbox):
            for route in ("typed", "ladder-export-svg", "ladder-layout"):
                result = export_call(route, inside, output=f"{route}.svg")
                assert result["isError"] is False, text(result)
                assert_svg((sandbox / f"{route}.svg").read_text(encoding="utf-8"))
                blocked = export_call(route, outside, output="blocked.svg")
                assert blocked["isError"] is True, text(blocked)
        expected = cli(work, "ladder-layout", inside, "--format", "svg").encode("utf-8")
        for route in ("typed", "ladder-export-svg", "ladder-layout"):
            assert (sandbox / f"{route}.svg").read_bytes() == expected
        assert not (sandbox / "blocked.svg").exists()
        assert not (work / ".gx3_cache").exists()


def test_mcp_saves_inside_output_dir_and_rejects_absolute_and_relative_escapes() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        root = project(work)
        sandbox = work / "mcp-output"
        protected = work / "keep.svg"
        protected.write_text("keep me", encoding="utf-8")
        expected = cli(work, "ladder-export-svg", root).encode("utf-8")
        with mcp_output(sandbox):
            for route in ("typed", "ladder-export-svg", "ladder-layout"):
                for target in (f"{route}/ラダー image.svg", str(sandbox / f"{route}.svg")):
                    result = export_call(route, root, output=target)
                    assert result["isError"] is False, text(result)
                    assert (sandbox / target).read_bytes() == expected
                for target in (str(protected), "../keep.svg"):
                    result = export_call(route, root, output=target)
                    assert result["isError"] is True, text(result)
                    assert "sandbox blocked" in text(result), text(result)
                    assert protected.read_text(encoding="utf-8") == "keep me"


def test_mcp_symlink_output_escape_is_rejected() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        root = project(work)
        sandbox = work / "mcp-output"
        outside = work / "outside"
        sandbox.mkdir()
        outside.mkdir()
        link = sandbox / "escape"
        try:
            link.symlink_to(outside, target_is_directory=True)
        except (OSError, NotImplementedError):
            print("SKIP SVG symlink test: platform does not permit creating symlinks")
            return
        with mcp_output(sandbox):
            for route in ("typed", "ladder-export-svg", "ladder-layout"):
                result = export_call(route, root, output="escape/ladder.svg")
                assert result["isError"] is True, text(result)
                assert "sandbox blocked" in text(result), text(result)
        assert not (outside / "ladder.svg").exists()



def _symbol_block(*elements: tuple[str, str, int, str, tuple[tuple[str, str, str], ...]]) -> str:
    """Compose tiny synthetic LDDB fixtures without mocking the CLI parser."""
    header = [token for role, _, _, _, args in elements for token in (role, *(a[0] for a in args))]
    sizes = ":".join(str(len(token)) for token in header)
    raw = []
    for role, kind, x, ct, args in elements:
        types = ":".join(f"as{{vt={a[1]}}}" for a in args)
        values = ":".join(a[2] for a in args)
        raw.append(f"e{{s=ce{{op={kind}{{op=#:ct={ct}:as=[{types}]}}:args=[{values}]}}:pos={x},0}}")
    return f"V1:{len(header)}:{sizes}:{':'.join(header)}:cb{{fg=fg{{dim=12x1:es=[{':'.join(raw)}]}}}}"


def test_opt_in_svg_distinguishes_falling_mef_and_pulse_plf_from_out() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        root = work / "symbols"
        m0 = ("M", "Abl", "d{s=#:a=0:vt=nn}")
        m1 = ("M", "Abl", "d{s=#:a=1:vt=nn}")
        t0 = ("T", "A16", "d{s=#:a=0:vt=nn}")
        k60 = ("K_1", "A16", "c{s=#:v=60}")
        contact = ("a", "ct", 0, "a", (m0,))
        coil_after_edge = ("c", "cl", 2, "a", (m1,))
        write_program(root, [
            ("_guid/falling", _symbol_block(contact, ("ME", "ct", 1, "f", ()), coil_after_edge)),
            ("_guid/rising", _symbol_block(contact, ("ME", "ct", 1, "p", ()), coil_after_edge)),
            ("_guid/pulse", _symbol_block(contact, ("PLF", "cl", 1, "a", (m1,)))),
            ("_guid/timer", _symbol_block(contact, ("OUT__16", "cl", 1, "a", (t0, k60)))),
            ("_guid/coil", _symbol_block(contact, ("c", "cl", 1, "a", (m1,)))),
        ])

        legacy = cli(work, "ladder-export-svg", root, "--svg-profile", "legacy")
        assert cli(work, "ladder-export-svg", root, "--svg-profile", "legacy", "--svg-symbol-profile", "legacy") == legacy
        assert 'class="cell-grid"' not in legacy and 'data-edge=' not in legacy
        assert 'rx="22" ry="15"' in legacy  # Old coil geometry remains selectable.
        candidate = cli(work, "ladder-export-svg", root)
        assert cli(work, "ladder-layout", root, "--format", "svg") == candidate
        assert cli(work, "ladder-export-svg", root, "--svg-profile", "gxworks3-samples") == candidate
        assert 'class="cell-grid"' in candidate and 'rx="10.7" ry="10.7"' in candidate
        checked = ET.fromstring(candidate)
        ns = {"svg": "http://www.w3.org/2000/svg"}
        falling, rising, pulse, timer, ordinary = checked.findall("svg:g", ns)

        for group, edge, sign in ((falling, "falling", 1), (rising, "rising", -1)):
            stem = group.find(f"svg:line[@data-edge='{edge}']", ns)
            arrowhead = group.find("svg:polygon[@class='mark-head']", ns)
            assert stem is not None and arrowhead is not None
            y1, y2 = (float(stem.attrib[k]) for k in ("y1", "y2"))
            assert sign * (y2 - y1) > 0
            polygon = [tuple(map(float, xy.split(","))) for xy in arrowhead.attrib["points"].split()]
            assert polygon[-1] == (float(stem.attrib["x1"]), y2)
            assert all(sign * (y2 - y) > 0 for _, y in polygon[:-1])
            # The edge detects the operation result; it is not a contact with bars.
            assert all(abs(float(bar.attrib["x1"]) - float(stem.attrib["x1"])) > 20
                       for bar in group.findall("svg:line[@class='symbol']", ns))

        assert pulse.find("svg:polygon[@class='mark-head']", ns) is None
        assert [e.text for e in pulse.findall("svg:text[@class='opcode-label']", ns)] == ["PLF"]
        assert [e.text for e in pulse.findall("svg:text[@class='operand-label']", ns)] == ["M1"]
        plf = pulse.find("svg:rect[@class='box']", ns)
        out = timer.find("svg:rect[@data-opcode='OUT']", ns)
        assert plf is not None and out is not None
        assert float(plf.attrib["width"]) == 198  # PLF dimensions are not measured; no forced geometry.
        assert float(out.attrib["width"]) == 312
        assert [e.text for e in timer.findall("svg:text[@class='operand-label']", ns)] == ["T0", "K60"]
        assert timer.find("svg:ellipse", ns) is None
        assert ordinary.find("svg:ellipse[@class='symbol']", ns) is not None
        assert ordinary.find("svg:rect[@class='box']", ns) is None

        json_output = work / "untouched.json"
        incompatible = run_cli(work, ["ladder-layout", PROGRAM, "--root", str(root),
                                      "--svg-profile", "gxworks3-samples", "-o", str(json_output)])
        assert incompatible.returncode == 2 and not json_output.exists(), incompatible.stdout



def _comment_project(root: Path) -> Path:
    x0 = ("X", "Abl", "d{s=#:a=0:vt=nn}")
    contact = ("a", "ct", 0, "a", (x0,))
    write_program(root, [
        (f"_guid/set{address}", _symbol_block(contact, ("SET", "cl", 1, "a", (
            ("M", "Abl", f"d{{s=#:a={address}:vt=nn}}"),
        ))))
        for address in (10, 11, 12)
    ])
    _create_demo_comment_db(root / "001_DC.db", [
        ("M11", "Ready"),
        ("M12", "Initial\nsetting\ncomplete"),
    ])
    return root


def test_gxworks3_comment_rows_are_reserved_not_fit_to_text() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        root = _comment_project(work / "comments")
        style = ("--svg-profile", "gxworks3-samples")
        ns = {"s": "http://www.w3.org/2000/svg"}
        render = lambda *flags: ET.fromstring(cli(work, "ladder-export-svg", root, *style, *flags))
        on, off, one = render(), render("--svg-comments", "off"), render("--svg-comment-lines", "1")
        assert ET.tostring(on) == ET.tostring(ET.fromstring(cli(work, "ladder-export-svg", root)))
        assert ET.tostring(off) == ET.tostring(ET.fromstring(cli(work, "ladder-export-svg", root, "--svg-comments", "off")))
        assert ET.tostring(on) == ET.tostring(render("--svg-comments", "on", "--svg-comment-lines", "3"))
        assert ET.tostring(on) == ET.tostring(ET.fromstring(
            cli(work, "ladder-layout", root, "--format", "svg", *style)
        ))

        def boxes(document):
            return document.findall("s:g/s:rect[@data-opcode='SET']", ns)

        def box_h(document):
            return [float(e.attrib["height"]) for e in boxes(document)]

        def cells(document):
            return [
                [e.text for e in group.findall(".//s:text[@class='paper-device-comment']", ns)]
                for group in document.findall("s:g", ns)
            ]

        def pitches(document):
            return [float(e.attrib["height"]) for e in document.findall("s:rect[@class='rung-bg']", ns)]

        assert cells(on) == [[], ["Ready"], ["Initial", "setting", "complete"]]
        assert cells(off) == [[], [], []] and off.find(".//s:text[@class='comment']", ns) is None
        assert cells(one) == [[], ["Ready"], ["Initial..."]]
        assert box_h(on) == [145.05] * 3 and box_h(one) == [102.25] * 3 and box_h(off) == [58] * 3
        assert pitches(on) == [191] * 3 and pitches(one) == [148.2] * 3 and pitches(off) == [86] * 3
        assert [int(d.attrib["height"]) for d in (on, one, off)] == [617, 489, 302]
        for document in (on, off, one):
            assert [e.text for e in document.findall(".//s:text[@class='operand-label']", ns)] == ["M10", "M11", "M12"]
            assert [float(e.attrib["width"]) for e in boxes(document)] == [208] * 3
            assert [float(e.attrib["width"]) for e in document.findall(".//s:rect[@class='opcode-cell']", ns)] == [104] * 3
            for box, separator in zip(boxes(document), document.findall(".//s:line[@class='box-separator']", ns)):
                assert float(separator.attrib["x1"]) - float(box.attrib["x"]) == 104
                assert float(separator.attrib["y1"]) == float(box.attrib["y"])
                assert abs(float(separator.attrib["y2"]) - float(box.attrib["y"]) - float(box.attrib["height"])) < 0.01
        assert [float(e.attrib["y"]) for e in on.findall(".//s:svg[@class='paper-comment-cell']/s:text", ns)] == [72, 72, 93.4, 114.8]
        invalid = run_cli(work, ["ladder-export-svg", PROGRAM, "--root", str(root), *style,
                                 "--svg-comments", "off", "--svg-comment-lines", "1"])
        assert invalid.returncode == 2, invalid.stdout
        stored = json.loads(cli(work, "ladder-layout", root))
        assert stored["rungs"][2]["elements"][-1]["operand_comments"][0]["comment"] == "Initial\nsetting\ncomplete"


def test_default_svg_and_comment_controls_through_real_mcp_stdio() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        root = _comment_project(work / "comments")
        output = work / "mcp-output"
        raw = {"root": str(root), "program": PROGRAM}
        cli_on = cli(work, "ladder-export-svg", root).strip()
        cli_off = cli(work, "ladder-export-svg", root, "--svg-comments", "off")
        cli_one = cli(work, "ladder-export-svg", root, "--svg-comment-lines", "1").strip()

        typed = "gx3_ladder_export_svg"
        generic = "gx3_run_command"
        def result(name, arguments):
            return _mcp_call(output, work, name, arguments).split("\n", 1)[1]

        assert result(typed, raw) == cli_on
        assert result(typed, {**raw, "comment_lines": 1}) == cli_one
        assert "hidden.svg" in result(typed, {**raw, "comments": "off", "output": "hidden.svg"})
        assert (output / "hidden.svg").read_bytes() == cli_off.encode("utf-8")
        assert result(generic, {"command": "ladder-layout", "root": str(root),
                                "args": [PROGRAM, "--format", "svg", "--svg-comments", "off"]}) == cli_off.strip()
        assert result(typed, {**raw, "profile": "legacy"}) == cli(work, "ladder-export-svg", root, "--svg-profile", "legacy").strip()

        with mcp_output(output):
            for opts in ({"comments": "bad"}, {"comment_lines": 0}, {"comment_lines": True},
                         {"comment_lines": "1"}, {"comments": "off", "comment_lines": 1}):
                invalid = export_call("typed", root, **opts, output="invalid.svg")
                assert invalid["isError"] is True, text(invalid)
                assert not (output / "invalid.svg").exists()


def main() -> int:
    tests = [(name, obj) for name, obj in sorted(globals().items())
             if name.startswith("test_") and callable(obj)]
    for _name, test in tests:
        test()
    print(f"{len(tests)} ladder SVG export checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
