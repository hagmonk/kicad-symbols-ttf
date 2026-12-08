"""Deterministic TrueType (.ttf) compiler with word-bounded OpenType `liga` rules."""

from __future__ import annotations

import hashlib
import io
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from fontTools.feaLib.builder import addOpenTypeFeaturesFromString
from fontTools.fontBuilder import FontBuilder
from fontTools.ttLib import TTFont

from .catalog import Catalog, SymbolSpec
from .geometry import (
    ASCENDER,
    DESCENDER,
    SYMBOL_ADVANCE,
    UPM,
    build_lettering_ttglyph,
    build_notdef_ttglyph,
    build_symbol_ttglyph,
)
from .lettering import LETTERING_GLYPHS
from .sexpr import SExpr, extract_library_symbols

# Fixed OpenType epoch (seconds since 1904-01-01T00:00:00Z -> 2026-08-01T00:00:00Z)
FIXED_OT_TIMESTAMP = 3868377600


@dataclass(frozen=True)
class CompiledGlyphInfo:
    spec: SymbolSpec
    glyph_name: str
    advance_width: int
    bounds: tuple[int, int, int, int]
    contour_count: int
    expanded_ligatures: tuple[str, ...]


@dataclass(frozen=True)
class BuildResult:
    ttf_bytes: bytes
    ttf_sha256: str
    glyphs: tuple[CompiledGlyphInfo, ...]
    total_glyph_count: int
    total_ligature_rules: int


def _char_glyph_name(ch: str) -> str:
    return "space" if ch == " " else f"c_{ord(ch):04X}"


def _ci_token(ch: str) -> str:
    if "a" <= ch <= "z":
        return f"@ci_{ch}"
    return _char_glyph_name(ch)


def _build_fea_source(catalog: Catalog) -> tuple[str, dict[str, tuple[str, ...]], int]:
    alpha = "abcdefghijklmnopqrstuvwxyz"
    word_chars = [
        ch
        for ch in sorted(LETTERING_GLYPHS, key=ord)
        if ("0" <= ch <= "9") or ("A" <= ch <= "Z") or ("a" <= ch <= "z") or ch in ("_", "-")
    ]
    word_class_members = " ".join(_char_glyph_name(ch) for ch in word_chars)
    upper_members = " ".join(_char_glyph_name(ch.upper()) for ch in alpha)
    lower_members = " ".join(_char_glyph_name(ch) for ch in alpha)

    rules_by_len: dict[int, list[tuple[str, str]]] = defaultdict(list)
    seen_words: dict[str, str] = {}
    expanded_per_symbol: dict[str, tuple[str, ...]] = {}
    total_rules = 0

    for spec in catalog.symbols:
        sym_ligs: list[str] = []
        for base_lig in spec.ligatures:
            norm = base_lig.lower()
            owner = seen_words.get(norm)
            if owner is not None and owner != spec.glyph_name:
                raise ValueError(
                    f"case-folded ligature {norm!r} collides between {owner} and {spec.glyph_name}"
                )
            if owner is None:
                seen_words[norm] = spec.glyph_name
                rules_by_len[len(norm)].append((norm, spec.glyph_name))
                sym_ligs.append(norm)
                total_rules += 1
        expanded_per_symbol[spec.id] = tuple(sym_ligs)

    lines = [
        "languagesystem DFLT dflt;",
        "languagesystem latn dflt;",
        *[
            f"@ci_{ch} = [{_char_glyph_name(ch)} {_char_glyph_name(ch.upper())}];"
            for ch in alpha
        ],
        f"@WORD = [{word_class_members}];",
        "",
        f"lookup TO_LOWER {{ sub [{upper_members}] by [{lower_members}]; }} TO_LOWER;",
        "",
        "feature liga {",
    ]
    for length in sorted(rules_by_len, reverse=True):
        marked_any = " ".join(["@WORD'"] * length)
        lines.append(f"  lookup LIGA_FOLD_{length} {{")
        lines.append(f"    ignore sub @WORD {marked_any};")
        lines.append(f"    ignore sub {marked_any} @WORD;")
        for word, _ in sorted(rules_by_len[length]):
            marked_fold = " ".join(
                f"{_ci_token(ch)}' lookup TO_LOWER" if "a" <= ch <= "z" else f"{_ci_token(ch)}'"
                for ch in word
            )
            lines.append(f"    sub {marked_fold};")
        lines.append(f"  }} LIGA_FOLD_{length};")

    for length in sorted(rules_by_len, reverse=True):
        marked_any = " ".join(["@WORD'"] * length)
        lines.append(f"  lookup LIGA_EXEC_{length} {{")
        lines.append(f"    ignore sub @WORD {marked_any};")
        lines.append(f"    ignore sub {marked_any} @WORD;")
        for word, target_glyph in sorted(rules_by_len[length]):
            marked_seq = " ".join(f"{_char_glyph_name(ch)}'" for ch in word)
            lines.append(f"    sub {marked_seq} by {target_glyph};")
        lines.append(f"  }} LIGA_EXEC_{length};")

    lines.append("} liga;")
    lines.append("")
    return "\n".join(lines), expanded_per_symbol, total_rules


