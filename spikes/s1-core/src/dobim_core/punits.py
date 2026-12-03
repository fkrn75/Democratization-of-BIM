# SPDX-License-Identifier: MPL-2.0
"""프로젝트 단위·정밀도 설정 (W2 마흔한 번째 PR, DATA-07).

Revit 의 프로젝트 단위(Project Units)는 측정 종류(길이·면적·체적·각도 ...)마다 표시 단위·반올림(정밀도)·단위 기호 표시를 정한다.
내부 값(mm·도)과 계산은 바뀌지 않고 표시(치수 문자·태그 문자·일람표 값)만 바뀐다. 이 모듈은 저장 규약·값 검사·문자 만들기(순수 계산)를 맡는다.
명령은 commands_units.py. ifcopenshell·파일·시각·난수를 쓰지 않는다.

저장(비 IFC 의도 요소 `punits`, family_id project.units, 정의는 DoBIM_Defs 로 IFC 를 왕복한다. IfcUnitAssignment 는 건드리지 않는다):
    params = {"name": "units", "length"?: 설정, "area"?: 설정, "volume"?: 설정, "angle"?: 설정}
    설정 = {"unit": 단위, "symbol": 기호 표시(참거짓), ["decimals": 소수 자릿수(0~8)]}
    **기본 설정과 다른 측정 종류만 키가 있다**(정규형). 모든 종류가 기본이면 행이 없다: 단위를 설정하지 않은 프로젝트의 저장 바이트는 그대로다.
    decimals 가 없으면 단위마다 정한 기본 자릿수(AUTO)를 쓴다. 행 id 는 프로젝트마다 같은 고정 id(ID)라서 프로젝트당 하나뿐이다.

기본 설정(= 이전 출력과 같은 모양): 길이 mm 기호 없음·자동(정수, 아니면 소수 첫째 자리), 면적 m²·기호 없음·2자리, 체적 m³·기호 없음·3자리, 각도 도·기호 °·자동(소수 둘째 자리까지, 끝 0 생략).
경로마다 이전 표기가 조금씩 다르다(방 면적 문자는 ㎡ 가 붙고 기초 태그의 면적은 숫자만이다). 설정을 하지 않은 종류는 모든 경로가 이전 표기를 그대로 쓰고(`text` 의 legacy),
설정한 종류만 모든 경로가 이 모듈의 한 가지 형식을 쓴다.

분수 인치 길이(W2 마흔네 번째 PR, DATA-07 후속): 길이에 두 단위를 더한다.
    ft-in    피트-인치(`6' - 4 1/2"`)   in-frac  분수 인치(`76 1/2"`, 인치가 12 를 넘어도 피트로 나누지 않는다)
    반올림은 소수 자릿수(decimals) 대신 분수 분모 denom(1·2·4·...·256, 기본 16 = 1/16")이다: 값을 1/denom 인치의 가까운 정수배로 맞춘다(절반은 크기가 커지는 쪽).
    표기 규칙(근거 baseline.md 103절): 분수는 약분한다(8/16 -> 1/2). 인치 0 은 `0"` 로 쓴다. 0 피트도 `0'` 로 쓴다(Revit 기본과 같다). 인치가 1 미만이면 정수부를 쓰지 않는다(`1/2"`).
    반올림해서 12" 가 되면 1' 로 올린다(5' - 11 63/64" 가 1/32" 로 반올림되면 6' - 0"). 음수는 맨 앞 `-` 하나(반올림해서 0 이 되면 붙이지 않는다).
    symbol 이 참이면 `'`·`"` 를 쓰고 거짓이면 기호 없이 숫자만(`6 - 4 1/2`, `76 1/2`). 면적·체적은 그대로(ft²·ft³ 소수)이고 분수 표기는 길이 문자에만 쓴다.
    일람표 숫자 열은 문자를 합칠 수 없어 ft-in 은 피트(소수), in-frac 은 인치(소수)로 보인다(numeric_params).
치수 하나의 형식 덮어쓰기(fmt): 치수 행의 선택 키. 설정 하나(단위·기호·자릿수 또는 분모)이고 그 치수의 측정 종류(각도 치수는 각도, 나머지는 길이)에 쓴다. 우선순위: 치수 덮어쓰기 > 프로젝트 단위 > 이전 기본.
"""
from __future__ import annotations

