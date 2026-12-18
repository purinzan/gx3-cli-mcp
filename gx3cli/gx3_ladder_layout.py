from __future__ import annotations

"""Build a coordinate-based visual IR for GX Works3 ladder rows.

The print renderer is the evidence view. This module is the viewer/export
surface: it keeps GX coordinates, decoded operands, comments, and simple SVG
geometry in structured form so a browser UI can render without reparsing the
fixed-width text output.
"""

import argparse
import html
import json
import math
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from gx3cli.gx3_ladder_logic import parse_dim
from gx3cli.gx3_ladder_print import (
    INLINE_SYMBOL_OPS,
    box_cells,
    comment_text_for,
    contact_mark,
    op_cells_of,
    fold_to_grid,
    display_x_for_op,
    text_width,
    wrap_display,
    load_print_comments,
    parse_rung,
    resolve_lddb,
)
from gx3cli.gx3_label_resolve import load_label_resolver
from gx3cli.gx3_program_map import load_program_map
from gx3cli.gx3_project_paths import default_project_root, resolve_project_root
from gx3cli.gx3_intermediate_tool import read_ladder_rows
from gx3cli.review_gx3_project import LadderRow


CELL_W = 104
CELL_H = 86
# The printed grid is twelve cells wide whatever a rung contains, and GX Works3
# draws it that way. Sizing each rung to its own contents instead made a page of
# rungs a ragged stack of different widths, with the right rail moving from one
# rung to the next.
GRID_CELLS = 12
RAIL_PAD = 32
ROW_PAD_Y = 22
CONTACT_W = 54
CONTACT_H = 26
COIL_W = 56
# Trial only: normalized from the i182 published 12-column reference.
# Y pitch is not identified; use the X scale isotropically for symbols only.
TRIAL_NO_SPACING = 20.4
TRIAL_NO_BAR_HEIGHT = 22.8
TRIAL_COIL_RADIUS = 10.7  # 23.4 outer diameter with 2 px outline
# Independent published teaching screen: 70 px columns, 46 px row pitch.
# The NC bars are 14 px apart and 15 px high; its slash spans 20 by 14 px.
TRIAL_NC_SPACING = 20.8
TRIAL_NC_BAR_HEIGHT = 22.29
TRIAL_NC_SLASH_HALF_W = 14.86
TRIAL_NC_SLASH_HALF_H = 10.4
TRIAL_COMPACT_ROW_H = 68.34
TRIAL_LABEL_GUTTER = 110
BOX_H = 58
# Optical trials only. Keep the pre-existing font stack; the published
# raster images do not establish either the Windows typeface or its baseline.
SVG_PROFILES = ("legacy", "gxworks3-samples")
DEFAULT_SVG_EXPORT_PROFILE = "gxworks3-samples"
GEOMETRY_PROFILES = ("legacy", "official-samples")
COMMENT_MODES = ("legacy", "on", "off")
# From GX Works3 Operating Manual sh081215engas, PDF page 371: SET/DTOP/CALL
# box top-to-bottom 96 px on the same comment-visible screen. Normalize the
# 12-column 826 px span to 104 px per cell. Reserving fewer lines is an
# experiment, not a measured GX Works3 setting. This is not Note/Statement.
PAPER_COMMENT_BOX_H = 145.05
PAPER_COMMENT_ROW_H = 191.0
PAPER_COMMENT_LINE_H = 21.4
PAPER_COMMENT_WIRE_Y = 61.95
PAPER_COMMENT_WIRE_IN_BOX = 37.77
PAPER_COMMENT_LINE_Y = 72
PAPER_COMMENT_LABEL_Y = 20
PAPER_COMMENT_MAX_LINES = 3
DEVICE_LABEL_PROFILES = ("legacy", "training", "i182")
SYMBOL_PROFILES = ("legacy", "official-samples")
PAPER_EDGE_HALF_SPACING = 11.24
PAPER_EDGE_HALF_HEIGHT = 11.24
PAPER_EDGE_HEAD_HALF_W = 8.43
# Unselected MOV in official iQ-R lesson: 16 px between its horizontal borders,
# or 23.77 px when a 70 px grid column is normalized to our 104 px.
PAPER_EDIT_MOV_BOX_H = 23.77


def _row_from_raw(lddb: str, raw: dict[str, object]) -> LadderRow:
    data = str(raw["data"])
    return LadderRow(
        lddb=lddb,
        pos=int(float(str(raw["pos"]))) if raw["pos"] is not None else None,
        block_id=str(raw["id"]),
        title="",
        blocktype=int(raw["blocktype"] or 0),
        rowsize=int(raw["rowsize"] or 0),
        data=data,
        dim="",
        operations=[],
        parse_status="",
    )


def _operand_comment(operand: str, comments: dict[tuple[str, int], str]) -> str:
    return comment_text_for(operand, comments)


