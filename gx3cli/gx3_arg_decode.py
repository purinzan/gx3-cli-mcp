from __future__ import annotations

"""Shared full-argument decoder for ladder intermediate operations.

Decodes every argument of every operation (not just the first device),
including:
- plain devices              d{a=N}            e.g. MOV source and destination
- buffer memory access       B{b=..:e=..} + header ``Us:G``  ->  U70\\G123
- digit-specified bits       M{b=..:m=c{v=k}} + header ``M:Ks`` -> K2M35001
- bit-of-word / indexed      M{..} + header ``Dots``/``Zs``
- constant base + index      M{b=c{v=2400}:m=d{a=2}} -> K2400Z2 (FROM/TO offsets)

Each occurrence is classified as read / write / both / ref (unknown opcode).

Used by gx3_xref.py (cross-reference DB) and review_gx3_project.py (row
occurrence parsing for the lite index and static reviews).
"""

import re
from copy import deepcopy
from dataclasses import dataclass

from gx3cli.gx3_device_name import format_device as _format_device
from gx3cli.extract_gx3_extended_instruction_knowledge import (
    DEVICE_TYPES,
    extract_args_text,
    element_meta,
    top_level_items,
)
from gx3cli.gx3_intermediate_tool import RowSyntax, parse_row_syntax, row_syntax
from gx3cli.gx3_operand_parse import CONST_VALUE_RE, M_CONST_MOD_RE, parse_operands
from gx3cli.gx3_operand_display import apply_operand_modifiers, instruction_opcode

from gx3cli.extract_gx3_extended_instruction_knowledge import LABEL_DEVICE_TYPE, LABEL_TOKEN_PREFIX
from gx3cli.gx3_instruction_table import (
    MANUAL_WRITE_ARGS,
    manual_operand_names,
    manual_operand_types,
    manual_write_indices,
    operand_words,
)
from gx3cli.gx3_label_resolve import LabelResolver, split_label_token



CONTACT_ROLES = {"a", "b", "EG"}
COIL_ROLES = {"c"}

