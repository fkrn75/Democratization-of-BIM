# SPDX-License-Identifier: MPL-2.0
"""상세 구성요소·반복 상세(W2 마흔 번째 PR, ANN-14)의 순수 기하와 규칙.

Revit 의 상세 구성요소(Detail Component)는 뷰 하나에만 속하는 2D 패밀리 인스턴스다: 부품 모양을 한 번 정의해 두고 여러 곳에 놓으며,
정의를 고치면 놓인 곳이 모두 따라 바뀐다. 반복 상세(Repeating Detail Component)는 같은 부품을 경로를 따라 일정한 규칙(간격·개수)으로 되풀이해 놓는다.

DoBIM 의 짜임
- 유형 dctype(비 IFC 의도 요소): 이름과 부품 모양(2D 항목 목록, 부품 좌표계 = 삽입점 기준 뷰 mm). 항목의 모양은 선·폴리선·호·원·영역·문자다.
- 배치는 2D 작도 요소(draft) 행의 새 모양 두 가지다: dcomp(점에 한 번 놓기) · drep(경로를 따라 되풀이). 그래서 도면·이동·복사·회전·대칭·뷰 복제가 2D 작도와 같은 길을 탄다.
  행에는 dtype(유형 id)·mirror 가 더해지고 drep 에는 layout·spacing·count 가 더해진다(이 모양일 때만 키가 있다: 쓰지 않은 프로젝트의 행은 그대로다).
- 그림은 질의 시점에 유형의 항목을 배치 틀로 옮겨 만든다(저장하지 않는다). 유형을 고치면 그 유형을 쓰는 배치의 그림 질의만 다시 계산된다.

배치 틀: 세계 = 삽입점 + R(angle)·S(mirror)·부품 좌표. S(mirror)는 부품의 x 를 뒤집는 대칭(거울), R 은 반시계 회전(도).
dcomp 의 angle 은 행의 a0, drep 의 angle 은 경로 진행 방향에 더하는 a0 다.

이 모듈은 ifcopenshell·그래프를 import 하지 않는다(순수 계산)."""
from __future__ import annotations

from math import atan2, ceil, cos, degrees, floor, hypot, radians, sin

ITEM_SHAPES = ("line", "polyline", "arc", "circle", "region", "text")   # 부품 항목의 모양(치수·표고·구름·마스킹 영역 같은 주석은 부품이 아니다)
ITEMS_MAX = 64                                                          # 유형 하나의 항목 수 상한
PARAMS_CHARS_MAX = 15000                                                # 유형 행의 정의 JSON 상한(IFC 정의 텍스트 상한 16384자 안에 든다)
LAYOUTS = ("fixed_distance", "fixed_number", "maximum_spacing", "fill_available")
REPEAT_MAX = 2000                                                       # 반복 상세 하나가 놓는 부품 수 상한
EXPANDED_MAX = 20000                                                    # 반복 상세 하나가 내는 그림 항목(부품 수 x 항목 수) 상한
EPS = 1e-9
DETAIL_KEYS = ("dtype", "mirror", "layout", "spacing", "count")         # 2D 작도 행에서 dcomp·drep 만 가지는 키
ITEM_KEYS = ("shape", "pts", "closed", "r", "a0", "a1", "text", "size", "fill", "align", "weight", "linetype", "color")


# ================================================================ 배치 틀
def place_pt(p, at, ang, mirror) -> list:
    """부품 좌표 p -> 세계 좌표(뷰 mm): 대칭 -> 회전 -> 이동."""
    x, y = (-p[0] if mirror else p[0]), p[1]
    ca, sa = cos(radians(ang)), sin(radians(ang))
    return [round(at[0] + x * ca - y * sa, 6), round(at[1] + x * sa + y * ca, 6)]


def _signed_area2(pts) -> float:
    return sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1] for i in range(len(pts)))


