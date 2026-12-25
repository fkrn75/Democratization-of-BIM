# SPDX-License-Identifier: MPL-2.0
"""DXF(ASCII) 최소 판독기 (W2 마흔일곱 번째 PR, IO-11: DWG·DXF 가져오기·링크 CAD). 설계는 baseline.md 106절.

근거는 공개 DXF 참조의 그룹 코드 규칙뿐이다(코드 번호의 뜻: 0 엔티티 종류·2 이름·8 층·10/20 좌표·40 크기·42 bulge·50/51 각도·70 플래그 등).
외부 라이브러리·다른 구현의 소스를 쓰지 않는다. 이 모듈은 순수하다(파일을 읽는 load 만 예외이며 프로젝트·그래프를 모른다).

읽는 범위(2D 선만)
- LINE · LWPOLYLINE(bulge 는 호를 5도 간격 꺾은선으로 근사) · POLYLINE(2D, VERTEX 의 bulge 포함) · CIRCLE(원 보존) · ARC(5도 간격 꺾은선) · TEXT(1줄 문자)
- BLOCK/INSERT: 삽입점 이동·회전·축척(비균등·거울 포함)을 겹쳐 전개한다(깊이 8). 열·행 배열 INSERT·순환·너무 깊은 중첩은 세지만 읽지 않는다
- 그 밖(HATCH·MTEXT·DIMENSION·SPLINE·ELLIPSE·3D 폴리선·압출 방향이 +Z 가 아닌 엔티티 등)은 종류별로 세고 이유를 적는다. 종이 공간(그룹 67=1)은 읽지 않고 센다
- 바이너리 DXF·DWG·UTF-16 은 거절한다. 짝이 안 맞는 줄·정수가 아닌 그룹 코드는 CadError(줄 번호 포함)다. 엔티티 하나의 값이 틀리면 그 엔티티만 이유와 함께 세고 계속한다
- 상한: 파일 MAX_BYTES·레코드 MAX_RECORDS·모델 공간 엔티티 MAX_ENTITIES·전개한 그림 항목 MAX_PRIMS. 넘으면 CadError(too_big)

그림 항목(원래 도면 단위, 층 이름은 파일 그대로)
    ("poly", 층, ((x, y), ...), 닫힘)   LINE·꺾은선·호(근사)
    ("circle", 층, cx, cy, r)           CIRCLE(균등 축척·거울·회전을 겪어도 원)
    ("text", 층, x, y, 높이, 글, 회전각 도, 앵커)   앵커 start·middle·end
"""
from __future__ import annotations

import codecs
import hashlib
import re
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from math import atan, atan2, ceil, cos, degrees, hypot, isfinite, radians, sin
from pathlib import Path

MAX_BYTES = 16 * 1024 * 1024
MAX_RECORDS = 400_000       # 그룹 코드 0 으로 시작하는 레코드(엔티티·정점·블록 머리·표 항목 등) 총수
MAX_ENTITIES = 100_000      # 모델 공간 엔티티 수(INSERT 전개 전)
MAX_PRIMS = 300_000         # 전개한 그림 항목 수
MAX_DEPTH = 8               # 블록 중첩 깊이
ARC_SEG_DEG = 5.0           # 호를 꺾은선으로 근사할 때 한 조각의 각(도): drafting.ARC_SEG_DEG 와 같다
COORD_MAX = 1e12            # 원래 단위 좌표의 절댓값 상한(넘으면 그 엔티티는 틀린 값으로 센다)
TEXT_MAX = 255

# $INSUNITS 코드 -> (이름, mm 환산). 천문 단위(17·18·19·20)는 환산하지 않는다(명시 인자를 요구한다)
INSUNITS = {0: "unitless", 1: "in", 2: "ft", 3: "mi", 4: "mm", 5: "cm", 6: "m", 7: "km", 8: "uin", 9: "mil", 10: "yd", 11: "ang", 12: "nm",
            13: "um", 14: "dm", 15: "dam", 16: "hm", 17: "gm", 18: "au", 19: "ly", 20: "pc", 21: "usft", 22: "usin", 23: "usyd", 24: "usmi"}
UNIT_MM = {"mm": 1.0, "cm": 10.0, "dm": 100.0, "m": 1000.0, "km": 1e6, "in": 25.4, "ft": 304.8, "yd": 914.4, "mi": 1609344.0, "mil": 0.0254,
           "uin": 2.54e-5, "um": 1e-3, "nm": 1e-6, "ang": 1e-7, "dam": 1e4, "hm": 1e5,
           "usft": 304.8006096012192, "usin": 25.4000508001016, "usyd": 914.4018288036576, "usmi": 1609347.2186944373}
