# SPDX-License-Identifier: MPL-2.0
"""공유 좌표·기준점 (W2 마흔다섯 번째 PR, COL-06).

Revit 의 공유 좌표는 모델의 내부 원점이 측량(공유) 좌표계의 어디에 놓이는지를 이동(동·북)·고도·진북 회전각으로 정한다.
요소의 내부 좌표는 바뀌지 않고, 표고·좌표 표시와 내보내기 좌표계(IFC)가 이 값을 쓴다. 이 모듈은 저장 규약·값 검사·좌표 변환(순수 계산)을 맡는다.
명령은 commands_coords.py, IFC 에 싣는 일은 ifc_georef.py. ifcopenshell·파일·시각·난수를 쓰지 않는다.
외래 IFC 의 IfcSite 위경도(도·분·초·백만분초 정수 목록) <-> 십진 도 변환(dms_to_deg·deg_to_dms)도 여기 둔다(W2 마흔여덟 번째 PR).
위경도 입력 편의(W2 쉰일곱 번째 PR): 도·분·초 글(`37°33'59.4"N`)을 십진 도로 읽는 parse_dms. 저장·출력은 그대로 십진 도다(설계는 baseline.md 116절).
출력 편의(W2 쉰여덟 번째 PR): coords.get 이 선택 인자 dms 로 같은 글을 돌려주도록 십진 도 -> 도·분·초 글 format_dms 를 둔다(parse_dms 의 역, 117절).
프로젝트 위치(위도·경도, W2 쉰 번째 PR): 선택 키 latitude·longitude(십진 도, 둘이 함께 있거나 함께 없다)를 같은 행에 더한다. 0 도도 올바른 값(적도·본초 자오선)이라
다른 숫자 필드와 달리 0.0 도 저장한다(없음 = 키 없음). IFC 내보내기는 IfcSite.RefLatitude·RefLongitude 에 싣는다(ifc_georef.py).

정의(내부 좌표 (x, y, z) mm -> 공유 좌표 (E, N, H) mm):
    E = east  + x cos(θ) - y sin(θ)
    N = north + x sin(θ) + y cos(θ)
    H = elevation + z
    θ = north_angle(도): 진북이 내부 좌표의 +y 에서 시계방향으로 θ 만큼 돌아 있다(대지 site.north_angle 과 같은 규약).
    그래서 진북은 내부 좌표에서 (sin θ, cos θ) 방향이고, 공유 좌표의 동(E)축은 내부 좌표에서 (cos θ, -sin θ) 방향이다.
    east·north·elevation 은 "내부 원점(0, 0, 0)의 공유 좌표"다(IfcMapConversion 의 Eastings·Northings·OrthogonalHeight 와 같은 뜻).

저장(비 IFC 의도 요소 `pcoords`, family_id project.coords, 정의는 DoBIM_Defs 로 IFC 를 왕복한다):
    params = {"name": "coords", "east"?: mm, "north"?: mm, "elevation"?: mm, "north_angle"?: 도, "crs"?: 좌표계 이름, "latitude"?: 도, "longitude"?: 도}
    **기본 값(모두 0, 좌표계 이름 없음, 위치 없음)과 다른 키만 있다**(정규형). 모두 기본이면 행이 없다: 공유 좌표를 쓰지 않은 프로젝트의 저장 바이트는 그대로다.
    수는 모두 실수형(float)이고 0 이 아닌 것만 있다(위도·경도만 0.0 도 있는 값이다). 행 id 는 프로젝트마다 같은 고정 id(ID)라서 프로젝트당 하나뿐이다.
"""
from __future__ import annotations

import hashlib
import re
from decimal import ROUND_HALF_EVEN, Decimal, localcontext
from math import cos, isfinite, radians, sin

NAME = "coords"
FIELDS = ("east", "north", "elevation", "north_angle")
LATLON = ("latitude", "longitude")   # 프로젝트 위치(W2 쉰 번째 PR): 십진 도, 둘이 함께 있거나 함께 없다
LATLON_LIMIT = {"latitude": 90.0, "longitude": 180.0}   # 절댓값 상한(도)
LIMIT = {"east": 1e12, "north": 1e12, "elevation": 1e12, "north_angle": 360.0}   # 값의 절댓값 상한(mm·도). 측량 좌표 mm 값은 1e9(1,000,000 km) 안이면 충분하다
LATLON_TOL = 1.5e-10   # 십진 도 <-> 백만분초 목록 왕복의 허용 오차(도). 백만분초 한 칸 = 2.78e-10 도 = 반올림 오차 상한 1.39e-10 도 + 12자리 반올림 여유
CRS_MAX = 100          # 좌표계 이름 길이 상한(예: "EPSG:5186")
DEFAULT = {"east": 0.0, "north": 0.0, "elevation": 0.0, "north_angle": 0.0, "crs": None}


