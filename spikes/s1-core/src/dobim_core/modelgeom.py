# SPDX-License-Identifier: MPL-2.0
"""모델 선(Model Line)·모델 문자(Model Text) 순수 규칙 (W2 서른세 번째 PR, ARC-45).

모델 선 = 3D 모델에 속한 선(선분·3점 원호·꺾은선). 작업 평면(레벨의 수평 평면 또는 참조 평면의 수직 평면) 위에 그리고 모든 뷰에 보인다
(뷰 하나에만 속하는 상세 선 draft 와 다르다). 모델 문자 = 작업 평면 위의 글자: 외곽 상자(글 너비 x 글자 높이 x 깊이)가 3D 몸체이고
도면은 상자의 투영 외곽선과 문자(정면에서 읽을 수 있을 때)로 표현한다. 둘 다 통심선·참조 평면처럼 IFC 신원이 없는 의도 요소다(정의는 DoBIM_Defs 로 왕복한다).

저장 params(좌표 [x, y, z] mm, z 는 소속 레벨 높이 기준 상대값: 솔리드와 같다):
  modelline: name·shape("line" 2점·"arc" 시작·중간·끝 3점·"polyline" 2~256점)·pts·level·weight("thin"·"fine"·"medium")·linetype
             + 선택 closed(닫힌 꺾은선일 때만 True)·host_plane(놓인 참조 평면 id: 평면을 바꾸는 커맨드가 같은 강체 변환으로 따라간다)
  modeltext: name·text(1~255자 한 줄)·pos(글줄 기준점: 정렬 align 이 가리키는 점)·angle(읽는 방향, 도 [0, 360))·height(글자 높이)·depth(두께)·align·level
             + 선택 vertical(수직 평면 글자일 때만 True: 읽는 방향은 angle, 위는 +z, 정면은 읽는 방향의 오른쪽. 없으면 레벨 평면에 누운 글자)·material(재료 이름 표기)·host_plane
이 모듈은 순수 값만 다룬다(그래프·엔진·ifcopenshell 을 import 하지 않는다).
"""
from __future__ import annotations

from math import atan2, ceil, cos, isfinite, radians, sin, sqrt

SHAPES = ("line", "arc", "polyline")
WEIGHTS = ("thin", "fine", "medium")                                  # 기존 선 등급의 굵기 체계(draft 의 thin·fine·medium 과 같다)
GRADE_OF = {"thin": "hatch", "fine": "proj", "medium": "symbol"}      # 선 등급(굵기 0.09·0.18·0.25mm)을 그대로 쓴다: SVG·PDF·DXF·시트가 같은 표현이다
LINETYPES = ("continuous", "dashed", "hidden", "center", "dashdot", "dotted")   # draft 의 선종류와 같다(마디는 drafting.LINETYPE_MM)
ALIGNS = ("left", "center", "right")
ANCHOR_OF = {"left": "start", "center": "middle", "right": "end"}     # 도면 문자 앵커
PTS_MAX = 256
COORD_MAX = 1e7
LEN_MIN = 1.0                          # 선분 길이 하한(mm)
ARC_SEG_DEG = 5.0                      # 호를 선분으로 나눌 때 한 조각의 각(도)
TEXT_MAX = 255
NAME_MAX = 64
HEIGHT_MIN, HEIGHT_MAX = 1.0, 10000.0  # 글자 높이(mm)
DEPTH_MIN, DEPTH_MAX = 0.5, 10000.0    # 깊이(두께, mm)
BOX_EDGES = ((0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7))   # 외곽 상자 모서리: 뒷면 0~3, 정면(깊이만큼 앞) 4~7


def _num(v) -> bool:
    return (type(v) is int or type(v) is float) and isfinite(v) and abs(v) <= COORD_MAX


def _pt3(v) -> bool:
    return isinstance(v, list) and len(v) == 3 and all(_num(x) for x in v)


def _id_ok(v) -> bool:
    return isinstance(v, str) and len(v) == 22 and all(c.isascii() and (c.isalnum() or c in "_$") for c in v)


