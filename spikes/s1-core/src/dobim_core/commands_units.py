# SPDX-License-Identifier: MPL-2.0
"""프로젝트 단위·정밀도 설정 커맨드 (W2 마흔한 번째 PR, DATA-07). 저장 규약·문자 만들기는 punits.py, 설계는 baseline.md 100절.

- units.get   측정 종류(길이·면적·체적·각도)마다 지금 표시 단위·자릿수·기호와 보기 문자. 단위를 설정하지 않았으면 기본 설정이다.
- units.set   한 측정 종류의 표시 단위·소수 자릿수·기호를 바꾸거나(reset 이면 기본으로) 되돌린다. 내부 값(mm·도)과 계산은 바뀌지 않는다.
설정은 비 IFC 의도 요소(punits, 프로젝트당 하나)로 저장하고 기본 설정이면 행이 없다. 이 설정을 읽는 표시 경로(치수 문자·태그 문자·일람표 값)는 그래프 입력으로
행을 읽어 설정이 바뀌면 다시 계산된다. 이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, model_validator

from dobim_core import punits as PU
from dobim_core.commands import A, command, row
from dobim_core.errors import DobimError

Measure = Literal["length", "area", "volume", "angle"]
UnitName = Literal["mm", "cm", "m", "in", "ft", "mm2", "cm2", "m2", "in2", "ft2", "mm3", "cm3", "m3", "in3", "ft3", "deg", "rad"]
SAMPLE = {"length": 1234.5, "area": 12345678.9, "volume": 1234567890.0, "angle": 37.5}   # 보기 문자에 쓰는 내부 값(mm·mm²·mm³·도)


def _current(ctx) -> dict | None:
    r = ctx.st.el.get(PU.ID)
    return None if r is None else r["params"]


def _view(params, m: str) -> dict:
    s = PU.effective(params, m)
    d = PU.decimals_of(m, s)
    return {"measure": m, "unit": s["unit"], "symbol": s["symbol"], "decimals": d, "auto": "decimals" not in s and d is None,
            "default": s == PU.DEFAULT[m], "sample": PU.format_value(m, s, SAMPLE[m]), "units": list(PU.UNITS[m])}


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
    unit: UnitName | None = Field(None, description="표시 단위. length: mm·cm·m·in·ft, area: mm2·cm2·m2·in2·ft2, volume: mm3·cm3·m3·in3·ft3, angle: deg·rad")
    decimals: Annotated[int, Field(ge=0, le=PU.DECIMALS_MAX)] | None = Field(None, description=f"소수 자릿수(0~{PU.DECIMALS_MAX}) 고정. 값은 이 자릿수로 반올림해 보인다(내부 값은 그대로)")
    auto_decimals: bool = Field(False, description="참이면 자릿수를 단위의 기본(자동)으로 되돌린다(길이 mm: 정수 또는 소수 첫째 자리, 각도 도: 소수 둘째 자리까지 끝 0 생략, 그 밖 단위는 기본 자릿수)")
    symbol: bool | None = Field(None, description="단위 기호를 숫자 뒤에 붙일지(예: 3.00 m). 기본은 각도만 참(°)")
    reset: bool = Field(False, description="참이면 이 측정 종류(measure 를 생략하면 모든 종류)를 기본 설정으로 되돌린다. 다른 필드와 함께 줄 수 없다")

    @model_validator(mode="after")
    def _check(self):
        change = any(v is not None for v in (self.unit, self.decimals, self.symbol)) or self.auto_decimals
        if self.reset:
            if change:
                raise ValueError("reset 은 unit·decimals·auto_decimals·symbol 과 함께 줄 수 없다")
            return self
        if self.measure is None:
            raise ValueError("measure 가 필요하다(모두 되돌리려면 reset: true)")
        if not change:
            raise ValueError("바꿀 필드가 하나도 없다(unit·decimals·auto_decimals·symbol 중 하나)")
        if self.decimals is not None and self.auto_decimals:
            raise ValueError("decimals 와 auto_decimals 를 함께 줄 수 없다")
        return self


@command("units.set", kind="mutation", risk="write", group="project.units",
         summary="한 측정 종류의 표시 단위·소수 자릿수·단위 기호를 바꾼다(reset 이면 기본으로). 치수 문자·태그 문자·일람표 값이 이 설정을 따른다. 내부 값(mm·도)과 계산은 바뀌지 않는다",
         args=UnitsSet, since="0.41",
         examples=[{"measure": "length", "unit": "m", "decimals": 2, "symbol": True}, {"measure": "angle", "unit": "rad", "decimals": 3}, {"reset": True}])
def units_set(ctx, a: UnitsSet):
    old = _current(ctx)
    settings = {m: dict(PU.effective(old, m)) for m in PU.MEASURES}
    targets = list(PU.MEASURES) if a.reset and a.measure is None else [a.measure]
    for m in targets:
        if a.reset:
            settings[m] = dict(PU.DEFAULT[m])
            continue
        s = settings[m]
        if a.unit is not None:
            if a.unit not in PU.UNITS[m]:
                raise DobimError("CONSTRAINT", f"{m} 에 없는 단위다: {a.unit}", path="/unit", hint=f"{m} 단위: {', '.join(PU.UNITS[m])}", details={"measure": m, "units": list(PU.UNITS[m])})
            s["unit"] = a.unit
        if a.decimals is not None:
            s["decimals"] = a.decimals
        if a.auto_decimals:
            s.pop("decimals", None)
        if a.symbol is not None:
            s["symbol"] = a.symbol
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
