"""Command-line entrypoint (`kicad-symbols-ttf`) for stock sync, build, check, install, and skill setup."""

from __future__ import annotations

import argparse
import ctypes
import ctypes.util
import hashlib
import json
import os
import shutil
import subprocess
import sys
from collections import defaultdict
from collections.abc import Mapping
from pathlib import Path

from .catalog import Catalog, load_catalog
from .compiler import compile_symbol_font, write_ttf_atomic
from .sexpr import Atom, SExpr, extract_library_symbols, resolve_symbol, serialize_sexpr
from .specimen import write_deliverables

DEFAULT_MACOS_SYMBOLS_DIR = Path("/Applications/KiCad/KiCad.app/Contents/SharedSupport/symbols")
DEFAULT_LINUX_SYMBOLS_DIR = Path("/usr/share/kicad/symbols")


def _default_kicad_symbols_dir() -> Path:
    if sys.platform != "darwin" and DEFAULT_LINUX_SYMBOLS_DIR.is_dir():
        return DEFAULT_LINUX_SYMBOLS_DIR
    return DEFAULT_MACOS_SYMBOLS_DIR


def bundled_data_dir() -> Path:
    """Return the package-resident `data/` directory (works in checkouts and installed wheels)."""
    return Path(__file__).resolve().parent / "data"


def _checkout_root() -> Path | None:
    pkg_dir = Path(__file__).resolve().parent
    if len(pkg_dir.parents) >= 2:
        candidate = pkg_dir.parents[1]
        if (candidate / "pyproject.toml").is_file() and (
            candidate / "src" / "kicad_symbols_ttf"
        ).is_dir():
            return candidate
    return None


def _default_output_dir() -> Path:
    root = _checkout_root()
    if root is not None:
        return root / "output"
    return Path.cwd() / "output"


