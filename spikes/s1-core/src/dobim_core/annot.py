# SPDX-License-Identifier: MPL-2.0
"""주석(치수·태그)의 안정 참조와 파생값 (스파이크 S5, 버릴 코드).

참조 체계 (아키텍처 6절: 면·모서리를 인덱스로 부르지 않고 의미 이름으로 부른다):
    참조 문자열 = "<종류>:<요소 id>#<역할>"      예) wall:AbC…#trim.end, door:…#jamb.start, level:…#elevation
    역할(role)은 위상 인덱스가 아니라 의미 이름이다. 코너가 다시 계산돼 면·모서리 개수가 바뀌어도 이름은 그대로다.

    wall   axis.start / axis.end   축선 양 끝점(조인 보정 전)             pt
           trim.start / trim.end   조인으로 정리된 벽 양 끝점(축선 위)     pt
           own.end / own.trim.end  이 벽 자신의 현재 끝점(분할 이력을 따라가지 않는다)  pt
           axis / face.left / face.right  축선, 진행 방향 왼쪽·오른쪽 면선   line
           base / top              벽 밑·윗면 높이(레벨 + 벽 높이)         z
    door   center / jamb.start / jamb.end  호스트 축선 위 문 중심·문틀 양쪽  pt
           sill / head             문턱·문 상단 높이                       z
    level  elevation               레벨 높이                              z
    slab   top / bottom            슬래브 윗면·밑면 높이(레벨 + top_offset, 두께는 아래로. 경사 바닥은 최고 윗면·최저 밑면)  z
    space  ceiling                 공간의 천장(반자) 마감 높이(레벨 + ceiling_height). 천장 높이 입력이 없으면 target_deleted 고아  z

요소 id 만으로 부족한 경우의 규칙:
    - 벽 분할(wall.split): 분할은 벽의 "끝"을 새 벽에 넘긴다. 분할 이력은 관계 succ(원래 벽 -> 끝 쪽을 가진 벽)로 남고,
      끝 역할(axis.end, trim.end)은 이 관계를 끝까지 따라가 사슬 끝 벽의 같은 역할로 해석된다("원래 끝", chain). 그래서 치수 값이 변하지 않는다.
      사슬 중간 벽이 지워져도 succ 는 지워진 벽을 지나 이어지므로, 사슬 끝 벽이 살아 있으면 값이 나온다.
      사슬 끝 벽까지 없을 때만 successor_deleted 다. 분할 뒤 이 벽 자신의 끝을 재려면 own.end / own.trim.end 를 쓴다.
      시작·선·면·높이 역할은 원래 벽에 남는다(분할 뒤에도 같은 직선이고 같은 시작점이다).
    - 한 번이라도 succ 에 쓰인 id 는 다시 만들 수 없다(wall.split 의 new_id 와 모든 생성 커맨드가 거절한다). 그래서 succ 는 순환하지 않는다.
    - 문 이동·문 폭 변경·조인 변경·벽 이동은 id 와 역할이 그대로이고 기하만 달라진다. 참조는 끊기지 않고 값이 따라간다.
    - 문이 분할로 다른 벽에 옮겨져도 문 id 가 그대로라 참조가 유지된다(호스트는 문의 속성이지 참조의 일부가 아니다).

고아(orphan) 규칙: 해석할 수 없으면 값을 만들지 않고 이유와 함께 고아로 표시한다. 조용히 지우지도, 다른 곳을 가리키지도 않는다.
    target_deleted     참조 대상 요소가 없다(사용자가 지웠다)                    정상적 고아
    successor_deleted  분할로 끝을 이어받은 벽이 없다(그 벽을 지웠다)            정상적 고아
    bad_ref            문법이 틀렸거나 그 종류에 없는 역할(생성 때 거절하므로 정상 흐름에서는 나오지 않는다)  고아 위반
    대상이 살아 있는데 고아로 나오면(또는 대상이 없는데 값이 나오면) 결함이다. 시험의 오라클이 이를 세운다.

경고(고아가 아니다): direction_changed — 치수를 만들 때 방향에 의존하는 참조(시작·끝·왼쪽·오른쪽·문틀)의 벽 축선 단위 방향을
    params.dirs 에 지문으로 저장하고, 지금 방향과 내적이 음수(90도 넘게 돌았거나 반전)이면 알린다. 값은 그대로 따라가지만
    "시작"이 다른 쪽 끝이 된 것이므로 사람이 확인해야 한다(annot.check 의 warnings). annot.rebind 로 같은 참조를 다시 묶으면 지문이 갱신된다.
    값이 유한하지 않으면(좌표가 1e308 근처라 제곱이 넘침) 값을 만들지 않고 invalid:non_finite 로 낸다.

queries.py 와 같은 규칙: 순수 함수, 시각·난수·파일 접근 금지, sqrt 와 사칙연산만.
"""
from __future__ import annotations

from math import isfinite, sqrt

from dobim_core import beams as BM
from dobim_core import drawing as D
from dobim_core import kinds as K
from dobim_core import punits as PU
from dobim_core import queries as Q

ROLE_TYPES = {
    "wall": {"axis.start": "pt", "axis.end": "pt", "trim.start": "pt", "trim.end": "pt", "own.end": "pt", "own.trim.end": "pt",
             "axis": "line", "face.left": "line", "face.right": "line", "base": "z", "top": "z"},
    "door": {"center": "pt", "jamb.start": "pt", "jamb.end": "pt", "sill": "z", "head": "z"},
    "level": {"elevation": "z"},
    "slab": {"top": "z", "bottom": "z"},
    "space": {"ceiling": "z"},
    # W1 1-B 2차(ANN-02): 통심선·패밀리 인스턴스(창·기둥 등)에 붙는 연관 치수. 통심선을 옮기거나 기둥·창을 옮기면 값이 따라간다
    "grid": {"line": "line", "start": "pt", "end": "pt"},
    # W2 서른두 번째 PR(ARC-39): 참조 평면. 통심선과 같은 역할(수직 평면의 평면 선분 하나): 평면을 옮기면 치수가 따라간다
    "refplane": {"line": "line", "start": "pt", "end": "pt"},
    "finst": {"center": "pt", "jamb.start": "pt", "jamb.end": "pt", "base": "z", "circle": "circle"},
}
END_ROLES = frozenset({"axis.end", "trim.end"})           # 분할 이력(succ)을 따라가는 역할
OWN_ROLE = {"own.end": "axis.end", "own.trim.end": "trim.end"}   # 이력을 따라가지 않는 짝
DIR_ROLES = {"wall": frozenset({"axis.start", "axis.end", "trim.start", "trim.end", "own.end", "own.trim.end", "face.left", "face.right"}),
             "door": frozenset({"center", "jamb.start", "jamb.end"}),
             "finst": frozenset({"jamb.start", "jamb.end"}),   # 호스팅 인스턴스의 문틀 양쪽은 호스트 벽 방향에 걸린다
             "grid": frozenset({"line"}),   # 각도 치수는 선의 방향으로 잰다(방향이 뒤집히면 값이 180 - θ 가 된다)
             "refplane": frozenset({"line"})}
