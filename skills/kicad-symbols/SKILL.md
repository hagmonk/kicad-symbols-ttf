---
name: kicad-symbols
description: >-
  Use the locally installed `KiCad Symbols` TrueType font (`KiCadSymbols.ttf`)
  to render 141 crisp generic electrical and electronic schematic symbols
  (MOSFETs, BJTs, diodes, passives, grounds, sources, switches, relays, op-amps,
  logic gates, generic ICs, sensors, RF/audio/test symbols) as text in web UIs,
  SwiftUI/AppKit apps, SVGs, diagrams, slides, labels, or docs, or to add/rebuild
  glyphs via `kicad-symbols-ttf`.
---

# `KiCad Symbols` Schematic Font

**`KiCad Symbols`** (`KiCadSymbols-Regular`, `2048` UPM) is installed locally in the user font store (`~/Library/Fonts/KiCadSymbols.ttf` on macOS; `~/.local/share/fonts/KiCadSymbols.ttf` on Linux) and maintained in `/Users/lburton/src/github.com/hagmonk/kicad-symbols-ttf`.

## When to use

- **Prefer `KiCad Symbols`** over hand-drawn ad-hoc SVGs or raster icons whenever a UI control, inspector, legend, block diagram, table cell, label, slide, or document needs standalone schematic component symbols that scale crisply and inherit foreground text color.
- **Bundle `@font-face`** (`KiCadSymbols.ttf`) when shipping a self-contained web UI or portable app to machines that may not have the user font installed; `local("KiCad Symbols")` alone works for local documents, native macOS apps, and local previews.
- **Do not force a font** where a full multi-node wired circuit schematic with net labels and pin numbers is required — use KiCad / SVG schematic tooling for wired netlists.

## Addressing glyphs

Every symbol supports three addressing mechanisms:

1. **Case-insensitive word-bounded OpenType `liga` keywords** (`nmos`, `MOSFET`, `resistor`, `cap_pol`, `diode_zener`, `gnd`, `dgnd`, `opamp`, `ic`, `ic_qfp`, `ic_dip`, …).
   - Substitutions fire only at word boundaries (`[A-Za-z0-9_-]`), so substrings inside ordinary words (`open`, `logic`) never accidentally ligate.
   - **CSS / HTML**:
     ```css
     .sym {
       font-family: "KiCad Symbols";
       font-variant-ligatures: common-ligatures;
     }
     ```
   - **SwiftUI / CoreText** (`liga` is on by default):
     ```swift
     Text("nmos").font(.custom("KiCad Symbols", size: 24))
     ```
2. **Single-character BMP Private Use Area (PUA) codepoints (`U+E000`–`U+E0AB`)**: use `\u{E030}` / `&#xE030;` when OpenType ligatures are unavailable (canvas/label/raster pipelines, single-character icon props, or adjacent glyphs without separator spaces).
3. **Standard Unicode technical codepoints**: `⏚` (`U+23DA` Earth Ground), `⏛` (`U+23DB` Fuse), `⎓` (`U+2393` Direct Current), `⏦` (`U+23E6` Alternating Current), plus printable ASCII and `Ω`, `µ`, `±`, `°`.

## Symbol conventions

- **US/IEEE vs IEC**: US/IEEE forms are primary (`resistor`, `potentiometer`, `capacitor_polarized`, `varistor`); IEC alternatives use `*_iec` (`resistor_iec`, `potentiometer_iec`, `capacitor_polarized_iec`, `varistor_iec`) or `diode_open`.
- **Circled vs bare transistors**: All 12 discrete transistors (`nmos`, `pmos`, `nmos_depletion`, `pmos_depletion`, `npn`, `pnp`, `npn_darlington`, `pnp_darlington`, `phototransistor`, `njfet`, `pjfet`, `igbt`) include KiCad's discrete package circle (`U+E030`–`U+E03B`). Append `_bare` (`nmos_bare`, `npn_bare`, `igbt_bare`, `U+E0A0`–`U+E0AB`) for uncircled forms.
- **Generic ICs**: `ic` (`U+E07A`, chip with 45°-routed PCB traces and via pads; aliases `chip`, `mcu`, `asic`, `soc`), `ic_qfp` (`U+E07B`, 16-lead QFP/QFN), and `ic_dip` (`U+E07C`, 8-pin notched DIP).
- **Grounds**: `gnd` = 3-line Earth (`U+E051` / `U+23DA`), `gnd_signal` / `agnd` = triangle signal `GND` (`U+E052`), `gnd_digital` / `dgnd` = `GNDD` (`U+E053`), `gnd_power` / `pgnd` = `GNDPWR` (`U+E054`).

## Full catalog & rebuilding

- Read [references/glyph-catalog.md](references/glyph-catalog.md) to look up exact PUA codepoints and ligature keywords for all 141 symbols.
- To add/modify symbols or rebuild `KiCadSymbols.ttf` and `output/specimen.html` in `/Users/lburton/src/github.com/hagmonk/kicad-symbols-ttf`:
  ```bash
  uv run kicad-symbols-ttf sync-stock
  uv run kicad-symbols-ttf sync-skill-ref
  uv run kicad-symbols-ttf install
  ```
