# SPDX-License-Identifier: MPL-2.0
"""뷰 복제(VIEW-19)·종속 뷰·맞춤선 커맨드 (W2 서른 번째 PR).

view.duplicate           : 뷰를 복제한다. plain = 뷰 설정(종류·레벨·축척·가시성·필터·템플릿·자르기·뷰 범위·맞춤선)만, detailing = 거기에 그 뷰에 속한 주석(치수·태그·2D 작도,
                           with_callouts 면 콜아웃 뷰도, with_links 면 CAD 링크도)까지 새 id 로 복사, dependent = 부모의 설정을 따르고 자르기(crop)만 자기 값인 종속 뷰.
view.dependent.detach    : 종속 뷰를 독립 뷰로 굳힌다(보이던 부모 주석은 복사해 둔다).
view.matchline.create·delete : 평면 뷰에 맞춤선(큰 평면을 종속 뷰로 나눌 때 이웃 뷰와 이어지는 선)을 긋거나 지운다. 종속 뷰는 부모의 맞춤선을 그대로 그린다.
뷰 정의(params)의 선택 키(dependent_of·matchlines)라 DoBIM_Defs 로 IFC 를 왕복하고 실행 취소·병합을 그대로 탄다. 규칙 본체는 viewdep.py(순수).
이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

import copy
from types import SimpleNamespace
from typing import Annotated, Literal

from pydantic import Field, model_validator

from dobim_core import cadlink as CL
from dobim_core import commands as C
from dobim_core import fixture as F
from dobim_core import kinds as K
from dobim_core import viewdep as VDP
from dobim_core.commands import A, Id, Name, command, row
from dobim_core.errors import DobimError

_MODE_DOC = ("plain = 뷰 설정(종류·레벨·축척·가시성·필터·템플릿·자르기·뷰 범위)만 복사(주석 없음), detailing = 거기에 이 뷰에 속한 주석(치수·태그·2D 작도)까지 새 id 로 복사, "
             "dependent = 종속 복제(부모의 설정을 따르고 crop 만 자기 값. 부모를 고치면 따라가고 부모 주석이 종속 뷰 자르기 안에서 보인다)")


class ViewDuplicate(A):
    id: Id = Field(description="원본 뷰 id")
    mode: Literal["plain", "detailing", "dependent"] = Field("plain", description=_MODE_DOC)
    name: Name | None = Field(None, description="새 뷰 이름. 생략하면 '<원본> 사본 N'(종속은 '<원본> 종속 N') 중 겹치지 않는 가장 작은 N")
    new_id: Id | None = Field(None, description="새 뷰 id (생략하면 결정적으로 만든다)")
    crop: Annotated[list[C.VCoord], Field(min_length=4, max_length=4)] | None = Field(
        None, description="dependent 일 때 필수: 종속 뷰의 자르기 사각형 [x1, y1, x2, y2](뷰 좌표 mm: 평면은 모델 x,y, 단면·입면은 가로 s·높이 z). 다른 모드는 쓰지 않는다")
    with_callouts: bool = Field(False, description="detailing 만: 참이면 원본의 콜아웃 뷰도 새 뷰를 부모로 하는 콜아웃 뷰로 복제한다(주석 포함)")
    with_links: bool = Field(False, description="detailing 만: 참이면 원본 뷰의 CAD 링크(cad.link)도 새 id 로 복사한다(배치 포함. with_callouts 면 콜아웃 뷰의 링크도). 기본은 복사하지 않는다(이전 동작)")

    @model_validator(mode="after")
    def _rules(self):
        if self.mode == "dependent":
            if self.crop is None:
                raise ValueError("종속 복제에는 crop 이 필요하다")
            if not (self.crop[0] < self.crop[2] and self.crop[1] < self.crop[3]):
                raise ValueError("crop 은 [x1, y1, x2, y2] 이고 x1<x2, y1<y2 여야 한다")
        elif self.crop is not None:
            raise ValueError("crop 은 종속 복제(mode=dependent)에만 쓴다")
        if self.with_callouts and self.mode != "detailing":
            raise ValueError("with_callouts 는 상세 복제(mode=detailing)에만 쓴다")
        if self.with_links and self.mode != "detailing":
            raise ValueError("with_links 는 상세 복제(mode=detailing)에만 쓴다")
        return self


def _new_view_id(ctx, a) -> str:
    h = SimpleNamespace(id=a.new_id)
    C._fresh_id(ctx, h, "view")
    a.new_id = h.id   # 로그에 새 id 를 적어 재생이 같은 id 를 만들게 한다
    return h.id


@command("view.duplicate", kind="mutation", risk="write", group="view",
         summary="뷰를 복제한다(plain 설정만·detailing 주석까지·dependent 종속 뷰)",
         args=ViewDuplicate, since="0.30",
         examples=[{"id": F.V1}, {"id": F.V1, "mode": "detailing", "name": "1F 평면 상세"}, {"id": F.V1, "mode": "detailing", "with_links": True, "name": "1F 평면 링크 상세"},
                   {"id": F.V1, "mode": "dependent", "crop": [-1000, -1000, 3500, 5000]}])
def view_duplicate(ctx, a: ViewDuplicate):
    """원본 뷰는 그대로 두고 새 뷰를 만든다. 뷰 종류별 허용은 viewdep.duplicate_error(baseline.md 89.2 의 표). 종속 뷰는 복제하지 않는다."""
    sr = ctx.row(a.id, "view")
    sp = sr["params"]
    if (why := VDP.duplicate_error(sp, a.mode)) is not None:
        raise DobimError("CONSTRAINT", why, path="/mode" if "dependent_of" not in sp else "/id")
    if a.mode == "dependent" and len(VDP.dependents(ctx.st, a.id)) >= VDP.DEPENDENTS_MAX:
        raise DobimError("CONSTRAINT", f"한 뷰의 종속 뷰는 {VDP.DEPENDENTS_MAX}개까지다", path="/id")
    nid = _new_view_id(ctx, a)
    if a.name is not None:
        C._view_name_free(ctx, a.name)
        name = a.name
    else:
        name = VDP.free_name(ctx.st, sp["name"], VDP.DEP_WORD if a.mode == "dependent" else VDP.COPY_WORD)
    if a.mode == "dependent":
        params = VDP.dependent_params(sp, name, a.crop, a.id)
    else:
        params = dict(copy.deepcopy(sp), name=name)
    ctx.put_el(nid, row("view", "", "view.basic", params))
    out = {"id": nid, "mode": a.mode, "source": a.id, "name": name}
    if a.mode == "detailing":
        copied = VDP.copy_annots(ctx, a.id, nid)
        links = len(CL.copy_links(ctx, a.id, nid)) if a.with_links else 0
        if a.with_callouts:
            copied["callout"], more = _copy_callouts(ctx, a.id, nid, a.with_links)
            links += more
        if a.with_links:   # 옵션을 쓰지 않으면 응답에 이 키가 없다(이전과 같다)
            copied["link"] = links
        out["copied"] = copied
    return out


def _copy_callouts(ctx, src: str, dst: str, with_links: bool = False) -> tuple[int, int]:
    """src 를 부모로 하는 콜아웃 뷰들을 dst 를 부모로 하는 새 콜아웃 뷰(이름 '<원본> 사본 N', 주석 포함, with_links 면 CAD 링크도)로 복제한다. (만든 콜아웃 뷰 수, 복사한 링크 수)."""
    st = ctx.st
    n = 0
    nl = 0
    for c in sorted(v for v in st.by_kind.get("view", ()) if st.el[v]["params"].get("parent") == src):
        cp = dict(copy.deepcopy(st.el[c]["params"]), parent=dst, name=VDP.free_name(st, st.el[c]["params"]["name"], VDP.COPY_WORD))
        cid = ctx.new_id("view")
        ctx.put_el(cid, row("view", "", "view.basic", cp))
        VDP.copy_annots(ctx, c, cid)
        if with_links:
            nl += len(CL.copy_links(ctx, c, cid))
        n += 1
    return n, nl


class ViewDependentDetach(A):
    id: Id = Field(description="종속 뷰 id")
    with_annots: bool = Field(True, description="참이면 이 종속 뷰에 보이던 부모 주석(자르기 안에 걸린 치수·태그·2D 작도)을 새 id 로 복사해 이 뷰의 것으로 만든다(도면이 바뀌지 않는다). 거짓이면 부모 주석은 보이지 않게 된다")
    with_links: bool = Field(True, description="참이면 이 종속 뷰가 이어받던 부모 뷰의 CAD 링크(cad.link)를 배치 그대로 새 id 로 복사해 이 뷰의 링크로 만든다(복사본은 이 뷰의 자르기로 계속 자른다: clip). 분리 전후 보이는 선이 같다. 프로젝트 256개·뷰마다 32개 상한을 넘으면 아무것도 바꾸지 않고 거절한다(그때는 false 로 링크 없이 분리하거나 링크를 줄인다). 거짓이면 부모 링크는 보이지 않게 된다")


@command("view.dependent.detach", kind="mutation", risk="write", group="view",
         summary="종속 뷰를 독립 뷰로 굳힌다(그때의 설정·자르기는 그대로, 보이던 부모 주석·이어받던 CAD 링크는 복사)",
         args=ViewDependentDetach, since="0.30", examples=[{"id": F.VX1}, {"id": F.VX1, "with_links": False}])
def view_dependent_detach(ctx, a: ViewDependentDetach):
    """종속 뷰는 부모의 CAD 링크를 이어받아 자기 자르기 안만 보인다(W2 쉰여섯 번째 PR). 분리하면 그 링크를 이 뷰의 링크로 복사(복사 수는 copied.link, 부모에 링크가 있을 때만)하고 clip 으로 자르기를 이어 간다."""
    r = ctx.row(a.id, "view")
    if "dependent_of" not in r["params"]:
        raise DobimError("CONSTRAINT", "종속 뷰가 아니다", path="/id")
    pid = r["params"]["dependent_of"]
    try:
        copied = VDP.detach(ctx, a.id, a.with_annots, a.with_links)
    except DobimError as ex:
        if ex.code == "CONSTRAINT" and ex.path == "/view" and a.with_links:   # 링크 복사가 상한을 넘으면: 어느 길이 있는지 알린다
            raise DobimError("CONSTRAINT", ex.message, path="/id", hint="with_links=false 로 링크 없이 분리하거나, 이 뷰에 직접 둔 링크·다른 링크를 먼저 지워 개수를 줄이세요") from None
        raise
    return {"id": a.id, "detached_from": pid, "copied": copied}


# ---------------------------------------------------------------- 맞춤선
def _matchline_view(ctx, vid: str) -> dict:
    r = ctx.row(vid, "view")
    p = r["params"]
    if p["type"] != "plan":
        raise DobimError("CONSTRAINT", "맞춤선은 평면 뷰(반사 천장 평면·면적 평면 포함)에 긋는다", path="/view")
    if "dependent_of" in p:
        raise DobimError("CONSTRAINT", "이 뷰는 부모 뷰를 따른다: 맞춤선은 부모 뷰에서 고친다", path="/view",
                         hint=f"부모 뷰 {p['dependent_of']} 에 같은 커맨드를 쓰세요")
    if "parent" in p:
        raise DobimError("CONSTRAINT", "콜아웃 뷰에는 맞춤선을 긋지 않는다(부모 뷰에 긋는다)", path="/view")
    return r


class MatchlineCreate(A):
    view: Id = Field(description="평면 뷰(부모 뷰). 종속 뷰는 이 맞춤선을 그대로 따라 그린다")
    p1: C.Point2 = Field(description="선 시작점 [x, y](모델 mm)")
    p2: C.Point2 = Field(description="선 끝점 [x, y](모델 mm)")
    label: Name | None = Field(None, max_length=16, description="맞춤선 이름(뷰 안에서 유일). 생략하면 M1, M2 … 중 비어 있는 가장 작은 번호")

    @model_validator(mode="after")
    def _len(self):
        if C._seg_len2(self.p1, self.p2) < 1.0:
            raise ValueError("맞춤선 길이는 1mm 이상이어야 한다")
        return self


@command("view.matchline.create", kind="mutation", risk="write", group="view",
         summary="평면 뷰에 맞춤선(종속 뷰끼리 이어지는 1점쇄선)을 긋는다",
         args=MatchlineCreate, since="0.30", examples=[{"view": F.V1, "p1": [3000, -1000], "p2": [3000, 5000], "label": "M1"}])
def matchline_create(ctx, a: MatchlineCreate):
    r = _matchline_view(ctx, a.view)
    p = dict(r["params"])
    ml = [dict(m) for m in p.get("matchlines", ())]
    if len(ml) >= K.MATCHLINES_MAX:
        raise DobimError("CONSTRAINT", f"맞춤선은 뷰마다 {K.MATCHLINES_MAX}개까지다", path="/view")
    used = {m["label"] for m in ml}
    label = a.label
    if label is None:
        label = next(f"M{i}" for i in range(1, K.MATCHLINES_MAX + 2) if f"M{i}" not in used)
    elif label in used:
        raise DobimError("CONSTRAINT", f"같은 이름의 맞춤선이 있다: {label}", path="/label")
    ml.append({"label": label, "p1": [float(x) for x in a.p1], "p2": [float(x) for x in a.p2]})
    p["matchlines"] = ml
    ctx.put_el(a.view, dict(r, params=p))
    VDP.sync(ctx, a.view)
    return {"view": a.view, "label": label, "count": len(ml)}


class MatchlineDelete(A):
    view: Id = Field(description="평면 뷰(부모 뷰)")
    label: Name = Field(max_length=16, description="지울 맞춤선 이름")


@command("view.matchline.delete", kind="mutation", risk="write", group="view", summary="맞춤선을 지운다",
         args=MatchlineDelete, since="0.30", examples=[{"view": F.V1, "label": "M1"}])
def matchline_delete(ctx, a: MatchlineDelete):
    r = _matchline_view(ctx, a.view)
    p = dict(r["params"])
    ml = [m for m in p.get("matchlines", ()) if m["label"] != a.label]
    if len(ml) == len(p.get("matchlines", ())):
        raise DobimError("NOT_FOUND", f"맞춤선을 찾을 수 없다: {a.label}", path="/label")
    if ml:
        p["matchlines"] = ml
    else:
        p.pop("matchlines", None)   # 맞춤선이 없는 뷰의 저장 형식 그대로(키를 두지 않는다)
    ctx.put_el(a.view, dict(r, params=p))
    VDP.sync(ctx, a.view)
    return {"view": a.view, "deleted": a.label, "count": len(ml)}
