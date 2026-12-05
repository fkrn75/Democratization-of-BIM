# SPDX-License-Identifier: MPL-2.0
"""패밀리 유형 관리 커맨드(W2 마흔아홉 번째 PR, FAM-11 후속): 유형 이름 바꾸기·삭제(쓰는 인스턴스를 다른 유형으로 바꿔 끼우기).

- family.type.rename  유형(ftype)의 이름을 바꾼다. 같은 패밀리의 다른 유형과 이름이 겹치면 거절한다.
                       IFC 유형 개체(IfcDoorType 등)의 Name·일람표의 유형 열·카탈로그 내보내기가 새 이름을 따른다(요소 행의 이름 하나만 바꾼다).
- family.type.delete  유형을 지운다. 쓰는 인스턴스가 있으면 거절하고, replace_with 로 같은 패밀리의 다른 유형을 주면 인스턴스를 그 유형으로
                       바꿔 끼운 뒤 지운다(인스턴스 재평가는 family.catalog.load 의 overwrite 와 같은 규칙: 새 값으로 미리 평가하고
                       호스트에 안 맞으면 아무것도 바꾸지 않고 거절한다).
둘 다 한 번의 실행 취소 단위다. 유형 id 는 내용 주소(레시피 해시 + 타입 값)에서 정해지지만 이름은 행의 값이라 이름을 바꿔도 id 는 그대로다.
이 모듈은 ifcopenshell 을 import 하지 않는다.
"""
from __future__ import annotations

from pydantic import Field

from dobim_core import commands as C
from dobim_core import commands_catalog as CC
from dobim_core import commands_family as CF
from dobim_core import limits
from dobim_core.commands import A, Id, Name, command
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
