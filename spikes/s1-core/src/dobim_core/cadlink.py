# SPDX-License-Identifier: MPL-2.0
"""CAD 링크 요소(cadlink) 규칙·상태·그림 항목 (W2 마흔일곱 번째 PR, IO-11). 읽기 규칙은 cadio.py, 설계는 baseline.md 106절.

링크는 한 뷰에 속한 비 IFC 의도 요소다(관계 annot_of, 정의는 DoBIM_Defs 로 IFC 를 왕복한다). 선 데이터는 저장하지 않고 그릴 때 원본 파일에서 읽는다:
    params = {"name", "view", "path"(작업 폴더 기준 상대 경로, / 구분), "sha256"(링크·다시 읽기 때 원본 바이트의 해시), "bytes", "unit"(mm 환산 이름),
              "align"(internal | shared | center), "rev"(다시 읽기 횟수 + 1: 값이 바뀌어야 그림 질의가 파일 상태를 다시 본다), "layers"?(보일 층 이름, 없으면 켜진 층 전부),
              "offset"?([x, y] mm, 0 이 아닐 때만), "rotation"?(도 0 < r < 360, 0 이 아닐 때만), "clip"?(참일 때만: 속한 뷰의 자르기 사각형으로 선분 단위로 자른다),
              "pivot"?(회전 기준점: "origin" | "center" | [x, y] 원본 도면 좌표. rotation 이 있을 때만, 없으면 맞춤 기준점)}
배치(W2 쉰세 번째 PR): 원본 좌표 -> 맞춤(internal·shared·center) -> 회전(기준점 둘레, 반시계) -> 오프셋(뷰 좌표 mm) 순이다. offset·rotation·pivot 키가 없으면 이전과 같다.
회전 기준점(W2 쉰일곱 번째 PR, baseline.md 116절): pivot 이 없으면 맞춰진 기준점(internal·shared 는 도면 원점이 놓인 자리, center 는 범위 중심)이고, "origin" 은 도면 원점, "center" 는 원본 전체 범위의 중심, [x, y] 는 원본 도면 좌표(파일 단위)의 한 점이다. 기준점은 도면 위의 한 점이라 맞춤·단위·오프셋을 바꿔도 그 점에 붙어 있다.
종속 뷰(W2 쉰여섯 번째 PR): 종속 뷰는 부모 뷰의 링크를 (배치 그대로) 이어받아 자기 자르기 안만 보인다(clip_items). 링크 선은 저장하지 않으므로 부모 링크를 고치면 따라간다.
같은 링크를 종속 뷰에 직접 또 두면 같은 선이 두 번 그려진다: duplicate_map·view_duplicates 가 그런 중복을 찾아 알린다(W2 쉰여덟 번째 PR, 117절. 그림은 바꾸지 않는다).
그림 항목은 2D 작도(drafting.py)와 같은 모양이다. 층 이름은 `CAD-<원본 층 이름>` 이라 draft.layer.set 으로 층별 선 굵기·선종류·색을 덮어쓸 수 있다.
파일 상태가 ok 가 아니면(없음·해시 다름·못 읽음·작업 폴더 밖) 그리지 않는다. 이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

import copy
import json
import re
from math import hypot, isfinite
from pathlib import Path

from dobim_core import cadio
from dobim_core import coords as PC
from dobim_core import viewdep as VDP   # 순수 규칙 모듈(그래프·도면 모듈을 import 하지 않는다): 선분 자르기를 그대로 쓴다
from dobim_core.errors import DobimError
from dobim_core.paths import resolve_in_workspace

LAYER_PREFIX = "CAD-"
ALIGNS = ("internal", "shared", "center")   # center(W2 쉰세 번째 PR): 원본 전체 범위의 중심을 뷰 좌표 원점에 놓는다(근거는 baseline.md 112절)
VIEW_TYPES = ("plan", "section", "elevation", "site", "drafting", "legend")   # 링크를 둘 수 있는 뷰 종류(shared 는 plan·site 만)
SHARED_VIEWS = ("plan", "site")
LAYERS_MAX = 100          # 고른 층 수 상한(정의 텍스트 상한 안에 들도록)
LINKS_PER_VIEW = 32
LINKS_MAX = 256
COORD_MAX = 1e7           # 뷰 좌표 상한 mm(kinds.DRAFT_COORD_MAX 와 같다)
PIVOTS = ("origin", "center")   # 회전 기준점의 이름(W2 쉰일곱 번째 PR): 도면 원점·원본 전체 범위의 중심. 점은 [x, y](원본 도면 좌표)
PIVOT_MAX = 1e12          # 점 기준점의 절댓값 상한(원본 도면 단위. 공유 좌표 값 coords.LIMIT 와 같은 크기)
PARAMS_CHARS_MAX = 12000
DEF_ESC_MAX = 16254       # IFC 정의 텍스트(viewdefs.canon 은 한글을 \uXXXX 6자로 쓴다)가 정의 상한(16,384자) 안에 들도록 같은 params 를 ASCII 이스케이프로 센 상한 = 16,384 - 정의 감싸개 126자 - 여유 4(W2 쉰세 번째 PR: 한글 층 이름이 12,000자 안이어도 IFC 왕복이 막히던 틈. 시험이 viewdefs.MAX_DEF_CHARS 와 맞는지 본다)
NAME_MAX = 64
PATH_MAX = 260
REV_MAX = 1_000_000_000
_SHA = re.compile(r"^[0-9a-f]{64}$")
_ID = re.compile(r"^[0-9A-Za-z_$]{22}$")
_CTRL = re.compile(r"[\x00-\x1f\x7f]")
_BAD_LAYER = re.compile(r'[<>/\\":;?*|=`,\x00-\x1f\x7f]')


# ================================================================ 값 검사 (kinds 가 부른다)
def path_ok(v) -> bool:
    """작도 폴더 기준 상대 경로(/ 구분): 절대 경로·드라이브·역슬래시·.·..·빈 칸·제어 문자 없음."""
    return (isinstance(v, str) and 1 <= len(v) <= PATH_MAX and not v.startswith("/") and "\\" not in v and ":" not in v
            and not _CTRL.search(v) and all(part not in ("", ".", "..") for part in v.split("/")) and not any(0xD800 <= ord(c) <= 0xDFFF for c in v))


def layer_ok(v) -> bool:
    return isinstance(v, str) and 1 <= len(v) <= 255 and not _CTRL.search(v) and not any(0xD800 <= ord(c) <= 0xDFFF for c in v)


def _num(v) -> bool:
    """유한한 수(불리언 제외)."""
    if type(v) not in (int, float):
        return False
    try:
        return isfinite(v)
    except OverflowError:
        return False


def params_error(p) -> str | None:
    """cadlink 행 params 의 문제(없으면 None). 선택 키 layers 는 층 이름의 정렬된 중복 없는 목록이다(정규형).
    선택 키 offset([x, y] mm, ±COORD_MAX 안, 둘 다 0 이면 키를 두지 않는다)·rotation(도, 0 < r < 360, 0 이면 키를 두지 않는다)·clip(참일 때만)도 정규형이다."""
    req = {"name", "view", "path", "sha256", "bytes", "unit", "align", "rev"}
    if not isinstance(p, dict) or req - set(p) or set(p) - req - {"layers", "offset", "rotation", "clip", "pivot"}:
        return "cadlink 의 파라미터 키가 다르다"
    if not (isinstance(p["name"], str) and 1 <= len(p["name"]) <= NAME_MAX and "\x00" not in p["name"]):
        return "cadlink.name 이 올바르지 않다"
    if not (isinstance(p["view"], str) and _ID.match(p["view"])):
        return "cadlink.view 가 올바르지 않다"
    if not path_ok(p["path"]):
        return "cadlink.path 는 작업 폴더 기준 상대 경로(/ 구분, .. 없음)여야 한다"
    if not (isinstance(p["sha256"], str) and _SHA.match(p["sha256"])):
        return "cadlink.sha256 은 소문자 16진 64자다"
    if type(p["bytes"]) is not int or not 0 <= p["bytes"] <= cadio.MAX_BYTES:
        return "cadlink.bytes 가 올바르지 않다"
    if p["unit"] not in cadio.UNIT_MM:
        return "cadlink.unit 이 올바르지 않다"
    if p["align"] not in ALIGNS:
        return "cadlink.align 은 internal·shared·center 다"
    if type(p["rev"]) is not int or not 1 <= p["rev"] <= REV_MAX:
        return "cadlink.rev 가 올바르지 않다"
    if "layers" in p:
        ly = p["layers"]
        if not (isinstance(ly, list) and len(ly) <= LAYERS_MAX and all(layer_ok(x) for x in ly)) or ly != sorted(set(ly)):
            return f"cadlink.layers 는 층 이름({LAYERS_MAX}개 이하)의 정렬된 중복 없는 목록이다"
    if "offset" in p:
        o = p["offset"]
        if not (isinstance(o, list) and len(o) == 2 and all(_num(x) and abs(x) <= COORD_MAX for x in o)) or not any(o):
            return f"cadlink.offset 은 [x, y](mm, ±{COORD_MAX:g} 안, 둘 다 0 이면 키를 두지 않는다)다"
    if "rotation" in p:
        r = p["rotation"]
        if not (_num(r) and 0 < r < 360):
            return "cadlink.rotation 은 도(0 초과 360 미만, 0 이면 키를 두지 않는다)다"
    if "clip" in p and p["clip"] is not True:
        return "cadlink.clip 은 참일 때만 키를 둔다(거짓이면 키를 두지 않는다)"
    if "pivot" in p:
        v = p["pivot"]
        if "rotation" not in p:
            return "cadlink.pivot 은 rotation 이 있을 때만 둔다(회전이 없으면 기준점이 뜻이 없다: 키를 두지 않는다)"
        if isinstance(v, list):
            if not (len(v) == 2 and all(_num(x) and abs(x) <= PIVOT_MAX for x in v)) or not any(v):
                return f"cadlink.pivot 점은 [x, y](원본 도면 좌표, ±{PIVOT_MAX:g} 안, [0, 0] 은 \"origin\" 으로 둔다)다"
        elif not isinstance(v, str) or v not in PIVOTS:
            return "cadlink.pivot 은 origin · center · [x, y] 다(맞춤 기준점이면 키를 두지 않는다)"
    if len(json.dumps(p, sort_keys=True, ensure_ascii=False, separators=(",", ":"))) > PARAMS_CHARS_MAX:
        return "CAD 링크의 정의가 너무 크다"
    if len(json.dumps(p, sort_keys=True, ensure_ascii=True, separators=(",", ":"))) > DEF_ESC_MAX:
        return "CAD 링크의 정의가 IFC 정의 텍스트 상한을 넘는다(한글 층 이름은 글자당 6자로 센다)"
    return None


# ================================================================ 파일 상태
def link_path(workspace, rel: str) -> Path:
    """링크의 상대 경로 -> 작업 폴더 안의 실제 경로(밖이면 DobimError PATH_DENIED)."""
    return resolve_in_workspace(Path(workspace), rel)


def file_state(workspace, p: dict, fresh: bool = False):
    """링크 하나의 원본 상태 (상태, 설명, Cad|None). 상태: ok · missing(파일 없음) · denied(작업 폴더 밖) · stale(해시가 링크와 다름) · error(못 읽음).
    그림 질의와 cad.list 가 같은 규칙을 쓴다. 해시는 파일 바이트의 sha256 이다."""
    try:
        path = link_path(workspace, p["path"])
    except DobimError as ex:
        return "denied", ex.message, None
    if not path.is_file():
        return "missing", f"원본 파일이 없다: {p['path']}", None
    try:
        cad = cadio.load(path, fresh=fresh)
    except cadio.CadError as ex:
        return "error", f"원본을 읽을 수 없다: {ex}", None
    except OSError as ex:
        return "error", f"원본을 열 수 없다: {type(ex).__name__}", None
    if cad.sha256 != p["sha256"]:
        return "stale", f"원본이 링크한 뒤 바뀌었다(해시 {cad.sha256[:12]} != {p['sha256'][:12]})", cad
    return "ok", "", cad


# ================================================================ 변환·그림 항목
def pivot_point(p: dict, cad: "cadio.Cad | None") -> tuple[float, float] | None:
    """회전 기준점 pivot 이 가리키는 원본 도면 좌표(파일 단위) 한 점. pivot 키가 없으면 None(= 맞춰진 기준점).
    origin 은 도면 원점, center 는 원본 전체 범위(cad.extents)의 중심(범위가 없으면 원점), 점 [x, y] 는 그 좌표다."""
    pv = p.get("pivot")
    if pv is None:
        return None
    if pv == "origin":
        return 0.0, 0.0
    if pv == "center":
        if cad is not None and cad.extents is not None:
            x0, y0, x1, y1 = cad.extents
            return (x0 + x1) / 2.0, (y0 + y1) / 2.0
        return 0.0, 0.0
    return float(pv[0]), float(pv[1])


def mapper(p: dict, eff: dict | None, cad: "cadio.Cad | None" = None):
    """원래 도면 좌표 -> 뷰 좌표(mm)와 글에 더할 회전각(도). 순서: 원본 -> 맞춤 -> 회전 -> 오프셋(baseline.md 112절).
    맞춤: internal 은 단위 환산만, shared 는 공유 좌표(E, N) 를 내부 좌표로(coords.to_internal 과 같은 식),
    center 는 원본 전체 범위(cad.extents)의 중심을 뷰 원점에 놓는다(보일 층과 무관: 층을 껐다 켜도 도면이 움직이지 않는다).
    회전(rotation, 반시계 도)은 기준점 둘레다: pivot 이 없으면 맞춰진 기준점(internal·shared 는 도면 원점이 놓인 자리, center 는 범위 중심(= 원점)),
    pivot 이 있으면 그 도면 점(origin·center·[x, y])이 맞춤으로 놓인 자리(W2 쉰일곱 번째 PR, baseline.md 116절). 오프셋(offset)은 뷰 좌표 mm 로 마지막에 더한다.
    offset·rotation·pivot 이 없으면 계산식이 이전과 같아 결과 바이트가 같다."""
    k = cadio.UNIT_MM[p["unit"]]
    rot = 0.0
    ax = ay = 0.0   # 회전 기준점(맞춘 뒤의 좌표)
    if p["align"] == "shared" and eff is not None:
        c, s = PC.axes(eff["north_angle"])
        e0, n0 = eff["east"], eff["north"]

        def f0(x, y):
            dx, dy = x * k - e0, y * k - n0
            return dx * c + dy * s, -dx * s + dy * c
        rot = -float(eff["north_angle"])
        ax, ay = f0(0.0, 0.0)
    elif p["align"] == "center" and cad is not None and cad.extents is not None:
        x0, y0, x1, y1 = cad.extents
        cx, cy = (x0 + x1) / 2.0 * k, (y0 + y1) / 2.0 * k

        def f0(x, y):
            return x * k - cx, y * k - cy
    else:
        def f0(x, y):
            return x * k, y * k
    th, off = p.get("rotation"), p.get("offset")
    if not th and not off:
        return f0, rot
    ps = pivot_point(p, cad) if th else None   # 회전이 있을 때만 기준점을 바꾼다(정의 검사도 회전 없는 pivot 을 거절한다)
    if ps is not None:
        ax, ay = f0(*ps)
    rc, rs = PC.axes(th) if th else (1.0, 0.0)   # 맞춤의 c, s(진북 각)와 이름을 겹치지 않는다: f0 가 늦게 묶인 변수를 읽는다
    ox, oy = (float(off[0]), float(off[1])) if off else (0.0, 0.0)

    def f(x, y):
        px, py = f0(x, y)
        if th:
            dx, dy = px - ax, py - ay
            px, py = ax + dx * rc - dy * rs, ay + dx * rs + dy * rc
        return px + ox, py + oy
    return f, rot + (float(th) if th else 0.0)


def layer_visible(cad: "cadio.Cad", p: dict, name: str) -> bool:
    if "layers" in p:
        return name in p["layers"]
    info = cad.layers.get(name)
    return not (info and (info["off"] or info["frozen"]))   # 층 표에서 꺼졌거나 동결된 층은 기본으로 숨긴다


def display_layer(name: str) -> str:
    """원본 층 이름 -> 2D 작도 층 이름(DXF 로 내보낼 수 있는 글자, 64자)."""
    return _BAD_LAYER.sub("_", LAYER_PREFIX + name).strip()[:64] or LAYER_PREFIX


def extents_view(cad: "cadio.Cad", p: dict, eff: dict | None) -> tuple | None:
    """보일 항목의 뷰 좌표 범위 (x0, y0, x1, y1). 보일 항목이 없으면 None."""
    f, _ = mapper(p, eff, cad)
    xs, ys = [], []
    for pr in cad.prims:
        if not layer_visible(cad, p, pr[1]):
            continue
        if pr[0] == "poly":
            pts = [f(*q) for q in pr[2]]
        elif pr[0] == "circle":
            cx, cy = f(pr[2], pr[3])
            r = pr[4] * cadio.UNIT_MM[p["unit"]]
            pts = [(cx - r, cy - r), (cx + r, cy + r)]
        else:
            pts = [f(pr[2], pr[3])]
        xs += [q[0] for q in pts]
        ys += [q[1] for q in pts]
    return (min(xs), min(ys), max(xs), max(ys)) if xs else None


def _r(v: float) -> float:
    return round(v, 3) + 0.0


def shapes(p: dict, cad: "cadio.Cad", sc: float, eff: dict | None) -> tuple[list, int]:
    """링크를 도형 목록 [(2D 작도 층 이름, 종류, 값)] 으로(cad.explode 용). 종류 poly {"pts": [(x, y)], "closed"}, circle {"c", "r"}, text {"at", "text", "size"(용지 mm), "ang", "anchor"}.
    층 이름순·파일 순서, 좌표는 items 와 같이 소수 3자리다. 뷰 좌표 상한을 넘는 것은 빼고 그 수를 돌려준다."""
    f, rot = mapper(p, eff, cad)
    k = cadio.UNIT_MM[p["unit"]]
    out, dropped = [], 0
    by: dict[str, list] = {}
    for pr in cad.prims:
        if layer_visible(cad, p, pr[1]):
            by.setdefault(pr[1], []).append(pr)
    for name in sorted(by):
        lay = display_layer(name)
        for pr in by[name]:
            if pr[0] == "poly":
                pts = [(_r(x), _r(y)) for x, y in (f(*q) for q in pr[2])]
                if any(abs(v) > COORD_MAX for q in pts for v in q):
                    dropped += 1
                    continue
                out.append((lay, "poly", {"pts": pts, "closed": bool(pr[3])}))
            elif pr[0] == "circle":
                cx, cy = f(pr[2], pr[3])
                r = pr[4] * k
                if abs(cx) + r > COORD_MAX or abs(cy) + r > COORD_MAX:
                    dropped += 1
                    continue
                out.append((lay, "circle", {"c": (_r(cx), _r(cy)), "r": _r(r)}))
            else:
                x, y = f(pr[2], pr[3])
                if abs(x) > COORD_MAX or abs(y) > COORD_MAX:
                    dropped += 1
                    continue
                out.append((lay, "text", {"at": (_r(x), _r(y)), "text": pr[5], "size": round(pr[4] * k / sc, 3), "ang": round((pr[6] + rot) % 360.0, 4) + 0.0, "anchor": pr[7]}))
    return out, dropped


def items(d: str, p: dict, cad: "cadio.Cad", sc: float, eff: dict | None, style, dash_path, arc_points) -> tuple[tuple, int]:
    """링크 하나의 그림 항목(뷰 좌표, 2D 작도 항목과 같은 모양: line·circle·text)과 뷰 좌표 상한을 넘어 그리지 않은 항목 수.
    style(층 이름) -> (굵기 mm, 선 마디|None, 색). dash_path·arc_points 는 drafting 의 같은 이름 함수(순환 import 를 피하려고 받는다).
    항목은 층 이름순, 층 안에서는 파일 순서다(같은 층이 이어져 도면의 층 묶음이 하나씩 된다)."""
    f, rot = mapper(p, eff, cad)
    k = cadio.UNIT_MM[p["unit"]]
    by: dict[str, list] = {}
    for pr in cad.prims:
        if layer_visible(cad, p, pr[1]):
            by.setdefault(pr[1], []).append(pr)
    out: list = []
    dropped = 0
    for name in sorted(by):
        lay = display_layer(name)
        w, pat, col = style(lay)
        for pr in by[name]:
            kind = pr[0]
            if kind == "poly":
                pts = [f(*q) for q in pr[2]]
                if pr[3] and pts:
                    pts.append(pts[0])
                if any(abs(v) > COORD_MAX or not isfinite(v) for q in pts for v in q):
                    dropped += 1
                    continue
                for x0, y0, x1, y1 in dash_path(pts, pat, sc):
                    out.append(("line", d, lay, w, col, _r(x0), _r(y0), _r(x1), _r(y1)))
            elif kind == "circle":
                cx, cy = f(pr[2], pr[3])
                r = pr[4] * k
                if abs(cx) + r > COORD_MAX or abs(cy) + r > COORD_MAX:
                    dropped += 1
                    continue
                if pat is None:
                    out.append(("circle", d, lay, w, col, _r(cx), _r(cy), _r(r)))
                else:
                    for x0, y0, x1, y1 in dash_path(arc_points((cx, cy), r, 0.0, 360.0, closed=True), pat, sc):
                        out.append(("line", d, lay, w, col, _r(x0), _r(y0), _r(x1), _r(y1)))
            else:
                x, y = f(pr[2], pr[3])
                size = pr[4] * k / sc   # 글 높이는 용지 mm: 원본 높이(모델 mm)를 뷰 축척으로 줄인다
                if abs(x) > COORD_MAX or abs(y) > COORD_MAX:
                    dropped += 1
                    continue
                out.append(("text", d, lay, col, _r(x), _r(y), round(size, 3), pr[5], pr[7], round((pr[6] + rot) % 360.0, 4) + 0.0))
    return tuple(out), dropped


# ================================================================ 자르기 영역으로 선분 단위 자르기 (종속 뷰의 링크 상속·clip 링크, W2 쉰여섯 번째 PR, baseline.md 115절)
def _r3(v: float) -> float:
    return round(v, 3) + 0.0


def clip_items(items, crop, arc_points) -> tuple:
    """링크 그림 항목(line·circle·text)을 사각 자르기 영역 crop=[x1, y1, x2, y2](뷰 좌표 mm, 경계 포함)으로 자른다. 입력 항목은 바꾸지 않는다.
    - line: 선분 단위로 자른다(VDP.clip_segment: Liang-Barsky). 안에 든 선분은 같은 항목 그대로, 밖은 버리고, 걸친 것은 경계에서 잘라 좌표를 소수 3자리로 반올림한다. 경계 위의 선분은 남고, 한 점에서만 닿거나 반올림하면 한 점이 되는 조각은 버린다
    - circle: 둘레가 통째로 안이면 원 그대로, 둘레가 영역과 만나지 않으면 버리고, 걸치면 5도 간격 꺾은선(arc_points)으로 풀어 선분 단위로 자른다(굵기·색은 원과 같다)
    - text: 삽입점이 영역 안(경계 포함, 1e-6 여유)이면 남기고 아니면 버린다(모델 문자의 자르기 규칙 scene._crop_texts 와 같다. 글 상자 전체가 아니라 삽입점으로 판정한다)
    arc_points 는 drafting.arc_points(순환 import 를 피하려고 받는다)."""
    x0, y0, x1, y1 = crop
    eps = VDP.EPS
    out: list = []
    app = out.append

    def seg(it, ax, ay, bx, by):
        r = VDP.clip_segment((ax, ay), (bx, by), crop)
        if r is None:
            return
        (cx, cy), (dx, dy) = r
        cx, cy, dx, dy = _r3(cx), _r3(cy), _r3(dx), _r3(dy)
        if cx != dx or cy != dy:
            app(("line", it[1], it[2], it[3], it[4], cx, cy, dx, dy))

    for it in items:
        k = it[0]
        if k == "line":
            ax, ay, bx, by = it[5], it[6], it[7], it[8]
            lo_x, hi_x = (ax, bx) if ax <= bx else (bx, ax)
            lo_y, hi_y = (ay, by) if ay <= by else (by, ay)
            if lo_x >= x0 and hi_x <= x1 and lo_y >= y0 and hi_y <= y1:
                app(it)
            elif hi_x < x0 - eps or lo_x > x1 + eps or hi_y < y0 - eps or lo_y > y1 + eps:
                continue
            else:
                seg(it, ax, ay, bx, by)
        elif k == "circle":
            cx, cy, r = it[5], it[6], it[7]
            if cx - r >= x0 and cx + r <= x1 and cy - r >= y0 and cy + r <= y1:
                app(it)
                continue
            if cx + r < x0 - eps or cx - r > x1 + eps or cy + r < y0 - eps or cy - r > y1 + eps:
                continue
            dmin = hypot(max(x0 - cx, 0.0, cx - x1), max(y0 - cy, 0.0, cy - y1))   # 중심에서 영역의 가장 가까운 점·가장 먼 꼭짓점까지 거리: 둘레가 그 사이에 없으면 영역과 만나지 않는다
            dmax = hypot(max(abs(cx - x0), abs(cx - x1)), max(abs(cy - y0), abs(cy - y1)))
            if r < dmin - eps or r > dmax + eps:
                continue
            pts = arc_points((cx, cy), r, 0.0, 360.0, closed=True)
            for i in range(len(pts) - 1):
                seg(it, pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1])
        elif k == "text":
            if x0 - eps <= it[4] <= x1 + eps and y0 - eps <= it[5] <= y1 + eps:
                app(it)
        else:
            app(it)
    return tuple(out)


# ================================================================ 뷰 사이 복사 (cad.copy_to_view·view.duplicate with_links·view.dependent.detach 가 쓴다)
def copy_links(ctx, src: str, dst: str, only=None, clip: bool = False, what: str = "복사하면") -> list:
    """뷰 src 에 속한 CAD 링크를 새 id 로 복사해 뷰 dst 에 단다(경로·해시·단위·정렬·층·배치·rev 는 그대로, 뷰만 바뀐다). only 가 있으면 그 id 만. 새 id 목록(id 순)을 돌려준다.
    clip 이면 복사본에 clip 키를 둔다(dst 의 자르기로 자른다: 종속 뷰를 떼어 낼 때 이어받던 모습을 그대로 두려는 것).
    프로젝트 256개·뷰마다 32개 상한을 넘으면 아무것도 만들지 않고 CONSTRAINT(what 은 거절 문장의 주어)."""
    st = ctx.st
    ids = [a for a in sorted(ctx.rels_in("annot_of", src)) if st.el[a]["kind"] == "cadlink" and (only is None or a in only)]
    if not ids:
        return []
    on_dst = sum(1 for i in st.by_kind.get("cadlink", ()) if st.el[i]["params"]["view"] == dst)
    if len(st.by_kind.get("cadlink", ())) + len(ids) > LINKS_MAX or on_dst + len(ids) > LINKS_PER_VIEW:
        raise DobimError("CONSTRAINT", f"CAD 링크는 프로젝트 {LINKS_MAX}개·뷰마다 {LINKS_PER_VIEW}개까지다({what} 넘는다)", path="/view")
    out = []
    for a in ids:
        r = st.el[a]
        nid = ctx.new_id("cadlink")
        ctx.put_el(nid, dict(r, params={**copy.deepcopy(r["params"]), "view": dst, **({"clip": True} if clip else {})}))
        ctx.rel("annot_of", nid, dst, True)
        out.append(nid)
    return out


# ================================================================ 종속 뷰의 직접 링크 중복 (W2 쉰여덟 번째 PR, baseline.md 117절)
# 종속 뷰는 부모 뷰의 링크를 이어받아 그린다(115절). 같은 링크를 cad.copy_to_view·cad.link 로 종속 뷰에 직접 또 두면 같은 선이 두 번 그려진다.
# 그림이 달라지는 값이 모두 같을 때 "같은 링크"로 본다: 원본 해시·단위·맞춤·보일 층·오프셋·회전·회전 기준점. 링크 이름·경로(같은 해시면 같은 내용)·바이트·rev·clip·뷰는 그림 모양을 정하지 않으므로 보지 않는다.
# 저장 행이 정규형(없는 값은 키가 없다)이라 키별 비교로 충분하다. 뜻은 같은데 쓴 모양이 다른 것(회전 기준점 origin 과 맞춤 기준점, 모든 층을 뜻하는 층 목록과 층 키 없음)은 같다고 보지 않는다(경고를 덜 낼 뿐 잘못 내지 않는다).
SAME_KEYS = ("sha256", "unit", "align", "layers", "offset", "rotation", "pivot")


def same_drawing(p: dict, q: dict) -> bool:
    """두 링크 params 가 같은 그림을 그리는가(SAME_KEYS 가 모두 같다. 키가 둘 다 없는 것도 같다)."""
    return all(p.get(k) == q.get(k) for k in SAME_KEYS)


def parent_view_of(st, v: str) -> str | None:
    """종속 뷰 v 가 링크를 이어받는 부모 뷰 id. 종속 뷰가 아니거나 자르기가 없거나 부모가 뷰가 아니면 None(viewdep_q.parent_cad_ids 와 같은 조건)."""
    row = st.el.get(v)
    if row is None or row["kind"] != "view" or "dependent_of" not in row["params"] or "crop" not in row["params"]:
        return None
    pid = row["params"]["dependent_of"]
    prow = st.el.get(pid)
    return pid if prow is not None and prow["kind"] == "view" else None


def duplicate_map(st) -> dict:
    """{종속 뷰에 직접 둔 링크 id: [같은 그림인, 그 종속 뷰가 부모에게서 이어받는 링크 id(정렬)]}. 중복이 없으면 빈 dict(링크가 없거나 종속 뷰가 없는 프로젝트는 바로 돌아온다)."""
    links = st.by_kind.get("cadlink")
    if not links:
        return {}
    by_view: dict[str, list[str]] = {}
    for i in sorted(links):
        by_view.setdefault(st.el[i]["params"]["view"], []).append(i)
    out: dict = {}
    for v in sorted(by_view):
        pid = parent_view_of(st, v)
        if pid is None or pid not in by_view:
            continue
        for own in by_view[v]:
            hit = [a for a in by_view[pid] if same_drawing(st.el[own]["params"], st.el[a]["params"])]
            if hit:
                out[own] = hit
    return out


def view_duplicates(st, v: str) -> dict:
    """뷰 v 한 곳의 duplicate_map(종속 뷰가 아니거나 중복이 없으면 빈 dict). 그림을 내보낼 때 그 뷰만 본다."""
    links = st.by_kind.get("cadlink")
    pid = parent_view_of(st, v) if links else None
    if pid is None:
        return {}
    mine = sorted(i for i in links if st.el[i]["params"]["view"] == v)
    theirs = sorted(i for i in links if st.el[i]["params"]["view"] == pid)
    out: dict = {}
    for own in mine:
        hit = [a for a in theirs if same_drawing(st.el[own]["params"], st.el[a]["params"])]
        if hit:
            out[own] = hit
    return out


def duplicate_text(st, own: str, inherited: list) -> str:
    """경고 문장: 종속 뷰의 직접 링크 own 이 이어받는 링크 inherited 와 같은 그림이라 같은 선이 두 번 그려진다."""
    o = st.el[own]["params"]
    names = ", ".join(f"'{st.el[a]['params']['name'][:30]}'({a})" for a in inherited[:3]) + (" 외" if len(inherited) > 3 else "")
    return (f"종속 뷰의 CAD 링크 '{o['name'][:30]}'({own})가 부모 뷰에서 이어받는 링크 {names}와 같은 원본·배치라 같은 선이 두 번 그려진다"
            "(의도한 겹침이 아니면 cad.unlink 로 하나를 지우세요)")
