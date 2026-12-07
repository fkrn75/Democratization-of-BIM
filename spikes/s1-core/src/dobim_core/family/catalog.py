# SPDX-License-Identifier: MPL-2.0
"""패밀리 유형 카탈로그 읽기(W2 마흔여섯 번째 PR, FAM-11). Revit 의 유형 카탈로그와 같은 모양의 CSV 텍스트를 읽는다.

형식(공개 문서와 일반 CSV 규칙만 근거로 한다):
    ,width##LENGTH##MILLIMETERS,height##LENGTH##MILLIMETERS,fire_rating##OTHER##
    D900,900,2100,EI30
    D1000,1000,2100,NONE
- 첫 행은 머리글이다. 첫 칸은 비워 두고(내용은 읽지 않는다) 다음 칸마다 `매개변수##종류##단위` 다. 이후 각 행의 첫 칸이 유형 이름, 나머지가 값이다.
- 종류: LENGTH·ANGLE·AREA·VOLUME(단위 필요: MILLIMETERS·CENTIMETERS·METERS·INCHES·FEET / DEGREES·RADIANS / SQUARE_* / CUBIC_*),
  NUMBER·INTEGER·YESNO·TEXT·OTHER(단위 없음). 모르는 종류·단위는 오류다. 길이·각도 값은 내부 단위(mm·도)로 환산한다.
- 칸이 비면 그 매개변수는 레시피 기본값을 쓴다(문자 칸도 같다).
- 매개변수 이름은 레시피 이름과 같아야 한다. 대소문자·공백·하이픈만 다른 것은 같은 이름으로 본다(공백·하이픈은 밑줄).
- 인코딩은 UTF-8(BOM 허용)과 BOM 이 있는 UTF-16 만 받는다. 그 밖은 거절하고, 명시 인자(cp949 등)로 읽을 수 있다.

내보내기(W2 마흔아홉 번째 PR)는 같은 형식을 쓴다: 프로젝트의 유형 -> 이 모듈이 다시 읽는 텍스트(export_text, 바이트 규칙은 그 앞의 주석).

순수 모듈이다(ifcopenshell·파일·시각·난수 없음, 표준 csv 모듈만). 오류는 구조화된 사전 {code, line|column, name, message} 목록으로 모은다.
"""
from __future__ import annotations

import csv
import difflib
import io
import math
import re
from dataclasses import dataclass, field
from decimal import Decimal, localcontext
from fractions import Fraction

from dobim_core import limits
from dobim_core import punits as PU
from dobim_core.family import evaluate as FE
from dobim_core.family.recipe import FamilyError, Param, Recipe

MAX_BYTES = 512 * 1024    # 카탈로그 파일(또는 텍스트) 크기 상한
MAX_ROWS = 1000           # 유형(데이터 행) 상한
MAX_COLS = 64             # 매개변수 열 상한(레시피 매개변수 상한과 같다)
NAME_MAX = 64             # 유형 이름 길이 상한(commands.Name 과 같다)
ENCODINGS = ("auto", "utf-8", "utf-16", "cp949")
MSG_MAX = 200             # 오류 문장 길이 상한(응답 크기)

# 차원 종류 -> (punits 측정 종류, {머리글 단위: punits 단위}). 환산 계수는 punits.UNITS 한 곳에서 가져온다
DIM_KINDS = {
    "LENGTH": ("length", {"MILLIMETERS": "mm", "CENTIMETERS": "cm", "METERS": "m", "INCHES": "in", "FEET": "ft"}),
    "ANGLE": ("angle", {"DEGREES": "deg", "RADIANS": "rad"}),
    "AREA": ("area", {"SQUARE_MILLIMETERS": "mm2", "SQUARE_CENTIMETERS": "cm2", "SQUARE_METERS": "m2", "SQUARE_INCHES": "in2", "SQUARE_FEET": "ft2"}),
    # 체적은 Revit 유형 카탈로그가 쓰는 LITERS·CUBIC_YARDS 도 읽는다(W2 쉰여덟 번째 PR). 두 단위는 punits(프로젝트 단위 설정)에 없어 아래 _EXTRA_FACTORS 가 환산 계수를 가진다
    "VOLUME": ("volume", {"CUBIC_MILLIMETERS": "mm3", "CUBIC_CENTIMETERS": "cm3", "CUBIC_METERS": "m3", "CUBIC_INCHES": "in3", "CUBIC_FEET": "ft3",
                          "CUBIC_YARDS": "yd3", "LITERS": "l"}),
}
# punits.UNITS 에 없는 단위의 환산 계수(내부 단위 mm³ 당). 1 yd = 914.4 mm 정확값이라 914.4³ = 764554857.984, 1 L = 1 dm³ = 1e6 mm³
_EXTRA_FACTORS = {("volume", "yd3"): 764554857.984, ("volume", "l"): 1.0e6}
PARAM_UNIT_OF = {"LENGTH": "mm", "ANGLE": "deg", "AREA": "mm2", "VOLUME": "mm3"}   # 차원 머리글 종류 -> 그 값이 들어가는 레시피 수 매개변수의 unit
PLAIN_KINDS = ("NUMBER", "INTEGER", "YESNO", "TEXT", "OTHER")
KINDS = tuple(DIM_KINDS) + PLAIN_KINDS

