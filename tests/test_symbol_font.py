"""Tests for kicad-symbols-ttf: S-expr, general compiler, overrides/pure-stock, skill, CoreText, and Web UI."""

from __future__ import annotations

import ast
import base64
import hashlib
import io
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

import pytest
from fontTools.pens.areaPen import AreaPen
from fontTools.ttLib import TTFont

from kicad_symbols_ttf.catalog import CatalogError, load_catalog
from kicad_symbols_ttf.cli import (
    DEFAULT_MACOS_SYMBOLS_DIR,
    bundled_data_dir,
    extract_stock_subset,
    install_global_skill_symlinks,
    install_or_export_font,
    render_skill_glyph_catalog_markdown,
    resolve_user_fonts_dir,
)
from kicad_symbols_ttf.compiler import compile_symbol_font
from kicad_symbols_ttf.geometry import ASCENDER, DESCENDER, SYMBOL_ADVANCE
from kicad_symbols_ttf.sexpr import SExprError, extract_library_symbols, resolve_symbol
from kicad_symbols_ttf.specimen import render_specimen_html

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = bundled_data_dir()
CATALOG_PATH = DATA_DIR / "catalog.json"
STOCK_PATH = DATA_DIR / "stock_symbols.kicad_sym"
OVERRIDES_PATH = DATA_DIR / "overrides.kicad_sym"
SOURCES_PATH = DATA_DIR / "sources.json"
REF_SHAPES_PATH = DATA_DIR / "reference_shapes.json"
SKILL_DIR = PROJECT_ROOT / "skills" / "kicad-symbols"


def _find_chrome_binary() -> str | None:
    candidates = [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        shutil.which("google-chrome"),
        shutil.which("chromium"),
        shutil.which("chromium-browser"),
    ]
    for c in candidates:
        if c and Path(c).is_file():
            return str(c)
    return None


def _stop_browser_process(proc: subprocess.Popen[bytes] | subprocess.Popen[str]) -> None:
    """Terminate a child browser process promptly, escalating to SIGKILL on timeout."""
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=3.0)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=3.0)


def _read_bounded_log(log_path: Path, max_bytes: int = 4096) -> str:
    if not log_path.is_file():
        return ""
    with log_path.open("rb") as fh:
        return fh.read(max_bytes).decode("utf-8", errors="replace").strip()


def _launch_headless_chrome_page(
    cmd: list[str],
    *,
    user_data_dir: Path,
    stderr_log: Path,
    startup_timeout_s: float = 10.0,
) -> tuple[subprocess.Popen[bytes], str]:
    """Start headless Chrome with file-backed stderr and bounded startup failure cleanup."""
    env = os.environ.copy()
    if sys.platform.startswith("linux"):
        env["DBUS_SESSION_BUS_ADDRESS"] = "/dev/null"
    with stderr_log.open("wb") as err_fh:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=err_fh,
            env=env,
        )

    deadline = time.monotonic() + startup_timeout_s
    port_file = user_data_dir / "DevToolsActivePort"
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            diag = _read_bounded_log(stderr_log)
            raise RuntimeError(
                f"Browser exited prematurely (code {proc.returncode}) before DevToolsActivePort: {diag}"
            )
        if port_file.is_file():
            lines = port_file.read_text(encoding="utf-8").splitlines()
            if lines and lines[0].strip().isdigit():
                port = int(lines[0].strip())
                break
        time.sleep(0.03)
    else:
        _stop_browser_process(proc)
        diag = _read_bounded_log(stderr_log)
        raise TimeoutError(
            f"Browser did not write DevToolsActivePort within {startup_timeout_s:.2f}s; stderr={diag!r}"
        )

    page_ws: str | None = None
    while time.monotonic() < deadline:
        try:
            raw = urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=1.0).read()
            targets = json.loads(raw)
            for t in targets:
                if t.get("type") == "page" and t.get("url", "").startswith("file://"):
                    page_ws = str(t["webSocketDebuggerUrl"])
                    break
            if page_ws:
                return proc, page_ws
        except OSError:
            pass
        time.sleep(0.04)

    _stop_browser_process(proc)
    diag = _read_bounded_log(stderr_log)
    raise TimeoutError(
        f"Browser did not expose file:// target within {startup_timeout_s:.2f}s; stderr={diag!r}"
    )


class _MinimalCDPClient:
    """Minimal stdlib RFC 6455 client for loopback headless Chrome DevTools Protocol."""

    def __init__(self, ws_url: str) -> None:
        parsed = urllib.parse.urlparse(ws_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 80
        path = parsed.path or "/"
        self._sock = socket.create_connection((host, port), timeout=10.0)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self._sock.sendall(req.encode("ascii"))
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self._sock.recv(4096)
            if not chunk:
                raise RuntimeError("CDP WebSocket handshake closed prematurely")
            buf += chunk
        header, self._rx = buf.split(b"\r\n\r\n", 1)
        if b"101" not in header.splitlines()[0]:
            raise RuntimeError(f"CDP WebSocket upgrade failed: {header!r}")
        self._next_id = 1

    def close(self) -> None:
        self._sock.close()

    def _read_exact(self, n: int) -> bytes:
        while len(self._rx) < n:
            chunk = self._sock.recv(65536)
            if not chunk:
                raise RuntimeError("CDP WebSocket closed unexpectedly")
            self._rx += chunk
        out, self._rx = self._rx[:n], self._rx[n:]
        return out

    def _recv_frame(self) -> str:
        while True:
            b0, b1 = self._read_exact(2)
            opcode = b0 & 0x0F
            masked = (b1 & 0x80) != 0
            length = b1 & 0x7F
            if length == 126:
                (length,) = struct.unpack("!H", self._read_exact(2))
            elif length == 127:
                (length,) = struct.unpack("!Q", self._read_exact(8))
            mask_key = self._read_exact(4) if masked else b""
            payload = self._read_exact(length)
            if masked:
                payload = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
            if opcode == 0x8:
                raise RuntimeError("CDP WebSocket closed by peer")
            if opcode == 0x9:
                self._send_frame(payload, opcode=0xA)
                continue
            if opcode == 0x1:
                return payload.decode("utf-8")

    def _send_frame(self, payload: bytes, *, opcode: int = 0x1) -> None:
        mask = os.urandom(4)
        n = len(payload)
        header = bytearray([0x80 | opcode])
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", n))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", n))
        masked_payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self._sock.sendall(bytes(header) + mask + masked_payload)

    def call(self, method: str, params: dict | None = None) -> dict:
        msg_id = self._next_id
        self._next_id += 1
        req = {"id": msg_id, "method": method, "params": params or {}}
        self._send_frame(json.dumps(req).encode("utf-8"))
        while True:
            msg = json.loads(self._recv_frame())
            if msg.get("id") == msg_id:
                if "error" in msg:
                    raise RuntimeError(f"CDP {method} failed: {msg['error']}")
                return msg.get("result", {})

    def eval_js(self, expression: str, *, await_promise: bool = True):
        res = self.call(
            "Runtime.evaluate",
            {
                "expression": expression,
                "returnByValue": True,
                "awaitPromise": await_promise,
                "userGesture": False,
            },
        )
        if "exceptionDetails" in res:
            raise RuntimeError(f"JS exception: {res['exceptionDetails']}")
        return res.get("result", {}).get("value")