def _det_id(*parts) -> str:
    """commands._det_id 와 같은 규칙(22자 id). 이 모듈이 commands 를 import 하지 않게 한 벌 둔다(시험이 같음을 확인한다)."""
    alpha = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$"
    n = int.from_bytes(hashlib.sha256("\x1f".join(parts).encode("utf-8")).digest()[:16], "big")
    out = []
    for _ in range(22):
        out.append(alpha[n & 63])
        n >>= 6
    return "".join(reversed(out))


ID = _det_id("pcoords", "project")   # 공유 좌표 행의 고정 id(프로젝트당 하나)


# ================================================================ 값 검사 (kinds 가 부른다)
def crs_ok(v) -> bool:
    """좌표계 이름: 1~CRS_MAX 자, 제어 문자·짝 없는 서로게이트 없음(IFC 문자열로 실을 수 있어야 한다)."""
    return (isinstance(v, str) and 1 <= len(v) <= CRS_MAX and v == v.strip()
            and not any(ord(c) < 32 or ord(c) == 127 or 0xD800 <= ord(c) <= 0xDFFF for c in v))


def params_error(p) -> str | None:
    """pcoords 행 params 의 문제(없으면 None). 기본 값과 같은 키는 정규형이 아니라 거절한다."""
    if not isinstance(p, dict) or p.get("name") != NAME or not set(p) <= {"name", *FIELDS, "crs", *LATLON}:
        return "pcoords 의 파라미터 이름이 다르다"
    if len(p) == 1:
        return "pcoords 는 기본과 다른 값이 하나 이상 있어야 한다(모두 기본이면 행이 없다)"
    for k in FIELDS:
        if k in p:
            v = p[k]
            if type(v) is not float or not isfinite(v) or abs(v) > LIMIT[k]:
                return f"pcoords.{k} 값이 올바르지 않다"
            if v == 0.0:
                return f"pcoords.{k} 가 기본 값(0)과 같다(기본 값은 저장하지 않는다)"
    if "crs" in p and not crs_ok(p["crs"]):
        return "pcoords.crs 값이 올바르지 않다"
    if ("latitude" in p) != ("longitude" in p):
        return "pcoords 의 위도와 경도는 함께 있어야 한다"
    for k in LATLON:
        if k in p:
            v = p[k]
            if type(v) is not float or not isfinite(v) or abs(v) > LATLON_LIMIT[k]:
                return f"pcoords.{k} 값이 올바르지 않다(위도 ±90, 경도 ±180 도)"
            if str(v) == "-0.0":
                return f"pcoords.{k} 가 -0.0 이다(0.0 으로 저장한다)"
    return None


def params_of(values: dict) -> dict | None:
    """값 {east, north, elevation, north_angle, crs} -> 저장 params(정규형). 기본과 같은 값은 뺀다. 모두 기본이면 None(행이 없다)."""
    out = {"name": NAME}
    for k in FIELDS:
        v = float(values.get(k, 0.0))
        if v != 0.0:   # -0.0 도 0 이라 뺀다
            out[k] = v
    if values.get("crs") is not None:
        out["crs"] = values["crs"]
    for k in LATLON:   # 위치는 0.0 도 값이라 None 이 아니면 저장한다(-0.0 은 0.0 으로)
        if values.get(k) is not None:
            out[k] = float(values[k]) + 0.0
    return out if len(out) > 1 else None


def latlon(params) -> tuple[float, float] | None:
    """행의 프로젝트 위치 (위도, 경도) 십진 도. 없으면 None."""
    if params is None or "latitude" not in params:
        return None
    return params["latitude"], params.get("longitude")


def effective(params) -> dict:
    """지금 값(행이 없으면 기본). 키가 없는 값은 기본이다."""
    if params is None:
        return dict(DEFAULT)
    return {**DEFAULT, **{k: v for k, v in params.items() if k != "name"}}