_NUM = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$")
_INT = re.compile(r"^[+-]?\d+$")
_YES = {"yes": True, "true": True, "1": True, "no": False, "false": False, "0": False}
NUM_CHARS_MAX = 40        # 숫자 칸 길이 상한(거대 지수 거절)


def unit_factor(kind: str, unit: str) -> float:
    """차원 머리글(종류·단위) -> 내부 단위(mm·도·mm²·mm³) 환산 계수. 계수는 punits.UNITS 한 곳(없는 단위만 _EXTRA_FACTORS)."""
    measure, table = DIM_KINDS[kind]
    u = table[unit]
    return _EXTRA_FACTORS[(measure, u)] if (measure, u) in _EXTRA_FACTORS else PU.UNITS[measure][u]


def issue(code: str, message: str, **where) -> dict:
    return {"code": code, **where, "message": limits.clip_chars(message, MSG_MAX)}


def norm(name: str) -> str:
    """매개변수 이름 비교용 정규형: 소문자, 공백·하이픈은 밑줄."""
    return name.strip().lower().replace(" ", "_").replace("-", "_")


@dataclass
class Column:
    index: int                       # 파일의 칸 번호(0 은 유형 이름 칸이라 열은 1부터)
    header: str                      # 머리글 원문
    name: str = ""                   # 머리글의 매개변수 이름
    kind: str = ""                   # 대문자 종류
    unit: str = ""                   # 대문자 단위(없으면 "")
    factor: float | None = None      # 차원 종류의 내부 단위 환산 계수(길이 mm·각도 도·면적 mm²·체적 mm³)
    error: dict | None = None        # 머리글 오류(있으면 이 열은 쓸 수 없다)

    def view(self) -> dict:
        d = {"column": self.index, "name": self.name, "kind": self.kind}
        if self.unit:
            d["unit"] = self.unit
        return d


@dataclass
class Row:
    line: int
    name: str
    cells: dict[int, str]            # 열 번호 -> 칸(앞뒤 공백을 뗀 문자열)
    error: dict | None = None


@dataclass
class Catalog:
    columns: list[Column] = field(default_factory=list)
    rows: list[Row] = field(default_factory=list)


# ================================================================ 디코딩
def decode(raw: bytes, encoding: str = "auto") -> tuple[str, str]:
    """바이트 -> (텍스트, 쓴 인코딩 이름). 읽을 수 없으면 ValueError(사용자에게 보일 이유)."""
    if len(raw) > MAX_BYTES:
        raise ValueError(f"카탈로그가 {MAX_BYTES // 1024}KB 를 넘는다")
    try:
        if encoding == "auto":
            if raw.startswith(b"\xef\xbb\xbf"):
                return raw.decode("utf-8-sig"), "utf-8-bom"
            if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
                return raw.decode("utf-16"), "utf-16"
            return raw.decode("utf-8"), "utf-8"
        if encoding == "utf-8":
            return raw.decode("utf-8-sig"), "utf-8"
        if encoding == "utf-16":
            return raw.decode("utf-16"), "utf-16"
        if encoding == "cp949":
            return raw.decode("cp949"), "cp949"
    except UnicodeDecodeError:
        raise ValueError("인코딩을 읽을 수 없다: UTF-8(BOM 허용) 또는 BOM 이 있는 UTF-16 만 자동으로 읽는다. "
                         "다른 인코딩이면 encoding 인자(utf-16·cp949)를 주세요") from None
    raise ValueError(f"지원하지 않는 인코딩이다: {encoding}")


# ================================================================ 구문 분석
def _clip(s: str, n: int = 60) -> str:
    return limits.clip_chars(s, n)


def _column(index: int, cell: str) -> Column:
    h = cell.strip()
    col = Column(index=index, header=h)
    parts = [p.strip() for p in h.split("##")]
    if len(parts) not in (2, 3) or not parts[0]:
        col.name = parts[0] if parts else ""
        col.error = issue("bad_header", f"머리글 형식이 `이름##종류##단위` 가 아니다: {_clip(h)!r}", column=index, name=col.name)
        return col
    col.name, col.kind = parts[0], parts[1].upper()
    col.unit = parts[2].upper() if len(parts) == 3 else ""
    if col.kind in DIM_KINDS:
        table = DIM_KINDS[col.kind][1]
        if not col.unit:
            col.error = issue("unit_required", f"{col.kind} 는 단위가 필요하다(예: {col.name}##{col.kind}##{next(iter(table))})", column=index, name=col.name)
        elif col.unit not in table:
            col.error = issue("unknown_unit", f"알 수 없는 {col.kind} 단위다: {_clip(col.unit, 30)}(허용: {', '.join(table)})", column=index, name=col.name)
        else:
            col.factor = unit_factor(col.kind, col.unit)
    elif col.kind in PLAIN_KINDS:
        if col.unit:
            col.error = issue("unit_not_allowed", f"{col.kind} 는 단위를 쓰지 않는다: {_clip(col.unit, 30)}", column=index, name=col.name)
    else:
        col.error = issue("unknown_kind", f"알 수 없는 종류다: {_clip(col.kind, 30)}(허용: {', '.join(KINDS)})", column=index, name=col.name)
    return col


