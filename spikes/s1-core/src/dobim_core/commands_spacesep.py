# SPDX-License-Identifier: MPL-2.0
"""실 분리선(방 분리선) 커맨드 (W2 여든한 번째 PR, baseline.md 140절).

spacesep.create / spacesep.set : 레벨 위의 폴리라인(점 2개 이상)을 만들고 고친다. 실 경계를 모을 때 두께 0 인 벽처럼 들어가
  (space.from_walls·space.rebound·model.check) 벽 없이 열린 공간을 나눈다(spacesep.py). 자동 재계산은 하지 않는다(133.2): 선을 옮기거나 지우면 model.check 의 space_stale 이 낡음을 알리고
  space.rebound 가 고친다. 지우기는 element.delete, 복사·회전·대칭은 element.copy·rotate·mirror, 목록·조회는 element.query·element.get, 위상·옵션은 phase.set·dopt.assign 이 한다(공통 명령).
저장: kind spacesep(IfcVirtualElement), 위상·옵션 속성을 가진다(spacesep.py). 이 모듈은 ifcopenshell 을 import 하지 않는다.
W2 여든여덟 번째 PR(baseline.md 147절): spacesep.set 에 점 일부 편집(op move·add·remove + at + to: 새 명령 없이 인자만 더했다, 규약은 curtain.grid 의 op·at·to 를 따른다)과
spacesep.create·set 에 원호 분리선(arc_through: 호를 꺾은선 점으로 펴 저장)을 더했다. 편집 결과도 만들기와 같은 검사(spacesep.params_problem)·같은 낡은 실 안내(warn_stale)를 거친다.
"""
from __future__ import annotations

from typing import Annotated, Literal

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


def _checked(p: dict, path: str = "/pts") -> dict:
    why = K.row_params_error(SS.KIND, p)
    if why:
        raise DobimError("CONSTRAINT", f"{SS.LABEL}이 올바르지 않다: {why}", path=path)
    return p


def _arc(pts, through) -> list:
    """arc_through 를 준 만들기·고치기: pts 는 시작점·끝점 둘이어야 하고 호를 꺾은선 점으로 펴 돌려준다(spacesep.arc_points)."""
    if len(pts) != 2:
        raise DobimError("CONSTRAINT", "arc_through 를 주면 pts 는 호의 시작점과 끝점 둘이어야 한다", path="/pts")
    try:
        return SS.arc_points(pts[0], pts[1], through)
    except SS.PointEditError as e:
        raise DobimError("CONSTRAINT", str(e), path=e.path) from None


ARC_DESC = "호 위의 한 점 [x,y]. 주면 pts 는 시작·끝 둘이고, 원호를 꺾은선 점으로 펴 저장한다(현-호 2mm·5도 이하, 호 정보는 저장하지 않는다)"


class SpaceSepCreate(A):
    id: Id | None = None
    level: Id = Field(description="소속 레벨: 분리선이 놓인 레벨 평면이다(그 레벨의 실 경계에만 들어간다)")
    pts: SepPts
    name: Name | None = Field(None, description="이름(유일하지 않아도 된다). 없으면 SEP-<id 끝 6자>")
    arc_through: SlabPt | None = Field(None, description=ARC_DESC)


@command("spacesep.create", kind="mutation", risk="write", group="model.space",
         summary="실 분리선(방 분리선) 만들기: 레벨 위 폴리라인. space.from_walls·rebound 가 두께 0 경계로 써 벽 없이 열린 공간을 나눈다(끝이 벽·다른 분리선에 닿아야 한다)",
         args=SpaceSepCreate, since="0.81",
         examples=[{"level": F.LV1, "pts": [[3000, 0], [3000, 4000]]}, {"level": F.LV1, "pts": [[1000, 0], [3000, 0]], "arc_through": [2000, 500]}])
