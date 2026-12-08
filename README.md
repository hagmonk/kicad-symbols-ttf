# `kicad-symbols-ttf`

Deterministic TrueType (`.ttf`) compiler that turns KiCad's stock `.kicad_sym` libraries into **`KiCad Symbols`** (`KiCadSymbols.ttf`) — a crisp, high-zoom typographic font of **141 curated generic electrical schematic symbols** for UIs, documentation, slides, diagrams, native apps, and labels.

Instead of dumping thousands of part-specific manufacturer footprints into a font, `kicad-symbols-ttf` compiles one canonical schematic glyph per electrical concept (US/IEEE primary + IEC variants where conventions differ, circled discrete transistors + `*_bare` uncircled variants, and generic IC packages).

## Live Interactive Specimen & Font Download

- **[Browse Interactive Specimen & Live OpenType Ligature Playground](https://hagmonk.github.io/kicad-symbols-ttf/)** — search all 141 schematic symbols, test live word-ligature typing in the browser, and click any card to copy its glyph.
- **[Download `KiCadSymbols.ttf`](https://hagmonk.github.io/kicad-symbols-ttf/KiCadSymbols.ttf)** · **[`glyphs.json` metadata](https://hagmonk.github.io/kicad-symbols-ttf/glyphs.json)**

## Highlights

- **141 curated schematic glyphs** across 7 categories:
  - **Passives** (`resistor`, `resistor_iec`, `potentiometer`, `capacitor`, `capacitor_polarized`, `inductor`, `transformer`, `ferrite_bead`, `crystal`, …)
  - **Diodes & Optoelectronics** (`diode`, `diode_open`, `diode_schottky`, `diode_zener`, `tvs_bidir`, `led`, `led_dual`, `photodiode`, `laser_diode`, `bridge_rectifier`, `optocoupler`, …)
  - **Transistors & Thyristors** (`nmos`, `pmos`, `npn`, `pnp`, `njfet`, `pjfet`, `igbt` in circled discrete style + 12 uncircled `*_bare` variants, `scr`, `triac`, `diac`)
  - **Protection & Sensors** (`fuse`, `ptc_fuse`, `circuit_breaker`, `varistor`, `spark_gap`, `thermistor_ntc`, `thermistor_ptc`, `thermocouple`, `hall_sensor`, …)
  - **Sources & Grounds** (`vdc`, `vac`, `idc`, `battery`, `battery_cell`, `solar_cell`, `gnd`, `gnd_signal`, `gnd_digital`, `gnd_power`, `gnd_chassis`, `earth_protective`, `vcc`, …)
  - **Switches, Relays & Connectors** (`switch_spst`, `switch_spdt`, `switch_dpdt`, `pushbutton_no`, `rotary_encoder`, `relay_spst`, `relay_spdt`, `connector_2pin`, `coax_jack`, `barrel_jack`, `test_point`, …)
  - **Analog, Logic & ICs** (`opamp`, `comparator`, `gate_inverter`, `gate_and`, `gate_nand`, `gate_or`, `gate_nor`, `gate_xor`, `gate_xnor`, `ic`, `ic_qfp`, `ic_dip`)
  - **Transducers, RF, Motors & Safety** (`speaker`, `buzzer`, `microphone`, `antenna`, `antenna_dipole`, `motor_dc`, `motor_stepper`, `fan`, `lamp`, `ammeter`, `voltmeter`, `oscilloscope`, `esd`, `radiation`)
- **Three addressing modes in one `.ttf`**:
  1. **Case-insensitive word-bounded OpenType `liga` ligatures**: typing `mosfet`, `MOSFET`, or `Mosfet` renders the N-Channel MOSFET glyph, while partial substrings inside regular prose (`open`, `logic`, `androgyny`) never accidentally ligate.
  2. **Stable BMP Private Use Area (PUA) codepoints**: `U+E000`–`U+E0AB` (single character, works everywhere even when ligatures are disabled).
  3. **Standard Unicode technical codepoints**: `⏚` (`U+23DA` Earth Ground), `⏛` (`U+23DB` Fuse), `⎓` (`U+2393` Direct Current), `⏦` (`U+23E6` Alternating Current), plus full printable ASCII and `Ω`, `µ`, `±`, `°`.
- **Crisp high-zoom vector geometry**:
  - `1.5 µm` vertex snapping, colinear segment merging, mitered V-arrowhead extraction with shaft retraction, and planar degree-2/3 corner welding.
  - Density-proportional stroke buckets (`fine` / `wire` / `heavy`) stroked with `MITER_JOIN` and `BUTT_CAP` and combined via true boolean `PathOp.UNION` (zero rounded-cap blobs or XOR winding bites).
  - Analytical ray–circle pin-stub trimming for circled discrete transistors.
- **100% reproducible & symbol-ID-agnostic compiler**:
  - `geometry.py` contains zero hardcoded symbol-ID branches — every geometric rule is general across arbitrary `.kicad_sym` files.
  - Optional schematic cleanups for a handful of cluttered stock KiCad primitives and the 3 generic IC package icons live in a standard KiCad symbol library (`src/kicad_symbols_ttf/data/overrides.kicad_sym`). Pass `--pure-stock` to compile strictly from unmodified KiCad stock symbols.

## Quickstart

Requires Python 3.12+ and [`uv`](https://docs.astral.sh/uv/).

```bash
# Build deliverables (output/KiCadSymbols.ttf, output/specimen.html, output/glyphs.json)
# and install + register KiCadSymbols.ttf in your OS user font store
# (~/Library/Fonts on macOS via CoreText; ~/.local/share/fonts on Linux via Fontconfig):
uv run kicad-symbols-ttf install

# Build without installing to system fonts:
uv run kicad-symbols-ttf build

# Build under a custom font family name:
uv run kicad-symbols-ttf build --family-name "Custom Schematic"

# Build strictly from unmodified KiCad stock libraries (omitting overrides.kicad_sym):
uv run kicad-symbols-ttf build --pure-stock

# Verify byte-for-byte determinism and contour integrity:
uv run kicad-symbols-ttf check
uv run kicad-symbols-ttf check --pure-stock
```

Open `output/specimen.html` directly in any browser (self-contained single file with embedded base64 `@font-face`, live ligature playground, search filter, and click-to-copy).

## Refreshing from a Local KiCad Installation

The repository bundles a flattened extract (`stock_symbols.kicad_sym` + `sources.json` SHA-256 manifest) of only the referenced KiCad stock symbols so builds work out of the box without KiCad installed. To re-extract against an installed KiCad `symbols/` directory:

```bash
# Uses /Applications/KiCad/KiCad.app/Contents/SharedSupport/symbols on macOS
# or /usr/share/kicad/symbols on Linux by default:
uv run kicad-symbols-ttf sync-stock --symbols-dir /Applications/KiCad/KiCad.app/Contents/SharedSupport/symbols
```

## Using `KiCad Symbols` in Apps & Web UIs

### HTML / CSS

```css
.schematic-sym {
  font-family: "KiCad Symbols";
  font-variant-ligatures: common-ligatures;
  font-feature-settings: "liga" 1;
}
```

```html
<!-- By case-insensitive word ligature -->
<span class="schematic-sym">nmos resistor cap_pol diode_zener gnd opamp ic</span>

<!-- Or by stable single-character PUA codepoint -->
<span class="schematic-sym">&#xE030; &#xE000; &#xE009; &#xE023; &#xE051; &#xE070; &#xE07A;</span>
```

### SwiftUI / AppKit

```swift
// Ligatures are enabled by default in CoreText / SwiftUI Text:
Text("nmos pmos resistor gnd ic_qfp")
    .font(.custom("KiCad Symbols", size: 28))

// Or via explicit Unicode scalar (works regardless of ligature settings):
Text("\u{E030}")
    .font(.custom("KiCad Symbols", size: 28))
```

## Global Agent Skill (`skills/kicad-symbols`)

This repository includes an Agent Skill (`skills/kicad-symbols/SKILL.md` + `skills/kicad-symbols/references/glyph-catalog.md`) that alerts AI coding/design agents (Claude Code, Antigravity, Codex, Hermes) that `KiCad Symbols` is installed locally and documents every codepoint and ligature keyword.

```bash
# Symlink skills/kicad-symbols into ~/.claude/skills, ~/.agents/skills,
# ~/.codex/skills, and ~/.hermes/skills/hardware (where present):
uv run kicad-symbols-ttf install-skill

# Regenerate references/glyph-catalog.md after editing catalog.json:
uv run kicad-symbols-ttf sync-skill-ref
```

## Development & Tests

```bash
uv run ruff check src tests
uv run pytest -v
```

## License

- **Compiler, CLI, specimen generator, tests, and Agent Skill**: [MIT License](LICENSE).
- **Extracted `.kicad_sym` definitions and compiled `.ttf` font**: [Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA 4.0) with the KiCad Libraries Exception](LICENSE-kicad-symbols.md) — embedding or using the font in documents, designs, web pages, and apps does not place the surrounding work under CC BY-SA.
