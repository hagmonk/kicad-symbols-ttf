"""Lossless S-expression parser, serializer, and inheritance resolver for .kicad_sym."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Atom:
    value: str


type SExpr = Atom | str | list[SExpr]


class SExprError(ValueError):
    """Raised when a .kicad_sym S-expression is malformed."""


def parse_sexpr(text: str) -> SExpr:
    """Parse a complete single S-expression from *text*."""
    items, pos = _parse_many(text, 0, stop_at_close=False)
    if pos != len(text):
        raise SExprError(f"unexpected trailing characters at byte {pos}")
    if len(items) != 1:
        raise SExprError(f"expected 1 root S-expression, got {len(items)}")
    return items[0]


def _parse_many(text: str, pos: int, *, stop_at_close: bool) -> tuple[list[SExpr], int]:
    n = len(text)
    out: list[SExpr] = []
    while pos < n:
        ch = text[pos]
        if ch.isspace():
            pos += 1
            continue
        if ch == ";":
            end_nl = text.find("\n", pos)
            pos = n if end_nl < 0 else end_nl + 1
            continue
        if ch == ")":
            if not stop_at_close:
                raise SExprError(f"unexpected ')' at offset {pos}")
            return out, pos + 1
        if ch == "(":
            children, pos = _parse_many(text, pos + 1, stop_at_close=True)
            out.append(children)
            continue
        if ch == '"':
            s_val, pos = _parse_string(text, pos + 1)
            out.append(s_val)
            continue
        start = pos
        while pos < n and not text[pos].isspace() and text[pos] not in '()"':
            pos += 1
        out.append(Atom(text[start:pos]))
    if stop_at_close:
        raise SExprError("unterminated '(' in S-expression")
    return out, pos


def _parse_string(text: str, pos: int) -> tuple[str, int]:
    n = len(text)
    chars: list[str] = []
    while pos < n:
        ch = text[pos]
        if ch == '"':
            return "".join(chars), pos + 1
        if ch == "\\":
            pos += 1
            if pos >= n:
                raise SExprError("unterminated string escape")
            esc = text[pos]
            if esc == "n":
                chars.append("\n")
            elif esc == "r":
                chars.append("\r")
            elif esc == "t":
                chars.append("\t")
            else:
                chars.append(esc)
            pos += 1
            continue
        chars.append(ch)
        pos += 1
    raise SExprError("unterminated string literal")


def head_atom(node: SExpr) -> str | None:
    """Return the leading atom name of a list expression, or None."""
    if isinstance(node, list) and node and isinstance(node[0], Atom):
        return node[0].value
    return None


def find_children(node: list[SExpr], tag: str) -> list[list[SExpr]]:
    """Return all direct list children whose head atom equals *tag*."""
    return [child for child in node[1:] if isinstance(child, list) and head_atom(child) == tag]


def find_child(node: list[SExpr], tag: str) -> list[SExpr] | None:
    """Return the first direct list child whose head atom equals *tag*, or None."""
    for child in node[1:]:
        if isinstance(child, list) and head_atom(child) == tag:
            return child
    return None


def float_arg(node: list[SExpr], index: int) -> float:
    """Convert positional argument *index* of *node* into a float."""
    val = node[index]
    if isinstance(val, Atom):
        return float(val.value)
    if isinstance(val, str):
        return float(val)
    raise SExprError(f"expected numeric atom at index {index}, got {val!r}")


def serialize_sexpr(node: SExpr, indent: int = 0) -> str:
    """Serialize an S-expression deterministically in compact KiCad style."""
    if isinstance(node, Atom):
        return node.value
    if isinstance(node, str):
        escaped = (
            node.replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("\n", "\\n")
            .replace("\r", "\\r")
            .replace("\t", "\\t")
        )
        return f'"{escaped}"'
    if not node:
        return "()"
    if all(not isinstance(item, list) for item in node):
        return "(" + " ".join(serialize_sexpr(item) for item in node) + ")"
    pad = "\t" * indent
    child_pad = "\t" * (indent + 1)
    head_parts: list[str] = []
    idx = 0
    while idx < len(node) and not isinstance(node[idx], list):
        head_parts.append(serialize_sexpr(node[idx]))
        idx += 1
    lines = [f"{pad}({' '.join(head_parts)}"]
    for item in node[idx:]:
        if isinstance(item, list):
            lines.append(serialize_sexpr(item, indent + 1))
        else:
            lines.append(f"{child_pad}{serialize_sexpr(item)}")
    lines.append(f"{pad})")
    return "\n".join(lines)


def extract_library_symbols(lib_text: str) -> dict[str, list[SExpr]]:
    """Parse a .kicad_sym file and return top-level symbols keyed by symbol name."""
    root = parse_sexpr(lib_text)
    if not isinstance(root, list) or head_atom(root) != "kicad_symbol_lib":
        raise SExprError("expected (kicad_symbol_lib ...) root")
    symbols: dict[str, list[SExpr]] = {}
    for sym in find_children(root, "symbol"):
        if len(sym) < 2 or not isinstance(sym[1], str):
            raise SExprError("malformed top-level (symbol ...) header")
        symbols[sym[1]] = sym
    return symbols


def _rename_subsymbol(sub: list[SExpr], old_prefix: str, new_prefix: str) -> list[SExpr]:
    copied = list(sub)
    if len(copied) >= 2 and isinstance(copied[1], str) and copied[1].startswith(old_prefix + "_"):
        suffix = copied[1][len(old_prefix) :]
        copied[1] = new_prefix + suffix
    return copied


def resolve_symbol(
    symbols: dict[str, list[SExpr]],
    name: str,
    *,
    target_name: str | None = None,
    _seen: frozenset[str] = frozenset(),
) -> list[SExpr]:
    """Resolve a top-level symbol (flattening any `(extends ...)` chain) under *target_name*."""
    if name in _seen:
        raise SExprError(f"cyclic symbol inheritance involving {name!r}")
    if name not in symbols:
        raise SExprError(f"symbol {name!r} not found in library")

    raw = symbols[name]
    out_name = target_name if target_name is not None else name
    ext = find_child(raw, "extends")
    if ext is None:
        result: list[SExpr] = [Atom("symbol"), out_name]
        for item in raw[2:]:
            if isinstance(item, list) and head_atom(item) == "symbol":
                result.append(_rename_subsymbol(item, name, out_name))
            else:
                result.append(item)
        return result

    if len(ext) < 2 or not isinstance(ext[1], str):
        raise SExprError(f"malformed (extends ...) in symbol {name!r}")
    parent_name = ext[1]
    parent = resolve_symbol(
        symbols, parent_name, target_name=out_name, _seen=_seen | {name}
    )

    child_props: dict[str, list[SExpr]] = {}
    child_subs: list[list[SExpr]] = []
    other_children: list[SExpr] = []
    for item in raw[2:]:
        if isinstance(item, list):
            tag = head_atom(item)
            if tag == "extends":
                continue
            if tag == "property" and len(item) >= 2 and isinstance(item[1], str):
                child_props[item[1]] = item
                continue
            if tag == "symbol":
                child_subs.append(_rename_subsymbol(item, name, out_name))
                continue
        other_children.append(item)

    merged: list[SExpr] = [Atom("symbol"), out_name]
    seen_props: set[str] = set()
    for item in parent[2:]:
        if isinstance(item, list):
            tag = head_atom(item)
            if tag == "property" and len(item) >= 2 and isinstance(item[1], str):
                pname = item[1]
                seen_props.add(pname)
                merged.append(child_props.get(pname, item))
                continue
            if tag == "symbol" and child_subs:
                continue
        merged.append(item)

    for pname, prop in child_props.items():
        if pname not in seen_props:
            merged.append(prop)
    merged.extend(child_subs)
    for item in other_children:
        if item not in merged:
            merged.append(item)
    return merged