def spacesep_create(ctx, a: SpaceSepCreate):
    if len(ctx.st.by_kind.get(SS.KIND, ())) >= SS.CAP:
        raise DobimError("CONSTRAINT", f"{SS.LABEL}은 {SS.CAP}개까지다", path="/id")
    C._fresh_id(ctx, a, SS.KIND)
    ctx.authored(a.level, "level", what="레벨에 실 분리선을 추가하는 것")
    pts = _arc(a.pts, a.arc_through) if a.arc_through is not None else [[float(x), float(y)] for x, y in a.pts]
    p = _checked({"name": a.name or f"SEP-{a.id[-6:]}", "pts": pts})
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
    op: Literal["move", "add", "remove"] | None = Field(None, description="점 하나만 고친다(pts 와 함께 못 준다): move 옮기기·add 끼우기·remove 빼기. id·위상·옵션·레벨은 그대로다")
    at: int | None = Field(None, ge=0, lt=SS.PTS_MAX, description="op 의 점 번호(0부터). add 는 그 번호의 점 앞에 끼운다(1~점수-1). 닫힌 선의 첫·마지막 점은 같은 점이다")
    to: SlabPt | None = Field(None, description="op move·add 의 점 위치 [x,y] mm")
    arc_through: SlabPt | None = Field(None, description=ARC_DESC)

    @model_validator(mode="after")
    def _any(self):
        if self.pts is None and self.name is None and self.op is None:
            raise ValueError("바꿀 필드가 하나도 없다")
        if self.op is None:
            if self.at is not None or self.to is not None:
                raise ValueError("at·to 는 op 와 함께 준다")
        else:
            if self.pts is not None or self.arc_through is not None:
                raise ValueError("op 는 pts·arc_through 와 함께 줄 수 없다")
            if self.at is None:
                raise ValueError("op 는 at(점 번호)이 필요하다")
            if (self.op == "remove") != (self.to is None):
                raise ValueError("to 는 move·add 에만 필요하고 remove 에는 줄 수 없다")
        if self.arc_through is not None and self.pts is None:
            raise ValueError("arc_through 는 pts(시작·끝)와 함께 준다")
        return self


@command("spacesep.set", kind="mutation", risk="write", group="model.space",
         summary="실 분리선의 점(통째로 pts, 점 하나만 op move·add·remove)·이름 바꾸기. 이미 만든 실은 다시 계산하지 않는다: model.check space_stale 이 알리고 space.rebound 가 고친다",
         args=SpaceSepSet, since="0.81",
         examples=[{"id": F.SS1, "pts": [[3500, 0], [3500, 4000]]}, {"id": F.SS1, "op": "move", "at": 1, "to": [3000, 3500]},
                   {"id": F.SS1, "op": "add", "at": 1, "to": [3200, 2000]}, {"id": F.SS1, "op": "remove", "at": 1}])
def spacesep_set(ctx, a: SpaceSepSet):
    r = ctx.authored(a.id, SS.KIND, what="실 분리선")
    p = dict(r["params"])
    if a.name is not None:
        p["name"] = a.name
    bad = "/pts"
    if a.pts is not None:
        p["pts"] = _arc(a.pts, a.arc_through) if a.arc_through is not None else [[float(x), float(y)] for x, y in a.pts]
    elif a.op is not None:
        try:
            p["pts"] = SS.edit_points(p["pts"], a.op, a.at, a.to)
        except SS.PointEditError as e:
            raise DobimError("CONSTRAINT", str(e), path=e.path) from None
        bad = "/at" if a.op == "remove" else "/to"
    if p == r["params"]:
        return {"id": a.id, "changed": False}
    _checked(p, bad)
    ctx.put_el(a.id, dict(r, params=p))
    if p["pts"] != r["params"]["pts"]:   # 모양을 옮겼을 때만(이름만 바꾸면 경계에 영향이 없다): 옛 자리·새 자리 모두 낡은 실의 후보다
        from dobim_core import commands_spacebound as CSB
        CSB.warn_stale(ctx, ctx.rels_out("on_level", a.id)[0], [r["params"]["pts"], p["pts"]])
    return {"id": a.id, "changed": True}