WRITE_ARG_TABLE: dict[str, object] = {
    "SET": {0}, "RST": {0}, "PLS": {0}, "PLF": {0}, "FF": {0}, "DELTA": {0},
    "BSET": {0}, "BRST": {0},
    "OUT__16": {0}, "OUTH__16": {0}, "OUT": {0}, "RST__16": {0},
    "MC": {1}, "MCR": set(), "BKRST": {0, 1}, "ZRST": {0, 1},
    "MOV": "last", "DMOV": "last", "$MOV": "last", "EMOV": "last", "EDMOV": "last",
    "CML": "last", "DCML": "last", "CMLP": "last",
    "BMOV": {1}, "BMOVL": {1}, "FMOV": {1}, "DFMOV": {1}, "BLKMOVB": {1}, "FMOVL": {1}, "DFMOVL": {1},
    "BKBCD": {1},
    "XCH": {0, 1}, "DXCH": {0, 1}, "BXCH": {0, 1}, "SWAP": {0},
    "NEG": {0}, "DNEG": {0}, "ENEG": {0},
    "INC": {0}, "DEC": {0}, "DINC": {0}, "DINC_U": {0}, "DINCP_U": {0}, "DDEC": {0},
    "BCD": "last", "BIN": "last", "DBCD": "last", "DBIN": "last", "BCDDA": "last",
    "FLT": "last", "INT": "last", "DINT": "last", "FLT2INT": "last",
    "FLT2DINT": "last", "INT2FLT": "last", "DINT2FLT": "last", "INT2DINT": "last", "DINT2INT": "last", "UDINT2UINT": "last",
    "DATE2SEC": "last", "DATE2SEC_U": "last", "SEC2DATE": "last", "SEC2DATE_U": "last", "SEC2DATEP_U": "last", "TIME2SEC": "last", "SEC2TIME": "last",
    "DABIN": "last", "DDABIN": "last", "BINHA": "last", "GBIN": "last",
    "DFLT": "last", "DBL": "last", "WORD": "last",
    "ROR": {0}, "ROL": {0}, "RCR": {0}, "RCL": {0},
    "DROR": {0}, "DROL": {0}, "DRCR": {0}, "DRCL": {0},
    "SFR": {0}, "SFL": {0}, "BSFR": {0}, "BSFL": {0}, "DSFR": {0}, "DSFL": {0},
    "CMP": {2}, "DCMP": {2}, "ECMP": {2}, "ZCP": {3}, "DZCP": {3}, "DTEST": "last",
    "SEG": {1}, "DECO": {1}, "ENCO": {1}, "DIS": {1}, "UNI": {1},
    "SUM": "last", "DSUM": "last", "WSUM": "last", "DWSUM": "last", "WSUM_U": "last", "MEAN": "last",
    "MAX": "last", "MIN": "last", "SORT": {0}, "DLIMIT": "last", "POW": "last",
    "BKAND": "last", "DX": "last",
    "WTOB": "last", "BTOW": "last",
    "SFTBL": {0}, "SFTBR": {0}, "SFTBRP": {0},
    "FROM": {2}, "DFRO": {2}, "DFROM": {2}, "TO": set(), "DTO": set(),
    "CJ": set(), "CALL": set(), "ECALL": set(), "BREAK": set(), "ME": set(), "EI": set(), "LEDR": set(), "NOPLF": set(), "RET": set(), "FEND": set(), "GOEND": set(),
    # No device operands at all, so nothing to classify -- listed so the
    # coverage report does not call them unknown. The manuals give them no
    # operand table and no ST form ("対応していません"), which is why they are
    # here rather than in the generated table.
    "ANB": set(), "ORB": set(), "END": set(), "NOP": set(), "IRET": set(),
    # PHASEEND is the one instruction in its section with no "内容，範囲，デー
    # タ型" block, where PHASE and PHASECHG beside it have one.
    "PHASEEND": set(),
    "FOR": set(), "NEXT": set(), "INV": set(),
    # Intelligent function module random read/write.
    # Last device is the completion/status area; GP.RIRD also writes read data.
    "GP.RIWT": {3}, "GP.RIRD": {2, 3},
    "ZP.REMTO": {7}, "ZP.REMFR": {5, 7},
    "ANS": set(), "ANR": set(),
    "SCL": "last", "SCL2": "last", "LIMIT": "last",
    "ADRSET": "last", "BINDA": "last", "DBINDA": "last", "DBINDAP": "last",
    "DATERD": "last", "DATEWR": set(),
    "INSTR": "last", "INSTRP": "last", "MIDR": "last", "MIDRP": "last", "MIDW": "last",
    "LEN": "last", "STRDEL": "last",
    "FIFW": "last", "FDEL": {1}, "SERDATA": "last",
    "DVAL": "last", "DVALP": "last",
    "G.INPUT": "last", "G.OUTPUT": {0}, "GP.ERRCLEAR": set(), "ZP.CSET": {1},
}
ARITH_OPS = {"+", "-", "*", "/", "B+", "B-", "B*", "B/", "BK+", "BK-", "BK*", "BK/", "D+", "D-", "D*", "D/",
             "E+", "E-", "E*", "E/", "$+", "WAND", "WOR", "WXOR", "WXNR",
             "DAND", "DOR", "DXOR", "DXNR"}
# Contact comparisons: they produce a result on the rung and write nothing.
# BKCMP/DBKCMP used to be matched here and must not be -- a block compare
# stores its result into (d) ("比較演算結果を格納する先頭デバイス"), so treating
# it as a pure comparison hid every device a BKCMP writes. Those are in the
# manual table instead. The type infixes are the signed/unsigned (_U), double
# word (D), real (E), string ($) and date/time (DT/TM/ED) variants.
COMPARE_RE = re.compile(
    # The LD/AND/OR prefix is optional: the intermediate format writes a bare
    # "<" or "=" for the comparison contact, and KNOWN_OPS lists those.
    r"^(?:LD|AND|OR)?(?:D|E|\$|DT|TM|ED)?(?:=|<>|<=|>=|<|>)(?:_U)?$"
)

# The token tables and the operand regexes now live with the walk that uses
# them, in gx3_operand_parse.


