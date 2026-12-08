"""Generate self-contained offline HTML specimen, glyphs.json metadata, and build receipt."""

from __future__ import annotations

import base64
import html
import json
from collections import defaultdict
from pathlib import Path

from .catalog import Catalog
from .compiler import BuildResult


def build_glyphs_metadata(catalog: Catalog, result: BuildResult) -> dict[str, object]:
    """Build machine-readable glyph catalog metadata (`glyphs.json`)."""
    entries = []
    for info in result.glyphs:
        s = info.spec
        entries.append(
            {
                "id": s.id,
                "title": s.title,
                "category": s.category,
                "glyph_name": info.glyph_name,
                "codepoint": s.codepoint_hex,
                "char": chr(s.codepoint),
                "unicode_aliases": [f"U+{u:04X}" for u in s.unicode_aliases],
                "ligatures": list(s.ligatures),
                "source_library": s.library,
                "source_symbol": s.symbol,
                "advance_width": info.advance_width,
                "bounds": list(info.bounds),
                "contours": info.contour_count,
            }
        )
    return {
        "schema_version": 1,
        "font_family": catalog.font_family,
        "font_style": catalog.font_style,
        "version": catalog.version,
        "ttf_sha256": result.ttf_sha256,
        "symbol_count": len(entries),
        "total_glyph_count": result.total_glyph_count,
        "total_ligature_rules": result.total_ligature_rules,
        "symbols": entries,
    }


def render_specimen_html(catalog: Catalog, result: BuildResult) -> str:
    """Render a zero-external-dependency HTML specimen sheet with live ligature tester."""
    b64_ttf = base64.b64encode(result.ttf_bytes).decode("ascii")
    by_cat: dict[str, list] = defaultdict(list)
    for info in result.glyphs:
        by_cat[info.spec.category].append(info)

    sections_html: list[str] = []
    for cat, items in by_cat.items():
        cards: list[str] = []
        for info in items:
            s = info.spec
            primary_lig = s.ligatures[0]
            other_ligs = ", ".join(s.ligatures[1:])
            uni_badges = " ".join(
                f'<span class="badge uni">U+{u:04X}</span>' for u in s.unicode_aliases
            )
            search_blob = " ".join(
                [s.id, s.title, s.category, s.codepoint_hex, s.symbol, *s.ligatures]
            ).lower()
            aria_lbl = f"Copy {s.title} ({s.codepoint_hex}, ligature {primary_lig})"
            cards.append(
                f'<button type="button" class="card"'
                f' data-id="{html.escape(s.id, quote=True)}"'
                f' data-title="{html.escape(s.title, quote=True)}"'
                f' data-code="{html.escape(s.codepoint_hex, quote=True)}"'
                f' data-search="{html.escape(search_blob, quote=True)}"'
                f' data-char="{html.escape(chr(s.codepoint), quote=True)}"'
                f' data-lig="{html.escape(primary_lig, quote=True)}"'
                f' aria-label="{html.escape(aria_lbl, quote=True)}">'
                f'<span class="glyph" aria-hidden="true">{html.escape(chr(s.codepoint))}</span>'
                f'<span class="meta">'
                f'<span class="title">{html.escape(s.title)}</span>'
                f'<span class="codes"><span class="badge pua">{html.escape(s.codepoint_hex)}</span> {uni_badges}</span>'
                f'<span class="lig-primary"><code>{html.escape(primary_lig)}</code>'
                + (
                    f' <span class="lig-alt">{html.escape(other_ligs)}</span>'
                    if other_ligs
                    else ""
                )
                + "</span>"
                f'<span class="src">{html.escape(s.library.removesuffix(".kicad_sym"))}:{html.escape(s.symbol)}</span>'
                f"</span></button>"
            )
        sections_html.append(
            f'<section class="category-group" data-category="{html.escape(cat, quote=True)}" data-total="{len(items)}">'
            f'<h2>{html.escape(cat)} <span class="count">({len(items)})</span></h2>'
            f'<div class="grid">{"".join(cards)}</div>'
            f"</section>"
        )

    ps_stem = "".join(ch for ch in catalog.font_family if ch.isalnum()) or "KiCadSymbols"
    ttf_filename = html.escape(f"{ps_stem}.ttf", quote=True)
    fam = html.escape(catalog.font_family)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{fam} — Electrical Symbol Font Specimen</title>
