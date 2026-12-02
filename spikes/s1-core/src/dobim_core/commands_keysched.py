# SPDX-License-Identifier: MPL-2.0
"""키 일람표 커맨드 (W2 서른아홉 번째 PR, DOC-11).

- schedule.key.create / delete / list  "키 이름 -> 여러 속성 값" 행으로 된 표(대상 범주: 실·벽·문·바닥). 열은 요소의 속성셋.속성이다.
- schedule.key.row.add / set / delete  키 행. 값을 바꾸면 그 키를 쓴 요소가 같은 트랜잭션에서 모두 바뀐다.
- schedule.key.assign                  요소(들)에 키를 지정(또는 해제). 지정하면 그 키 행의 값이 요소 속성으로 한꺼번에 들어간다.
- schedule.key.sync                    병합·가져오기·되돌리기 뒤 어긋난 요소를 키 행 값으로 다시 맞추고 없어진 요소의 지정을 뺀다.
저장 규약·검사 규칙·엔진 훅은 keyscheds.py. 요소 속성은 기존 속성 쓰기 경로(pset.set·pset.delete)를 그대로 불러 쓰므로 그 명령의 검사(프로젝트 매개변수 형식·종류 제한 등)가
모두 적용되고, 하나라도 실패하면 명령 전체가 되돌아간다(원자적). 이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import AfterValidator, Field, ValidationError, model_validator

from dobim_core import commands as C
from dobim_core import fixture as F
from dobim_core import keyscheds as KS
from dobim_core import kinds as K
from dobim_core.commands import A, Id, PropValue, command, row
from dobim_core.errors import DobimError

UPDATED_SHOWN = 50   # 응답에 싣는 갱신 항목 수(전체 개수는 따로)
ELEMS_SHOWN = 100    # schedule.key.list 가 키 지정 요소를 보여 줄 수 있는 최대 수
KCategory = Literal["rooms", "walls", "doors", "floors"]
KName = Annotated[str, Field(min_length=1, max_length=KS.NAME_MAX, description="키 일람표 이름(앞뒤 공백·제어 문자 없음, 40자 이하, 일람표마다 유일)"), AfterValidator(C._text_ok)]
KKey = Annotated[str, Field(min_length=1, max_length=KS.KEY_MAX, description="키 값·키 열·열 이름(앞뒤 공백·제어 문자 없음, 24자 이하)"), AfterValidator(C._text_ok)]
KPset = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,39}$", description="열이 정하는 속성셋 이름(영문으로 시작, 40자 이하)")]
KProp = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,39}$", description='열이 정하는 속성 이름(영문으로 시작, 40자 이하). "id" 는 예약'),
                  AfterValidator(lambda s: C._prop_name_ok(s))]


# ================================================================ 도움
def _entry(ctx, name: str):
    idx = KS.index_of(ctx.st)
    if name not in idx:
        raise DobimError("NOT_FOUND", f"키 일람표가 없다: {name}", path="/name", hint="schedule.key.list 로 확인하세요")
    return idx[name]


def _checked(p: dict) -> dict:
    why = K.row_params_error("keysched", p)
    if why:
        raise DobimError("CONSTRAINT", f"키 일람표가 올바르지 않다: {why}", path="/name")
    return p


def _put(ctx, sid: str, p: dict) -> None:
    ctx.put_el(sid, dict(ctx.st.el[sid], params=_checked(p)))


def _fmt(v) -> str:
    return "(빈칸)" if v is None else repr(v)


def _row_or_raise(p: dict, key: str) -> dict:
    r = KS.row_of(p, key)
    if r is None:
        raise DobimError("NOT_FOUND", f"키 일람표 {p['name']} 에 키가 없다: {key}", path="/key", hint="schedule.key.list 로 키를 확인하세요",
                         details={"keys": [x["key"] for x in p["rows"]][:30]})
    return r


def _col_index(p: dict, name: str, path: str = "/values") -> int:
    for i, c in enumerate(p["columns"]):
        if c["name"] == name:
            return i
    raise DobimError("NOT_FOUND", f"키 일람표 {p['name']} 에 열이 없다: {name}", path=path, hint=f"열: {', '.join(c['name'] for c in p['columns'])}")


def _pparam_check(ctx, cols: list, category: str, values: list) -> None:
    """열이 프로젝트 매개변수(DATA-03)가 정의된 속성이면 대상 요소 종류·값 형식이 정의와 맞아야 한다(pset.set 이 거절할 값을 키 행에 두지 않는다)."""
    kind = KS.CATEGORIES[category]
    for c, v in zip(cols, values):
        d = C.pparam_of(ctx.st, c["pset"], c["prop"])
        if d is None:
            continue
        if kind not in d["kinds"]:
            raise DobimError("CONSTRAINT", f"프로젝트 매개변수 {c['pset']}.{c['prop']} 는 {', '.join(d['kinds'])} 에만 쓴다(대상 범주 {category} = {kind})", path="/columns",
                             hint="param.define 으로 묶을 종류를 바꾸세요")
        if v is not None and not K.pparam_value_ok(d["type"], v):
            raise DobimError("CONSTRAINT", f"프로젝트 매개변수 {c['pset']}.{c['prop']} 의 형식은 {d['type']} 다: 값 {_fmt(v)}", path="/values")


def _values_list(ctx, p: dict, values: dict, base: list | None = None, clear=()) -> list:
    """{열 이름: 값} -> 열 순서의 값 목록(없는 열은 base 값 또는 빈칸). 값은 열 형식으로 바꾼다. clear 의 열은 빈칸."""
    out = list(base) if base is not None else [None] * len(p["columns"])
    for n, v in values.items():
        i = _col_index(p, n)
        out[i] = KS.coerce(p["columns"][i]["type"], v, what=f"열 {n} 의 값")
    for n in clear:
        out[_col_index(p, n, "/clear")] = None
    _pparam_check(ctx, p["columns"], p["category"], out)
    return out


def _current(ctx, eid: str, c: dict):
    return (ctx.psets(eid).get(c["pset"], {})).get(c["prop"])


def _write(ctx, p: dict, key: str, eid: str, c: dict, v) -> bool:
    """요소 속성 하나를 기존 속성 쓰기 경로(pset.set·pset.delete)로 쓴다. 실패는 키 문맥을 붙여 그대로 올린다(트랜잭션 전체가 되돌아간다)."""
    where = {"schedule": p["name"], "key": key, "element": eid, "property": f"{c['pset']}.{c['prop']}", "value": v}
    try:
        if v is None:
            return C.pset_delete(ctx, C.PsetDelete(id=eid, pset=c["pset"], prop=c["prop"]))["changed"]
        return C.pset_set(ctx, C.PsetSet(id=eid, pset=c["pset"], prop=c["prop"], value=v))["changed"]
    except ValidationError as ex:
        raise DobimError("CONSTRAINT", f"키 일람표 {p['name']} 의 키 {key} 값 {_fmt(v)} 을 {c['pset']}.{c['prop']} 에 쓸 수 없다({eid}): {ex.errors()[0]['msg']}", path="/values", details=where) from None
    except DobimError as ex:
        raise DobimError(ex.code, f"키 일람표 {p['name']} 의 키 {key} 값 {_fmt(v)} 을 {c['pset']}.{c['prop']} 에 쓸 수 없다({eid}): {ex.message}", path=ex.path or "/values",
                         hint=ex.hint, details={**ex.details, **where}) from None


def _apply(ctx, p: dict, key: str, eids, only=None) -> list:
    """키 행의 값을 요소들에 맞춘다(다른 열만, 순서: 요소 id -> 열 순). only 가 있으면 그 열 번호만. 바꾼 항목 목록."""
    vals = _row_or_raise(p, key)["values"]
    out = []
    for eid in sorted(eids):
        for i, (c, v) in enumerate(zip(p["columns"], vals)):
            if only is not None and i not in only:
                continue
            cur = _current(ctx, eid, c)
            if KS.same(cur, v):
                continue
            _write(ctx, p, key, eid, c, v)
            out.append({"id": eid, "property": f"{c['pset']}.{c['prop']}", "from": cur, "to": v})
    return out


def _shown(updated: list) -> dict:
    return {"updated": updated[:UPDATED_SHOWN], "updated_count": len(updated)}


def _members(p: dict, key: str) -> list:
    return list(p.get("assign", {}).get(key, ()))


def _assign_dict(p: dict) -> dict:
    return {k: list(v) for k, v in p.get("assign", {}).items()}


# ================================================================ 만들기·지우기
class KsColumn(A):
    name: KKey = Field(description="열 이름(표시용, 일람표 안에서 유일, 키 열 이름과 달라야 한다)")
    pset: KPset
    prop: KProp
    type: Literal["text", "number", "bool"] = Field(description="값 형식: text = 문자(32자 이하), number = 수(정수 또는 소수), bool = 참·거짓")


class KsRowIn(A):
    key: KKey
    values: dict[KKey, PropValue] = Field(default_factory=dict, description="{열 이름: 값}. 적지 않은 열은 빈칸(키를 지정한 요소에서 그 속성은 없다)")


class KsCreate(A):
    name: KName
    category: KCategory = Field(description="대상 범주: rooms = 실(space), walls = 벽, doors = 문, floors = 바닥(슬래브). 이 범주의 요소에만 키를 지정한다")
    key_field: KKey = Field(description="키 열 이름(표의 첫 열 이름, 예: '마감 키')")
    columns: list[KsColumn] = Field(min_length=1, max_length=KS.COLS_MAX, description="키가 정하는 요소 속성 열(최대 6개). 속성셋.속성이 겹치면 안 된다")
    rows: list[KsRowIn] = Field(default_factory=list, max_length=KS.ROWS_MAX, description="처음 키 행(나중에 schedule.key.row.add 로 더할 수 있다, 최대 24개)")


@command("schedule.key.create", kind="mutation", risk="write", group="model.keysched",
         summary="키 일람표를 만든다(대상 범주 + 키 열 이름 + 요소 속성 열 + 키 행). 요소에 키를 지정하면 그 키 행의 값이 요소 속성으로 한꺼번에 들어간다",
         args=KsCreate, since="0.39",
         examples=[{"name": "실 마감", "category": "rooms", "key_field": "마감 키",
                    "columns": [{"name": "바닥", "pset": "Pset_SpaceCoveringRequirements", "prop": "FloorCovering", "type": "text"},
                                {"name": "벽", "pset": "Pset_SpaceCoveringRequirements", "prop": "WallCovering", "type": "text"}],
                    "rows": [{"key": "A", "values": {"바닥": "타일", "벽": "도장"}}]}])
def schedule_key_create(ctx, a: KsCreate):
    st = ctx.st
    idx = KS.index_of(st)
    if a.name in idx:
        raise DobimError("CONSTRAINT", f"같은 이름의 키 일람표가 있다: {a.name}", path="/name", hint="다른 이름을 쓰거나 schedule.key.delete 로 지우세요")
    if len(idx) >= KS.KEYSCHEDS_MAX:
        raise DobimError("CONSTRAINT", f"키 일람표는 {KS.KEYSCHEDS_MAX}개까지다", path="/name")
    cols = [{"name": c.name, "pset": c.pset, "prop": c.prop, "type": c.type} for c in a.columns]
    p = {"name": a.name, "category": a.category, "key_field": a.key_field, "columns": cols, "rows": []}
    why = KS.params_error(p)   # 열 이름·속성 중복·예약 속성셋을 행 검사보다 먼저 알린다
    if why:
        raise DobimError("CONSTRAINT", f"키 일람표가 올바르지 않다: {why}", path="/columns", hint="열 이름과 속성셋.속성이 겹치지 않아야 하고, DoBIM_Intent·DoBIM_Defs 는 쓸 수 없다")
    if len({r.key for r in a.rows}) != len(a.rows):
        raise DobimError("CONSTRAINT", "같은 키가 겹쳐 있다", path="/rows")
    rows = []
    for r in sorted(a.rows, key=lambda r: r.key):
        rows.append({"key": r.key, "values": _values_list(ctx, p, r.values)})
    if not a.rows:   # 열만 있어도 속성 정의 충돌은 알린다
        _pparam_check(ctx, cols, a.category, [None] * len(cols))
    p["rows"] = rows
    sid = C._det_id("keysched", a.name)
    if sid in st.el:
        raise DobimError("CONSTRAINT", f"이미 있는 id 다: {sid}", path="/name")
    if ctx.external_def(sid):
        ctx.warn("가져온 파일에 이 이름의 키 일람표 정의가 되살려지지 않은 채 남아 있다: 새 정의가 그 속성을 덮어쓴다")
    ctx.put_el(sid, row("keysched", "", "key.schedule", _checked(p)))
    return {"id": sid, "name": a.name, "category": a.category, "columns": [c["name"] for c in cols], "rows": len(rows)}


class KsDelete(A):
    name: KName
    release: bool = Field(False, description="참이면 키를 지정한 요소의 지정을 풀고(요소는 지금 속성 값을 그대로 유지한다) 지운다. 거짓이면 지정한 요소가 있는 일람표는 지우지 않는다")


@command("schedule.key.delete", kind="mutation", risk="write", group="model.keysched",
         summary="키 일람표를 지운다. 키를 지정한 요소가 있으면 release 로 지정을 풀 때만 지운다(요소는 지금 속성 값을 유지한다)",
         args=KsDelete, since="0.39", examples=[{"name": "실 마감"}])
def schedule_key_delete(ctx, a: KsDelete):
    sid, p = _entry(ctx, a.name)
    n = KS.total_assigned(p)
    if n and not a.release:
        raise DobimError("KEYSCHED_IN_USE", f"키를 지정한 요소 {n}개가 있는 키 일람표는 지울 수 없다: {a.name}", path="/name",
                         hint="release: true 로 지정을 풀고(요소는 지금 속성 값을 유지) 지우거나, schedule.key.assign 의 key 를 null 로 하나씩 해제하세요",
                         details={"assigned": n, "keys": sorted(p["assign"])[:30]})
    ctx.put_el(sid, None)
    return {"deleted": [sid], "name": a.name, "released": n}


# ================================================================ 키 행
class KsRowAdd(A):
    name: KName
    key: KKey
    values: dict[KKey, PropValue] = Field(default_factory=dict, description="{열 이름: 값}. 적지 않은 열은 빈칸")


@command("schedule.key.row.add", kind="mutation", risk="write", group="model.keysched",
         summary="키 일람표에 키 행을 더한다(키는 유일, 최대 24개). 아직 지정한 요소가 없어 요소는 바뀌지 않는다",
         args=KsRowAdd, since="0.39", examples=[{"name": "실 마감", "key": "B", "values": {"바닥": "카펫", "벽": "벽지"}}])
def schedule_key_row_add(ctx, a: KsRowAdd):
    sid, p = _entry(ctx, a.name)
    if KS.row_of(p, a.key) is not None:
        raise DobimError("CONSTRAINT", f"이미 있는 키다: {a.key}", path="/key", hint="schedule.key.row.set 으로 값을 바꾸세요")
    if len(p["rows"]) >= KS.ROWS_MAX:
        raise DobimError("CONSTRAINT", f"키 행은 {KS.ROWS_MAX}개까지다", path="/key")
    vals = _values_list(ctx, p, a.values)
    rows = sorted([*p["rows"], {"key": a.key, "values": vals}], key=lambda r: r["key"])
    _put(ctx, sid, {**p, "rows": rows})
    return {"id": sid, "name": a.name, "key": a.key, "rows": len(rows)}


class KsRowSet(A):
    name: KName
    key: KKey
    values: dict[KKey, PropValue] = Field(default_factory=dict, description="바꿀 {열 이름: 값}")
    clear: list[KKey] = Field(default_factory=list, max_length=KS.COLS_MAX, description="빈칸으로 만들 열 이름(null 대신: 이 키를 지정한 요소에서 그 속성이 없어진다)")

    @model_validator(mode="after")
    def _any(self):
        if not self.values and not self.clear:
            raise ValueError("바꿀 값이 하나도 없다")
        if set(self.values) & set(self.clear):
            raise ValueError("values 와 clear 에 같은 열이 있다")
        return self


@command("schedule.key.row.set", kind="mutation", risk="write", group="model.keysched",
         summary="키 행의 값을 바꾼다. 그 키를 지정한 요소가 모두 같은 트랜잭션에서 바뀐다(하나라도 실패하면 아무것도 바꾸지 않는다)",
         args=KsRowSet, since="0.39", examples=[{"name": "실 마감", "key": "A", "values": {"바닥": "석재"}}])
def schedule_key_row_set(ctx, a: KsRowSet):
    sid, p = _entry(ctx, a.name)
    r = _row_or_raise(p, a.key)
    vals = _values_list(ctx, p, a.values, base=r["values"], clear=a.clear)
    changed = {i for i, (x, y) in enumerate(zip(r["values"], vals)) if not KS.same(x, y)}
    q = {**p, "rows": [{"key": a.key, "values": vals} if x["key"] == a.key else x for x in p["rows"]]}
    _put(ctx, sid, q)
    updated = _apply(ctx, q, a.key, _members(q, a.key), only=changed)
    return {"id": sid, "name": a.name, "key": a.key, "changed": [p["columns"][i]["name"] for i in sorted(changed)], "assigned": len(_members(q, a.key)), **_shown(updated)}


class KsRowDelete(A):
    name: KName
    key: KKey
    release: bool = Field(False, description="참이면 이 키를 지정한 요소의 지정을 풀고(요소는 지금 속성 값을 유지한다) 지운다. 거짓이면 지정한 요소가 있는 키는 지우지 않는다")


@command("schedule.key.row.delete", kind="mutation", risk="write", group="model.keysched",
         summary="키 행을 지운다. 그 키를 지정한 요소가 있으면 release 로 지정을 풀 때만 지운다(요소는 지금 속성 값을 유지한다)",
         args=KsRowDelete, since="0.39", examples=[{"name": "실 마감", "key": "A"}])
def schedule_key_row_delete(ctx, a: KsRowDelete):
    sid, p = _entry(ctx, a.name)
    _row_or_raise(p, a.key)
    mem = _members(p, a.key)
    if mem and not a.release:
        raise DobimError("KEYSCHED_IN_USE", f"요소 {len(mem)}개가 지정한 키는 지울 수 없다: {a.key}", path="/key",
                         hint="release: true 로 지정을 풀고(요소는 지금 속성 값을 유지) 지우거나, schedule.key.assign 으로 다른 키를 지정하세요",
                         details={"assigned": len(mem), "elements": mem[:20]})
    asg = _assign_dict(p)
    asg.pop(a.key, None)
    q = KS.with_assign({**p, "rows": [x for x in p["rows"] if x["key"] != a.key]}, asg)
    _put(ctx, sid, q)
    return {"id": sid, "name": a.name, "key": a.key, "rows": len(q["rows"]), "released": len(mem)}


# ================================================================ 키 지정
class KsAssign(A):
    name: KName
    ids: list[Id] = Field(min_length=1, max_length=100, description="키를 지정(또는 해제)할 요소(대상 범주의 저작 요소, 중복 없음)")
    key: KKey | None = Field(description="지정할 키. null 이면 해제한다(요소는 지금 속성 값을 그대로 유지하고 다시 직접 바꿀 수 있다)")

    @model_validator(mode="after")
    def _uniq(self):
        if len(set(self.ids)) != len(self.ids):
            raise ValueError("ids 에 같은 요소가 겹쳐 있다")
        return self


@command("schedule.key.assign", kind="mutation", risk="write", group="model.keysched",
         summary="요소에 키를 지정한다: 그 키 행의 값이 요소 속성으로 한꺼번에 들어가고 이후 그 속성은 직접 바꿀 수 없다(KEYSCHED_BOUND). key 가 null 이면 해제한다",
         args=KsAssign, since="0.39", examples=[{"name": "실 마감", "ids": [F.SP1], "key": "A"}])
def schedule_key_assign(ctx, a: KsAssign):
    sid, p = _entry(ctx, a.name)
    cat = p["category"]
    for i, eid in enumerate(a.ids):   # 요소 검사: 있고, 대상 범주에 들고, 저작 요소
        r = ctx.row(eid)
        if not KS.in_category(r, cat):
            raise DobimError("CONSTRAINT", f"{a.name} 의 대상 범주({cat})가 아닌 요소다: {eid}({r['kind']})", path=f"/ids/{i}", hint="schedule.key.list 로 대상 범주를 확인하세요")
        ctx._frozen_check(eid, r, "키 일람표 지정")
    asg = _assign_dict(p)
    prev = {x: k for k, ids in asg.items() for x in ids}
    for ids in asg.values():
        ids[:] = [x for x in ids if x not in a.ids]
    if a.key is None:
        released = [x for x in a.ids if x in prev]
        _put(ctx, sid, KS.with_assign(p, asg))
        return {"id": sid, "name": a.name, "key": None, "released": len(released), "assigned": KS.total_assigned(KS.with_assign(p, asg)), "updated": [], "updated_count": 0}
    _row_or_raise(p, a.key)
    props = {(c["pset"], c["prop"]) for c in p["columns"]}
    for n2, (_s2, p2) in sorted(KS.index_of(ctx.st).items()):   # 한 요소의 같은 속성을 정하는 키 일람표는 하나다
        if n2 == a.name or "assign" not in p2:
            continue
        inv2 = KS.inverse(p2)
        shared = sorted(f"{c['pset']}.{c['prop']}" for c in p2["columns"] if (c["pset"], c["prop"]) in props)
        hit = next((x for x in a.ids if x in inv2), None) if shared else None
        if hit is not None:
            raise DobimError("KEYSCHED_BOUND", f"요소 {hit} 의 {shared[0]} 는 이미 키 일람표 {n2} 의 키 {inv2[hit]} 가 정한다", path="/ids",
                             hint="그 일람표에서 schedule.key.assign 의 key 를 null 로 해제한 뒤 지정하세요",
                             details={"schedule": n2, "key": inv2[hit], "element": hit, "property": shared[0]})
    asg.setdefault(a.key, []).extend(a.ids)
    if sum(len(v) for v in asg.values()) > KS.ASSIGN_MAX:
        raise DobimError("CONSTRAINT", f"한 키 일람표에 키를 지정할 수 있는 요소는 {KS.ASSIGN_MAX}개까지다", path="/ids", hint="키 일람표를 나눠 만드세요")
    q = KS.with_assign(p, asg)
    _put(ctx, sid, q)
    updated = _apply(ctx, q, a.key, a.ids)
    moved = sorted({x for x in a.ids if prev.get(x) not in (None, a.key)})
    return {"id": sid, "name": a.name, "key": a.key, "assigned": KS.total_assigned(q), "moved": moved, **_shown(updated)}


# ================================================================ 맞추기
def _prune(ctx, p: dict) -> tuple:
    """없어졌거나 대상 범주가 아니게 된 요소의 지정을 뺀다(병합·가져오기 뒤에만 생긴다: 요소를 지우는 명령은 지정도 뺀다). (새 params, 뺀 요소 목록)."""
    st = ctx.st
    gone = []
    asg = {}
    for k, ids in p.get("assign", {}).items():
        keep = [x for x in ids if x in st.el and KS.in_category(st.el[x], p["category"])]
        gone += [x for x in ids if x not in keep]
        asg[k] = keep
    return (KS.with_assign(p, asg) if gone else p), gone


class KsSync(A):
    name: KName | None = Field(None, description="이 일람표만. 생략하면 전부")


@command("schedule.key.sync", kind="mutation", risk="write", group="model.keysched",
         summary="키를 지정한 요소의 속성을 키 행 값으로 다시 맞춘다. 병합·가져오기·되돌리기 뒤 어긋난 요소(schedule.key.list 의 differs)를 고치고, 없어진 요소의 지정을 뺀다",
         args=KsSync, since="0.39", examples=[{}])
def schedule_key_sync(ctx, a: KsSync):
    if a.name is not None:
        _entry(ctx, a.name)
    updated, pruned = [], []
    for n, (sid, p0) in sorted(KS.index_of(ctx.st).items()):
        if a.name is not None and n != a.name:
            continue
        p, gone = _prune(ctx, p0)
        if gone:
            _put(ctx, sid, p)
            pruned += gone
        for k in sorted(p.get("assign", {})):
            updated += _apply(ctx, p, k, p["assign"][k])
    return {**_shown(updated), "pruned": pruned[:UPDATED_SHOWN], "pruned_count": len(pruned)}


# ================================================================ 목록
class KsList(A):
    name: KName | None = Field(None, description="이 이름의 일람표만")
    elements: bool = Field(False, description="참이면 키를 지정한 요소와 상태(ok·differs·orphan)를 보인다(일람표마다 100개까지)")
    limit: int = Field(50, ge=1, le=KS.KEYSCHEDS_MAX, description="최대 개수. 응답 크기 상한에 걸리면 이보다 적게 돌려주고 page.truncated 로 알린다")
    cursor: str | None = Field(None, max_length=2048, description="이전 응답의 page.next_cursor")


def _status(ctx, p: dict, key: str, eid: str) -> dict:
    st = ctx.st
    it = {"id": eid, "key": key}
    r = st.el.get(eid)
    if r is None or not KS.in_category(r, p["category"]):
        it["status"] = "orphan"   # 요소가 없다(병합·가져오기 뒤): schedule.key.sync 가 뺀다
        return it
    bad = [f"{c['pset']}.{c['prop']}" for c, v in zip(p["columns"], _row_or_raise(p, key)["values"]) if not KS.same(_current(ctx, eid, c), v)]
    it["status"] = "differs" if bad else "ok"   # differs = 키 행 값과 다르다: schedule.key.sync 가 다시 맞춘다
    if bad:
        it["differs"] = bad
    return it


@command("schedule.key.list", kind="query", risk="read", group="model.keysched",
         summary="키 일람표 목록(이름 순): 대상 범주·키 열·열 정의·키 행(값·지정한 요소 수)·지정 수와 어긋난 수. elements 로 지정한 요소와 상태(ok·differs·orphan)",
         args=KsList, idempotent=True, since="0.39", examples=[{}, {"elements": True}])
def schedule_key_list(ctx, a: KsList):
    idx = KS.index_of(ctx.st)
    names = [n for n in sorted(idx) if a.name is None or n == a.name]
    after = C._dec_cursor(a.cursor, "name")
    start = 0 if after is None else next((k for k, n in enumerate(names) if n > after), len(names))
    window = names[start:start + a.limit]
    items = []
    for n in window:
        sid, p = idx[n]
        asg = p.get("assign", {})
        it = {"id": sid, "name": n, "category": p["category"], "key_field": p["key_field"],
              "columns": [{"name": c["name"], "property": f"{c['pset']}.{c['prop']}", "type": c["type"]} for c in p["columns"]],
              "rows": [{"key": r["key"], "values": dict(zip((c["name"] for c in p["columns"]), r["values"])), "used": len(asg.get(r["key"], ()))} for r in p["rows"]],
              "assigned": KS.total_assigned(p)}
        stats = {"ok": 0, "differs": 0, "orphan": 0}
        shown = []
        for k in sorted(asg):
            for eid in asg[k]:
                s = _status(ctx, p, k, eid)
                stats[s["status"]] += 1
                if a.elements and len(shown) < ELEMS_SHOWN:
                    shown.append(s)
        it["status"] = stats
        if a.elements:
            it["elements"] = shown
        items.append(it)
    out, cut = C._fit(items, cursor_of=lambda k: C._enc_cursor(window[k]))
    more = start + len(out) < len(names)
    return {"items": out, "page": C._page(C._enc_cursor(window[len(out) - 1]) if more and out else None, len(names), cut)}