def parse(text: str) -> Catalog:
    """CSV 텍스트 -> 카탈로그. 파일 전체가 못 쓰게 틀렸으면(CSV 구문·머리글 없음·상한 초과) ValueError."""
    if text.startswith("﻿"):
        text = text[1:]
    if "\x00" in text:
        raise ValueError("NUL 문자가 있다(BOM 없는 UTF-16 일 수 있다: encoding 인자를 주세요)")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("홑서로게이트 문자가 있다") from None
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    body: list[tuple[int, list[str]]] = []
    try:
        for cells in reader:
            if not any(c.strip() for c in cells):
                continue   # 빈 줄·쉼표만 있는 줄
            body.append((reader.line_num, cells))
            if len(body) > MAX_ROWS + 1:
                raise ValueError(f"유형이 {MAX_ROWS}개를 넘는다")
    except csv.Error as ex:
        raise ValueError(f"CSV 형식 오류({reader.line_num}줄): {limits.clip_chars(str(ex), 80)}") from None
    if not body:
        raise ValueError("카탈로그가 비었다(머리글 행이 없다)")
    hline, hcells = body[0]
    cat = Catalog()
    seen: dict[str, int] = {}
    for i, cell in enumerate(hcells[1:], 1):
        if not cell.strip():
            continue   # 비어 있는 머리글 칸(행 끝 쉼표)은 열이 아니다
        col = _column(i, cell)
        if col.error is None:
            k = norm(col.name)
            if k in seen:
                col.error = issue("duplicate_column", f"같은 매개변수가 머리글에 두 번 있다: {_clip(col.name, 40)}(열 {seen[k]} 과 {i})", column=i, name=col.name)
            else:
                seen[k] = i
        cat.columns.append(col)
    if len(cat.columns) > MAX_COLS:
        raise ValueError(f"매개변수 열이 {MAX_COLS}개를 넘는다")
    if not cat.columns:
        raise ValueError("머리글에 매개변수 열이 없다")
    width = 1 + max(c.index for c in cat.columns)
    names: dict[str, int] = {}
    for line, cells in body[1:]:
        name = cells[0].strip()
        row = Row(line=line, name=name, cells={c.index: (cells[c.index].strip() if c.index < len(cells) else "") for c in cat.columns})
        if not name:
            row.error = issue("empty_name", "유형 이름(첫 칸)이 비었다", line=line, name="")
        elif len(name) > NAME_MAX:
            row.error = issue("name_too_long", f"유형 이름이 {NAME_MAX}자를 넘는다: {_clip(name, 40)!r}", line=line, name=_clip(name, 40))
        elif any(ord(c) < 32 for c in name):
            row.error = issue("bad_name", f"유형 이름에 제어 문자(줄바꿈·탭 등)가 있다: {_clip(name, 40)!r}", line=line, name=_clip(name, 40))
        elif name in names:
            row.error = issue("duplicate_name", f"유형 이름이 앞 행({names[name]}줄)과 같다: {_clip(name, 40)!r}", line=line, name=_clip(name, 40))
        elif any(c.strip() for c in cells[width:]):
            row.error = issue("extra_cells", "머리글보다 칸이 많다", line=line, name=_clip(name, 40))
        if name and name not in names:
            names[name] = line
        cat.rows.append(row)
    return cat


# ================================================================ 값 환산
def _number(s: str) -> Decimal:
    if len(s) > NUM_CHARS_MAX or not _NUM.match(s):
        raise ValueError(f"숫자가 아니다: {_clip(s, 30)!r}")
    return Decimal(s)


def _finite(x: float, s: str) -> float:
    if not math.isfinite(x) or abs(x) > 1e15:
        raise ValueError(f"값이 범위를 넘는다: {_clip(s, 30)!r}")
    return x


def scale_dim(factor: float, s: str) -> float:
    """차원 칸의 글자를 내부 단위 값으로 환산한다(읽기 규칙 한 곳: 내보내기가 같은 식으로 왕복을 확인한다). 소수 9자리까지."""
    return round(float(_number(s) * Decimal(repr(factor))), 9)