def _png_dimensions(png_bytes: bytes) -> tuple[int, int]:
    assert png_bytes[:8] == b"\x89PNG\r\n\x1a\n"
    assert png_bytes[12:16] == b"IHDR"
    w, h = struct.unpack("!II", png_bytes[16:24])
    return int(w), int(h)


@pytest.fixture(scope="module")
def compiled_bundle():
    catalog = load_catalog(CATALOG_PATH)
    stock_text = STOCK_PATH.read_text(encoding="utf-8")
    overrides_text = OVERRIDES_PATH.read_text(encoding="utf-8")
    result = compile_symbol_font(catalog, stock_text, overrides_text)
    return catalog, result


def _contour_boxes(g_obj) -> list[tuple[int, int, int, int]]:
    coords = list(g_obj.coordinates)
    ends = list(g_obj.endPtsOfContours)
    boxes: list[tuple[int, int, int, int]] = []
    start = 0
    for end in ends:
        pts = coords[start : end + 1]
        xs = [int(p[0]) for p in pts]
        ys = [int(p[1]) for p in pts]
        boxes.append((min(xs), min(ys), max(xs), max(ys)))
        start = end + 1
    return boxes


def test_geometry_pipeline_has_zero_symbol_id_branches() -> None:
    geom_src = (PROJECT_ROOT / "src" / "kicad_symbols_ttf" / "geometry.py").read_text(
        encoding="utf-8"
    )
    tree = ast.parse(geom_src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare):
            for sub in ast.walk(node):
                if (
                    isinstance(sub, ast.Attribute)
                    and sub.attr == "id"
                    and isinstance(sub.value, ast.Name)
                    and sub.value.id == "spec"
                ):
                    raise AssertionError(
                        f"geometry.py must remain symbol-ID-agnostic; found spec.id branch at line {node.lineno}"
                    )


def test_pure_stock_and_custom_family_name_builds() -> None:
    catalog = load_catalog(CATALOG_PATH)
    stock_text = STOCK_PATH.read_text(encoding="utf-8")

    pure_cat = catalog.pure_stock_only().with_family_name("Custom Stock Schematic")
    assert len(pure_cat.symbols) == 138
    assert all(s.override_symbol is None for s in pure_cat.symbols)

    res = compile_symbol_font(pure_cat, stock_text, overrides_sexpr_text=None)
    assert len(res.glyphs) == 138
    for g in res.glyphs:
        assert g.contour_count > 0, f"pure-stock {g.spec.id} produced zero contours"

    with TTFont(io.BytesIO(res.ttf_bytes)) as tt:
        fam = tt["name"].getDebugName(1)
        ps = tt["name"].getDebugName(6)
        assert fam == "Custom Stock Schematic"
        assert ps == "CustomStockSchematic-Regular"


def test_skill_frontmatter_reference_sync_and_symlink_installer(tmp_path: Path) -> None:
    skill_md = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    assert skill_md.startswith("---\n")
    end_idx = skill_md.index("\n---\n", 4)
    frontmatter = skill_md[4:end_idx]
    assert "name: kicad-symbols" in frontmatter
    assert "KiCad Symbols" in frontmatter
    assert "KiCadSymbols.ttf" in frontmatter
    assert len(frontmatter) < 1024
    assert "[references/glyph-catalog.md](references/glyph-catalog.md)" in skill_md

    catalog = load_catalog(CATALOG_PATH)
    ref_md_path = SKILL_DIR / "references" / "glyph-catalog.md"
    assert ref_md_path.is_file()
    assert ref_md_path.read_text(encoding="utf-8") == render_skill_glyph_catalog_markdown(catalog)

    fake_home = tmp_path / "home"
    (fake_home / ".claude" / "skills").mkdir(parents=True)
    (fake_home / ".agents" / "skills").mkdir(parents=True)
    (fake_home / ".codex" / "skills").mkdir(parents=True)
    (fake_home / ".hermes" / "skills" / "hardware").mkdir(parents=True)

    links = install_global_skill_symlinks(SKILL_DIR, home=fake_home)
    assert len(links) == 4
    for lk in links:
        assert lk.is_symlink()
        assert lk.resolve() == SKILL_DIR.resolve()
        assert (lk / "SKILL.md").is_file()

    # Re-running updates symlinks idempotently
    links_again = install_global_skill_symlinks(SKILL_DIR, home=fake_home)
    assert links_again == links

    # Refuses to overwrite a real non-symlink directory
    non_link_root = tmp_path / "real-dir-root"
    (non_link_root / "kicad-symbols").mkdir(parents=True)
    with pytest.raises(FileExistsError, match="refusing to overwrite"):
        install_global_skill_symlinks(SKILL_DIR, target_dirs=[non_link_root])


def test_sexpr_extends_flattening() -> None:
    lib_src = """
    (kicad_symbol_lib
      (version 20231120)
      (symbol "Base"
        (property "Reference" "U" (at 0 0 0))
        (property "Value" "Base" (at 0 0 0))
        (symbol "Base_0_1"
          (rectangle (start -1 -1) (end 1 1) (stroke (width 0.254)) (fill (type none)))
        )
      )
      (symbol "Derived"
        (extends "Base")
        (property "Value" "Derived" (at 0 0 0))
      )
    )
    """
    syms = extract_library_symbols(lib_src)
    resolved = resolve_symbol(syms, "Derived", target_name="OutSym")
    assert resolved[1] == "OutSym"
    sub_names = [
        child[1]
        for child in resolved[2:]
        if isinstance(child, list)
        and len(child) >= 2
        and getattr(child[0], "value", None) == "symbol"
    ]
    assert sub_names == ["OutSym_0_1"]


def test_sexpr_cycle_rejected() -> None:
    lib_src = """
    (kicad_symbol_lib
      (symbol "A" (extends "B"))
      (symbol "B" (extends "A"))
    )
    """
    syms = extract_library_symbols(lib_src)
    with pytest.raises(SExprError, match="cyclic"):
        resolve_symbol(syms, "A")