@dataclass
class ArgOcc:
    device: str
    device_type: str
    number: int
    access: str
    arg_index: int
    detail: str = ""
    access_basis: str = ""
    # An index register named as a modifier (the Z2 of D100Z2). The
    # instruction reads it to work out an address; it never writes it, whatever
    # it does to the operand the modifier belongs to.
    is_index_register: bool = False
    # How many devices this operand covers. A block instruction names a count
    # operand, so BMOV ... D64061 K4 writes D64061 through D64064 while naming
    # only the first. 1 is an ordinary single device; 0 means the instruction
    # covers a run whose length is held in a device and cannot be known here.
    range_len: int = 1
    # One digit-specified transfer element covers this many bit devices.
    # Kept per operand: the other operand may be a word or a different digit.
    digit_width: int = 1
    relative_span: int | None = None


@dataclass
class DecodedOperation:
    """One ladder operation decoded from a row.

    This is the shared operation-level view for callers that need more than
    just device occurrences: raw argument count, constant operands by position,
    and the original raw argument strings are kept with the classified
    occurrences.
    """

    role: str
    opcode: str
    args: list[ArgOcc]
    const_summary: str
    raw_args: list[str]
    arg_tokens: list[str]
    op_index: int
    element_position: str = ""

    @property
    def argc(self) -> int:
        return len(self.raw_args)

    @property
    def constant_values(self) -> dict[int, str]:
        return constant_values_by_index(self.raw_args)


def base_opcode(opcode: str) -> str:
    if opcode in WRITE_ARG_TABLE or opcode in ARITH_OPS:
        return opcode
    if opcode.endswith("P") and opcode[:-1] in WRITE_ARG_TABLE:
        return opcode[:-1]
    if opcode.endswith("P") and opcode[:-1] in ARITH_OPS:
        return opcode[:-1]
    return opcode


def _manual_writes(opcode: str, op: str, argc: int) -> set[int] | None:
    manual = manual_write_indices(opcode, argc)
    if manual is None and opcode != op:
        manual = manual_write_indices(op, argc)
    return manual


def write_indices(opcode: str, argc: int) -> tuple[set[int] | None, bool]:
    """Return (write index set, is_read_modify_write_dest). None => unknown."""
    op = base_opcode(opcode)
    if COMPARE_RE.match(op):
        return set(), False
    if op in ARITH_OPS:
        # The two-operand arithmetic form reads and writes its destination.
        # For longer forms the manual table wins when present: block arithmetic
        # such as BK+ is (s1),(s2),(d),(n), so "last operand" would call the
        # count the destination and leave the real result device read-only.
        if argc <= 2:
            return {argc - 1}, True
        manual = _manual_writes(opcode, op, argc)
        if manual is not None:
            return manual, False
        return {argc - 1}, False
    # The manuals name each operand, so they pin the destination down exactly.
    # Preferred over the table below, which was written by hand and put the
    # destination on the wrong operand for WTOB, BTOW, MIDR, MIDW, INSTR,
    # STRDEL, SERDATA, BKAND, BKRST, BREAK, G.INPUT and ZP.CSET -- for most of
    # those it named the count operand as the one being written.
    manual = _manual_writes(opcode, op, argc)
    if manual is not None:
        return manual, False
    spec = WRITE_ARG_TABLE.get(op)
    if spec is None:
        return None, False
    if spec == "last":
        return {argc - 1}, False
    return set(spec), False  # type: ignore[arg-type]


def write_index_basis(opcode: str, argc: int) -> str:
    """Explain the source used to classify an instruction's write operands."""
    op = base_opcode(opcode)
    if COMPARE_RE.match(op):
        return "compare regex"
    if op in ARITH_OPS:
        if argc <= 2:
            return "arithmetic read/modify/write rule"
        if _manual_writes(opcode, op, argc) is not None:
            return "manual operand table"
        return "arithmetic last-operand rule"
    if manual_write_indices(opcode, argc) is not None:
        return "manual operand table"
    if opcode != op and manual_write_indices(op, argc) is not None:
        return "manual operand table via base opcode"
    if op in WRITE_ARG_TABLE:
        return "legacy write-arg table"
    return "unknown"


def has_manual_write_schema(opcode: str) -> bool:
    """True when the generated manual operand table carries this opcode."""
    op = base_opcode(opcode)
    return opcode in MANUAL_WRITE_ARGS or op in MANUAL_WRITE_ARGS