EXPLICIT_UNITS = ("mm", "cm", "dm", "m", "km", "in", "ft", "yd")   # cad.link 의 unit 인자로 줄 수 있는 단위

_UNSUPPORTED = {
    "HATCH": "해치는 읽지 않는다(경계가 별도 선 엔티티로 있으면 그 선만 보인다)",
    "MTEXT": "여러 줄·서식 문자(MTEXT)는 읽지 않는다",
    "DIMENSION": "치수 엔티티는 읽지 않는다(치수 블록은 INSERT 가 아니라 DIMENSION 이 가리킨다)",
    "SPLINE": "스플라인은 읽지 않는다", "ELLIPSE": "타원은 읽지 않는다", "LEADER": "지시선 엔티티는 읽지 않는다", "MLEADER": "다중 지시선은 읽지 않는다",
    "SOLID": "채움 엔티티(SOLID·TRACE)는 읽지 않는다", "TRACE": "채움 엔티티(SOLID·TRACE)는 읽지 않는다", "3DFACE": "3D 면은 읽지 않는다",
    "POINT": "점 엔티티는 읽지 않는다", "RAY": "무한 선(RAY·XLINE)은 읽지 않는다", "XLINE": "무한 선(RAY·XLINE)은 읽지 않는다",
    "IMAGE": "래스터 이미지는 읽지 않는다", "WIPEOUT": "마스크(WIPEOUT)는 읽지 않는다", "VIEWPORT": "뷰포트는 읽지 않는다",
    "MESH": "3D 메시는 읽지 않는다", "REGION": "3D 솔리드(REGION·3DSOLID·BODY)는 읽지 않는다", "3DSOLID": "3D 솔리드(REGION·3DSOLID·BODY)는 읽지 않는다",
    "BODY": "3D 솔리드(REGION·3DSOLID·BODY)는 읽지 않는다", "OLE2FRAME": "OLE 개체는 읽지 않는다",
}
_IGNORED = frozenset({"ATTDEF", "ATTRIB", "VERTEX", "SEQEND"})   # 엔티티로 세지 않는다(INSERT 의 속성·폴리선의 정점·꼬리)
_NUM = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$")
_INT = re.compile(r"^[+-]?\d+$")
_BAD_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


class CadError(ValueError):
    """파일 전체를 못 읽는다. code: binary·dwg·encoding·syntax·not_dxf·too_big. line 은 문제가 있는 줄 번호(1부터)."""

    def __init__(self, msg: str, code: str = "syntax", line: int | None = None):
        super().__init__(msg)
        self.code = code
        self.line = line


class _Skip(Exception):
    """엔티티 하나를 못 읽는다(이유 문장)."""


@dataclass(eq=False)
class Cad:
    sha256: str
    size: int
    encoding: str
    version: str | None
    insunits: int | None            # 머리의 $INSUNITS(없으면 None)
    measurement: int | None         # 머리의 $MEASUREMENT(0 영국식·1 미터법, 없으면 None)
    layers: dict = field(default_factory=dict)       # 이름 -> {"color": ACI|None, "off": bool, "frozen": bool, "entities": 모델 공간 엔티티 수, "prims": 그림 항목 수}
    prims: list = field(default_factory=list)
    counts: dict = field(default_factory=dict)       # 모델 공간 엔티티 종류별 수(INSERT 전개 전, 못 읽는 것 포함)
    unsupported: dict = field(default_factory=dict)  # 종류 -> {"count": 수, "reasons": [이유...]} (블록 안에서 전개하며 만난 것도 센다)
    rejected: int = 0                # 모델 공간 엔티티 중 못 읽은 수(INSERT 안에서 못 읽은 것은 unsupported 에만 센다)
    blocks: int = 0                  # 블록 정의 수
    inserts: int = 0                 # 모델 공간 INSERT 수
    paper_space: int = 0             # 종이 공간 엔티티 수(읽지 않는다)
    replaced: int = 0                # 인코딩 오류로 대체 문자가 된 글자 수
    approx: int = 0                  # 호(bulge·ARC)를 꺾은선으로 근사한 수
    extents: tuple | None = None     # 원래 단위 (x0, y0, x1, y1)
    notes: list = field(default_factory=list)

    def unit_name(self) -> str | None:
        """머리 $INSUNITS 의 단위 이름(mm 환산이 있는 것만). 없음·0·환산 없는 단위는 None."""
        n = INSUNITS.get(self.insunits)
        return n if n in UNIT_MM else None

    def supported(self) -> int:
        """모델 공간 엔티티 중 읽은 수."""
        return sum(self.counts.values()) - self.rejected


