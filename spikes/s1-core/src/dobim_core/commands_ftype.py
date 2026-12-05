# SPDX-License-Identifier: MPL-2.0
"""패밀리 유형 관리 커맨드(W2 마흔아홉 번째 PR, FAM-11 후속): 유형 이름 바꾸기·삭제(쓰는 인스턴스를 다른 유형으로 바꿔 끼우기),
유형 복제·값 편집(W2 쉰한 번째 PR).

- family.type.rename  유형(ftype)의 이름을 바꾼다. 같은 패밀리의 다른 유형과 이름이 겹치면 거절한다.
                       IFC 유형 개체(IfcDoorType 등)의 Name·일람표의 유형 열·카탈로그 내보내기가 새 이름을 따른다(요소 행의 이름 하나만 바꾼다).
- family.type.delete  유형을 지운다. 쓰는 인스턴스가 있으면 거절하고, replace_with 로 같은 패밀리의 다른 유형을 주면 인스턴스를 그 유형으로
                       바꿔 끼운 뒤 지운다(인스턴스 재평가는 family.catalog.load 의 overwrite 와 같은 규칙: 새 값으로 미리 평가하고
                       호스트에 안 맞으면 아무것도 바꾸지 않고 거절한다).
- family.type.duplicate  유형을 새 이름으로 복제한다. 선택으로 매개변수 값을 덮어쓴다(Revit 유형 속성의 "복제"). 값이 원본과(또는 프로젝트의 다른 유형과)
                       같으면 거절한다: 유형 id 가 내용 주소라 값이 같은 유형은 하나이기 때문이다.
- family.type.set     기존 유형의 매개변수 값을 바꾼다(유형 id 는 그대로). 쓰는 인스턴스는 family.catalog.load 의 overwrite 와 같은 규칙으로
                       새 값으로 다시 평가하고, 호스트에 안 맞으면 아무것도 바꾸지 않고 거절한다.
- family.type.list    유형 목록과 값이 같은 유형 묶음(W2 쉰두 번째 PR). 합치기는 family.type.delete 의 replace_with 가 이미 한다(인스턴스를 옮기고 지우며 한 번의 실행 취소 단위).
모두 한 번의 실행 취소 단위다(list 는 읽기). 유형 id 는 내용 주소(레시피 해시 + 타입 값)에서 정해지지만 이름은 행의 값이라 이름을 바꿔도 id 는 그대로다.
값을 편집하면 id 는 옛 값의 내용 주소로 남으므로, 같은 값인지는 id 가 아니라 State.ftypes_by_value(지금 저장된 값의 색인)로 본다.
이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

from types import SimpleNamespace
from typing import Annotated

from pydantic import Field

from dobim_core import commands as C
from dobim_core import commands_catalog as CC
from dobim_core import commands_family as CF
from dobim_core import limits
from dobim_core.commands import A, Id, Name, PropValue, command
from dobim_core.errors import DobimError
from dobim_core.family import catalog as CAT
from dobim_core.family import evaluate as FE
from dobim_core.family.recipe import FamilyError

INSTANCES_SHOWN = 20   # delete 응답에 보이는 바꿔 끼운 인스턴스 수(개수는 count)


# ---------------------------------------------------------------- family.type.rename
class FamilyTypeRename(A):
    type: Id = Field(description="이름을 바꿀 패밀리 유형(ftype) id")
    name: Name = Field(description="새 이름(1~64자). 같은 패밀리의 다른 유형과 같을 수 없고, 앞뒤 공백·제어 문자는 둘 수 없다(유형 카탈로그가 그대로 읽는 이름)")


@command("family.type.rename", kind="mutation", risk="write", group="family",
         summary="패밀리 유형의 이름을 바꾼다(같은 패밀리의 다른 유형과 이름이 겹치면 거절). IFC 유형 Name·일람표 유형 열·카탈로그 내보내기가 새 이름을 따른다",
         args=FamilyTypeRename, since="0.49",
         examples=[{"type": CF.EXAMPLE_FTYPE, "name": "D1100 개정"}])
def family_type_rename(ctx, a: FamilyTypeRename):
    """규칙:
    - 저작 유형만(가져온 외래·분리 유형은 거절). 요소 행의 params.name 하나만 바꾼다: 유형 id·값·인스턴스 관계는 그대로
    - 같은 패밀리(family_id)에 같은 이름의 다른 유형이 있으면 CONSTRAINT(다른 패밀리끼리는 같아도 된다). 지금과 같은 이름도 CONSTRAINT
    - 이름은 유형 카탈로그가 그대로 읽는 이름이어야 한다(앞뒤 공백·제어 문자 없음)"""
    row = ctx.authored(a.type, "ftype", what="패밀리 유형 이름 바꾸기")
    p = row["params"]
    if a.name == p["name"]:
        raise DobimError("CONSTRAINT", "지금과 같은 이름이다", path="/name")
    why = CAT.name_problem(a.name)
    if why:
        raise DobimError("CONSTRAINT", f"유형 이름을 쓸 수 없다: {why}", path="/name")
    twin = [t for t in sorted(ctx.st.by_kind.get("ftype", ())) if t != a.type and ctx.st.el[t]["family_id"] == row["family_id"]
            and ctx.st.el[t]["params"]["name"] == a.name]
    if twin:
        raise DobimError("CONSTRAINT", f"같은 패밀리({row['family_id']})에 같은 이름의 유형이 이미 있다: {limits.clip_chars(a.name, 40)}", path="/name",
                         hint="다른 이름을 쓰거나 그 유형의 이름을 먼저 바꾸세요", details={"type": twin[0]})
    ctx.put_el(a.type, dict(row, params=dict(p, name=a.name)))
    return {"type": a.type, "name": a.name, "from": p["name"]}


# ---------------------------------------------------------------- family.type.delete
class FamilyTypeDelete(A):
    type: Id = Field(description="지울 패밀리 유형(ftype) id")
    replace_with: Id | None = Field(
        None, description="쓰는 인스턴스를 바꿔 끼울 같은 패밀리의 유형 id(저작 유형). 쓰는 인스턴스가 있는데 생략하면 거절한다. 인스턴스 값·위치는 그대로 두고 새 유형으로 다시 평가한다")


@command("family.type.delete", kind="mutation", risk="write", group="family",
         summary="패밀리 유형을 지운다. 쓰는 인스턴스가 있으면 거절하고, replace_with 로 같은 패밀리의 다른 유형을 주면 인스턴스를 그 유형으로 바꿔 끼운 뒤 지운다(한 번의 실행 취소 단위)",
         args=FamilyTypeDelete, since="0.49",
         examples=[{"type": CF.EXAMPLE_FTYPE}])
def family_type_delete(ctx, a: FamilyTypeDelete):
    """규칙:
    - 저작 유형만. 쓰는 인스턴스가 없으면 element.delete 와 같다(다른 도구가 붙인 외래 타입 지정이 있으면 같은 경고)
    - 쓰는 인스턴스가 있으면 replace_with 가 필요하다: 같은 패밀리(family_id)의 저작 유형이어야 하고 자기 자신일 수 없다. 인스턴스는 새 유형의 값으로
      family.catalog.load 의 overwrite 와 같은 규칙으로 다시 평가한다(레시피 제약·호스트 적합). 하나라도 받아들이지 못하면 아무것도 바꾸지 않고 거절한다
      (details.instance 가 어느 인스턴스인지 알린다). 바뀐 인스턴스 속성은 새 평가에 맞고, 새 평가에 없어진 속성은 지운다"""
    row = ctx.authored(a.type, "ftype", what="패밀리 유형 삭제")
    users = sorted(ctx.rels_in("of_type", a.type))
    target = None
    if a.replace_with is not None:
        if a.replace_with == a.type:
            raise DobimError("CONSTRAINT", "지우는 유형 자신으로는 바꿔 끼울 수 없다", path="/replace_with")
        target = ctx.authored(a.replace_with, "ftype", what="바꿔 끼울 패밀리 유형")
        if target["family_id"] != row["family_id"]:
            raise DobimError("CONSTRAINT", f"다른 패밀리의 유형이다({target['family_id']}, 지우는 유형은 {row['family_id']})", path="/replace_with")
    if users and target is None:
        raise DobimError("CONSTRAINT", f"인스턴스 {len(users)}개가 쓰는 패밀리 유형은 그대로 지울 수 없다", path="/type",
                         hint="replace_with 로 같은 패밀리의 다른 유형을 주면 인스턴스를 그 유형으로 바꿔 끼운 뒤 지운다(family.set_type 으로 하나씩 바꿔도 된다)",
                         details={"instances": users[:INSTANCES_SHOWN], "total": len(users)})
    out: dict = {}
    if users:
        tp = target["params"]
        try:
            r, _ = FE.load_recipe(tp["recipe"])
        except FamilyError as ex:
            raise CF._fam_error(ex) from None
        inst = CC._plan_overwrite(ctx, a.type, r, tp, as_tid=a.replace_with, tag=True)   # 아직 아무것도 쓰지 않는다: 하나라도 실패하면 거절
        CC._apply_instances(ctx, inst, retype=(a.type, a.replace_with))
        out["replaced"] = {"with": a.replace_with, "count": len(users), "instances": users[:INSTANCES_SHOWN]}
    gone = C.element_delete(ctx, C.IdArg(id=a.type))["deleted"]
    return {"deleted": gone, **out}


# ---------------------------------------------------------------- 유형 복제·값 편집 공통(W2 쉰한 번째 PR)
CHANGED_SHOWN = 16          # 응답에 보이는 바뀐 값 수(전체 개수는 changed_total)
VALUE_TEXT_MAX = 60         # 응답에 싣는 문자 값 길이 상한
ValuesArg = Annotated[dict[str, PropValue], Field(max_length=64)]


def _values_error(ex: FamilyError) -> DobimError:
    """레시피 검증 오류를 인자 이름(values)에 맞춘 경로로 돌려준다(레시피 경로는 /type_values/<이름>)."""
    e = CF._fam_error(ex, "유형 값")
    path = "/values" + e.path[len("/type_values"):] if e.path and e.path.startswith("/type_values") else "/values"
    return DobimError(e.code, e.message, path=path, hint=e.hint, details=e.details)


def _load_type(row: dict):
    """유형 행에 저장된 레시피(그 유형이 올라온 version 그대로)를 읽는다. 카탈로그 load 의 overwrite 와 달리 가장 높은 version 이 아니라 그 유형의 레시피다."""
    try:
        return FE.load_recipe(row["params"]["recipe"])
    except FamilyError as ex:
        raise CF._fam_error(ex) from None


def _merge_values(r, plan, old_tv: dict, values: dict) -> dict:
    """저장된 유형 값 위에 values 를 덮어 끝까지 평가한다(family.catalog.load 와 같은 검증: 매개변수 이름·종류·범위·열거·제약·형상, 문 높이 규칙).
    인스턴스 매개변수를 주거나 모르는 이름이면 거절한다. 값이 모두 그대로여도 통과한다(같은 값인지는 호출한 쪽이 본다)."""
    plain = SimpleNamespace(type_values={}, transoms=None, bays=None, cols=None)
    try:
        tv, _ = FE.resolve_values(r, {**old_tv, **values}, None)
        CF._check_type(r, plan, tv, plain)
        FE.evaluate(r, plan, tv, None, None)
    except FamilyError as ex:
        raise _values_error(ex) from None
    return tv


def _twin_type(ctx, rhash: str, tv: dict, *, skip: str | None = None) -> str | None:
    """같은 레시피·같은 값의 저작 유형 id(id 순으로 첫 번째). _content_tid 가 같은 유형으로 보는 것과 같은 기준(값 색인: 지금 저장된 값)이다. skip 은 빼고 본다."""
    twins = [t for t in ctx.st.ftypes_by_value(rhash, FE.canon(tv)) if t != skip]
    return twins[0] if twins else None


def _same_values(ctx, twin: str, what: str) -> DobimError:
    return DobimError("CONSTRAINT", f"{what}: 같은 값의 유형({limits.clip_chars(ctx.st.el[twin]['params']['name'], 40)})이 이미 있다", path="/values",
                      hint="유형 id 는 레시피·값에서 정해져 값이 같은 유형은 하나다. 값을 하나 이상 다르게 주거나, 이름만 바꾸려면 family.type.rename 을 쓰세요",
                      details={"type": twin})


def _view(v):
    return limits.clip_chars(v, VALUE_TEXT_MAX) if isinstance(v, str) else v


def _changed(old_tv: dict, tv: dict) -> tuple[dict, int]:
    """바뀐 유형 값 {이름: {from, to}}(이름 순, 상한까지)과 전체 개수."""
    keys = sorted(k for k in tv if tv[k] != old_tv.get(k))
    return {k: {"from": _view(old_tv.get(k)), "to": _view(tv[k])} for k in keys[:CHANGED_SHOWN]}, len(keys)


# ---------------------------------------------------------------- family.type.duplicate
class FamilyTypeDuplicate(A):
    type: Id = Field(description="복제할 원본 패밀리 유형(ftype) id(저작 유형)")
    name: Name = Field(description="새 유형의 이름(1~64자). 같은 패밀리의 다른 유형과 같을 수 없고(원본의 이름도 안 된다), 앞뒤 공백·제어 문자는 둘 수 없다")
    values: ValuesArg = Field(
        default_factory=dict, description="원본 위에 덮어쓸 유형 매개변수 값(이름 -> 값, 길이 mm·각도 도). 생략한 매개변수는 원본 값이다. "
                                          "family.catalog.load 와 같은 검증(이름·종류·범위·제약)을 거친다. 모두 원본과 같으면 거절한다")


@command("family.type.duplicate", kind="mutation", risk="write", group="family",
         summary="패밀리 유형을 새 이름으로 복제하고 선택으로 값을 덮어쓴다(예: 폭 900 -> 1000). 같은 패밀리에서 이름이 겹치거나 값이 같은 유형이 이미 있으면 거절. 한 번의 실행 취소 단위",
         args=FamilyTypeDuplicate, since="0.51",
         examples=[{"type": CF.EXAMPLE_FTYPE, "name": "D1100 복제", "values": {"width": 1200.0}}])
def family_type_duplicate(ctx, a: FamilyTypeDuplicate):
    """규칙:
    - 저작 유형만 복제한다(가져온 외래·분리 유형은 거절). 새 유형은 원본과 같은 레시피(그 유형이 올라온 version)를 쓴다. 인스턴스는 옮기지 않는다
    - 이름: 같은 패밀리(family_id)의 다른 유형(원본 포함)과 같으면 CONSTRAINT(family.type.rename 과 같은 규칙, 다른 패밀리끼리는 같아도 된다). 카탈로그가 읽는 이름만
    - 값: 원본의 모든 유형 값 위에 values 를 덮어 family.catalog.load 와 같은 검증을 한다. 인스턴스 매개변수·모르는 이름은 거절
    - 같은 값 거절: 새 값이 프로젝트의 어떤 저작 유형(원본 포함)과 같으면 CONSTRAINT(details.type 이 그 유형). 유형 id 는 내용 주소라 값이 같은 유형은 하나이고
      family.catalog.load 도 값이 같은 유형을 새로 만들지 않고 가리키므로(reused), 이름만 다른 별도 유형을 만들지 않는다
    - 새 유형의 id 는 family.register·카탈로그 load 가 만드는 것과 같은 내용 주소(레시피 해시 + 값)다: 처음부터 그 값으로 만든 유형과 같다"""
    src = ctx.authored(a.type, "ftype", what="패밀리 유형 복제")
    sp = src["params"]
    why = CAT.name_problem(a.name)
    if why:
        raise DobimError("CONSTRAINT", f"유형 이름을 쓸 수 없다: {why}", path="/name")
    same = CC._find_existing(ctx, src["family_id"], a.name)
    if same:
        raise DobimError("CONSTRAINT", f"같은 패밀리({src['family_id']})에 같은 이름의 유형이 이미 있다: {limits.clip_chars(a.name, 40)}", path="/name",
                         hint="다른 이름을 쓰거나 그 유형의 이름을 먼저 바꾸세요(family.type.rename)", details={"type": same[0]})
    r, plan = _load_type(src)
    tv = _merge_values(r, plan, sp["type_values"], a.values)
    twin = _twin_type(ctx, sp["recipe_hash"], tv)
    if twin is not None:
        raise _same_values(ctx, twin, "복제할 수 없다")
    tid = CF._content_tid(ctx, sp["recipe_hash"], tv)
    if tid in ctx.st.el:   # 같은 값의 저작 유형이 없는데 id 가 찼다는 것은 _content_tid 의 불변식이 깨졌다는 뜻이다
        raise DobimError("CONSTRAINT", f"새 유형 id 가 이미 쓰이고 있다: {tid}", path="/values")
    CF._make_type(ctx, tid, sp["recipe"], r, plan, tv, a.name)
    changed, total = _changed(sp["type_values"], tv)
    return {"type": tid, "name": a.name, "from": a.type, "family": src["family_id"], "changed": changed, "changed_total": total}


# ---------------------------------------------------------------- family.type.set
class FamilyTypeSet(A):
    type: Id = Field(description="값을 바꿀 패밀리 유형(ftype) id(저작 유형)")
    values: Annotated[dict[str, PropValue], Field(min_length=1, max_length=64)] = Field(
        description="바꿀 유형 매개변수 값(이름 -> 값, 길이 mm·각도 도). 주지 않은 매개변수는 그대로다. family.catalog.load 와 같은 검증(이름·종류·범위·제약)을 거친다")


@command("family.type.set", kind="mutation", risk="write", group="family",
         summary="기존 패밀리 유형의 매개변수 값을 바꾼다(유형 id 는 그대로). 쓰는 인스턴스는 새 값으로 다시 평가하고 호스트에 안 맞으면 아무것도 바꾸지 않고 거절. 한 번의 실행 취소 단위",
         args=FamilyTypeSet, since="0.51",
         examples=[{"type": CF.EXAMPLE_FTYPE, "values": {"width": 1200.0}}])
def family_type_set(ctx, a: FamilyTypeSet):
    """규칙:
    - 저작 유형만. 값은 family.catalog.load(on_exists=overwrite)가 한 유형의 값을 바꾸는 것과 같은 규칙으로 바꾼다: 유형 id·이름은 그대로,
      유형 속성은 새 평가에 맞추고(없어진 것은 지운다), 쓰는 인스턴스는 새 값으로 미리 다시 평가한다
    - 인스턴스가 하나라도 새 값을 받아들이지 못하면(레시피 제약·호스트 적합) 아무것도 바꾸지 않고 거절한다: 오류에 인스턴스 id 가 details.instance 로 붙는다
    - 값이 모두 지금과 같으면 CONSTRAINT. 새 값이 프로젝트의 다른 저작 유형과 같으면 CONSTRAINT(details.type): 값이 같은 유형이 둘이 되지 않는다
    - 결과는 처음부터 그 값으로 만든 같은 id 의 유형에 인스턴스를 배치한 것과 상태·IFC 가 같다"""
    row = ctx.authored(a.type, "ftype", what="패밀리 유형 값 편집")
    tp = row["params"]
    r, plan = _load_type(row)
    tv = _merge_values(r, plan, tp["type_values"], a.values)
    if FE.canon(tv) == FE.canon(tp["type_values"]):
        raise DobimError("CONSTRAINT", "값이 지금과 같다", path="/values", hint="바꿀 값이 있는 매개변수만 주세요")
    twin = _twin_type(ctx, tp["recipe_hash"], tv, skip=a.type)
    if twin is not None:
        raise _same_values(ctx, twin, "값을 바꿀 수 없다")
    new_tp = dict(tp, type_values=tv)
    inst = CC._plan_overwrite(ctx, a.type, r, new_tp, tag=True)   # 아직 아무것도 쓰지 않는다: 하나라도 실패하면 거절
    CC._apply_overwrite(ctx, a.type, r, plan, new_tp, inst)
    changed, total = _changed(tp["type_values"], tv)
    ids = [d for d, _, _, _ in inst]
    return {"type": a.type, "name": tp["name"], "changed": changed, "changed_total": total,
            "instances": {"count": len(ids), "ids": ids[:INSTANCES_SHOWN]}}


# ---------------------------------------------------------------- family.type.list (W2 쉰두 번째 PR)
LIST_LIMIT_MAX = 500
GROUPS_SHOWN = 20           # 응답에 보이는 같은 값 묶음 수(전체 개수는 groups_total)
GROUP_TYPES_SHOWN = 10      # 한 묶음에서 보이는 유형 id 수(전체는 total)
SAME_SHOWN = 5              # 유형 한 줄에 보이는 같은 값 유형 id 수


class FamilyTypeList(A):
    family: CF.FamilyId | None = Field(None, description="이 패밀리(레시피 id)의 유형만. 생략하면 모든 패밀리")
    duplicates: bool = Field(False, description="true 면 같은 레시피·같은 값을 가진 저작 유형이 둘 이상인 것만(이전 버그나 명시 id 로 생긴 값이 같은 유형)")
    limit: int = Field(100, ge=1, le=LIST_LIMIT_MAX, description="한 번에 돌려줄 최대 유형 수")
    cursor: str | None = Field(None, max_length=2048, description="이전 응답의 page.next_cursor")


def _value_groups(ctx, family: str | None) -> list[dict]:
    """같은 레시피·같은 값(지금 저장된 값)의 저작 유형이 둘 이상인 묶음(id 순). keep 은 값으로 유형을 찾을 때(family.place 등) 고르는 유형이다."""
    seen: set[tuple] = set()
    out = []
    for t in sorted(ctx.st.by_kind.get("ftype", ())):
        row = ctx.st.el[t]
        if row.get("origin") != "authored" or (family is not None and row["family_id"] != family):
            continue
        p = row["params"]
        key = FE.canon(p["type_values"])
        if (p["recipe_hash"], key) in seen:
            continue
        seen.add((p["recipe_hash"], key))
        twins = ctx.st.ftypes_by_value(p["recipe_hash"], key)
        if len(twins) > 1:
            out.append({"family": row["family_id"], "types": twins, "keep": CF._pick_twin(ctx, p["recipe_hash"], key, twins)})
    return out


@command("family.type.list", kind="query", risk="read", group="family",
         summary="패밀리 유형 목록(이름·패밀리·쓰는 인스턴스 수)과 값이 같은 유형 묶음(duplicates). 합치려면 family.type.delete 의 replace_with 를 쓴다",
         args=FamilyTypeList, idempotent=True, since="0.52", examples=[{}, {"family": "door.single", "duplicates": True}])
def family_type_list(ctx, a: FamilyTypeList):
    """규칙:
    - 패밀리·유형 id 순. 항목 = {id, name, family, origin, version(레시피), instances(쓰는 인스턴스 수), same_values(같은 레시피·같은 값의 다른 저작 유형 id)}
    - groups = 같은 레시피·같은 **지금 값**의 저작 유형이 둘 이상인 묶음(값 편집으로 id 가 어긋나도 지금 값으로 본다): {family, types, keep, merge}.
      keep 은 값으로 유형을 찾을 때(family.place type_values·카탈로그 load 의 reused) 고르는 유형이다(내용 주소 id 가 있으면 그것, 없으면 가장 작은 id).
      merge 는 나머지를 keep 으로 합치는 family.type.delete 인자다(인스턴스를 옮기고 지우며 한 번의 실행 취소 단위: 108절)
    - 가져온(외래·분리) 유형은 값 비교에서 빼고 그대로 나열한다(origin)"""
    groups = _value_groups(ctx, a.family)
    twin_of = {t: [x for x in g["types"] if x != t] for g in groups for t in g["types"]}
    ids = [t for t in sorted(ctx.st.by_kind.get("ftype", ()), key=lambda t: (ctx.st.el[t]["family_id"], t))
           if (a.family is None or ctx.st.el[t]["family_id"] == a.family) and (not a.duplicates or t in twin_of)]
    after = C._dec_cursor(a.cursor, "pair")   # 키셋 커서: 마지막으로 읽은 (패밀리, id)
    keys = [[ctx.st.el[t]["family_id"], t] for t in ids]
    start = 0 if after is None else next((k for k, n in enumerate(keys) if n > after), len(keys))
    rows = []
    for t in ids[start:start + a.limit]:
        row = ctx.st.el[t]
        it = {"id": t, "name": limits.clip_chars(row["params"]["name"], 64), "family": row["family_id"], "origin": row["origin"],
              "version": row["params"].get("recipe", {}).get("version"), "instances": len(ctx.rels_in("of_type", t))}
        if t in twin_of:
            it["same_values"] = twin_of[t][:SAME_SHOWN]
        rows.append(it)
    gout = [{"family": g["family"], "types": g["types"][:GROUP_TYPES_SHOWN], "total": len(g["types"]), "keep": g["keep"],
             "merge": [{"type": x, "replace_with": g["keep"]} for x in g["types"] if x != g["keep"]][:GROUP_TYPES_SHOWN]} for g in groups[:GROUPS_SHOWN]]
    base = {"groups": gout, "groups_total": len(groups)}
    items, cut = C._fit(rows, base=base, cursor_of=lambda k: C._enc_cursor(keys[start + k]))
    more = start + len(items) < len(ids)
    return {**base, "items": items, "page": C._page(C._enc_cursor(keys[start + len(items) - 1]) if more and items else None, len(ids), cut)}