def resolve_user_fonts_dir(
    *,
    platform: str | None = None,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> Path:
    """Return the OS-native per-user font installation directory, or raise RuntimeError."""
    plat = sys.platform if platform is None else platform
    user_home = (Path.home() if home is None else home).resolve()
    environ = os.environ if env is None else env
    if plat == "darwin":
        return user_home / "Library" / "Fonts"
    if plat.startswith("linux"):
        xdg_data = environ.get("XDG_DATA_HOME", "").strip()
        if xdg_data and Path(xdg_data).is_absolute():
            data_root = Path(xdg_data)
        else:
            data_root = user_home / ".local" / "share"
        return data_root / "fonts"
    raise RuntimeError(
        f"automatic user font installation is unsupported on platform {plat!r}; "
        "pass --fonts-dir to export the TTF to an explicit directory"
    )


def _refresh_macos_font_registration(
    ttf_path: Path, expected_family: str, expected_sha256: str
) -> None:
    """Register *ttf_path* in macOS CoreText user scope and verify it resolves to that exact copy."""
    ct_lib = ctypes.util.find_library("CoreText")
    cf_lib = ctypes.util.find_library("CoreFoundation")
    if not ct_lib or not cf_lib:
        raise RuntimeError(
            "macOS CoreText/CoreFoundation frameworks unavailable for font registration"
        )
    cf = ctypes.CDLL(cf_lib)
    ct = ctypes.CDLL(ct_lib)

    cf.CFURLCreateFromFileSystemRepresentation.argtypes = [
        ctypes.c_void_p,
        ctypes.c_char_p,
        ctypes.c_long,
        ctypes.c_bool,
    ]
    cf.CFURLCreateFromFileSystemRepresentation.restype = ctypes.c_void_p
    cf.CFURLGetFileSystemRepresentation.argtypes = [
        ctypes.c_void_p,
        ctypes.c_bool,
        ctypes.c_char_p,
        ctypes.c_long,
    ]
    cf.CFURLGetFileSystemRepresentation.restype = ctypes.c_bool
    cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
    cf.CFStringCreateWithCString.restype = ctypes.c_void_p
    cf.CFRelease.argtypes = [ctypes.c_void_p]
    cf.CFRelease.restype = None

    ct.CTFontManagerUnregisterFontsForURL.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_void_p,
    ]
    ct.CTFontManagerUnregisterFontsForURL.restype = ctypes.c_bool
    ct.CTFontManagerRegisterFontsForURL.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_void_p,
    ]
    ct.CTFontManagerRegisterFontsForURL.restype = ctypes.c_bool
    ct.CTFontCreateWithName.argtypes = [ctypes.c_void_p, ctypes.c_double, ctypes.c_void_p]
    ct.CTFontCreateWithName.restype = ctypes.c_void_p
    ct.CTFontCopyAttribute.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    ct.CTFontCopyAttribute.restype = ctypes.c_void_p

    target_resolved = ttf_path.resolve()
    raw = str(target_resolved).encode("utf-8")
    url = cf.CFURLCreateFromFileSystemRepresentation(None, raw, len(raw), False)
    if not url:
        raise RuntimeError(f"failed to construct CFURL for {target_resolved}")
    try:
        scope_user = 2  # kCTFontManagerScopePersistent / kCTFontManagerScopeUser
        ct.CTFontManagerUnregisterFontsForURL(url, scope_user, None)
        ct.CTFontManagerRegisterFontsForURL(url, scope_user, None)
    finally:
        cf.CFRelease(url)

    k_utf8 = 0x08000100
    req_cf = cf.CFStringCreateWithCString(None, expected_family.encode("utf-8"), k_utf8)
    attr_cf = cf.CFStringCreateWithCString(None, b"NSCTFontFileURLAttribute", k_utf8)
    if not req_cf or not attr_cf:
        if req_cf:
            cf.CFRelease(req_cf)
        if attr_cf:
            cf.CFRelease(attr_cf)
        raise RuntimeError("failed to allocate CFStrings for CoreText font verification")
    try:
        ct_font = ct.CTFontCreateWithName(req_cf, 24.0, None)
        if not ct_font:
            raise RuntimeError(
                f"CoreText failed to instantiate installed font {expected_family!r}"
            )
        try:
            resolved_url = ct.CTFontCopyAttribute(ct_font, attr_cf)
            if not resolved_url:
                raise RuntimeError(
                    f"CoreText returned no file URL attribute when resolving {expected_family!r}"
                )
            try:
                path_buf = ctypes.create_string_buffer(4096)
                if not cf.CFURLGetFileSystemRepresentation(resolved_url, True, path_buf, 4096):
                    raise RuntimeError("failed to decode resolved CoreText font file path")
                resolved_path = Path(path_buf.value.decode("utf-8")).resolve()
            finally:
                cf.CFRelease(resolved_url)
        finally:
            cf.CFRelease(ct_font)
    finally:
        cf.CFRelease(attr_cf)
        cf.CFRelease(req_cf)

    if resolved_path != target_resolved:
        raise RuntimeError(
            f"CoreText resolved {expected_family!r} to {resolved_path} instead of installed {target_resolved}"
        )
    actual_sha = hashlib.sha256(resolved_path.read_bytes()).hexdigest()
    if actual_sha != expected_sha256:
        raise RuntimeError(
            f"installed font digest mismatch at {resolved_path}: got {actual_sha}, expected {expected_sha256}"
        )