def place_item(it: dict, at, ang, mirror) -> dict:
    """부품 항목 하나를 배치 틀로 옮긴 항목(같은 키). 호는 방향이 대칭되면 시작·끝각을 바꾼다. 문자는 거울로 뒤집지 않고 읽는 방향을 유지한다(위치만 옮기고 회전각만 더한다)."""
    q = dict(it, pts=[place_pt(x, at, ang, mirror) for x in it["pts"]])
    s = it["shape"]
    if s == "arc":
        if mirror:   # 각 t 의 방향이 거울에서 180 - t 가 되므로 반시계 호의 시작·끝이 서로 바뀐다
            q["a0"], q["a1"] = round((ang + 180.0 - it["a1"]) % 360.0, 6), round((ang + 180.0 - it["a0"]) % 360.0, 6)
        else:
            q["a0"], q["a1"] = round((it["a0"] + ang) % 360.0, 6), round((it["a1"] + ang) % 360.0, 6)
    elif s == "text":
        q["a0"] = round((it["a0"] + ang) % 360.0, 6)
    elif s == "region" and _signed_area2(q["pts"]) < 0:   # 대칭하면 방향이 뒤집힌다: 경계는 반시계로 둔다
        q["pts"] = q["pts"][::-1]
    return q


def bbox(items) -> list | None:
    """부품 좌표에서 항목들의 범위 [x0, y0, x1, y1](원·호는 원 전체, 문자는 기준점). 항목이 없으면 None."""
    xs, ys = [], []
    for it in items:
        if it["shape"] in ("arc", "circle"):
            (cx, cy), r = it["pts"][0], it["r"]
            xs += [cx - r, cx + r]
            ys += [cy - r, cy + r]
        else:
            xs += [q[0] for q in it["pts"]]
            ys += [q[1] for q in it["pts"]]
    return [min(xs), min(ys), max(xs), max(ys)] if xs else None


def pitch_of(items, pitch) -> float:
    """fill_available 가 쓰는 피치: 유형이 정한 값, 없으면 부품의 x 폭."""
    if pitch is not None:
        return float(pitch)
    b = bbox(items)
    return 0.0 if b is None else b[2] - b[0]


# ================================================================ 반복 배치
def path_len(pts) -> float:
    return sum(hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]) for i in range(len(pts) - 1))


def repeat_count(length: float, layout: str, spacing, count, pitch) -> int:
    """경로 길이에서 놓이는 부품 수(상한 REPEAT_MAX 로 자르지 않은 값).
    fixed_distance: 시작점에서 spacing 마다(경로 안에 드는 만큼). fixed_number: 양 끝을 포함해 count 개를 같은 간격으로.
    maximum_spacing: 양 끝을 포함해 간격이 spacing 을 넘지 않는 가장 적은 수를 같은 간격으로. fill_available: 피치만큼 이어 붙여 완전히 드는 수."""
    if layout == "fixed_distance":
        return int(floor(length / spacing + 1e-9)) + 1
    if layout == "fixed_number":
        return int(count)
    if layout == "maximum_spacing":
        return int(ceil(length / spacing - 1e-9)) + 1
    if layout == "fill_available":
        return int(floor(length / pitch + 1e-9)) if pitch > EPS else 0
    raise ValueError(f"알 수 없는 배치 방식: {layout}")


def repeat_stations(length: float, layout: str, spacing, count, pitch, cap=REPEAT_MAX) -> list:
    """경로를 따라 부품 원점이 놓일 거리 s 목록(0 이상 length 이하, 최대 cap 개). 값은 결정적이다."""
    full = repeat_count(length, layout, spacing, count, pitch)   # 간격은 전체 개수로 정하고 그중 앞 cap 개만 낸다(상한이 간격을 바꾸지 않는다)
    n = min(full, cap)
    if layout == "fixed_distance":
        return [round(i * spacing, 6) for i in range(n)]
    if layout in ("fixed_number", "maximum_spacing"):
        return [round(length * i / (full - 1), 6) if full > 1 else 0.0 for i in range(n)]
    return [round(i * pitch, 6) for i in range(n)]