def _name_ok(v) -> bool:
    return isinstance(v, str) and 1 <= len(v) <= NAME_MAX and "\x00" not in v


def dist(a, b) -> float:
    return sqrt((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2 + (b[2] - a[2]) ** 2)


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _norm(a) -> float:
    return sqrt(_dot(a, a))


# ---------------------------------------------------------------- 3점 원호
def arc_info(a, b, c):
    """시작 a·중간 b·끝 c 를 지나는 원호: (중심, 반지름, x축(중심->a 단위), y축, 쓸은 각(라디안, 0~2π)) 또는 None(일직선이거나 반지름이 상한을 넘는다)."""
    ca, cb = _sub(a, c), _sub(b, c)
    n = _cross(ca, cb)
    n2 = _dot(n, n)
    ab = _sub(b, a)
    ac = _sub(c, a)
    nn = _cross(ab, ac)
    if _norm(nn) < 1e-9 * max(1.0, _norm(ab) * _norm(ac)) or n2 < 1e-12:
        return None
    t = _cross(tuple(_dot(ca, ca) * cb[k] - _dot(cb, cb) * ca[k] for k in range(3)), n)
    o = tuple(c[k] + t[k] / (2.0 * n2) for k in range(3))
    r = dist(a, o)
    if not isfinite(r) or r > COORD_MAX or r < LEN_MIN / 2.0:
        return None
    xh = tuple((a[k] - o[k]) / r for k in range(3))
    nh = tuple(v / _norm(nn) for v in nn)         # A -> B -> C 가 반시계로 보이는 법선
    yh = _cross(nh, xh)
    ang = atan2(_dot(_sub(c, o), yh), _dot(_sub(c, o), xh))
    sweep = ang if ang > 0 else ang + 2.0 * 3.141592653589793
    return (o, r, xh, yh, sweep)


def arc_points(a, b, c) -> list:
    """3점 원호의 꺾은선 점(3D, 시작 -> 끝, 5도마다). 시작·끝 점은 입력 그대로다. 호가 아니면 빈 목록."""
    info = arc_info(a, b, c)
    if info is None:
        return []
    o, r, xh, yh, sweep = info
    n = max(2, int(ceil(sweep * 180.0 / 3.141592653589793 / ARC_SEG_DEG)))
    out = [tuple(a)]
    for k in range(1, n):
        t = sweep * k / n
        out.append(tuple(round(o[i] + r * (cos(t) * xh[i] + sin(t) * yh[i]), 6) for i in range(3)))
    out.append(tuple(c))
    return out


def path_points(p) -> list:
    """모델 선 params 의 3D 경로 점(z 는 레벨 기준 상대값 그대로). 닫힌 꺾은선은 처음 점으로 닫는다."""
    pts = [tuple(float(x) for x in q) for q in p["pts"]]
    if p["shape"] == "arc":
        return arc_points(*pts)
    if p["shape"] == "polyline" and p.get("closed"):
        return pts + [pts[0]]
    return pts


def path_length(p) -> float:
    q = path_points(p)
    return sum(dist(q[i], q[i + 1]) for i in range(len(q) - 1))


# ---------------------------------------------------------------- 모델 선 검사
def line_problem(p) -> str | None:
    if not isinstance(p, dict):
        return "modelline 의 파라미터가 객체가 아니다"
    need = {"name", "shape", "pts", "level", "weight", "linetype"}
    if not need <= set(p) or set(p) - need - {"closed", "host_plane"}:
        return "modelline 의 파라미터 이름이 다르다"
    if not _name_ok(p["name"]):
        return "modelline.name 값이 올바르지 않다"
    if p["shape"] not in SHAPES:
        return f"modelline.shape 는 {'/'.join(SHAPES)} 중 하나다"
    if not _id_ok(p["level"]) or ("host_plane" in p and not _id_ok(p["host_plane"])):
        return "modelline.level·host_plane 값이 올바르지 않다(요소 id)"
    if p["weight"] not in WEIGHTS or p["linetype"] not in LINETYPES:
        return f"modelline.weight 는 {'/'.join(WEIGHTS)}, linetype 는 {'/'.join(LINETYPES)} 중 하나다"
    pts = p["pts"]
    if not isinstance(pts, list) or not all(_pt3(q) for q in pts):
        return "modelline.pts 는 [x, y, z] 목록이다(mm, 유한한 수)"
    n = len(pts)
    if p["shape"] == "line" and n != 2 or p["shape"] == "arc" and n != 3 or p["shape"] == "polyline" and not 2 <= n <= PTS_MAX:
        return f"modelline.pts 개수가 모양과 맞지 않는다(선분 2·호 3·꺾은선 2~{PTS_MAX}, 현재 {n}개)"
    if "closed" in p and (p["closed"] is not True or p["shape"] != "polyline" or n < 3):
        return "modelline.closed 는 3점 이상 꺾은선에만 쓰고 True 만 둔다"
    if p["shape"] == "arc":
        if arc_info(*pts) is None:
            return "modelline 호의 세 점이 일직선이거나 반지름이 범위를 벗어났다"
    else:
        ring = pts + [pts[0]] if p.get("closed") else pts
        if any(dist(ring[i], ring[i + 1]) < LEN_MIN for i in range(len(ring) - 1)):
            return f"modelline 의 이어진 두 점 사이가 {LEN_MIN:g}mm 보다 짧다"
    return None


# ---------------------------------------------------------------- 모델 문자
def _wide(c: str) -> bool:
    o = ord(c)
    return (0x1100 <= o <= 0x11FF or 0x2E80 <= o <= 0xA4CF or 0xAC00 <= o <= 0xD7AF or 0xF900 <= o <= 0xFAFF or 0xFF00 <= o <= 0xFF60 or 0x3000 <= o <= 0x303F)


def text_width(text: str, h: float) -> float:
    """글 너비 근사(mm): 글자 높이 h 를 1em 으로 보고 전각(한글·한자·전각)은 1.0, 영문·숫자·기호는 글자별 0.28~0.8em. 글꼴 파일을 읽지 않는다
    (새 의존성 없이 결정적: 같은 글이면 어느 환경에서도 같은 상자다)."""
    w = 0.0
    for c in text:
        if _wide(c):
            w += 1.0
        elif c == " ":
            w += 0.3
        elif c in "il.,:;!|'`jI":
            w += 0.3
        elif c in "mwMW@":
            w += 0.8
        elif c.isupper() or c.isdigit():
            w += 0.62
        else:
            w += 0.52
    return w * h


def text_problem(p) -> str | None:
    if not isinstance(p, dict):
        return "modeltext 의 파라미터가 객체가 아니다"
    need = {"name", "text", "pos", "angle", "height", "depth", "align", "level"}
    if not need <= set(p) or set(p) - need - {"material", "host_plane", "vertical"}:
        return "modeltext 의 파라미터 이름이 다르다"
    if not _name_ok(p["name"]):
        return "modeltext.name 값이 올바르지 않다"
    t = p["text"]
    if not (isinstance(t, str) and 1 <= len(t) <= TEXT_MAX and t.strip() and all(ord(c) >= 32 and ord(c) != 127 for c in t)):
        return f"modeltext.text 는 제어 문자 없는 한 줄 1~{TEXT_MAX}자다(공백만은 안 된다)"
    if not _pt3(p["pos"]):
        return "modeltext.pos 는 [x, y, z] 다(mm)"
    if not (_num(p["angle"]) and 0.0 <= p["angle"] < 360.0):
        return "modeltext.angle 은 0 이상 360 미만(도)이다"
    if not (_num(p["height"]) and HEIGHT_MIN <= p["height"] <= HEIGHT_MAX):
        return f"modeltext.height 는 {HEIGHT_MIN:g}~{HEIGHT_MAX:g}mm 이다"
    if not (_num(p["depth"]) and DEPTH_MIN <= p["depth"] <= DEPTH_MAX):
        return f"modeltext.depth 는 {DEPTH_MIN:g}~{DEPTH_MAX:g}mm 이다"
    if p["align"] not in ALIGNS:
        return f"modeltext.align 은 {'/'.join(ALIGNS)} 중 하나다"
    if not _id_ok(p["level"]) or ("host_plane" in p and not _id_ok(p["host_plane"])):
        return "modeltext.level·host_plane 값이 올바르지 않다(요소 id)"
    if "vertical" in p and p["vertical"] is not True:
        return "modeltext.vertical 은 True 만 둔다(없으면 레벨 평면에 누운 글자)"
    if "host_plane" in p and p.get("vertical") is not True:
        return "참조 평면에 놓인 글자는 수직 평면 글자(vertical)다"
    if "material" in p and not _name_ok(p["material"]):
        return "modeltext.material 값이 올바르지 않다"
    return None


def text_frame(p) -> tuple:
    """글줄 좌표계 (읽는 방향 r, 글자 위 up, 정면 front) 단위 벡터 3개. 수직 글자: up = +z, 정면 = 읽는 방향의 오른쪽(그쪽에서 보면 왼쪽에서 오른쪽으로 읽힌다).
    누운 글자: up = 읽는 방향의 왼쪽(반시계 90도), 정면 = +z(위에서 읽는다). 깊이는 정면 쪽으로 쌓는다(뒷면이 작업 평면)."""
    t = radians(p["angle"])
    c, s = cos(t), sin(t)
    if p.get("vertical"):
        return ((c, s, 0.0), (0.0, 0.0, 1.0), (s, -c, 0.0))
    return ((c, s, 0.0), (-s, c, 0.0), (0.0, 0.0, 1.0))


def text_extent(p) -> tuple:
    """글줄 방향 [u0, u1] (기준점 pos 에서, mm)."""
    w = text_width(p["text"], p["height"])
    return {"left": (0.0, w), "center": (-w / 2.0, w / 2.0), "right": (-w, 0.0)}[p["align"]]


def text_box(p) -> list:
    """외곽 상자 꼭짓점 8개(z 는 레벨 기준 상대값): 뒷면(작업 평면) 4점 [왼쪽 아래, 오른쪽 아래, 오른쪽 위, 왼쪽 위] + 정면 4점(깊이만큼 앞)."""
    r, up, fr = text_frame(p)
    u0, u1 = text_extent(p)
    h, d = p["height"], p["depth"]
    ox, oy, oz = (float(v) for v in p["pos"])
    back = []
    for u, v in ((u0, 0.0), (u1, 0.0), (u1, h), (u0, h)):
        back.append(tuple(round(o + r[k] * u + up[k] * v, 6) for k, o in enumerate((ox, oy, oz))))
    front = [tuple(round(q[k] + fr[k] * d, 6) for k in range(3)) for q in back]
    return back + front


def baseline(p) -> tuple:
    """글줄 밑선 두 끝점(3D, z 상대값): 문자가 놓이는 선. 도면 문자의 가림 판정에 쓴다."""
    r, _up, _fr = text_frame(p)
    u0, u1 = text_extent(p)
    ox, oy, oz = (float(v) for v in p["pos"])
    return (tuple(round(o + r[k] * u0, 6) for k, o in enumerate((ox, oy, oz))), tuple(round(o + r[k] * u1, 6) for k, o in enumerate((ox, oy, oz))))


def facing(p, right) -> bool:
    """수직 글자가 오른쪽 방향 right(뷰의 보이는 오른쪽 단위벡터 (rx, ry))를 향해 바르게 읽히는가(1도 안): 읽는 방향이 뷰의 오른쪽과 같아야 정면이 보는 사람 쪽이다."""
    if not p.get("vertical"):
        return False
    r, _up, _fr = text_frame(p)
    return r[0] * right[0] + r[1] * right[1] >= cos(radians(1.0))


def flat_axis_aligned(p) -> bool:
    """누운 글자의 읽는 방향이 +x(왼쪽에서 오른쪽, 0.5도 안)인가: 평면도의 문자 라벨(회전 없는 문자)로 그릴 수 있는 경우."""
    a = p["angle"]
    return not p.get("vertical") and (a < 0.5 or a > 359.5)