# W2 ARC-04: 곡선 벽의 호 역할(호 길이·반지름·지름 치수가 잰다). 축(arc)·왼쪽 면(arc.left)·오른쪽 면(arc.right)의 호를 조인 정리 범위(trim.start~trim.end)에서 잰다.
# 직선 벽에는 없는 역할이다(target_deleted 고아: 원 단면이 없는 기둥의 circle 과 같다). ROLE_TYPES 와 따로 두어 임의 편집열 생성기(s5lib)의 역할 고르기가 그대로다
ARC_ROLES = {"arc": "arc", "arc.left": "arc", "arc.right": "arc"}
MEASURES = ("angle", "radius", "diameter", "arc")   # 선형(기본, 키 없음) 밖의 치수 종류(dim params.measure). 선형 치수 행은 이전과 같다. arc = 호 길이(W2 ARC-04)
CHAIN_KINDS = ("chain", "baseline")   # W1 연장(ANN-02): 연속·기준선 치수 묶음 종류(dim params.gk)
FAR_VERTEX = 1e8   # 각도 치수의 꼭짓점(두 선의 교점)이 원점에서 이보다 멀면 그리지 않는다(거의 평행: 무효 far_vertex)
ARC_N = 24         # 각도 치수 호를 나누는 선분 수
TAG_FIELDS = {
    "wall": ("name", "thickness", "height", "length", "fire_rating", "material", "level"),
    "door": ("name", "width", "height", "sill", "fire_rating", "material", "level", "host"),
    # W1 1-B(ANN-06·08): 슬래브·공간·계단 태그. material 은 모든 종류에 있어 재료 태그로 쓴다
    "slab": ("name", "thickness", "area", "top_offset", "material", "level"),
    "space": ("name", "category", "area", "height", "level"),
    "stair": ("name", "width", "height", "risers", "material", "level"),
    # W1 1-B 2차(ANN-06): 패밀리 인스턴스(창·기둥·패밀리 문 등). category = 범주 이름(창·기둥…), family = 패밀리 id
    "finst": ("name", "category", "family", "width", "height", "elevation", "material", "level", "host"),
    # 다중 범주 태그(ANN-08)만 다는 종류: 지붕·난간
    "roof": (), "railing": (),
    # W2 스물한 번째 PR(구조 보 4부): 보 태그. type = 보 유형 이름, section = 단면 전체 표기(H-400x200x8x13), size = 약식(H-400x200),
    # length = 기둥·보 면으로 자른 뒤 축 길이, offset = 기준선 높이(레벨 기준). 보 유형 이름 + 약식 단면 "B1 H-400x200" 은 fields ["type", "size"]
    "beam": ("name", "type", "section", "size", "width", "depth", "length", "offset"),
    # W2 스물다섯 번째 PR(구조 보 6부): 보 시스템·트러스 태그(시스템 한 번 표기). 보 시스템: type·section·size = 작은 보의 보 유형·단면, spacing = 고정 간격(개수로 정했으면 '-'),
    # count = 자식 보 수, angle = 작은 보 방향(도), offset = 기준선 높이. 트러스: type·section·size = 현, web_type = 웹 보 유형, pattern(Pratt·Howe·Warren)·panels = 칸 수·
    # height = 상·하현 기준선 사이 높이·length = 하현 기준선 길이(경사 트러스는 실길이). 보 태그처럼 시스템 방향으로 눕혀 가운데에 얹는 태그가 기본이다
    "beamsys": ("name", "type", "section", "size", "spacing", "count", "angle", "offset"),
    "truss": ("name", "type", "web_type", "section", "size", "pattern", "panels", "height", "length"),
    # W2 스물아홉 번째 PR(구조 기초): 기초 태그. type = 기초 유형 이름(없으면 -), form = 독립·줄, width·length(독립만)·thickness = 치수, top = 윗면 높이(레벨 기준 mm),
    # area = 바닥 넓이(m²), volume = 체적(m³)
    "foundation": ("name", "type", "form", "width", "length", "thickness", "top", "area", "volume"),
    # W2 서른한 번째 PR(벽 스윕·리빌): 인스턴스 행 태그. mode = 스윕·리빌, face = 안·바깥, depth = 프로파일이 면에서 나오는(들어가는) 깊이, height = 프로파일 높이,
    # z = 원점 높이, length = 면선 길이(개구부에 잘린 조각의 합), volume = 부피(m³). 벽 유형에서 온 항목은 행이 없어 태그 대상이 아니다
    "wallsweep": ("name", "mode", "face", "depth", "height", "z", "length", "volume"),
}
# 다중 범주 태그(ANN-08): 이 필드들만 쓰는 태그는 태그 가능한 모든 종류에 달 수 있다(대상을 다른 범주로 다시 묶어도 그대로 쓴다).
# ifc_class = 요소의 IFC 클래스(범주를 묻는 공통 필드: 공간의 category 는 공간 용도라 이름을 달리 둔다)
# keynote = 요소의 키노트 키(W1 1-B 3차, ANN-09: 속성셋 DoBIM_Keynote.Key, 패밀리 인스턴스는 없으면 타입의 키). 없으면 "-"
MULTI_FIELDS = ("name", "level", "material", "ifc_class", "keynote")
KEYNOTE_PSET, KEYNOTE_PROP = "DoBIM_Keynote", "Key"
TAG_ALLOWED = {k: v + tuple(f for f in MULTI_FIELDS if f not in v) for k, v in TAG_FIELDS.items()}   # 종류별로 쓸 수 있는 필드 전체(종류 고유 + 다중 범주)
FINST_CATEGORY = {"IfcWindow": "창", "IfcColumn": "기둥", "IfcDoor": "문", "IfcFurnishingElement": "가구", "IfcBeam": "보",
                  "IfcMember": "부재", "IfcPlate": "판", "IfcBuildingElementProxy": "일반 부재"}
ORPHAN_REASONS = ("target_deleted", "successor_deleted", "bad_ref")
assert set(TAG_FIELDS) == set(K.TAG_TARGET_KINDS) and MEASURES == K.DIM_MEASURES and CHAIN_KINDS == K.DIM_CHAIN_KINDS   # 가져오기 검사표와 같아야 한다
PARALLEL_EPS = 1e-9
SKEW_EPS = 1e-6         # 투영 치수(연속·기준선)에서 선 참조가 재는 방향에 수직인지 보는 허용(사인값). 10m 선에서 0.01mm
RND = 3                 # 그림 좌표 반올림 자릿수(mm)


# ================================================================ 참조 문법
def make_ref(kind: str, eid: str, role: str) -> str:
    return f"{kind}:{eid}#{role}"


def parse_ref(ref: str):
    """(종류, id, 역할) 또는 None. 문법만 본다(요소가 있는지는 해석 때)."""
    try:
        head, role = ref.split("#", 1)
        kind, eid = head.split(":", 1)
    except ValueError:
        return None
    if kind not in ROLE_TYPES or (role not in ROLE_TYPES[kind] and not (kind == "wall" and role in ARC_ROLES)) or len(eid) != 22:
        return None
    return kind, eid, role


def role_type(kind: str, role: str) -> str:
    """역할의 값 종류(pt·line·z·circle·arc)."""
    return ARC_ROLES[role] if kind == "wall" and role in ARC_ROLES else ROLE_TYPES[kind][role]


def ref_type(ref: str):
    p = parse_ref(ref)
    return None if p is None else role_type(p[0], p[2])


# ================================================================ 방향 지문
def unit_dir(axis):
    """축선 [x1,y1,x2,y2] 의 단위 방향 (소수 6자리). 길이 0 이면 None."""
    dx, dy = axis[2] - axis[0], axis[3] - axis[1]
    ln = sqrt(dx * dx + dy * dy)
    if not isfinite(ln) or ln < 1e-9:
        return None
    return [round(dx / ln, 6), round(dy / ln, 6)]


def uses_direction(kind: str, role: str) -> bool:
    return role in DIR_ROLES.get(kind, ())


def dir_line(g, kind: str, eid: str):
    """방향 지문을 잡는 선분 [x1,y1,x2,y2]: 벽은 축선, 문·호스팅 인스턴스는 호스트 벽 축선, 통심선은 선분. 없으면 None(자립 인스턴스)."""
    if kind in ("grid", "refplane"):
        return Q.el(g, eid)["params"]["line"]
    if kind == "door":
        eid = g.q(Q.door_host, eid)
    elif kind == "finst":
        eid = g.q(Q.finst_host, eid)
        if eid is None:
            return None
    return Q.el(g, eid)["params"]["axis"]


# ================================================================ 참조 해석 (그래프 노드: 참조 문자열 하나가 노드 하나)
def ref_resolve(g, ref):
    """참조를 기하로 푼다. 반환:
        ("pt", x, y) | ("line", px, py, dx, dy)(단위 방향) | ("z", z) | ("orphan", 이유)"""
    p = parse_ref(ref)
    if p is None:
        return ("orphan", "bad_ref")
    kind, eid, role = p
    row = Q.el(g, eid)
    if row is None:
        return ("orphan", "target_deleted")
    if row["kind"] != kind:
        return ("orphan", "bad_ref")
    if kind == "wall":
        return _wall_ref(g, eid, role, row)
    if kind == "door":
        return _door_ref(g, eid, role, row)
    if kind == "slab":
        zb, zt = g.q(Q.slab_zrange, eid)
        return ("z", zt if role == "top" else zb)
    if kind == "space":
        ch = row["params"].get("ceiling_height")
        if ch is None:
            return ("orphan", "target_deleted")   # 천장 높이 입력이 지워졌다: 정상적 고아(대상이 사라진 것과 같다)
        return ("z", g.q(Q.level_info, g.q(Q.space_level, eid))[1] + ch)
    if kind == "grid":
        x1, y1, x2, y2 = row["params"]["line"]
        if role == "line" and "arc" in row["params"]:   # 원호 통심선(W2 열 번째 PR)은 직선 참조가 없다: 끝점(start·end)만 잰다
            return ("orphan", "bad_ref")
        if role == "start":
            return ("pt", x1, y1)
        if role == "end":
            return ("pt", x2, y2)
        dx, dy = x2 - x1, y2 - y1
        ln = sqrt(dx * dx + dy * dy)
        return ("line", (x1 + x2) / 2.0, (y1 + y2) / 2.0, dx / ln, dy / ln)   # 길이는 1mm 이상(grid 파라미터 검사)
    if kind == "refplane":   # 참조 평면(W2 서른두 번째 PR): 통심선과 같다(평면 선분의 중점·단위 방향, 끝점). 직선뿐이다
        x1, y1, x2, y2 = row["params"]["line"]
        if role == "start":
            return ("pt", x1, y1)
        if role == "end":
            return ("pt", x2, y2)
        dx, dy = x2 - x1, y2 - y1
        ln = sqrt(dx * dx + dy * dy)
        return ("line", (x1 + x2) / 2.0, (y1 + y2) / 2.0, dx / ln, dy / ln)   # 길이는 1mm 이상(refplane 파라미터 검사)
    if kind == "finst":
        return _finst_ref(g, eid, role, row)
    return ("z", g.q(Q.level_info, eid)[1])


def _finst_ref(g, e, role, row):
    """패밀리 인스턴스(창·기둥 등) 참조. 호스팅: 호스트 축선 위 삽입점(center)·개구부 양 끝(jamb), 자립: 배치점(center)·가장 큰 원 단면(circle).
    그 인스턴스에 없는 역할(자립 인스턴스의 jamb, 원 단면이 없는 기둥의 circle)은 대상이 없는 것과 같아 target_deleted 고아다
    (타입을 바꿔 원 단면이 사라질 수 있다: 조용히 다른 곳을 가리키지 않는다)."""
    p = row["params"]
    h = g.q(Q.finst_host, e)
    if role == "base":
        return ("z", g.q(Q.level_info, g.q(Q.finst_level, e))[1] + p["elevation"])
    if h is not None:
        if role == "circle":
            return ("orphan", "target_deleted")
        x, y, c, s, _ = g.q(Q.wall_frame, h)
        t = p["offset"]
        if role != "center":
            cut = g.q(Q.ifc_spec, e).get("cut")
            if not cut:
                return ("orphan", "target_deleted")
            t += cut["x"][0] if role == "jamb.start" else cut["x"][1]
        if "arc" in Q.el(g, h)["params"]:   # 곡선 벽 호스트(W2 ARC-04): 호 위 점
            return ("pt", *g.q(Q.axis_pt, h, t))
        return ("pt", x + t * c, y + t * s)
    if role in ("jamb.start", "jamb.end"):
        return ("orphan", "target_deleted")
    px, py = p["position"][0], p["position"][1]
    if role == "center":
        return ("pt", px, py)
    best = None
    for b in g.q(Q.ifc_spec, e).get("body") or ():
        pr = b.get("profile") or {}
        if b.get("k") == "extrude" and b.get("plane") == "xy" and pr.get("shape") == "circle" and not b.get("rotate") and (best is None or pr["r"] > best[1]):
            best = (pr["center"], pr["r"])
    if best is None:
        return ("orphan", "target_deleted")
    sn, cs = D._sincos_deg(p.get("rotation", 0.0) or 0.0)
    u, v = best[0][0], best[0][1]
    return ("circle", px + u * cs - v * sn, py + u * sn + v * cs, best[1])