# ---- 피트·인치 표기 읽기 (W2 쉰다섯 번째 PR): `3'-0 1/2"`·`2' 6"`·`36 1/2"`·`1/2"`·`-3'-6"`
# 길이(LENGTH) 칸에 작은따옴표(')나 큰따옴표(")가 있으면 머리글 단위와 무관하게 이 표기로 읽는다(표기가 단위를 스스로 정한다).
# 기호가 없는 칸은 지금까지처럼 머리글 단위의 십진수다(`1/2` 처럼 기호 없는 분수는 단위가 모호해 오류 그대로).
# 형식: [부호] [피트 `'`] [`-`] [인치 `"`]   인치 = 정수·소수 [분수] | 분수   분수 = 분자/분모(공백 허용), 부호는 값 전체에 걸린다.
# 환산은 유리수로 정확히 한다(1 in = 25.4 mm = 127/5 mm, 1 ft = 12 in): mm = (피트*12 + 인치) * 127/5, 그다음 십진 칸과 같은 규칙으로 소수 9자리까지 반올림한다.
# 그래서 같은 길이는 표기와 무관하게 같은 mm 값이다(`36"`·`3'-0"`·`3'`(FEET 칸)·`36`(INCHES 칸) 모두 914.4 -> 같은 유형, 값 색인과 같은 값).
_FT_NUM = r"(?:\d+(?:\.\d+)?|\.\d+)"
_FTIN = re.compile(
    r"^\s*(?P<sign>[+-])?\s*"
    r"(?:(?P<ft>" + _FT_NUM + r")\s*')?"
    r"\s*(?P<hy>-\s*)?"
    r"(?:(?:(?P<w>" + _FT_NUM + r")(?:\s+(?P<n>\d+)\s*/\s*(?P<d>\d+))?|(?P<n2>\d+)\s*/\s*(?P<d2>\d+))\s*\")?"
    r"\s*$")
_FTIN_EXAMPLE = "예: 3'-0 1/2\", 2' 6\", 36 1/2\", 1/2\""


def is_ftin(s: str) -> bool:
    """칸이 피트·인치 표기(기호 `'` 또는 `\"` 포함)로 읽히는 글자인가."""
    return "'" in s or '"' in s


def ftin_mm(s: str) -> float:
    """피트·인치 표기 -> mm(유리수로 정확히 환산한 뒤 소수 9자리 반올림). 읽을 수 없으면 ValueError(사용자에게 보일 이유)."""
    if len(s) > NUM_CHARS_MAX:
        raise ValueError(f"피트·인치 표기가 {NUM_CHARS_MAX}자를 넘는다: {_clip(s, 30)!r}")
    m = _FTIN.match(s)
    if m is None:
        why = "분모가 0 이다" if re.search(r"/\s*0+(?![\d.])", s) else "형식이 맞지 않는다"
        raise ValueError(f"피트·인치 표기를 읽을 수 없다({why}): {_clip(s, 30)!r}({_FTIN_EXAMPLE})")
    ft, w, n, d, n2, d2, hy = (m.group(k) for k in ("ft", "w", "n", "d", "n2", "d2", "hy"))
    has_in = w is not None or n2 is not None
    if ft is None and not has_in:
        raise ValueError(f"피트·인치 표기에 값이 없다: {_clip(s, 30)!r}({_FTIN_EXAMPLE})")
    if hy and not (ft is not None and has_in):
        raise ValueError(f"`-` 는 피트와 인치 사이에만 쓴다(음수는 맨 앞에): {_clip(s, 30)!r}({_FTIN_EXAMPLE})")
    inches = Fraction(0)
    if ft is not None:
        inches += Fraction(ft) * 12
    if w is not None:
        if n is not None and "." in w:
            raise ValueError(f"소수와 분수를 함께 쓸 수 없다: {_clip(s, 30)!r}({_FTIN_EXAMPLE})")
        inches += Fraction(w)
    num, den = (n, d) if n is not None else (n2, d2)
    if num is not None:
        if int(den) == 0:
            raise ValueError(f"피트·인치 표기를 읽을 수 없다(분모가 0 이다): {_clip(s, 30)!r}({_FTIN_EXAMPLE})")
        inches += Fraction(int(num), int(den))
    mm = inches * Fraction(127, 5)
    return round(float(-mm if m.group("sign") == "-" else mm), 9)


def dim_value(col: Column, s: str) -> float:
    """차원 칸 -> 내부 단위 값. 십진 계산으로 환산해 부동소수 잡음(1.1 m -> 1100.0000000000002)을 없앤다(소수 9자리까지).
    길이 칸에 `'`·`"` 가 있으면 피트·인치 표기로 읽는다(ftin_mm: 머리글 단위와 무관)."""
    assert col.factor is not None
    if col.kind == "LENGTH" and is_ftin(s):
        return _finite(ftin_mm(s), s)
    return _finite(scale_dim(col.factor, s), s)


def yesno(s: str) -> bool:
    v = _YES.get(s.lower())
    if v is None:
        raise ValueError(f"참거짓이 아니다(yes/no·true/false·1/0): {_clip(s, 30)!r}")
    return v


def plain_value(kind: str, s: str, param: Param | None):
    """차원이 아닌 종류의 값. OTHER 는 매개변수 종류가 있으면 그 종류대로, 없으면 문자 그대로."""
    if kind == "OTHER" and param is not None:
        kind = {"number": "NUMBER", "int": "INTEGER", "bool": "YESNO"}.get(param.type, "TEXT")
    if kind == "NUMBER":
        return _finite(float(_number(s)), s)
    if kind == "INTEGER":
        if len(s) > NUM_CHARS_MAX or not _INT.match(s):
            raise ValueError(f"정수가 아니다: {_clip(s, 30)!r}")
        return int(s)
    if kind == "YESNO":
        return yesno(s)
    return s