def rung_layout(
    row: LadderRow,
    comments: dict[tuple[str, int], str] | None = None,
    labels: Any | None = None,
    step: int | None = None,
) -> dict[str, Any]:
    comments = comments or {}
    ops, verticals, wires = parse_rung(row, labels)
    width, height = parse_dim(row.dim) if row.dim else (0, 0)
    if not width or not height:
        from gx3cli.extract_gx3_extended_instruction_knowledge import extract_dim

        width, height = parse_dim(extract_dim(row.data))
    # A rung wider than the printed grid folds onto continuation rows, the way
    # the printed one does and on the same rule, so the two break in the same
    # place. Everything then lays out to one width.
    ops, verticals, wires, folds = fold_to_grid(ops, verticals, wires, GRID_CELLS)
    # Ends of wires and verticals are boundaries, not additional cells.
    max_x = max(
        [GRID_CELLS - 1, *[op.x + op_cells_of(op) - 1 for op in ops],
         *[wire[2] - 1 for wire in wires], *[x - 1 for x, _ in verticals]]
    )
    max_y = max([0 if folds else height - 1, *[op.y for op in ops], *[wire[1] for wire in wires], *[y for _, y in verticals], 0])
    max_y = max(max_y, *( [f["y"] for f in folds] or [0] ))

    elements: list[dict[str, Any]] = []
    for op in ops:
        operands = list(op.operands)
        primary = operands[0] if operands else ""
        if op.is_contact:
            kind = "contact"
            label = primary
        elif op.is_coil:
            kind = "coil"
            label = primary
        else:
            kind = "instruction"
            label = " ".join([op.opcode_text(), *operands]).strip()
        elements.append(
            {
                "kind": kind,
                "role": op.role,
                "opcode": op.opcode_text(),
                "x": op.x,
                "y": op.y,
                "display_x": display_x_for_op(op, ops, verticals, wires, GRID_CELLS),
                "ct_code": op.ct_code,
                "element_kind": op.element_kind,
                "operands": operands,
                "label": label,
                "comment": _operand_comment(primary, comments) if primary else "",
                "operand_comments": [
                    {"operand": operand, "comment": _operand_comment(operand, comments)}
                    for operand in operands
                ],
            }
        )

    return {
        "lddb": row.lddb,
        "pos": row.pos,
        "step": step,
        "block_id": row.block_id,
        "dim": {"width": max_x + 1, "height": max_y + 1},
        "elements": elements,
        "wires": [{"x1": x, "y": y, "x2": x2} for x, y, x2 in wires],
        "verticals": [{"x": x, "y1": y - 1, "y2": y} for x, y in verticals],
        "folds": folds,
    }


def _cell_center(x: int, y: int, y_offset: int = 0) -> tuple[int, int]:
    return RAIL_PAD + x * CELL_W + CELL_W // 2, y_offset + ROW_PAD_Y + y * CELL_H + CELL_H // 2


def _boundary_x(x: int) -> int:
    return RAIL_PAD + x * CELL_W


def _text(label: str, max_chars: int = 22) -> str:
    label = label.replace("\n", " ").strip()
    return label if len(label) <= max_chars else label[: max_chars - 1] + "..."


def _comment_lines(label: str, width: int = 12, max_lines: int = 2) -> list[str]:
    text = label.replace("\r", "").replace("\n", " ").strip()
    lines = wrap_display(text, width, max_lines)
    if sum(len(line) for line in lines) < len(text) and lines:
        tail = lines[-1]
        while tail and text_width(tail + "...") > width:
            tail = tail[:-1]
        lines[-1] = tail + "..."
    return lines


def _paper_comment_lines(label: str, limit: int, width: int = 12) -> list[str]:
    text = label.replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    if not text.strip():
        return []
    # Reserve geometry separately. Preserve stored hard breaks and show at
    # most the requested rows even if a fallback font/automatic wraps differ.
    lines: list[str] = []
    for paragraph in text.split("\n"):
        lines.extend(wrap_display(paragraph, width, limit + 1) or [""])
        if len(lines) > limit:
            tail = lines[limit - 1].rstrip()
            while text_width(tail + "...") > width:
                tail = tail[:-1]
            return [*lines[:limit - 1], tail + "..."]
    return lines


def _paper_comment_svg(
    text: str, left: float, top: float, width: float, height: float, y: float, limit: int,
) -> list[str]:
    wrapped = _paper_comment_lines(text, limit)
    if not wrapped:
        return []
    # Clip at the real cell boundary: fallback glyphs must not reach a
    # neighbouring operand or lower rung. Comments are always left-aligned.
    pad = 4.5
    return [
        f'<svg class="paper-comment-cell" x="{left + pad}" y="{top}" width="{max(1, width - pad * 2)}" height="{height}" overflow="hidden">',
        *(
            f'<text class="paper-device-comment" x="0" y="{y + i * PAPER_COMMENT_LINE_H:.2f}">{html.escape(line)}</text>'
            for i, line in enumerate(wrapped)
        ),
        "</svg>",
    ]


def _instruction_lines(element: dict[str, Any]) -> list[str]:
    opcode = str(element.get("opcode") or element.get("role") or "")
    operands = [str(value) for value in element.get("operands", [])]
    if not operands:
        return [opcode]
    if len(operands) <= 2:
        return [opcode, " ".join(operands)]
    return [opcode, *operands[:3]]


def _instruction_cell_texts(element: dict[str, Any]) -> list[str]:
    opcode = str(element.get("opcode") or element.get("role") or "")
    operands = [str(value) for value in element.get("operands", [])]
    return [opcode, *operands]


