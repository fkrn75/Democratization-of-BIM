# SPDX-License-Identifier: MPL-2.0
"""벽 스윕·리빌(W2 서른한 번째 PR, ARC-10)의 순수 형상.

스윕(Wall Sweep) = 프로파일을 벽면을 따라 밀어낸 돌출(걸레받이·코니스·몰딩). 리빌(Reveal) = 같은 방식으로 벽을 판 홈.
벽 행(인스턴스)이나 벽 유형(모든 벽에 자동)에 항목으로 달고, 항목 하나는 다음 파라미터를 갖는다.

  mode      sweep(돌출) | reveal(홈)
  face      exterior(벽의 -v 면: 첫 층 쪽, 바깥) | interior(+v 면: 안)
  depth·height  기본 사각 프로파일(벽면에서 depth 만큼 나오거나(스윕) 들어가고(리빌) 높이 height) — 또는
  profile   [[d, z], ...] 지정 다각형. d = 벽면에서 멀어진 거리(스윕은 바깥, 리빌은 벽 속 깊이, 둘 다 0 이상), z = 원점 높이 기준 위쪽
  z·anchor  원점 높이: 벽 밑면(base, 기본) 또는 벽 윗면(top) 기준 위로 z (윗면 기준은 보통 음수)
  ext       [시작, 끝] 끝 연장(+)·후퇴(-) mm
  material  재료 이름, use(스윕만) molding | skirting = IFC4 IfcCovering 의 MOLDING·SKIRTINGBOARD

이 모듈은 ifcopenshell·그래프를 import 하지 않는다. 호스트 벽에서 읽는 일(면선·개구부·모서리)은 wallsweep_q 가 하고, 값은 모두 결정적이다.
"""
from __future__ import annotations

import hashlib
from math import isfinite, sqrt

from dobim_core import solids as SO

MODES = ("sweep", "reveal")
FACES = ("exterior", "interior")
USES = ("molding", "skirting")
ANCHORS = ("base", "top")
D_MAX = 1000.0                  # 프로파일의 벽면에서 거리 상한(mm)
H_MAX = 10000.0                 # 사각 프로파일 높이 상한(mm)
Z_MAX = 20000.0                 # 원점 높이·프로파일 z 상한(mm)
EXT_MAX = 10000.0               # 끝 연장 상한(mm)
PROFILE_PTS_MAX = 32
ITEMS_MAX = 16                  # 벽 유형 하나가 가질 수 있는 항목 수
ROWS_MAX = 5000                 # 프로젝트의 스윕·리빌 인스턴스 수 상한
SEG_MIN = 5.0                   # 개구부에 잘려 남은 조각이 이보다 짧으면 버린다(mm)
REVEAL_WALL_MIN = 10.0          # 홈 바닥과 반대 면 사이에 남아야 하는 벽 두께(mm)
IFC_POKE = 10.0                 # IFC 홈(개구) 솔리드를 벽면 밖으로 내미는 길이(mm): 면과 겹치지 않게
LABEL_NAME_MAX = 64

_TYPE_ONLY = ("name",)          # 유형 항목이 반드시 갖는 키
_ROW_ONLY = ("host", "replaces", "off")


def _num(v) -> bool:
    return type(v) in (int, float) and isfinite(v)


def rect_loop(depth: float, height: float) -> list:
    """기본 사각 프로파일: (0, 0) -> (depth, 0) -> (depth, height) -> (0, height)."""
    return [[0.0, 0.0], [float(depth), 0.0], [float(depth), float(height)], [0.0, float(height)]]


def profile_loop(p: dict) -> list:
    """항목의 프로파일 [[d, z], ...] (입력 순서 그대로). 지정 다각형이 없으면 사각."""
    if "profile" in p:
        return [[float(a), float(b)] for a, b in p["profile"]]
    return rect_loop(p["depth"], p["height"])


def profile_key(p: dict) -> tuple:
    """프로파일이 같은지 보는 열쇠(모서리 맞물림이 같은 단면끼리만 이어진다)."""
    return (p["mode"], p.get("anchor", "base"), round(float(p.get("z", 0.0)), 6), tuple((round(a, 6), round(b, 6)) for a, b in profile_loop(p)))