def test_catalog_rejects_ligature_collision(tmp_path: Path) -> None:
    bad = {
        "schema_version": 1,
        "font_family": "Test",
        "symbols": [
            {
                "id": "alpha",
                "title": "Alpha",
                "category": "Test",
                "library": "Device.kicad_sym",
                "symbol": "R_US",
                "codepoint": "U+E000",
                "ligatures": ["mosfet"],
            },
            {
                "id": "beta",
                "title": "Beta",
                "category": "Test",
                "library": "Device.kicad_sym",
                "symbol": "Q_NMOS",
                "codepoint": "U+E001",
                "ligatures": ["MoSfEt"],
            },
        ],
    }
    p = tmp_path / "bad.json"
    p.write_text(json.dumps(bad), encoding="utf-8")
    with pytest.raises(CatalogError, match="collides"):
        load_catalog(p)


def test_ground_catalog_matches_kicad_stock_identities() -> None:
    catalog = load_catalog(CATALOG_PATH)
    by_id = {s.id: s for s in catalog.symbols}
    assert by_id["gnd"].symbol == "Earth"
    assert by_id["gnd_signal"].symbol == "GND"
    assert "dgnd" not in by_id["gnd_signal"].ligatures
    assert by_id["gnd_digital"].symbol == "GNDD"
    assert "dgnd" in by_id["gnd_digital"].ligatures
    assert by_id["gnd_power"].symbol == "GNDPWR"
    assert "pgnd" in by_id["gnd_power"].ligatures