def chain_tail(g, w):
    """분할 이력(succ)을 끝까지 따라간 마지막 벽 id(지워진 벽을 지나도 이어진다). 순환이면 None(불변식 위반: 정상 흐름에서는 없다)."""
    seen, x = {w}, w
    while True:
        nxt = Q.rel_out(g, "succ", x)
        if not nxt:
            return x
        x = nxt[0]
        if x in seen:
            return None
        seen.add(x)


def _wall_ref(g, w, role, row):
    if role in OWN_ROLE:                          # 자기 끝: 이력을 따라가지 않고 이 벽의 같은 끝 역할로 바로 푼다
        role = OWN_ROLE[role]
    elif role in END_ROLES:                       # 분할로 끝을 넘겨준 벽이면 사슬 끝 벽의 같은 역할로 해석한다
        tail = chain_tail(g, w)
        if tail is None:
            return ("orphan", "bad_ref")
        if tail != w:
            if Q.el(g, tail) is None:
                return ("orphan", "successor_deleted")
            return g.q(ref_resolve, make_ref("wall", tail, role))
    p = row["params"]
    if role == "axis.start":
        return ("pt", p["axis"][0], p["axis"][1])
    if role == "axis.end":
        return ("pt", p["axis"][2], p["axis"][3])
    if role in ARC_ROLES or "arc" in p:
        return _arc_wall_ref(g, w, role, p)
    x, y, c, s, length = g.q(Q.wall_frame, w)
    if role in ("trim.start", "trim.end"):
        start, end, _ = g.q(Q.wall_trim, w)
        t = start if role == "trim.start" else end
        return ("pt", x + t * c, y + t * s)
    if role in ("base", "top"):
        elev = g.q(Q.level_info, g.q(Q.wall_level, w))[1]
        return ("z", elev + D.WT.base(p) if role == "base" else elev + D._top_rel(p))   # 바닥 오프셋(22단계)   # 상단 윤곽(21단계)이 있으면 가장 높은 점
    mx, my = x + c * length / 2.0, y + s * length / 2.0      # 직선의 기준점: 축선 중점(그림용, 값에는 쓰이지 않는다)
    if role == "axis":
        return ("line", mx, my, c, s)
    h = p["thickness"] / 2.0 * (1.0 if role == "face.left" else -1.0)
    return ("line", mx - s * h, my + c * h, c, s)           # 왼쪽 법선 = (-s, c)


def _arc_wall_ref(g, w, role, p):
    """곡선 벽(W2 ARC-04)의 역할. 호 역할은 ("arc", 중심 x, y, 면 반지름, 시작각, 부호 있는 중심각)(조인 정리 범위). 끝점은 호 위 점,
    선 역할(axis·face)은 호 가운데의 접선(그림 기준점용: 치수 생성은 곡선 벽의 선 역할을 받지 않는다). 직선 벽의 호 역할은 target_deleted 고아."""
    ai = g.q(Q.wall_arc, w)
    if ai is None:
        return ("orphan", "target_deleted")
    if role in ("base", "top"):
        elev = g.q(Q.level_info, g.q(Q.wall_level, w))[1]
        return ("z", elev + D.WT.base(p) if role == "base" else elev + D._top_rel(p))
    start, end, _ = g.q(Q.wall_trim, w)
    if role in ("trim.start", "trim.end"):
        return ("pt", *g.q(Q.axis_pt, w, start if role == "trim.start" else end))
    cx, cy, r, a0, sg, _ = ai
    if role in ARC_ROLES:
        v = 0.0 if role == "arc" else p["thickness"] / 2.0 * (1.0 if role == "arc.left" else -1.0)
        return ("arc", cx, cy, r - sg * v, a0 + sg * start / r, sg * (end - start) / r)
    m = (start + end) / 2.0
    c, s = g.q(Q.axis_dir, w, m)
    v = 0.0 if role == "axis" else p["thickness"] / 2.0 * (1.0 if role == "face.left" else -1.0)
    mx, my = g.q(Q.axis_pt, w, m, v)
    return ("line", mx, my, c, s)


def _door_ref(g, d, role, row):
    p = row["params"]
    w = g.q(Q.door_host, d)
    if role in ("sill", "head"):
        elev = g.q(Q.level_info, g.q(Q.wall_level, w))[1]
        z = elev + p["sill"]
        return ("z", z if role == "sill" else z + p["height"])
    half = p["width"] / 2.0
    t = p["offset"] + (0.0 if role == "center" else (-half if role == "jamb.start" else half))
    if "arc" in Q.el(g, w)["params"]:   # 곡선 벽 호스트(W2 ARC-04): 호 위 점
        return ("pt", *g.q(Q.axis_pt, w, t))
    x, y, c, s, _ = g.q(Q.wall_frame, w)
    return ("pt", x + t * c, y + t * s)


# ================================================================ 치수 값
def measure(ra, rb, mode=None):
    """두 해석 결과 사이의 거리(mode 없음) 또는 각도(도, "angle")·반지름("radius")·지름("diameter"). ("ok", 값) 또는 ("invalid", 이유).
    평면 거리와 높이 거리는 섞지 않는다. 좌표가 너무 커서 제곱이 넘치면 inf/nan 이 나오는데, 이 값으로 글자를 만들면 터지므로 값 없음(non_finite)으로 낸다."""
    st, v = _measure(ra, rb) if mode is None else _measure_more(ra, rb, mode)
    if st == "ok" and not isfinite(v):
        return ("invalid", "non_finite")
    return st, v


# ---------------------------------------------------------------- 삼각함수(사칙연산과 sqrt 만: libm 의 sin·cos·atan 은 플랫폼마다 끝자리가 다를 수 있다)
PI = 3.141592653589793
DEG = 180.0 / PI


def _atan_small(z):
    """|z| <= 1 의 atan. 반각 공식 atan(z) = 2 atan(z / (1 + sqrt(1 + z²))) 을 두 번 써 |z| < 0.2 로 줄인 뒤 급수 30항(고정)."""
    k = 1.0
    for _ in range(2):
        z = z / (1.0 + sqrt(1.0 + z * z))
        k *= 2.0
    acc, term, z2 = 0.0, z, z * z
    for n in range(30):
        acc += term / (2 * n + 1) * (1.0 if n % 2 == 0 else -1.0)
        term *= z2
    return k * acc


def _atan2_pos(y, x):
    """y > 0 인 atan2(라디안, 0 < 값 < π)."""
    if abs(x) >= y:
        a = _atan_small(y / x)
        return a if x > 0 else a + PI
    return PI / 2.0 - _atan_small(x / y)


def _sincos(t):
    """(sin t, cos t). t 를 [-π, π] 로 줄인 뒤 테일러 급수 고정 항수."""
    t -= round(t / (2.0 * PI)) * 2.0 * PI
    sn, cs, term_s, term_c, t2 = 0.0, 0.0, t, 1.0, t * t
    for n in range(22):
        sn += term_s
        cs += term_c
        term_s *= -t2 / ((2 * n + 2) * (2 * n + 3))
        term_c *= -t2 / ((2 * n + 1) * (2 * n + 2))
    return sn, cs


def _rot(ux, uy, t):
    """단위 벡터 (ux, uy) 를 t 라디안 돌린다."""
    sn, cs = _sincos(t)
    return ux * cs - uy * sn, ux * sn + uy * cs


def _measure_more(ra, rb, mode):
    """W1 1-B 2차(ANN-02): 모델 연관 각도·반지름·지름."""
    if "orphan" in (ra[0], rb[0]):
        return ("invalid", "orphan_ref")
    if mode == "angle":
        if ra[0] != "line" or rb[0] != "line":
            return ("invalid", "mixed")
        if abs(ra[3] * rb[4] - ra[4] * rb[3]) <= PARALLEL_EPS:
            return ("invalid", "parallel")
        return ("ok", _atan2_pos(abs(ra[3] * rb[4] - ra[4] * rb[3]), ra[3] * rb[3] + ra[4] * rb[4]) * DEG)   # 0 < θ < 180
    if mode == "arc":   # 호 길이(W2 ARC-04): 같은 호 하나(a = b)
        if ra[0] != "arc" or ra[1:] != rb[1:]:
            return ("invalid", "mixed")
        return ("ok", ra[3] * abs(ra[5]))
    if ra[0] not in ("circle", "arc") or ra[1:] != rb[1:]:   # 반지름·지름은 같은 원(또는 곡선 벽의 호) 하나(a = b)를 잰다
        return ("invalid", "mixed")
    return ("ok", ra[3] * (2.0 if mode == "diameter" else 1.0))