def _display_x(element: dict[str, Any], layout_width: int) -> int:
    if "display_x" in element:
        return int(element["display_x"])
    if element["kind"] == "coil":
        return max(0, layout_width - 1)
    if element["kind"] == "instruction" and element.get("element_kind") != "ct":
        return max(0, layout_width - _element_span(element, layout_width))
    return int(element["x"])


def _element_box(element: dict[str, Any], y_offset: int) -> tuple[int, int, int]:
    layout_width = int(element.get("_layout_width", 0) or int(element["x"]) + 1)
    x, y = _cell_center(_display_x(element, layout_width), int(element["y"]), y_offset)
    kind = element["kind"]
    if kind == "contact":
        return x - CONTACT_W // 2, x + CONTACT_W // 2, y
    if kind == "coil":
        return x - COIL_W // 2, x + COIL_W // 2, y
    instruction_lines = _instruction_lines(element)
    max_line = max((len(line) for line in instruction_lines), default=8)
    box_w = min(max(118, max_line * 8 + 26), 250)
    return x - box_w // 2, x + box_w // 2, y


def _element_span(element: dict[str, Any], layout_width: int) -> int:
    if element["kind"] in {"contact", "coil"}:
        return 1
    # Match the cell footprint used by the print renderer and grid folding.
    # Output instructions must not expand to consume the remaining power rail.
    return max(1, min(box_cells(element.get("operands", [])), layout_width - int(element["x"])))


def _contact_mark_svg(mark: str, x: int, y: float, *, compact_geometry: bool = False) -> list[str]:
    """Draw what a contact carries: the NC slash, or a rising/falling arrow.

    Without the arrows a rising-edge contact was drawn exactly like a level one,
    so the picture said "while this is on" where the ladder says "when it turns
    on".
    """
    if mark == "closed":
        if not compact_geometry:
            return [f'<line class="mark" x1="{x - 12}" y1="{y + 11}" x2="{x + 12}" y2="{y - 11}" />']
        dx, dy = TRIAL_NC_SLASH_HALF_W, TRIAL_NC_SLASH_HALF_H
        return [f'<line class="mark" x1="{x - dx}" y1="{y + dy}" x2="{x + dx}" y2="{y - dy}" style="stroke-width:1.5" />']
    if mark in ("rising", "falling"):
        up = mark == "rising"
        tip_y = y - 12 if up else y + 12
        tail_y = y + 12 if up else y - 12
        head = 5 if up else -5
        return [
            f'<line class="mark" x1="{x}" y1="{tail_y}" x2="{x}" y2="{tip_y}" />',
            f'<polyline class="mark-head" points="{x - 6},{tip_y + head} {x},{tip_y} {x + 6},{tip_y + head}" />',
        ]
    return []


def _paper_edge_mark_svg(mark: str, x: int, y: float) -> list[str]:
    sign = -1 if mark == "rising" else 1
    tip = y + sign * PAPER_EDGE_HALF_HEIGHT
    tail = y - sign * PAPER_EDGE_HALF_HEIGHT
    wing = tip - sign * 8.43
    inner = tip - sign * 4.22
    left, right = x - PAPER_EDGE_HEAD_HALF_W, x + PAPER_EDGE_HEAD_HALF_W
    return [
        f'<line class="mark" data-edge="{mark}" x1="{x}" y1="{tail}" x2="{x}" y2="{tip}" style="stroke-width:1.5" />',
        f'<polygon class="mark-head" points="{left},{wing} {x},{inner} {right},{wing} {x},{tip}" style="fill:#202832;stroke:none" />',
    ]


def _paper_box_cells(element: dict[str, Any]) -> bool:
    opcode = str(element.get("opcode", ""))
    operands = element.get("operands", [])
    kind = str(element.get("element_kind", ""))
    # Published full frames, not every operation that happens to have an operand.
    return (
        (opcode == "MOV" and len(operands) == 2 and kind != "ct")
        or (opcode in {"SET", "RST"} and len(operands) == 1 and kind != "ct")
        or (opcode == "OUT" and len(operands) == 2 and re.fullmatch(r"T[0-9]+", operands[0]) is not None and kind != "ct")
        or (opcode in {"<", ">"} and len(operands) == 2 and kind == "ct")
    )


def _inline_symbol_svg(opcode: str, x: int, y: float) -> list[str]:
    """INV as a slash on the wire, ME and MEF as the edge arrows."""
    if opcode == "INV":
        return [f'<line class="mark" x1="{x - 12}" y1="{y + 12}" x2="{x + 12}" y2="{y - 12}" />']
    return _contact_mark_svg("rising" if opcode == "ME" else "falling", x, y)


def _device_label_svg(label: str, x: int, y: float, old_offset: int, profile: str) -> str:
    # The offsets fit the visible ink's bottom relative to the wire, not an
    # inferred typographic baseline. Font family and nominal weight stay put.
    if profile == "training":
        offset = 17.2
        style = ' style="font-size:18px;fill:#4f4f4f"'
    elif profile == "i182":
        offset = 41.5
        style = ' style="font-size:19px;letter-spacing:1px;fill:#4d4d4d"'
    else:
        offset = old_offset
        style = ""
    return f'<text class="label" x="{x}" y="{y - offset}"{style}>{label}</text>'


