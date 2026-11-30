# SPDX-License-Identifier: MPL-2.0
"""구조 기초(W2 스물아홉 번째 PR, STR-05)의 순수 형상: 독립 기초(Isolated)·줄 기초(Strip, Revit 의 Wall Foundation).

이 모듈은 ifcopenshell·그래프를 import 하지 않는다. 호스트(기둥·벽)에서 읽은 값을 받아 평면 다각형을 만든다.
호스트를 읽는 일(기둥 위치·벽 축선·조인 정리)은 queries.foundation_geom 이 하고, 값은 모두 결정적이다(삼각함수는 solids.sincos_deg).

형상 규약
  독립 기초 = 가로(width, 기둥 방향 x)·세로(length, 기둥 방향 y)의 직사각형을 기둥 중심 + 편심 ecc(기둥 좌표계)에 놓고 기둥 회전만큼 돌린다.
  줄 기초   = 벽 축선을 따라 폭(width) 띠. 벽 중심 기준 편심 ecc(진행 방향 왼쪽이 +). 끝 연장 ext = [시작, 끝] mm.
  윗면 높이 = 호스트의 밑(기둥 밑면·벽 밑면, 호스트가 없으면 레벨) + top_offset(기본 0: 호스트 밑면이 기초 윗면에 닿는다). 아래로 thickness.
"""
from __future__ import annotations

from math import isfinite

from dobim_core import solids as SO

FORMS = ("isolated", "strip")
DIM_MIN, DIM_MAX = 100.0, 30000.0          # 폭·길이(mm)
THICK_MIN, THICK_MAX = 50.0, 10000.0       # 두께(mm)
ECC_MAX = 10000.0                           # 편심(mm)
TOP_MAX = 20000.0                           # 윗면 높이 보정(mm)
EXT_MAX = 10000.0                           # 줄 기초 끝 연장(mm)
COORD_MAX = 1e7                             # 자유 독립 기초 중심 좌표
TYPES_MAX = 1000                            # 프로젝트의 기초 유형 수 상한
STRIP_FACETS_MAX = 64                       # 곡선 벽 줄 기초를 나누는 현의 수 상한


def _num(v) -> bool:
    return type(v) in (int, float) and isfinite(v)


def dims_problem(form: str, p: dict) -> str | None:
    """기초 유형·행이 함께 지키는 치수 검사(폭·길이·두께)."""
    w, t = p.get("width"), p.get("thickness")
    if not _num(w) or not DIM_MIN <= w <= DIM_MAX:
        return f"width 는 {DIM_MIN:g}~{DIM_MAX:g} mm"
    if not _num(t) or not THICK_MIN <= t <= THICK_MAX:
        return f"thickness 는 {THICK_MIN:g}~{THICK_MAX:g} mm"
    if form == "isolated":
        ln = p.get("length")
        if not _num(ln) or not DIM_MIN <= ln <= DIM_MAX:
            return f"독립 기초의 length 는 {DIM_MIN:g}~{DIM_MAX:g} mm"
    elif "length" in p:
        return "줄 기초에는 length 가 없다(길이는 벽이 정한다)"
    return None


def type_problem(p: dict) -> str | None:
    """기초 유형(fndtype) params 검사: 이름·형식·치수."""
    if p.get("form") not in FORMS:
        return f"form 은 {'·'.join(FORMS)} 중 하나"
    return dims_problem(p["form"], p)