def item_problem(p, *, type_entry: bool) -> str | None:
    """스윕·리빌 항목 params 검사(행과 벽 유형 항목이 함께 쓴다). type_entry 면 name 이 필수이고 host·replaces·off 는 없다."""
    if not isinstance(p, dict):
        return "항목이 객체가 아니다"
    allowed = {"mode", "face", "depth", "height", "profile", "z", "anchor", "ext", "material", "use", "name"}
    if not type_entry:
        allowed |= {"host", "replaces", "off"}
    if set(p) - allowed:
        return f"알 수 없는 키: {sorted(set(p) - allowed)[0]}"
    if p.get("mode") not in MODES:
        return f"mode 는 {'·'.join(MODES)} 중 하나"
    if p.get("face") not in FACES:
        return f"face 는 {'·'.join(FACES)} 중 하나"
    nm = p.get("name")
    if (type_entry or nm is not None) and not (isinstance(nm, str) and 1 <= len(nm) <= LABEL_NAME_MAX and "\x00" not in nm):
        return "name 은 1~64자 문자열"
    if "profile" in p:
        if "depth" in p or "height" in p:
            return "profile 과 depth·height 는 함께 쓰지 않는다"
        pr = p["profile"]
        if not (isinstance(pr, list) and 3 <= len(pr) <= PROFILE_PTS_MAX and all(isinstance(q, list) and len(q) == 2 and all(_num(x) for x in q) for q in pr)):
            return f"profile 은 [d, z] 꼭짓점 3~{PROFILE_PTS_MAX}개"
        if any(not 0.0 <= q[0] <= D_MAX or abs(q[1]) > Z_MAX for q in pr):
            return f"profile 의 d 는 0~{D_MAX:g}, |z| 는 {Z_MAX:g} 이하"
        why = SO.poly_problem([(float(a), float(b)) for a, b in pr], 3, PROFILE_PTS_MAX)
        if why:
            return f"profile: {why}"
        if max(q[0] for q in pr) < 1.0:
            return "profile 이 벽면에서 1mm 이상 나오거나 들어가야 한다"
    else:
        d, h = p.get("depth"), p.get("height")
        if not (_num(d) and 1.0 <= d <= D_MAX):
            return f"depth 는 1~{D_MAX:g} mm"
        if not (_num(h) and 1.0 <= h <= H_MAX):
            return f"height 는 1~{H_MAX:g} mm"
    z = p.get("z", 0.0)
    if not (_num(z) and abs(z) <= Z_MAX):
        return f"z 는 |값| <= {Z_MAX:g} mm"
    if p.get("anchor", "base") not in ANCHORS:
        return f"anchor 는 {'·'.join(ANCHORS)} 중 하나"
    ex = p.get("ext", [0.0, 0.0])
    if not (isinstance(ex, list) and len(ex) == 2 and all(_num(x) and -EXT_MAX <= x <= EXT_MAX for x in ex)):
        return f"ext 는 [시작, 끝] mm (|값| <= {EXT_MAX:g}, 음수는 후퇴)"
    if "material" in p and not (isinstance(p["material"], str) and 1 <= len(p["material"]) <= LABEL_NAME_MAX and "\x00" not in p["material"]):
        return "material 은 1~64자 문자열"
    if "use" in p:
        if p["use"] not in USES:
            return f"use 는 {'·'.join(USES)} 중 하나"
        if p["mode"] != "sweep":
            return "use 는 스윕에만 쓴다(리빌은 IfcOpeningElement RECESS)"
    if not type_entry:
        if "host" not in p:
            return "host(벽)가 있어야 한다"
        if "off" in p and not (p["off"] is True and "replaces" in p):
            return "off 는 replaces 와 함께 true 로만 쓴다"
        if "replaces" in p and not (isinstance(p["replaces"], str) and 1 <= len(p["replaces"]) <= LABEL_NAME_MAX):
            return "replaces 는 벽 유형 항목 이름"
    return None


def reveal_fit(p: dict, thickness: float) -> str | None:
    """홈 깊이가 벽 두께 안에 드는가(안 되면 이유). 스윕이거나 맞으면 None."""
    if p["mode"] != "reveal":
        return None
    depth = max(q[0] for q in profile_loop(p))
    if depth > thickness - REVEAL_WALL_MIN:
        return f"홈 깊이 {depth:g}mm 가 벽 두께 {thickness:g}mm 에서 {REVEAL_WALL_MIN:g}mm 를 남기지 못한다"
    return None