def _refresh_and_verify_linux_font(
    dest_ttf: Path,
    expected_family: str,
    expected_sha256: str,
    *,
    which_fn=shutil.which,
    run_fn=subprocess.run,
) -> None:
    """Refresh active Fontconfig search paths and verify `fc-match` resolves to *dest_ttf*."""
    fc_cache = which_fn("fc-cache")
    fc_match = which_fn("fc-match")
    if not fc_cache or not fc_match:
        raise RuntimeError(
            "fc-cache and fc-match are required to register and verify user fonts on Linux; "
            "install fontconfig or pass --fonts-dir to export without registration"
        )
    run_fn(
        [fc_cache, "-f"],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    match_proc = run_fn(
        [fc_match, "--format=%{file}", expected_family],
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )
    matched_raw = (match_proc.stdout or "").strip()
    if not matched_raw:
        raise RuntimeError(f"fc-match returned empty path for {expected_family!r}")
    matched_path = Path(matched_raw).resolve()
    target_resolved = dest_ttf.resolve()
    if matched_path != target_resolved:
        raise RuntimeError(
            f"fontconfig resolved {expected_family!r} to {matched_path} instead of installed {target_resolved}"
        )
    actual_sha = hashlib.sha256(matched_path.read_bytes()).hexdigest()
    if actual_sha != expected_sha256:
        raise RuntimeError(
            f"installed font digest mismatch at {matched_path}: got {actual_sha}, expected {expected_sha256}"
        )


def extract_stock_subset(catalog: Catalog, symbols_dir: Path) -> tuple[str, dict[str, object]]:
    """Extract and flatten only the stock-library symbols referenced by *catalog*."""
    by_lib: dict[str, list[tuple[str, str]]] = {}
    for spec in catalog.symbols:
        if spec.library == "overrides.kicad_sym":
            continue
        pair = (spec.library, spec.symbol)
        lib_list = by_lib.setdefault(spec.library, [])
        if pair not in lib_list:
            lib_list.append(pair)

    lib_hashes: dict[str, dict[str, object]] = {}
    extracted_nodes: list[SExpr] = [
        Atom("kicad_symbol_lib"),
        [Atom("version"), Atom("20231120")],
        [Atom("generator"), "kicad-symbols-ttf"],
    ]

    for lib_name in sorted(by_lib):
        lib_path = symbols_dir / lib_name
        if not lib_path.is_file():
            raise FileNotFoundError(f"KiCad symbol library not found: {lib_path}")
        raw_bytes = lib_path.read_bytes()
        lib_hashes[lib_name] = {
            "sha256": hashlib.sha256(raw_bytes).hexdigest(),
            "size_bytes": len(raw_bytes),
        }
        parsed = extract_library_symbols(raw_bytes.decode("utf-8"))
        lib_stem = lib_name.removesuffix(".kicad_sym")
        for _, sym_name in sorted(by_lib[lib_name]):
            key = f"{lib_stem}__{sym_name}"
            resolved = resolve_symbol(parsed, sym_name, target_name=key)
            extracted_nodes.append(resolved)

    sexpr_text = serialize_sexpr(extracted_nodes) + "\n"
    sources_doc = {
        "schema_version": 1,
        "stock_extract_sha256": hashlib.sha256(sexpr_text.encode("utf-8")).hexdigest(),
        "libraries": lib_hashes,
    }
    return sexpr_text, sources_doc


def render_skill_glyph_catalog_markdown(catalog: Catalog) -> str:
    """Render the deterministic Markdown reference table for `skills/kicad-symbols/references/`."""
    by_cat: dict[str, list] = defaultdict(list)
    for spec in catalog.symbols:
        by_cat[spec.category].append(spec)

    lines = [
        f"# `{catalog.font_family}` Glyph & Ligature Reference ({len(catalog.symbols)} Symbols)",
        "",
        "Auto-generated from `catalog.json` via `kicad-symbols-ttf sync-skill-ref`.",
        "",
        "- **Case-insensitive `liga` keywords**: type any keyword below as a standalone word (bounded by spaces, punctuation, or start/end of text) with `font-variant-ligatures: common-ligatures` enabled.",
        "- **Private Use Area (PUA)**: every symbol has a stable single-character codepoint in `U+E000`–`U+E0AB`.",
        "- **Standard Unicode**: Earth Ground (`U+23DA` `⏚`), Fuse (`U+23DB` `⏛`), Direct Current (`U+2393` `⎓`), Alternating Current (`U+23E6` `⏦`), plus ASCII, `Ω`, `µ`, `±`, `°`.",
        "",
    ]

    for cat_name, specs in by_cat.items():
        lines.append(f"## {cat_name} ({len(specs)})")
        lines.append("")
        lines.append("| Symbol | Primary Keyword | Alias Keywords | Codepoint | Unicode |")
        lines.append("|---|---|---|---|---|")
        for s in specs:
            primary = f"`{s.ligatures[0]}`"
            aliases = ", ".join(f"`{a}`" for a in s.ligatures[1:]) if len(s.ligatures) > 1 else "—"
            uni = (
                ", ".join(f"`U+{u:04X}`" for u in s.unicode_aliases)
                if s.unicode_aliases
                else "—"
            )
            lines.append(
                f"| {s.title} | {primary} | {aliases} | `{s.codepoint_hex}` | {uni} |"
            )
        lines.append("")

    return "\n".join(lines)


def _load_validated_inputs(
    *,
    catalog_arg: str | None,
    stock_arg: str | None,
    overrides_arg: str | None = None,
    family_name: str | None = None,
    pure_stock: bool = False,
) -> tuple[Catalog, bytes, str | None, str]:
    data_dir = bundled_data_dir()
    catalog_path = Path(catalog_arg) if catalog_arg else data_dir / "catalog.json"
    stock_path = Path(stock_arg) if stock_arg else data_dir / "stock_symbols.kicad_sym"
    overrides_path = Path(overrides_arg) if overrides_arg else data_dir / "overrides.kicad_sym"

    catalog = load_catalog(catalog_path)
    if family_name:
        catalog = catalog.with_family_name(family_name)
    if pure_stock:
        catalog = catalog.pure_stock_only()

    stock_bytes = stock_path.read_bytes()
    stock_sha = hashlib.sha256(stock_bytes).hexdigest()

    sources_path = data_dir / "sources.json"
    if stock_arg is None and sources_path.is_file():
        expected = json.loads(sources_path.read_text(encoding="utf-8")).get(
            "stock_extract_sha256"
        )
        if expected != stock_sha:
            raise ValueError(
                f"stock_symbols.kicad_sym SHA-256 mismatch: got {stock_sha}, expected {expected}"
            )

    overrides_text: str | None = None
    if not pure_stock and overrides_path.is_file():
        overrides_text = overrides_path.read_text(encoding="utf-8")

    return catalog, stock_bytes, overrides_text, stock_sha


def cmd_sync_stock(args: argparse.Namespace) -> int:
    data_dir = bundled_data_dir()
    catalog = load_catalog(Path(args.catalog) if args.catalog else data_dir / "catalog.json")
    symbols_dir = Path(args.symbols_dir)
    sexpr_text, sources_doc = extract_stock_subset(catalog, symbols_dir)

    stock_path = Path(args.out_stock) if args.out_stock else data_dir / "stock_symbols.kicad_sym"
    sources_path = Path(args.out_sources) if args.out_sources else data_dir / "sources.json"
    stock_path.write_text(sexpr_text, encoding="utf-8")
    sources_path.write_text(json.dumps(sources_doc, indent=2) + "\n", encoding="utf-8")
    stock_count = sum(1 for s in catalog.symbols if s.library != "overrides.kicad_sym")
    print(
        f"Synced {stock_count} stock-backed catalog entries from {len(sources_doc['libraries'])} libraries -> {stock_path}"
    )
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    catalog, stock_bytes, overrides_text, stock_sha = _load_validated_inputs(
        catalog_arg=args.catalog,
        stock_arg=args.stock,
        overrides_arg=args.overrides,
        family_name=args.family_name,
        pure_stock=args.pure_stock,
    )
    result = compile_symbol_font(catalog, stock_bytes.decode("utf-8"), overrides_text)
    out_dir = Path(args.output_dir) if args.output_dir else _default_output_dir()
    paths = write_deliverables(out_dir, catalog, result, sources_sha256=stock_sha)
    print(
        json.dumps(
            {
                "font_family": catalog.font_family,
                "pure_stock": bool(args.pure_stock),
                "ttf": str(paths["ttf"]),
                "specimen": str(paths["specimen"]),
                "glyphs": str(paths["glyphs"]),
                "ttf_sha256": result.ttf_sha256,
                "symbols": len(result.glyphs),
                "ligature_rules": result.total_ligature_rules,
            },
            indent=2,
        )
    )
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    catalog, stock_bytes, overrides_text, _ = _load_validated_inputs(
        catalog_arg=args.catalog,
        stock_arg=args.stock,
        overrides_arg=args.overrides,
        family_name=args.family_name,
        pure_stock=args.pure_stock,
    )
    stock_str = stock_bytes.decode("utf-8")
    res_a = compile_symbol_font(catalog, stock_str, overrides_text)
    res_b = compile_symbol_font(catalog, stock_str, overrides_text)
    if res_a.ttf_sha256 != res_b.ttf_sha256 or res_a.ttf_bytes != res_b.ttf_bytes:
        raise ValueError("non-deterministic TTF build output detected")

    for g in res_a.glyphs:
        if g.contour_count <= 0:
            raise ValueError(f"{g.spec.id}: compiled glyph has zero contours")

    mode = "pure-stock" if args.pure_stock else "curated"
    print(
        f"OK ({mode}, {catalog.font_family!r}): {len(res_a.glyphs)} symbols, "
        f"{res_a.total_glyph_count} total glyphs, {res_a.total_ligature_rules} ligature rules, "
        f"sha256={res_a.ttf_sha256}"
    )
    return 0


def install_or_export_font(
    *,
    catalog: Catalog,
    stock_bytes: bytes,
    overrides_text: str | None = None,
    output_dir: Path,
    explicit_fonts_dir: Path | None = None,
    platform: str | None = None,
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
    which_fn=shutil.which,
    run_fn=subprocess.run,
    macos_verify_fn=_refresh_macos_font_registration,
) -> dict[str, object]:
    """Build deliverables and either install+verify in the OS user font store or export to a dir."""
    stock_sha = hashlib.sha256(stock_bytes).hexdigest()
    result = compile_symbol_font(catalog, stock_bytes.decode("utf-8"), overrides_text)
    paths = write_deliverables(output_dir, catalog, result, sources_sha256=stock_sha)

    if explicit_fonts_dir is not None:
        dest_ttf = explicit_fonts_dir / paths["ttf"].name
        write_ttf_atomic(dest_ttf, result.ttf_bytes)
        return {
            "font_family": catalog.font_family,
            "exported_ttf": str(dest_ttf),
            "registered": False,
            "output_ttf": str(paths["ttf"]),
            "specimen": str(paths["specimen"]),
            "ttf_sha256": result.ttf_sha256,
            "symbols": len(result.glyphs),
        }

    plat = sys.platform if platform is None else platform
    fonts_dir = resolve_user_fonts_dir(platform=plat, env=env, home=home)
    if plat.startswith("linux") and (not which_fn("fc-cache") or not which_fn("fc-match")):
        raise RuntimeError(
            "fc-cache and fc-match are required to register and verify user fonts on Linux; "
            "install fontconfig or pass --fonts-dir to export without registration"
        )

    dest_ttf = fonts_dir / paths["ttf"].name
    write_ttf_atomic(dest_ttf, result.ttf_bytes)
    if plat == "darwin":
        macos_verify_fn(dest_ttf, catalog.font_family, result.ttf_sha256)
    elif plat.startswith("linux"):
        _refresh_and_verify_linux_font(
            dest_ttf,
            catalog.font_family,
            result.ttf_sha256,
            which_fn=which_fn,
            run_fn=run_fn,
        )

    return {
        "font_family": catalog.font_family,
        "installed_ttf": str(dest_ttf),
        "registered": True,
        "platform": plat,
        "output_ttf": str(paths["ttf"]),
        "specimen": str(paths["specimen"]),
        "ttf_sha256": result.ttf_sha256,
        "symbols": len(result.glyphs),
    }


def cmd_install(args: argparse.Namespace) -> int:
    catalog, stock_bytes, overrides_text, _ = _load_validated_inputs(
        catalog_arg=args.catalog,
        stock_arg=args.stock,
        overrides_arg=args.overrides,
        family_name=args.family_name,
        pure_stock=args.pure_stock,
    )
    out_dir = Path(args.output_dir) if args.output_dir else _default_output_dir()
    explicit_dir = Path(args.fonts_dir) if args.fonts_dir else None
    summary = install_or_export_font(
        catalog=catalog,
        stock_bytes=stock_bytes,
        overrides_text=overrides_text,
        output_dir=out_dir,
        explicit_fonts_dir=explicit_dir,
    )
    print(json.dumps(summary, indent=2))
    return 0


def cmd_sync_skill_ref(args: argparse.Namespace) -> int:
    data_dir = bundled_data_dir()
    catalog = load_catalog(Path(args.catalog) if args.catalog else data_dir / "catalog.json")
    if args.out:
        out_path = Path(args.out)
    else:
        root = _checkout_root()
        if root is None:
            raise RuntimeError("pass --out when running sync-skill-ref outside a repo checkout")
        out_path = root / "skills" / "kicad-symbols" / "references" / "glyph-catalog.md"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    md = render_skill_glyph_catalog_markdown(catalog)
    out_path.write_text(md, encoding="utf-8")
    print(f"Wrote {len(catalog.symbols)} symbols -> {out_path}")
    return 0


def install_global_skill_symlinks(
    skill_source_dir: Path,
    *,
    target_dirs: list[Path] | None = None,
    home: Path | None = None,
) -> list[Path]:
    """Symlink *skill_source_dir* (`skills/kicad-symbols`) into global agent skill roots."""
    src = skill_source_dir.resolve()
    if not (src / "SKILL.md").is_file():
        raise FileNotFoundError(f"SKILL.md not found in {src}")

    if target_dirs:
        roots = [p.expanduser().resolve() for p in target_dirs]
    else:
        user_home = (Path.home() if home is None else home).resolve()
        candidates = [
            user_home / ".claude" / "skills",
            user_home / ".agents" / "skills",
            user_home / ".codex" / "skills",
        ]
        roots = [c for c in candidates if c.is_dir() or c.parent.is_dir()]
        hermes_skills = user_home / ".hermes" / "skills"
        if hermes_skills.is_dir():
            roots.append(hermes_skills / "hardware")

    installed: list[Path] = []
    for root in roots:
        root.mkdir(parents=True, exist_ok=True)
        link_path = root / src.name
        if link_path.is_symlink() or link_path.is_file():
            link_path.unlink()
        elif link_path.is_dir():
            raise FileExistsError(
                f"refusing to overwrite non-symlink directory {link_path}; remove it first"
            )
        link_path.symlink_to(src)
        installed.append(link_path)
    return installed


def cmd_install_skill(args: argparse.Namespace) -> int:
    if args.skill_dir:
        skill_src = Path(args.skill_dir)
    else:
        root = _checkout_root()
        if root is None:
            raise RuntimeError("pass --skill-dir when running install-skill outside a repo checkout")
        skill_src = root / "skills" / "kicad-symbols"
    targets = [Path(t) for t in args.target_dir] if args.target_dir else None
    links = install_global_skill_symlinks(skill_src, target_dirs=targets)
    print(
        json.dumps(
            {"skill_source": str(skill_src.resolve()), "symlinks": [str(p) for p in links]},
            indent=2,
        )
    )
    return 0


def _add_common_compile_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--catalog", help="Override catalog.json path")
    p.add_argument("--stock", help="Override stock_symbols.kicad_sym path")
    p.add_argument("--overrides", help="Override overrides.kicad_sym path")
    p.add_argument("--family-name", help="Override font family name (default: 'KiCad Symbols')")
    p.add_argument(
        "--pure-stock",
        action="store_true",
        help="Compile strictly from unmodified KiCad stock symbols (omits overrides.kicad_sym)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="kicad-symbols-ttf",
        description="Compile curated generic KiCad schematic symbols into a deterministic TrueType (.ttf) font.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_sync = sub.add_parser(
        "sync-stock", help="Extract catalog symbols from an installed KiCad symbols directory"
    )
    p_sync.add_argument("--catalog", help="Path to catalog.json")
    p_sync.add_argument(
        "--symbols-dir",
        default=str(_default_kicad_symbols_dir()),
        help="Directory containing KiCad stock *.kicad_sym libraries",
    )
    p_sync.add_argument("--out-stock", help="Destination path for stock_symbols.kicad_sym")
    p_sync.add_argument("--out-sources", help="Destination path for sources.json")
    p_sync.set_defaults(func=cmd_sync_stock)

    p_build = sub.add_parser("build", help="Compile TTF, specimen.html, and glyphs.json")
    _add_common_compile_args(p_build)
    p_build.add_argument(
        "--output-dir", help="Output directory (default: ./output)"
    )
    p_build.set_defaults(func=cmd_build)

    p_check = sub.add_parser(
        "check", help="Verify deterministic TTF compilation and outline integrity"
    )
    _add_common_compile_args(p_check)
    p_check.set_defaults(func=cmd_check)

    p_inst = sub.add_parser(
        "install",
        help="Build deliverables and install+verify TTF in the OS user font store (or export via --fonts-dir)",
    )
    _add_common_compile_args(p_inst)
    p_inst.add_argument("--output-dir", help="Output directory for deliverables")
    p_inst.add_argument(
        "--fonts-dir",
        help="Export TTF to an explicit directory without running OS font-cache registration",
    )
    p_inst.set_defaults(func=cmd_install)

    p_sref = sub.add_parser(
        "sync-skill-ref",
        help="Regenerate skills/kicad-symbols/references/glyph-catalog.md from catalog.json",
    )
    p_sref.add_argument("--catalog", help="Path to catalog.json")
    p_sref.add_argument("--out", help="Destination Markdown path")
    p_sref.set_defaults(func=cmd_sync_skill_ref)

    p_iskill = sub.add_parser(
        "install-skill",
        help="Symlink skills/kicad-symbols into global agent skill directories (~/.claude, ~/.agents, ~/.codex, ~/.hermes)",
    )
    p_iskill.add_argument("--skill-dir", help="Path to skills/kicad-symbols directory")
    p_iskill.add_argument(
        "--target-dir",
        action="append",
        help="Explicit target parent directory (repeatable; defaults to discovered global agent skill dirs)",
    )
    p_iskill.set_defaults(func=cmd_install_skill)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