def frame_at(pts, s: float) -> tuple:
    """꺾은선 경로의 시작에서 거리 s 인 점과 진행 방향(도). 꺾임점에서는 들어오는 선분 방향(시작점은 첫 선분, 끝점은 마지막 선분)이다."""
    acc = 0.0
    last = len(pts) - 2
    for i in range(len(pts) - 1):
        (x0, y0), (x1, y1) = pts[i], pts[i + 1]
        ln = hypot(x1 - x0, y1 - y0)
        if s <= acc + ln + 1e-9 or i == last:
            t = 0.0 if ln < EPS else min(max((s - acc) / ln, 0.0), 1.0)
            return [round(x0 + (x1 - x0) * t, 6), round(y0 + (y1 - y0) * t, 6)], degrees(atan2(y1 - y0, x1 - x0))
        acc += ln
    raise ValueError("경로 점이 둘 미만이다")


def repeat_frames(pts, layout: str, spacing, count, pitch, cap=REPEAT_MAX) -> list:
    """반복 상세의 부품 틀 [(점, 진행 방향 도)]."""
    return [frame_at(pts, s) for s in repeat_stations(path_len(pts), layout, spacing, count, pitch, cap)]


def repeat_problem(p) -> str | None:
    """반복 상세 행(draft shape drep)의 layout·spacing·count 짝 규칙. 안 되면 이유."""
    lay = p.get("layout")
    if lay not in LAYOUTS:
        return "drep 의 layout 이 올바르지 않다"
    need_sp = lay in ("fixed_distance", "maximum_spacing")
    if need_sp != ("spacing" in p):
        return "spacing 은 fixed_distance·maximum_spacing 배치에만, 그리고 그 배치에는 반드시 있어야 한다"
    if (lay == "fixed_number") != ("count" in p):
        return "count 는 fixed_number 배치에만, 그리고 그 배치에는 반드시 있어야 한다"
    return None


def repeat_n(p, items, pitch) -> int:
    """반복 상세 행 p 가 유형(items·pitch)으로 놓는 부품 수(상한 REPEAT_MAX 와 그림 항목 상한 EXPANDED_MAX 안으로 자른 값)."""
    cap = max(0, min(REPEAT_MAX, EXPANDED_MAX // max(1, len(items))))
    return min(repeat_count(path_len(p["pts"]), p["layout"], p.get("spacing"), p.get("count"), pitch_of(items, pitch)), cap)


def draft_row(base: dict, it: dict) -> dict:
    """배치 행 base(2D 작도 행)의 스타일을 이어받아 부품 항목 it(이미 배치 틀로 옮긴 것)을 보통 2D 작도 행으로 만든다.
    항목 자신의 선굵기·선종류·색이 있으면 그것을, 없으면(null) 배치 행의 값(없으면 층 스타일)을 쓴다."""
    return {"name": base.get("name", "DR"), "view": base["view"], "shape": it["shape"], "pts": it["pts"], "closed": it["closed"], "r": it["r"],
            "a0": it["a0"], "a1": it["a1"], "text": it["text"], "size": it["size"], "off": 0.0, "fill": it["fill"], "align": it["align"],
            "layer": base["layer"], "weight": it["weight"] or base.get("weight"), "linetype": it["linetype"] or base.get("linetype"),
            "color": it["color"] or base.get("color"), "group": None}


def expand(base: dict, items, pitch) -> list:
    """배치 행 base(dcomp 또는 drep)가 만드는 보통 2D 작도 행 목록(그리는 순서). 항목은 유형의 항목 순서를 따르고 부품은 경로 순서를 따른다."""
    if base["shape"] == "dcomp":
        at = base["pts"][0]
        return [draft_row(base, place_item(it, at, base["a0"], base["mirror"])) for it in items]
    n = repeat_n(base, items, pitch)
    out = []
    for pt, th in repeat_frames(base["pts"], base["layout"], base.get("spacing"), base.get("count"), pitch_of(items, pitch), cap=n):
        for it in items:
            out.append(draft_row(base, place_item(it, pt, th + base["a0"], base["mirror"])))
    return out