def cell_value(col: Column, s: str, param: Param | None):
    return dim_value(col, s) if col.kind in DIM_KINDS else plain_value(col.kind, s, param)


# ================================================================ 레시피와 맞춰 보기
def compat(col: Column, p: Param) -> str | None:
    """머리글 종류와 레시피 매개변수가 맞는가. 맞지 않으면 이유 문장."""
    t, u = p.type, p.unit
    if col.kind in PARAM_UNIT_OF:   # 길이 mm·각도 deg·면적 mm2·체적 mm3 수 매개변수(W2 쉰여덟 번째 PR: 면적·체적 매개변수가 생겼다)
        ok = t == "number" and u == PARAM_UNIT_OF[col.kind]
    elif col.kind == "NUMBER":
        ok = (t == "number" and u == "none") or t == "int"
    elif col.kind == "INTEGER":
        ok = t == "int" or (t == "number" and u == "none")
    elif col.kind == "YESNO":
        ok = t == "bool"
    elif col.kind == "TEXT":
        ok = t in ("text", "enum")
    else:   # OTHER: 길이·각도·면적·체적(mm·deg·mm2·mm3 수)은 단위가 필요해 이 종류로 받지 않는다
        ok = not (t == "number" and u in PARAM_UNIT_OF.values())
    if ok:
        return None
    want = {"number": f"수({u})", "int": "정수", "bool": "참거짓", "enum": "열거", "text": "문자"}[t]
    if t == "number" and u in ("mm", "deg"):
        hint = "LENGTH·ANGLE 머리글과 단위를 쓰세요"
    elif t == "number" and u in ("mm2", "mm3"):
        hint = "AREA·VOLUME 머리글과 단위를 쓰세요"
    else:
        hint = "종류를 맞추세요"
    return f"{col.name} 의 머리글 종류 {col.kind} 가 레시피 매개변수({want})와 맞지 않는다. {hint}"


@dataclass
class Bound:
    column: Column
    param: str      # 레시피 매개변수 이름
    spec: Param

    def view(self) -> dict:
        return {**self.column.view(), "param": self.param}


def bind(cat: Catalog, r: Recipe, *, ignore_unknown: bool = False) -> tuple[list[Bound], list[dict], list[dict]]:
    """열을 레시피 매개변수에 묶는다. (묶은 열, 오류, 무시한 열)을 돌려준다.
    오류: 알 수 없는 매개변수(unknown_param, 비슷한 이름 안내)·인스턴스 매개변수(wrong_kind)·종류 불일치(kind_mismatch).
    ignore_unknown 이면 알 수 없는 매개변수 열은 오류 대신 무시한 열로 돌려준다. 머리글 오류가 있는 열은 건너뛴다(그 오류는 카탈로그가 이미 갖고 있다)."""
    by_norm: dict[str, str] = {}
    for k in r.params:
        by_norm.setdefault(norm(k), k)
    bound: list[Bound] = []
    errors: list[dict] = []
    ignored: list[dict] = []
    for col in cat.columns:
        if col.error:
            continue
        pname = col.name if col.name in r.params else by_norm.get(norm(col.name))
        if pname is None:
            near = difflib.get_close_matches(norm(col.name), list(by_norm), n=3)
            why = issue("unknown_param", f"레시피에 없는 매개변수다: {_clip(col.name, 40)}" + (f"(비슷한 이름: {', '.join(near)})" if near else ""),
                        column=col.index, name=col.name)
            (ignored if ignore_unknown else errors).append(why)
            continue
        p = r.params[pname]
        if p.kind != "type":
            errors.append(issue("wrong_kind", f"{pname} 는 인스턴스 매개변수라 유형 카탈로그에 둘 수 없다(유형 매개변수만)", column=col.index, name=col.name))
            continue
        why = compat(col, p)
        if why:
            errors.append(issue("kind_mismatch", why, column=col.index, name=col.name))
            continue
        bound.append(Bound(col, pname, p))
    return bound, errors, ignored


def row_values(row: Row, bound: list[Bound]) -> tuple[dict, dict | None]:
    """한 행의 (매개변수 값, 오류). 빈 칸은 값에 넣지 않는다(레시피 기본값). 값은 내부 단위(mm·도)이고 레시피의 형식·범위·열거를 이미 통과했다."""
    if row.error:
        return {}, row.error
    out: dict = {}
    for b in bound:
        s = row.cells.get(b.column.index, "")
        if s == "":
            continue
        try:
            v = cell_value(b.column, s, b.spec)
            out[b.param] = FE.coerce_param(b.param, b.spec, v, "")
        except ValueError as ex:
            return {}, issue("bad_value", f"{b.param}: {ex}", line=row.line, name=_clip(row.name, 40), column=b.column.index)
        except FamilyError as ex:
            return {}, issue("bad_value", ex.issues[0].message, line=row.line, name=_clip(row.name, 40), column=b.column.index)
    return out, None