def _measure(ra, rb):
    ta, tb = ra[0], rb[0]
    if "orphan" in (ta, tb):
        return ("invalid", "orphan_ref")
    if "circle" in (ta, tb) or "arc" in (ta, tb):   # 원은 반지름·지름 치수만, 호(곡선 벽)는 호 길이·반지름·지름 치수만 잰다
        return ("invalid", "mixed")
    if ta == "z" and tb == "z":
        return ("ok", abs(ra[1] - rb[1]))
    if "z" in (ta, tb):
        return ("invalid", "mixed")
    if ta == "pt" and tb == "pt":
        dx, dy = rb[1] - ra[1], rb[2] - ra[2]
        return ("ok", sqrt(dx * dx + dy * dy))
    if ta == "line" and tb == "line":
        if abs(ra[3] * rb[4] - ra[4] * rb[3]) > PARALLEL_EPS:
            return ("invalid", "not_parallel")
        return ("ok", abs(ra[3] * (rb[2] - ra[2]) - ra[4] * (rb[1] - ra[1])))
    pt, ln = (ra, rb) if ta == "pt" else (rb, ra)
    return ("ok", abs(ln[3] * (pt[2] - ln[2]) - ln[4] * (pt[1] - ln[1])))


def _anchor(r):
    """투영 치수의 기준점: 점은 그 점, 선은 기준점(축선·통심선 중점)."""
    return r[1], r[2]


def measure_along(ra, rb, u):
    """W1 연장(ANN-02): 정한 방향 u=[ux,uy] 로 투영한 거리(연속·기준선 치수의 한 칸). ("ok", 값) 또는 ("invalid", 이유).
    선 참조는 u 에 수직이어야 한다(수직이 아니면 선 위 어느 점을 재느냐에 따라 값이 달라진다: skew). 평면 참조만 받는다."""
    if "orphan" in (ra[0], rb[0]):
        return ("invalid", "orphan_ref")
    if ra[0] not in ("pt", "line") or rb[0] not in ("pt", "line"):
        return ("invalid", "mixed")
    for r in (ra, rb):
        if r[0] == "line" and abs(r[3] * u[0] + r[4] * u[1]) > SKEW_EPS:
            return ("invalid", "skew")
    (ax, ay), (bx, by) = _anchor(ra), _anchor(rb)
    v = abs((bx - ax) * u[0] + (by - ay) * u[1])
    return ("ok", v) if isfinite(v) else ("invalid", "non_finite")


def dim_value(g, d):
    """치수 하나의 상태: ("ok", 값) | ("orphan", ((a|b, 이유), ...)) | ("invalid", 이유) | ("gone",).
    두 참조 노드만 읽으므로 두 참조의 값이 그대로면 여기서 전파가 멈춘다(조기 차단)."""
    row = Q.el(g, d)
    if row is None:
        return ("gone",)
    ra = g.q(ref_resolve, row["params"]["a"])
    rb = g.q(ref_resolve, row["params"]["b"])
    bad = tuple((w, r[1]) for w, r in (("a", ra), ("b", rb)) if r[0] == "orphan")
    if bad:
        return ("orphan", bad)
    if "along" in row["params"]:   # 연속·기준선 치수의 한 칸: 정한 방향으로 투영해 잰다
        return measure_along(ra, rb, row["params"]["along"])
    return measure(ra, rb, row["params"].get("measure"))


def dim_flags(g, d):
    """치수의 경고: ("direction_changed:a" | "direction_changed:b", ...). 만들 때 저장한 방향 지문과 지금 벽 축선 방향의 내적이 음수이면 낸다.
    사슬 끝 역할(axis.end, trim.end)은 값을 내는 사슬 끝 벽의 방향도 본다. 고아·무효와는 별개의 경고다(값은 그대로 따라간다)."""
    row = Q.el(g, d)
    if row is None or row["kind"] != "dim":
        return ()
    p = row["params"]
    dirs = p.get("dirs") or {}
    out = []
    for side in ("a", "b"):
        fp = dirs.get(side)
        pr = parse_ref(p[side])
        if fp is None or pr is None:
            continue
        kind, eid, role = pr
        cand = []
        tgt = Q.el(g, eid)
        if tgt is not None and tgt["kind"] == kind:   # 참조 종류와 다른 요소(예전 데이터의 잘못된 참조)는 고아로 해석되니 방향도 보지 않는다
            if kind == "wall":
                cand.append(("wall", eid))
                if role in END_ROLES:
                    tail = chain_tail(g, eid)
                    if tail is not None and tail != eid and Q.el(g, tail) is not None:
                        cand.append(("wall", tail))
            elif kind in ("door", "finst", "grid", "refplane"):
                cand.append((kind, eid))
        for ck, w in cand:
            ln = dir_line(g, ck, w)
            cur = None if ln is None else unit_dir(ln)
            if cur is not None and cur[0] * fp[0] + cur[1] * fp[1] < 0:
                out.append(f"direction_changed:{side}")
                break
    return tuple(out)


def annot_flags(g, a):
    """주석 하나의 경고 목록(치수만 있다)."""
    return g.q(dim_flags, a)


# ================================================================ 태그 텍스트
def fmt_num(v) -> str:
    """mm 값을 글자로. 0.05 미만 차이는 정수로 본다. 유한하지 않은 값은 호출 쪽이 먼저 걸러야 하며, 오면 '-' 로 낸다(터지지 않게)."""
    if not isfinite(v):
        return "-"
    r = round(v)
    return str(int(r)) if abs(v - r) < 0.05 else f"{v:.1f}"


# 프로젝트 단위(W2 마흔한 번째 PR, DATA-07): 길이·각도 문자는 설정한 종류만 새 형식이고, 설정하지 않았으면 이전 형식(fmt_num·fmt_deg)이다. g 는 그래프라서 설정 행을 읽은 질의가 설정이 바뀌면 다시 계산된다
def _fl(g, v) -> str:
    return PU.text("length", PU.of(g), v, fmt_num)


def _fa(g, v) -> str:
    return PU.text("angle", PU.of(g), v, fmt_num)


def _fvol(g, v_mm3, legacy) -> str:
    """체적(mm³) 문자: 체적 단위를 설정했으면 그 형식, 아니면 legacy(v) 문자(경로마다 이전 자릿수가 다르다)."""
    return PU.text("volume", PU.of(g), v_mm3, legacy)


def _farea(g, a_mm2, legacy) -> str:
    return PU.text("area", PU.of(g), a_mm2, legacy)


class _NonFinite(Exception):
    """태그 필드 값이 유한하지 않다(좌표가 너무 커서 길이가 넘쳤다). tag_text 가 받아 invalid:non_finite 로 낸다."""


def _field(g, kind, eid, row, name):
    p = row["params"]
    if name == "name":
        return p["name"]
    if name == "keynote":
        k = g.q(keynote_of, kind, eid)
        return "-" if k is None else k
    if name == "ifc_class":   # 다중 범주 태그(ANN-08)
        return K.FIXED_IFC_CLASS.get(kind) or row.get("ifc_class") or "-"
    if kind in ("finst", "roof", "railing"):
        return _field_finst(g, kind, eid, row, name)
    if kind == "beam":
        return _field_beam(g, eid, row, name)
    if kind in ("beamsys", "truss"):
        return _field_owner(g, kind, eid, row, name)
    if kind == "foundation":
        return _field_foundation(g, eid, row, name)
    if kind == "wallsweep":
        return _field_wallsweep(g, eid, row, name)
    if name in ("width", "height", "sill", "thickness", "elevation", "top_offset"):
        return _fl(g, p[name])
    if kind in ("slab", "space", "stair"):
        return _field_more(g, kind, eid, p, name)
    if kind == "wall":
        lv = g.q(Q.wall_level, eid)
        if name == "length":
            n = g.q(Q.wall_length, eid)
            if not isfinite(n):
                raise _NonFinite()
            return _fl(g, n)
        pset = "Pset_WallCommon"
    else:
        w = g.q(Q.door_host, eid)
        lv = g.q(Q.wall_level, w)
        if name == "host":
            return Q.el(g, w)["params"]["name"]
        pset = "Pset_DoorCommon"
    if name == "level":
        return g.q(Q.level_info, lv)[0]
    if name == "material":
        m = Q.material(g, eid)
        return "-" if m is None else str(m)
    v = Q.psets(g, eid).get(pset, {}).get("FireRating")
    return "-" if v is None else str(v)


def keynote_of(g, kind, eid):
    """요소의 키노트 키(없으면 None). 패밀리 인스턴스에 없으면 패밀리 타입의 키노트를 따른다(Revit 은 키노트가 타입 파라미터)."""
    v = Q.psets(g, eid).get(KEYNOTE_PSET, {}).get(KEYNOTE_PROP)
    if v is None and kind == "finst":
        t = Q.rel_out(g, "of_type", eid)
        v = Q.psets(g, t[0]).get(KEYNOTE_PSET, {}).get(KEYNOTE_PROP) if t else None
    return v if isinstance(v, str) and v else None


def _field_beam(g, eid, row, name):
    """보 태그 필드(W2 스물한 번째 PR). 유형이 없는 보의 type 은 '-'. 길이는 기둥·보 면으로 자른 뒤 축 길이(경사 보는 실길이, 곡선 보는 호 길이)."""
    p = row["params"]
    if name == "material":
        m = Q.material(g, eid)
        return "-" if m is None else str(m)
    if name == "level":
        return g.q(Q.level_info, g.q(Q.beam_level, eid))[0]
    if name == "type":
        t = Q.el(g, p.get("btype"))
        return "-" if t is None else t["params"]["name"]
    if name == "section":
        return BM.section_label(p["section"])
    if name == "size":
        return BM.size_label(p["section"])
    if name in ("width", "depth"):
        return _fl(g, p["section"][name])
    if name == "length":
        n = g.q(Q.beam_measure, eid)[1]
        if not isfinite(n):
            raise _NonFinite()
        return _fl(g, n)
    return _fl(g, p["offset"])   # offset