def parse_row_occurrences(
    data: str, labels: LabelResolver | None = None
) -> tuple[list[tuple[str, str, list[ArgOcc], str]], str]:
    """Return ([(role, opcode, args, const_summary)], parse_status).

    role is a/b/c for contacts/coils, otherwise the opcode.

    Pass ``labels`` to give label references their names. Without it a label
    contact still parses, but arrives with no identity -- which is what left
    the cross-reference empty on label-based projects.
    """
    operations, status = parse_row_operations(data, labels)
    return [(op.role, op.opcode, op.args, op.const_summary) for op in operations], status


def parse_row_operations(data: str, labels: LabelResolver | None = None, *, syntax: RowSyntax | None = None) -> tuple[list[DecodedOperation], str]:
    """Return decoded operations with raw argument metadata.

    This is the canonical row walk. Tools that need argument counts, constants,
    or device occurrences should use this instead of re-pairing header tokens
    and ``ce`` elements themselves.
    """

    syntax = syntax if syntax is not None else parse_row_syntax(data)
    tokens, header_ops, ce_elements = syntax.tokens, syntax.header_ops, syntax.ce_elements
    # The shape of the decode, and nothing more. "exact" here means the header
    # named as many operations as the row holds elements for -- it is not a
    # claim that each operation's devices, roles, operands, wiring or read and
    # write semantics came out right. `gx3_roundtrip` exists because rows have
    # been called exact and been semantically wrong: a dropped contact, an
    # operand read as the count, a label reference with no identity.
    #
    # Anything that treats this as proof of meaning is reading it wrong. The
    # states that speak about meaning are in gx3_analysis_state, under the
    # semantics stage.
    status = "exact" if len(ce_elements) == len(header_ops) else "partial"
    results: list[DecodedOperation] = []

    for op_index, hop in enumerate(header_ops):
        element = ce_elements[op_index] if op_index < len(ce_elements) else ""
        args_text = extract_args_text(element)
        raw_args = top_level_arg_items(args_text) if args_text else []
        next_op_token = header_ops[op_index + 1].token_index if op_index + 1 < len(header_ops) else len(tokens)
        arg_tokens = tokens[hop.token_index + 1 : next_op_token]

        if hop.op in CONTACT_ROLES or hop.op in COIL_ROLES:
            occ = decode_args(raw_args, arg_tokens or [hop.device_type], hop.op, labels)
            role = hop.op
            access = "read" if hop.op in CONTACT_ROLES else "write"
            for a in occ:
                a.access = "read" if a.is_index_register else access
                a.access_basis = "index register" if a.is_index_register else "ladder contact/coil"
            results.append(
                DecodedOperation(
                    role=role,
                    opcode="",
                    args=occ,
                    const_summary=const_summary(raw_args),
                    raw_args=raw_args,
                    arg_tokens=arg_tokens or [hop.device_type],
                    op_index=op_index,
                    element_position=str(element_meta(element).get("pos", "")) if element else "",
                )
            )
            continue

        occ = decode_args(raw_args, arg_tokens, hop.op, labels)
        wset, rmw = write_indices(hop.op, len(raw_args))
        basis = write_index_basis(hop.op, len(raw_args))
        span, span_basis = block_span(hop.op, raw_args)
        source_runs = source_run_indices(hop.op, len(raw_args)) if span != 1 else set()
        physical_spans, physical_span_basis = counted_operand_spans(hop.op, raw_args)
        # LDDB can store the operator without its D prefix. Resolve it
        # from the first input type, never from the destination width.
        typed = instruction_opcode(hop.op, bool(re.search(r"as=\[as\{vt=A32", element)))
        if typed in {"D=", "D<>", "D<", "D>", "D<=", "D>="}:
            typed = "LD" + typed
        widths = operand_widths(typed, len(raw_args)) or operand_widths(hop.op, len(raw_args))
        for a in occ:
            apply_operand_width(a, widths)
            if a.is_index_register:
                # It shares its arg_index with the operand it modifies, so the
                # write set would otherwise report the destination's Z as
                # written -- a device the instruction only ever reads.
                a.access = "read"
                a.access_basis = "index register"
                continue
            indexed = "indexed" in (a.detail or "")
            # Only these transfers count digit groups. A shift's (n) is a
            # shift amount, and DFMOV already has its documented count unit.
            unit = a.digit_width if base_opcode(hop.op) in {"BMOV", "FMOV"} else 1
            operand_span = span * unit
            if indexed and base_opcode(hop.op) in {"BMOV", "BMOVL", "FMOV", "DFMOV"} and (
                a.arg_index in source_runs or a.arg_index in (wset or ())
            ):
                # Keep a relative count separate from the physical range.
                # Xref must not expand ZR100Z8 into fixed addresses ZR100..105.
                a.relative_span = operand_span
                a.detail += f"; relative_span={operand_span}"
            if wset is None:
                a.access = "ref"
            elif a.arg_index in wset:
                a.access = "both" if rmw else "write"
                if span != 1 and not indexed:
                    a.range_len = operand_span
                    a.detail = (a.detail + "; " if a.detail else "") + (
                        f"covers {operand_span} devices" if span else "covers a run of unknown length"
                    )
            elif a.arg_index in source_runs:
                a.access = "read"
                if not indexed:
                    a.range_len = operand_span
                    a.access_basis = a.access_basis or span_basis
                    a.detail = (a.detail + "; " if a.detail else "") + (
                        f"reads a run of {operand_span} devices"
                        if span
                        else "reads a run of unknown length"
                    )
            else:
                a.access = "read"
            if a.arg_index in physical_spans and not indexed:
                physical_span = physical_spans[a.arg_index]
                a.range_len = physical_span
                a.detail = (a.detail + "; " if a.detail else "") + (
                    f"physical span {physical_span} devices"
                    if physical_span
                    else "physical span unknown at runtime"
                )
                if physical_span_basis:
                    a.access_basis = physical_span_basis
            a.access_basis = a.access_basis or basis
        results.append(
            DecodedOperation(
                role=hop.op,
                opcode=hop.op,
                args=occ,
                const_summary=const_summary(raw_args),
                raw_args=raw_args,
                arg_tokens=arg_tokens,
                op_index=op_index,
                element_position=str(element_meta(element).get("pos", "")) if element else "",
            )
        )
    return results, status


