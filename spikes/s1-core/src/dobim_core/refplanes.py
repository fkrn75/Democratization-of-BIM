# SPDX-License-Identifier: MPL-2.0
"""참조 평면(Reference Plane) 순수 규칙 (W2 서른두 번째 PR, ARC-39).

참조 평면 = 이름 붙은 수직 무한 평면. 평면 뷰에는 두 점으로 그린 선 하나(line)로 보이고, 단면·입면에서는 보는 방향과 나란할 때 세로선으로 보인다.
다른 요소를 정렬·치수·배치하는 기준이다(통심선과 같은 비 IFC 의도 요소: 도면과 치수가 읽고 정의는 DoBIM_Defs 로 왕복한다).

저장 params: name(1~64자, 참조 평면 안에서 유일)·line [x1,y1,x2,y2](평면 선분, 길이 1mm 이상)
  + 선택 zr [z0, z1](수직 범위: 프로젝트 절대 높이 mm, 쓸 때만 키가 생긴다. 없으면 위아래로 무한)
  + 선택 ref(none 이 아닌 값만: "weak" 약한 참조·"strong" 강한 참조 — 표시 속성일 뿐 동작이 달라지지 않는다).

이 모듈은 순수 값만 다룬다(그래프·엔진·ifcopenshell 을 import 하지 않는다).
"""
from __future__ import annotations

from math import atan2, degrees, hypot, isfinite

REF_KINDS = ("none", "weak", "strong")   # Revit 의 "참조" 속성: 참조 아님·약한 참조·강한 참조(이번 PR 은 표시만)
LINE_MIN = 1.0                           # 선분 길이 하한(mm)
COORD_MAX = 1e7                          # 좌표 상한(통심선과 같다)
TOUCH_TOL = 1.0                          # 솔리드가 평면에 "놓였다"고 보는 허용(mm)
NAME_MAX = 64


def _num(v) -> bool:
    return (type(v) is int or type(v) is float) and isfinite(v) and abs(v) <= COORD_MAX


def line_ok(v) -> bool:
    """[x1, y1, x2, y2]: 유한한 수 네 개, 길이 1mm 이상."""
    return (isinstance(v, list) and len(v) == 4 and all(_num(x) for x in v)
            and (v[2] - v[0]) ** 2 + (v[3] - v[1]) ** 2 >= LINE_MIN ** 2)


def zr_ok(v) -> bool:
    """수직 범위 [z0, z1]: z1 - z0 가 1mm 이상."""
    return isinstance(v, list) and len(v) == 2 and all(_num(x) for x in v) and v[1] - v[0] >= 1.0


def params_problem(p) -> str | None:
    """참조 평면 params 검사(문장 또는 None). 이름 유일성은 커맨드가 본다."""
    if not isinstance(p, dict):
        return "refplane 의 파라미터가 객체가 아니다"
    if not {"name", "line"} <= set(p) or set(p) - {"name", "line", "zr", "ref"}:
        return "refplane 의 파라미터 이름이 다르다"
    n = p["name"]
    if not (isinstance(n, str) and 1 <= len(n) <= NAME_MAX and "\x00" not in n):
        return "refplane.name 값이 올바르지 않다"
    if not line_ok(p["line"]):
        return "refplane.line 값이 올바르지 않다(평면 선분 [x1,y1,x2,y2], 길이 1mm 이상)"
    if "zr" in p and not zr_ok(p["zr"]):
        return "refplane.zr 값이 올바르지 않다([z0, z1], z1 이 z0 보다 1mm 이상 크다)"
    if "ref" in p and p["ref"] not in REF_KINDS[1:]:
        return "refplane.ref 는 weak 또는 strong 이다(참조 아님은 키를 두지 않는다)"
    return None


def length(line) -> float:
    return hypot(line[2] - line[0], line[3] - line[1])


def unit(line) -> tuple:
    """진행 방향 단위 벡터 (ux, uy). 선분은 line_ok 를 지난 값이다."""
    ln = length(line)
    return ((line[2] - line[0]) / ln, (line[3] - line[1]) / ln)


def signed_dist(line, x: float, y: float) -> float:
    """점 (x, y) 에서 평면(선을 지나는 수직 무한 평면)까지 부호 있는 거리. 진행 방향의 왼쪽이 +."""
    ux, uy = unit(line)
    return (x - line[0]) * (-uy) + (y - line[1]) * ux


def along(line, x: float, y: float) -> float:
    """점 (x, y) 를 평면에 내린 발의 선 시작점 기준 길이 방향 좌표(mm)."""
    ux, uy = unit(line)
    return (x - line[0]) * ux + (y - line[1]) * uy


def parallel_gap(line, other, tol_sin: float = 1e-4):
    """선 other 가 평면과 평행하면 평면에서 other 까지의 부호 있는 거리(other 중점 기준), 아니면 None."""
    ux, uy = unit(line)
    ln = length(other)
    if ln < LINE_MIN:
        return None
    vx, vy = (other[2] - other[0]) / ln, (other[3] - other[1]) / ln
    if abs(ux * vy - uy * vx) > tol_sin:
        return None
    return signed_dist(line, (other[0] + other[2]) / 2.0, (other[1] + other[3]) / 2.0)


def motion(old, new) -> tuple:
    """선분 old 를 new 로 옮기는 강체 변환의 매개 (dx, dy, 각도(도)): 시작점을 중심으로 각도만큼 돌린 뒤 (dx, dy) 만큼 옮긴다.
    평면에 놓인 요소는 이 변환을 그대로 따라간다. 길이가 바뀌어도 시작점과 방향만 본다."""
    a0 = atan2(old[3] - old[1], old[2] - old[0])
    a1 = atan2(new[3] - new[1], new[2] - new[0])
    deg = degrees(a1 - a0)
    deg = (deg + 180.0) % 360.0 - 180.0
    if deg == -180.0:
        deg = 180.0
    if abs(deg) < 1e-9:
        deg = 0.0
    return (new[0] - old[0], new[1] - old[1], deg)


def touches(line, verts, tol: float = TOUCH_TOL) -> bool:
    """꼭짓점 목록(평면 좌표 x, y 가 앞 두 칸)이 평면에 닿거나 평면을 가로지르는가: 가장 왼쪽·오른쪽 거리가 허용 안에서 평면을 감싼다."""
    if not verts:
        return False
    ds = [signed_dist(line, v[0], v[1]) for v in verts]
    return min(ds) <= tol and max(ds) >= -tol


def seen_edge_on(line, view_dir, tol_sin: float = 0.01745) -> bool:
    """보는 방향(단위 벡터)과 평면이 1도 안으로 나란한가: 단면·입면에서 평면이 세로선 하나로 보이는 조건(통심선과 같은 규약)."""
    ux, uy = unit(line)
    return abs(ux * view_dir[1] - uy * view_dir[0]) <= tol_sin


def cut_by(zr, cut_z: float) -> bool:
    """평면 뷰의 절단 높이가 수직 범위 안인가(범위가 없으면 늘 자른다)."""
    return zr is None or zr[0] - 1e-6 <= cut_z <= zr[1] + 1e-6


def unique_name(base: str, taken) -> str:
    """base 가 쓰였으면 " 복사", " 복사 2" ... 를 붙여 유일하게 만든다(64자를 넘으면 앞을 줄인다)."""
    if base not in taken:
        return base
    k = 1
    while True:
        suf = " 복사" if k == 1 else f" 복사 {k}"
        cand = base[:NAME_MAX - len(suf)] + suf
        if cand not in taken:
            return cand
        k += 1