def problem(p: dict) -> str | None:
    """기초 행(foundation) params 의 필드 사이 검사."""
    form = p["form"]
    why = dims_problem(form, p)
    if why:
        return why
    if form == "isolated":
        if "host" not in p and "center" not in p:
            return "독립 기초는 host(기둥) 또는 center(점)가 있어야 한다"
        if "host" in p and "center" in p:
            return "host 가 있으면 center 는 쓰지 않는다(기둥 자리를 따라간다)"
        if "center" not in p and "angle" in p:
            return "angle 은 host 없는 독립 기초(center)에만 쓴다(호스트가 있으면 기둥 회전을 따라간다)"
        ec = p.get("ecc", [0.0, 0.0])
        if not (isinstance(ec, list) and len(ec) == 2 and all(_num(x) and abs(x) <= ECC_MAX for x in ec)):
            return f"독립 기초의 ecc 는 [ex, ey] (기둥 좌표계, |값| <= {ECC_MAX:g} mm)"
        if "ext" in p:
            return "ext(끝 연장)는 줄 기초에만 쓴다"
    else:
        if "host" not in p:
            return "줄 기초는 host(벽)가 있어야 한다"
        if "center" in p or "angle" in p:
            return "center·angle 은 독립 기초에만 쓴다"
        ec = p.get("ecc", 0.0)
        if not (_num(ec) and abs(ec) <= ECC_MAX):
            return f"줄 기초의 ecc 는 벽 중심 기준 숫자(왼쪽 +, |값| <= {ECC_MAX:g} mm)"
        ex = p.get("ext", [0.0, 0.0])
        if not (isinstance(ex, list) and len(ex) == 2 and all(_num(x) and -EXT_MAX <= x <= EXT_MAX for x in ex)):
            return f"ext 는 [시작, 끝] 연장 mm (|값| <= {EXT_MAX:g}, 음수는 줄임)"
    to = p.get("top_offset", 0.0)
    if not (_num(to) and abs(to) <= TOP_MAX):
        return f"top_offset 은 |값| <= {TOP_MAX:g} mm"
    return None


def rotated_rect(cx: float, cy: float, ang_deg: float, width: float, length: float) -> list:
    """(cx, cy) 중심, ang_deg 만큼 돌린 width(x)·length(y) 직사각형의 반시계 꼭짓점."""
    sn, cs = SO.sincos_deg(float(ang_deg))
    hw, hl = width / 2.0, length / 2.0
    out = []
    for u, v in ((-hw, -hl), (hw, -hl), (hw, hl), (-hw, hl)):
        out.append((round(cx + u * cs - v * sn, 6), round(cy + u * sn + v * cs, 6)))
    return out


def isolated_center(px: float, py: float, rot_deg: float, ecc) -> tuple:
    """기둥 위치 (px, py)·회전 rot_deg 에서 편심 ecc(기둥 좌표계)만큼 옮긴 기초 중심."""
    sn, cs = SO.sincos_deg(float(rot_deg))
    ex, ey = float(ecc[0]), float(ecc[1])
    return (round(px + ex * cs - ey * sn, 6), round(py + ex * sn + ey * cs, 6))


def strip_straight(x: float, y: float, c: float, s: float, u0: float, u1: float, ecc: float, width: float) -> list:
    """직선 벽 축선(시작 (x, y), 방향 (c, s))의 지역 u0~u1 구간을 폭 width, 편심 ecc 로 띠 다각형(반시계)으로."""
    v0, v1 = ecc - width / 2.0, ecc + width / 2.0
    out = []
    for u, v in ((u0, v0), (u1, v0), (u1, v1), (u0, v1)):
        out.append((round(x + u * c - v * s, 6), round(y + u * s + v * c, 6)))
    return out


def strip_arc(point, us, ecc: float, width: float) -> list:
    """곡선 벽: point(u, v) -> 세계 (x, y), us = 호를 나눈 u 값들(오름차순, 도면 조각 경계 arcgeom.breaks). 띠 다각형(반시계: 오른쪽(v0) 줄 -> 왼쪽(v1) 줄 역순)."""
    v0, v1 = ecc - width / 2.0, ecc + width / 2.0
    right = [point(u, v0) for u in us]
    left = [point(u, v1) for u in reversed(us)]
    return [(round(a, 6), round(b, 6)) for a, b in right + left]


def area(poly) -> float:
    """다각형 넓이(mm²)."""
    return abs(SO.area2(poly)) / 2.0


def valid_poly(poly) -> bool:
    """띠·사각형이 단순 다각형인가(곡선 벽 안쪽 반지름이 음수가 되는 경우 등을 거른다)."""
    return len(poly) >= 3 and SO.poly_problem([list(q) for q in poly], 3, 256) is None