def test_install_export_and_platform_guards(compiled_bundle, tmp_path: Path) -> None:
    catalog, _ = compiled_bundle
    stock_bytes = STOCK_PATH.read_bytes()
    overrides_text = OVERRIDES_PATH.read_text(encoding="utf-8")

    # 1. Explicit --fonts-dir reports exported_ttf without claiming registration
    export_dir = tmp_path / "custom-export"
    out_dir = tmp_path / "out"
    exp_summary = install_or_export_font(
        catalog=catalog,
        stock_bytes=stock_bytes,
        overrides_text=overrides_text,
        output_dir=out_dir,
        explicit_fonts_dir=export_dir,
        platform="win32",
    )
    assert "installed_ttf" not in exp_summary
    assert exp_summary["registered"] is False
    assert Path(str(exp_summary["exported_ttf"])).is_file()

    # 2. Unsupported platform without --fonts-dir fails closed
    with pytest.raises(RuntimeError, match="unsupported on platform 'win32'"):
        resolve_user_fonts_dir(platform="win32", home=tmp_path)
    with pytest.raises(RuntimeError, match="unsupported on platform 'win32'"):
        install_or_export_font(
            catalog=catalog,
            stock_bytes=stock_bytes,
            overrides_text=overrides_text,
            output_dir=out_dir,
            platform="win32",
            home=tmp_path,
        )

    # 3. Linux ignores relative XDG_DATA_HOME per XDG spec and fails before write without fc-cache/fc-match
    fake_home = tmp_path / "linux-home"
    linux_fonts = resolve_user_fonts_dir(
        platform="linux", env={"XDG_DATA_HOME": "relative/not-allowed"}, home=fake_home
    )
    assert linux_fonts == fake_home.resolve() / ".local" / "share" / "fonts"
    with pytest.raises(RuntimeError, match="fc-cache and fc-match are required"):
        install_or_export_font(
            catalog=catalog,
            stock_bytes=stock_bytes,
            overrides_text=overrides_text,
            output_dir=out_dir,
            platform="linux",
            env={"XDG_DATA_HOME": "relative/not-allowed"},
            home=fake_home,
            which_fn=lambda _: None,
        )
    assert not (linux_fonts / "KiCadSymbols.ttf").exists()

    # 4. Linux with absolute XDG_DATA_HOME verifies fc-match resolves to the exact installed copy
    xdg_data = (tmp_path / "xdg-data").resolve()
    expected_linux_ttf = xdg_data / "fonts" / "KiCadSymbols.ttf"
    calls: list[list[str]] = []

    def fake_run_ok(cmd, **kwargs):
        calls.append(list(cmd))
        if Path(cmd[0]).name == "fc-match":
            return subprocess.CompletedProcess(cmd, 0, str(expected_linux_ttf) + "\n", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    linux_ok = install_or_export_font(
        catalog=catalog,
        stock_bytes=stock_bytes,
        overrides_text=overrides_text,
        output_dir=out_dir,
        platform="linux",
        env={"XDG_DATA_HOME": str(xdg_data)},
        home=fake_home,
        which_fn=lambda name: f"/usr/bin/{name}" if name in ("fc-cache", "fc-match") else None,
        run_fn=fake_run_ok,
    )
    assert linux_ok["installed_ttf"] == str(expected_linux_ttf)
    assert linux_ok["registered"] is True
    assert expected_linux_ttf.is_file()
    assert calls == [
        ["/usr/bin/fc-cache", "-f"],
        ["/usr/bin/fc-match", "--format=%{file}", "KiCad Symbols"],
    ]

    # 5. Linux rejects registration if fc-match resolves to a fallback or shadowing older font path
    other_font = tmp_path / "DejaVuSans.ttf"
    other_font.write_bytes(b"shadow")

    def fake_run_shadowed(cmd, **kwargs):
        if Path(cmd[0]).name == "fc-match":
            return subprocess.CompletedProcess(cmd, 0, str(other_font) + "\n", "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    with pytest.raises(RuntimeError, match="instead of installed"):
        install_or_export_font(
            catalog=catalog,
            stock_bytes=stock_bytes,
            overrides_text=overrides_text,
            output_dir=out_dir,
            platform="linux",
            env={"XDG_DATA_HOME": str(xdg_data)},
            home=fake_home,
            which_fn=lambda name: f"/usr/bin/{name}" if name in ("fc-cache", "fc-match") else None,
            run_fn=fake_run_shadowed,
        )

    # 6. macOS rejects registration if CoreText resolves to a shadowing copy
    macos_home = tmp_path / "macos-home"
    with pytest.raises(
        RuntimeError, match="CoreText resolved 'KiCad Symbols' to /Library/Fonts/OldCopy.ttf"
    ):
        install_or_export_font(
            catalog=catalog,
            stock_bytes=stock_bytes,
            overrides_text=overrides_text,
            output_dir=out_dir,
            platform="darwin",
            home=macos_home,
            macos_verify_fn=lambda _p, _f, _s: (_ for _ in ()).throw(
                RuntimeError("CoreText resolved 'KiCad Symbols' to /Library/Fonts/OldCopy.ttf")
            ),
        )


def test_wheel_packages_bundled_data_and_runs_outside_checkout(tmp_path: Path) -> None:
    uv_bin = shutil.which("uv")
    assert uv_bin is not None
    wheelhouse = tmp_path / "wheelhouse"
    subprocess.run(
        [uv_bin, "build", "--wheel", "--out-dir", str(wheelhouse), str(PROJECT_ROOT)],
        check=True,
        capture_output=True,
        text=True,
    )
    wheels = list(wheelhouse.glob("kicad_symbols_ttf-*.whl"))
    assert len(wheels) == 1

    site_dir = tmp_path / "unpacked-wheel"
    with zipfile.ZipFile(wheels[0]) as zf:
        names = set(zf.namelist())
        assert "kicad_symbols_ttf/data/catalog.json" in names
        assert "kicad_symbols_ttf/data/stock_symbols.kicad_sym" in names
        assert "kicad_symbols_ttf/data/overrides.kicad_sym" in names
        assert "kicad_symbols_ttf/data/sources.json" in names
        zf.extractall(site_dir)

    outside_cwd = tmp_path / "outside-cwd"
    outside_cwd.mkdir()
    export_fonts = tmp_path / "exported-fonts"
    env = os.environ.copy()
    env["PYTHONPATH"] = str(site_dir)

    src_checkout = str((PROJECT_ROOT / "src").resolve())
    loc = subprocess.check_output(
        [
            sys.executable,
            "-c",
            (
                "import pathlib, sys; "
                f"sys.path = [{str(site_dir)!r}] + [p for p in sys.path if str(pathlib.Path(p or '.').resolve()) != {src_checkout!r}]; "
                "import kicad_symbols_ttf.cli as c; "
                "print(c.__file__); "
                "raise SystemExit(c.main(['check']))"
            ),
        ],
        cwd=outside_cwd,
        env=env,
        text=True,
    )
    assert str(site_dir) in loc.splitlines()[0]
    assert "141 symbols" in loc

    inst_out = subprocess.check_output(
        [
            sys.executable,
            "-c",
            (
                "import pathlib, sys; "
                f"sys.path = [{str(site_dir)!r}] + [p for p in sys.path if str(pathlib.Path(p or '.').resolve()) != {src_checkout!r}]; "
                "import kicad_symbols_ttf.cli as c; "
                f"raise SystemExit(c.main(['install', '--fonts-dir', {str(export_fonts)!r}]))"
            ),
        ],
        cwd=outside_cwd,
        env=env,
        text=True,
    )
    parsed_inst = json.loads(inst_out)
    assert parsed_inst["exported_ttf"] == str(export_fonts / "KiCadSymbols.ttf")
    assert (outside_cwd / "output" / "KiCadSymbols.ttf").is_file()
    assert (export_fonts / "KiCadSymbols.ttf").is_file()


def test_headless_chrome_startup_timeout_terminates_live_process(tmp_path: Path) -> None:
    ud = tmp_path / "hung-profile"
    ud.mkdir()
    err_log = tmp_path / "hung.stderr.log"
    t0 = time.monotonic()
    with pytest.raises(TimeoutError, match="DevToolsActivePort"):
        _launch_headless_chrome_page(
            [
                sys.executable,
                "-c",
                "import sys, time; sys.stderr.write('simulated stall\\n'); sys.stderr.flush(); time.sleep(60)",
            ],
            user_data_dir=ud,
            stderr_log=err_log,
            startup_timeout_s=0.18,
        )
    elapsed = time.monotonic() - t0
    assert elapsed < 3.0, f"hung child startup cleanup took too long ({elapsed:.2f}s)"
    assert "simulated stall" in _read_bounded_log(err_log)


def test_stock_digest_matches_sources() -> None:
    sources_doc = json.loads(SOURCES_PATH.read_text(encoding="utf-8"))
    actual_sha = hashlib.sha256(STOCK_PATH.read_bytes()).hexdigest()
    assert actual_sha == sources_doc["stock_extract_sha256"]


def test_ttf_determinism_unicode_marks_and_distinct_outlines(compiled_bundle) -> None:
    catalog, res_a = compiled_bundle
    res_b = compile_symbol_font(
        catalog,
        STOCK_PATH.read_text(encoding="utf-8"),
        OVERRIDES_PATH.read_text(encoding="utf-8"),
    )
    assert res_a.ttf_sha256 == res_b.ttf_sha256
    assert res_a.ttf_bytes == res_b.ttf_bytes
    assert len(res_a.glyphs) == 141

    with TTFont(io.BytesIO(res_a.ttf_bytes)) as tt:
        assert tt["OS/2"].version == 4
        assert tt["name"].getDebugName(1) == "KiCad Symbols"
        cmap = tt.getBestCmap()
        glyf = tt["glyf"]

        assert cmap[0x23DA] == "sym_gnd"
        assert cmap[0x23DB] == "sym_fuse"
        assert cmap[0x2393] == "c_2393"
        assert cmap[0x23E6] == "c_23E6"

        dc_boxes = _contour_boxes(glyf["c_2393"])
        assert len(dc_boxes) == 4
        upper_bars = [b for b in dc_boxes if b[1] > 600]
        lower_dashes = sorted([b for b in dc_boxes if b[3] < 550], key=lambda b: b[0])
        assert len(upper_bars) == 1 and (upper_bars[0][2] - upper_bars[0][0]) > 950
        assert len(lower_dashes) == 3
        assert lower_dashes[0][2] < lower_dashes[1][0]
        assert lower_dashes[1][2] < lower_dashes[2][0]

        seen_geometries: dict[bytes, str] = {}
        for info in res_a.glyphs:
            assert cmap[info.spec.codepoint] == info.glyph_name
            assert info.contour_count > 0, f"{info.spec.id} has no contours"
            xmin, ymin, xmax, ymax = info.bounds
            assert 0 <= xmin < xmax <= SYMBOL_ADVANCE, (
                f"{info.spec.id} horizontal bounds {info.bounds}"
            )
            assert DESCENDER <= ymin < ymax <= ASCENDER, (
                f"{info.spec.id} vertical bounds {info.bounds}"
            )

            g_obj = glyf[info.glyph_name]
            area_pen = AreaPen()
            g_obj.draw(area_pen, glyf)
            assert area_pen.value < 0, f"{info.spec.id} has inverted TrueType winding"

            coords_sig = repr(
                (list(g_obj.coordinates), list(g_obj.endPtsOfContours), list(g_obj.flags))
            ).encode()
            sig_hash = hashlib.sha256(coords_sig).digest()
            assert sig_hash not in seen_geometries, (
                f"{info.spec.id} has identical glyph outline to {seen_geometries[sig_hash]}"
            )
            seen_geometries[sig_hash] = info.spec.id


def test_reference_glyph_shapes_and_anatomical_features(compiled_bundle) -> None:
    _, result = compiled_bundle
    expected_refs = json.loads(REF_SHAPES_PATH.read_text(encoding="utf-8"))["glyphs"]

    with TTFont(io.BytesIO(result.ttf_bytes)) as tt:
        glyf = tt["glyf"]
        for gname, exp in expected_refs.items():
            g = glyf[gname]
            ap = AreaPen()
            g.draw(ap, glyf)
            coords = [(int(x), int(y)) for x, y in g.coordinates]
            end_pts = [int(i) for i in g.endPtsOfContours]
            flags = [int(f) & 1 for f in g.flags]
            sig = json.dumps({"c": coords, "e": end_pts, "f": flags}, separators=(",", ":")).encode()

            assert int(g.numberOfContours) == exp["contours"], f"{gname} contour count drifted"
            assert len(coords) == exp["points"], f"{gname} point count drifted"
            assert [int(g.xMin), int(g.yMin), int(g.xMax), int(g.yMax)] == exp["bounds"], (
                f"{gname} bounds drifted"
            )
            assert round(float(ap.value), 1) == exp["signed_area"], f"{gname} area drifted"
            assert hashlib.sha256(sig).hexdigest() == exp["outline_sha256"], (
                f"{gname} outline geometry drifted"
            )

        opamp_boxes = _contour_boxes(glyf["sym_opamp"])
        assert len(opamp_boxes) == 4
        inner_marks = [b for b in opamp_boxes if (b[2] - b[0]) < 300 and (b[3] - b[1]) < 300]
        assert len(inner_marks) == 2, "opamp must retain both '+' and '-' input polarity contours"

        comp_boxes = _contour_boxes(glyf["sym_comparator"])
        assert len(comp_boxes) == 6, (
            "comparator must retain outer frame, triangle interior, '+', '-', and open-collector diamond+hole"
        )

        schmitt_boxes = _contour_boxes(glyf["sym_gate_schmitt"])
        assert len(schmitt_boxes) == 5, (
            "gate_schmitt must retain outer frame, triangle hole, bubble hole, and Schmitt hysteresis mark+loop"
        )

        nand_boxes = _contour_boxes(glyf["sym_gate_nand"])
        assert len(nand_boxes) == 3
        bubble_holes = [b for b in nand_boxes if 1350 < b[0] < b[2] < 1700 and (b[2] - b[0]) < 260]
        assert len(bubble_holes) == 1, "gate_nand must retain hollow inversion bubble contour"

        # 1. Welded US resistor is a single all-straight 20-vertex polygon, and capacitor welds into 2 T-plates.
        res_g = glyf["sym_resistor"]
        assert int(res_g.numberOfContours) == 1
        assert len(res_g.coordinates) == 20
        assert all((int(f) & 1) == 1 for f in res_g.flags)
        assert int(glyf["sym_capacitor"].numberOfContours) == 2

        # 2. Bridge rectifier has 1 outer contour + 1 central diamond hole.
        assert int(glyf["sym_bridge_rectifier"].numberOfContours) == 2

        # 3. Unfilled IEC diode has 1 outer contour + 1 clean hollow triangle hole.
        assert int(glyf["sym_diode_open"].numberOfContours) == 2

        # 4. Circled primary transistors add the discrete package circle over *_bare.
        assert int(glyf["sym_igbt_bare"].numberOfContours) == 2
        for base_q in (
            "nmos",
            "pmos",
            "nmos_depletion",
            "pmos_depletion",
            "npn",
            "pnp",
            "npn_darlington",
            "pnp_darlington",
            "phototransistor",
            "njfet",
            "pjfet",
            "igbt",
        ):
            c_primary = int(glyf[f"sym_{base_q}"].numberOfContours)
            c_bare = int(glyf[f"sym_{base_q}_bare"].numberOfContours)
            assert c_primary > c_bare, (
                f"{base_q} (circled primary, {c_primary}) must have more contours than {base_q}_bare ({c_bare})"
            )

        # 5. SPDT relay preserves 4 distinct mechanical linkage dashes rather than fusing them.
        relay_boxes = _contour_boxes(glyf["sym_relay_spdt"])
        linkage_dashes = sorted(
            [b for b in relay_boxes if 580 <= b[1] < b[3] <= 650 and (b[2] - b[0]) < 160],
            key=lambda b: b[0],
        )
        assert len(linkage_dashes) == 4
        for idx in range(len(linkage_dashes) - 1):
            assert linkage_dashes[idx][2] < linkage_dashes[idx + 1][0]

        # 6. Rotary encoder keeps Signal A, Common C, Signal B, and the rotor electrically separate.
        enc_boxes = _contour_boxes(glyf["sym_rotary_encoder"])
        left_terminals = sorted([b for b in enc_boxes if b[0] <= 260], key=lambda b: b[1])
        assert len(left_terminals) == 3
        b_term, c_term, a_term = left_terminals
        assert b_term[3] < c_term[1]
        assert a_term[1] > c_term[3]
        rotor_rings = [
            b for b in enc_boxes if b[0] > 950 and (b[2] - b[0]) > 450 and (b[3] - b[1]) > 450
        ]
        assert len(rotor_rings) >= 1 and c_term[2] < rotor_rings[0][0]

        # 7. Generic IC glyphs retain expected inner contours.
        assert int(glyf["sym_ic"].numberOfContours) == 17
        assert int(glyf["sym_ic_qfp"].numberOfContours) == 5
        assert int(glyf["sym_ic_dip"].numberOfContours) == 3


def test_specimen_html_self_contained(compiled_bundle) -> None:
    catalog, result = compiled_bundle
    html_text = render_specimen_html(catalog, result)
    assert "data:font/ttf;base64," in html_text
    assert "[hidden] { display: none !important; }" in html_text
    assert '<button type="button" class="card"' in html_text
    assert 'id="copy-fallback-input"' in html_text
    assert ".innerHTML" not in html_text
    assert "https://" not in html_text
    assert "http://" not in html_text
    assert "sym_nmos" not in html_text
    assert "N-Channel MOSFET" in html_text
    assert "<h1>KiCad Symbols</h1>" in html_text
    assert 'href="KiCadSymbols.ttf" download="KiCadSymbols.ttf"' in html_text
    assert 'href="glyphs.json" download="glyphs.json"' in html_text


@pytest.mark.native
@pytest.mark.skipif(sys.platform != "darwin", reason="CoreText is macOS-only")
def test_macos_coretext_mixed_case_ligatures_and_rasterization(
    compiled_bundle, tmp_path: Path
) -> None:
    catalog, result = compiled_bundle
    ttf_path = tmp_path / "KiCadSymbols.ttf"
    ttf_path.write_bytes(result.ttf_bytes)

    probe_pairs = [
        ("mosfet", ["sym_nmos"]),
        ("MOSFET", ["sym_nmos"]),
        ("Mosfet", ["sym_nmos"]),
        ("MoSfEt", ["sym_nmos"]),
        ("mOsFeT", ["sym_nmos"]),
        ("MoSfEt_BaRe", ["sym_nmos_bare"]),
        ("bJt_BaRe", ["sym_npn_bare"]),
        ("IgBt_BaRe", ["sym_igbt_bare"]),
        ("ReSiStOr_IeC", ["sym_resistor_iec"]),
        ("SoLdEr_JuMpEr_BrIdGeD", ["sym_solder_jumper_bridged"]),
        ("zEnEr", ["sym_diode_zener"]),
        ("pE", ["sym_earth_protective"]),
        ("gNd", ["sym_gnd"]),
        ("dGnD", ["sym_gnd_digital"]),
        ("pGnD", ["sym_gnd_power"]),
        ("aGnD", ["sym_gnd_signal"]),
        ("OpAmP", ["sym_opamp"]),
        ("nAnD", ["sym_gate_nand"]),
        ("Ic", ["sym_ic"]),
        ("mCu", ["sym_ic"]),
        ("ChIp", ["sym_ic"]),
        ("QfP", ["sym_ic_qfp"]),
        ("Ic_QfP", ["sym_ic_qfp"]),
        ("dIp", ["sym_ic_dip"]),
        ("DiP8", ["sym_ic_dip"]),
        ("LoGiC", ["c_004C", "c_006F", "c_0047", "c_0069", "c_0043"]),
        ("open", ["c_006F", "c_0070", "c_0065", "c_006E"]),
        ("OpEn", ["c_004F", "c_0070", "c_0045", "c_006E"]),
        ("ReSi", ["c_0052", "c_0065", "c_0053", "c_0069"]),
        ("AnD", ["c_0041", "c_006E", "c_0044"]),
        ("oR", ["c_006F", "c_0052"]),
        ("MoSfEt ReSiStOr dGnD", ["sym_nmos", "space", "sym_resistor", "space", "sym_gnd_digital"]),
    ]
    for spec in catalog.symbols:
        probe_pairs.append((spec.ligatures[0], [spec.glyph_name]))

    probes_json = tmp_path / "probes.json"
    probes_json.write_text(json.dumps([p[0] for p in probe_pairs]), encoding="utf-8")

    swift_src = f"""
import CoreGraphics
import CoreText
import Foundation

let ttfURL = URL(fileURLWithPath: {json.dumps(str(ttf_path))}) as CFURL
let probesData = try Data(contentsOf: URL(fileURLWithPath: {json.dumps(str(probes_json))}))
let probes = try JSONDecoder().decode([String].self, from: probesData)

guard let descs = CTFontManagerCreateFontDescriptorsFromURL(ttfURL) as? [CTFontDescriptor],
      let firstDesc = descs.first else {{
    fputs("Failed to create CTFontDescriptor\\n", stderr)
    exit(1)
}}
let font = CTFontCreateWithFontDescriptor(firstDesc, 64.0, nil)

var shaped: [[String]] = []
for text in probes {{
    let attr = NSAttributedString(
        string: text,
        attributes: [kCTFontAttributeName as NSAttributedString.Key: font]
    )
    let line = CTLineCreateWithAttributedString(attr)
    let runs = CTLineGetGlyphRuns(line) as! [CTRun]
    var names: [String] = []
    for run in runs {{
        let count = CTRunGetGlyphCount(run)
        var gids = [CGGlyph](repeating: 0, count: count)
        CTRunGetGlyphs(run, CFRangeMake(0, count), &gids)
        for gid in gids {{
            if let cfName = CTFontCopyNameForGlyph(font, gid) {{
                names.append(cfName as String)
            }} else {{
                names.append("gid_\\(gid)")
            }}
        }}
    }}
    shaped.append(names)
}}

let width = 128, height = 128
var pixels = [UInt8](repeating: 255, count: width * height)
let cs = CGColorSpaceCreateDeviceGray()
let ctx = CGContext(
    data: &pixels,
    width: width,
    height: height,
    bitsPerComponent: 8,
    bytesPerRow: width,
    space: cs,
    bitmapInfo: CGImageAlphaInfo.none.rawValue
)!
ctx.setFillColor(gray: 1.0, alpha: 1.0)
ctx.fill(CGRect(x: 0, y: 0, width: width, height: height))
ctx.setFillColor(gray: 0.0, alpha: 1.0)
let sampleAttr = NSAttributedString(
    string: "MoSfEt",
    attributes: [
        kCTFontAttributeName as NSAttributedString.Key: font,
        kCTForegroundColorFromContextAttributeName as NSAttributedString.Key: true
    ]
)
let sampleLine = CTLineCreateWithAttributedString(sampleAttr)
ctx.textPosition = CGPoint(x: 24, y: 32)
CTLineDraw(sampleLine, ctx)
let inkPixels = pixels.filter {{ $0 < 200 }}.count

let out: [String: Any] = ["shaped": shaped, "inkPixels": inkPixels]
let outData = try JSONSerialization.data(withJSONObject: out)
FileHandle.standardOutput.write(outData)
"""
    proc = subprocess.run(["swift", "-e", swift_src], check=True, capture_output=True, text=True)
    payload = json.loads(proc.stdout)
    assert payload["inkPixels"] > 100
    for (text, expected), got in zip(probe_pairs, payload["shaped"], strict=True):
        assert got == expected, (
            f"CoreText shaping mismatch for {text!r}: got {got}, expected {expected}"
        )


@pytest.mark.native
@pytest.mark.skipif(_find_chrome_binary() is None, reason="Headless Chrome/Chromium not installed")
def test_specimen_browser_local_file_rendered_responsive_ax_and_clipboard(
    compiled_bundle, tmp_path: Path
) -> None:
    chrome_bin = _find_chrome_binary()
    assert chrome_bin is not None

    catalog, result = compiled_bundle
    specimen_file = tmp_path / "specimen.html"
    specimen_file.write_text(render_specimen_html(catalog, result), encoding="utf-8")
    file_url = specimen_file.resolve().as_uri()
    user_data_dir = tmp_path / "chrome-profile"
    user_data_dir.mkdir()
    stderr_log = tmp_path / "chrome-stderr.log"

    pb_before = None
    if sys.platform == "darwin":
        pb_before = subprocess.check_output(
            ["swift", "-e", "import AppKit; print(NSPasteboard.general.changeCount)"],
            text=True,
        ).strip()

    proc, page_ws = _launch_headless_chrome_page(
        [
            chrome_bin,
            "--headless=new",
            "--ozone-platform=headless",
            "--disable-gpu",
            *(
                [
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                    "--disable-dbus",
                    "--password-store=basic",
                ]
                if sys.platform.startswith("linux")
                else []
            ),
            "--use-mock-keychain",
            "--no-first-run",
            "--no-default-browser-check",
            "--window-size=1280,900",
            f"--user-data-dir={user_data_dir}",
            "--remote-debugging-port=0",
            file_url,
        ],
        user_data_dir=user_data_dir,
        stderr_log=stderr_log,
        startup_timeout_s=25.0,
    )
    try:
        cdp = _MinimalCDPClient(page_ws)
        try:
            cdp.call("Runtime.enable")
            cdp.call("Page.enable")
            cdp.call("Accessibility.enable")
            cdp.call("Page.bringToFront")
            cdp.eval_js(
                """
                new Promise((resolve) => {
                  if (document.readyState === "complete") {
                    document.fonts.ready.then(() => resolve(true));
                  } else {
                    window.addEventListener("load", () => document.fonts.ready.then(() => resolve(true)), { once: true });
                  }
                })
                """
            )

            # 1. Desktop (1280x900) Light appearance
            cdp.call(
                "Emulation.setDeviceMetricsOverride",
                {"width": 1280, "height": 900, "deviceScaleFactor": 2, "mobile": False},
            )
            cdp.call(
                "Emulation.setEmulatedMedia",
                {"features": [{"name": "prefers-color-scheme", "value": "light"}]},
            )
            light_obs = cdp.eval_js(
                """
                (() => {
                  const span = document.createElement("span");
                  span.style.fontFamily = '"KiCad Symbols"';
                  span.style.fontSize = "48px";
                  span.style.fontVariantLigatures = "common-ligatures";
                  document.body.appendChild(span);
                  span.textContent = "MoSfEt";
                  const singleWidth = span.getBoundingClientRect().width;
                  span.textContent = "OpEnOp";
                  const unligatedWidth = span.getBoundingClientRect().width;
                  span.remove();

                  const boxes = Array.from(document.querySelectorAll(".toolbar .box")).map(b => b.getBoundingClientRect());
                  const bodyStyle = getComputedStyle(document.body);
                  return {
                    singleWidth,
                    unligatedWidth,
                    bg: bodyStyle.backgroundColor,
                    fg: bodyStyle.color,
                    scrollWidth: document.documentElement.scrollWidth,
                    innerWidth: window.innerWidth,
                    sideBySideToolbar: Math.abs(boxes[0].top - boxes[1].top) < 2 && boxes[1].left > boxes[0].right
                  };
                })()
                """,
                await_promise=False,
            )
            assert light_obs["singleWidth"] > 10
            assert light_obs["singleWidth"] < 0.45 * light_obs["unligatedWidth"]
            assert light_obs["bg"] == "rgb(246, 247, 249)"
            assert light_obs["fg"] == "rgb(21, 25, 33)"
            assert light_obs["scrollWidth"] <= light_obs["innerWidth"]
            assert light_obs["sideBySideToolbar"] is True
            light_png = base64.b64decode(
                cdp.call("Page.captureScreenshot", {"format": "png"})["data"]
            )
            assert _png_dimensions(light_png) == (2560, 1800) and len(light_png) > 25_000

            # 2. Desktop (1280x900) Dark appearance: filter, Tab :focus-visible ring, Enter copy + Paste
            cdp.call(
                "Emulation.setEmulatedMedia",
                {"features": [{"name": "prefers-color-scheme", "value": "dark"}]},
            )
            cdp.eval_js(
                """
                (() => {
                  const tester = document.getElementById("tester");
                  tester.value = "MoSfEt zEnEr dGnD";
                  tester.dispatchEvent(new Event("input", { bubbles: true }));
                  const filter = document.getElementById("filter");
                  filter.value = "mosfet";
                  filter.dispatchEvent(new Event("input", { bubbles: true }));
                  filter.focus();
                })()
                """,
                await_promise=False,
            )
            for _ in range(2):
                cdp.call(
                    "Input.dispatchKeyEvent",
                    {"type": "rawKeyDown", "key": "Tab", "code": "Tab", "windowsVirtualKeyCode": 9},
                )
                cdp.call(
                    "Input.dispatchKeyEvent",
                    {"type": "keyUp", "key": "Tab", "code": "Tab", "windowsVirtualKeyCode": 9},
                )

            dark_focus_obs = cdp.eval_js(
                """
                (() => {
                  const nmos = document.querySelector('.card[data-id="nmos"]');
                  const npn = document.querySelector('.card[data-id="npn"]');
                  const passives = document.querySelector('.category-group[data-category="Passives"]');
                  const transistors = document.querySelector('.category-group[data-category="Transistors & Thyristors"]');
                  const nmosStyle = getComputedStyle(nmos);
                  const bodyStyle = getComputedStyle(document.body);
                  return {
                    bg: bodyStyle.backgroundColor,
                    fg: bodyStyle.color,
                    previewText: document.getElementById("preview").textContent,
                    focusedId: document.activeElement ? document.activeElement.dataset.id : "",
                    matchesFocusVisible: nmos.matches(":focus-visible"),
                    outlineStyle: nmosStyle.outlineStyle,
                    outlineWidth: nmosStyle.outlineWidth,
                    npnDisplay: getComputedStyle(npn).display,
                    npnHeight: npn.getBoundingClientRect().height,
                    passivesDisplay: getComputedStyle(passives).display,
                    countText: transistors.querySelector(".count").textContent
                  };
                })()
                """,
                await_promise=False,
            )
            assert dark_focus_obs["bg"] == "rgb(17, 20, 26)"
            assert dark_focus_obs["fg"] == "rgb(236, 240, 246)"
            assert dark_focus_obs["previewText"] == "MoSfEt zEnEr dGnD"
            assert dark_focus_obs["focusedId"] == "nmos"
            assert dark_focus_obs["matchesFocusVisible"] is True
            assert dark_focus_obs["outlineStyle"] == "solid"
            assert dark_focus_obs["outlineWidth"] == "2px"
            assert dark_focus_obs["npnDisplay"] == "none" and dark_focus_obs["npnHeight"] == 0
            assert dark_focus_obs["passivesDisplay"] == "none"
            assert dark_focus_obs["countText"] == "(8 of 27)"

            cdp.call(
                "Input.dispatchKeyEvent",
                {
                    "type": "keyDown",
                    "key": "Enter",
                    "code": "Enter",
                    "windowsVirtualKeyCode": 13,
                    "nativeVirtualKeyCode": 13,
                    "text": "\r",
                    "unmodifiedText": "\r",
                },
            )
            cdp.call(
                "Input.dispatchKeyEvent",
                {
                    "type": "keyUp",
                    "key": "Enter",
                    "code": "Enter",
                    "windowsVirtualKeyCode": 13,
                    "nativeVirtualKeyCode": 13,
                },
            )
            time.sleep(0.06)
            dark_png = base64.b64decode(
                cdp.call("Page.captureScreenshot", {"format": "png"})["data"]
            )
            assert _png_dimensions(dark_png) == (2560, 1800) and len(dark_png) > 20_000

            cdp.eval_js(
                "(() => { const t = document.getElementById('tester'); t.value = ''; t.focus(); })()",
                await_promise=False,
            )
            cdp.call(
                "Input.dispatchKeyEvent",
                {
                    "type": "rawKeyDown",
                    "key": "v",
                    "code": "KeyV",
                    "windowsVirtualKeyCode": 86,
                    "commands": ["Paste"],
                },
            )
            cdp.call(
                "Input.dispatchKeyEvent",
                {"type": "keyUp", "key": "v", "code": "KeyV", "windowsVirtualKeyCode": 86},
            )
            copy_obs = cdp.eval_js(
                """
                (() => ({
                  pastedValue: document.getElementById("tester").value,
                  lastCopiedCode: document.body.dataset.lastCopiedCode || "",
                  toastText: document.getElementById("toast").textContent || "",
                  fallbackHidden: document.getElementById("copy-fallback").hidden
                }))()
                """,
                await_promise=False,
            )
            assert copy_obs["pastedValue"] == "\ue030"
            assert copy_obs["lastCopiedCode"] == "U+E030"
            assert copy_obs["toastText"].startswith("Copied N-Channel MOSFET (U+E030")
            assert copy_obs["fallbackHidden"] is True

            # 3. Mobile (390x844) responsive layout + blocked-clipboard fallback + AX semantic tree
            cdp.call(
                "Emulation.setDeviceMetricsOverride",
                {"width": 390, "height": 844, "deviceScaleFactor": 2, "mobile": True},
            )
            cdp.eval_js(
                """
                (() => {
                  if (navigator.clipboard) {
                    Object.defineProperty(navigator.clipboard, "writeText", {
                      configurable: true,
                      value: async () => { throw new DOMException("Denied", "NotAllowedError"); }
                    });
                  }
                  document.execCommand = () => false;
                  const f = document.getElementById("filter");
                  f.value = "gnd";
                  f.dispatchEvent(new Event("input", { bubbles: true }));
                  document.querySelector('.card[data-id="gnd_digital"]').focus();
                })()
                """,
                await_promise=False,
            )
            cdp.call(
                "Input.dispatchKeyEvent",
                {
                    "type": "keyDown",
                    "key": "Enter",
                    "code": "Enter",
                    "windowsVirtualKeyCode": 13,
                    "nativeVirtualKeyCode": 13,
                    "text": "\r",
                    "unmodifiedText": "\r",
                },
            )
            cdp.call(
                "Input.dispatchKeyEvent",
                {
                    "type": "keyUp",
                    "key": "Enter",
                    "code": "Enter",
                    "windowsVirtualKeyCode": 13,
                    "nativeVirtualKeyCode": 13,
                },
            )
            time.sleep(0.08)

            mobile_obs = cdp.eval_js(
                """
                (() => {
                  const boxes = Array.from(document.querySelectorAll(".toolbar .box")).map(b => b.getBoundingClientRect());
                  const cards = Array.from(document.querySelectorAll('.category-group:not([hidden]) .card:not([hidden])')).map(c => c.getBoundingClientRect());
                  const fb = document.getElementById("copy-fallback");
                  const fbInput = document.getElementById("copy-fallback-input");
                  const toastRect = document.getElementById("toast").getBoundingClientRect();
                  const fbRect = fb.getBoundingClientRect();
                  return {
                    innerWidth: window.innerWidth,
                    scrollWidth: document.documentElement.scrollWidth,
                    stackedToolbar: boxes[1].top >= boxes[0].bottom,
                    twoColumnMobileCards: cards.length >= 2 && Math.abs(cards[0].top - cards[1].top) < 2 && cards[1].left > cards[0].right,
                    lastCopiedCode: document.body.dataset.lastCopiedCode || "",
                    toastText: document.getElementById("toast").textContent || "",
                    toastLeft: toastRect.left,
                    toastRight: toastRect.right,
                    fbLeft: fbRect.left,
                    fbRight: fbRect.right,
                    fallbackDisplay: getComputedStyle(fb).display,
                    activeId: document.activeElement ? document.activeElement.id : "",
                    fbValue: fbInput.value,
                    selStart: fbInput.selectionStart,
                    selEnd: fbInput.selectionEnd
                  };
                })()
                """,
                await_promise=False,
            )
            assert mobile_obs["scrollWidth"] <= mobile_obs["innerWidth"] == 390
            assert mobile_obs["stackedToolbar"] is True
            assert mobile_obs["twoColumnMobileCards"] is True
            assert mobile_obs["lastCopiedCode"] == ""
            assert mobile_obs["toastText"].startswith("Clipboard blocked")
            assert mobile_obs["toastLeft"] >= 16 and mobile_obs["toastRight"] <= 374
            assert mobile_obs["fbLeft"] >= 12 and mobile_obs["fbRight"] <= 378
            assert mobile_obs["fallbackDisplay"] == "flex"
            assert mobile_obs["activeId"] == "copy-fallback-input"
            assert mobile_obs["fbValue"] == "\ue053"
            assert mobile_obs["selStart"] == 0 and mobile_obs["selEnd"] == 1

            mobile_png = base64.b64decode(
                cdp.call("Page.captureScreenshot", {"format": "png"})["data"]
            )
            assert _png_dimensions(mobile_png) == (780, 1688) and len(mobile_png) > 15_000

            ax_nodes = cdp.call("Accessibility.getFullAXTree").get("nodes", [])
            roles_names = [
                (n.get("role", {}).get("value", ""), n.get("name", {}).get("value", ""))
                for n in ax_nodes
            ]
            assert ("heading", "KiCad Symbols") in roles_names
            assert any(r == "searchbox" and "filter symbols" in nm.lower() for r, nm in roles_names)
            assert any(
                r == "textbox" and "ligature tester" in nm.lower() for r, nm in roles_names
            )
            assert any(r == "status" for r, _ in roles_names)
            button_names = [nm for r, nm in roles_names if r == "button"]
            assert len(button_names) == 4
            assert "Copy Digital Ground (GNDD) (U+E053, ligature gnd_digital)" in button_names
            for _, nm in roles_names:
                assert "sym_" not in nm, f"raw internal glyph identifier leaked into AX tree: {nm!r}"
        finally:
            cdp.close()
    finally:
        _stop_browser_process(proc)

    if pb_before is not None:
        pb_after = subprocess.check_output(
            ["swift", "-e", "import AppKit; print(NSPasteboard.general.changeCount)"],
            text=True,
        ).strip()
        assert pb_after == pb_before, (
            "Headless browser test must not mutate macOS NSPasteboard.general"
        )


@pytest.mark.native
@pytest.mark.skipif(
    not DEFAULT_MACOS_SYMBOLS_DIR.is_dir(), reason="KiCad stock symbols not installed"
)
def test_stock_extract_matches_installed_kicad() -> None:
    catalog = load_catalog(CATALOG_PATH)
    sexpr_text, _ = extract_stock_subset(catalog, DEFAULT_MACOS_SYMBOLS_DIR)
    assert sexpr_text == STOCK_PATH.read_text(encoding="utf-8")