# ================================================================ 인코딩·줄
def _decode(data: bytes) -> tuple[str, str, int]:
    head = data[:32]
    if head.startswith(b"AutoCAD Binary DXF"):
        raise CadError("바이너리 DXF 는 읽지 않는다(ASCII DXF 로 저장하세요)", "binary")
    if re.match(rb"^AC1\d{3}", head):
        raise CadError("DWG 는 비공개 형식이라 읽지 않는다(DXF 로 저장하세요)", "dwg")
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise CadError("UTF-16 DXF 는 읽지 않는다(UTF-8 이나 ANSI 로 저장하세요)", "encoding")
    if b"\x00" in data[:4096]:
        raise CadError("텍스트 DXF 가 아니다(NUL 바이트가 있다)", "binary")
    try:
        return data.decode("utf-8-sig"), "utf-8", 0
    except UnicodeDecodeError:
        pass
    m = re.search(rb"\$DWGCODEPAGE\r?\n\s*3\r?\n([^\r\n]+)", data[:65536])   # R2004 이전 DXF: 머리의 코드 페이지(예: ANSI_949)가 인코딩이다
    cp = None
    if m:
        name = m.group(1).decode("ascii", "ignore").strip().lower()
        n = re.match(r"^ansi_(\d{3,5})$", name)
        cp = f"cp{n.group(1)}" if n else (name or None)
    for cand in (cp, "cp1252"):
        if cand is None:
            continue
        try:
            codecs.lookup(cand)
        except LookupError:
            continue
        text = data.decode(cand, "replace")
        return text, cand, text.count("�")
    text = data.decode("latin-1")
    return text, "latin-1", 0


def _pairs(text: str) -> list[tuple[int, str]]:
    lines = text.split("\n")
    while lines and lines[-1].strip() == "":
        lines.pop()
    if len(lines) % 2:
        raise CadError(f"{len(lines)}번째 줄: 그룹 코드 뒤에 값 줄이 없다(짝이 안 맞는다)", "syntax", len(lines))
    out = []
    for i in range(0, len(lines), 2):
        c = lines[i].strip()
        if not _INT.match(c) or not -5 <= int(c) <= 1071:
            raise CadError(f"{i + 1}번째 줄: 그룹 코드가 아니다: {c[:20]!r}", "syntax", i + 1)
        out.append((int(c), lines[i + 1].rstrip("\r")))
    return out


def _sections(pairs) -> dict[str, list]:
    secs: dict[str, list] = {}
    i, n = 0, len(pairs)
    while i < n:
        c, v = pairs[i]
        v = v.strip()
        if c == 999:
            i += 1
        elif c == 0 and v == "EOF":
            break
        elif c == 0 and v == "SECTION":
            if i + 1 >= n or pairs[i + 1][0] != 2:
                raise CadError(f"{2 * i + 1}번째 줄: SECTION 뒤에 이름(그룹 코드 2)이 없다", "syntax", 2 * i + 1)
            name = pairs[i + 1][1].strip().upper()
            j = i + 2
            while j < n and not (pairs[j][0] == 0 and pairs[j][1].strip() == "ENDSEC"):
                j += 1
            if j >= n:
                raise CadError(f"{name} 섹션이 ENDSEC 로 끝나지 않는다", "syntax", 2 * n)
            secs.setdefault(name, []).extend(pairs[i + 2:j])
            i = j + 1
        else:
            raise CadError(f"{2 * i + 1}번째 줄: 섹션 밖에 데이터가 있다(DXF 가 아니다)", "not_dxf", 2 * i + 1)
    return secs


def _records(pairs) -> list[list]:
    out: list[list] = []
    cur = None
    for c, v in pairs:
        if c == 0:
            cur = [(0, v.strip())]
            out.append(cur)
            if len(out) > MAX_RECORDS:
                raise CadError(f"레코드가 {MAX_RECORDS:,}개를 넘는다", "too_big")
        elif cur is not None:
            cur.append((c, v))
    return out


def _first(rec, code, default=None):
    for c, v in rec:
        if c == code:
            return v
    return default