def of(g):
    """그래프 질의 안에서 읽는 공유 좌표 params(행이 없으면 None). 행 입력을 읽으므로 설정이 바뀌면 이 값을 읽은 질의가 다시 계산된다."""
    r = g.input(("el", ID))
    return None if r is None else r["params"]


# ================================================================ 좌표 변환 (순수 계산)
def axes(angle: float) -> tuple[float, float]:
    """회전각 θ(도) -> (cos θ, sin θ)."""
    t = radians(angle)
    return cos(t), sin(t)


def to_shared(eff: dict, x: float, y: float, z: float | None = None):
    """내부 좌표 -> 공유 좌표 (E, N, H|None)."""
    c, s = axes(eff["north_angle"])
    return (eff["east"] + x * c - y * s, eff["north"] + x * s + y * c, None if z is None else eff["elevation"] + z)


def to_internal(eff: dict, e: float, n: float, h: float | None = None):
    """공유 좌표 -> 내부 좌표 (x, y, z|None). to_shared 의 역이다."""
    c, s = axes(eff["north_angle"])
    dx, dy = e - eff["east"], n - eff["north"]
    return (dx * c + dy * s, -dx * s + dy * c, None if h is None else h - eff["elevation"])


def survey(params):
    """도면 좌표 기호(spot_coord)가 쓰는 변환 (E0, N0, cos, sin) — drafting.survey_en 과 같은 모양. 이동·회전이 모두 0 이면 None(내부 좌표 그대로)."""
    if params is None or not any(k in params for k in ("east", "north", "north_angle")):
        return None
    e = effective(params)
    c, s = axes(e["north_angle"])
    return (e["east"], e["north"], c, s)


def dms_to_deg(parts, limit: int) -> float:
    """IfcCompoundPlaneAngleMeasure(도·분·초[·백만분초] 정수 목록) -> 십진 도(소수 12자리). limit = 도의 절댓값 상한(위도 90·경도 180).
    규칙: 3~4개 정수, |분|·|초| < 60, |백만분초| < 1e6, 모든 성분의 부호가 같다(0 은 어느 쪽이든 된다), 합계가 limit 도 이하. 어기면 ValueError."""
    p = list(parts)
    if not 3 <= len(p) <= 4 or any(type(v) is not int for v in p):
        raise ValueError("도·분·초(·백만분초) 정수 3~4개여야 한다")
    d, m, s, u = p[0], p[1], p[2], (p[3] if len(p) == 4 else 0)
    if abs(m) >= 60 or abs(s) >= 60 or abs(u) >= 1_000_000:
        raise ValueError("분·초는 60 미만, 백만분초는 1,000,000 미만이어야 한다")
    if any(v > 0 for v in p) and any(v < 0 for v in p):
        raise ValueError("성분의 부호가 섞여 있다")
    sign = -1.0 if any(v < 0 for v in p) else 1.0
    total = abs(d) + abs(m) / 60.0 + abs(s) / 3600.0 + abs(u) / 3_600_000_000.0
    if total > limit:
        raise ValueError(f"절댓값이 {limit} 도를 넘는다")
    return round(sign * total, 12) + 0.0


def deg_to_dms(deg: float) -> list[int]:
    """십진 도 -> [도, 분, 초, 백만분초](IfcCompoundPlaneAngleMeasure). 백만분초 단위로 반올림하고, 0 이 아닌 성분에 같은 부호를 붙인다. dms_to_deg 의 역."""
    total = round(abs(deg) * 3_600_000_000.0)
    d, rest = divmod(total, 3_600_000_000)
    m, rest = divmod(rest, 60_000_000)
    s, u = divmod(rest, 1_000_000)
    sign = -1 if deg < 0 else 1
    return [sign * v if v else 0 for v in (d, m, s, u)]


def dms_matches(parts, deg: float, limit: int) -> bool:
    """IfcCompoundPlaneAngleMeasure 목록 parts 가 십진 도 deg 와 같은 각인가(백만분초 반올림 오차 LATLON_TOL 안). 목록이 올바르지 않으면 False.
    3개 목록(도·분·초)과 4개 목록(백만분초 0)은 같은 각이다: 파일이 이미 같은 위치를 담고 있으면 다시 쓰지 않으려는 비교다."""
    if not parts:
        return False
    try:
        return abs(dms_to_deg(parts, limit) - deg) <= LATLON_TOL
    except ValueError:
        return False