def _field_wallsweep(g, eid, row, name):
    """벽 스윕·리빌 태그 필드(W2 서른한 번째 PR). 호스트를 읽을 수 없어 형상이 없으면 length·volume 은 -, 호스트 레벨이 없으면 level 도 -."""
    from dobim_core import wallsweep_q as WQ
    from dobim_core import wallsweeps as WS
    p = row["params"]
    host = p["host"]
    hr = Q.el(g, host)
    hw = hr is not None and hr["kind"] == "wall"
    if name == "material":
        return str(p["material"]) if "material" in p else "-"
    if name == "level":
        return g.q(Q.level_info, g.q(Q.wall_level, host))[0] if hw else "-"
    if name == "mode":
        return {"sweep": "스윕", "reveal": "리빌"}[p["mode"]]
    if name == "face":
        return {"exterior": "바깥", "interior": "안"}[p["face"]]
    loop = WS.profile_loop(p)
    if name == "depth":
        return _fl(g, max(q[0] for q in loop))
    if name == "height":
        return _fl(g, max(q[1] for q in loop) - min(q[1] for q in loop))
    if name == "z":
        return _fl(g, float(p.get("z", 0.0)))
    m = g.q(WQ.item_measure, host, f"{p['mode']}:{eid}") if hw else None
    if m is None:
        return "-"
    return _fl(g, m[0]) if name == "length" else _fvol(g, m[2], lambda v: f"{v / 1e9:.4f}")   # volume


def _field_foundation(g, eid, row, name):
    """구조 기초 태그 필드(W2 스물아홉 번째 PR). 유형이 없는 기초의 type 은 -, 길이가 없는 줄 기초의 length 는 -, 호스트를 읽을 수 없어 형상이 없으면 넓이·체적·윗면은 -."""
    p = row["params"]
    if name == "material":
        m = Q.material(g, eid)
        return "-" if m is None else str(m)
    if name == "level":
        return g.q(Q.level_info, g.q(Q.foundation_level, eid))[0]
    if name == "type":
        t = Q.el(g, p.get("ftype"))
        return "-" if t is None else t["params"]["name"]
    if name == "form":
        return {"isolated": "독립", "strip": "줄"}[p["form"]]
    if name in ("width", "thickness"):
        return _fl(g, p[name])
    if name == "length":
        return _fl(g, p["length"]) if "length" in p else "-"
    gm = g.q(Q.foundation_geom, eid)
    if gm is None:
        return "-"
    if name == "top":
        return _fl(g, gm[2] - gm[4])
    m = g.q(Q.foundation_measure, eid)
    if name == "area":
        return _farea(g, m[0], lambda v: f"{v / 1e6:.2f}")
    return _fvol(g, m[1], lambda v: f"{v / 1e9:.3f}")   # volume


def _field_owner(g, kind, eid, row, name):
    """보 시스템·트러스 태그 필드(W2 스물다섯 번째 PR). 보 유형 행이 없으면(가져온 뒤 정의를 못 되살림) 유형·단면은 '-'."""
    p = row["params"]
    if name == "material":
        m = Q.material(g, eid)
        return "-" if m is None else str(m)
    if name == "level":
        return g.q(Q.level_info, Q.rel_out(g, "on_level", eid)[0])[0]
    tt = Q.el(g, p.get("btype"))
    if name == "type":
        return "-" if tt is None else tt["params"]["name"]
    if name == "web_type":
        wt = Q.el(g, p.get("wtype", p.get("btype")))
        return "-" if wt is None else wt["params"]["name"]
    if name == "section":
        return "-" if tt is None else BM.section_label(tt["params"]["section"])
    if name == "size":
        return "-" if tt is None else BM.size_label(tt["params"]["section"])
    if name == "spacing":
        return _fl(g, p["spacing"]) if "spacing" in p else "-"
    if name == "count":
        return str(len(p["children"]))
    if name == "angle":
        return _fa(g, p["angle"])
    if name == "pattern":
        return {"pratt": "Pratt", "howe": "Howe", "warren": "Warren"}[p["pattern"]]
    if name == "panels":
        return str(p["panels"])
    if name == "height":
        return _fl(g, p["height"])
    if name == "length":   # 트러스: 하현 기준선 길이(경사 트러스는 실길이)
        n = sqrt((p["end"][0] - p["start"][0]) ** 2 + (p["end"][1] - p["start"][1]) ** 2 + (p.get("end_offset", p["offset"]) - p["offset"]) ** 2)
        if not isfinite(n):
            raise _NonFinite()
        return _fl(g, n)
    return _fl(g, p["offset"])   # offset


def owner_tagframe(g, target):
    """보 시스템·트러스 태그가 놓일 자리 (x, y, 방향 x, 방향 y)(W2 스물다섯 번째 PR): 보 시스템은 경계 무게중심과 작은 보 방향, 트러스는 두 점의 가운데와 진행 방향(평면)."""
    row = Q.el(g, target)
    p = row["params"]
    if row["kind"] == "beamsys":
        x, y = D.polygon_centroid(p["boundary"])
        sn, cs = K.sincos_deg(float(p["angle"]))
        return (x, y, cs, sn)
    dx, dy = p["end"][0] - p["start"][0], p["end"][1] - p["start"][1]
    ln = sqrt(dx * dx + dy * dy)
    return ((p["start"][0] + p["end"][0]) / 2.0, (p["start"][1] + p["end"][1]) / 2.0, dx / ln, dy / ln)


def _field_finst(g, kind, eid, row, name):
    """패밀리 인스턴스(창·기둥 등)·지붕·난간 태그 필드(W1 1-B 2차). 자립 인스턴스에 없는 값(폭·높이·호스트)은 '-'."""
    p = row["params"]
    if name == "material":
        m = Q.material(g, eid)
        return "-" if m is None else str(m)
    if name == "level":
        lv = g.q(Q.finst_level, eid) if kind == "finst" else Q.rel_out(g, "on_level", eid)[0]
        return g.q(Q.level_info, lv)[0]
    if name == "category":
        c = row.get("ifc_class") or "-"
        return FINST_CATEGORY.get(c, c)
    if name == "family":
        return str(row.get("family_id") or "-")
    if name == "host":
        h = g.q(Q.finst_host, eid)
        return "-" if h is None else Q.el(g, h)["params"]["name"]
    if name in ("width", "height") and name not in p:
        return "-"
    return _fl(g, p[name])   # width·height(호스팅 개구부)·elevation


def _field_more(g, kind, eid, p, name):
    """슬래브·공간·계단 태그 필드(W1 1-B)."""
    if name == "level":
        return g.q(Q.level_info, Q.rel_out(g, "on_level", eid)[0])[0]
    if name == "material":
        m = Q.material(g, eid)
        return "-" if m is None else str(m)
    if name == "area":   # 경계 면적에서 개구부(슬래브)·구멍(공간)을 뺀다
        return D.area_label(g, p["boundary"], p.get("openings" if kind == "slab" else "holes", ()))
    if name == "category":
        return p["category"] or "-"
    return str(p[name])   # risers


def tag_text(g, t):
    """태그 하나의 상태: ("ok", 글) | ("orphan", ((target, 이유),)) | ("invalid", 이유) | ("gone",)."""
    row = Q.el(g, t)
    if row is None:
        return ("gone",)
    p = row["params"]
    tgt = Q.el(g, p["target"])
    if tgt is None:
        return ("orphan", (("target", "target_deleted"),))
    if tgt["kind"] not in TAG_FIELDS or any(f not in TAG_ALLOWED[tgt["kind"]] for f in p["fields"]):
        return ("orphan", (("target", "bad_ref"),))
    try:
        return ("ok", " ".join(_field(g, tgt["kind"], p["target"], tgt, f) for f in p["fields"]))
    except _NonFinite:
        return ("invalid", "non_finite")


def annot_state(g, a):
    """주석 하나의 값 상태(차등 시험·annot.list·annot.check 가 쓰는 단일 입구)."""
    row = Q.el(g, a)
    if row is None:
        return ("gone",)
    return (row["kind"], *(g.q(dim_value, a) if row["kind"] == "dim" else g.q(tag_text, a)))


# ================================================================ 그림 (뷰 좌표, SVG 내보내기용)
def _r(*vals):
    # + 0.0 은 -0.0 을 0.0 으로 바꾼다: 증분 그래프는 값이 같으면(-0.0 == 0.0) 옛 값을 그대로 두므로, 부호 있는 0 이 남으면
    # 기준 그래프와 해시가 달라진다(축선 반전을 섞은 임의 편집열이 찾았다)
    return tuple(round(v, RND) + 0.0 for v in vals)


def _foot(pt, ln):
    t = (pt[1] - ln[1]) * ln[3] + (pt[2] - ln[2]) * ln[4]
    return ("pt", ln[1] + t * ln[3], ln[2] + t * ln[4])


def dim_ends(g, p, ra, rb):
    """치수가 재는 두 점 (뷰 좌표). 평면: 점-점은 그대로, 점-선·선-선은 수선의 발. 높이: 뷰 좌표 (s, z)."""
    if ra[0] == "z":
        cfg = g.q(D.view_cfg, p["view"])
        at = p.get("at") or [0.0, 0.0]
        s = D._sw(cfg, at)[0] if cfg is not None and cfg[0] != "plan" else at[0]
        return (s, ra[1]), (s, rb[1])
    if ra[0] == "line" and rb[0] == "line":
        ra = ("pt", ra[1], ra[2])
    if ra[0] == "line":
        ra = _foot(rb, ra)
    if rb[0] == "line":
        rb = _foot(ra, rb)
    return (ra[1], ra[2]), (rb[1], rb[2])


