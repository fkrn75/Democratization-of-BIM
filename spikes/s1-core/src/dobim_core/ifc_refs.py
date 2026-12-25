# SPDX-License-Identifier: MPL-2.0
"""스키마가 정한 참조의 모양(클래스별 속성표)과 요소 하나의 온전함 판정. ifcopenshell 만 쓴다(엔진·커맨드를 모른다: krules 도 쓴다).
파일 전체를 훑는 쪽은 ifc_integrity 다."""
from __future__ import annotations

import ifcopenshell
import ifcopenshell.ifcopenshell_wrapper as W

# 정상 내보내기가 비워 두는 필수 속성 (클래스, 속성). 그 클래스와 하위 클래스의 **빈 값**만 결함으로 세지 않는다(다른 종류를 가리키면 센다).
# 근거(Revit 의 IFC 내보내기가 이렇게 쓰고, 읽는 쪽이 빈 값을 견딘다. baseline.md 168.3):
EMPTY_OK = (
    ("IfcCurveBoundedPlane", "InnerBoundaries"),           # ifcopenshell 의 작성기(api.geometry.add_representation)도 바깥 경계만 쓴다. 코어는 읽지 않는다
    ("IfcRelSpaceBoundary", "RelatedBuildingElement"),     # 코어는 공간 경계를 읽지 않는다. remove_boundary 는 ConnectionGeometry·OwnerHistory 만 읽는다
    ("IfcSpace", "CompositionType"),                       # IFC2x3 필수·IFC4 선택. 코어는 읽지 않고 2x3 -> 4 이전기는 빈 값에 기본값을 넣는다
    ("IfcSpace", "InteriorOrExteriorSpace"),               # 위와 같다
)


def _entity_names(ty, out: set) -> None:
    """속성 형(묶음·선택·형 선언 포함)이 받을 수 있는 엔티티 선언 이름을 out 에 모은다."""
    while isinstance(ty, W.aggregation_type):
        ty = ty.type_of_element()
    if isinstance(ty, W.named_type):
        ty = ty.declared_type()
    if not isinstance(ty, W.declaration):
        return
    if ty.as_entity():
        out.add(ty.name())
    elif ty.as_select_type():
        for x in ty.as_select_type().select_list():
            _entity_names(x, out)
    elif ty.as_type_declaration():
        _entity_names(ty.as_type_declaration().declared_type(), out)


class RefClass:
    """한 엔티티 클래스의 훑을 속성과 상위 클래스 이름."""

    def __init__(self, schema, name: str):
        e = schema.declaration_by_name(name).as_entity()
        self.name = e.name()
        chain, x = [], e
        while x is not None:
            chain.append(x.name())
            x = x.supertype()
        self.chain = frozenset(chain)
        self.rooted = "IfcRoot" in self.chain
        self.folded = "IfcProduct" in self.chain or "IfcTypeObject" in self.chain
        derived = e.derived()
        self.attrs: list[tuple] = []   # (자리, 이름, 선택 속성인가, 받는 엔티티 이름들(값 속성이면 빈 집합), 목록의 최소 개수, 겹치면 안 되는 객체 목록인가)
        for i, a in enumerate(e.all_attributes()):
            if derived[i] or a.name() in ("OwnerHistory", "GlobalId"):
                continue
            names: set = set()
            ty = a.type_of_attribute()
            _entity_names(ty, names)
            low = ty.bound1() if isinstance(ty, W.aggregation_type) else 0
            unique = bool(names) and isinstance(ty, W.aggregation_type) and ty.type_of_aggregation_string() == "set"
            optional = a.optional() or any(c in self.chain and a.name() == n for c, n in EMPTY_OK)
            self.attrs.append((i, a.name(), optional, frozenset(names), low, unique))


ANGLE_MAX = 400.0    # 회전 돌출 각의 상한: 어떤 각 단위(라디안·도·그라드)로도 한 바퀴를 넘는 값
RADIUS_MAX = 1.0e8   # 원·타원 반지름의 상한(프로젝트 단위, mm 면 100km). 넘으면 커널의 분할이 끝나지 않는다
_SIZES = (("Angle", ANGLE_MAX), ("Radius", RADIUS_MAX), ("SemiAxis1", RADIUS_MAX), ("SemiAxis2", RADIUS_MAX))