import hashlib
from math import floor, gcd, isfinite, pi

MEASURES = ("length", "area", "volume", "angle")
FRACTIONAL = ("ft-in", "in-frac")                   # 분수 인치 길이 단위(값은 인치로 바꿔 분수로 쓴다)
DENOMS = (1, 2, 4, 8, 16, 32, 64, 128, 256)         # 반올림 분모(1 = 정수 인치)
DENOM_DEFAULT = 16                                  # denom 을 주지 않았을 때(1/16")
# 단위 -> 1 단위가 내부 값(길이 mm·면적 mm²·체적 mm³·각도 도)의 몇 배인가. 인치·피트는 정의값 그대로다(25.4 mm, 304.8 mm). 분수 단위의 1 단위는 1 인치다
UNITS = {
    "length": {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4, "ft": 304.8, "ft-in": 25.4, "in-frac": 25.4},
    "area": {"mm2": 1.0, "cm2": 100.0, "m2": 1.0e6, "in2": 645.16, "ft2": 92903.04},
    "volume": {"mm3": 1.0, "cm3": 1000.0, "m3": 1.0e9, "in3": 16387.064, "ft3": 28316846.592},
    "angle": {"deg": 1.0, "rad": 180.0 / pi},
}
SYMBOL = {"mm": "mm", "cm": "cm", "m": "m", "in": "in", "ft": "ft", "ft-in": "ft-in", "in-frac": "in",   # 분수 단위의 기호는 fraction_text 가 `'`·`"` 로 직접 쓴다(여기는 이름용)
          "mm2": "mm²", "cm2": "cm²", "m2": "m²", "in2": "in²", "ft2": "ft²",
          "mm3": "mm³", "cm3": "cm³", "m3": "m³", "in3": "in³", "ft3": "ft³", "deg": "°", "rad": "rad"}
DEFAULT = {"length": {"unit": "mm", "symbol": False}, "area": {"unit": "m2", "symbol": False},
           "volume": {"unit": "m3", "symbol": False}, "angle": {"unit": "deg", "symbol": True}}
# decimals 를 주지 않았을 때의 자릿수. None = 자동(이전 표기와 같다: 길이 mm 는 정수·아니면 소수 첫째 자리, 각도 도는 소수 둘째 자리까지 끝 0 생략)
AUTO = {"length": {"mm": None, "cm": 1, "m": 3, "in": 3, "ft": 4, "ft-in": None, "in-frac": None},   # 분수 단위는 소수 자릿수가 없고 분모(denom)로 반올림한다
        "area": {"mm2": 0, "cm2": 1, "m2": 2, "in2": 1, "ft2": 2},
        "volume": {"mm3": 0, "cm3": 0, "m3": 3, "in3": 1, "ft3": 3},
        "angle": {"deg": None, "rad": 4}}
DECIMALS_MAX = 8
NAME = "units"                  # 행 params 의 name(모든 정의 종류가 name 을 가진다)
FIELD_MEASURE = {"len": "length", "area": "area", "vol": "volume"}   # schedules.FIELD_UNIT 의 단위 종류 -> 측정 종류


def _det_id(*parts) -> str:
    """commands._det_id 와 같은 규칙(22자 id). 이 모듈이 commands 를 import 하지 않게 한 벌 둔다(시험이 같음을 확인한다)."""
    alpha = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$"
    n = int.from_bytes(hashlib.sha256("\x1f".join(parts).encode("utf-8")).digest()[:16], "big")
    out = []
    for _ in range(22):
        out.append(alpha[n & 63])
        n >>= 6
    return "".join(reversed(out))


ID = _det_id("punits", "project")   # 프로젝트 단위 행의 고정 id(프로젝트당 하나)