def _num(s) -> float:
    s = s.strip()
    if not _NUM.match(s):
        raise _Skip(f"숫자가 아니다: {s[:20]!r}")
    v = float(s)
    if not isfinite(v) or abs(v) > COORD_MAX:
        raise _Skip("좌표가 범위를 벗어났다")
    return v


def _need(rec, code) -> float:
    v = _first(rec, code)
    if v is None:
        raise _Skip(f"그룹 코드 {code} 가 없다")
    return _num(v)


def _opt(rec, code, default) -> float:
    v = _first(rec, code)
    return default if v is None else _num(v)


def _intv(rec, code, default=0) -> int:
    v = _first(rec, code)
    if v is None:
        return default
    v = v.strip()
    if not _INT.match(v):
        raise _Skip(f"정수가 아니다: {v[:20]!r}")
    return int(v)


def _ocs_plus_z(rec) -> None:
    """압출 방향(210·220·230)이 +Z 가 아니면 못 읽는다(OCS 변환을 하지 않는다)."""
    if _first(rec, 210) is None and _first(rec, 220) is None and _first(rec, 230) is None:
        return
    nx, ny, nz = _opt(rec, 210, 0.0), _opt(rec, 220, 0.0), _opt(rec, 230, 1.0)
    if abs(nx) > 1e-9 or abs(ny) > 1e-9 or nz < 1.0 - 1e-9:
        raise _Skip("압출 방향이 +Z 가 아니다(OCS 변환은 하지 않는다)")


# ================================================================ 기하
def _arc_pts(cx, cy, r, a0, a1) -> list:
    """중심 c, 반지름 r, a0 -> a1 반시계 호(도)의 점. 5도 이하 간격, 끝점은 정확히 두 끝이다."""
    sweep = (a1 - a0) % 360.0 or 360.0
    n = max(2, int(ceil(sweep / ARC_SEG_DEG - 1e-9)))
    return [(cx + r * cos(radians(a0 + sweep * k / n)), cy + r * sin(radians(a0 + sweep * k / n))) for k in range(n + 1)]


def _bulge_pts(p0, p1, b) -> list:
    """두 점 사이의 bulge(= tan(포함각/4), 양수 반시계) 호를 점 목록(p0·p1 포함)으로. 아주 작은 bulge·같은 점은 직선이다."""
    c = hypot(p1[0] - p0[0], p1[1] - p0[1])
    if abs(b) < 1e-9 or c < 1e-12:
        return [p0, p1]
    theta = 4.0 * atan(b)                       # 포함각(라디안, 부호가 방향)
    off = c * (1.0 - b * b) / (4.0 * b)         # 현 중점에서 중심까지(왼쪽 +)
    ux, uy = (p1[0] - p0[0]) / c, (p1[1] - p0[1]) / c
    cx, cy = (p0[0] + p1[0]) / 2.0 - uy * off, (p0[1] + p1[1]) / 2.0 + ux * off
    r = abs(c * (1.0 + b * b) / (4.0 * b))
    a_s = atan2(p0[1] - cy, p0[0] - cx)
    n = max(2, int(ceil(abs(degrees(theta)) / ARC_SEG_DEG - 1e-9)))
    mid = [(cx + r * cos(a_s + theta * k / n), cy + r * sin(a_s + theta * k / n)) for k in range(1, n)]
    return [p0, *mid, p1]


def _poly_pts(verts, closed) -> tuple[list, bool]:
    """정점 [(x, y, bulge)] -> 호를 근사한 점 목록과 호가 있었는지."""
    out = []
    arcs = False
    n = len(verts)
    for i in range(n if closed else n - 1):
        a, b = verts[i], verts[(i + 1) % n]
        seg = _bulge_pts((a[0], a[1]), (b[0], b[1]), a[2])
        arcs = arcs or len(seg) > 2
        out.extend(seg if not out else seg[1:])
    if closed and out and out[0] == out[-1] and len(out) > 2:
        out.pop()   # 닫는 변의 끝점이 첫 점이라 중복이다(닫힘 표시가 있다)
    return out, arcs


def _text_plain(s: str) -> str:
    def rep(m):
        g = m.group(0)
        if g.startswith("%%"):
            return {"d": "°", "p": "±", "c": "Ø", "%": "%"}.get(m.group(1).lower(), "")
        if g.startswith("\\U+"):
            cp = int(m.group(2), 16)
            return "" if 0xD800 <= cp <= 0xDFFF else chr(cp)
        return "^"
    s = re.sub(r"%%([dDpPcC%uUoO])|\\U\+([0-9A-Fa-f]{4})|\^ ", rep, s)
    return _BAD_CTRL.sub(" ", s).strip()[:TEXT_MAX]


