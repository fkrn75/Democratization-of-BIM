# SPDX-License-Identifier: MPL-2.0
"""CAD 링크 요소(cadlink) 규칙·상태·그림 항목 (W2 마흔일곱 번째 PR, IO-11). 읽기 규칙은 cadio.py, 설계는 baseline.md 106절.

링크는 한 뷰에 속한 비 IFC 의도 요소다(관계 annot_of, 정의는 DoBIM_Defs 로 IFC 를 왕복한다). 선 데이터는 저장하지 않고 그릴 때 원본 파일에서 읽는다:
    params = {"name", "view", "path"(작업 폴더 기준 상대 경로, / 구분), "sha256"(링크·다시 읽기 때 원본 바이트의 해시), "bytes", "unit"(mm 환산 이름),
              "align"(internal | shared), "rev"(다시 읽기 횟수 + 1: 값이 바뀌어야 그림 질의가 파일 상태를 다시 본다), "layers"?(보일 층 이름, 없으면 켜진 층 전부)}
그림 항목은 2D 작도(drafting.py)와 같은 모양이다. 층 이름은 `CAD-<원본 층 이름>` 이라 draft.layer.set 으로 층별 선 굵기·선종류·색을 덮어쓸 수 있다.
파일 상태가 ok 가 아니면(없음·해시 다름·못 읽음·작업 폴더 밖) 그리지 않는다. 이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

import json
import re
from math import isfinite
from pathlib import Path

from dobim_core import cadio
from dobim_core import coords as PC
from dobim_core.errors import DobimError
from dobim_core.paths import resolve_in_workspace

LAYER_PREFIX = "CAD-"
ALIGNS = ("internal", "shared")
VIEW_TYPES = ("plan", "section", "elevation", "site", "drafting", "legend")   # 링크를 둘 수 있는 뷰 종류(shared 는 plan·site 만)
SHARED_VIEWS = ("plan", "site")
LAYERS_MAX = 100          # 고른 층 수 상한(정의 텍스트 상한 안에 들도록)
LINKS_PER_VIEW = 32
LINKS_MAX = 256
COORD_MAX = 1e7           # 뷰 좌표 상한 mm(kinds.DRAFT_COORD_MAX 와 같다)
PARAMS_CHARS_MAX = 12000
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


def params_error(p) -> str | None:
    """cadlink 행 params 의 문제(없으면 None). 선택 키 layers 는 층 이름의 정렬된 중복 없는 목록이다(정규형)."""
    req = {"name", "view", "path", "sha256", "bytes", "unit", "align", "rev"}
    if not isinstance(p, dict) or req - set(p) or set(p) - req - {"layers"}:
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
        return "cadlink.align 은 internal·shared 다"
    if type(p["rev"]) is not int or not 1 <= p["rev"] <= REV_MAX:
        return "cadlink.rev 가 올바르지 않다"
    if "layers" in p:
        ly = p["layers"]
        if not (isinstance(ly, list) and len(ly) <= LAYERS_MAX and all(layer_ok(x) for x in ly)) or ly != sorted(set(ly)):
            return f"cadlink.layers 는 층 이름({LAYERS_MAX}개 이하)의 정렬된 중복 없는 목록이다"
    if len(json.dumps(p, sort_keys=True, ensure_ascii=False, separators=(",", ":"))) > PARAMS_CHARS_MAX:
        return "CAD 링크의 정의가 너무 크다"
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
def mapper(p: dict, eff: dict | None):
    """원래 도면 좌표 -> 뷰 좌표(mm). internal 은 단위 환산만, shared 는 공유 좌표(E, N) 를 내부 좌표로(coords.to_internal 과 같은 식)."""
    k = cadio.UNIT_MM[p["unit"]]
    if p["align"] == "shared" and eff is not None:
        c, s = PC.axes(eff["north_angle"])
        e0, n0 = eff["east"], eff["north"]

        def f(x, y):
            dx, dy = x * k - e0, y * k - n0
            return dx * c + dy * s, -dx * s + dy * c
        return f, -float(eff["north_angle"])
    return (lambda x, y: (x * k, y * k)), 0.0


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
    f, _ = mapper(p, eff)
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
    f, rot = mapper(p, eff)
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
    f, rot = mapper(p, eff)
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