def dim_geometry(g, p, ra, rb):
    """치수 그림: 보조선 2개, 치수선, 글 위치·방향. 모두 뷰 좌표. 치수선은 재는 방향의 왼쪽으로 off 만큼 떨어진다."""
    (ax, ay), (bx, by) = dim_ends(g, p, ra, rb)
    dx, dy = bx - ax, by - ay
    ln = sqrt(dx * dx + dy * dy)
    ux, uy = (dx / ln, dy / ln) if ln > 1e-9 else (1.0, 0.0)
    nx, ny = -uy, ux
    off = p["off"]
    ox, oy = nx * off, ny * off
    ext = 150.0 if off >= 0 else -150.0                # 보조선이 치수선을 넘는 길이
    e0 = _r(ax, ay, ax + ox + nx * ext, ay + oy + ny * ext)
    e1 = _r(bx, by, bx + ox + nx * ext, by + oy + ny * ext)
    line = _r(ax + ox, ay + oy, bx + ox, by + oy)
    return e0, e1, line, _r((ax + bx) / 2.0 + ox, (ay + by) / 2.0 + oy), _r(ux, uy)


def along_geometry(p, ra, rb):
    """연속·기준선 치수 한 칸의 그림(선형 치수와 같은 꼴: 보조선 2개, 치수선, 글 위치, 글 방향). 평면 좌표.
    치수선은 params.dl 을 지나고 params.along 방향인 고정 직선 위에 놓인다(요소가 움직여도 치수선 자리는 그대로, 보조선 길이와 값이 따라간다).
    보조선은 참조의 기준점(점은 그 점, 선은 중점)에서 치수선까지 수직으로 긋고 치수선을 150 넘긴다."""
    ux, uy = p["along"]
    lx, ly = p["dl"]
    out = []
    for r in (ra, rb):
        x, y = _anchor(r)
        t = (x - lx) * ux + (y - ly) * uy
        qx, qy = lx + t * ux, ly + t * uy             # 치수선 위의 발
        nx, ny = qx - x, qy - y
        ln = sqrt(nx * nx + ny * ny)
        nx, ny = (nx / ln, ny / ln) if ln > 1e-9 else (-uy, ux)
        out.append((x, y, qx, qy, nx, ny))
    (ax, ay, aqx, aqy, anx, any_), (bx, by, bqx, bqy, bnx, bny) = out
    e0 = _r(ax, ay, aqx + anx * 150.0, aqy + any_ * 150.0)
    e1 = _r(bx, by, bqx + bnx * 150.0, bqy + bny * 150.0)
    sx, sy = (ux, uy) if (bqx - aqx) * ux + (bqy - aqy) * uy >= 0 else (-ux, -uy)   # 글 방향은 a 에서 b 로
    return e0, e1, _r(aqx, aqy, bqx, bqy), _r((aqx + bqx) / 2.0, (aqy + bqy) / 2.0), _r(sx, sy)


def fmt_deg(v) -> str:
    return f"{v:.2f}".rstrip("0").rstrip(".") + "°"   # 2D 작도 각도 치수(drafting.fmt_deg)와 같은 꼴


def more_geometry(p, ra, rb, value, u=None):
    """각도·반지름·지름 치수 그림 (선분들, 눈금들 (x, y, 접선 ux, uy), 글, 글 위치, 글 방향). 평면 좌표. 그릴 수 없으면 None(꼭짓점이 너무 멀다).
    각도: 두 선의 교점에서 반지름 |off|(0 이면 600) 의 호를 a 방향에서 b 방향으로 그린다. off 가 음수면 맞꼭지각 쪽(값은 같다).
    반지름: 원 중심에서 45도 방향으로 원둘레까지. 지름: 중심을 지나는 45도 선분. u = 프로젝트 단위 params(없으면 이전 문자 형식)."""
    mode = p["measure"]
    if mode == "angle":
        ax, ay, adx, ady = ra[1], ra[2], ra[3], ra[4]
        bx, by, bdx, bdy = rb[1], rb[2], rb[3], rb[4]
        cr = adx * bdy - ady * bdx
        t = ((bx - ax) * bdy - (by - ay) * bdx) / cr
        px, py = ax + t * adx, ay + t * ady
        if not (isfinite(px) and isfinite(py)) or abs(px) > FAR_VERTEX or abs(py) > FAR_VERTEX:
            return None
        rad = abs(p["off"]) if abs(p["off"]) >= 1.0 else 600.0
        sg = 1.0 if cr > 0 else -1.0
        s0 = -1.0 if p["off"] < 0 else 1.0
        d0 = (adx * s0, ady * s0)                    # 호의 시작 방향(음수 off = 맞꼭지각 쪽)
        th = sg * value / DEG
        dirs = [_rot(d0[0], d0[1], th * i / ARC_N) for i in range(ARC_N + 1)]
        pts = [(px + rad * ux, py + rad * uy) for ux, uy in dirs]
        d1, dm = dirs[-1], _rot(d0[0], d0[1], th / 2.0)
        ext = rad + 150.0
        segs = [_r(px, py, px + ext * d0[0], py + ext * d0[1]), _r(px, py, px + ext * d1[0], py + ext * d1[1])]
        segs += [_r(*pts[i], *pts[i + 1]) for i in range(ARC_N)]
        ticks = (_r(*pts[0], -d0[1] * sg, d0[0] * sg), _r(*pts[-1], -d1[1] * sg, d1[0] * sg))
        return tuple(segs), ticks, PU.text("angle", u, value, fmt_deg), _r(px + rad * dm[0], py + rad * dm[1]), _r(-dm[1] * sg, dm[0] * sg)
    if ra[0] == "arc":   # 곡선 벽의 호(W2 ARC-04): 호 길이·반지름·지름
        return _arc_geometry(p, ra, value, u)
    cx, cy, r = ra[1], ra[2], ra[3]
    k = sqrt(0.5)
    rim = (cx + r * k, cy + r * k)
    if mode == "radius":
        seg, ticks, txt, tpos = _r(cx, cy, *rim), (_r(*rim, k, k),), "R" + PU.text("length", u, value, fmt_num), _r(cx + r * k / 2.0, cy + r * k / 2.0)
    else:
        seg, ticks, txt, tpos = _r(cx - r * k, cy - r * k, *rim), (_r(cx - r * k, cy - r * k, k, k), _r(*rim, k, k)), "Ø" + PU.text("length", u, value, fmt_num), _r(cx, cy)
    return (seg,), ticks, txt, tpos, _r(k, k)


def _arc_geometry(p, ra, value, u=None):
    """곡선 벽 호 참조의 치수 그림(more_geometry 와 같은 꼴). 호 길이: 같은 중심 반지름 (면 반지름 + off)(off 음수면 중심 쪽)의 호와
    양 끝의 반지름 방향 보조선(면에서 치수선 너머 150), 양 끝 눈금, 가운데 글(값). 반지름: 중심에서 호 가운데까지, 지름: 호 가운데를 지나는 지름."""
    cx, cy, r, th0, dth = ra[1], ra[2], ra[3], ra[4], ra[5]
    sm, cm = _sincos(th0 + dth / 2.0)
    mode = p["measure"]
    if mode != "arc":
        rim = (cx + r * cm, cy + r * sm)
        if mode == "radius":
            return (_r(cx, cy, *rim),), (_r(*rim, cm, sm),), "R" + PU.text("length", u, value, fmt_num), _r(cx + r * cm / 2.0, cy + r * sm / 2.0), _r(cm, sm)
        far = (cx - r * cm, cy - r * sm)
        return (_r(*far, *rim),), (_r(*far, cm, sm), _r(*rim, cm, sm)), "Ø" + PU.text("length", u, value, fmt_num), _r(cx, cy), _r(cm, sm)
    rd = r + p["off"]
    if rd <= 1.0:
        rd = r + 600.0
    out = 1.0 if rd >= r else -1.0
    n = max(2, min(ARC_N * 4, int(abs(dth) / (PI / 36.0)) + 2))   # 5도 이하 간격
    pts = []
    for i in range(n + 1):
        sn, cs = _sincos(th0 + dth * i / n)
        pts.append((cx + rd * cs, cy + rd * sn))
    segs = [_r(*pts[i], *pts[i + 1]) for i in range(n)]
    ticks = []
    for th in (th0, th0 + dth):
        sn, cs = _sincos(th)
        segs.append(_r(cx + r * cs, cy + r * sn, cx + (rd + out * 150.0) * cs, cy + (rd + out * 150.0) * sn))
        ticks.append(_r(cx + rd * cs, cy + rd * sn, -sn, cs))
    tdir = (-sm, cm) if dth > 0 else (sm, -cm)   # 글은 호의 진행 방향(가운데 접선)
    if tdir[0] < -1e-9 or (abs(tdir[0]) <= 1e-9 and tdir[1] < 0):   # 글이 거꾸로 서지 않게
        tdir = (-tdir[0], -tdir[1])
    return tuple(segs), tuple(ticks), PU.text("length", u, value, fmt_num), _r(cx + rd * cm, cy + rd * sm), _r(*tdir)


