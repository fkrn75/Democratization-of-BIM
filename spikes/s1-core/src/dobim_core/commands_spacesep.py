# SPDX-License-Identifier: MPL-2.0
"""실 분리선(방 분리선) 커맨드 (W2 여든한 번째 PR, baseline.md 140절).

spacesep.create / spacesep.set : 레벨 위의 폴리라인(점 2개 이상)을 만들고 고친다. 실 경계를 모을 때 두께 0 인 벽처럼 들어가
  (space.from_walls·space.rebound·model.check) 벽 없이 열린 공간을 나눈다(spacesep.py). 자동 재계산은 하지 않는다(133.2): 선을 옮기거나 지우면 model.check 의 space_stale 이 낡음을 알리고
  space.rebound 가 고친다. 지우기는 element.delete, 복사·회전·대칭은 element.copy·rotate·mirror, 목록·조회는 element.query·element.get, 위상·옵션은 phase.set·dopt.assign 이 한다(공통 명령).
저장: kind spacesep(IfcVirtualElement), 위상·옵션 속성을 가진다(spacesep.py). 이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

from typing import Annotated

from pydantic import Field, model_validator

from dobim_core import commands as C
from dobim_core import fixture as F
from dobim_core import kinds as K
from dobim_core import spacesep as SS
from dobim_core.commands import A, Id, Name, SlabPt, command, row
from dobim_core.errors import DobimError

SepPts = Annotated[list[SlabPt], Field(min_length=2, max_length=SS.PTS_MAX,
                                       description=f"분리선 점 [[x,y],...] mm(레벨 평면, 2~{SS.PTS_MAX}개, 이웃한 점은 {SS.LEN_MIN:g}mm 이상 떨어진다). 닫으려면 첫 점을 끝에 다시 준다. "
                                                   "끝은 벽 축선이나 다른 분리선에 닿아야 실을 나눈다")]


def _checked(p: dict) -> dict:
    why = K.row_params_error(SS.KIND, p)
    if why:
        raise DobimError("CONSTRAINT", f"{SS.LABEL}이 올바르지 않다: {why}", path="/pts")
    return p


class SpaceSepCreate(A):
    id: Id | None = None
    level: Id = Field(description="소속 레벨: 분리선이 놓인 레벨 평면이다(그 레벨의 실 경계에만 들어간다)")
    pts: SepPts
    name: Name | None = Field(None, description="이름(유일하지 않아도 된다). 없으면 SEP-<id 끝 6자>")


@command("spacesep.create", kind="mutation", risk="write", group="model.space",
         summary="실 분리선(방 분리선) 만들기: 레벨 위 폴리라인. space.from_walls·rebound 가 두께 0 경계로 써 벽 없이 열린 공간을 나눈다(끝이 벽·다른 분리선에 닿아야 한다)",
         args=SpaceSepCreate, since="0.81", examples=[{"level": F.LV1, "pts": [[3000, 0], [3000, 4000]]}])
def spacesep_create(ctx, a: SpaceSepCreate):
    if len(ctx.st.by_kind.get(SS.KIND, ())) >= SS.CAP:
        raise DobimError("CONSTRAINT", f"{SS.LABEL}은 {SS.CAP}개까지다", path="/id")
    C._fresh_id(ctx, a, SS.KIND)
    ctx.authored(a.level, "level", what="레벨에 실 분리선을 추가하는 것")
    p = _checked({"name": a.name or f"SEP-{a.id[-6:]}", "pts": [[float(x), float(y)] for x, y in a.pts]})
    ctx.put_el(a.id, row(SS.KIND, "IfcVirtualElement", "spacesep.basic", p))
    ctx.rel("on_level", a.id, a.level, True)
    from dobim_core import commands_spacebound as CSB
    CSB.warn_stale(ctx, a.level, [p["pts"]])   # 같은 레벨에 다시 계산할 실이 있으면 경고 한 줄(W2 여든두 번째 PR). 없으면 응답은 이전과 같다
    return {"id": a.id}


class SpaceSepSet(A):
    forbid_null = True
    id: Id
    pts: SepPts | None = Field(None, description="새 점 목록(전체 교체). 옮기려면 옮긴 점을 준다")
    name: Name | None = None

    @model_validator(mode="after")
    def _any(self):
        if self.pts is None and self.name is None:
            raise ValueError("바꿀 필드가 하나도 없다")
        return self


@command("spacesep.set", kind="mutation", risk="write", group="model.space",
         summary="실 분리선의 점(옮기기·모양 고치기)·이름 바꾸기. 이미 만든 실은 다시 계산하지 않는다: model.check space_stale 이 알리고 space.rebound 가 고친다",
         args=SpaceSepSet, since="0.81", examples=[{"id": F.SS1, "pts": [[3500, 0], [3500, 4000]]}])
def spacesep_set(ctx, a: SpaceSepSet):
    r = ctx.authored(a.id, SS.KIND, what="실 분리선")
    p = dict(r["params"])
    if a.name is not None:
        p["name"] = a.name
    if a.pts is not None:
        p["pts"] = [[float(x), float(y)] for x, y in a.pts]
    if p == r["params"]:
        return {"id": a.id, "changed": False}
    _checked(p)
    ctx.put_el(a.id, dict(r, params=p))
    if p["pts"] != r["params"]["pts"]:   # 모양을 옮겼을 때만(이름만 바꾸면 경계에 영향이 없다): 옛 자리·새 자리 모두 낡은 실의 후보다
        from dobim_core import commands_spacebound as CSB
        CSB.warn_stale(ctx, ctx.rels_out("on_level", a.id)[0], [r["params"]["pts"], p["pts"]])
    return {"id": a.id, "changed": True}