# ================================================================ 도·분·초 글 입력 (W2 쉰일곱 번째 PR, baseline.md 116절)
DMS_TEXT_MAX = 64      # 도·분·초 글 길이 상한
DMS_DECIMALS = 12      # 환산 결과의 소수 자리(도). dms_to_deg 와 같다(1e-12 도 = 약 0.1 마이크로미터)
_HEMI = {"latitude": "NS", "longitude": "EW"}
_DMS_NAME = {"latitude": "위도", "longitude": "경도"}
_DMS_TOKEN = re.compile(r"(\d+(?:\.\d+)?)[ \t]*(°|º|˚|''|′′|’’|'|′|’|\"|″|”)?", re.ASCII)   # 수 + 선택 기호(도 °º˚, 분 '′’, 초 "″” 또는 '' ′′ ’’)
_DMS_MARK_KIND = {"°": 0, "º": 0, "˚": 0, "'": 1, "′": 1, "’": 1, '"': 2, "″": 2, "”": 2, "''": 2, "′′": 2, "’’": 2}
_DMS_KIND_NAME = ("도(°)", "분(')", "초(\")")


def plain_number_text(v: str) -> bool:
    """글이 십진 도 숫자 글자인가(파이썬 float() 가 읽는 글). 그렇다면 도·분·초로 풀지 않고 기존 숫자 검증에 그대로 맡긴다(숫자 입력의 결과를 바꾸지 않으려고)."""
    try:
        float(v.strip())
    except ValueError:
        return False
    return True


def parse_dms(text: str, kind: str) -> float:
    """도·분·초 글 -> 십진 도(소수 DMS_DECIMALS 자리). kind = latitude | longitude. 잘못된 글은 무엇이 틀렸는지 적은 ValueError.
    받는 형식: [반구] [부호] 도 [분 [초]] [반구] — 반구 문자(위도 N·S, 경도 E·W, 대소문자 무관)는 앞이나 뒤에 한 번, 부호(+·-·−)는 맨 앞에 한 번이다.
    성분 사이는 공백·콜론·기호(도 °º˚, 분 '′’, 초 "″” 또는 '' ′′ ’’)로 가른다. 기호는 있어도 없어도 되지만 있으면 그 자리(도·분·초 순서)의 기호여야 한다.
    소수는 마지막 성분에만 쓴다. 분·초는 0 이상 60 미만, 전체는 위도 90·경도 180 도 이하. 반구 문자와 부호는 함께 쓸 수 없다(`-37 S` 는 모호해서 거절).
    환산은 십진 정확 계산(Decimal)으로 도 + 분/60 + 초/3600 을 소수 12자리에서 반올림하므로, 십진 도로 정확히 떨어지는 글(37°33'59.4" = 37.5665)은 그 십진 숫자를 입력한 것과 같은 실수가 된다."""
    name = _DMS_NAME[kind]
    limit = LATLON_LIMIT[kind]
    if len(text) > DMS_TEXT_MAX:
        raise ValueError(f"{name} 글이 {DMS_TEXT_MAX}자를 넘는다")

    def bad(why: str) -> ValueError:
        return ValueError(f"{name} {text!r} 를 읽을 수 없다: {why}")
    s = text.strip().replace("−", "-")
    if not s:
        raise bad("값이 없다")
    hemi = None
    if s[0].isascii() and s[0].isalpha():
        hemi, s = s[0], s[1:].strip()
    if s and s[-1].isascii() and s[-1].isalpha():
        if hemi is not None:
            raise bad("반구 문자가 앞뒤에 둘 다 있다(한 번만)")
        hemi, s = s[-1], s[:-1].strip()
    if hemi is not None and hemi.upper() not in _HEMI[kind]:
        raise bad(f"반구 문자 {hemi!r} 는 {name}에 쓸 수 없다({name}는 {' · '.join(_HEMI[kind])})")
    neg = False
    if s[:1] in ("+", "-"):
        if hemi is not None:
            raise bad("부호와 반구 문자를 함께 쓸 수 없다(남위·서경은 부호 없이 S·W, 또는 반구 문자 없이 부호 -)")
        neg, s = s[0] == "-", s[1:].lstrip()
    elif hemi is not None:
        neg = hemi.upper() in ("S", "W")
    toks, pos = [], 0
    while True:
        while pos < len(s) and s[pos] in " \t:":
            pos += 1
        if pos >= len(s):
            break
        m = _DMS_TOKEN.match(s, pos)
        if m is None:
            raise bad(f"{pos + 1}번째 글자 {s[pos]!r} 를 읽을 수 없다(숫자·공백·콜론·°'\" 기호·반구 문자만)")
        toks.append((m.group(1), None if m.group(2) is None else _DMS_MARK_KIND[m.group(2)], m.group(2)))
        pos = m.end()
    if not toks:
        raise bad("도 값이 없다")
    if len(toks) > 3:
        raise bad("성분이 도·분·초 3개를 넘는다")
    for i, (num, mk, raw) in enumerate(toks):
        if mk is not None and mk != i:
            raise bad(f"{i + 1}번째 성분은 {_DMS_KIND_NAME[i]} 자리인데 {raw} 기호가 붙었다(도 °, 분 ', 초 \" 순서)")
        if "." in num and i != len(toks) - 1:
            raise bad("소수는 마지막 성분(도·분·초 중 가장 작은 단위)에만 쓴다")
    with localcontext() as c:
        c.prec = 60
        parts = [Decimal(t[0]) for t in toks]
        for i in (1, 2):
            if i < len(parts) and parts[i] >= 60:
                raise bad(f"{'분은' if i == 1 else '초는'} 60 미만이어야 한다({toks[i][0]})")
        total = parts[0] + (parts[1] / 60 if len(parts) > 1 else 0) + (parts[2] / 3600 if len(parts) > 2 else 0)
        if total > Decimal(limit):
            raise bad(f"절댓값이 {limit:g} 도를 넘는다")
        deg = float(total.quantize(Decimal(1).scaleb(-DMS_DECIMALS), rounding=ROUND_HALF_EVEN))
    return (-deg if neg else deg) + 0.0   # -0.0 은 0.0 으로