def compile_symbol_font(
    catalog: Catalog,
    stock_symbols_sexpr_text: str,
    overrides_sexpr_text: str | None = None,
) -> BuildResult:
    """Compile *catalog* + extracted `.kicad_sym` libraries into deterministic TTF bytes."""
    symbols_ast_map: dict[str, list[SExpr]] = extract_library_symbols(stock_symbols_sexpr_text)
    overrides_ast_map: dict[str, list[SExpr]] = (
        extract_library_symbols(overrides_sexpr_text) if overrides_sexpr_text else {}
    )

    glyph_order: list[str] = [".notdef"]
    glyf_map: dict[str, object] = {}
    metrics_map: dict[str, tuple[int, int]] = {}
    cmap: dict[int, str] = {}

    notdef_glyph, notdef_adv, notdef_lsb = build_notdef_ttglyph()
    glyf_map[".notdef"] = notdef_glyph
    metrics_map[".notdef"] = (notdef_adv, notdef_lsb)

    for ch in sorted(LETTERING_GLYPHS, key=ord):
        gname = _char_glyph_name(ch)
        if gname not in glyf_map:
            glyph_order.append(gname)
            tt_g, adv, lsb = build_lettering_ttglyph(LETTERING_GLYPHS[ch])
            glyf_map[gname] = tt_g
            metrics_map[gname] = (adv, lsb)
        cmap[ord(ch)] = gname

    fea_source, expanded_per_symbol, total_rules = _build_fea_source(catalog)
    compiled_infos: list[CompiledGlyphInfo] = []

    for spec in catalog.symbols:
        ast: list[SExpr] | None = None
        if spec.override_symbol is not None:
            ast = overrides_ast_map.get(spec.override_symbol)
            if ast is None:
                raise KeyError(
                    f"{spec.id}: override_symbol {spec.override_symbol!r} missing from overrides.kicad_sym"
                )
        elif spec.library == "overrides.kicad_sym":
            ast = overrides_ast_map.get(spec.symbol)
            if ast is None:
                raise KeyError(
                    f"{spec.id}: symbol {spec.symbol!r} missing from overrides.kicad_sym"
                )
        else:
            key = f"{spec.library.removesuffix('.kicad_sym')}__{spec.symbol}"
            ast = symbols_ast_map.get(key) or symbols_ast_map.get(spec.symbol)
            if ast is None:
                raise KeyError(
                    f"{spec.id}: symbol {key!r} (or {spec.symbol!r}) missing from stock_symbols.kicad_sym"
                )

        tt_g, lsb = build_symbol_ttglyph(ast, spec)
        gname = spec.glyph_name
        glyph_order.append(gname)
        glyf_map[gname] = tt_g
        metrics_map[gname] = (SYMBOL_ADVANCE, lsb)

        cmap[spec.codepoint] = gname
        for ucp in spec.unicode_aliases:
            cmap[ucp] = gname

        bounds = (
            (int(tt_g.xMin), int(tt_g.yMin), int(tt_g.xMax), int(tt_g.yMax))
            if tt_g.numberOfContours > 0
            else (0, 0, 0, 0)
        )
        compiled_infos.append(
            CompiledGlyphInfo(
                spec=spec,
                glyph_name=gname,
                advance_width=SYMBOL_ADVANCE,
                bounds=bounds,
                contour_count=int(tt_g.numberOfContours),
                expanded_ligatures=expanded_per_symbol[spec.id],
            )
        )

    ps_name = catalog.font_family.replace(" ", "") + "-" + catalog.font_style.replace(" ", "")
    full_name = f"{catalog.font_family} {catalog.font_style}".strip()

    fb = FontBuilder(UPM, isTTF=True)
    fb.setupGlyphOrder(glyph_order)
    fb.setupCharacterMap(cmap)
    fb.setupGlyf(glyf_map)
    fb.setupHorizontalMetrics(metrics_map)
    fb.setupHorizontalHeader(ascent=ASCENDER, descent=DESCENDER, lineGap=0)
    fb.setupNameTable(
        {
            "copyright": "Symbol artwork derived from KiCad Symbol Libraries (CC BY-SA 4.0 with KiCad Libraries Exception).",
            "familyName": catalog.font_family,
            "styleName": catalog.font_style,
            "uniqueFontIdentifier": f"{ps_name};{catalog.version}",
            "fullName": full_name,
            "psName": ps_name,
            "version": f"Version {catalog.version}",
            "description": "Curated generic electrical schematic symbols compiled from KiCad libraries.",
            "licenseDescription": "CC BY-SA 4.0 with KiCad Libraries Exception",
            "licenseInfoURL": "https://creativecommons.org/licenses/by-sa/4.0/",
        }
    )
    fb.setupOS2(
        version=4,
        sTypoAscender=ASCENDER,
        sTypoDescender=DESCENDER,
        sTypoLineGap=0,
        usWinAscent=ASCENDER,
        usWinDescent=abs(DESCENDER),
        sxHeight=860,
        sCapHeight=1220,
        fsSelection=0x0040 | 0x0080,
    )
    fb.setupPost(keepGlyphNames=True)
    addOpenTypeFeaturesFromString(fb.font, fea_source)

    fb.font["head"].created = FIXED_OT_TIMESTAMP
    fb.font["head"].modified = FIXED_OT_TIMESTAMP
    fb.font["head"].fontRevision = float(catalog.version)

    buf = io.BytesIO()
    fb.save(buf)
    ttf_bytes = buf.getvalue()

    with TTFont(io.BytesIO(ttf_bytes)) as check_font:
        _ = check_font["glyf"].keys()
        _ = check_font["GSUB"]
        _ = check_font.getBestCmap()

    return BuildResult(
        ttf_bytes=ttf_bytes,
        ttf_sha256=hashlib.sha256(ttf_bytes).hexdigest(),
        glyphs=tuple(compiled_infos),
        total_glyph_count=len(glyph_order),
        total_ligature_rules=total_rules,
    )


def write_ttf_atomic(path: Path, ttf_bytes: bytes) -> None:
    """Write *ttf_bytes* atomically via a sibling temporary file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(ttf_bytes)
    tmp.replace(path)