# ================================================================ 내보내기 (W2 마흔아홉 번째 PR)
# 프로젝트의 유형 -> 위 읽기 규칙으로 되읽히는 카탈로그 텍스트. 바이트는 입력(유형 이름·값·단위·줄바꿈 선택)의 함수다.
#  - 열: 레시피의 유형 매개변수를 이름 순(코드 포인트 순)으로. 저장할 때 키가 정렬되므로 레시피 파일의 키 순서를 따르면 열었다 다시 열 때 바이트가 달라진다
#  - 행: 유형 이름의 자연 순서(숫자 덩어리는 수로 비교: D900 < D1000), 같으면 이름 글자 순
#  - 머리글 종류: mm 수 LENGTH(고른 길이 단위)·deg 수 ANGLE(고른 각도 단위)·단위 없는 수 NUMBER·정수 INTEGER·참거짓 YESNO·문자·열거 OTHER(Revit 유형 카탈로그와 같은 종류 이름)
#  - 값: 십진 문자열, 지수 표기 없음, 끝의 0과 소수점 제거(900.0 -> 900), -0 은 0, 참거짓 yes/no, 문자는 CSV 따옴표 규칙(쉼표·따옴표·줄바꿈이 있을 때만)
#  - 모든 유형 매개변수 칸을 채운다(기본값도 쓴다): 읽으면 비어 있는 칸이 없어 레시피 기본값이 바뀌어도 같은 값이 나온다
EOLS = {"crlf": "\r\n", "lf": "\n"}
LENGTH_UNITS = tuple(DIM_KINDS["LENGTH"][1])
ANGLE_UNITS = tuple(DIM_KINDS["ANGLE"][1])
AREA_UNITS = tuple(DIM_KINDS["AREA"][1])
VOLUME_UNITS = tuple(DIM_KINDS["VOLUME"][1])
# 면적·체적 열의 기본 머리글 단위는 길이(MILLIMETERS)와 같이 내부 단위(mm²·mm³)다: 값이 내부 값 그대로라 환산 오차가 없고 정수 mm² 는 정수로 나온다
AREA_UNIT_DEFAULT = "SQUARE_MILLIMETERS"
VOLUME_UNIT_DEFAULT = "CUBIC_MILLIMETERS"
_NAT = re.compile(r"(\d+)")


def nat_key(name: str) -> tuple:
    """이름의 자연 순서 키: 숫자 덩어리는 수로(앞의 0 이 달라 수가 같으면 글자로 가른다). split 결과는 항상 글자·수가 번갈아 나와 비교가 된다."""
    parts = _NAT.split(name)
    return tuple(int(p) if i % 2 else p for i, p in enumerate(parts)), name