def loop_area(loop) -> float:
    """프로파일 넓이(mm²)."""
    return abs(SO.area2([(float(a), float(b)) for a, b in loop])) / 2.0


def part_key(name: str) -> str:
    """유형 항목 이름 -> IFC 부속 이름표에 쓰는 짧은 열쇠(이름이 바뀌지 않는 한 같다)."""
    return hashlib.sha1(name.encode("utf-8")).hexdigest()[:8]


def cut_intervals(a: float, b: float, cuts) -> list:
    """[a, b] 에서 cuts((u0, u1), ...)를 뺀 조각 [(u0, u1, 시작이 잘렸나, 끝이 잘렸나), ...]. SEG_MIN 보다 짧은 조각은 버린다."""
    segs = [(a, b, False, False)]
    for c0, c1 in sorted(cuts):
        nxt = []
        for s0, s1, k0, k1 in segs:
            if c1 <= s0 or c0 >= s1:
                nxt.append((s0, s1, k0, k1))
                continue
            if c0 > s0:
                nxt.append((s0, c0, k0, True))
            if c1 < s1:
                nxt.append((c1, s1, True, k1))
        segs = nxt
    return [s for s in segs if s[1] - s[0] >= SEG_MIN]


# ---------------------------------------------------------------- 다면체
def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _planar(pts) -> bool:
    if len(pts) <= 3:
        return True
    n = SO.newell(pts)
    ln = sqrt(_dot(n, n))
    if ln < 1e-12:
        return True
    return all(abs(_dot(_sub(q, pts[0]), n)) / ln <= 0.01 for q in pts[1:])


def signed_volume(verts, faces) -> float:
    """면 고리(평면 다각형)의 부채꼴 삼각분할로 잰 부호 있는 부피(바깥을 향한 반시계 면이면 양수)."""
    v = 0.0
    for f in faces:
        lp = f[0]
        a = verts[lp[0]]
        for k in range(1, len(lp) - 1):
            v += _dot(a, _cross(verts[lp[k]], verts[lp[k + 1]]))
    return v / 6.0


def mesh_from_rings(rings) -> tuple:
    """같은 꼭짓점 수 m 의 고리(단면) 목록 -> 닫힌 다면체 (verts, faces). 시작·끝 마개와 고리 사이 옆면(비평면 사각형은 삼각형 둘). 면 방향은 부피가 양수가 되게 맞춘다."""
    m, n = len(rings[0]), len(rings)
    verts = [tuple(float(c) for c in pt) for r in rings for pt in r]
    faces = [[[i for i in reversed(range(m))]], [[(n - 1) * m + i for i in range(m)]]]
    for k in range(n - 1):
        for i in range(m):
            j = (i + 1) % m
            quad = [k * m + i, k * m + j, (k + 1) * m + j, (k + 1) * m + i]
            if _planar([verts[q] for q in quad]):
                faces.append([quad])
            else:
                faces.append([[quad[0], quad[1], quad[2]]])
                faces.append([[quad[0], quad[2], quad[3]]])
    if signed_volume(verts, faces) < 0:
        faces = [[lp[::-1] for lp in f] for f in faces]
    return tuple(verts), tuple(tuple(tuple(lp) for lp in f) for f in faces)


def mesh_volume(verts, faces) -> float:
    return abs(signed_volume(verts, faces))


def to_local(verts, x: float, y: float, c: float, s: float, z0: float) -> tuple:
    """세계 꼭짓점 -> 벽 배치 틀(원점 (x, y), 방향 (c, s), 레벨 높이 z0)의 지역 좌표(IFC 부속은 호스트 배치를 따른다)."""
    out = []
    for px, py, pz in verts:
        dx, dy = px - x, py - y
        out.append((round(dx * c + dy * s, 6) + 0.0, round(-dx * s + dy * c, 6) + 0.0, round(pz - z0, 6) + 0.0))
    return tuple(out)


def ifc_profile(p: dict) -> list:
    """IFC 개구(홈) 솔리드의 프로파일: 벽면 위(d = 0)의 점을 벽 밖으로 IFC_POKE 만큼 내밀어 면과 겹치지 않게 한다. 점 하나라도 면에 닿은 고리만 의미가 있다."""
    return [[(-IFC_POKE if q[0] <= 1e-6 else q[0]), q[1]] for q in profile_loop(p)]
