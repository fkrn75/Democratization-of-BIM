# SPDX-License-Identifier: MPL-2.0
"""치수 하나의 형식 덮어쓰기 커맨드 (W2 마흔네 번째 PR, DATA-07 후속). 설계는 baseline.md 103절.

- annot.dim.format.get   치수 하나의 지금 형식: 덮어쓰기 여부·어디서 오는 설정인가(치수·프로젝트 단위·기본)·보기 문자
- annot.dim.format.set   치수 하나가 "프로젝트 설정 사용"을 끄고 자기 단위·소수 자릿수(또는 분수 분모)·기호를 갖게 하거나(use_project=true 면) 프로젝트 설정으로 되돌린다
대상은 모델 치수(`annot.dim.create`·연속·기준선·높이·각도·반지름·지름·호 길이)와 2D 작도 치수(`draft.create` 의 dim·dim_angle·dim_radius·dim_diameter·dim_arc·dim_chain·dim_base).
Revit 의 치수 유형(Dimension Type)에 해당하는 정의가 DoBIM 에는 없어 치수 행의 선택 키 `fmt`(설정 하나)에 둔다: 키가 없으면 프로젝트 단위를 따르고, 있으면 그 치수 문자만 그 설정을 쓴다.
우선순위: 치수 덮어쓰기 > 프로젝트 단위(units.set) > 이전 기본. 일람표·태그·다른 치수는 바뀌지 않는다. 쓰지 않은 프로젝트의 저장 바이트는 그대로다(키가 없다).
이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, model_validator

from dobim_core import fixture as F
from dobim_core import kinds as K
from dobim_core import punits as PU
from dobim_core.commands import A, Id, command
from dobim_core.commands_units import Denom, _current, apply_changes, view_of
from dobim_core.errors import DobimError

FmtUnit = Literal["mm", "cm", "m", "in", "ft", "ft-in", "in-frac", "deg", "rad"]


def _target(ctx, did):
    """(행, 측정 종류). 모델 치수(dim)와 2D 작도 치수(draft 의 치수 모양)만 된다. 각도 치수는 각도, 나머지는 길이."""
    r = ctx.row(did)
    p = r["params"]
    if r["kind"] == "dim":
        return r, "angle" if p.get("measure") == "angle" else "length"
    if r["kind"] == "draft" and p["shape"] in K.DRAFT_DIM_SHAPES:
        return r, "angle" if p["shape"] == "dim_angle" else "length"
    raise DobimError("CONSTRAINT", f"치수가 아니다: {r['kind']}" + (f"({r['params']['shape']})" if r["kind"] == "draft" else ""), path="/id",
                     hint="모델 치수(annot.dim.create 계열)나 2D 작도 치수 모양(dim·dim_angle·dim_radius·dim_diameter·dim_arc·dim_chain·dim_base)의 id")


def _canon(s: dict) -> dict:
    """저장 정규형(키 순서가 정해져 저장 바이트가 결정적이다)."""
    out = {"unit": s["unit"], "symbol": s["symbol"]}
    for k in ("decimals", "denom"):
        if k in s:
            out[k] = s[k]
    return out


def _state(ctx, p, m: str) -> dict:
    ov = p.get("fmt")
    proj = PU.effective(_current(ctx), m)
    src = "dimension" if ov is not None else ("project" if proj != PU.DEFAULT[m] else "default")
    return {"measure": m, "override": ov is not None, "source": src, "format": view_of(ov if ov is not None else proj, m), "project": view_of(proj, m)}


class DimFormatGet(A):
    id: Id = Field(description="모델 치수 또는 2D 작도 치수(dim·dim_angle·dim_radius·dim_diameter·dim_arc·dim_chain·dim_base)의 id")


@command("annot.dim.format.get", kind="query", risk="read", group="annot.dim",
         summary="치수 하나의 형식: 덮어쓰기 여부, 설정이 어디서 오는가(dimension·project·default), 단위·자릿수(분수 단위는 분모)·기호와 보기 문자",
         args=DimFormatGet, idempotent=True, since="0.44", examples=[{"id": F.DL1}])
def annot_dim_format_get(ctx, a: DimFormatGet):
    r, m = _target(ctx, a.id)
    return {"id": a.id, "kind": r["kind"], **_state(ctx, r["params"], m)}


class DimFormatSet(A):
    forbid_null = True
    id: Id = Field(description="형식을 바꿀 모델 치수 또는 2D 작도 치수의 id(연속·기준선 치수는 칸 하나씩)")
    use_project: bool | None = Field(None, description="true = 이 치수의 덮어쓰기를 지우고 프로젝트 설정을 쓴다(다른 필드와 함께 줄 수 없다). false = 덮어쓰기를 켠다(다른 필드가 없으면 지금 쓰는 형식을 그대로 고정한다)")
    unit: FmtUnit | None = Field(None, description="이 치수의 표시 단위. 길이 치수(선형·높이·반지름·지름·호 길이): mm·cm·m·in·ft·ft-in·in-frac, 각도 치수: deg·rad")
    decimals: Annotated[int, Field(ge=0, le=PU.DECIMALS_MAX)] | None = Field(None, description=f"소수 자릿수(0~{PU.DECIMALS_MAX}). 분수 단위(ft-in·in-frac)에는 쓸 수 없다")
    denom: Denom | None = Field(None, description="분수 단위의 반올림 분모(1/denom 인치, 1 = 정수 인치, 기본 16). 소수 단위에는 쓸 수 없다")
    auto_decimals: bool = Field(False, description="참이면 자릿수·분모를 단위의 기본으로 되돌린다")
    symbol: bool | None = Field(None, description="단위 기호를 붙일지(분수 단위는 `'`·`\"`). 분수 단위로 처음 바꿀 때 생략하면 켠다")

    @model_validator(mode="after")
    def _check(self):
        change = any(v is not None for v in (self.unit, self.decimals, self.denom, self.symbol)) or self.auto_decimals
        if self.use_project:
            if change:
                raise ValueError("use_project=true 는 unit·decimals·denom·auto_decimals·symbol 과 함께 줄 수 없다")
            return self
        if self.use_project is None and not change:
            raise ValueError("바꿀 필드가 하나도 없다(use_project·unit·decimals·denom·auto_decimals·symbol 중 하나)")
        if (self.decimals is not None or self.denom is not None) and self.auto_decimals:
            raise ValueError("decimals·denom 과 auto_decimals 를 함께 줄 수 없다")
        if self.decimals is not None and self.denom is not None:
            raise ValueError("decimals 와 denom 을 함께 줄 수 없다(소수 단위는 decimals, 분수 단위는 denom)")
        return self


@command("annot.dim.format.set", kind="mutation", risk="write", group="annot.dim",
         summary="치수 하나의 형식을 덮어쓴다: '프로젝트 설정 사용'을 끄고 이 치수만 자기 단위(ft-in·in-frac 포함)·소수 자릿수 또는 분수 분모·기호를 쓴다. use_project=true 면 프로젝트 설정으로 되돌린다. 일람표·태그·다른 치수는 바뀌지 않는다",
         args=DimFormatSet, since="0.44",
         examples=[{"id": F.DL1, "unit": "ft-in", "denom": 8}, {"id": F.DL1, "use_project": True}])
def annot_dim_format_set(ctx, a: DimFormatSet):
    r, m = _target(ctx, a.id)
    p = r["params"]
    old = p.get("fmt")
    if a.use_project:
        if old is None:
            return {"id": a.id, "changed": False, **_state(ctx, p, m)}
        q = {k: v for k, v in p.items() if k != "fmt"}   # 키를 지운다(쓰지 않은 치수와 저장 바이트가 같다)
    else:
        base = dict(old if old is not None else PU.effective(_current(ctx), m))   # 덮어쓰기를 처음 켜면 지금 쓰는 프로젝트 형식에서 시작한다
        new = _canon(apply_changes(m, base, a.unit, a.decimals, a.denom, a.auto_decimals, a.symbol))
        if not K.dim_fmt_ok(m, new):
            raise DobimError("CONSTRAINT", "치수 형식이 올바르지 않다", path="/unit")
        if new == old:
            return {"id": a.id, "changed": False, **_state(ctx, p, m)}
        q = dict(p, fmt=new)
    ctx.put_el(a.id, dict(r, params=q))
    return {"id": a.id, "changed": True, **_state(ctx, q, m)}