# 행렬 (a, b, c, d, e, f): x' = a x + c y + e, y' = b x + d y + f
_I = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def _mul(m, n):
    """m ∘ n (n 을 먼저 적용하고 m 을 적용한다)."""
    return (m[0] * n[0] + m[2] * n[1], m[1] * n[0] + m[3] * n[1], m[0] * n[2] + m[2] * n[3], m[1] * n[2] + m[3] * n[3],
            m[0] * n[4] + m[2] * n[5] + m[4], m[1] * n[4] + m[3] * n[5] + m[5])


def _ap(m, x, y):
    return (m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5])


# ================================================================ 읽기 본체
class _Ctx:
    def __init__(self, cad: Cad, blocks: dict):
        self.cad = cad
        self.blocks = blocks

    def unsupported(self, kind: str, reason: str) -> None:
        u = self.cad.unsupported.setdefault(kind, {"count": 0, "reasons": []})
        u["count"] += 1
        if reason not in u["reasons"] and len(u["reasons"]) < 3:
            u["reasons"].append(reason)

    def add(self, prim: tuple) -> None:
        if len(self.cad.prims) >= MAX_PRIMS:
            raise CadError(f"전개한 그림 항목이 {MAX_PRIMS:,}개를 넘는다", "too_big")
        self.cad.prims.append(prim)
        self.cad.layers.setdefault(prim[1], {"color": None, "off": False, "frozen": False, "entities": 0, "prims": 0})


def _layer_of(rec, inherit) -> str:
    ly = (_first(rec, 8, "0") or "0").strip() or "0"
    return inherit if (ly == "0" and inherit is not None) else ly


def _emit(ctx: _Ctx, kind, rec, subs, layer_in, m, depth) -> None:
    """엔티티 하나를 그림 항목으로. 못 읽는 것은 _Skip 을 던진다."""
    layer = _layer_of(rec, layer_in)
    if kind == "LINE":
        a, b = _ap(m, _need(rec, 10), _need(rec, 20)), _ap(m, _need(rec, 11), _need(rec, 21))
        ctx.add(("poly", layer, (a, b), False))
    elif kind == "LWPOLYLINE":
        _ocs_plus_z(rec)
        flag = _intv(rec, 70)
        verts = []
        for c, v in rec:
            if c == 10:
                verts.append([_num(v), None, 0.0])
            elif c == 20 and verts and verts[-1][1] is None:
                verts[-1][1] = _num(v)
            elif c == 42 and verts:
                verts[-1][2] = _num(v)
        if any(q[1] is None for q in verts):
            raise _Skip("정점의 y(그룹 코드 20)가 없다")
        if len(verts) < 2:
            raise _Skip("정점이 2개 미만이다")
        _add_poly(ctx, layer, verts, bool(flag & 1), m)
    elif kind == "POLYLINE":
        _ocs_plus_z(rec)
        flag = _intv(rec, 70)
        if flag & 8 or flag & 16 or flag & 64:
            raise _Skip("3D 폴리선·메시·폴리페이스는 읽지 않는다")
        if flag & 6:
            raise _Skip("곡선·스플라인 맞춤 폴리선은 읽지 않는다")
        verts = []
        for s in subs:
            if s[0][1] == "VERTEX" and not (_intv(s, 70) & 16):   # 16 = 스플라인 틀 제어점은 건너뛴다
                verts.append([_need(s, 10), _need(s, 20), _opt(s, 42, 0.0)])
        if len(verts) < 2:
            raise _Skip("정점이 2개 미만이다")
        _add_poly(ctx, layer, verts, bool(flag & 1), m)
    elif kind in ("CIRCLE", "ARC"):
        _ocs_plus_z(rec)
        cx, cy, r = _need(rec, 10), _need(rec, 20), _need(rec, 40)
        if not r > 0:
            raise _Skip("반지름이 0 이하다")
        if kind == "CIRCLE":
            sx, sy = hypot(m[0], m[1]), hypot(m[2], m[3])
            if abs(sx - sy) < 1e-9 * max(1.0, sx) and abs(m[0] * m[2] + m[1] * m[3]) < 1e-9 * max(1.0, sx * sy):   # 균등 축척 + 직교 = 원이 원으로
                x, y = _ap(m, cx, cy)
                ctx.add(("circle", layer, x, y, r * sx))
            else:
                ctx.add(("poly", layer, tuple(_ap(m, *q) for q in _arc_pts(cx, cy, r, 0.0, 360.0)[:-1]), True))
                ctx.cad.approx += 1
        else:
            ctx.add(("poly", layer, tuple(_ap(m, *q) for q in _arc_pts(cx, cy, r, _need(rec, 50), _need(rec, 51))), False))
            ctx.cad.approx += 1
    elif kind == "TEXT":
        _ocs_plus_z(rec)
        txt = _text_plain(_first(rec, 1, "") or "")
        h = _need(rec, 40)
        if not txt:
            return
        if not h > 0:
            raise _Skip("글자 높이가 0 이하다")
        hj = _intv(rec, 72)
        anchor = {1: "middle", 2: "end", 4: "middle"}.get(hj, "start")
        if (hj in (1, 2, 4) or _intv(rec, 73)) and _first(rec, 11) is not None:   # 가운데·오른쪽·가운데 맞춤·세로 맞춤이 있으면 맞춤점(11·21)이 기준이다(양쪽·맞춤 채움은 삽입점)
            x, y = _need(rec, 11), _need(rec, 21)
        else:
            x, y = _need(rec, 10), _need(rec, 20)
        rot = _opt(rec, 50, 0.0)
        gx, gy = _ap(m, x, y)
        ang = (rot + degrees(atan2(m[1], m[0]))) % 360.0
        ctx.add(("text", layer, gx, gy, h * hypot(m[2], m[3]), txt, ang, anchor))
    elif kind == "INSERT":
        _insert(ctx, rec, subs, layer, m, depth)
    else:
        raise _Skip(None)   # 종류별 이유 사전에 있는 못 읽는 엔티티