def _svg_rung(
    layout: dict[str, Any], y_offset: float, *,
    pitch: float = CELL_H, top_pad: float = ROW_PAD_Y,
    compact_geometry: bool = False,
    device_label_profile: str = "legacy",
    symbol_profile: str = "legacy",
    comment_mode: str = "legacy", comment_lines: int = PAPER_COMMENT_MAX_LINES,
) -> list[str]:
    paper = symbol_profile == "official-samples"
    dim = layout["dim"]
    width = int(dim["width"])
    height = int(dim["height"])
    top = y_offset + top_pad
    bottom = top + max(1, height) * pitch

    def cy(row: int) -> float:
        y = top + row * pitch + (PAPER_COMMENT_WIRE_Y if comment_mode == "on" else pitch / 2)
        return int(y) if y.is_integer() else round(y, 4)
    left = RAIL_PAD
    right = RAIL_PAD + max(1, width) * CELL_W
    lines = [
        f'<line class="rail" x1="{left}" y1="{top}" x2="{left}" y2="{bottom}" />',
        f'<line class="rail" x1="{right}" y1="{top}" x2="{right}" y2="{bottom}" />',
    ]
    for wire in layout["wires"]:
        y = int(wire["y"])
        x1 = int(wire["x1"])
        x2 = int(wire["x2"])
        yy = cy(y)
        lines.append(f'<line class="wire" x1="{_boundary_x(x1)}" y1="{yy}" x2="{_boundary_x(x2)}" y2="{yy}" />')
    # A moved sink keeps its original input node through a display stem.
    for element in layout["elements"]:
        source = int(element["x"])
        display = _display_x(element, width)
        if display > source:
            yy = cy(int(element["y"]))
            lines.append(f'<line class="wire" x1="{_boundary_x(source)}" y1="{yy}" x2="{_boundary_x(display)}" y2="{yy}" />')
    for vertical in layout["verticals"]:
        x = _boundary_x(int(vertical["x"]))
        y1 = cy(int(vertical["y1"]))
        y2 = cy(int(vertical["y2"]))
        lines.append(f'<line class="wire" x1="{x}" y1="{y1}" x2="{x}" y2="{y2}" />')

    for element in layout["elements"]:
        grid_x = _display_x(element, width)
        grid_y = int(element["y"])
        span = _element_span(element, width)
        cell_left = _boundary_x(grid_x)
        cell_right = _boundary_x(grid_x + span)
        x = (cell_left + cell_right) // 2
        y = cy(grid_y)
        label = html.escape(_text(str(element["label"])))
        comment = html.escape(_text(str(element.get("comment") or ""), 28))
        kind = element["kind"]
        if kind == "contact":
            mark = contact_mark(str(element["role"]), str(element.get("ct_code", "")))
            ordinary_no = str(element["role"]) == "a" and not mark
            ordinary_nc = mark == "closed"
            paper_edge = paper and mark in {"rising", "falling"}
            if paper_edge:
                half_span, half_height = PAPER_EDGE_HALF_SPACING, PAPER_EDGE_HALF_HEIGHT
            elif compact_geometry and ordinary_no:
                half_span, half_height = TRIAL_NO_SPACING / 2, TRIAL_NO_BAR_HEIGHT / 2
            elif compact_geometry and ordinary_nc:
                half_span, half_height = TRIAL_NC_SPACING / 2, TRIAL_NC_BAR_HEIGHT / 2
            else:
                half_span, half_height = CONTACT_W // 2 - 10, CONTACT_H // 2
            left_x, right_x = x - half_span, x + half_span
            contact_style = ' style="stroke-width:1.5"' if paper_edge or (compact_geometry and ordinary_nc) else ""
            marks = (
                _paper_edge_mark_svg(mark, x, y) if paper_edge
                else _contact_mark_svg(mark, x, y, compact_geometry=compact_geometry)
            )
            if paper_edge and str(element["role"]) == "b":
                marks = _contact_mark_svg("closed", x, y, compact_geometry=True) + marks
            lines.extend(
                [
                    f'<line class="wire" x1="{cell_left}" y1="{y}" x2="{left_x}" y2="{y}" />',
                    f'<line class="wire" x1="{right_x}" y1="{y}" x2="{cell_right}" y2="{y}" />',
                    f'<line class="symbol" x1="{left_x}" y1="{y - half_height}" x2="{left_x}" y2="{y + half_height}"{contact_style} />',
                    f'<line class="symbol" x1="{right_x}" y1="{y - half_height}" x2="{right_x}" y2="{y + half_height}"{contact_style} />',
                    *marks,
                    _device_label_svg(label, x, y, 22, device_label_profile),
                ]
            )
        elif kind == "coil":
            clearance, rx, ry = (TRIAL_COIL_RADIUS,) * 3 if compact_geometry else (COIL_W // 2, 22, 15)
            lines.extend(
                [
                    f'<line class="wire" x1="{cell_left}" y1="{y}" x2="{x - clearance}" y2="{y}" />',
                    f'<line class="wire" x1="{x + clearance}" y1="{y}" x2="{cell_right}" y2="{y}" />',
                    f'<ellipse class="symbol" cx="{x}" cy="{y}" rx="{rx}" ry="{ry}" />',
                    _device_label_svg(label, x, y, 24, device_label_profile),
                ]
            )
        elif str(element.get("opcode", "")) in INLINE_SYMBOL_OPS and not element.get("operands"):
            # The printed rung draws these on the wire rather than in a box:
            # INV inverts what reached it, ME and MEF are the edge forms. A box
            # with the letters in it reads as an instruction that moves data.
            opcode = str(element["opcode"])
            ct = str(element.get("ct_code", ""))
            if paper and (opcode == "MEF" or (opcode == "ME" and ct == "f")):
                marks = _paper_edge_mark_svg("falling", x, y)
            elif paper and opcode == "ME" and ct == "p":
                marks = _paper_edge_mark_svg("rising", x, y)
            else:
                marks = _inline_symbol_svg(opcode, x, y)
            lines.extend([
                f'<line class="wire" x1="{cell_left}" y1="{y}" x2="{cell_right}" y2="{y}" />',
                *marks,
            ])
        else:
            opcode = str(element.get("opcode", ""))
            full_grid = paper and _paper_box_cells(element) and span == len(element.get("operands", [])) + 1
            edit_mov = full_grid and opcode == "MOV" and (
                comment_mode == "off" or (
                    comment_mode == "legacy"
                    and not any(v.get("comment") for v in element.get("operand_comments", []))
                )
            )
            margin = 0 if full_grid else 5
            box_w = max(80, (cell_right - cell_left) - 2 * margin)
            box_h = (
                round(PAPER_COMMENT_BOX_H - (PAPER_COMMENT_MAX_LINES - comment_lines) * PAPER_COMMENT_LINE_H, 2)
                if comment_mode == "on" else PAPER_EDIT_MOV_BOX_H if edit_mov else BOX_H
            )
            box_left, box_right = cell_left + margin, cell_right - margin
            if comment_mode == "on":
                box_top = round(y - PAPER_COMMENT_WIRE_IN_BOX, 2)
            else:
                box_top = (y - box_h / 2) if edit_mov else (y - box_h // 2)
            cell_texts = _instruction_cell_texts(element)
            cell_count = max(1, len(cell_texts))
            opcode_w = min(CELL_W if full_grid else CELL_W - 10, box_w)
            operand_count = max(0, cell_count - 1)
            operand_w = (box_w - opcode_w) / operand_count if operand_count else 0
            if margin:
                lines.extend([
                    f'<line class="wire" x1="{cell_left}" y1="{y}" x2="{box_left}" y2="{y}" />',
                    f'<line class="wire" x1="{box_right}" y1="{y}" x2="{cell_right}" y2="{y}" />',
                ])
            curve = 0 if full_grid else 2
            opcode_style = ' style="fill:url(#paper-opcode)"' if full_grid else ""
            box_meta = f' data-opcode="{html.escape(opcode, quote=True)}"' if full_grid else ""
            lines.extend([
                f'<rect class="box" x="{box_left}" y="{box_top}" width="{box_w}" height="{box_h}" rx="{curve}"{box_meta} />',
                f'<rect class="opcode-cell" x="{box_left}" y="{box_top}" width="{opcode_w}" height="{box_h}"{opcode_style} />',
            ])
            if operand_count:
                lines.append(f'<line class="box-separator" x1="{box_left + opcode_w}" y1="{box_top}" x2="{box_left + opcode_w}" y2="{box_top + box_h}" />')
            for index in range(1, operand_count):
                sx = box_left + opcode_w + operand_w * index
                lines.append(f'<line class="box-separator" x1="{sx}" y1="{box_top}" x2="{sx}" y2="{box_top + box_h}" />')
            for index, item in enumerate(cell_texts):
                tx = box_left + opcode_w / 2 if index == 0 else box_left + opcode_w + operand_w * (index - 1) + operand_w / 2
                if index == 0:
                    yy = box_top + box_h / 2 if comment_mode == "on" else y
                    lines.append(f'<text class="opcode-label" x="{tx}" y="{yy}" dominant-baseline="middle">{html.escape(_text(item, 16))}</text>')
                elif comment_mode == "on":
                    lines.append(f'<text class="operand-label" x="{tx}" y="{box_top + PAPER_COMMENT_LABEL_Y}">{html.escape(_text(item, 16))}</text>')
                else:
                    yy = y if edit_mov else box_top + 15
                    lines.append(f'<text class="operand-label" x="{tx}" y="{yy}" dominant-baseline="middle">{html.escape(_text(item, 16))}</text>')
            for index, row in enumerate(element.get("operand_comments", []), start=1):
                if index >= cell_count:
                    continue
                raw = str(row.get("comment") or "")
                left = box_left + opcode_w + operand_w * (index - 1)
                if comment_mode == "on":
                    lines.extend(_paper_comment_svg(raw, left, box_top, operand_w, box_h, PAPER_COMMENT_LINE_Y, comment_lines))
                elif comment_mode == "legacy":
                    tx = left + operand_w / 2
                    for line_index, value in enumerate(_comment_lines(raw)):
                        lines.append(f'<text class="comment" x="{tx}" y="{box_top + 35 + line_index * 11}">{html.escape(value)}</text>')
            comment = ""
        if comment and comment_mode == "on":
            raw = str(element.get("comment") or "")
            row_top = top + grid_y * pitch
            lines.extend(_paper_comment_svg(raw, cell_left, row_top, CELL_W, pitch, PAPER_COMMENT_WIRE_Y + 54, comment_lines))
        elif comment and comment_mode == "legacy":
            for line_index, value in enumerate(_comment_lines(str(element.get("comment") or ""))):
                lines.append(f'<text class="comment" x="{x}" y="{y + 31 + line_index * 13}">{html.escape(value)}</text>')
    for fold in layout.get("folds", []):
        label = html.escape(str(fold["label"]) + " →")
        for outgoing, row_y in ((True, fold["from_y"]), (False, fold["to_y"])):
            cell_x = width - 1 if outgoing else 0
            x = _boundary_x(cell_x) + CELL_W // 2
            y = cy(int(row_y))
            # A marker is a wire terminal, with a gap to the nearby power rail.
            x1 = _boundary_x(cell_x) if outgoing else x + CELL_W // 3
            x2 = x - CELL_W // 3 if outgoing else _boundary_x(1)
            lines.append(f'<line class="wire" x1="{x1}" y1="{y}" x2="{x2}" y2="{y}" />')
            lines.append(f'<text class="fold-label" x="{x}" y="{y}" dominant-baseline="middle">{label}</text>')
    return [line for line in lines if line]


def _trial_pitch(rung: dict[str, Any], *, show_comments: bool = True) -> float:
    # Comments and instruction/continuation boxes keep their normal room.
    # The compact value is supported only by the plain contact/coil example.
    if rung.get("folds") or any(
        element["kind"] not in {"contact", "coil"} or (
            show_comments and (element.get("comment") or any(v.get("comment") for v in element.get("operand_comments", [])))
        )
        for element in rung["elements"]
    ):
        return float(CELL_H)
    return TRIAL_COMPACT_ROW_H


def _trial_grid(width: int, rows: int, top: float, pitch: float) -> list[str]:
    left, right = _boundary_x(0), _boundary_x(width)
    bottom = top + rows * pitch
    lines = [f'<line class="cell-grid" x1="{_boundary_x(i)}" y1="{top}" x2="{_boundary_x(i)}" y2="{bottom}" />'
             for i in range(1, width)]
    lines.extend(f'<line class="cell-grid" x1="{left}" y1="{top + j*pitch}" x2="{right}" y2="{top + j*pitch}" />'
                 for j in range(rows + 1))
    return lines


def layouts_to_svg(
    payload: dict[str, Any], *, profile: str = "legacy", geometry_profile: str | None = None,
    device_label_profile: str | None = None, symbol_profile: str | None = None,
    comments: str | None = None, reserved_comment_lines: int | None = None,
) -> str:
    if profile not in SVG_PROFILES:
        raise ValueError(f"invalid SVG profile: {profile}")
    paper = profile == "gxworks3-samples"
    if geometry_profile is None:
        geometry_profile = "official-samples" if paper else "legacy"
    if device_label_profile is None:
        device_label_profile = "training" if paper else "legacy"
    if symbol_profile is None:
        symbol_profile = "official-samples" if paper else "legacy"
    if comments is None:
        comments = "on" if paper else "legacy"
    if comments not in COMMENT_MODES:
        raise ValueError(f"invalid SVG comment mode: {comments}")
    if reserved_comment_lines is not None and (comments != "on" or not 1 <= reserved_comment_lines <= PAPER_COMMENT_MAX_LINES):
        raise ValueError("reserved comment lines require comments=on and a value from 1 to 3")
    comment_lines = PAPER_COMMENT_MAX_LINES if reserved_comment_lines is None else reserved_comment_lines
    if geometry_profile not in GEOMETRY_PROFILES:
        raise ValueError(f"invalid geometry profile: {geometry_profile}")
    if device_label_profile not in DEVICE_LABEL_PROFILES:
        raise ValueError(f"invalid device-label profile: {device_label_profile}")
    if symbol_profile not in SYMBOL_PROFILES:
        raise ValueError(f"invalid symbol profile: {symbol_profile}")
    rungs = list(payload["rungs"])
    compact_geometry = geometry_profile == "official-samples"
    cells = [max(1, int(rung["dim"]["height"])) for rung in rungs]
    if comments == "on":
        pitch = round(PAPER_COMMENT_ROW_H - (PAPER_COMMENT_MAX_LINES - comment_lines) * PAPER_COMMENT_LINE_H, 2)
        pitches = [pitch] * len(rungs)
    else:
        pitches = [_trial_pitch(rung, show_comments=comments != "off") if compact_geometry else CELL_H for rung in rungs]
    if device_label_profile == "i182" and (
        comments == "on" or cells != [1] or _trial_pitch(rungs[0], show_comments=comments != "off") != TRIAL_COMPACT_ROW_H
        or not rungs[0]["elements"]
    ):
        raise ValueError("i182 device-label profile requires exactly one unannotated contact/coil row")

    rung_heights = [n * h + (0 if compact_geometry else 2 * ROW_PAD_Y) for n, h in zip(cells, pitches)]
    max_width = max([1, *[int(rung["dim"]["width"]) for rung in rungs]])
    svg_width = (TRIAL_LABEL_GUTTER if compact_geometry else 0) + RAIL_PAD * 2 + max_width * CELL_W
    # i182 has a high label. Add canvas headroom for font-fallback ascenders;
    # rail and diagram coordinates do not move.
    top_view = -6 if device_label_profile == "i182" else 0
    height_pad = 2 * ROW_PAD_Y if compact_geometry else 28
    svg_height = max(120, math.ceil(sum(rung_heights)) + height_pad) - top_view
    geometry_css = (
        ".wire,.rail{stroke-width:1.5}.cell-grid{stroke:#c7ced4;stroke-width:0.8;stroke-dasharray:1.49 1.49}"
        if compact_geometry else ""
    )
    comment_css = '.paper-device-comment{font:13px Meiryo,Arial,sans-serif;text-anchor:start;fill:#247b38}' if comments == "on" else ""
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{svg_width}" height="{svg_height}" viewBox="0 {top_view} {svg_width} {svg_height}">',
        "<defs>",
        '<linearGradient id="gx3-opcode" x1="0" y1="0" x2="0" y2="1">',
        '<stop offset="0%" stop-color="#f8f9fb" />',
        '<stop offset="50%" stop-color="#cfd4dc" />',
        '<stop offset="100%" stop-color="#9da6b2" />',
        "</linearGradient>",
        "</defs>",
        "<style>",
        ".bg{fill:#fbfcfd}.rung-bg{fill:#fff}.rail,.wire{stroke:#202832;stroke-width:2.4;stroke-linecap:square}"
        + geometry_css
        + ".symbol{fill:#fff;stroke:#202832;stroke-width:2}.mark{stroke:#202832;stroke-width:1.8}.mark-head{fill:none;stroke:#202832;stroke-width:1.8;stroke-linejoin:round}.box{fill:#fff;stroke:#202832;stroke-width:1.8}.opcode-cell{fill:url(#gx3-opcode);stroke:none}.box-separator{stroke:#9aa4b1;stroke-width:1}.label{font:13px Consolas,Meiryo,sans-serif;text-anchor:middle;fill:#0f1720}.opcode-label{font:13px Meiryo,Arial,sans-serif;text-anchor:middle;fill:#1d2630}.operand-label{font:12px Consolas,Meiryo,sans-serif;text-anchor:middle;fill:#111827}.comment{font:9px Meiryo,Arial,sans-serif;text-anchor:middle;fill:#14833b}.fold-label{font:12px Consolas,Meiryo,sans-serif;text-anchor:middle;fill:#202832}.pos{font:12px Meiryo,Arial,sans-serif;fill:#53606f}"
        + comment_css,
        "</style>",
        f'<rect class="bg" x="0" y="{top_view}" width="{svg_width}" height="{svg_height}" />',
    ]
    if symbol_profile == "official-samples":
        at = parts.index("</defs>")
        parts[at:at] = [
            '<linearGradient id="paper-opcode" x1="0" y1="0" x2="0" y2="1">',
            '<stop offset="0%" stop-color="#f2f2f2" />',
            '<stop offset="50%" stop-color="#bfbfbf" />',
            '<stop offset="100%" stop-color="#878787" />',
            "</linearGradient>",
        ]
    offset = float(ROW_PAD_Y) if compact_geometry else 0
    for rung, rows, pitch, height in zip(rungs, cells, pitches, rung_heights):
        pos = html.escape(str(rung.get("pos", "")))
        bg_h = height if compact_geometry else height - 10
        pos_y = offset + (pitch / 2 if compact_geometry else 16)
        parts.append(f'<rect class="rung-bg" x="0" y="{offset}" width="{svg_width}" height="{bg_h}" />')
        parts.append(f'<text class="pos" x="8" y="{pos_y}">step {html.escape(str(rung.get("step"))) if rung.get("step") is not None else "?"} · pos {pos}</text>')
        if compact_geometry:
            parts.append(f'<g transform="translate({TRIAL_LABEL_GUTTER} 0)">')
            parts.extend(_trial_grid(int(rung["dim"]["width"]), rows, offset, pitch))
        parts.extend(_svg_rung(
            rung, offset, pitch=pitch, top_pad=0.0 if compact_geometry else ROW_PAD_Y,
            compact_geometry=compact_geometry, device_label_profile=device_label_profile,
            symbol_profile=symbol_profile, comment_mode=comments, comment_lines=comment_lines,
        ))
        if compact_geometry:
            parts.append("</g>")
        offset += height
    parts.append("</svg>")
    return "\n".join(parts)


@dataclass
class ProjectSources:
    """What every program of one project shares: the map, comments, labels, rows.

    Reading them per program is fine for one program and quadratic for all of
    them -- `read_ladder_rows` opens every LDDB in the project each time it is
    called, so a report over seventy programs read the project seventy times.
    A caller building more than one payload passes this in.
    """

    program_map: Any
    comments: dict
    labels: Any
    rows: dict[str, list[dict[str, object]]]


def load_project_sources(root: Path) -> ProjectSources:
    return ProjectSources(
        program_map=load_program_map(root),
        comments=load_print_comments(root),
        labels=load_label_resolver(root),
        rows=read_ladder_rows(root),
    )


def build_layout_payload(
    root: Path,
    program: str,
    pos_range: tuple[int, int] | None = None,
    device: str | None = None,
    sources: ProjectSources | None = None,
) -> dict[str, Any]:
    sources = sources or load_project_sources(root)
    pm = sources.program_map
    lddb_name = program if program.endswith("_LDDB.db") else resolve_lddb(root, program, pm)
    comments = sources.comments
    labels = sources.labels
    rows = []
    for raw in sources.rows.get(lddb_name, []):
        if int(raw.get("blocktype") or 0) != 0:
            continue
        row = _row_from_raw(lddb_name, raw)
        if pos_range and row.pos is not None and not (pos_range[0] <= row.pos <= pos_range[1]):
            continue
        layout = rung_layout(row, comments, labels, pm.step_of(lddb_name, row.pos) if row.pos is not None else None)
        if device:
            target = device.strip().upper()
            operands = {operand.upper() for element in layout["elements"] for operand in element["operands"]}
            if target not in operands:
                continue
        rows.append(layout)
    return {"root": str(root), "program": lddb_name, "rungs": rows}


def _parse_pos_range(value: str | None) -> tuple[int, int] | None:
    if not value:
        return None
    parts = value.split("-", 1)
    if len(parts) != 2 or not parts[0].strip().isdigit() or not parts[1].strip().isdigit():
        raise SystemExit(f"--pos-range must be A-B with integers (got {value!r})")
    return int(parts[0]), int(parts[1])


def build_parser(*, svg_only: bool = False) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=f"gx3-cli {'ladder-export-svg' if svg_only else 'ladder-layout'}",
        description=(
            "Export a GX Works3 ladder diagram as an SVG image."
            if svg_only else "Export GX Works3 ladder coordinate layout as JSON or SVG."
        ),
        epilog=(
            "Example: gx3-cli ladder-export-svg 001_LDDB.db --root project.gx3 -o ladder.svg. "
            "For coordinate JSON, use gx3-cli ladder-layout (JSON is its default)."
            if svg_only else
            "For an SVG image, you can also use gx3-cli ladder-export-svg PROGRAM --root PROJECT -o ladder.svg."
        ),
    )
    parser.add_argument("program", help="program name (POU / program file) or LDDB file name")
    parser.add_argument("--root", default=str(default_project_root()), help=".gx3 project or extracted project folder")
    parser.add_argument("--pos-range", metavar="A-B", help="only rows whose internal pos is within A-B (inclusive; may differ from GX Works3 steps)")
    parser.add_argument("--device", help="only export rungs that reference DEVICE")
    parser.add_argument(
        "--format", choices=["svg"] if svg_only else ["json", "svg"],
        default="svg" if svg_only else "json", help="output format (default: %(default)s)",
    )
    parser.add_argument(
        "--svg-profile", choices=SVG_PROFILES,
        help="SVG style: GX Works3 published-sample style by default (device comments on; three lines reserved); legacy keeps the old rendering",
    )
    parser.add_argument(
        "--svg-comments", choices=COMMENT_MODES,
        help="SVG device comments: on by default in GX Works3 style; off hides them and compacts rows",
    )
    parser.add_argument(
        "--svg-comment-lines", type=int, choices=range(1, PAPER_COMMENT_MAX_LINES + 1),
        help="reserved comment rows (1 to 3, default: 3 with comments on)",
    )
    parser.add_argument(
        "--svg-geometry-profile", choices=GEOMETRY_PROFILES,
        help="opt-in grid and contact/coil geometry estimated from published examples",
    )
    parser.add_argument(
        "--svg-device-label-profile", choices=DEVICE_LABEL_PROFILES,
        help="opt-in optical label geometry trial (training, or i182 for a single plain row)",
    )
    parser.add_argument(
        "--svg-symbol-profile", choices=SYMBOL_PROFILES,
        help="opt-in symbol and instruction-frame trial using published examples",
    )
    parser.add_argument("-o", "--output", help="write output to file")
    return parser


