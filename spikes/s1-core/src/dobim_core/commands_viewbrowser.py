# SPDX-License-Identifier: MPL-2.0
"""뷰 분류·브라우저 조직 커맨드 (W2 서른여섯 번째 PR, VIEW-18).

view.classify        : 뷰에 분류 속성(분야 discipline·하위 분야 subdiscipline·뷰 그룹 view_group)을 지정하거나 뗀다. 종속 뷰는 부모를 따르므로 부모에 쓴다
browser.org.create·set·delete·list : 브라우저 조직(뷰를 묶고 정렬하고 거르는 규칙) 만들기·고치기·지우기·목록
browser.org.use      : 프로젝트의 현재 조직을 정한다(생략하면 내장 조직 "전체")
view.tree            : 현재(또는 지정한) 조직으로 묶은 뷰 트리. 순서가 결정적이다
sheet.tree           : 시트 쪽 조직: 시트를 번호 접두(A-·S- …)로 묶은 트리(조직 객체 없이 규칙 하나, 시트 번호 -> 이름 순)

분류 속성은 뷰 정의(params)의 선택 키, 조직은 비 IFC 의도 요소(borg)라 DoBIM_Defs 로 IFC 를 왕복하고 실행 취소·병합을 그대로 탄다. 규칙 본체는 viewbrowser.py(순수).
복제(view.duplicate)·종속 뷰(dependent)·콜아웃 뷰(view.callout)는 분류를 물려받는다: 복제는 뷰 정의 전체를 복사하고, 종속 뷰는 이름·자르기 말고는 부모의 설정을
복사해 두는 규약(viewdep.sync)이라 분류도 부모를 따라가며, 콜아웃 뷰는 만들 때 부모의 분류를 복사한다. 이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, model_validator

from dobim_core import commands as C
from dobim_core import fixture as F
from dobim_core import viewbrowser as VB
from dobim_core import viewdep as VDP
from dobim_core.commands import A, Id, Name, command, row
from dobim_core.errors import DobimError

Discipline = Literal["architectural", "structural", "mechanical", "electrical", "plumbing", "coordination"]
GroupField = Literal["kind", "discipline", "subdiscipline", "view_group", "level", "scale", "template"]
SortField = Literal["name", "level", "scale", "kind", "discipline"]
FilterField = Literal["kind", "discipline", "subdiscipline", "view_group", "level", "scale", "template", "name", "on_sheet"]
FilterOp = Literal["eq", "ne", "contains", "has", "missing"]
assert VB.DISCIPLINES == ("architectural", "structural", "mechanical", "electrical", "plumbing", "coordination")   # 위 Literal 과 같은 목록


# ---------------------------------------------------------------- 뷰 분류
class ViewClassify(A):
    forbid_null = True
    views: Annotated[list[Id], Field(min_length=1, max_length=200, description="분류를 정할 뷰 id 목록(1~200개, 겹치지 않는다). 종속 뷰는 부모 뷰를 따르므로 넣을 수 없다")]
    discipline: Discipline | None = Field(None, description="분야: architectural(건축)·structural(구조)·mechanical(기계)·electrical(전기)·plumbing(배관)·coordination(조정)")
    subdiscipline: Name | None = Field(None, description="하위 분야(자유 문자열 1~64자)")
    view_group: Name | None = Field(None, description="뷰 그룹(자유 문자열 1~64자: Revit 의 사용자 매개변수 View Group)")
    clear: list[Literal["discipline", "subdiscipline", "view_group"]] = Field(default_factory=list, description="값을 지울 분류 키(지우면 키가 없는 처음 모양으로 돌아간다)")

    @model_validator(mode="after")
    def _rules(self):
        if len(set(self.views)) != len(self.views):
            raise ValueError("views 에 같은 뷰가 두 번 있다")
        if len(set(self.clear)) != len(self.clear):
            raise ValueError("clear 에 같은 키가 두 번 있다")
        given = {k for k in VB.CLASS_KEYS if getattr(self, k) is not None}
        if not given and not self.clear:
            raise ValueError("바꿀 분류가 하나도 없다")
        if given & set(self.clear):
            raise ValueError("같은 키를 지정하면서 지울 수 없다")
        return self


@command("view.classify", kind="mutation", risk="write", group="view.browser",
         summary="뷰의 분류 속성(분야·하위 분야·뷰 그룹)을 지정하거나 뗀다. 브라우저 조직이 이 값으로 뷰를 묶는다",
         args=ViewClassify, since="0.36",
         examples=[{"views": [F.V1], "discipline": "architectural", "subdiscipline": "평면도", "view_group": "1단계"}, {"views": [F.V1], "clear": ["view_group"]}])
def view_classify(ctx, a: ViewClassify):
    rows = {v: ctx.row(v, "view") for v in a.views}   # 먼저 모두 있는지 본다(없으면 아무것도 바꾸지 않는다)
    deps = sorted(v for v, r in rows.items() if "dependent_of" in r["params"])
    if deps:   # 종속 뷰는 부모의 설정을 따른다(이름·자르기만 자기 값): 분류도 부모에서 정한다
        raise DobimError("CONSTRAINT", f"종속 뷰는 부모 뷰의 분류를 따른다: {', '.join(deps)}", path="/views",
                         hint="부모 뷰 " + ", ".join(sorted({rows[v]['params']['dependent_of'] for v in deps})) + " 에 쓰거나 view.dependent.detach 로 독립 뷰로 굳힌 뒤 쓰세요")
    changed = []
    for v in a.views:
        r = rows[v]
        p = dict(r["params"])
        for k in VB.CLASS_KEYS:
            if getattr(a, k) is not None:
                p[k] = getattr(a, k)
        for k in a.clear:
            p.pop(k, None)
        if p != r["params"]:
            ctx.put_el(v, dict(r, params=p))
            changed.append(v)
    synced: list = []
    for v in changed:   # 이 뷰를 부모로 두는 종속 뷰는 같은 트랜잭션에서 분류를 따라간다(종속 뷰가 없으면 아무 효과도 없다)
        synced += VDP.sync(ctx, v)
    return {"views": list(a.views), "changed": changed, **({"synced": synced} if synced else {})}


# ---------------------------------------------------------------- 조직 도우미
def _org(ctx, oid: str) -> dict:
    return ctx.row(oid, "borg")


def _name_free(ctx, name: str, skip: str | None = None) -> None:
    if name == VB.DEFAULT_NAME:
        raise DobimError("CONSTRAINT", f'"{VB.DEFAULT_NAME}" 는 내장 조직의 이름이라 쓸 수 없다', path="/name")
    for o in ctx.st.by_kind.get("borg", ()):
        if o != skip and ctx.st.el[o]["params"]["name"] == name:
            raise DobimError("CONSTRAINT", f"같은 이름의 브라우저 조직이 있다: {name}", path="/name")


class OrgFilter(A):
    field: FilterField = Field(description="거를 값: kind·discipline·subdiscipline·view_group·level(레벨 이름)·scale·template(템플릿 이름)·name·on_sheet(시트에 놓인 뷰인가: true·false)")
    op: FilterOp = Field(description="eq 같다·ne 다르다(값이 없어도 참)·contains 포함(name·글 필드)·has 값이 있다·missing 값이 없다. 필드마다 쓸 수 있는 연산이 다르다")
    value: str = Field("", max_length=64, description="비교 값(has·missing 은 비운다). kind·discipline 은 코드, scale 은 정수 글, on_sheet 는 true·false")

    @model_validator(mode="after")
    def _ok(self):
        if (why := VB.filter_error({"field": self.field, "op": self.op, "value": self.value})) is not None:
            raise ValueError(why)
        return self


def _plain(f: OrgFilter) -> dict:
    return {"field": f.field, "op": f.op, "value": f.value}


_GROUP_DOC = "묶음 필드(앞에서부터 바깥 단, 최대 3단, 겹치지 않는다): kind(뷰 종류)·discipline·subdiscipline·view_group·level·scale·template"


def _check_groups(g) -> None:
    if len(set(g)) != len(g):
        raise ValueError("group_by 에 같은 필드가 두 번 있다")


# ---------------------------------------------------------------- 조직 만들기
class BorgCreate(A):
    id: Id | None = None
    name: Name = Field(description='조직 이름(유일). "전체" 는 내장 조직이라 못 쓴다')
    group_by: list[GroupField] = Field(default_factory=list, max_length=VB.GROUPS_MAX, description=_GROUP_DOC)
    sort_by: SortField = Field("name", description="잎(뷰) 정렬 필드: name(자연 정렬)·level(레벨 고도)·scale·kind·discipline. 동률은 이름 -> id")
    sort_dir: Literal["asc", "desc"] = Field("asc", description="정렬 방향. 값이 없는 뷰는 방향과 무관하게 맨 뒤")
    filters: list[OrgFilter] = Field(default_factory=list, max_length=VB.FILTERS_MAX, description="필터 조건(모두 만족하는 뷰만 보인다, 최대 6개)")

    @model_validator(mode="after")
    def _ok(self):
        _check_groups(self.group_by)
        return self


def _view_count(ctx, params: dict) -> int:
    return len(VB.build(ctx.st, params)[0])


@command("browser.org.create", kind="mutation", risk="write", group="view.browser",
         summary="브라우저 조직(뷰를 묶고 정렬하고 거르는 규칙)을 만든다. 현재 조직으로 쓰려면 browser.org.use",
         args=BorgCreate, since="0.36",
         examples=[{"name": "분야별", "group_by": ["discipline", "kind"], "sort_by": "name", "sort_dir": "asc", "filters": [{"field": "on_sheet", "op": "eq", "value": "false"}]}])
def borg_create(ctx, a: BorgCreate):
    C._fresh_id(ctx, a, "borg")
    if len(ctx.st.by_kind.get("borg", ())) >= VB.ORGS_MAX:
        raise DobimError("CONSTRAINT", f"브라우저 조직은 {VB.ORGS_MAX}개까지다", path="/name")
    _name_free(ctx, a.name)
    p = {"name": a.name, "group_by": list(a.group_by), "sort_by": a.sort_by, "sort_dir": a.sort_dir, "filters": [_plain(f) for f in a.filters]}
    ctx.put_el(a.id, row("borg", "", "browser.org", p))
    return {"id": a.id, "name": a.name, "views": _view_count(ctx, p)}


# ---------------------------------------------------------------- 조직 고치기
class BorgSet(A):
    forbid_null = True
    id: Id
    name: Name | None = None
    group_by: list[GroupField] | None = Field(None, max_length=VB.GROUPS_MAX, description="이 값으로 바꾼다(전체 교체, 빈 목록 = 묶지 않음). " + _GROUP_DOC)
    sort_by: SortField | None = None
    sort_dir: Literal["asc", "desc"] | None = None
    filters: list[OrgFilter] | None = Field(None, max_length=VB.FILTERS_MAX, description="이 값으로 바꾼다(전체 교체, 빈 목록 = 거르지 않음)")

    @model_validator(mode="after")
    def _ok(self):
        if len(self.model_fields_set - {"id"}) == 0:
            raise ValueError("바꿀 필드가 하나도 없다")
        if self.group_by is not None:
            _check_groups(self.group_by)
        return self


@command("browser.org.set", kind="mutation", risk="write", group="view.browser", summary="브라우저 조직의 이름·묶음·정렬·필터를 고친다",
         args=BorgSet, since="0.36", examples=[{"id": F.BO1, "group_by": ["kind", "discipline"], "sort_dir": "desc"}])
def borg_set(ctx, a: BorgSet):
    r = _org(ctx, a.id)
    p = dict(r["params"])
    if a.name is not None:
        _name_free(ctx, a.name, a.id)
        p["name"] = a.name
    if a.group_by is not None:
        p["group_by"] = list(a.group_by)
    if a.sort_by is not None:
        p["sort_by"] = a.sort_by
    if a.sort_dir is not None:
        p["sort_dir"] = a.sort_dir
    if a.filters is not None:
        p["filters"] = [_plain(f) for f in a.filters]
    ctx.put_el(a.id, dict(r, params=p))
    return {"id": a.id, "name": p["name"], "views": _view_count(ctx, p)}


# ---------------------------------------------------------------- 지우기·현재 조직
class BorgDelete(A):
    id: Id


@command("browser.org.delete", kind="mutation", risk="write", group="view.browser", summary="브라우저 조직을 지운다(현재 조직이면 내장 조직 \"전체\"로 돌아간다)",
         args=BorgDelete, since="0.36", examples=[{"id": F.BO1}])
def borg_delete(ctx, a: BorgDelete):
    r = _org(ctx, a.id)
    ctx.put_el(a.id, None)
    return {"deleted": a.id, "was_current": bool(r["params"].get("current"))}


class BorgUse(A):
    id: Id | None = Field(None, description="현재로 삼을 조직 id. 생략하면 내장 조직 \"전체\"(뷰 종류 -> 이름순)로 돌아간다")


@command("browser.org.use", kind="mutation", risk="write", group="view.browser", summary="프로젝트의 현재 브라우저 조직을 정한다(view.tree 의 기본)",
         args=BorgUse, since="0.36", examples=[{"id": F.BO1}, {}])
def borg_use(ctx, a: BorgUse):
    if a.id is not None:
        _org(ctx, a.id)
    changed = []
    for o in VB.orgs(ctx.st):   # 현재 조직은 많아야 하나다: 지정한 조직만 current 를 갖고 나머지는 키를 지운다
        r = ctx.st.el[o]
        p = dict(r["params"])
        if o == a.id:
            p["current"] = True
        else:
            p.pop("current", None)
        if p != r["params"]:
            ctx.put_el(o, dict(r, params=p))
            changed.append(o)
    return {"current": a.id, "changed": changed, "org": VB.org_view(ctx.st, a.id)}


# ---------------------------------------------------------------- 조직 목록
class BorgList(A):
    limit: int = Field(100, ge=1, le=1000, description="최대 개수. 응답 크기 상한에 걸리면 이보다 적게 돌려주고 page.truncated 로 알린다")
    cursor: str | None = Field(None, max_length=2048, description="이전 응답의 page.next_cursor")


@command("browser.org.list", kind="query", risk="read", group="view.browser", summary="브라우저 조직 목록(내장 조직 \"전체\" 먼저, 현재 조직 표시, 걸러진 뷰 수)",
         args=BorgList, idempotent=True, since="0.36", examples=[{}])
def borg_list(ctx, a: BorgList):
    st = ctx.st
    cur = VB.current_id(st)
    rows = [VB.org_view(st, o) for o in [None, *VB.orgs(st)]]
    start = C._dec_cursor(a.cursor, "int") or 0
    window = []
    for o in rows[start:start + a.limit]:
        window.append({**o, "current": o["id"] == cur, "views": _view_count(ctx, o)})
    items, cut = C._fit(window, cursor_of=lambda i: C._enc_cursor(start + i + 1))
    nxt = C._enc_cursor(start + len(items)) if start + len(items) < len(rows) else None
    return {"items": items, "page": C._page(nxt, len(rows), cut)}


# ---------------------------------------------------------------- 뷰 트리
class ViewTree(A):
    org: Id | None = Field(None, description="묶을 조직 id. 생략하면 현재 조직(browser.org.use), 현재 조직이 없으면 내장 조직 \"전체\"")
    limit: int = Field(200, ge=1, le=1000, description="한 번에 돌려줄 최대 뷰(잎) 수. 응답 크기 상한에 걸리면 이보다 적게 돌려주고 page.truncated 로 알린다")
    cursor: str | None = Field(None, max_length=2048, description="이전 응답의 page.next_cursor(잎 순번). 쪽이 묶음 중간에서 끊기면 다음 쪽에 같은 묶음이 다시 나온다(count 는 묶음 전체)")


@command("view.tree", kind="query", risk="read", group="view.browser",
         summary="브라우저 조직으로 묶은 뷰 트리(묶음 {key,label,count,children}·잎 뷰). 순서는 결정적이고 view.list 의 출력은 바뀌지 않는다",
         args=ViewTree, idempotent=True, since="0.36", examples=[{}, {"org": F.BO1, "limit": 50}])
def view_tree(ctx, a: ViewTree):
    st = ctx.st
    if a.org is not None:
        _org(ctx, a.org)
        oid = a.org
    else:
        oid = VB.current_id(st)
    org = VB.org_view(st, oid)
    items, total_all = VB.build(st, org)
    start = C._dec_cursor(a.cursor, "int") or 0
    window = items[start:start + a.limit]
    head = {"org": org, "all": total_all, "total": len(items), "tree": []}
    rows = [{"leaf": leaf, "path": [pe[1] for pe in path], "pad": "x" * (56 * len(path))} for path, leaf in window]   # 묶음 노드 몫(키·표시 이름·수)을 크기 계산에 넣는다
    kept, cut = C._fit(rows, base=head, cursor_of=lambda i: C._enc_cursor(start + i + 1))
    shown = window[:len(kept)]
    nxt = C._enc_cursor(start + len(shown)) if start + len(shown) < len(items) else None
    return {"org": org, "all": total_all, "total": len(items), "tree": VB.nest(shown), "page": C._page(nxt, len(items), cut)}

# ---------------------------------------------------------------- 시트 트리
class SheetTree(A):
    group: Literal["prefix", "none"] = Field("prefix", description="prefix = 시트 번호 접두(첫 숫자 앞의 글자: A-101 -> A)로 묶는다, none = 묶지 않고 시트 번호 순")
    limit: int = Field(200, ge=1, le=1000, description="한 번에 돌려줄 최대 시트(잎) 수. 응답 크기 상한에 걸리면 이보다 적게 돌려주고 page.truncated 로 알린다")
    cursor: str | None = Field(None, max_length=2048, description="이전 응답의 page.next_cursor(잎 순번)")


@command("sheet.tree", kind="query", risk="read", group="view.browser",
         summary="시트를 번호 접두로 묶은 트리(묶음 {key,label,count,children}·잎 시트 {id,number,name,views}). 시트 번호 -> 이름 순으로 결정적이다",
         args=SheetTree, idempotent=True, since="0.36", examples=[{}, {"group": "none", "limit": 50}])
def sheet_tree(ctx, a: SheetTree):
    items, total = VB.sheet_build(ctx.st, a.group)
    start = C._dec_cursor(a.cursor, "int") or 0
    window = items[start:start + a.limit]
    head = {"group": a.group, "total": total, "tree": []}
    rows = [{"leaf": leaf, "path": [pe[1] for pe in path], "pad": "x" * (56 * len(path))} for path, leaf in window]
    kept, cut = C._fit(rows, base=head, cursor_of=lambda i: C._enc_cursor(start + i + 1))
    shown = window[:len(kept)]
    nxt = C._enc_cursor(start + len(shown)) if start + len(shown) < len(items) else None
    return {"group": a.group, "total": total, "tree": VB.nest(shown), "page": C._page(nxt, len(items), cut)}
