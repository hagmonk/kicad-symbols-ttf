"""Convert KiCad .kicad_sym geometry into crisp, welded, boolean-unioned TrueType glyphs."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass

import pathops
from fontTools.pens.areaPen import AreaPen
from fontTools.pens.cu2quPen import Cu2QuPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib.tables._g_l_y_f import Glyph

from .catalog import SymbolSpec
from .lettering import StrokeGlyph, layout_text_polylines
from .sexpr import SExpr, SExprError, find_child, find_children, float_arg, head_atom

Point = tuple[float, float]

UPM = 2048
ASCENDER = 1638
DESCENDER = -410
Y_CENTER = (ASCENDER + DESCENDER) // 2  # 614
SYMBOL_ADVANCE = 2048
TARGET_BOX_UNITS = 1580.0
MAX_UNITS_PER_MM = 220.0
INVERTED_BUBBLE_RADIUS_MM = 0.762
SNAP_TOL_MM = 1.5e-3
MITER_LIMIT = 6.0


@dataclass(frozen=True)
class CubicSeg:
    p0: Point
    p1: Point
    p2: Point
    p3: Point


@dataclass(frozen=True)
class GraphicShape:
    """Closed or open path consisting of connected cubic/line segments in KiCad mm."""

    segments: tuple[CubicSeg, ...]
    closed: bool
    stroke_mm: float
    has_stroke: bool
    fill_type: str  # "none" | "outline" | "background"


def _line_seg(a: Point, b: Point) -> CubicSeg:
    return CubicSeg(
        a,
        (a[0] + (b[0] - a[0]) / 3.0, a[1] + (b[1] - a[1]) / 3.0),
        (a[0] + 2.0 * (b[0] - a[0]) / 3.0, a[1] + 2.0 * (b[1] - a[1]) / 3.0),
        b,
    )


def _reverse_seg(seg: CubicSeg) -> CubicSeg:
    if _is_straight_seg(seg):
        return _line_seg(seg.p3, seg.p0)
    return CubicSeg(seg.p3, seg.p2, seg.p1, seg.p0)


def _is_straight_seg(seg: CubicSeg) -> bool:
    dx = seg.p3[0] - seg.p0[0]
    dy = seg.p3[1] - seg.p0[1]
    chord = math.hypot(dx, dy)
    if chord <= 1e-7:
        return True
    for ctrl in (seg.p1, seg.p2):
        perp = abs((ctrl[0] - seg.p0[0]) * dy - (ctrl[1] - seg.p0[1]) * dx) / chord
        if perp > 1e-4:
            return False
    return True


def _seg_chord_len(seg: CubicSeg) -> float:
    return math.hypot(seg.p3[0] - seg.p0[0], seg.p3[1] - seg.p0[1])


def _arc_to_cubics(cx: float, cy: float, r: float, a_start: float, sweep: float) -> list[CubicSeg]:
    if r <= 1e-9 or abs(sweep) <= 1e-9:
        return []
    n_segs = max(1, math.ceil(abs(sweep) / (math.pi / 2.0)))
    d_theta = sweep / n_segs
    k = (4.0 / 3.0) * math.tan(d_theta / 4.0)
    segs: list[CubicSeg] = []
    for i in range(n_segs):
        t0 = a_start + i * d_theta
        t1 = t0 + d_theta
        c0, s0 = math.cos(t0), math.sin(t0)
        c1, s1 = math.cos(t1), math.sin(t1)
        p0 = (cx + r * c0, cy + r * s0)
        p3 = (cx + r * c1, cy + r * s1)
        p1 = (p0[0] - k * r * s0, p0[1] + k * r * c0)
        p2 = (p3[0] + k * r * s1, p3[1] - k * r * c1)
        segs.append(CubicSeg(p0, p1, p2, p3))
    return segs


def three_point_arc_cubics(p1: Point, pm: Point, p2: Point) -> list[CubicSeg]:
    """Convert a KiCad 3-point `(start, mid, end)` circular arc into exact cubic Béziers."""
    ax, ay = p1
    bx, by = pm
    cx_pt, cy_pt = p2
    d = 2.0 * (ax * (by - cy_pt) + bx * (cy_pt - ay) + cx_pt * (ay - by))
    if abs(d) < 1e-9:
        return [_line_seg(p1, pm), _line_seg(pm, p2)]

    a2 = ax * ax + ay * ay
    b2 = bx * bx + by * by
    c2 = cx_pt * cx_pt + cy_pt * cy_pt
    ux = (a2 * (by - cy_pt) + b2 * (cy_pt - ay) + c2 * (ay - by)) / d
    uy = (a2 * (cx_pt - bx) + b2 * (ax - cx_pt) + c2 * (bx - ax)) / d
    r = math.hypot(ax - ux, ay - uy)

    ang1 = math.atan2(ay - uy, ax - ux)
    angm = math.atan2(by - uy, bx - ux)
    ang2 = math.atan2(cy_pt - uy, cx_pt - ux)

    two_pi = 2.0 * math.pi
    ccw_m = (angm - ang1) % two_pi
    ccw_2 = (ang2 - ang1) % two_pi
    sweep = ccw_2 if ccw_m <= ccw_2 else -(two_pi - ccw_2)
    return _arc_to_cubics(ux, uy, r, ang1, sweep)


def _circle_cubics(cx: float, cy: float, r: float) -> list[CubicSeg]:
    return _arc_to_cubics(cx, cy, r, 0.0, 2.0 * math.pi)


def _rect_shape(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    *,
    stroke_mm: float = 0.0,
    has_stroke: bool = True,
    fill_type: str = "none",
) -> GraphicShape:
    p_a, p_b, p_c, p_d = (x1, y1), (x2, y1), (x2, y2), (x1, y2)
    return GraphicShape(
        segments=(
            _line_seg(p_a, p_b),
            _line_seg(p_b, p_c),
            _line_seg(p_c, p_d),
            _line_seg(p_d, p_a),
        ),
        closed=True,
        stroke_mm=stroke_mm,
        has_stroke=has_stroke,
        fill_type=fill_type,
    )


def _open_poly(pts: list[Point], *, stroke_mm: float = 0.0) -> GraphicShape:
    return GraphicShape(
        segments=tuple(_line_seg(pts[i], pts[i + 1]) for i in range(len(pts) - 1)),
        closed=False,
        stroke_mm=stroke_mm,
        has_stroke=True,
        fill_type="none",
    )


def _circle_shape(
    cx: float,
    cy: float,
    r: float,
    *,
    stroke_mm: float = 0.0,
    has_stroke: bool = True,
    fill_type: str = "none",
) -> GraphicShape:
    return GraphicShape(
        segments=tuple(_circle_cubics(cx, cy, r)),
        closed=True,
        stroke_mm=stroke_mm,
        has_stroke=has_stroke,
        fill_type=fill_type,
    )


def _parse_stroke_spec(node: list[SExpr]) -> tuple[float, bool]:
    stroke = find_child(node, "stroke")
    if stroke is None:
        return 0.0, True
    t = find_child(stroke, "type")
    if t is not None and len(t) >= 2:
        t_val = t[1].value if hasattr(t[1], "value") else str(t[1])
        if t_val == "none":
            return 0.0, False
    w = find_child(stroke, "width")
    if w is None or len(w) < 2:
        return 0.0, True
    return max(0.0, float_arg(w, 1)), True


def _parse_fill_type(node: list[SExpr]) -> str:
    fill = find_child(node, "fill")
    if fill is None:
        return "none"
    t = find_child(fill, "type")
    if t is None or len(t) < 2:
        return "none"
    raw = t[1].value if hasattr(t[1], "value") else str(t[1])
    if raw not in ("none", "outline", "background", "color"):
        raise SExprError(f"unsupported KiCad fill type {raw!r}")
    return "outline" if raw == "color" else raw


def _is_hidden(node: list[SExpr]) -> bool:
    for item in node[1:]:
        if hasattr(item, "value") and item.value == "hide":
            return True
        if isinstance(item, list) and head_atom(item) == "hide":
            if len(item) == 1:
                return True
            val = item[1].value if hasattr(item[1], "value") else str(item[1])
            return val == "yes"
        if isinstance(item, list) and head_atom(item) == "effects" and _is_hidden(item):
            return True
    return False


def _subsymbol_unit_style(sub_name: str) -> tuple[int, int] | None:
    parts = sub_name.rsplit("_", 2)
    if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
        return None
    return int(parts[1]), int(parts[2])


def _sample_shape_points(shapes: list[GraphicShape]) -> list[Point]:
    pts: list[Point] = []
    for sh in shapes:
        for seg in sh.segments:
            pts.extend((seg.p0, seg.p1, seg.p2, seg.p3))
    return pts


def _sample_heavy_points(shapes: list[GraphicShape]) -> list[Point]:
    pts: list[Point] = []
    for sh in shapes:
        if sh.stroke_mm < 0.42:
            continue
        for s in sh.segments:
            for k in range(9):
                t = k / 8.0
                mt = 1.0 - t
                pts.append(
                    (
                        mt**3 * s.p0[0] + 3 * mt**2 * t * s.p1[0] + 3 * mt * t**2 * s.p2[0] + t**3 * s.p3[0],
                        mt**3 * s.p0[1] + 3 * mt**2 * t * s.p1[1] + 3 * mt * t**2 * s.p2[1] + t**3 * s.p3[1],
                    )
                )
    return pts


def _bridge_wires_near_solids(shapes: list[GraphicShape]) -> list[GraphicShape]:
    """Extend open body wires that stop <=0.18mm short of an adjacent `fill=outline` solid."""
    solid_boxes: list[tuple[float, float, float, float]] = []
    for sh in shapes:
        if sh.fill_type == "outline" and sh.segments:
            pts = [p for s in sh.segments for p in (s.p0, s.p3)]
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            if (max(xs) - min(xs)) >= 0.4 and (max(ys) - min(ys)) >= 0.4:
                solid_boxes.append((min(xs), min(ys), max(xs), max(ys)))
    if not solid_boxes:
        return shapes

    out: list[GraphicShape] = []
    for sh in shapes:
        if (
            not sh.closed
            and sh.fill_type != "outline"
            and len(sh.segments) == 1
            and _is_straight_seg(sh.segments[0])
            and _seg_chord_len(sh.segments[0]) >= 0.5
        ):
            p0, p3 = sh.segments[0].p0, sh.segments[0].p3
            dx, dy = p3[0] - p0[0], p3[1] - p0[1]
            ln = math.hypot(dx, dy)
            ux, uy = dx / ln, dy / ln
            new_p0, new_p3 = p0, p3
            for xmin, ymin, xmax, ymax in solid_boxes:
                # Test p0 extending backward (-u) into solid
                probe0 = (p0[0] - 0.18 * ux, p0[1] - 0.18 * uy)
                if not (xmin <= p0[0] <= xmax and ymin <= p0[1] <= ymax) and (
                    xmin <= probe0[0] <= xmax and ymin <= probe0[1] <= ymax
                ):
                    new_p0 = (p0[0] - 0.25 * ux, p0[1] - 0.25 * uy)
                # Test p3 extending forward (+u) into solid
                probe3 = (p3[0] + 0.18 * ux, p3[1] + 0.18 * uy)
                if not (xmin <= p3[0] <= xmax and ymin <= p3[1] <= ymax) and (
                    xmin <= probe3[0] <= xmax and ymin <= probe3[1] <= ymax
                ):
                    new_p3 = (p3[0] + 0.25 * ux, p3[1] + 0.25 * uy)
            if new_p0 != p0 or new_p3 != p3:
                out.append(
                    GraphicShape(
                        segments=(_line_seg(new_p0, new_p3),),
                        closed=False,
                        stroke_mm=sh.stroke_mm,
                        has_stroke=sh.has_stroke,
                        fill_type=sh.fill_type,
                    )
                )
                continue
        out.append(sh)
    return out


def _refine_miniature_pin_polarity_crosses(shapes: list[GraphicShape]) -> list[GraphicShape]:
    """Render tiny ~0.5mm '+' crosses adjacent to a vertical x=0 lead in crisp fine weight."""
    has_vertical_lead = any(
        not sh.closed
        and len(sh.segments) == 1
        and _is_straight_seg(sh.segments[0])
        and abs(sh.segments[0].p0[0]) <= 1e-3
        and abs(sh.segments[0].p3[0]) <= 1e-3
        and max(sh.segments[0].p0[1], sh.segments[0].p3[1]) >= 2.5
        for sh in shapes
    )
    if not has_vertical_lead:
        return shapes

    short_idxs: list[int] = []
    for idx, sh in enumerate(shapes):
        if (
            not sh.closed
            and sh.fill_type == "none"
            and len(sh.segments) == 1
            and _is_straight_seg(sh.segments[0])
            and 0.40 <= _seg_chord_len(sh.segments[0]) <= 0.65
        ):
            s = sh.segments[0]
            if 0.15 <= min(s.p0[0], s.p3[0]) <= 0.90 and min(s.p0[1], s.p3[1]) >= 2.15:
                short_idxs.append(idx)

    if len(short_idxs) < 2:
        return shapes

    cross_members: set[int] = set()
    for a in range(len(short_idxs)):
        for b in range(a + 1, len(short_idxs)):
            ia, ib = short_idxs[a], short_idxs[b]
            sa, sb = shapes[ia].segments[0], shapes[ib].segments[0]
            ma = (0.5 * (sa.p0[0] + sa.p3[0]), 0.5 * (sa.p0[1] + sa.p3[1]))
            mb = (0.5 * (sb.p0[0] + sb.p3[0]), 0.5 * (sb.p0[1] + sb.p3[1]))
            if math.hypot(ma[0] - mb[0], ma[1] - mb[1]) <= 2e-2:
                cross_members.update((ia, ib))

    if not cross_members:
        return shapes

    out: list[GraphicShape] = []
    for idx, sh in enumerate(shapes):
        if idx in cross_members:
            s = sh.segments[0]
            mx = 0.5 * (s.p0[0] + s.p3[0])
            shift_x = max(0.0, 0.82 - mx)
            out.append(
                _open_poly(
                    [(s.p0[0] + shift_x, s.p0[1]), (s.p3[0] + shift_x, s.p3[1])],
                    stroke_mm=0.127,
                )
            )
        else:
            out.append(sh)
    return out


def _transform_point(pt: Point, *, mirror_x: bool, rotate_deg: float) -> Point:
    x, y = pt
    if mirror_x:
        x = -x
    if rotate_deg:
        rad = math.radians(rotate_deg)
        c, s = math.cos(rad), math.sin(rad)
        x, y = x * c - y * s, x * s + y * c
    return x, y


def _transform_shape(sh: GraphicShape, *, mirror_x: bool, rotate_deg: float) -> GraphicShape:
    segs = tuple(
        CubicSeg(
            _transform_point(seg.p0, mirror_x=mirror_x, rotate_deg=rotate_deg),
            _transform_point(seg.p1, mirror_x=mirror_x, rotate_deg=rotate_deg),
            _transform_point(seg.p2, mirror_x=mirror_x, rotate_deg=rotate_deg),
            _transform_point(seg.p3, mirror_x=mirror_x, rotate_deg=rotate_deg),
        )
        for seg in sh.segments
    )
    return GraphicShape(
        segments=segs,
        closed=sh.closed,
        stroke_mm=sh.stroke_mm,
        has_stroke=sh.has_stroke,
        fill_type=sh.fill_type,
    )


def extract_symbol_shapes(symbol_ast: list[SExpr], spec: SymbolSpec) -> list[GraphicShape]:
    """Extract cleaned vector shapes (in mm, post-orientation) for one KiCad symbol AST."""
    body_shapes: list[GraphicShape] = []
    enclosing_circles: list[tuple[float, float, float]] = []
    deferred_texts: list[tuple[str, Point, float]] = []
    pins: list[list[SExpr]] = []

    for sub in find_children(symbol_ast, "symbol"):
        if len(sub) < 2 or not isinstance(sub[1], str):
            continue
        us = _subsymbol_unit_style(sub[1])
        if us is None:
            continue
        unit, style = us
        if unit not in (0, 1) or style not in (0, 1):
            continue

        for item in sub[2:]:
            if not isinstance(item, list):
                continue
            tag = head_atom(item)
            if tag == "pin":
                pins.append(item)
                continue
            if _is_hidden(item):
                continue

            if tag == "polyline":
                pts_node = find_child(item, "pts")
                if pts_node is None:
                    continue
                stroke_w, has_stroke = _parse_stroke_spec(item)
                fill_t = _parse_fill_type(item)
                segs: list[CubicSeg] = []
                cur: Point | None = None
                first: Point | None = None
                for pt_el in pts_node[1:]:
                    if not isinstance(pt_el, list):
                        continue
                    pt_tag = head_atom(pt_el)
                    if pt_tag == "xy":
                        nxt = (float_arg(pt_el, 1), float_arg(pt_el, 2))
                        if first is None:
                            first = nxt
                        if cur is not None and math.hypot(nxt[0] - cur[0], nxt[1] - cur[1]) > 1e-7:
                            segs.append(_line_seg(cur, nxt))
                        cur = nxt
                    elif pt_tag == "arc":
                        s_node = find_child(pt_el, "start")
                        m_node = find_child(pt_el, "mid")
                        e_node = find_child(pt_el, "end")
                        if s_node and m_node and e_node:
                            p_s = (float_arg(s_node, 1), float_arg(s_node, 2))
                            p_m = (float_arg(m_node, 1), float_arg(m_node, 2))
                            p_e = (float_arg(e_node, 1), float_arg(e_node, 2))
                            if first is None:
                                first = p_s
                            if (
                                cur is not None
                                and math.hypot(p_s[0] - cur[0], p_s[1] - cur[1]) > 1e-7
                            ):
                                segs.append(_line_seg(cur, p_s))
                            segs.extend(three_point_arc_cubics(p_s, p_m, p_e))
                            cur = p_e
                if segs:
                    closed = (
                        first is not None
                        and cur is not None
                        and math.hypot(first[0] - cur[0], first[1] - cur[1]) < 1e-5
                        and len(segs) >= 2
                    )
                    # Complex multi-vertex `fill=background` cutouts (e.g. ESD hand warning triangle)
                    # represent negative-space silhouettes in monochrome glyphs.
                    if fill_t == "background" and len(segs) > 20:
                        fill_t = "outline"
                        has_stroke = False
                        closed = True
                    if fill_t == "outline" and not closed and first is not None and cur is not None:
                        segs.append(_line_seg(cur, first))
                        closed = True
                    body_shapes.append(
                        GraphicShape(
                            segments=tuple(segs),
                            closed=closed,
                            stroke_mm=stroke_w,
                            has_stroke=has_stroke,
                            fill_type=fill_t,
                        )
                    )

            elif tag == "rectangle":
                s_node = find_child(item, "start")
                e_node = find_child(item, "end")
                if s_node is None or e_node is None:
                    continue
                x1, y1 = float_arg(s_node, 1), float_arg(s_node, 2)
                x2, y2 = float_arg(e_node, 1), float_arg(e_node, 2)
                if abs(x2 - x1) < 1e-7 and abs(y2 - y1) < 1e-7:
                    continue
                fill_t = _parse_fill_type(item)
                stroke_w, has_stroke = _parse_stroke_spec(item)
                if spec.strip_background_box and fill_t == "background":
                    continue
                body_shapes.append(
                    _rect_shape(
                        x1, y1, x2, y2, stroke_mm=stroke_w, has_stroke=has_stroke, fill_type=fill_t
                    )
                )

            elif tag == "circle":
                c_node = find_child(item, "center")
                r_node = find_child(item, "radius")
                if c_node is None or r_node is None:
                    continue
                cx, cy = float_arg(c_node, 1), float_arg(c_node, 2)
                r = float_arg(r_node, 1)
                fill_t = _parse_fill_type(item)
                if spec.strip_enclosing_circle and fill_t != "outline" and r >= 2.0:
                    continue
                if fill_t != "outline" and r >= 2.0:
                    enclosing_circles.append((cx, cy, r))
                c_segs = _circle_cubics(cx, cy, r)
                if c_segs:
                    stroke_w, has_stroke = _parse_stroke_spec(item)
                    body_shapes.append(
                        GraphicShape(
                            segments=tuple(c_segs),
                            closed=True,
                            stroke_mm=stroke_w,
                            has_stroke=has_stroke,
                            fill_type=fill_t,
                        )
                    )

            elif tag == "arc":
                s_node = find_child(item, "start")
                m_node = find_child(item, "mid")
                e_node = find_child(item, "end")
                if s_node is None or m_node is None or e_node is None:
                    continue
                p_s = (float_arg(s_node, 1), float_arg(s_node, 2))
                p_m = (float_arg(m_node, 1), float_arg(m_node, 2))
                p_e = (float_arg(e_node, 1), float_arg(e_node, 2))
                fill_t = _parse_fill_type(item)
                a_segs = three_point_arc_cubics(p_s, p_m, p_e)
                closed = fill_t == "outline"
                if closed and a_segs and math.hypot(p_e[0] - p_s[0], p_e[1] - p_s[1]) > 1e-5:
                    a_segs.append(_line_seg(p_e, p_s))
                if a_segs:
                    stroke_w, has_stroke = _parse_stroke_spec(item)
                    body_shapes.append(
                        GraphicShape(
                            segments=tuple(a_segs),
                            closed=closed,
                            stroke_mm=stroke_w,
                            has_stroke=has_stroke,
                            fill_type=fill_t,
                        )
                    )

            elif tag == "bezier":
                pts_node = find_child(item, "pts")
                if pts_node is None:
                    continue
                xy_pts = [
                    (float_arg(el, 1), float_arg(el, 2))
                    for el in pts_node[1:]
                    if isinstance(el, list) and head_atom(el) == "xy"
                ]
                if len(xy_pts) >= 4:
                    fill_t = _parse_fill_type(item)
                    b_segs = [CubicSeg(xy_pts[0], xy_pts[1], xy_pts[2], xy_pts[3])]
                    closed = fill_t == "outline"
                    if (
                        closed
                        and math.hypot(xy_pts[3][0] - xy_pts[0][0], xy_pts[3][1] - xy_pts[0][1])
                        > 1e-5
                    ):
                        b_segs.append(_line_seg(xy_pts[3], xy_pts[0]))
                    stroke_w, has_stroke = _parse_stroke_spec(item)
                    body_shapes.append(
                        GraphicShape(
                            segments=tuple(b_segs),
                            closed=closed,
                            stroke_mm=stroke_w,
                            has_stroke=has_stroke,
                            fill_type=fill_t,
                        )
                    )

            elif tag == "text" and len(item) >= 2 and isinstance(item[1], str):
                txt_val = item[1].strip()
                if not txt_val or txt_val in spec.omit_texts:
                    continue
                at_node = find_child(item, "at")
                if at_node is None or len(at_node) < 3:
                    continue
                tx, ty = float_arg(at_node, 1), float_arg(at_node, 2)
                cap_h = 1.27
                eff = find_child(item, "effects")
                if eff is not None:
                    fnt = find_child(eff, "font")
                    if fnt is not None:
                        sz = find_child(fnt, "size")
                        if sz is not None and len(sz) >= 3:
                            cap_h = float_arg(sz, 2)
                if txt_val == "+" and abs(tx) < 1e-4 and 1.75 <= ty <= 2.1:
                    ty = 1.62
                deferred_texts.append((txt_val, (tx, ty), cap_h * 0.78))

    body_shapes = _bridge_wires_near_solids(body_shapes)
    body_pts = _sample_shape_points(body_shapes)
    heavy_pts = _sample_heavy_points(body_shapes)
    pin_shapes: list[GraphicShape] = []
    pending_line_pins: list[tuple[Point, Point, float]] = []

    for pin in pins:
        if _is_hidden(pin) or len(pin) < 3:
            continue
        elec_type = pin[1].value if hasattr(pin[1], "value") else str(pin[1])
        pin_style = pin[2].value if hasattr(pin[2], "value") else str(pin[2])
        if spec.omit_power_pins and elec_type in ("power_in", "free", "unconnected", "no_connect"):
            continue

        at_node = find_child(pin, "at")
        len_node = find_child(pin, "length")
        if at_node is None or len_node is None:
            continue
        px, py = float_arg(at_node, 1), float_arg(at_node, 2)
        p_ang = float_arg(at_node, 3) if len(at_node) >= 4 else 0.0
        if abs(p_ang) > 360.0:
            p_ang /= 10.0
        p_len = float_arg(len_node, 1)
        if p_len <= 1e-6:
            continue

        rad = math.radians(p_ang)
        dx, dy = math.cos(rad), math.sin(rad)  # inward toward symbol body
        ox, oy = -dx, -dy  # outward toward external wire
        ix, iy = px + p_len * dx, py + p_len * dy  # inner body anchor

        # Seat pins that KiCad anchored to the outer edge of a 0.508mm heavy plate onto its centerline
        if heavy_pts:
            for hx, hy in heavy_pts:
                fwd = (hx - ix) * dx + (hy - iy) * dy
                perp = abs((hx - ix) * (-dy) + (hy - iy) * dx)
                if 0.08 <= fwd <= 0.32 and perp <= 0.15:
                    ix, iy = ix + fwd * dx, iy + fwd * dy
                    break

        if spec.input_polarity_marks:
            name_node = find_child(pin, "name")
            pin_name = (
                name_node[1]
                if name_node and len(name_node) >= 2 and isinstance(name_node[1], str)
                else ""
            )
            if pin_name in ("+", "-"):
                mx, my = ix + 1.35 * dx, iy + 1.35 * dy
                for stroke_pts in layout_text_polylines(pin_name, cx=mx, cy=my, cap_height=1.15):
                    if len(stroke_pts) >= 2:
                        pin_shapes.append(_open_poly(stroke_pts))

        if pin_style == "inverted":
            r_b = INVERTED_BUBBLE_RADIUS_MM
            bcx, bcy = ix + r_b * ox, iy + r_b * oy
            pin_shapes.append(_circle_shape(bcx, bcy, r_b, stroke_mm=0.254))
            if spec.stub_mm > 0:
                rem = max(0.0, p_len - 2.0 * r_b)
                stub = min(rem, spec.stub_mm)
                if stub > 1e-5:
                    sx, sy = ix + 2.0 * r_b * ox, iy + 2.0 * r_b * oy
                    ex, ey = sx + stub * ox, sy + stub * oy
                    pin_shapes.append(_open_poly([(sx, sy), (ex, ey)]))
        else:
            if spec.stub_mm <= 0:
                continue
            inner_proj = ix * ox + iy * oy
            at_proj = px * ox + py * oy
            corridor_proj = inner_proj
            for bx, by in body_pts:
                vx, vy = bx - ix, by - iy
                perp = abs(vx * (-oy) + vy * ox)
                if perp <= 0.55:
                    corridor_proj = max(corridor_proj, bx * ox + by * oy)
            if enclosing_circles:
                circle_exit_proj: float | None = None
                for ccx, ccy, cr in enclosing_circles:
                    rx, ry = ix - ccx, iy - ccy
                    b_coef = rx * ox + ry * oy
                    c_coef = rx * rx + ry * ry - cr * cr
                    disc = b_coef * b_coef - c_coef
                    if disc >= 0.0:
                        t_exit = -b_coef + math.sqrt(disc)
                        if t_exit >= -0.25:
                            cand = inner_proj + max(0.0, t_exit)
                            circle_exit_proj = (
                                cand if circle_exit_proj is None else max(circle_exit_proj, cand)
                            )
                if circle_exit_proj is not None:
                    outer_proj = min(at_proj, max(corridor_proj, circle_exit_proj + spec.stub_mm))
                else:
                    outer_proj = min(at_proj, corridor_proj + spec.stub_mm)
            else:
                outer_proj = min(at_proj, corridor_proj + spec.stub_mm)
            pending_line_pins.append(((ix, iy), (ox, oy), outer_proj))

    # Symmetrize opposing colinear pins that have mirror-image inner anchors around (0, 0)
    resolved_outer = [op for _, _, op in pending_line_pins]
    for i in range(len(pending_line_pins)):
        (ix_a, iy_a), (ox_a, oy_a), _ = pending_line_pins[i]
        for j in range(i + 1, len(pending_line_pins)):
            (ix_b, iy_b), (ox_b, oy_b), _ = pending_line_pins[j]
            if (
                ox_a * ox_b + oy_a * oy_b <= -0.999
                and abs(ix_a + ix_b) <= 1e-3
                and abs(iy_a + iy_b) <= 1e-3
            ):
                shared = max(resolved_outer[i], resolved_outer[j])
                resolved_outer[i] = shared
                resolved_outer[j] = shared

    for ((ix, iy), (ox, oy), _), outer_proj in zip(pending_line_pins, resolved_outer, strict=True):
        inner_proj = ix * ox + iy * oy
        span = outer_proj - inner_proj
        if span > 1e-5:
            ex, ey = ix + span * ox, iy + span * oy
            pin_shapes.append(_open_poly([(ix, iy), (ex, ey)]))

    combined_pre = _refine_miniature_pin_polarity_crosses([*body_shapes, *pin_shapes])
    all_shapes = [
        _transform_shape(sh, mirror_x=spec.mirror_x, rotate_deg=spec.rotate_deg)
        for sh in combined_pre
    ]
    for txt_val, orig_pt, cap_h in deferred_texts:
        ux, uy = _transform_point(orig_pt, mirror_x=spec.mirror_x, rotate_deg=spec.rotate_deg)
        txt_stroke = 0.127 if cap_h <= 1.05 else 0.0
        for stroke_pts in layout_text_polylines(txt_val, cx=ux, cy=uy, cap_height=cap_h):
            if len(stroke_pts) >= 2:
                all_shapes.append(_open_poly(stroke_pts, stroke_mm=txt_stroke))

    if not all_shapes:
        raise SExprError(f"{spec.id}: extracted zero graphic shapes from {spec.library}:{spec.symbol}")
    return all_shapes


class _PointSnapper:
    """Cluster nearby coordinates within `tol` mm to exact canonical vertices."""

    def __init__(self, tol: float = SNAP_TOL_MM) -> None:
        self._tol = tol
        self._canon: list[Point] = []

    def snap(self, pt: Point) -> Point:
        px, py = pt
        for cx, cy in self._canon:
            if (
                abs(px - cx) <= self._tol
                and abs(py - cy) <= self._tol
                and math.hypot(px - cx, py - cy) <= self._tol
            ):
                return (cx, cy)
        c = (round(px, 6), round(py, 6))
        self._canon.append(c)
        return c

    def snap_seg(self, seg: CubicSeg) -> CubicSeg | None:
        p0 = self.snap(seg.p0)
        p3 = self.snap(seg.p3)
        if _is_straight_seg(seg):
            if math.hypot(p3[0] - p0[0], p3[1] - p0[1]) <= 1e-6:
                return None
            return _line_seg(p0, p3)
        return CubicSeg(p0, seg.p1, seg.p2, p3)


def _polygon_signed_area(segs: tuple[CubicSeg, ...]) -> float:
    area = 0.0
    for s in segs:
        area += s.p0[0] * s.p3[1] - s.p3[0] * s.p0[1]
    return 0.5 * area


def _dist_point_to_line_seg(pt: Point, a: Point, b: Point) -> float:
    vx, vy = b[0] - a[0], b[1] - a[1]
    l2 = vx * vx + vy * vy
    if l2 <= 1e-12:
        return math.hypot(pt[0] - a[0], pt[1] - a[1])
    t = max(0.0, min(1.0, ((pt[0] - a[0]) * vx + (pt[1] - a[1]) * vy) / l2))
    proj_x = a[0] + t * vx
    proj_y = a[1] + t * vy
    return math.hypot(pt[0] - proj_x, pt[1] - proj_y)


def _normalize_triangles_and_fills(
    shapes: list[GraphicShape], spec: SymbolSpec, snapper: _PointSnapper
) -> list[GraphicShape]:
    """Snap coordinates, fix degenerate outline fills, close bar-backed triangles, and fill US diodes."""
    snapped_shapes: list[GraphicShape] = []
    for sh in shapes:
        s_segs = [ns for seg in sh.segments if (ns := snapper.snap_seg(seg)) is not None]
        if not s_segs:
            continue
        closed = sh.closed and (len(s_segs) >= 2 or not _is_straight_seg(s_segs[0]))
        if (
            sh.fill_type == "outline"
            and all(_is_straight_seg(s) for s in s_segs)
            and abs(_polygon_signed_area(tuple(s_segs))) < 1e-4
        ):
            snapped_shapes.append(
                GraphicShape(
                    segments=tuple(s_segs),
                    closed=False,
                    stroke_mm=sh.stroke_mm,
                    has_stroke=True,
                    fill_type="none",
                )
            )
            continue
        snapped_shapes.append(
            GraphicShape(
                segments=tuple(s_segs),
                closed=closed,
                stroke_mm=sh.stroke_mm,
                has_stroke=sh.has_stroke,
                fill_type=sh.fill_type,
            )
        )

    straight_bars: list[tuple[Point, Point]] = []
    for sh in snapped_shapes:
        if (
            not sh.closed
            and sh.fill_type != "outline"
            and len(sh.segments) == 1
            and _is_straight_seg(sh.segments[0])
        ):
            a, b = sh.segments[0].p0, sh.segments[0].p3
            if math.hypot(b[0] - a[0], b[1] - a[1]) >= 0.6:
                straight_bars.append((a, b))

    closed_upgraded: list[GraphicShape] = []
    for sh in snapped_shapes:
        if (
            not sh.closed
            and sh.fill_type == "none"
            and len(sh.segments) == 2
            and all(_is_straight_seg(s) for s in sh.segments)
            and sh.segments[0].p3 == sh.segments[1].p0
        ):
            p_a = sh.segments[0].p0
            p_c = sh.segments[1].p3
            base_len = math.hypot(p_c[0] - p_a[0], p_c[1] - p_a[1])
            tri_segs = (sh.segments[0], sh.segments[1], _line_seg(p_c, p_a))
            if (
                base_len >= 0.8
                and abs(_polygon_signed_area(tri_segs)) >= 0.2
                and any(
                    _dist_point_to_line_seg(p_a, ba, bb) <= 5e-3
                    and _dist_point_to_line_seg(p_c, ba, bb) <= 5e-3
                    for ba, bb in straight_bars
                )
            ):
                closed_upgraded.append(
                    GraphicShape(
                        segments=tri_segs,
                        closed=True,
                        stroke_mm=sh.stroke_mm,
                        has_stroke=sh.has_stroke,
                        fill_type="none",
                    )
                )
                continue
        closed_upgraded.append(sh)

    if not spec.fill_diode_triangles:
        return closed_upgraded

    all_straight_segs: list[tuple[Point, Point]] = []
    for sh in closed_upgraded:
        if not sh.closed and sh.fill_type != "outline":
            for s in sh.segments:
                if _is_straight_seg(s) and _seg_chord_len(s) >= 0.5:
                    all_straight_segs.append((s.p0, s.p3))

    promoted: list[GraphicShape] = []
    for sh in closed_upgraded:
        if (
            sh.closed
            and sh.fill_type == "none"
            and len(sh.segments) == 3
            and all(_is_straight_seg(s) for s in sh.segments)
        ):
            area = abs(_polygon_signed_area(sh.segments))
            verts = [sh.segments[0].p0, sh.segments[1].p0, sh.segments[2].p0]
            max_side = max(_seg_chord_len(s) for s in sh.segments)
            if 0.12 <= area <= 5.0 and max_side <= 4.2:
                is_diode = False
                for i in range(3):
                    apex = verts[i]
                    b0, b1 = verts[(i + 1) % 3], verts[(i + 2) % 3]
                    bdx, bdy = b1[0] - b0[0], b1[1] - b0[1]
                    blen = math.hypot(bdx, bdy)
                    if blen <= 1e-6:
                        continue
                    for sa, sb in all_straight_segs:
                        sdx, sdy = sb[0] - sa[0], sb[1] - sa[1]
                        slen = math.hypot(sdx, sdy)
                        if slen <= 1e-6:
                            continue
                        cos_par = abs((bdx * sdx + bdy * sdy) / (blen * slen))
                        if cos_par >= 0.94 and _dist_point_to_line_seg(apex, sa, sb) <= 2e-2:
                            is_diode = True
                            break
                    if is_diode:
                        break
                if is_diode:
                    promoted.append(
                        GraphicShape(
                            segments=sh.segments,
                            closed=True,
                            stroke_mm=0.0,
                            has_stroke=False,
                            fill_type="outline",
                        )
                    )
                    continue
        promoted.append(sh)
    return promoted


def _stroke_bucket(stroke_mm: float) -> str:
    if 0.0 < stroke_mm <= 0.135:
        return "fine"
    if stroke_mm >= 0.42:
        return "heavy"
    return "wire"


def _merge_colinear_lines(
    lines: list[tuple[Point, Point]], tol: float = 1.5e-3
) -> list[tuple[Point, Point]]:
    """Merge overlapping or endpoint-touching colinear straight segments (never across gaps)."""
    remaining = list(lines)
    merged_any = True
    while merged_any:
        merged_any = False
        n = len(remaining)
        for i in range(n):
            a1, b1 = remaining[i]
            dx1, dy1 = b1[0] - a1[0], b1[1] - a1[1]
            len1 = math.hypot(dx1, dy1)
            if len1 <= 1e-7:
                continue
            ux, uy = dx1 / len1, dy1 / len1
            for j in range(i + 1, n):
                a2, b2 = remaining[j]
                dx2, dy2 = b2[0] - a2[0], b2[1] - a2[1]
                len2 = math.hypot(dx2, dy2)
                if len2 <= 1e-7:
                    continue
                if abs(dx1 * dy2 - dy1 * dx2) / (len1 * len2) > 2e-3:
                    continue
                perp_a = abs((a2[0] - a1[0]) * (-uy) + (a2[1] - a1[1]) * ux)
                perp_b = abs((b2[0] - a1[0]) * (-uy) + (b2[1] - a1[1]) * ux)
                if perp_a > tol or perp_b > tol:
                    continue
                t2a = (a2[0] - a1[0]) * ux + (a2[1] - a1[1]) * uy
                t2b = (b2[0] - a1[0]) * ux + (b2[1] - a1[1]) * uy
                lo2, hi2 = min(t2a, t2b), max(t2a, t2b)
                if max(0.0, lo2) <= min(len1, hi2) + tol:
                    lo = min(0.0, lo2)
                    hi = max(len1, hi2)
                    p_lo = (a1[0] + lo * ux, a1[1] + lo * uy)
                    p_hi = (a1[0] + hi * ux, a1[1] + hi * uy)
                    remaining[i] = (p_lo, p_hi)
                    remaining.pop(j)
                    merged_any = True
                    break
            if merged_any:
                break
    return remaining


def _seg_tangent_outward_from_vertex(seg_chain: tuple[CubicSeg, ...], at_start: bool) -> Point:
    if at_start:
        s = seg_chain[0]
        dx = s.p1[0] - s.p0[0]
        dy = s.p1[1] - s.p0[1]
        if math.hypot(dx, dy) <= 1e-7:
            dx, dy = s.p3[0] - s.p0[0], s.p3[1] - s.p0[1]
    else:
        s = seg_chain[-1]
        dx = s.p2[0] - s.p3[0]
        dy = s.p2[1] - s.p3[1]
        if math.hypot(dx, dy) <= 1e-7:
            dx, dy = s.p0[0] - s.p3[0], s.p0[1] - s.p3[1]
    norm = math.hypot(dx, dy)
    return (dx / norm, dy / norm) if norm > 1e-9 else (1.0, 0.0)


def _weld_open_chains(
    raw_chains: list[tuple[CubicSeg, ...]],
    *,
    stroke_mm_equiv: float,
    snapper: _PointSnapper,
) -> list[tuple[tuple[CubicSeg, ...], bool]]:
    """Weld elementary open chains: extract mitered V-arrowheads, merge colinear, and chain corners."""
    straight_pairs: list[tuple[Point, Point]] = []
    curved_chains: list[tuple[CubicSeg, ...]] = []

    for ch in raw_chains:
        if all(_is_straight_seg(s) for s in ch):
            for s in ch:
                if _seg_chord_len(s) > 1e-6:
                    straight_pairs.append((snapper.snap(s.p0), snapper.snap(s.p3)))
        else:
            curved_chains.append(ch)

    merged_lines = _merge_colinear_lines(straight_pairs)
    items: list[tuple[CubicSeg, ...]] = [
        (_line_seg(snapper.snap(a), snapper.snap(b)),)
        for a, b in merged_lines
        if math.hypot(b[0] - a[0], b[1] - a[1]) > 1e-6
    ] + curved_chains

    locked_results: list[tuple[tuple[CubicSeg, ...], bool]] = []
    used: set[int] = set()

    inc_by_pt: dict[Point, list[tuple[int, bool]]] = defaultdict(list)
    for idx, ch in enumerate(items):
        p_s, p_e = ch[0].p0, ch[-1].p3
        if p_s != p_e:
            inc_by_pt[p_s].append((idx, True))
            inc_by_pt[p_e].append((idx, False))

    for v_pt, incidences in list(inc_by_pt.items()):
        active = [(i, st) for i, st in incidences if i not in used]
        if len(active) < 3:
            continue
        short_wings: list[tuple[int, bool, float, Point, Point]] = []
        for idx, at_start in active:
            ch = items[idx]
            if len(ch) == 1 and _is_straight_seg(ch[0]):
                ln = _seg_chord_len(ch[0])
                other = ch[0].p3 if at_start else ch[0].p0
                other_deg = len([x for x in inc_by_pt[other] if x[0] not in used])
                if 0.30 <= ln <= 2.25 and other_deg == 1:
                    u = _seg_tangent_outward_from_vertex(ch, at_start)
                    short_wings.append((idx, at_start, ln, u, other))
        if len(short_wings) < 2:
            continue

        matched_v = False
        for a_i in range(len(short_wings)):
            for b_i in range(a_i + 1, len(short_wings)):
                id1, _, l1, u1, w1_end = short_wings[a_i]
                id2, _, l2, u2, w2_end = short_wings[b_i]
                if abs(l1 - l2) > 0.35 * max(l1, l2):
                    continue
                dot_w = max(-1.0, min(1.0, u1[0] * u2[0] + u1[1] * u2[1]))
                ang_w = math.degrees(math.acos(dot_w))
                if not (25.0 <= ang_w <= 118.0):
                    continue
                bx, by = u1[0] + u2[0], u1[1] + u2[1]
                bn = math.hypot(bx, by)
                if bn <= 1e-6:
                    continue
                bx, by = bx / bn, by / bn
                shaft_cand: tuple[int, bool] | None = None
                for s_idx, s_at_start in active:
                    if s_idx in (id1, id2):
                        continue
                    us = _seg_tangent_outward_from_vertex(items[s_idx], s_at_start)
                    dot_s = max(-1.0, min(1.0, us[0] * bx + us[1] * by))
                    if math.degrees(math.acos(dot_s)) <= 26.0:
                        shaft_cand = (s_idx, s_at_start)
                        break
                if shaft_cand is None:
                    continue

                used.add(id1)
                used.add(id2)
                locked_results.append(((_line_seg(w1_end, v_pt), _line_seg(v_pt, w2_end)), False))

                s_idx, s_at_start = shaft_cand
                s_ch = items[s_idx]
                if len(s_ch) == 1 and _is_straight_seg(s_ch[0]):
                    s_len = _seg_chord_len(s_ch[0])
                    retract = min(0.35 * stroke_mm_equiv, 0.35 * s_len)
                    us = _seg_tangent_outward_from_vertex(s_ch, s_at_start)
                    new_v = (v_pt[0] + retract * us[0], v_pt[1] + retract * us[1])
                    if s_at_start:
                        items[s_idx] = (_line_seg(new_v, s_ch[0].p3),)
                    else:
                        items[s_idx] = (_line_seg(s_ch[0].p0, new_v),)
                matched_v = True
                break
            if matched_v:
                break

    pool: list[list[CubicSeg]] = [list(ch) for i, ch in enumerate(items) if i not in used]

    def _orient_ending_at(segs: list[CubicSeg], pt: Point) -> list[CubicSeg]:
        if segs[-1].p3 == pt:
            return segs
        return [_reverse_seg(s) for s in reversed(segs)]

    def _orient_starting_at(segs: list[CubicSeg], pt: Point) -> list[CubicSeg]:
        if segs[0].p0 == pt:
            return segs
        return [_reverse_seg(s) for s in reversed(segs)]

    welded = True
    while welded:
        welded = False
        ep_map: dict[Point, list[tuple[int, bool]]] = defaultdict(list)
        for i, segs in enumerate(pool):
            p0, pn = segs[0].p0, segs[-1].p3
            if p0 == pn:
                continue
            ep_map[p0].append((i, True))
            ep_map[pn].append((i, False))

        target_pair: tuple[Point, int, int] | None = None
        for pt, inc in ep_map.items():
            if len(inc) == 2 and inc[0][0] != inc[1][0]:
                target_pair = (pt, inc[0][0], inc[1][0])
                break

        if target_pair is None:
            best_score = -2.0
            for pt, inc in ep_map.items():
                if len(inc) < 3:
                    continue
                for a in range(len(inc)):
                    for b in range(a + 1, len(inc)):
                        ia, sa = inc[a]
                        ib, sb = inc[b]
                        if ia == ib:
                            continue
                        ua = _seg_tangent_outward_from_vertex(tuple(pool[ia]), sa)
                        ub = _seg_tangent_outward_from_vertex(tuple(pool[ib]), sb)
                        dot = ua[0] * ub[0] + ua[1] * ub[1]
                        if dot <= 0.25:
                            score = -dot
                            if score > best_score:
                                best_score = score
                                target_pair = (pt, ia, ib)

        if target_pair is not None:
            pt, ia, ib = target_pair
            if ia > ib:
                ia, ib = ib, ia
            seg_b = pool.pop(ib)
            seg_a = pool.pop(ia)
            joined = _orient_ending_at(seg_a, pt) + _orient_starting_at(seg_b, pt)
            pool.append(joined)
            welded = True

    out: list[tuple[tuple[CubicSeg, ...], bool]] = list(locked_results)
    for segs in pool:
        is_closed = math.hypot(
            segs[0].p0[0] - segs[-1].p3[0], segs[0].p0[1] - segs[-1].p3[1]
        ) <= SNAP_TOL_MM and (len(segs) >= 2 or not _is_straight_seg(segs[0]))
        out.append((tuple(segs), is_closed))
    return out


def _sample_curve_points(shapes: list[GraphicShape]) -> list[Point]:
    pts: list[Point] = []
    for sh in shapes:
        if sh.fill_type == "outline":
            continue
        for s in sh.segments:
            if not _is_straight_seg(s):
                for k in range(17):
                    t = k / 16.0
                    mt = 1.0 - t
                    x = (
                        mt**3 * s.p0[0]
                        + 3 * mt**2 * t * s.p1[0]
                        + 3 * mt * t**2 * s.p2[0]
                        + t**3 * s.p3[0]
                    )
                    y = (
                        mt**3 * s.p0[1]
                        + 3 * mt**2 * t * s.p1[1]
                        + 3 * mt * t**2 * s.p2[1]
                        + t**3 * s.p3[1]
                    )
                    pts.append((x, y))
    return pts


def _seat_endpoints_on_curves(
    chains: list[tuple[tuple[CubicSeg, ...], bool]],
    curve_pts: list[Point],
    *,
    seat_mm: float,
) -> list[tuple[tuple[CubicSeg, ...], bool]]:
    if not curve_pts or seat_mm <= 0:
        return chains

    def _near_curve(pt: Point) -> bool:
        return any(math.hypot(pt[0] - cx, pt[1] - cy) <= 2.5e-2 for cx, cy in curve_pts)

    adjusted: list[tuple[tuple[CubicSeg, ...], bool]] = []
    for segs, is_closed in chains:
        if is_closed or not segs:
            adjusted.append((segs, is_closed))
            continue
        lst = list(segs)
        if (
            _is_straight_seg(lst[0])
            and _seg_chord_len(lst[0]) > 2.5 * seat_mm
            and _near_curve(lst[0].p0)
        ):
            u = _seg_tangent_outward_from_vertex((lst[0],), True)
            new_p0 = (lst[0].p0[0] - seat_mm * u[0], lst[0].p0[1] - seat_mm * u[1])
            lst[0] = _line_seg(new_p0, lst[0].p3)
        if (
            _is_straight_seg(lst[-1])
            and _seg_chord_len(lst[-1]) > 2.5 * seat_mm
            and _near_curve(lst[-1].p3)
        ):
            u = _seg_tangent_outward_from_vertex((lst[-1],), False)
            new_p3 = (lst[-1].p3[0] - seat_mm * u[0], lst[-1].p3[1] - seat_mm * u[1])
            lst[-1] = _line_seg(lst[-1].p0, new_p3)
        adjusted.append((tuple(lst), is_closed))
    return adjusted


def _union_into(acc: pathops.Path | None, part: pathops.Path) -> pathops.Path:
    part.convertConicsToQuads()
    part.simplify(fix_winding=True)
    if acc is None:
        return part
    return pathops.op(acc, part, pathops.PathOp.UNION, fix_winding=True)


def _path_to_ttglyph(path: pathops.Path) -> Glyph:
    path.convertConicsToQuads()
    path.simplify(fix_winding=True)
    tt_pen = TTGlyphPen(None)
    cu2qu = Cu2QuPen(tt_pen, max_err=0.75, reverse_direction=True)
    path.draw(cu2qu)
    glyph = tt_pen.glyph()
    if glyph.numberOfContours > 0:
        area_pen = AreaPen()
        glyph.draw(area_pen, None)
        if area_pen.value >= 0:
            raise ValueError(f"unexpected positive net TrueType area ({area_pen.value})")
    return glyph


def build_symbol_ttglyph(symbol_ast: list[SExpr], spec: SymbolSpec) -> tuple[Glyph, int]:
    """Compile a KiCad symbol AST into a crisp TrueType `Glyph` and its left sidebearing."""
    raw_shapes = extract_symbol_shapes(symbol_ast, spec)
    snapper = _PointSnapper(SNAP_TOL_MM)
    shapes = _normalize_triangles_and_fills(raw_shapes, spec, snapper)

    pts = _sample_shape_points(shapes)
    min_x = min(p[0] for p in pts)
    max_x = max(p[0] for p in pts)
    min_y = min(p[1] for p in pts)
    max_y = max(p[1] for p in pts)

    span_x = max(1e-3, max_x - min_x)
    span_y = max(1e-3, max_y - min_y)
    span_mm = max(span_x, span_y)
    scale = min(MAX_UNITS_PER_MM, TARGET_BOX_UNITS / span_mm)

    mid_x = 0.5 * (min_x + max_x)
    mid_y = 0.5 * (min_y + max_y)
    cx_font = SYMBOL_ADVANCE / 2.0
    cy_font = float(Y_CENTER)

    def to_font(pt: Point) -> Point:
        return ((pt[0] - mid_x) * scale + cx_font, (pt[1] - mid_y) * scale + cy_font)

    w_wire = max(25.0, min(40.0, 0.195 * scale))
    w_fine = max(17.0, 0.64 * w_wire)
    w_heavy = min(74.0, 1.85 * w_wire)
    bucket_widths = {"fine": w_fine, "wire": w_wire, "heavy": w_heavy}

    solid_fills: list[GraphicShape] = []
    closed_strokes: list[tuple[GraphicShape, str]] = []
    hollow_triangle_cutouts: list[GraphicShape] = []
    open_by_bucket: dict[str, list[tuple[CubicSeg, ...]]] = defaultdict(list)

    all_open_lines = [
        (s.p0, s.p3)
        for sh in shapes
        if not sh.closed and sh.fill_type != "outline"
        for s in sh.segments
        if _is_straight_seg(s)
    ]

    for sh in shapes:
        if not sh.segments:
            continue
        if sh.fill_type == "outline":
            solid_fills.append(sh)
            continue
        if not sh.has_stroke:
            continue
        bkt = _stroke_bucket(sh.stroke_mm)
        if sh.closed:
            closed_strokes.append((sh, bkt))
            if (
                not spec.fill_diode_triangles
                and len(sh.segments) == 3
                and all(_is_straight_seg(s) for s in sh.segments)
                and max(_seg_chord_len(s) for s in sh.segments) <= 4.2
            ):
                cx_t = sum(s.p0[0] for s in sh.segments) / 3.0
                cy_t = sum(s.p0[1] for s in sh.segments) / 3.0
                if any(
                    _dist_point_to_line_seg((cx_t, cy_t), la, lb) <= 0.15
                    for la, lb in all_open_lines
                ):
                    hollow_triangle_cutouts.append(sh)
        else:
            open_by_bucket[bkt].append(sh.segments)

    curve_pts = _sample_curve_points(shapes)

    def _segs_to_font_path(segs: tuple[CubicSeg, ...], closed: bool) -> pathops.Path:
        p = pathops.Path()
        p.moveTo(*to_font(segs[0].p0))
        for seg in segs:
            if _is_straight_seg(seg):
                p.lineTo(*to_font(seg.p3))
            else:
                p.cubicTo(*to_font(seg.p1), *to_font(seg.p2), *to_font(seg.p3))
        if closed:
            p.close()
        return p

    wires_acc: pathops.Path | None = None
    for bkt in ("fine", "wire", "heavy"):
        raw_list = open_by_bucket.get(bkt)
        if not raw_list:
            continue
        sw = bucket_widths[bkt]
        sw_mm = sw / scale
        welded = _weld_open_chains(raw_list, stroke_mm_equiv=sw_mm, snapper=snapper)
        seated = _seat_endpoints_on_curves(welded, curve_pts, seat_mm=0.22 * sw_mm)
        for segs, is_closed in seated:
            sub = _segs_to_font_path(segs, is_closed)
            sub.stroke(sw, pathops.LineCap.BUTT_CAP, pathops.LineJoin.MITER_JOIN, MITER_LIMIT)
            wires_acc = _union_into(wires_acc, sub)

    if wires_acc is not None and hollow_triangle_cutouts:
        for tri in hollow_triangle_cutouts:
            cut = _segs_to_font_path(tri.segments, True)
            cut.convertConicsToQuads()
            cut.simplify(fix_winding=True)
            wires_acc = pathops.op(wires_acc, cut, pathops.PathOp.DIFFERENCE, fix_winding=True)

    final_acc: pathops.Path | None = wires_acc
    for sh, bkt in closed_strokes:
        sw = bucket_widths[bkt]
        sub = _segs_to_font_path(sh.segments, True)
        sub.stroke(sw, pathops.LineCap.BUTT_CAP, pathops.LineJoin.MITER_JOIN, MITER_LIMIT)
        final_acc = _union_into(final_acc, sub)

    for sh in solid_fills:
        fill_p = _segs_to_font_path(sh.segments, True)
        final_acc = _union_into(final_acc, fill_p)

    combined = final_acc if final_acc is not None else pathops.Path()
    glyph = _path_to_ttglyph(combined)
    glyph.recalcBounds(None)
    lsb = int(glyph.xMin) if glyph.numberOfContours > 0 else 0
    return glyph, lsb


def build_lettering_ttglyph(stroke_glyph: StrokeGlyph) -> tuple[Glyph, int, int]:
    """Compile an ASCII/technical StrokeGlyph into `(Glyph, advance_width, lsb)`."""
    cap_units = 1220.0
    sidebearing = 110.0
    stroke_w = 56.0

    advance = max(420, round(stroke_glyph.width * cap_units + 2.0 * sidebearing))
    if not stroke_glyph.polylines:
        return TTGlyphPen(None).glyph(), advance, 0

    acc: pathops.Path | None = None
    for poly in stroke_glyph.polylines:
        if not poly:
            continue
        pts_f = [(sidebearing + gx * cap_units, gy * cap_units) for gx, gy in poly]
        if len(pts_f) <= 2:
            span = math.hypot(pts_f[-1][0] - pts_f[0][0], pts_f[-1][1] - pts_f[0][1])
            if span <= 85.0:
                mx = 0.5 * (pts_f[0][0] + pts_f[-1][0])
                my = 0.5 * (pts_f[0][1] + pts_f[-1][1])
                half = 0.56 * stroke_w
                dot = pathops.Path()
                dot.moveTo(mx - half, my - half)
                dot.lineTo(mx + half, my - half)
                dot.lineTo(mx + half, my + half)
                dot.lineTo(mx - half, my + half)
                dot.close()
                acc = _union_into(acc, dot)
                continue

        closed = (
            len(pts_f) >= 4
            and math.hypot(pts_f[0][0] - pts_f[-1][0], pts_f[0][1] - pts_f[-1][1]) <= 2.0
        )
        sub = pathops.Path()
        sub.moveTo(*pts_f[0])
        for px, py in (pts_f[1:-1] if closed else pts_f[1:]):
            sub.lineTo(px, py)
        if closed:
            sub.close()
        sub.stroke(stroke_w, pathops.LineCap.BUTT_CAP, pathops.LineJoin.MITER_JOIN, MITER_LIMIT)
        acc = _union_into(acc, sub)

    combined = acc if acc is not None else pathops.Path()
    glyph = _path_to_ttglyph(combined)
    glyph.recalcBounds(None)
    lsb = int(glyph.xMin) if glyph.numberOfContours > 0 else 0
    return glyph, advance, lsb


def build_notdef_ttglyph() -> tuple[Glyph, int, int]:
    """Build a standard `.notdef` rectangular frame glyph."""
    outer = pathops.Path()
    outer.moveTo(180, 0)
    outer.lineTo(1020, 0)
    outer.lineTo(1020, 1280)
    outer.lineTo(180, 1280)
    outer.close()
    outer.stroke(56.0, pathops.LineCap.BUTT_CAP, pathops.LineJoin.MITER_JOIN, MITER_LIMIT)
    glyph = _path_to_ttglyph(outer)
    glyph.recalcBounds(None)
    return glyph, 1200, int(glyph.xMin)