def top_level_arg_items(text: str) -> list[str]:
    """Split a GX3 argument list on either top-level ':' or ',' separators."""

    items = []
    start = 0
    brace = bracket = 0
    for index, char in enumerate(text):
        if char == "{":
            brace += 1
        elif char == "}":
            brace -= 1
        elif char == "[":
            bracket += 1
        elif char == "]":
            bracket -= 1
        elif char in {":", ","} and brace == 0 and bracket == 0:
            items.append(text[start:index])
            start = index + 1
    items.append(text[start:])
    return [item for item in items if item]


# Exceptions where the documented (n) is not already a count of physical PLC
# devices. Values are (numerator, denominator): physical devices are
# ceil(n * numerator / denominator). Keep this explicit per instruction and
# operand; opcode spelling alone does not define the unit.
COUNTED_OPERAND_FACTORS: dict[str, dict[str, tuple[int, int]]] = {
    # DFMOV repeats n double-word (32-bit) values at the destination.
    "DFMOV": {"(d)": (2, 1)},
    # WTOB separates n bytes from packed source words; BTOW does the reverse.
    "WTOB": {"(s)": (1, 2), "(d)": (1, 1)},
    "BTOW": {"(s)": (1, 1), "(d)": (1, 2)},
    # BK+ operates on n 16-bit elements in each source and result block.
    "BK+": {"(s1)": (1, 1), "(s2)": (1, 1), "(d)": (1, 1)},
}


def counted_operand_spans(opcode: str, raw_args: list[str]) -> tuple[dict[int, int], str]:
    """Physical-device spans for documented count-unit exceptions.

    A zero span means the count is held in a device and the static end is
    unknown. Instructions not listed above deliberately return no overrides;
    their existing conservative/generic behavior stays in place until their
    count unit is documented rather than guessed.
    """
    argc = len(raw_args)
    op = base_opcode(opcode)
    factors = COUNTED_OPERAND_FACTORS.get(opcode) or COUNTED_OPERAND_FACTORS.get(op)
    if not factors:
        return {}, ""
    names = manual_operand_names(opcode, argc) or manual_operand_names(op, argc)
    if names is None or "(n)" not in names:
        return {}, ""
    count_arg = raw_args[names.index("(n)")]
    if not count_arg.startswith("c{"):
        return (
            {names.index(name): 0 for name in factors if name in names},
            "documented count unit; length in a device",
        )
    match = CONST_VALUE_RE.search(count_arg)
    try:
        count = int(match.group(1)) if match else 0
    except ValueError:
        count = 0
    if count < 1:
        return (
            {names.index(name): 0 for name in factors if name in names},
            "documented count unit; length unreadable",
        )
    spans = {
        names.index(name): (count * numerator + denominator - 1) // denominator
        for name, (numerator, denominator) in factors.items()
        if name in names
    }
    return spans, "documented count unit"