def annot_draw(g, a):
    """주석 하나의 그림 항목. 정상이면 ("dim"|"tag", ...), 고아·무효면 ("orphan", id, 종류, 이유, x, y)."""
    row = Q.el(g, a)
    if row is None:
        return None
    p = row["params"]
    kind = row["kind"]
    st = g.q(dim_value if kind == "dim" else tag_text, a)
    if st[0] == "orphan":
        return ("orphan", a, kind, st[1][0][1], *_r(*p["home"]))
    if st[0] != "ok":
        return ("invalid", a, kind, st[1], *_r(*p["home"]))
    if kind == "dim" and "measure" in p:   # W1 1-B 2차: 각도·반지름·지름(그림 항목 adim). 선형 치수의 그림은 이전과 같다
        ra, rb = g.q(ref_resolve, p["a"]), g.q(ref_resolve, p["b"])
        geo = more_geometry(p, ra, rb, st[1], PU.with_override(PU.of(g), "angle" if p["measure"] == "angle" else "length", p.get("fmt")))   # 치수 형식 덮어쓰기(W2 마흔네 번째 PR)가 프로젝트 단위보다 먼저다
        if geo is None:
            return ("invalid", a, kind, "far_vertex", *_r(*p["home"]))
        if not all(isfinite(v) for part in (*geo[0], *geo[1], geo[3], geo[4]) for v in part):
            return ("invalid", a, kind, "non_finite", *_r(*p["home"]))
        return ("adim", a, *geo)
    if kind == "dim":
        ra, rb = g.q(ref_resolve, p["a"]), g.q(ref_resolve, p["b"])
        # 연속·기준선 치수(W1 연장 ANN-02)는 고정 치수선 위에 그린다. 그림 항목은 선형 치수("dim")와 같은 꼴이라 내보내기 경로는 그대로다
        e0, e1, line, tpos, u = along_geometry(p, ra, rb) if "along" in p else dim_geometry(g, p, ra, rb)
        if not all(isfinite(v) for part in (e0, e1, line, tpos, u) for v in part):   # 값은 유한해도 보조선 계산이 넘칠 수 있다
            return ("invalid", a, kind, "non_finite", *_r(*p["home"]))
        return ("dim", a, e0, e1, line, "EQ" if p.get("eq") == "eq" else PU.text("length", PU.with_override(PU.of(g), "length", p.get("fmt")), st[1], fmt_num), tpos, u)   # 균등(EQ) 치수(W2 서른일곱 번째 PR): 칸 값 대신 EQ(show=value 면 값). 잠금 자물쇠는 그리지 않는다(Revit 도 인쇄하지 않는다)
    sec = g.q(view_type, p["view"]) in SECTION_VIEW_TYPES   # 단면·입면 뷰의 태그(W2 스물일곱 번째 PR): 대표점은 뷰의 (가로, 높이)이고 보이지 않으면 그리지 않는다
    if sec:
        anc = g.q(tag_view_anchor, p["view"], p["target"])
        if anc is None:
            return None
        ax, ay = anc
    else:
        ax, ay = tag_anchor(g, p["target"])
    if not (isfinite(ax) and isfinite(ay)):
        return ("invalid", a, kind, "non_finite", *_r(*p["home"]))
    axis = p.get("align") == "axis" and not sec   # 보 축 방향 글은 평면 전용(단면·입면에는 방향을 정할 평면 축이 없다)
    d = None
    if axis:   # 보 축 방향 태그(W2 스물한 번째 PR): 여섯째 값 = 보 진행 방향(단위 벡터). 글은 이 방향으로 눕고 거꾸로 서지 않게 내보낸다
        tx, ty = (g.q(Q.beam_tagpos, p["target"]) if Q.el(g, p["target"])["kind"] == "beam" else owner_tagframe(g, p["target"]))[2:]   # 보 시스템·트러스(W2 스물다섯 번째 PR)
        d = (round(tx, 6) + 0.0, round(ty, 6) + 0.0)
    lab = _r(ax + p["off"][0], ay + p["off"][1])
    if "leader" not in p and "side" not in p:   # 지시선·글 자리 옵션(W2 스물여섯 번째 PR)이 없는 태그: 이전 항목 모양 그대로
        return ("tag", a, _r(ax, ay), lab, st[1], d) if axis else ("tag", a, _r(ax, ay), lab, st[1])
    # 옵션이 있는 태그: ("tag", id, 기준점, 글 자리, 글, 보 진행 방향 | None, 지시선 꺾은선 점들, 글 맞춤("start"·"middle"·"end"))
    pts = tag_leader_pts(p, (ax, ay), lab, axis)
    if not all(isfinite(v) for pt in pts for v in pt):
        return ("invalid", a, kind, "non_finite", *_r(*p["home"]))
    return ("tag", a, _r(ax, ay), lab, st[1], d, pts, p.get("side", "start"))


def tag_leader_pts(p, anc, lab, axis):
    """태그 지시선의 꺾은선 점들(뷰 좌표). 시작점 = 부착 끝점(대상 대표점) 또는 자유 끝점(대표점 + tip), 꺾임점(대표점 + bend)이 있으면 그다음, 끝 = 글 자리.
    지시선이 없으면 빈 튜플. params.leader 가 없으면 지시선 태그(가로 글)는 켜짐·부착, 보 축 방향 태그는 꺼짐이다(이전 모양).
    모든 점은 대표점 기준 간격이라 대상을 옮기면 글·끝점·꺾임점이 함께 따라간다. 예외: 끝점이 fixed(W2 스물일곱 번째 PR)면 tip 이 뷰 좌표 절대 값이라 그 끝점은 대상을 옮겨도 그 자리에 남는다."""
    ld = p.get("leader")
    if not (ld.get("on", True) if ld is not None else not axis):
        return ()
    ld = ld or {}
    if ld.get("end") == "fixed":   # 절대 끝점(W2 스물일곱 번째 PR): 뷰 좌표 그대로, 대상을 옮겨도 그 자리에 남는다
        tip = (ld["tip"][0], ld["tip"][1])
    else:
        tip = (anc[0] + ld["tip"][0], anc[1] + ld["tip"][1]) if ld.get("end") == "free" else anc
    pts = [_r(*tip)]
    if "bend" in ld:
        pts.append(_r(anc[0] + ld["bend"][0], anc[1] + ld["bend"][1]))
    pts.append(tuple(lab))
    out = [pts[0]]
    for pt in pts[1:]:
        if pt != out[-1]:   # 겹친 점은 한 번만(길이 0 선분을 그리지 않는다)
            out.append(pt)
    return tuple(out) if len(out) >= 2 else ()