def _plain(d: Decimal) -> str:
    """십진수 -> 지수 없는 글자(끝의 0·소수점 제거, -0 은 0)."""
    s = format(d, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def dim_text(v: float, factor: float) -> str | None:
    """내부 값(mm·도)을 머리글 단위의 값 글자로. 읽었을 때 v 가 그대로 나오는 가장 짧은 글자를 찾는다(자릿수 0~15).
    소수 9자리를 넘는 값은 읽기가 9자리로 반올림하므로 그 값과 가장 가까운 글자를 쓴다(왕복 확인이 어긋남으로 알린다). 칸에 쓸 수 없으면 None."""
    fd = Decimal(repr(factor))
    top = max(16, 10 + math.ceil(math.log10(factor)))   # 읽기가 소수 9자리 mm 로 반올림하므로 큰 단위(m³: 1e9)는 단위 값에 9 + log10(계수) 자리가 필요하다. 길이·각도·mm²~ft² 는 계수가 작아 16 그대로(바이트 불변)
    for target in (v, round(v, 9)):
        q = None
        for nd in range(top):
            with localcontext() as c:
                c.prec = 60   # 기본 28자리면 큰 값·15자리 소수에서 quantize 가 실패한다
                if q is None:
                    q = Decimal(repr(float(target))) / fd
                s = _plain(q.quantize(Decimal(1).scaleb(-nd)))
            if len(s) <= NUM_CHARS_MAX and scale_dim(factor, s) == target:
                return s
    return None


FTIN_DENOMS = PU.DENOMS                 # 피트·인치 내보내기 분모(1~256, 2의 거듭제곱: 인치 눈금)
FTIN_DENOM_DEFAULT = 64                 # 내보내기 기본 분모(1/64 인치 = 0.397 mm)
FTIN_TOL_MM = 1e-9                      # 분수 반올림 오차가 이 값 이하면 정확하다고 본다(읽기의 소수 9자리 반올림과 같은 자리)
LENGTH_FORMATS = ("decimal", "feet_inches")


def ftin_text(v_mm: float, denom: int) -> str | None:
    """mm 값을 피트·인치 분수 표기(`3' - 0 1/2"`)로: 값을 1/denom 인치의 가까운 정수배로 반올림한다(절반은 크기가 커지는 쪽, punits.fraction_text 와 같은 규칙).
    분수는 약분하고 0 피트도 `0'` 로 쓴다. 칸(40자)에 안 들어가거나 범위(±1e15 mm)를 넘으면 None."""
    if not math.isfinite(v_mm) or abs(v_mm) > 1e15:
        return None
    s = PU.fraction_text(v_mm / 25.4, "ft-in", denom, True)
    return s if len(s) <= NUM_CHARS_MAX else None


def value_text(col_kind: str, factor: float | None, v, ftin: int | None = None) -> str | None:
    """한 칸의 글자(csv 따옴표 전). 쓸 수 없으면 None. ftin(분모)을 주면 길이 칸을 피트·인치 분수 표기로 쓴다(그 밖의 종류는 그대로)."""
    if col_kind == "LENGTH" and ftin is not None:
        return ftin_text(float(v), ftin)
    if col_kind in DIM_KINDS:
        return dim_text(float(v), factor)
    if col_kind == "NUMBER":
        s = _plain(Decimal(repr(float(v))))
        return s if len(s) <= NUM_CHARS_MAX else None
    if col_kind == "INTEGER":
        return str(int(v))
    if col_kind == "YESNO":
        return "yes" if v else "no"
    return str(v)


def header_of(name: str, p: Param, length_unit: str, angle_unit: str, area_unit: str = AREA_UNIT_DEFAULT,
              volume_unit: str = VOLUME_UNIT_DEFAULT) -> tuple[str, str, str]:
    """레시피 유형 매개변수 -> (머리글 칸 글자, 종류, 단위). 면적(mm2)·체적(mm3) 수는 AREA·VOLUME 머리글(W2 쉰여덟 번째 PR)."""
    if p.type == "number" and p.unit == "mm":
        kind, unit = "LENGTH", length_unit
    elif p.type == "number" and p.unit == "deg":
        kind, unit = "ANGLE", angle_unit
    elif p.type == "number" and p.unit == "mm2":
        kind, unit = "AREA", area_unit
    elif p.type == "number" and p.unit == "mm3":
        kind, unit = "VOLUME", volume_unit
    elif p.type == "number":
        kind, unit = "NUMBER", ""
    elif p.type == "int":
        kind, unit = "INTEGER", ""
    elif p.type == "bool":
        kind, unit = "YESNO", ""
    else:
        kind, unit = "OTHER", ""
    return f"{name}##{kind}##{unit}", kind, unit


def name_problem(name: str) -> str | None:
    """읽기가 이름 그대로 돌려줄 수 없는 이름이면 이유(앞뒤 공백·길이·제어 문자). 쓸 수 있으면 None."""
    if not name or name != name.strip():
        return "이름이 비었거나 앞뒤에 공백이 있다(읽기가 공백을 뗀다)"
    if len(name) > NAME_MAX:
        return f"이름이 {NAME_MAX}자를 넘는다"
    if any(ord(c) < 32 for c in name):
        return "이름에 제어 문자(줄바꿈·탭 등)가 있다"
    return None


def export_text(r: Recipe, rows: list[tuple], *, length_unit: str = "MILLIMETERS", angle_unit: str = "DEGREES",
                newline: str = "crlf", length_format: str = "decimal", denominator: int = FTIN_DENOM_DEFAULT,
                params: dict[str, Param] | None = None, stats: dict | None = None, area_unit: str = AREA_UNIT_DEFAULT,
                volume_unit: str = VOLUME_UNIT_DEFAULT) -> tuple[str, list[dict], list[dict], list[str]]:
    """유형 (이름, 타입 값) 목록 -> (카탈로그 텍스트, 열 요약, 쓰지 못한 유형, 왕복에서 값이 달라지는 유형 이름).
    타입 값은 레시피로 완전하게 채워(resolve_values) 쓴다. 이름이 쓸 수 없거나 칸을 쓸 수 없는 유형은 건너뛰고 이유를 알린다.
    마지막에 만든 텍스트를 위 읽기 규칙으로 실제로 다시 읽어 값이 같은지 본다(문자의 앞뒤 공백·빈 문자·9자리 넘는 소수 등).

    면적(mm2)·체적(mm3) 수 매개변수는 AREA(area_unit)·VOLUME(volume_unit) 열로 쓴다(W2 쉰여덟 번째 PR). 값 글자·반올림·손실 확인은 길이 칸과 같은 규칙(dim_text:
    읽었을 때 처음 값이 나오는 가장 짧은 십진 글자, 소수 9자리를 넘는 값은 lossy)이다. 그런 매개변수가 없는 레시피의 파일은 이전과 같은 바이트다.
    length_format=feet_inches 면 길이 칸을 피트·인치 분수 표기(분모 상한 denominator)로 쓴다(W2 쉰다섯 번째 PR, 근사는 ftin_text). 이때 `stats` 사전에
    `inexact`(분수로 반올림되어 값이 달라진 길이 칸 수)·`max_error_mm`(그 최대 차이)를 채운다. 기본(decimal)의 바이트는 이전과 같다.
    여러 version(W2 쉰다섯 번째 PR): 행이 (이름, 타입 값, 그 유형의 레시피) 셋이면 그 레시피로 값을 풀고, params(열 정의 합집합)에 없는 매개변수의 칸은 비운다
    (읽으면 레시피 기본값). 왕복 확인은 r(가장 높은 version)로 읽어 비교한다. 행이 둘뿐이고 params 가 없으면 이전과 같다."""
    eol = EOLS[newline]
    pm = r.params if params is None else params
    ftin = denominator if length_format == "feet_inches" else None
    names = sorted(k for k, p in pm.items() if p.kind == "type")
    heads = [header_of(k, pm[k], length_unit, angle_unit, area_unit, volume_unit) for k in names]
    factors = [unit_factor(h[1], h[2]) if h[1] in DIM_KINDS else None for h in heads]
    skipped: list[dict] = []
    out_rows: list[tuple[str, list[str], dict | None]] = []
    inexact, max_err = 0, 0.0
    for item in sorted(rows, key=lambda x: nat_key(x[0])):
        name, tv = item[0], item[1]
        src = item[2] if len(item) > 2 else r
        why = name_problem(name)
        if why:
            skipped.append({"name": limits.clip_chars(name, 40), "code": "name_unwritable", "reason": why})
            continue
        try:
            full, _ = FE.resolve_values(src, tv, None)
        except FamilyError as ex:
            skipped.append({"name": limits.clip_chars(name, 40), "code": "invalid_values", "reason": limits.clip_chars(ex.issues[0].message, 140)})
            continue
        cells, bad, row_inexact, row_err = [], None, 0, 0.0
        for k, h, f in zip(names, heads, factors):
            if k not in full:   # 이 유형의 레시피에 없는 유형 매개변수(다른 version): 빈 칸 = 읽을 때 기본값
                cells.append("")
                continue
            s = value_text(h[1], f, full[k], ftin)
            if s is None:
                bad = k
                break
            if ftin is not None and h[1] == "LENGTH":   # 분수로 반올림된 만큼의 차이(읽기가 돌려줄 값과 처음 값의 차이)
                e = abs(ftin_mm(s) - float(full[k]))
                if e > FTIN_TOL_MM:
                    row_inexact += 1
                    row_err = max(row_err, e)
            cells.append(s)
        if bad is not None:
            skipped.append({"name": limits.clip_chars(name, 40), "code": "value_unwritable", "reason": f"{bad} 의 값을 칸에 쓸 수 없다({NUM_CHARS_MAX}자 넘음·범위 밖)"})
            continue
        inexact += row_inexact
        max_err = max(max_err, row_err)
        out_rows.append((name, cells, _expected(r, full) if params is not None else full))
    if stats is not None:
        stats.update(inexact=inexact, max_error_mm=max_err)
    buf = io.StringIO(newline="")
    w = csv.writer(buf, lineterminator=eol)
    w.writerow([""] + [h[0] for h in heads])
    for name, cells, _ in out_rows:
        w.writerow([name] + cells)
    text = buf.getvalue()
    columns = [{"name": k, "kind": h[1], **({"unit": h[2]} if h[2] else {})} for k, h in zip(names, heads)]
    return text, columns, skipped, roundtrip_diff(text, r, out_rows)


def _expected(r: Recipe, full: dict) -> dict | None:
    """여러 version 내보내기에서 다시 읽었을 때 기대하는 값: 그 유형의 값 중 r(가장 높은 version)에도 있는 유형 매개변수만 r 로 풀어 채운 값.
    r 의 범위·열거를 통과하지 못하면 None(읽으면 받아들여지지 않는다: 왕복에서 달라지는 유형으로 알린다)."""
    keep = {k: v for k, v in full.items() if k in r.params and r.params[k].kind == "type"}
    try:
        return FE.resolve_values(r, keep, None)[0]
    except FamilyError:
        return None


def roundtrip_diff(text: str, r: Recipe, rows: list[tuple[str, list[str], dict | None]]) -> list[str]:
    """만든 텍스트를 읽기 규칙(parse·bind·row_values)으로 다시 읽어, 값이 처음과 다른 유형의 이름을 돌려준다."""
    cat = parse(text)
    bound, _, _ = bind(cat, r)
    by = {row.name: row for row in cat.rows}
    bad: list[str] = []
    for name, _, full in rows:
        row = by.get(name)
        if row is None or full is None:
            bad.append(name)
            continue
        vals, err = row_values(row, bound)
        try:
            again = FE.resolve_values(r, vals, None)[0] if err is None else None
        except FamilyError:
            again = None
        if again is None or FE.canon(again) != FE.canon(full):
            bad.append(name)
    return bad


def plain_row_values(row: Row, cat: Catalog) -> tuple[dict, dict | None]:
    """레시피 없이(머리글 종류대로) 읽은 한 행의 (값, 오류). 머리글 오류가 있는 열은 건너뛴다."""
    if row.error:
        return {}, row.error
    out: dict = {}
    for col in cat.columns:
        s = row.cells.get(col.index, "")
        if col.error or s == "":
            continue
        try:
            out[col.name] = cell_value(col, s, None)
        except ValueError as ex:
            return {}, issue("bad_value", f"{col.name}: {ex}", line=row.line, name=_clip(row.name, 40), column=col.index)
    return out, None