<style>
@font-face {{
  font-family: "{fam}";
  src: url("data:font/ttf;base64,{b64_ttf}") format("truetype");
  font-weight: normal;
  font-style: normal;
}}
:root {{
  color-scheme: light dark;
  --bg: #f6f7f9;
  --panel: #ffffff;
  --ink: #151921;
  --muted: #5a6372;
  --border: #d8dde6;
  --accent: #1d5bd6;
  --badge-bg: #eef2f8;
}}
@media (prefers-color-scheme: dark) {{
  :root {{
    --bg: #11141a;
    --panel: #191e27;
    --ink: #ecf0f6;
    --muted: #97a2b5;
    --border: #2a3242;
    --accent: #6ea2ff;
    --badge-bg: #232b3a;
  }}
}}
* {{ box-sizing: border-box; }}
[hidden] {{ display: none !important; }}
body {{
  margin: 0;
  padding: 2rem clamp(1rem, 3vw, 3rem);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  background: var(--bg);
  color: var(--ink);
  line-height: 1.45;
}}
header {{
  max-width: 1280px;
  margin: 0 auto 1.5rem;
}}
h1 {{ margin: 0 0 0.35rem; font-size: 1.75rem; letter-spacing: -0.02em; }}
.sub {{ color: var(--muted); font-size: 0.95rem; margin: 0; }}
.header-actions {{
  display: flex;
  flex-wrap: wrap;
  gap: 0.6rem;
  margin-top: 0.85rem;
}}
.dl-btn {{
  display: inline-flex;
  align-items: center;
  padding: 0.42rem 0.85rem;
  border-radius: 7px;
  font-size: 0.84rem;
  font-weight: 600;
  text-decoration: none;
  background: var(--accent);
  color: #ffffff;
  border: 1px solid transparent;
}}
@media (prefers-color-scheme: dark) {{
  .dl-btn {{ color: #0c111b; }}
}}
.dl-btn.secondary {{
  background: var(--panel);
  color: var(--ink);
  border-color: var(--border);
}}
.dl-btn:hover {{ filter: brightness(1.06); border-color: var(--accent); }}
.dl-btn:focus-visible {{
  outline: 2px solid var(--accent);
  outline-offset: 2px;
}}
.toolbar {{
  max-width: 1280px;
  margin: 0 auto 1.75rem;
  display: grid;
  grid-template-columns: minmax(220px, 1fr) minmax(280px, 1.4fr);
  gap: 1rem;
}}
@media (max-width: 780px) {{
  .toolbar {{ grid-template-columns: 1fr; }}
}}
.box {{
  background: var(--panel);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 0.9rem 1rem;
}}
.box label {{
  display: block;
  font-size: 0.78rem;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--muted);
  margin-bottom: 0.4rem;
}}
input[type="search"], input[type="text"] {{
  width: 100%;
  padding: 0.55rem 0.7rem;
  border: 1px solid var(--border);
  border-radius: 6px;
  background: var(--bg);
  color: var(--ink);
  font-size: 0.95rem;
}}
.playground-render {{
  margin-top: 0.65rem;
  min-height: 3.2rem;
  font-family: "{fam}";
  font-feature-settings: "liga" 1;
  font-variant-ligatures: common-ligatures;
  font-size: 2.35rem;
  letter-spacing: 0.04em;
  word-break: break-word;
}}
main {{ max-width: 1280px; margin: 0 auto; }}
h2 {{
  font-size: 1.08rem;
  margin: 1.75rem 0 0.75rem;
  padding-bottom: 0.35rem;
  border-bottom: 1px solid var(--border);
}}
h2 .count {{ color: var(--muted); font-weight: 400; font-size: 0.92rem; }}
.grid {{
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(165px, 1fr));
  gap: 0.75rem;
}}
.card {{
  appearance: none;
  font: inherit;
  color: inherit;
  width: 100%;
  background: var(--panel);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 0.85rem;
  display: flex;
  flex-direction: column;
  align-items: center;
  text-align: center;
  cursor: pointer;
  transition: border-color 120ms ease, box-shadow 120ms ease;
}}
.card:hover {{ border-color: var(--accent); }}
.card:focus-visible {{
  outline: 2px solid var(--accent);
  outline-offset: 2px;
  border-color: var(--accent);
}}
.meta {{
  display: flex;
  flex-direction: column;
  align-items: center;
  width: 100%;
}}
.glyph {{
  font-family: "{fam}";
  font-size: 3.25rem;
  line-height: 1.15;
  height: 3.9rem;
  display: flex;
  align-items: center;
  justify-content: center;
  margin-bottom: 0.45rem;
}}
.title {{ font-weight: 600; font-size: 0.88rem; margin-bottom: 0.28rem; }}
.codes {{ margin-bottom: 0.3rem; }}
.badge {{
  display: inline-block;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.72rem;
  padding: 0.1rem 0.38rem;
  border-radius: 4px;
  background: var(--badge-bg);
  color: var(--muted);
}}
.badge.uni {{ color: var(--accent); }}
.lig-primary {{ font-size: 0.8rem; margin-bottom: 0.2rem; }}
.lig-primary code {{
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  color: var(--accent);
  font-weight: 600;
}}
.lig-alt {{ color: var(--muted); font-size: 0.74rem; }}
.src {{
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 0.68rem;
  color: var(--muted);
}}
.empty-state {{
  background: var(--panel);
  border: 1px dashed var(--border);
  border-radius: 10px;
  padding: 2rem 1rem;
  text-align: center;
  color: var(--muted);
}}
.copy-fallback {{
  max-width: 1280px;
  margin: 0 auto 1.25rem;
  background: var(--panel);
  border: 1px solid var(--accent);
  border-radius: 10px;
  padding: 0.75rem 1rem;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 0.75rem;
}}
.copy-fallback label {{
  font-size: 0.85rem;
  font-weight: 600;
}}
.copy-fallback input {{
  width: 7rem;
  text-align: center;
  font-family: "{fam}";
  font-size: 1.6rem;
  padding: 0.2rem 0.5rem;
}}
.toast {{
  position: fixed;
  z-index: 20;
  bottom: 1.25rem;
  right: 1.25rem;
  max-width: calc(100vw - 2.5rem);
  background: var(--ink);
  color: var(--bg);
  padding: 0.55rem 0.9rem;
  border-radius: 6px;
  font-size: 0.85rem;
  opacity: 0;
  pointer-events: none;
  transition: opacity 120ms ease;
}}
.toast.visible {{ opacity: 1; }}
</style>
</head>
<body>
<header>
  <h1>{fam}</h1>
  <p class="sub">{len(result.glyphs)} curated generic KiCad schematic symbols &middot; OpenType word ligatures + Private Use Area + Unicode technical codepoints &middot; select or press Enter on any card to copy glyph</p>
  <div class="header-actions">
    <a class="dl-btn" href="{ttf_filename}" download="{ttf_filename}">Download {ttf_filename}</a>
    <a class="dl-btn secondary" href="glyphs.json" download="glyphs.json">glyphs.json</a>
  </div>