# Instructions whose source operand covers the same run as the destination.
#
# The operand tables cannot tell these apart. BMOV and FMOV are both spelled
# ("(s)", "(d)", "(n)"): one copies a run of (n) words, the other repeats a
# single word (n) times, and nothing in the generated tables says which. So the
# difference is written down here, per instruction, from what the instruction
# is documented to do -- and only where that is unambiguous.
#
# Anything absent keeps a length of 1. That is the reading that misses a
# device rather than inventing one, which is the right way round: a missed
# occurrence is found by looking, an invented one is believed.
SOURCE_RUN_OPERANDS: dict[str, tuple[str, ...]] = {
    # Block transfer: (n) words are read from (s) and written to (d).
    "BMOV": ("(s)",),
    "BMOVL": ("(s)",),
}


def operand_widths(opcode: str, argc: int) -> dict[int, int]:
    """How many devices each operand of this instruction occupies.

    `DMOV D100 D200` reads D100 and D101 and writes D200 and D201; the ladder
    names only the first of each. The manuals give the operand's type and the
    type gives its width, and `data-flow` has used both all along -- so the two
    canonical views of one operation disagreed, the occurrence layer recording
    a single device where the value-flow layer recorded a pair.

    Only the fixed width. Count-bearing operations may override it with a
    documented physical span; the numeric count is not assumed to mean words.
    """
    types = manual_operand_types(opcode, argc) or manual_operand_types(base_opcode(opcode), argc)
    if types is None:
        return {}
    widths: dict[int, int] = {}
    for index, type_code in enumerate(types):
        words = operand_words(type_code)
        if words > 1:
            widths[index] = words
    return widths


def apply_operand_width(occ: ArgOcc, widths: dict[int, int]) -> None:
    """Give an occurrence the width of the operand it stands for.

    Left alone in three cases, each for its own reason:

    an index register     it is one device, whatever it modifies
    a run already sized   its physical extent was already resolved elsewhere
    an index-modified base  which devices it reaches is not knowable from the
                            file, so a width here would name the wrong ones
    """
    if occ.is_index_register:
        return
    if int(occ.range_len or 1) != 1:
        return
    if "indexed" in (occ.detail or ""):
        return
    width = widths.get(occ.arg_index, 1)
    if width <= 1:
        return
    occ.range_len = width
    occ.detail = (occ.detail + "; " if occ.detail else "") + f"{width}-word operand"


def source_run_indices(opcode: str, argc: int) -> set[int]:
    """Which operand positions read a run as long as the destination's."""
    base = base_opcode(opcode)
    operands = SOURCE_RUN_OPERANDS.get(base) or SOURCE_RUN_OPERANDS.get(opcode)
    if not operands:
        return set()
    names = manual_operand_names(opcode, argc) or manual_operand_names(base, argc)
    if names is None:
        return set()
    return {names.index(name) for name in operands if name in names}