def _guard(ctx: _Ctx, kind, rec, subs, layer, m, depth) -> bool:
    """_emit 을 부르고, 이 엔티티가 못 읽히면 이유와 함께 세고 False 를 돌려준다(CadError 는 그대로 던진다)."""
    n0 = len(ctx.cad.prims)
    try:
        _emit(ctx, kind, rec, subs, layer, m, depth)
        return True
    except CadError:
        raise   # 상한 초과 등 파일 전체의 오류는 엔티티 하나의 오류로 삼키지 않는다(CadError 는 ValueError 이기도 하다)
    except _Skip as ex:
        why = ex.args[0] or _UNSUPPORTED.get(kind) or "지원하지 않는 엔티티 종류"
    except (ArithmeticError, ValueError):
        why = "값을 계산할 수 없다"
    del ctx.cad.prims[n0:]   # 일부만 낸 항목은 거둔다(층별 항목 수는 되돌리지 않으므로 아래에서 다시 센다)
    ctx.unsupported(kind, why)
    return False


def _add_poly(ctx, layer, verts, closed, m) -> None:
    pts, arcs = _poly_pts(verts, closed)
    ctx.cad.approx += bool(arcs)
    ctx.add(("poly", layer, tuple(_ap(m, *q) for q in pts), closed))


def _insert(ctx: _Ctx, rec, subs, layer, m, depth) -> None:
    name = (_first(rec, 2, "") or "").strip()
    if (_intv(rec, 70, 1) > 1) or (_intv(rec, 71, 1) > 1):
        raise _Skip("열·행 배열 INSERT 는 읽지 않는다")
    _ocs_plus_z(rec)
    blk = ctx.blocks.get(name)
    if blk is None:
        raise _Skip(f"블록 정의가 없다: {name[:30]}")
    if depth >= MAX_DEPTH:
        raise _Skip(f"블록 중첩이 {MAX_DEPTH}단계를 넘는다(순환일 수 있다)")
    sx, sy = _opt(rec, 41, 1.0), _opt(rec, 42, 1.0)
    if sx == 0.0 or sy == 0.0:
        raise _Skip("INSERT 축척이 0 이다")
    th = radians(_opt(rec, 50, 0.0))
    c, s = cos(th), sin(th)
    bx, by, ents = blk
    # 삽입 변환 = 이동(삽입점) ∘ 회전 ∘ 축척 ∘ 이동(-기준점): 먼저 기준점을 원점으로, 축척, 회전, 삽입점으로
    mi = (c * sx, s * sx, -s * sy, c * sy, _need(rec, 10), _need(rec, 20))
    mi = _mul(mi, (1.0, 0.0, 0.0, 1.0, -bx, -by))
    mm = _mul(m, mi)
    for kind, r, sb in ents:
        _guard(ctx, kind, r, sb, layer, mm, depth + 1)


