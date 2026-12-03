# SPDX-License-Identifier: MPL-2.0
"""프로젝트 단위·정밀도 설정 커맨드 (W2 마흔한 번째 PR, DATA-07). 저장 규약·문자 만들기는 punits.py, 설계는 baseline.md 100절.
(W2 마흔네 번째 PR: 길이에 피트-인치 ft-in·분수 인치 in-frac 와 반올림 분모 denom 을 더했다. baseline.md 103절)

- units.get   측정 종류(길이·면적·체적·각도)마다 지금 표시 단위·자릿수·기호와 보기 문자. 단위를 설정하지 않았으면 기본 설정이다.
- units.set   한 측정 종류의 표시 단위·소수 자릿수·기호를 바꾸거나(reset 이면 기본으로) 되돌린다. 내부 값(mm·도)과 계산은 바뀌지 않는다.
설정은 비 IFC 의도 요소(punits, 프로젝트당 하나)로 저장하고 기본 설정이면 행이 없다. 이 설정을 읽는 표시 경로(치수 문자·태그 문자·일람표 값)는 그래프 입력으로
행을 읽어 설정이 바뀌면 다시 계산된다. 이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import AfterValidator, Field, model_validator

from dobim_core import punits as PU
from dobim_core.commands import A, command, row
from dobim_core.errors import DobimError

Measure = Literal["length", "area", "volume", "angle"]
UnitName = Literal["mm", "cm", "m", "in", "ft", "ft-in", "in-frac", "mm2", "cm2", "m2", "in2", "ft2", "mm3", "cm3", "m3", "in3", "ft3", "deg", "rad"]


def _denom_ok(v: int) -> int:
    if v not in PU.DENOMS:
        raise ValueError(f"분모는 {', '.join(map(str, PU.DENOMS))} 중 하나")
    return v


# 정수만(참거짓은 거절) + 허용 분모. 스키마에는 enum 으로 싣는다
Denom = Annotated[int, Field(strict=True, json_schema_extra={"enum": list(PU.DENOMS)}), AfterValidator(_denom_ok)]
SAMPLE = {"length": 1234.5, "area": 12345678.9, "volume": 1234567890.0, "angle": 37.5}   # 보기 문자에 쓰는 내부 값(mm·mm²·mm³·도)


def _current(ctx) -> dict | None:
    r = ctx.st.el.get(PU.ID)
    return None if r is None else r["params"]


def view_of(s: dict, m: str) -> dict:
    """설정 하나(프로젝트 단위의 한 종류 또는 치수 덮어쓰기)의 보기. 분수 단위(ft-in·in-frac)는 decimals 가 없고 denom(반올림 분모)이 있다."""
    frac = s["unit"] in PU.FRACTIONAL
    d = None if frac else PU.decimals_of(m, s)
    out = {"measure": m, "unit": s["unit"], "symbol": s["symbol"], "decimals": d, "auto": not frac and "decimals" not in s and d is None,
           "default": s == PU.DEFAULT[m], "sample": PU.format_value(m, s, SAMPLE[m]), "units": list(PU.UNITS[m])}
    if frac:
        out["denom"] = PU.denom_of(s)
    return out


def _view(params, m: str) -> dict:
    return view_of(PU.effective(params, m), m)


def apply_changes(m: str, s: dict, unit, decimals, denom, auto_decimals, symbol) -> dict:
    """설정 s(사본을 고친다)에 단위·자릿수·분모·기호 변경을 적용한 설정. units.set 과 치수 형식 덮어쓰기가 같은 규칙을 쓴다.
    분수 단위(ft-in·in-frac)로 바뀌면 소수 자릿수를 버리고(기호를 주지 않았으면 `'`·`"` 를 켠다), 소수 단위로 바뀌면 분모를 버린다. 맞지 않는 키를 함께 주면 거절한다."""
    s = dict(s)
    was_frac = s["unit"] in PU.FRACTIONAL
    if unit is not None:
        if unit not in PU.UNITS[m]:
            raise DobimError("CONSTRAINT", f"{m} 에 없는 단위다: {unit}", path="/unit", hint=f"{m} 단위: {', '.join(PU.UNITS[m])}", details={"measure": m, "units": list(PU.UNITS[m])})
        s["unit"] = unit
        if unit in PU.FRACTIONAL:
            s.pop("decimals", None)
            if symbol is None and not was_frac:
                s["symbol"] = True
        else:
            s.pop("denom", None)
    frac = s["unit"] in PU.FRACTIONAL
    if decimals is not None:
        if frac:
            raise DobimError("CONSTRAINT", "분수 단위(ft-in·in-frac)는 소수 자릿수가 없다: 반올림은 denom(분모)으로 정한다", path="/decimals", hint="denom: 1·2·4·8·16·32·64·128·256")
        s["decimals"] = decimals
    if denom is not None:
        if not frac:
            raise DobimError("CONSTRAINT", "denom(분수 분모)은 분수 단위(ft-in·in-frac)에만 쓴다", path="/denom", hint="소수 단위는 decimals 로 자릿수를 정한다")
        s["denom"] = denom
    if auto_decimals:
        s.pop("decimals", None)
        s.pop("denom", None)
    if symbol is not None:
        s["symbol"] = symbol
    return s


class UnitsGet(A):
    pass


@command("units.get", kind="query", risk="read", group="project.units",
         summary="프로젝트 단위 설정: 측정 종류(길이·면적·체적·각도)마다 표시 단위·소수 자릿수·단위 기호 표시와 보기 문자. 설정하지 않았으면 기본(길이 mm·면적 m²·체적 m³·각도 도)",
         args=UnitsGet, idempotent=True, since="0.41", examples=[{}])
def units_get(ctx, a: UnitsGet):
    params = _current(ctx)
    items = [_view(params, m) for m in PU.MEASURES]
    return {"items": items, "default": params is None, "id": PU.ID if params is not None else None}


class UnitsSet(A):
    forbid_null = True
    measure: Measure | None = Field(None, description="설정할 측정 종류: length(길이, 내부 mm)·area(면적, mm²)·volume(체적, mm³)·angle(각도, 도). reset 일 때만 생략할 수 있다(전부 기본으로)")
    unit: UnitName | None = Field(None, description="표시 단위. length: mm·cm·m·in·ft·ft-in(피트-인치 `6' - 4 1/2\"`)·in-frac(분수 인치 `76 1/2\"`), area: mm2·cm2·m2·in2·ft2, volume: mm3·cm3·m3·in3·ft3, angle: deg·rad. 면적·체적은 분수 표기 없이 ft2·ft3 소수")
    decimals: Annotated[int, Field(ge=0, le=PU.DECIMALS_MAX)] | None = Field(None, description=f"소수 자릿수(0~{PU.DECIMALS_MAX}) 고정. 값은 이 자릿수로 반올림해 보인다(내부 값은 그대로). 분수 단위(ft-in·in-frac)에는 쓸 수 없다")
    denom: Denom | None = Field(None, description="분수 단위(ft-in·in-frac)의 반올림 분모(1/denom 인치의 가까운 정수배로 맞춘다. 1 = 정수 인치, 기본 16). 소수 단위에는 쓸 수 없다")
    auto_decimals: bool = Field(False, description="참이면 자릿수·분모를 단위의 기본(자동)으로 되돌린다(길이 mm: 정수 또는 소수 첫째 자리, 각도 도: 소수 둘째 자리까지 끝 0 생략, 분수 단위: 1/16, 그 밖 단위는 기본 자릿수)")
    symbol: bool | None = Field(None, description="단위 기호를 숫자 뒤에 붙일지(예: 3.00 m, 분수 단위는 `'`·`\"`). 기본은 각도만 참(°). 분수 단위로 처음 바꿀 때 생략하면 켠다")
    reset: bool = Field(False, description="참이면 이 측정 종류(measure 를 생략하면 모든 종류)를 기본 설정으로 되돌린다. 다른 필드와 함께 줄 수 없다")

    @model_validator(mode="after")
    def _check(self):
        change = any(v is not None for v in (self.unit, self.decimals, self.denom, self.symbol)) or self.auto_decimals
        if self.reset:
            if change:
                raise ValueError("reset 은 unit·decimals·denom·auto_decimals·symbol 과 함께 줄 수 없다")
            return self
        if self.measure is None:
            raise ValueError("measure 가 필요하다(모두 되돌리려면 reset: true)")
        if not change:
            raise ValueError("바꿀 필드가 하나도 없다(unit·decimals·denom·auto_decimals·symbol 중 하나)")
        if (self.decimals is not None or self.denom is not None) and self.auto_decimals:
            raise ValueError("decimals·denom 과 auto_decimals 를 함께 줄 수 없다")
        if self.decimals is not None and self.denom is not None:
            raise ValueError("decimals 와 denom 을 함께 줄 수 없다(소수 단위는 decimals, 분수 단위는 denom)")
        return self


@command("units.set", kind="mutation", risk="write", group="project.units",
         summary="한 측정 종류의 표시 단위·소수 자릿수·단위 기호를 바꾼다(reset 이면 기본으로). 치수 문자·태그 문자·일람표 값이 이 설정을 따른다. 내부 값(mm·도)과 계산은 바뀌지 않는다",
         args=UnitsSet, since="0.41",
         examples=[{"measure": "length", "unit": "m", "decimals": 2, "symbol": True}, {"measure": "angle", "unit": "rad", "decimals": 3},
                   {"measure": "length", "unit": "ft-in", "denom": 8}, {"reset": True}])
def units_set(ctx, a: UnitsSet):
    old = _current(ctx)
    settings = {m: dict(PU.effective(old, m)) for m in PU.MEASURES}
    targets = list(PU.MEASURES) if a.reset and a.measure is None else [a.measure]
    for m in targets:
        if a.reset:
            settings[m] = dict(PU.DEFAULT[m])
            continue
        settings[m] = apply_changes(m, settings[m], a.unit, a.decimals, a.denom, a.auto_decimals, a.symbol)
    new = PU.params_of(settings)
    if new == old:   # 같은 설정: 아무것도 쓰지 않는다
        return {"changed": False, "default": new is None, "items": [_view(new, m) for m in PU.MEASURES]}
    if new is not None:
        why = PU.params_error(new)
        if why:
            raise DobimError("CONSTRAINT", f"프로젝트 단위가 올바르지 않다: {why}", path="/unit")
        if old is None and ctx.external_def(PU.ID):
            ctx.warn("가져온 파일에 프로젝트 단위 정의가 되살려지지 않은 채 남아 있다: 새 정의가 그 속성을 덮어쓴다")
        ctx.put_el(PU.ID, row("punits", "", "project.units", new))
    else:   # 모든 종류가 기본이면 행을 지운다(설정하지 않은 프로젝트와 저장 바이트가 같다)
        ctx.put_el(PU.ID, None)
    return {"changed": True, "default": new is None, "id": PU.ID if new is not None else None, "items": [_view(new, m) for m in PU.MEASURES]}