# ================================================================ 값 검사 (kinds 가 부른다)
def fields_error(measure: str, s, label: str) -> str | None:
    """설정 하나의 값 검사(키·단위·기호·자릿수·분모). 분수 단위(ft-in·in-frac)는 denom 만, 그 밖 단위는 decimals 만 가질 수 있다."""
    if not isinstance(s, dict) or not {"unit", "symbol"} <= set(s) or not set(s) <= {"unit", "symbol", "decimals", "denom"}:
        return f"{label} 의 키가 다르다"
    if type(s["unit"]) is not str or s["unit"] not in UNITS[measure]:
        return f"{label}.unit 값이 올바르지 않다"
    if type(s["symbol"]) is not bool:
        return f"{label}.symbol 값이 올바르지 않다"
    frac = s["unit"] in FRACTIONAL
    if "decimals" in s and (frac or not (type(s["decimals"]) is int and 0 <= s["decimals"] <= DECIMALS_MAX)):
        return f"{label}.decimals 값이 올바르지 않다"
    if "denom" in s and not (frac and type(s["denom"]) is int and s["denom"] in DENOMS):
        return f"{label}.denom 값이 올바르지 않다"
    return None


def spec_error(measure: str, s) -> str | None:
    """설정 하나(정규형)의 문제(없으면 None). 기본 설정과 같으면 정규형이 아니라 거절한다."""
    why = fields_error(measure, s, f"punits.{measure}")
    if why is None and s == DEFAULT[measure]:
        return f"punits.{measure} 가 기본 설정과 같다(기본 설정은 저장하지 않는다)"
    return why


def override_error(measure: str, s) -> str | None:
    """치수 하나의 형식 덮어쓰기 설정의 문제(없으면 None). 기본 설정과 같아도 된다(프로젝트 단위가 기본이 아니면 그것과 다른 뜻이다)."""
    return fields_error(measure, s, f"fmt.{measure}")


def with_override(params, measure: str, ov):
    """프로젝트 단위 params 에 치수 덮어쓰기 ov(없으면 None)를 얹은 params(`text` 가 읽는 모양). 덮어쓰기가 없으면 params 그대로다(그 치수 문자에만 영향)."""
    return params if ov is None else {**(params or {}), measure: ov}


def numeric_params(params):
    """일람표 숫자 열용 프로젝트 단위: 분수 길이 단위는 소수 단위로 바꾼다(ft-in -> ft, in-frac -> in. 기호 표시는 그대로, 자릿수는 그 단위의 기본). 분수 단위가 아니면 params 그대로."""
    s = None if params is None else params.get("length")
    if s is None or s["unit"] not in FRACTIONAL:
        return params
    return {**params, "length": {"unit": "ft" if s["unit"] == "ft-in" else "in", "symbol": s["symbol"]}}


def params_error(p) -> str | None:
    """punits 행 params 의 문제(없으면 None)."""
    if not isinstance(p, dict) or p.get("name") != NAME or not set(p) <= {"name", *MEASURES}:
        return "punits 의 파라미터 이름이 다르다"
    if not any(m in p for m in MEASURES):
        return "punits 는 기본과 다른 측정 종류가 하나 이상 있어야 한다(모두 기본이면 행이 없다)"
    for m in MEASURES:
        if m in p and (why := spec_error(m, p[m])) is not None:
            return why
    return None


def params_of(settings: dict) -> dict | None:
    """측정 종류별 설정 {종류: 설정} -> 저장 params(정규형). 기본과 같은 종류는 뺀다. 모두 기본이면 None(행이 없다)."""
    out = {m: dict(s) for m, s in settings.items() if s != DEFAULT[m]}
    return {"name": NAME, **{m: out[m] for m in MEASURES if m in out}} if out else None


def effective(params, measure: str) -> dict:
    """측정 종류의 지금 설정(행이 없거나 그 종류가 기본이면 기본 설정)."""
    if params is not None and measure in params:
        return params[measure]
    return DEFAULT[measure]


# ================================================================ 문자 만들기
def decimals_of(measure: str, s: dict):
    """설정의 소수 자릿수(주지 않았으면 단위의 기본 자릿수, None = 자동)."""
    return s["decimals"] if "decimals" in s else AUTO[measure][s["unit"]]