def _entities(recs) -> list[tuple]:
    """레코드 -> (종류, 레코드, 딸린 레코드). POLYLINE 의 VERTEX·INSERT(66=1)의 ATTRIB 은 SEQEND 까지 묶는다."""
    out = []
    i, n = 0, len(recs)
    while i < n:
        r = recs[i]
        t = r[0][1]
        j = i + 1
        subs = []
        if t == "POLYLINE" or (t == "INSERT" and _first(r, 66, "0").strip() == "1"):
            while j < n and recs[j][0][1] in ("VERTEX", "ATTRIB"):
                subs.append(recs[j])
                j += 1
            if j < n and recs[j][0][1] == "SEQEND":
                j += 1
        if t not in _IGNORED:
            out.append((t, r, subs))
        i = j
    return out


def _blocks(recs) -> dict:
    """BLOCKS 섹션 -> {이름: (기준점 x, y, [(종류, 레코드, 딸린 레코드)])}."""
    out: dict = {}
    cur = None
    body: list = []
    for r in recs:
        t = r[0][1]
        if t == "BLOCK":
            cur = ((_first(r, 2, "") or "").strip(), r)
            body = []
        elif t == "ENDBLK":
            if cur is not None:
                try:
                    bx, by = _opt(cur[1], 10, 0.0), _opt(cur[1], 20, 0.0)
                except _Skip:
                    bx = by = 0.0   # 기준점 값이 틀리면 원점으로 읽는다
                out[cur[0]] = (bx, by, _entities(body))
            cur = None
        elif cur is not None:
            body.append(r)
    return out


def read(data: bytes) -> Cad:
    """DXF 바이트 -> Cad. 파일 전체를 못 읽으면 CadError. 프로젝트·파일 시스템을 모른다."""
    if len(data) > MAX_BYTES:
        raise CadError(f"파일이 {MAX_BYTES // (1024 * 1024)}MB 를 넘는다", "too_big")
    text, enc, replaced = _decode(data)
    pairs = _pairs(text)
    secs = _sections(pairs)
    if "ENTITIES" not in secs:
        raise CadError("ENTITIES 섹션이 없다(DXF 가 아니다)", "not_dxf")
    head: dict = {}
    cur = None
    for c, v in secs.get("HEADER", ()):
        if c == 9:
            cur = v.strip()
            head[cur] = []
        elif cur is not None:
            head[cur].append((c, v))

    def hvar(name, code):
        for c, v in head.get(name, ()):
            if c == code and _INT.match(v.strip()):
                return int(v.strip())
        return None

    ver = next((v.strip() for c, v in head.get("$ACADVER", ()) if c == 1), None)
    cad = Cad(sha256=hashlib.sha256(data).hexdigest(), size=len(data), encoding=enc, version=ver, insunits=hvar("$INSUNITS", 70),
              measurement=hvar("$MEASUREMENT", 70), replaced=replaced)
    for r in _records(secs.get("TABLES", ())):   # 층 표(켜짐·동결·색)
        if r[0][1] == "LAYER":
            name = (_first(r, 2, "") or "").strip()
            if not name:
                continue
            col = _first(r, 62)
            col = int(col.strip()) if col is not None and _INT.match(col.strip()) else None
            fl = _first(r, 70)
            fl = int(fl.strip()) if fl is not None and _INT.match(fl.strip()) else 0
            cad.layers[name] = {"color": abs(col) if col is not None else None, "off": col is not None and col < 0, "frozen": bool(fl & 1), "entities": 0, "prims": 0}
    blocks = _blocks(_records(secs.get("BLOCKS", ())))
    cad.blocks = len([k for k in blocks if not k.startswith("*")])
    ents = _entities(_records(secs["ENTITIES"]))
    if len(ents) > MAX_ENTITIES:
        raise CadError(f"모델 공간 엔티티가 {MAX_ENTITIES:,}개를 넘는다", "too_big")
    ctx = _Ctx(cad, blocks)
    for kind, rec, subs in ents:
        if (_first(rec, 67, "0") or "0").strip() == "1":
            cad.paper_space += 1
            continue
        cad.counts[kind] = cad.counts.get(kind, 0) + 1
        ly = (_first(rec, 8, "0") or "0").strip() or "0"
        cad.layers.setdefault(ly, {"color": None, "off": False, "frozen": False, "entities": 0, "prims": 0})["entities"] += 1
        if kind == "INSERT":
            cad.inserts += 1
        if not _guard(ctx, kind, rec, subs, None, _I, 0):
            cad.rejected += 1
    for ly in cad.layers.values():   # 층별 항목 수는 마지막에 한 번에 센다(일부만 내고 거둔 엔티티가 섞이지 않게)
        ly["prims"] = 0
    for p in cad.prims:
        cad.layers[p[1]]["prims"] += 1
    if cad.replaced:
        cad.notes.append(f"인코딩({enc})으로 읽지 못한 글자 {cad.replaced}개를 대체 문자로 읽었다")
    xs, ys = [], []
    for p in cad.prims:
        if p[0] == "poly":
            xs += [q[0] for q in p[2]]
            ys += [q[1] for q in p[2]]
        elif p[0] == "circle":
            xs += [p[2] - p[4], p[2] + p[4]]
            ys += [p[3] - p[4], p[3] + p[4]]
        else:
            xs.append(p[2])
            ys.append(p[3])
    if xs:
        cad.extents = (min(xs), min(ys), max(xs), max(ys))
    return cad