def tag_anchor(g, target):
    """태그가 가리키는 대상의 평면 대표점: 벽은 축선 중점, 문은 중심, 슬래브·공간·지붕은 경계 무게중심, 계단은 걸음선 중점,
    패밀리 인스턴스는 삽입점, 난간은 경로 가운데 선분의 중점, 보는 자른 뒤 축의 가운데(곡선 보는 호 가운데, W2 스물한 번째 PR)."""
    row = Q.el(g, target)
    if row["kind"] == "beam":
        return g.q(Q.beam_tagpos, target)[:2]
    if row["kind"] in ("beamsys", "truss"):   # 보 시스템(경계 무게중심)·트러스(두 점의 가운데, W2 스물다섯 번째 PR)
        return owner_tagframe(g, target)[:2]
    if row["kind"] == "wallsweep":   # 벽 스윕·리빌(W2 서른한 번째 PR): 첫 조각의 가운데(형상이 없으면 유한하지 않은 값 -> 무효 non_finite)
        from dobim_core import wallsweep_q as WQ
        return g.q(WQ.sweep_tagpos, target) or (float("nan"), float("nan"))
    if row["kind"] == "foundation":   # 구조 기초(W2 스물아홉 번째 PR): 평면 다각형의 무게중심(형상이 없으면 유한하지 않은 값 -> 무효 non_finite)
        gm = g.q(Q.foundation_geom, target)
        return D.polygon_centroid([list(q) for q in gm[0]]) if gm is not None else (float("nan"), float("nan"))
    if row["kind"] in ("slab", "space", "roof"):
        return D.polygon_centroid(row["params"]["boundary"])
    if row["kind"] == "finst":   # 창·기둥: 삽입점(호스팅은 호스트 축선 위)
        r = g.q(ref_resolve, make_ref("finst", target, "center"))
        return (r[1], r[2])
    if row["kind"] == "railing":   # 난간: 경로 가운데 선분의 중점
        path = row["params"]["path"]
        i = max(1, len(path) // 2)
        return ((path[i - 1][0] + path[i][0]) / 2.0, (path[i - 1][1] + path[i][1]) / 2.0)
    if row["kind"] == "stair" and "sketch" in row["params"]:   # 스케치 계단(W2 열일곱 번째 PR): 보행선 가운데 점
        lay = K.stair_sketch_layout(row["params"])
        return K.sketch_walk_pt(lay, lay["length"] / 2.0)[0]
    if row["kind"] == "stair" and "spiral" in row["params"]:   # 방사 계단(W2 열일곱 번째 PR): 폭 가운데 원 위 가운데 각의 점
        sp = row["params"]["spiral"]
        return K._spiral_pt(sp["center"], sp["r_in"] + row["params"]["width"] / 2.0, sp["start"] + sp["sweep"] / 2.0)
    if row["kind"] == "stair":
        x0, y0, x1, y1 = row["params"]["run"]
        return ((x0 + x1) / 2.0, (y0 + y1) / 2.0)
    if row["kind"] == "wall":
        if "arc" in row["params"]:   # 곡선 벽(W2 ARC-04): 호 가운데 점
            return g.q(Q.axis_pt, target, g.q(Q.axis_len, target) / 2.0)
        x, y, c, s, length = g.q(Q.wall_frame, target)
        return (x + c * length / 2.0, y + s * length / 2.0)
    r = g.q(ref_resolve, make_ref("door", target, "center"))
    return (r[1], r[2])


# ================================================================ 단면·입면 뷰의 태그 (W2 스물일곱 번째 PR)
SECTION_VIEW_TYPES = ("section", "elevation")
# 대상 종류 -> (뷰가 그리는지 묻는 범위 질의, 요소 하나의 선분 질의들, 채움 질의들): 단면·입면에서 그 요소가 실제로 그려진 모양(가림 판정이 끝난 선·절단 채움)이다
_VIEW_PARTS = {
    "wall": (D.scope_walls, (D.vwall_lines,), (D.vcut_rects,)),
    "finst": (D.scope_fams, (D.fam_lines,), (D.vfam_cut_rects,)),   # 호스트 없이 서는 패밀리 인스턴스(기둥 등). 호스팅 창은 아래 _hosted_anchor
    "slab": (D.scope_slabs, (D.slab_lines,), (D.slab_cut_rects,)),
    "stair": (D.scope_stairs, (D.stair_lines,), (D.stair_cut_rects,)),
    "railing": (D.scope_railings, (D.railing_lines,), ()),
    "roof": (D.scope_roofs, (D.roof_lines,), (D.roof_cut_rects,)),
    "beam": (D.scope_beams, (D.beam_lines,), (D.beam_fills,)),
    "foundation": (D.scope_found, (D.found_lines,), (D.found_fills,)),   # 구조 기초(W2 스물아홉 번째 PR)
    "wallsweep": (D.DS.scope_rows, (D.DS.row_lines,), (D.DS.row_fills,)),   # 벽 스윕·리빌 인스턴스 행(W2 서른한 번째 PR)
}


def view_type(g, v):
    """뷰의 종류(plan·section·elevation ...). 뷰가 아니면 None."""
    row = Q.el(g, v)
    return None if row is None or row["kind"] != "view" else row["params"]["type"]


def tag_anchor_in(g, view, target):
    """태그 대표점(뷰 좌표). 평면 뷰는 평면 좌표(tag_anchor), 단면·입면 뷰는 뷰의 (가로, 높이)다.
    단면·입면 뷰에서 대상이 보이지 않으면(범위 밖이거나 다른 요소에 가려져 그려진 선이 없다) None."""
    if g.q(view_type, view) in SECTION_VIEW_TYPES:
        return g.q(tag_view_anchor, view, target)
    return tag_anchor(g, target)


def tag_view_anchor(g, v, target):
    """단면·입면 뷰의 태그 대표점 (s, z)(뷰 가로 좌표, 높이 mm) 또는 None(이 뷰에 보이지 않음).
    - 호스팅 문·창: 호스트 축선 위 중심의 가로 위치, 개구부 높이의 가운데. 보이는 깊이 안이고 호스트 벽의 그려진 선 중 개구부 둘레(문설주·인방·문턱) 끝점이 남아 있어야 보인다(가려졌으면 선이 지워진다).
    - 그 밖(벽·슬래브·계단·난간·지붕·보·자립 인스턴스): 그 요소가 이 뷰에 실제로 그려진 선·절단 채움의 경계 상자 가운데. 그려진 것이 없으면 보이지 않는다.
    대표점은 이 파생값이라 대상을 옮기면 따라간다. 뷰의 잘라내기(crop) 밖이면 보이지 않는다."""
    cfg = g.q(D.view_cfg, v)
    row = Q.el(g, target)
    if cfg is None or cfg[0] not in ("sec", "elev") or row is None:
        return None
    kind = row["kind"]
    if kind == "door" or (kind == "finst" and g.q(Q.finst_host, target)):
        pt = _hosted_anchor(g, v, cfg, kind, target)
    else:
        pt = _drawn_anchor(g, v, kind, target)
    if pt is None or not (isfinite(pt[0]) and isfinite(pt[1])):
        return None
    crop = g.q(D.view_opts, v).get("crop")
    if crop is not None and not (crop[0] - D.EPS <= pt[0] <= crop[2] + D.EPS and crop[1] - D.EPS <= pt[1] <= crop[3] + D.EPS):
        return None
    return pt


def _drawn_anchor(g, v, kind, e):
    spec = _VIEW_PARTS.get(kind)
    if spec is None or e not in g.q(spec[0], v):
        return None
    xs, ys = [], []
    for fn in spec[1]:
        for ln in g.q(fn, v, e):
            xs += [ln[1], ln[3]]
            ys += [ln[2], ln[4]]
    for fn in spec[2]:
        for poly in g.q(fn, v, e):
            xs += [p[0] for p in poly]
            ys += [p[1] for p in poly]
    if not xs:
        return None
    return (round((min(xs) + max(xs)) / 2.0, 3) + 0.0, round((min(ys) + max(ys)) / 2.0, 3) + 0.0)


def _hosted_anchor(g, v, cfg, kind, d):
    hosts = Q.rel_in(g, "hosts", d)
    w = hosts[0] if hosts else None
    wr = Q.el(g, w) if w is not None else None
    if wr is None or wr["kind"] != "wall" or w not in g.q(D.scope_walls, v):
        return None
    _, elev = g.q(Q.level_info, g.q(Q.wall_level, w))
    box = g.q(D.hosted_opening, d, elev)   # (u0, u1, z0, z1): 벽 지역 길이 방향·절대 높이
    if box is None:
        return None
    r = g.q(ref_resolve, make_ref(kind, d, "center"))
    if r[0] != "pt":
        return None
    s, depth = D._sw(cfg, (r[1], r[2]))
    if not cfg[7] - 1.0 <= depth <= cfg[8] + 1.0:   # 보이는 깊이(절단면 앞 near ~ far) 밖: 호스트 벽이 깊이 방향으로 길어 벽 선은 남아 있어도 이 문·창은 범위 밖이다
        return None
    half = (box[1] - box[0]) / 2.0 + 1.0
    zone = (s - half, box[2] - 1.0, s + half, box[3] + 1.0)
    # 개구부 둘레(문설주·인방·문턱)의 선 끝점이 하나도 안 남았으면 가려진 것이다. 벽 밑·윗선이 개구부 자리를 가로지르는 것은 개구부가 보이는 것과 무관해서 끝점만 본다
    if not any(zone[0] <= x <= zone[2] and zone[1] <= z <= zone[3] for ln in g.q(D.vwall_lines, v, w) for x, z in ((ln[1], ln[2]), (ln[3], ln[4]))):
        return None
    return (round(s, 3) + 0.0, round((box[2] + box[3]) / 2.0, 3) + 0.0)


def view_annots(g, v):
    """뷰에 속한 주석들의 그림 항목(id 순). 주석이 바뀌면 이 뷰만 다시 계산된다."""
    ids = sorted(Q.rel_in(g, "annot_of", v))
    vr = Q.el(g, v)
    if vr is not None and "dependent_of" in vr["params"]:   # 종속 뷰(W2 서른 번째 PR): 자기 주석에 부모 주석 중 자르기 안에 걸리는 것을 더한다
        from dobim_core import viewdep_q as VQ
        ids = sorted(set(ids) | set(g.q(VQ.parent_annot_ids, v)))
    from dobim_core import viewphase as PHV   # 뷰에 위상 설정이 있으면 위상 필터가 숨기는 요소에 붙은 주석은 그리지 않는다(W2 예순한 번째 PR). 설정이 없는 뷰는 아래 이전 경로 그대로다
    if g.q(PHV.view_phase, v) is not None:
        ids = [a for a in ids if not PHV.annot_hidden(g, v, a)]
    from dobim_core import viewopt as OPV   # 디자인 옵션이 숨기는 요소에 붙은 주석도 그리지 않는다(W2 예순두 번째 PR, 위상 거르기와 같은 길). 숨길 요소가 없는 뷰는 이전 경로 그대로다
    hid = g.q(OPV.hidden_set, v)
    if hid is not None:
        ids = [a for a in ids if not OPV.annot_hidden(g, v, a, hid)]
    from dobim_core import viewvg as VG   # 뷰 VG(범주·필터)로 숨긴 요소에 붙은 주석도 그리지 않는다(W2 일흔 번째 PR, baseline.md 129절). 숨기는 설정이 없는 뷰(hide_kinds 가 None)는 이전 경로 그대로다
    ks = g.q(VG.hide_kinds, v)
    if ks is not None:
        ids = [a for a in ids if not VG.annot_hidden(g, v, a, ks)]
    return tuple(it for it in (g.q(annot_draw, a) for a in ids if Q.el(g, a) is None or Q.el(g, a)["kind"] in ("dim", "tag"))
                 if it is not None)   # 같은 관계로 뷰에 속한 2D 작도 요소(draft, 27단계)는 drafting.view_drafts 가 그린다


# ================================================================ 전체 질의
def all_annots(g):
    out = []
    for kind in ("dim", "tag"):
        for b in range(Q.NB):
            out.extend(Q.bucket_ids(g, kind, b))
    return tuple(sorted(out))


def annot_bundle(g):
    """차등 시험용: 모든 주석의 값 상태와 그림. 증분 그래프와 기준 그래프가 같아야 한다."""
    ids = g.q(all_annots)
    return {"state": {a: g.q(annot_state, a) for a in ids}, "draw": {a: g.q(annot_draw, a) for a in ids},
            "flags": {a: g.q(annot_flags, a) for a in ids}}


def classify(st) -> str:
    """상태 -> ok | orphan:<이유> | invalid:<이유> | gone"""
    if st[0] == "gone":
        return "gone"
    s = st[1]
    if s == "ok":
        return "ok"
    if s == "orphan":
        return "orphan:" + st[2][0][1]
    return f"{s}:{st[2]}"


# 질의 노드가 주석 전용인지 알아보기 위한 함수 집합(계측용: 편집 하나가 다시 계산시킨 주석 노드 수)
ANNOT_FNS = frozenset({ref_resolve, dim_value, dim_flags, annot_flags, tag_text, annot_state, annot_draw, view_annots, view_type, tag_view_anchor})