def _fixed(x: float, d: int) -> str:
    t = f"{x:.{d}f}"
    return t[1:] if t.startswith("-") and not any(c in "123456789" for c in t) else t   # -0.00 -> 0.00


def denom_of(s: dict) -> int:
    """분수 단위 설정의 반올림 분모(주지 않았으면 기본 DENOM_DEFAULT)."""
    return s["denom"] if "denom" in s else DENOM_DEFAULT


def fraction_text(inches: float, unit: str, denom: int, symbol: bool) -> str:
    """인치 값의 분수 문자(순수 계산, 규칙은 모듈 설명). unit = ft-in(`6' - 4 1/2"`) 또는 in-frac(`76 1/2"`). 유한하지 않으면 `-`.
    값을 1/denom 인치의 가까운 정수배로 반올림한 다음(절반은 크기가 커지는 쪽, 부동소수 오차로 정확히 반인 값이 내려가지 않게 1e-9 칸을 더한다) 피트·인치·분수로 나눈다."""
    if not isfinite(inches):
        return "-"
    n = floor(abs(inches) * denom + 0.5 + 1e-9)       # 1/denom 인치 칸 수
    sign = "-" if inches < 0 and n > 0 else ""        # 반올림해서 0 이 되면 부호를 붙이지 않는다
    feet, rest = divmod(n, 12 * denom) if unit == "ft-in" else (0, n)
    whole, num = divmod(rest, denom)                  # 12" 올림은 divmod 가 피트로 넘긴다
    if num:
        g = gcd(num, denom)
        part = f"{num // g}/{denom // g}"
        inch = f"{whole} {part}" if whole else part
    else:
        inch = str(whole)
    if unit == "ft-in":
        return f"{sign}{feet}' - {inch}\"" if symbol else f"{sign}{feet} - {inch}"
    return f"{sign}{inch}\"" if symbol else f"{sign}{inch}"


def shown(measure: str, s: dict, x) -> str:
    """이미 그 설정의 단위로 바꾼 값 x 의 문자: 자릿수에 맞춰 반올림하고 기호를 붙인다(길이·면적·체적은 숫자 뒤 공백 + 기호, 각도 °는 붙여 쓴다). 분수 단위는 값이 인치다."""
    if not isfinite(x):
        return "-"
    if s["unit"] in FRACTIONAL:
        return fraction_text(x, s["unit"], denom_of(s), s["symbol"])
    d = decimals_of(measure, s)
    if d is not None:
        num = _fixed(x, d)
    elif measure == "length":   # 길이 mm 자동: 0.05 미만 차이는 정수, 아니면 소수 첫째 자리(이전 annot.fmt_num 과 같다)
        r = round(x)
        num = str(int(r)) if abs(x - r) < 0.05 else f"{x:.1f}"
    else:                       # 각도 도 자동: 소수 둘째 자리까지 끝 0 생략(이전 fmt_deg 와 같다)
        num = f"{x:.2f}".rstrip("0").rstrip(".")
    if not s["symbol"]:
        return num
    sym = SYMBOL[s["unit"]]
    return num + sym if s["unit"] == "deg" else f"{num} {sym}"


def format_value(measure: str, s: dict, v) -> str:
    """내부 값 v(mm·mm²·mm³·도)의 문자."""
    return shown(measure, s, v / UNITS[measure][s["unit"]])


def of(g):
    """그래프 질의 안에서 읽는 프로젝트 단위 params(행이 없으면 None). 행 입력을 읽으므로 설정이 바뀌면 이 값을 읽은 질의가 다시 계산된다."""
    r = g.input(("el", ID))
    return None if r is None else r["params"]


def text(measure: str, params, v, legacy) -> str:
    """내부 값 v 의 표시 문자. 이 종류를 설정하지 않았으면 이전 표기 legacy(v) 를 그대로 쓴다(단위를 설정하지 않은 프로젝트의 출력은 같다)."""
    s = None if params is None else params.get(measure)
    return legacy(v) if s is None else format_value(measure, s, v)