# ================================================================ 파일
_CACHE: "OrderedDict[tuple, tuple[Cad, str | None]]" = OrderedDict()   # (경로, 수정 시각, 크기) -> (읽은 결과, 내용 해시 또는 None)
CACHE_MAX = 3
RACY_NS = 3_000_000_000   # 읽을 때 수정 시각이 지금에서 이만큼 안이면 (경로, 수정 시각, 크기)만으로는 같은 내용이라 믿지 않는다(시각 눈금이 굵은 파일 시스템 2초 + 여유)


def load(path: Path, fresh: bool = False) -> Cad:
    """파일을 읽는다. 같은 파일(경로·수정 시각·크기가 같음)은 프로세스 안에서 읽은 결과를 다시 쓴다(fresh 면 다시 읽는다). 못 읽으면 CadError, 파일 오류는 OSError.

    방금 쓴 파일(읽는 시점에 수정 시각이 RACY_NS 안, 또는 미래)은 같은 시각 눈금 안에 같은 크기로 덮어쓰면 열쇠가 같으므로, 다음에 쓸 때 내용 해시를 견준다.
    오래전에 쓴 파일은 이후의 덮어쓰기가 반드시 새 수정 시각을 가지므로 파일을 다시 읽지 않는다(반복 읽기 시간은 이전과 같다)."""
    st = path.stat()
    if st.st_size > MAX_BYTES:
        raise CadError(f"파일이 {MAX_BYTES // (1024 * 1024)}MB 를 넘는다", "too_big")
    key = (str(path), st.st_mtime_ns, st.st_size)
    racy = time.time_ns() - st.st_mtime_ns < RACY_NS
    data = None
    if not fresh:
        hit = _CACHE.get(key)
        if hit is not None:
            cad, digest = hit
            if digest is not None:   # 방금 쓴 파일로 읽어 둔 것: 내용이 같아야 다시 쓴다
                data = path.read_bytes()
                if hashlib.sha256(data).hexdigest() != digest:
                    cad = None
                elif not racy:   # 눈금이 지난 뒤에 같은 내용임을 확인했다: 다음부터는 읽지 않는다
                    _CACHE[key] = (cad, None)
            if cad is not None:
                _CACHE.move_to_end(key)
                return cad
    if data is None:
        data = path.read_bytes()
    cad = read(data)
    _CACHE[key] = (cad, hashlib.sha256(data).hexdigest() if racy else None)
    _CACHE.move_to_end(key)
    while len(_CACHE) > CACHE_MAX:
        _CACHE.popitem(last=False)
    return cad


def drop_cache() -> None:
    _CACHE.clear()


def scale_of(cad: Cad, unit: str | None) -> tuple[str | None, str, float | None]:
    """(단위 이름, 출처 header|explicit|none, mm 환산). unit 을 주면 그것이 우선이다. 머리가 없음·0·환산 없는 단위면 (None, "none", None)."""
    if unit is not None:
        return unit, "explicit", UNIT_MM[unit]
    n = cad.unit_name()
    return (n, "header", UNIT_MM[n]) if n else (None, "none", None)