def main(argv: list[str] | None = None, *, svg_only: bool = False) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = build_parser(svg_only=svg_only)
    args = parser.parse_args(argv)
    profiles = (args.svg_profile, args.svg_geometry_profile, args.svg_device_label_profile,
                args.svg_symbol_profile, args.svg_comments)
    if args.format != "svg" and (args.svg_comment_lines is not None or any(p not in (None, "legacy") for p in profiles)):
        parser.error("SVG rendering profiles apply only to SVG")
    root = resolve_project_root(args.root)
    payload = build_layout_payload(root, args.program, _parse_pos_range(args.pos_range), args.device)
    if args.format == "svg":
        try:
            text = layouts_to_svg(
                payload, profile=args.svg_profile or DEFAULT_SVG_EXPORT_PROFILE, geometry_profile=args.svg_geometry_profile,
                device_label_profile=args.svg_device_label_profile, symbol_profile=args.svg_symbol_profile,
                comments=args.svg_comments, reserved_comment_lines=args.svg_comment_lines,
            )
        except ValueError as exc:
            parser.error(str(exc))
    else:
        text = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.output:
        out_path = Path(args.output)
        if out_path.parent and not out_path.parent.exists():
            out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text + "\n", encoding="utf-8")
        print(f"written: {args.output} ({len(payload['rungs'])} rungs)")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