def block_span(opcode: str, raw_args: list[str]) -> tuple[int, str]:
    """How many physical devices a block instruction's destination covers.

    Explicit documented count-unit exceptions win. Otherwise the legacy
    generic rule remains: a manual (n) is treated as the physical run length,
    with zero meaning a device-held/unknown static extent. The generic fallback
    is intentionally retained until each remaining count-bearing instruction
    is classified under #122 rather than guessed from its opcode spelling.
    """
    if base_opcode(opcode) in {"ROR", "ROL", "RCR", "RCL", "DROR", "DROL", "DRCR", "DRCL"}:
        return 1, ""  # (n) rotates bits within the operand, not a device run
    explicit, explicit_basis = counted_operand_spans(opcode, raw_args)
    if explicit:
        wset, _ = write_indices(opcode, len(raw_args))
        for index in sorted(wset or set()):
            if index in explicit:
                return explicit[index], explicit_basis

    argc = len(raw_args)
    names = manual_operand_names(opcode, argc)
    if names is None:
        base = base_opcode(opcode)
        if base != opcode:
            names = manual_operand_names(base, argc)
    if names is None or "(n)" not in names:
        return 1, ""

    count_arg = raw_args[names.index("(n)")]
    if not count_arg.startswith("c{"):
        # The count is a device: the run is as long as that device says at
        # runtime, which no static reading can pin down.
        return 0, "manual count operand (n), length in a device"
    match = CONST_VALUE_RE.search(count_arg)
    try:
        length = int(match.group(1)) if match else 0
    except ValueError:
        length = 0
    if length < 1:
        return 0, "manual count operand (n), length unreadable"
    return length, "manual count operand (n)"


def const_summary(raw_args: list[str]) -> str:
    values = []
    for arg in raw_args:
        if arg.startswith("c{"):
            m = CONST_VALUE_RE.search(arg)
            if m:
                values.append(m.group(1))
    return ",".join(values[:6])


def constant_values_by_index(raw_args: list[str]) -> dict[int, str]:
    return {
        arg_index: match.group(1)
        for arg_index, raw in enumerate(raw_args)
        if raw.startswith("c{")
        for match in [CONST_VALUE_RE.search(raw)]
        if match is not None
    }


def decode_args(
    raw_args: list[str], arg_tokens: list[str], role: str, labels: LabelResolver | None = None
) -> list[ArgOcc]:
    """Turn one operation's operands into the occurrences it contains.

    The walk over the header tokens lives in gx3_operand_parse, shared with the
    printed rung; this turns its result into occurrences. A modified device
    yields two: the device, and the index register the instruction reads to
    reach it.
    """
    occs: list[ArgOcc] = []
    for operand in parse_operands(raw_args, arg_tokens):
        arg_index = operand.arg_index

        if operand.kind == "label":
            occs.append(make_label_occ(operand.label_token, arg_index, labels))
            continue

        if operand.kind == "pointer":
            # Where the program jumps or calls to, not a device anything reads
            # or writes. It is left out of the occurrences and its token is
            # spent by the walk, which is the part that matters.
            continue

        if operand.kind == "const":
            if operand.index_reg:
                # K2400Z2: the constant is an offset, the index register is a
                # device the instruction reads.
                detail = f"base=K{operand.const_value}+Z{operand.index_reg}"
                occs.append(
                    make_occ("Z", int(operand.index_reg), arg_index, detail=detail, index_register=True)
                )
            continue

        if operand.kind == "buffer":
            suffix = ""
            detail = f"unit=0x{operand.unit:X}"
            if operand.bit:
                # GX Works3 spells a bit position in hexadecimal: bit 13 of a
                # word is ".D", not ".13". Writing the decimal here made the
                # cross-reference name a device the printed rung spells
                # differently -- found by comparing the two over a corpus.
                try:
                    suffix = f".{int(operand.bit):X}"
                except ValueError:
                    suffix = f".{operand.bit}"
                detail += f" bit={operand.bit}"
            if operand.index_reg:
                suffix += f"Z{operand.index_reg}"
                detail += f" Z{operand.index_reg} indexed"
            occs.append(
                ArgOcc(
                    device=apply_operand_modifiers(f"U{operand.unit:X}\\G{operand.number}", operand) if operand.modifiers else f"U{operand.unit:X}\\G{operand.number}{suffix}",
                    device_type="UG",
                    number=int(operand.number),
                    access="",
                    arg_index=arg_index,
                    detail=detail,
                )
            )
            if operand.index_reg:
                occs.append(
                    make_occ("Z", int(operand.index_reg), arg_index, detail="index register", index_register=True)
                )
            for extra in operand.extra_numbers:
                occs.append(make_occ("Z", int(extra), arg_index, detail="index register", index_register=True))
            continue

        if operand.kind != "device" or operand.number is None:
            continue

        number = int(operand.number)
        if operand.raw.startswith("d{"):
            # A plain device: an unrecognised type here means the header and
            # the element disagreed, and a guess would be worse than a gap.
            if operand.device_type in DEVICE_TYPES:
                occs.append(make_occ(operand.device_type, number, arg_index))
            continue

        if operand.raw.startswith("B{"):
            occs.append(make_occ(operand.device_type, number, arg_index, detail="range/indexed"))
            continue

        if operand.index_reg:
            occs.append(
                make_occ(operand.device_type, number, arg_index, detail=f"{operand.index_prefix}{operand.index_reg} indexed" + (f" bit=K{operand.bit}" if operand.bit else "") + (" indirect" if operand.indirect else ""))
            )
            occs.append(
                make_occ("Z", int(operand.index_reg), arg_index, detail="index register", index_register=True)
            )
            continue

        if operand.digit:
            # A digit specification names one device and covers four bits per
            # digit: K2M3410 is M3410 through M3417. Only the first was
            # recorded, so a search for one of the others answered "no
            # occurrences" -- the same wrong answer a block instruction used to
            # give. Unlike a block length, this span is a property of the
            # operand itself, so it holds whether the operand is read or
            # written.
            try:
                span = 4 * int(operand.digit)
            except ValueError:
                span = 1
            detail = f"digit=K{operand.digit}"
            if span > 1:
                detail += f"; covers {span} devices"
            occ = make_occ(operand.device_type, number, arg_index, detail=detail)
            occ.range_len = max(span, 1)
            occ.digit_width = max(span, 1)
            occs.append(occ)
            continue
        if operand.bit:
            occs.append(make_occ(operand.device_type, number, arg_index, detail=f"bit=K{operand.bit}" + (" indirect" if operand.indirect else "")))
            continue

        const_mod = M_CONST_MOD_RE.search(operand.raw)
        if const_mod:
            # A modifier the header named no token for. It stays reported as a
            # modification rather than being spelled into the device name.
            occs.append(make_occ(operand.device_type, number, arg_index, detail=f"mod=K{const_mod.group(1)}"))
            continue
        occs.append(make_occ(operand.device_type, number, arg_index, detail="modified"))

    return occs


