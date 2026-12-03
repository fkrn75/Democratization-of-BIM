# SPDX-License-Identifier: MPL-2.0
"""뷰 시각 스타일 커맨드 (W2 마흔두 번째 PR, VIS-04). 규칙·질의는 viewstyle.py, 설계는 baseline.md 101절.

- view.style.get  뷰(또는 뷰 템플릿)의 시각 스타일: 지금 적용되는 값·출처(뷰·템플릿)·고를 수 있는 값
- view.style.set  hidden(기본: 은선 처리된 지금 방식)·wireframe(가려진 선을 지우지 않음, 면 채움 없음)·shaded(면을 요소 색으로 채움)·consistent(범주 색만으로 채움)
설정은 뷰·뷰 템플릿 정의(params.style)에 담겨 DoBIM_Defs 로 IFC 를 왕복하고 실행 취소·병합을 그대로 탄다. 기본(hidden)은 키를 두지 않는다(정규형):
스타일을 설정하지 않은 뷰·프로젝트의 저장·도면·IFC 바이트는 그대로다. 템플릿을 따르는 뷰·종속 뷰는 가시성·필터와 같은 문장으로 뷰에서 고치지 못한다.
이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

from typing import Literal

from pydantic import Field

from dobim_core import fixture as F
from dobim_core import kinds as K
from dobim_core import viewstyle as VS
from dobim_core.commands import A, Id, command
from dobim_core.commands_viewvg import _no_legend, _target
from dobim_core.errors import DobimError

Style = Literal["hidden", "wireframe", "shaded", "consistent"]
assert set(Style.__args__) == set(K.VIEW_STYLES)
DOC = {"hidden": "은선(지금 방식): 가려진 선을 지우고 절단면을 회색으로 채운다(기본)",
       "wireframe": "와이어프레임: 가려진 선을 지우지 않고(단면·입면은 숨은 선을 파선으로 더한다) 면 채움은 없다",
       "shaded": "음영: 면을 요소 색(재정의 색 > 재료 색 > 범주 색 > 회색)으로 채운다. 단면·입면은 보이는 앞면도, 평면·단면은 절단면도 칠한다",
       "consistent": "일관된 색상: 음영과 같되 재료 색 없이 범주 색(재정의 색은 따름)만 쓴다"}


def _users(st, tid) -> list:
    return sorted(v for v in st.by_kind.get("view", ()) if st.el[v]["params"].get("template") == tid)


class StyleGet(A):
    id: Id = Field(description="뷰 또는 뷰 템플릿 id")


@command("view.style.get", kind="query", risk="read", group="view.style",
         summary="뷰(또는 뷰 템플릿)의 시각 스타일: 지금 적용되는 값(hidden 은선·wireframe 와이어프레임·shaded 음영·consistent 일관된 색상)과 출처(뷰·템플릿)",
         args=StyleGet, idempotent=True, since="0.42", examples=[{"id": F.V1}])
def view_style_get(ctx, a: StyleGet):
    r = ctx.st.el.get(a.id)
    if r is not None and r["kind"] == "vtemplate":
        return {"id": a.id, "kind": "vtemplate", "style": VS.style_of(r["params"]), "source": "template", "template": a.id,
                "styles": list(K.VIEW_STYLES), "views": _users(ctx.st, a.id)}
    r = ctx.row(a.id, "view")
    _no_legend(r)
    p = r["params"]
    t = p.get("template")
    tr = ctx.st.el.get(t) if t is not None else None
    tp = tr["params"] if tr is not None and tr["kind"] == "vtemplate" else None
    return {"id": a.id, "kind": "view", "style": VS.style_of(p, tp), "source": "template" if tp is not None else "view",
            "template": t if tp is not None else None, "own": VS.style_of(p), "styles": list(K.VIEW_STYLES), "views": []}


class StyleSet(A):
    id: Id = Field(description="뷰 또는 뷰 템플릿 id(템플릿을 따르는 뷰·종속 뷰는 템플릿·부모 뷰에 준다)")
    style: Style = Field(description="hidden: 은선(기본, 지금 방식) · wireframe: 와이어프레임 · shaded: 음영 · consistent: 일관된 색상. " + " / ".join(f"{k}={v}" for k, v in DOC.items()))


@command("view.style.set", kind="mutation", risk="write", group="view.style",
         summary="뷰(또는 뷰 템플릿)의 시각 스타일을 바꾼다: hidden 은선(기본)·wireframe 와이어프레임·shaded 음영·consistent 일관된 색상. 모델 값은 바뀌지 않고 그리기 방식만 바뀐다",
         args=StyleSet, since="0.42", examples=[{"id": F.V1, "style": "shaded"}])
def view_style_set(ctx, a: StyleSet):
    r = _target(ctx, a.id)   # 뷰 또는 템플릿. 템플릿·부모 뷰를 따르는 뷰·범례·제도 뷰는 거절한다(가시성·필터와 같은 규칙)
    p = dict(r["params"])
    cur = VS.style_of(p)
    if a.style == cur:   # 같은 값은 아무것도 쓰지 않는다
        return {"id": a.id, "style": cur, "changed": False}
    if a.style == VS.DEFAULT:
        p.pop("style", None)   # 정규형: 기본은 키를 두지 않는다(설정하지 않은 뷰의 저장 형식 그대로)
    else:
        p["style"] = a.style
    ctx.put_el(a.id, dict(r, params=p))
    if r["kind"] == "view":   # 종속 뷰(W2 서른 번째 PR)는 부모를 따른다: 같은 트랜잭션에서 복사본을 다시 맞춘다(없으면 아무 효과도 없다)
        from dobim_core import viewdep as VDP
        VDP.sync(ctx, a.id)
    return {"id": a.id, "style": a.style, "changed": True, "previous": cur}