</header>
<div class="toolbar">
  <div class="box">
    <label for="filter">Filter symbols</label>
    <input id="filter" type="search" placeholder="Search e.g. mosfet, zener, gnd, opamp…">
  </div>
  <div class="box">
    <label for="tester">Live OpenType Ligature Tester</label>
    <input id="tester" type="text" value="nmos pmos npn resistor cap_pol inductor diode zener led fuse gnd opamp ic">
    <div id="preview" class="playground-render">nmos pmos npn resistor cap_pol inductor diode zener led fuse gnd opamp ic</div>
  </div>
</div>
<div id="copy-fallback" class="copy-fallback" hidden>
  <label id="copy-fallback-label" for="copy-fallback-input">Clipboard access blocked — press &#8984;C / Ctrl+C to copy selected glyph:</label>
  <input id="copy-fallback-input" type="text" readonly value="">
</div>
<main>
{"".join(sections_html)}
<p id="empty-state" class="empty-state" hidden>No matching symbols found.</p>
</main>
<div id="toast" class="toast" role="status" aria-live="polite"></div>
<script>
(() => {{
  const filterInput = document.getElementById("filter");
  const testerInput = document.getElementById("tester");
  const preview = document.getElementById("preview");
  const toast = document.getElementById("toast");
  const fallbackBox = document.getElementById("copy-fallback");
  const fallbackLabel = document.getElementById("copy-fallback-label");
  const fallbackInput = document.getElementById("copy-fallback-input");
  const emptyState = document.getElementById("empty-state");
  const groups = Array.from(document.querySelectorAll(".category-group"));
  let toastTimer = null;

  testerInput.addEventListener("input", () => {{
    preview.textContent = testerInput.value;
  }});

  filterInput.addEventListener("input", () => {{
    const q = filterInput.value.trim().toLowerCase();
    let totalShown = 0;
    for (const group of groups) {{
      let shown = 0;
      const total = group.dataset.total || "0";
      for (const card of group.querySelectorAll(".card")) {{
        const hay = card.dataset.search || "";
        const match = !q || hay.includes(q);
        card.hidden = !match;
        if (match) shown += 1;
      }}
      totalShown += shown;
      group.hidden = shown === 0;
      const countEl = group.querySelector(".count");
      if (countEl) {{
        countEl.textContent = q ? "(" + shown + " of " + total + ")" : "(" + total + ")";
      }}
    }}
    if (emptyState) {{
      emptyState.hidden = totalShown > 0;
    }}
  }});

  function execCopySync(text) {{
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    area.style.pointerEvents = "none";
    document.body.appendChild(area);
    area.focus();
    area.select();
    let copied = false;
    try {{
      copied = Boolean(document.execCommand("copy"));
    }} catch (_) {{
      copied = false;
    }}
    document.body.removeChild(area);
    return copied;
  }}

  async function copyGlyphText(text) {{
    if (!window.isSecureContext && execCopySync(text)) {{
      return true;
    }}
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {{
      try {{
        await navigator.clipboard.writeText(text);
        return true;
      }} catch (_) {{
        // Fall through to synchronous execCommand("copy") fallback.
      }}
    }}
    return execCopySync(text);
  }}

  for (const card of document.querySelectorAll(".card")) {{
    card.addEventListener("click", async () => {{
      const ch = card.dataset.char || "";
      const title = card.dataset.title || "";
      const lig = card.dataset.lig || "";
      const code = card.dataset.code || "";
      if (!ch) return;
      const ok = await copyGlyphText(ch);
      if (ok) {{
        if (fallbackBox) fallbackBox.hidden = true;
        document.body.dataset.lastCopied = ch;
        document.body.dataset.lastCopiedCode = code;
        card.focus();
        toast.textContent = "Copied " + title + " (" + code + ", ligature: " + lig + ")";
      }} else {{
        delete document.body.dataset.lastCopied;
        delete document.body.dataset.lastCopiedCode;
        if (fallbackBox && fallbackInput && fallbackLabel) {{
          fallbackLabel.textContent =
            "Clipboard blocked for " + title + " (" + code + ", ligature: " + lig + ") — press \u2318C / Ctrl+C:";
          fallbackInput.value = ch;
          fallbackBox.hidden = false;
          fallbackInput.focus();
          fallbackInput.select();
        }}
        toast.textContent =
          "Clipboard blocked — press \u2318C / Ctrl+C in the selection box for " + title + " (" + code + ")";
      }}
      toast.classList.add("visible");
      clearTimeout(toastTimer);
      toastTimer = setTimeout(() => toast.classList.remove("visible"), 2400);
    }});
  }}
}})();
</script>
</body>
</html>
"""


def write_deliverables(out_dir: Path, catalog: Catalog, result: BuildResult, *, sources_sha256: str) -> dict[str, Path]:
    """Write TTF, glyphs.json, specimen.html, and receipt.json into *out_dir*."""
    out_dir.mkdir(parents=True, exist_ok=True)
    ps_stem = catalog.font_family.replace(" ", "")
    ttf_path = out_dir / f"{ps_stem}.ttf"
    glyphs_path = out_dir / "glyphs.json"
    specimen_path = out_dir / "specimen.html"
    receipt_path = out_dir / "receipt.json"

    ttf_tmp = ttf_path.with_suffix(".ttf.tmp")
    ttf_tmp.write_bytes(result.ttf_bytes)
    ttf_tmp.replace(ttf_path)

    glyphs_meta = build_glyphs_metadata(catalog, result)
    glyphs_bytes = (json.dumps(glyphs_meta, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    glyphs_path.write_bytes(glyphs_bytes)

    specimen_html = render_specimen_html(catalog, result).encode("utf-8")
    specimen_path.write_bytes(specimen_html)

    receipt = {
        "schema_version": 1,
        "font_file": ttf_path.name,
        "ttf_sha256": result.ttf_sha256,
        "ttf_size_bytes": len(result.ttf_bytes),
        "stock_extract_sha256": sources_sha256,
        "symbol_count": len(result.glyphs),
        "total_glyph_count": result.total_glyph_count,
        "total_ligature_rules": result.total_ligature_rules,
    }
    receipt_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return {
        "ttf": ttf_path,
        "glyphs": glyphs_path,
        "specimen": specimen_path,
        "receipt": receipt_path,
    }