def _absurd(inst) -> bool:
    """형상 커널이 끝내지 못하는 크기의 값(회전 각·반지름)이 있는가."""
    for name, top in _SIZES:
        if name == "Angle" and not inst.is_a("IfcRevolvedAreaSolid"):
            continue
        v = getattr(inst, name, None)
        if isinstance(v, float) and not -top <= v <= top:
            return True
    return False


class Soundness:
    """요소 하나가 형상 커널에 넘겨도 되는 참조만 갖는지 본다(파일 전체를 훑지 않는다: 그 요소에서 닿는 객체만, 객체마다 한 번).
    커널은 값이 빈 자리·다른 종류를 가리키는 참조·참조 순환에서 접근 위반으로 죽을 수 있어(잡을 수 없다) 부르기 전에 가린다."""

    def __init__(self, f):
        self.schema = W.schema_by_name(f.schema_identifier)
        self.classes: dict[str, _Class] = {}
        self.memo: dict[int, bool | None] = {}   # 객체 번호 -> 온전한가(None = 지금 내려가는 중)

    def _children(self, inst) -> list | None:
        """inst 가 가리키는 객체들. 자체에 결함이 있으면 None."""
        t = inst.is_a()
        info = self.classes.get(t)
        if info is None:
            info = self.classes[t] = RefClass(self.schema, t)
        entity = ifcopenshell.entity_instance
        if _absurd(inst):
            return None
        out: list = []
        for i, _name, optional, names, low, _unique in info.attrs:
            v = inst.get_argument(i)
            if v is None:
                if not optional:
                    return None
                continue
            if type(v) is tuple:
                if len(v) < low:
                    return None
                if not names and v and type(v[0]) is not tuple and entity not in map(type, v):
                    continue
                items = [z for y in v for z in (y if type(y) is tuple else (y,))]
            else:
                items = (v,)
            for x in items:
                if not isinstance(x, entity):
                    if names:
                        return None
                    continue
                if not x.id():
                    continue
                if names:
                    xt = x.is_a()
                    xi = self.classes.get(xt)
                    if xi is None:
                        xi = self.classes[xt] = RefClass(self.schema, xt)
                    if names.isdisjoint(xi.chain):
                        return None
                out.append(x)
        return out

    def ok(self, root) -> bool:
        """root(객체 또는 None)에서 닿는 참조가 모두 온전하고 순환이 없는가."""
        if root is None:
            return True
        if not isinstance(root, ifcopenshell.entity_instance):
            return False
        memo = self.memo
        got = memo.get(root.id(), 0)
        if got != 0:
            return bool(got)
        kids = self._children(root)
        if kids is None:
            memo[root.id()] = False
            return False
        memo[root.id()] = None
        stack = [(root.id(), iter(kids))]
        while stack:
            me, it = stack[-1]
            for x in it:
                n = x.id()
                state = memo.get(n, 0)
                if state is True:
                    continue
                if state == 0:
                    kids = self._children(x)
                    if kids is not None:
                        memo[n] = None
                        stack.append((n, iter(kids)))
                        break
                    memo[n] = False
                for k, _ in stack:   # 결함·순환(None): 지금 내려온 길 전체가 온전하지 않다
                    memo[k] = False
                return False
            else:
                memo[me] = True
                stack.pop()
        return True

    def element(self, e) -> bool:
        """요소의 형상 계산에 들어가는 것(표현·배치·뚫는 개구부의 표현과 배치)이 모두 온전한가."""
        if not (self.ok(e.Representation) and self.ok(getattr(e, "ObjectPlacement", None))):
            return False
        for r in getattr(e, "HasOpenings", None) or ():
            o = r.RelatedOpeningElement
            if o is not None and not (self.ok(o.Representation) and self.ok(o.ObjectPlacement)):
                return False
        return True
