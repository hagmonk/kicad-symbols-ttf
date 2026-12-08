"""Curated symbol catalog loader and strict schema validator."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from pathlib import Path

from .lettering import LETTERING_GLYPHS

_ID_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_HEX_CP_RE = re.compile(r"^U\+([0-9A-F]{4,6})$")
_LIGATURE_RE = re.compile(r"^[a-z0-9_+-]{2,32}$")


class CatalogError(ValueError):
    """Raised when catalog.json fails validation."""


@dataclass(frozen=True)
class SymbolSpec:
    id: str
    title: str
    category: str
    library: str
    symbol: str
    codepoint: int
    unicode_aliases: tuple[int, ...]
    ligatures: tuple[str, ...]
    override_symbol: str | None = None
    rotate_deg: float = 0.0
    mirror_x: bool = False
    strip_enclosing_circle: bool = False
    strip_background_box: bool = False
    fill_diode_triangles: bool = True
    omit_power_pins: bool = False
    input_polarity_marks: bool = False
    omit_texts: tuple[str, ...] = ()
    stub_mm: float = 1.27

    @property
    def glyph_name(self) -> str:
        return f"sym_{self.id}"

    @property
    def codepoint_hex(self) -> str:
        return f"U+{self.codepoint:04X}"


@dataclass(frozen=True)
class Catalog:
    font_family: str
    font_style: str
    version: str
    symbols: tuple[SymbolSpec, ...]

    def with_family_name(self, family_name: str) -> Catalog:
        cleaned = family_name.strip()
        if not cleaned:
            raise CatalogError("font family name must not be empty")
        return replace(self, font_family=cleaned)

    def pure_stock_only(self) -> Catalog:
        """Return a copy omitting synthetic `overrides.kicad_sym`-only symbols and overrides."""
        kept = tuple(
            replace(s, override_symbol=None)
            for s in self.symbols
            if s.library != "overrides.kicad_sym"
        )
        return replace(self, symbols=kept)


def _parse_codepoint(raw: str, *, context: str) -> int:
    m = _HEX_CP_RE.match(raw)
    if not m:
        raise CatalogError(f"{context}: invalid codepoint {raw!r} (expected U+XXXX)")
    return int(m.group(1), 16)


def load_catalog(path: Path) -> Catalog:
    """Load and validate a symbol catalog JSON file."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema_version") != 1:
        raise CatalogError(f"unsupported catalog schema_version: {data.get('schema_version')!r}")

    font_family = str(data["font_family"])
    font_style = str(data.get("font_style", "Regular"))
    version = str(data.get("version", "1.000"))
    raw_symbols = data.get("symbols")
    if not isinstance(raw_symbols, list) or not raw_symbols:
        raise CatalogError("catalog must define a non-empty symbols list")

    reserved_cps = {ord(ch) for ch in LETTERING_GLYPHS}
    seen_ids: set[str] = set()
    seen_cps: dict[int, str] = {}
    seen_ligs: dict[str, str] = {}
    specs: list[SymbolSpec] = []

    for entry in raw_symbols:
        sid = str(entry["id"])
        if not _ID_RE.match(sid):
            raise CatalogError(f"invalid symbol id: {sid!r}")
        if sid in seen_ids:
            raise CatalogError(f"duplicate symbol id: {sid!r}")
        seen_ids.add(sid)

        cp = _parse_codepoint(str(entry["codepoint"]), context=sid)
        if not (0xE000 <= cp <= 0xF8FF):
            raise CatalogError(f"{sid}: primary codepoint {entry['codepoint']} must be in BMP PUA")
        if cp in seen_cps:
            raise CatalogError(
                f"{sid}: duplicate codepoint U+{cp:04X} (already used by {seen_cps[cp]})"
            )
        seen_cps[cp] = sid

        uni_aliases: list[int] = []
        for raw_u in entry.get("unicode_aliases", []):
            ucp = _parse_codepoint(str(raw_u), context=f"{sid}.unicode_aliases")
            if ucp in reserved_cps:
                raise CatalogError(
                    f"{sid}: unicode_alias U+{ucp:04X} collides with reserved lettering glyph"
                )
            if ucp in seen_cps:
                raise CatalogError(
                    f"{sid}: unicode_alias U+{ucp:04X} collides with {seen_cps[ucp]}"
                )
            seen_cps[ucp] = sid
            uni_aliases.append(ucp)

        raw_ligs = entry.get("ligatures")
        if not isinstance(raw_ligs, list) or not raw_ligs:
            raise CatalogError(f"{sid}: must specify at least one ligature")
        ligs: list[str] = []
        for raw_lig in raw_ligs:
            lig = str(raw_lig).lower()
            if not _LIGATURE_RE.match(lig):
                raise CatalogError(f"{sid}: invalid ligature {raw_lig!r}")
            owner = seen_ligs.get(lig)
            if owner is not None and owner != sid:
                raise CatalogError(f"{sid}: ligature {lig!r} collides with symbol {owner!r}")
            if lig not in ligs:
                seen_ligs[lig] = sid
                ligs.append(lig)

        rotate_deg = float(entry.get("rotate_deg", 0.0))
        if rotate_deg not in (-180.0, -90.0, 0.0, 90.0, 180.0, 270.0):
            raise CatalogError(f"{sid}: unsupported rotate_deg {rotate_deg}")

        raw_override = entry.get("override_symbol")
        override_sym = str(raw_override).strip() if raw_override is not None else None
        if override_sym == "":
            override_sym = None

        omit_texts = tuple(str(t) for t in entry.get("omit_texts", []))

        specs.append(
            SymbolSpec(
                id=sid,
                title=str(entry["title"]),
                category=str(entry["category"]),
                library=str(entry["library"]),
                symbol=str(entry["symbol"]),
                codepoint=cp,
                unicode_aliases=tuple(uni_aliases),
                ligatures=tuple(ligs),
                override_symbol=override_sym,
                rotate_deg=rotate_deg,
                mirror_x=bool(entry.get("mirror_x", False)),
                strip_enclosing_circle=bool(entry.get("strip_enclosing_circle", False)),
                strip_background_box=bool(entry.get("strip_background_box", False)),
                fill_diode_triangles=bool(entry.get("fill_diode_triangles", True)),
                omit_power_pins=bool(entry.get("omit_power_pins", False)),
                input_polarity_marks=bool(entry.get("input_polarity_marks", False)),
                omit_texts=omit_texts,
                stub_mm=float(entry.get("stub_mm", 1.27)),
            )
        )

    return Catalog(
        font_family=font_family,
        font_style=font_style,
        version=version,
        symbols=tuple(specs),
    )
