# SPDX-License-Identifier: MPL-2.0
"""벽 스윕·리빌 커맨드(W2 서른한 번째 PR, ARC-10).

wall.sweep.create / set / delete   : 호스트 벽의 면을 따라 프로파일을 밀어낸 돌출(걸레받이·코니스·몰딩). 프로파일은 기본 사각(depth·height) 또는 지정 다각형(profile [d, z]),
                                     원점 높이는 벽 밑면(base) 또는 윗면(top) 기준 z, 끝 연장·후퇴 ext, 재료·용도(molding·skirting)
wall.reveal.create / set / delete  : 같은 규약으로 벽에 판 홈(리빌). d 는 벽면에서 벽 속으로의 깊이
wall.sweep.list                    : 벽의 스윕·리빌 목록(인스턴스 행 + 벽 유형에서 온 항목, 길이·넓이·부피·형상 유무)
walltype.sweep.set / delete        : 벽 유형에 스윕·리빌 항목을 달거나(같은 이름이면 바꾼다) 뗀다. 그 유형의 모든 벽에 자동으로 붙고 유형을 고치면 다시 계산한다

우선 관계: 벽 유형 항목은 그 유형의 모든 벽에 붙고, 같은 벽의 인스턴스 행이 replaces = 유형 항목 이름이면 그 항목 대신 행이 선다(off = true 이면 그 항목만 뗀다).
형상·개구부 끊김·모서리는 호스트 벽에서 매번 읽는다(wallsweep_q). 삭제는 element.delete(벽을 지우면 달린 행도 함께), 복사는 element.copy(호스트와 함께 고르면 행도 복사된다).
저장: kind "wallsweep" 비 IFC 의도 요소(DoBIM_Defs 로 왕복). 벽 유형 항목은 walltype 파라미터 sweeps 다. 이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, model_validator

from dobim_core import commands as C
from dobim_core import fixture as F
from dobim_core import kinds as K
from dobim_core import queries as Q
from dobim_core import wallsweeps as WS
from dobim_core.commands import A, Id, Name, command, row
from dobim_core.errors import DobimError

Face = Literal["exterior", "interior"]
Anchor = Literal["base", "top"]
Use = Literal["molding", "skirting"]
Depth = Annotated[float, Field(ge=1.0, le=WS.D_MAX, allow_inf_nan=False, description="벽면에서 나오는(스윕)·들어가는(리빌) 깊이 mm")]
Height = Annotated[float, Field(ge=1.0, le=WS.H_MAX, allow_inf_nan=False, description="사각 프로파일의 높이 mm")]
ZOff = Annotated[float, Field(ge=-WS.Z_MAX, le=WS.Z_MAX, allow_inf_nan=False, description="원점 높이 mm: 벽 밑면(anchor=base) 위로, 또는 벽 윗면(anchor=top) 위로(보통 음수)")]
Ext = Annotated[list[Annotated[float, Field(ge=-WS.EXT_MAX, le=WS.EXT_MAX, allow_inf_nan=False)]], Field(
    min_length=2, max_length=2, description="끝 연장(+)·후퇴(-) [시작, 끝] mm")]
_Pt = Annotated[list[Annotated[float, Field(allow_inf_nan=False)]], Field(min_length=2, max_length=2)]
Profile = Annotated[list[_Pt], Field(min_length=3, max_length=WS.PROFILE_PTS_MAX, description=(
    "지정 프로파일 [[d, z], ...]: d = 벽면에서 멀어진 거리(스윕은 바깥, 리빌은 벽 속 깊이, 0 이상), z = 원점 높이 기준 위쪽. 단순 다각형"))]


# ---------------------------------------------------------------- 공통 도우미
def _rows(ctx) -> list:
    return sorted(ctx.st.by_kind.get("wallsweep", ()))


def rows_of(ctx, host: str) -> list:
    """host 벽에 달린 스윕·리빌 행(없으면 빈 목록: 쓰지 않은 프로젝트는 아무것도 훑지 않는다)."""
    rs = ctx.st.by_kind.get("wallsweep")
    if not rs:
        return []
    return sorted(r for r in rs if ctx.st.el[r]["params"].get("host") == host)


def _wall(ctx, host: str, path: str = "/host") -> dict:
    return ctx.authored(host, "wall", what="벽 스윕·리빌")


def _row(ctx, rid: str, mode: str | None, path: str = "/id") -> dict:
    r = ctx.st.el.get(rid)
    if r is None or r["kind"] != "wallsweep":
        raise DobimError("NOT_FOUND", f"벽 스윕·리빌을 찾을 수 없다: {rid}", path=path, hint="wall.sweep.list 로 목록을 보세요")
    if mode is not None and r["params"]["mode"] != mode:
        raise DobimError("CONSTRAINT", f"{rid} 는 {'스윕' if r['params']['mode'] == 'sweep' else '리빌'}이다", path=path,
                         hint=f"wall.{'sweep' if r['params']['mode'] == 'sweep' else 'reveal'}.* 커맨드를 쓰세요")
    return r


def _check(p: dict, wall_params: dict | None, path: str, what: str) -> dict:
    why = K.row_params_error("wallsweep", p)
    if why:
        raise DobimError("CONSTRAINT", f"{what}이 올바르지 않다: {why}", path=path)
    if wall_params is not None and (why := WS.reveal_fit(p, wall_params["thickness"])) is not None:
        raise DobimError("CONSTRAINT", f"{what}이 벽에 맞지 않는다: {why}", path="/depth" if "profile" not in p else "/profile")
    return p


def _profile_fields(p: dict, depth, height, profile) -> None:
    """입력된 프로파일 필드를 params p 에 쓴다(지정 다각형과 사각은 서로 바꾼다)."""
    if profile is not None:
        if depth is not None or height is not None:
            raise DobimError("CONSTRAINT", "profile 과 depth·height 는 함께 줄 수 없다", path="/profile")
        p.pop("depth", None)
        p.pop("height", None)
        p["profile"] = [[float(a), float(b)] for a, b in profile]
    elif depth is not None or height is not None:
        if "profile" in p and (depth is None or height is None):
            raise DobimError("CONSTRAINT", "지정 프로파일을 사각으로 바꾸려면 depth 와 height 를 함께 준다", path="/depth")
        p.pop("profile", None)
        if depth is not None:
            p["depth"] = float(depth)
        if height is not None:
            p["height"] = float(height)


def _base(a, mode: str, name: str) -> dict:
    p: dict = {"name": name, "mode": mode, "face": a.face}
    _profile_fields(p, a.depth, a.height, a.profile)
    if "profile" not in p and ("depth" not in p or "height" not in p):
        raise DobimError("CONSTRAINT", "depth 와 height(사각) 또는 profile(지정 다각형)을 준다", path="/depth")
    if a.z:
        p["z"] = float(a.z)
    if a.anchor == "top":
        p["anchor"] = "top"
    if a.ext is not None and any(a.ext):
        p["ext"] = [float(a.ext[0]), float(a.ext[1])]
    if a.material is not None:
        p["material"] = a.material
    if mode == "sweep" and getattr(a, "use", None) is not None:
        p["use"] = a.use
    return p


def _warn_empty(ctx, rid: str, host: str, mode: str) -> dict:
    """만든 항목의 형상 유무를 알려 준다(개구부에 다 잘렸거나 곡선 벽 반지름이 맞지 않으면 형상이 없다)."""
    from dobim_core import wallsweep_q as WQ
    segs = ctx.fresh().q(WQ.item_geom, host, f"{mode}:{rid}")
    if not segs:
        ctx.empty_item = rid   # 같은 항목을 벽 밖 경고가 다시 말하지 않게(hostfit._warn_sweeps)
        ctx.warn("형상이 없다(개구부에 다 잘렸거나 벽 범위 밖이거나 곡선 벽 반지름이 맞지 않는다): 벽을 고치면 나타날 수 있다")
    return {"pieces": len(segs)}


# ---------------------------------------------------------------- 만들기
class _CreateBase(A):
    id: Id | None = None
    host: Id = Field(description="호스트 벽(직선·곡선). 스윕·리빌이 벽의 길이·위치·곡선·높이·유형·조인·문창 개구부를 따라간다")
    face: Face = Field("exterior", description="벽의 면: exterior = 첫 층 쪽(-v, 바깥), interior = +v(안)")
    depth: Depth | None = None
    height: Height | None = None
    profile: Profile | None = None
    z: ZOff = 0.0
    anchor: Anchor = Field("base", description="z 의 기준: 벽 밑면(base) 또는 윗면(top)")
    ext: Ext | None = None
    material: Name | None = None
    replaces: Name | None = Field(None, description="이 벽 유형 항목 대신 이 행을 세운다(항목 이름)")
    off: bool = Field(False, description="true 면 replaces 한 유형 항목을 대신 설 것 없이 뗀다(프로파일 필드는 무시)")
    name: Name | None = None


class SweepCreate(_CreateBase):
    """벽 스윕(걸레받이·코니스·몰딩): 호스트 벽 면을 따라 프로파일(기본 사각 depth·height 또는 지정 다각형 profile)을 밀어낸 돌출. 벽 길이·위치·곡선·높이·조인·문창 개구부를 따라가고
    개구부 구간에서 끊긴다. 곧은 벽끼리 L 조인 모서리는 같은 프로파일이면 연귀, 아니면 맞댄다. IFC 는 호스트에 IfcRelCoversBldgElements 로 잇는 IfcCovering(MOLDING·SKIRTINGBOARD)."""

    use: Use | None = Field(None, description="용도: molding(기본, IfcCovering MOLDING)·skirting(걸레받이, SKIRTINGBOARD)")


class RevealCreate(_CreateBase):
    """벽 리빌(홈): 같은 규약으로 벽 면에서 벽 속으로 판 홈(d = 깊이). 일람표의 벽 부피가 홈 부피만큼 줄고(면적은 그대로), 도면에는 윤곽선만 그린다.
    IFC 는 호스트 벽을 뚫는 IfcOpeningElement(PredefinedType RECESS)."""


def _create(ctx, a, mode: str, prefix: str):
    wr = _wall(ctx, a.host)
    if len(_rows(ctx)) >= WS.ROWS_MAX:
        raise DobimError("CONSTRAINT", f"벽 스윕·리빌은 {WS.ROWS_MAX}개까지다", path="/id")
    C._fresh_id(ctx, a, "wallsweep")
    p = _base(a, mode, a.name or f"{prefix}-{a.id[-6:]}")
    p["host"] = a.host
    if a.replaces is not None:
        tid = wr["params"].get("wtype")
        names = [x["name"] for x in ctx.st.el[tid]["params"].get("sweeps", ())] if tid else []
        if a.replaces not in names:
            raise DobimError("NOT_FOUND", f"벽 유형에 그 이름의 스윕·리빌 항목이 없다: {a.replaces}", path="/replaces", hint="walltype.list 로 유형의 sweeps 를 보세요")
        p["replaces"] = a.replaces
        if a.off:
            p["off"] = True
    elif a.off:
        raise DobimError("CONSTRAINT", "off 는 replaces 와 함께 쓴다", path="/off")
    _check(p, wr["params"], "/depth", "벽 스윕·리빌")
    ctx.put_el(a.id, row("wallsweep", "", "wall.sweep", p))
    return {"id": a.id, "host": a.host, "mode": mode, **_warn_empty(ctx, a.id, a.host, mode)}


@command("wall.sweep.create", kind="mutation", risk="write", group="model.wallsweep",
         summary="벽 스윕(걸레받이·몰딩) 달기",
         args=SweepCreate, since="0.31", examples=[{"id": F.WSW1, "host": F.W1, "face": "interior", "depth": 20, "height": 120, "use": "skirting"}])
def wall_sweep_create(ctx, a: SweepCreate):
    return _create(ctx, a, "sweep", "SW")


@command("wall.reveal.create", kind="mutation", risk="write", group="model.wallsweep",
         summary="벽 리빌(홈) 파기",
         args=RevealCreate, since="0.31", examples=[{"id": F.WRV1, "host": F.W1, "face": "exterior", "depth": 15, "height": 25, "z": 1000}])
def wall_reveal_create(ctx, a: RevealCreate):
    return _create(ctx, a, "reveal", "RV")


# ---------------------------------------------------------------- 고치기
class _SetBase(A):
    forbid_null = True
    id: Id
    face: Face | None = None
    depth: Depth | None = None
    height: Height | None = None
    profile: Profile | None = None
    z: ZOff | None = None
    anchor: Anchor | None = None
    ext: Ext | None = None
    material: Name | None = None
    replaces: Name | None = None
    off: bool | None = None
    name: Name | None = None
    clear: Annotated[list[Literal["material", "ext", "replaces", "use"]], Field(max_length=4)] | None = Field(None, description="뗄 키(replaces 를 떼면 off 도 뗀다)")

    @model_validator(mode="after")
    def _any(self):
        vals = [getattr(self, k) for k in ("face", "depth", "height", "profile", "z", "anchor", "ext", "material", "replaces", "off", "name", "clear")]
        if getattr(self, "use", None) is not None:
            vals.append(self.use)
        if all(v is None for v in vals):
            raise ValueError("바꿀 필드가 하나도 없다")
        for k in self.clear or ():
            if getattr(self, k, None) is not None:
                raise ValueError(f"{k} 를 주면서 clear 에 넣을 수 없다")
        return self


class SweepSet(_SetBase):
    use: Use | None = None


class RevealSet(_SetBase):
    pass


def _set(ctx, a, mode: str):
    r = _row(ctx, a.id, mode)
    old = r["params"]
    wr = _wall(ctx, old["host"])
    p = dict(old)
    for k in a.clear or ():
        p.pop(k, None)
        if k == "replaces":
            p.pop("off", None)
    if a.face is not None:
        p["face"] = a.face
    _profile_fields(p, a.depth, a.height, a.profile)
    if a.z is not None:
        if a.z:
            p["z"] = float(a.z)
        else:
            p.pop("z", None)
    if a.anchor is not None:
        if a.anchor == "top":
            p["anchor"] = "top"
        else:
            p.pop("anchor", None)
    if a.ext is not None:
        if any(a.ext):
            p["ext"] = [float(a.ext[0]), float(a.ext[1])]
        else:
            p.pop("ext", None)
    if a.material is not None:
        p["material"] = a.material
    if a.name is not None:
        p["name"] = a.name
    if getattr(a, "use", None) is not None:
        p["use"] = a.use
    if a.replaces is not None:
        tid = wr["params"].get("wtype")
        names = [x["name"] for x in ctx.st.el[tid]["params"].get("sweeps", ())] if tid else []
        if a.replaces not in names:
            raise DobimError("NOT_FOUND", f"벽 유형에 그 이름의 스윕·리빌 항목이 없다: {a.replaces}", path="/replaces")
        p["replaces"] = a.replaces
    if a.off is not None:
        if a.off:
            p["off"] = True
        else:
            p.pop("off", None)
    if p == old:
        return {"id": a.id, "changed": False}
    _check(p, wr["params"], "/id", "벽 스윕·리빌")
    ctx.put_el(a.id, dict(r, params=p))
    return {"id": a.id, "changed": True, **_warn_empty(ctx, a.id, old["host"], mode)}


@command("wall.sweep.set", kind="mutation", risk="write", group="model.wallsweep",
         summary="벽 스윕 고치기", args=SweepSet, since="0.31",
         examples=[{"id": F.WSW1, "ext": [0, 100], "material": "원목"}])
def wall_sweep_set(ctx, a: SweepSet):
    return _set(ctx, a, "sweep")


@command("wall.reveal.set", kind="mutation", risk="write", group="model.wallsweep",
         summary="벽 리빌 고치기", args=RevealSet, since="0.31",
         examples=[{"id": F.WRV1, "depth": 12}])
def wall_reveal_set(ctx, a: RevealSet):
    return _set(ctx, a, "reveal")


# ---------------------------------------------------------------- 지우기
class SweepDelete(A):
    id: Id


def _delete(ctx, a, mode: str):
    r = _row(ctx, a.id, mode)
    ctx.authored(a.id, "wallsweep", what="벽 스윕·리빌 삭제")
    C._delete_one(ctx, a.id)
    return {"deleted": [a.id], "host": r["params"]["host"]}


@command("wall.sweep.delete", kind="mutation", risk="write", group="model.wallsweep", summary="벽 스윕 지우기", args=SweepDelete, since="0.31",
         examples=[{"id": F.WSW1}])
def wall_sweep_delete(ctx, a: SweepDelete):
    return _delete(ctx, a, "sweep")


@command("wall.reveal.delete", kind="mutation", risk="write", group="model.wallsweep", summary="벽 리빌 지우기", args=SweepDelete, since="0.31",
         examples=[{"id": F.WRV1}])
def wall_reveal_delete(ctx, a: SweepDelete):
    return _delete(ctx, a, "reveal")


# ---------------------------------------------------------------- 목록
class SweepList(A):
    host: Id | None = Field(None, description="이 벽의 항목만")
    mode: Literal["sweep", "reveal"] | None = None
    limit: int = Field(200, ge=1, le=5000, description="최대 개수")
    cursor: str | None = Field(None, max_length=2048, description="이전 응답의 page.next_cursor")


@command("wall.sweep.list", kind="query", risk="read", group="model.wallsweep",
         summary="벽 스윕·리빌 목록", args=SweepList, idempotent=True, since="0.31",
         examples=[{}, {"mode": "sweep", "limit": 5}])
def wall_sweep_list(ctx, a: SweepList):
    from dobim_core import wallsweep_q as WQ
    g = ctx.g
    items = []
    for w in sorted(set(g.q(WQ.sweep_walls)) | set(ctx.st.el[r]["params"]["host"] for r in _rows(ctx) if ctx.st.el[r]["params"]["host"] in ctx.st.el)):
        if a.host is not None and w != a.host:
            continue
        if ctx.st.el[w]["kind"] != "wall":
            continue
        for it in g.q(WQ.wall_items, w):
            if a.mode is not None and it["p"]["mode"] != a.mode:
                continue
            m = g.q(WQ.item_measure, w, it["key"])
            p = it["p"]
            e = {"key": f"{w}|{it['key']}", "host": w, "name": it["name"], "mode": p["mode"], "face": p["face"], "source": it["src"][0],
                 "level": g.q(Q.wall_level, w), "profile": WS.profile_loop(p), "valid": m is not None}
            if it["src"][0] == "row":
                e["id"] = it["src"][1]
            else:
                e["type"] = it["src"][1]
            for k in ("z", "anchor", "ext", "material", "use"):
                if k in p:
                    e[k] = p[k]
            if m is not None:
                e.update(length_m=round(m[0] / 1e3, 6), profile_area_cm2=round(m[1] / 1e2, 4), volume_m3=round(m[2] / 1e9, 9))
            items.append(e)
    items.sort(key=lambda e: e["key"])
    after = C._dec_cursor(a.cursor, "name")
    start = 0 if after is None else next((k for k, b in enumerate(items) if b["key"] > after), len(items))
    page = items[start:start + a.limit]
    out, cut = C._fit(page, cursor_of=lambda k: C._enc_cursor(page[k]["key"]))
    more = start + len(out) < len(items)
    return {"items": out, "page": C._page(C._enc_cursor(items[start + len(out) - 1]["key"]) if more and out else None, len(items), cut)}


# ---------------------------------------------------------------- 벽 유형 항목
class _TypeEntry(A):
    """벽 유형의 스윕·리빌 항목: 그 유형의 모든 벽에 자동으로 붙고(유형을 고치면 다시 계산), 벽의 인스턴스 스윕·리빌이 replaces 로 항목을 대체하거나 뗄 수 있다."""

    type: Id = Field(description="벽 유형(walltype.create)")
    name: Name = Field(description="항목 이름(유형 안에서 유일, 같은 이름이면 그 항목을 바꾼다)")
    mode: Literal["sweep", "reveal"]
    face: Face = "exterior"
    depth: Depth | None = None
    height: Height | None = None
    profile: Profile | None = None
    z: ZOff = 0.0
    anchor: Anchor = "base"
    ext: Ext | None = None
    material: Name | None = None
    use: Use | None = None


@command("walltype.sweep.set", kind="mutation", risk="write", group="model.wallsweep",
         summary="벽 유형에 스윕·리빌 달기",
         args=_TypeEntry, since="0.31",
         examples=[{"type": F.WT1, "name": "걸레받이", "mode": "sweep", "face": "interior", "depth": 15, "height": 100, "use": "skirting"}])
def walltype_sweep_set(ctx, a: _TypeEntry):
    from dobim_core import commands_walltype as CWT
    r = CWT._type_row(ctx, a.type, "/type")
    e = _base(a, a.mode, a.name)
    old = list(r["params"].get("sweeps", ()))
    out, hit = [], False
    for x in old:
        if x["name"] == a.name:
            out.append(e)
            hit = True
        else:
            out.append(x)
    if not hit:
        if len(old) >= WS.ITEMS_MAX:
            raise DobimError("CONSTRAINT", f"벽 유형 하나의 스윕·리빌 항목은 {WS.ITEMS_MAX}개까지다", path="/name")
        out.append(e)
    if (why := WS.item_problem(e, type_entry=True)) is not None:
        raise DobimError("CONSTRAINT", f"스윕·리빌 항목이 올바르지 않다: {why}", path="/depth")
    if (why := WS.reveal_fit(e, r["params"]["thickness"])) is not None:
        raise DobimError("CONSTRAINT", f"리빌이 유형 두께에 맞지 않는다: {why}", path="/depth")
    p = dict(r["params"], sweeps=out)
    if (why := K.row_params_error("walltype", p)) is not None:
        raise DobimError("CONSTRAINT", f"벽 유형이 올바르지 않게 된다: {why}", path="/name")
    ctx.put_el(a.type, dict(r, params=p))
    return {"type": a.type, "name": a.name, "replaced": hit, "walls": len(CWT._walls_of(ctx, a.type))}


class _TypeEntryRef(A):
    type: Id
    name: Name


@command("walltype.sweep.delete", kind="mutation", risk="write", group="model.wallsweep", summary="벽 유형의 스윕·리빌 떼기",
         args=_TypeEntryRef, since="0.31", examples=[{"type": F.WT1, "name": "걸레받이"}])
def walltype_sweep_delete(ctx, a: _TypeEntryRef):
    from dobim_core import commands_walltype as CWT
    r = CWT._type_row(ctx, a.type, "/type")
    old = list(r["params"].get("sweeps", ()))
    if not any(x["name"] == a.name for x in old):
        raise DobimError("NOT_FOUND", f"벽 유형에 그 이름의 스윕·리빌 항목이 없다: {a.name}", path="/name")
    out = [x for x in old if x["name"] != a.name]
    p = {k: v for k, v in r["params"].items() if k != "sweeps"}
    if out:
        p["sweeps"] = out
    ctx.put_el(a.type, dict(r, params=p))
    return {"type": a.type, "name": a.name, "walls": len(CWT._walls_of(ctx, a.type))}


# ---------------------------------------------------------------- 호스트를 지우거나 나눌 때
def delete_hosted(ctx, host: str) -> list:
    """벽(host)을 지울 때 그 벽의 스윕·리빌 행을 함께 지운다. 지운 id 목록."""
    gone = []
    for r in rows_of(ctx, host):
        ctx.authored(r, what="호스팅된 스윕·리빌의 삭제")
        C._delete_one(ctx, r)
        gone.append(r)
    return gone


def split_hosted(ctx, wall: str, new_wall: str) -> list:
    """벽(wall)을 둘로 나눌 때(wall.split) 그 벽의 스윕·리빌 행을 같이 나눈다: 시작 쪽 조각은 그대로 호스트가 wall 이고(끝 연장은 뗀다), 끝 쪽 조각은 새 벽의 새 행이 된다
    (시작 연장은 떼고 끝 연장을 가진다). 새 행 id 는 (원래 행, 새 벽) 에서 결정적으로 얻는다. 새 행 id 목록."""
    out = []
    for rid in rows_of(ctx, wall):
        r = ctx.st.el[rid]
        p = r["params"]
        ext = p.get("ext", [0.0, 0.0])
        w = {k: v for k, v in p.items() if k != "ext"}
        n = {k: v for k, v in p.items() if k != "ext"}
        if ext[0]:
            w["ext"] = [ext[0], 0.0]
        if ext[1]:
            n["ext"] = [0.0, ext[1]]
        n["host"] = new_wall
        n["name"] = p["name"][:62] + "-b"
        nid = ctx.det_id(f"wallsweep:split:{rid}:{new_wall}")
        ctx.put_el(rid, dict(r, params=w))
        ctx.put_el(nid, dict(r, params=n))
        out.append(nid)
    return out