def make_label_occ(token: str, arg_index: int, labels: LabelResolver | None) -> ArgOcc:
    """An occurrence of a label, named if the label table could be read.

    Unresolved it keeps the raw reference rather than being dropped, so the
    row still shows that something is there and where it came from.
    """
    parsed = split_label_token(token)
    ref = labels.resolve_token(token) if labels is not None and token else None
    if ref is not None and parsed is not None:
        return ArgOcc(
            device=ref.name,
            device_type=LABEL_DEVICE_TYPE,
            number=parsed[1],
            access="",
            arg_index=arg_index,
            detail=ref.detail,
        )
    return ArgOcc(
        device=token or "?label",
        device_type=LABEL_DEVICE_TYPE,
        number=parsed[1] if parsed else 0,
        access="",
        arg_index=arg_index,
        detail="label (unresolved)",
    )


def make_occ(
    dev_type: str, number: int, arg_index: int, detail: str = "", index_register: bool = False
) -> ArgOcc:
    dev_type = dev_type or "?"
    return ArgOcc(
        device=_format_device(dev_type, number) if dev_type != "?" else f"?{number}",
        device_type=dev_type,
        number=number,
        access="",
        arg_index=arg_index,
        detail=detail,
        is_index_register=index_register,
    )


def row_operations(row, labels: LabelResolver | None = None) -> tuple[list[DecodedOperation], str]:
    """Reuse decoding for a row and resolver without exposing mutable cache values.

    Resolver objects are retained and compared by identity, so an unrelated
    resolver cannot reuse a previous object's id. Resolvers are read-only
    during analysis; changed row data always discards every decoded variant.
    """
    if LABEL_TOKEN_PREFIX not in row.data:
        labels = None  # Device-only rows do not depend on a label resolver.
    cached = getattr(row, "_gx3_operations_cache", None)
    if cached is None or cached[0] != row.data:
        cached = (row.data, [])
        row._gx3_operations_cache = cached
    for resolver, result in cached[1]:
        if resolver is labels:
            return deepcopy(result)
    result = parse_row_operations(row.data, labels, syntax=row_syntax(row))
    cached[1].append((labels, result))
    return deepcopy(result)