def deg_input(kind: str):
    """pydantic BeforeValidator: 글 입력 중 십진 도 숫자 글이 아닌 것은 도·분·초로 읽어 십진 도(float)로, 그 밖의 값(숫자·숫자 글)은 그대로 둔다."""
    def conv(v):
        if isinstance(v, str) and not plain_number_text(v):
            return parse_dms(v, kind)
        return v
    return conv


DMS_OUT_DECIMALS = 10   # 도·분·초 글의 초 소수 자리. 1e-10 초 = 2.8e-14 도라 12자리 십진 도(저장 규약)를 parse_dms 가 그대로 되읽는다


def format_dms(deg: float, kind: str) -> str:
    """십진 도 -> 도·분·초 글 `37°33'59.4"N`(W2 쉰여덟 번째 PR, baseline.md 117절). kind = latitude | longitude. parse_dms 의 역이다:
    parse_dms(format_dms(x, kind), kind) == x (x 는 소수 12자리 이내의 십진 도, 위도 90·경도 180 이하).
    부호는 반구 문자로(위도 N·S, 경도 E·W; 0 도는 N·E), 초는 소수 10자리까지 십진 계산으로 반올림해 끝의 0 을 뗀다(59.4, 0, 12.3456789).
    초가 60 으로 반올림되면 분·도로 올린다(전체 초를 먼저 반올림한 뒤 나눈다). 위·경도 한계를 넘는 값은 ValueError."""
    if not isfinite(deg) or abs(deg) > LATLON_LIMIT[kind]:
        raise ValueError(f"{_DMS_NAME[kind]} {deg!r} 가 범위({LATLON_LIMIT[kind]:g} 도)를 벗어났다")
    with localcontext() as c:
        c.prec = 60
        secs = (Decimal(repr(round(abs(deg), 12))) * 3600).quantize(Decimal(1).scaleb(-DMS_OUT_DECIMALS), rounding=ROUND_HALF_EVEN)
        d, rest = divmod(secs, Decimal(3600))
        m, s = divmod(rest, Decimal(60))
    st = format(s, "f")
    if "." in st:
        st = st.rstrip("0").rstrip(".")
    hemi = _HEMI[kind][1] if deg < 0 and secs != 0 else _HEMI[kind][0]
    return f"{int(d)}°{int(m)}'{st}\"{hemi}"


def true_north(angle: float) -> tuple[float, float]:
    """진북의 내부 좌표 방향(단위 벡터): (sin θ, cos θ). IfcGeometricRepresentationContext.TrueNorth 의 값이다."""
    t = radians(angle)
    return sin(t), cos(t)

