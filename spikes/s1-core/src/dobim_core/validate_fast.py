# SPDX-License-Identifier: MPL-2.0
"""model.validate 의 빠른 경로(W2 백세 번째 PR). 결과(문장·순서·개수·예외 처리)는 공식 검증기와 같아야 한다.

방법: 엔티티를 하나씩 훑어 "공식 검증기가 아무 말도 하지 않는다" 고 확신할 수 있는 것만 건너뛰고, 나머지(의심 엔티티)만
공식 검증기(ifcopenshell.validate.validate, express.rule_executor.run)에 넘긴다. 문장은 언제나 공식 검증기가 만든다.
  - 스키마 검사: 클래스마다 검사 계획(속성 자료형·필수·파생, 상한·하한이 있는 역관계)을 한 번 만들고 값만 본다.
    확신하지 못하면(자료형이 맞지 않음, 읽기 예외, 모르는 꼴, NaN·무한대 등) 의심으로 넘긴다.
  - express 규칙: 설치본의 규칙 파일을 그대로 적재해 규칙 함수를 부르고, 통과한 것만 건너뛴다. 일부 규칙은 읽는 값이
    명백해(아래 MEMO) 같은 값이면 결과를 다시 쓴다(한 번의 검증 안에서만).
  - 무효한 GlobalId(사용자 id)가 있는 모델: 의심이 없으면 내보내기 사본(globalid.encoded_copy)을 만들지 않는다.
    사본이 원본과 다른 곳은 바꾼 GlobalId 와 IfcProject 에 붙는 대응표 속성셋뿐이다. 의심이 있으면 예전처럼 사본을 만든다.
  - 설치본이 확인한 판(버전·validate.py·rule_executor.py 내용)과 다르거나 빠른 경로에서 예외가 나면 예전 경로를 쓴다.
  - 읽기가 어긋난 파일(W2 백일곱 번째 PR, baseline.md 166절): 파서가 모르는 토큰(1.E999 등)을 만나면 뒤를 버리고 모든 참조를
    비우는데 역참조 색인은 남는다. 그 색인을 읽는 값은 내보내기 사본(다시 읽은 글)과 달라지므로 이런 파일은 예전 경로를 쓴다.
    같은 번호를 두 번 쓴 글 등으로 색인에만 남은 항목은 사본을 쓰는 길에서만 문제라 그 길에서 역관계를 되짚어 확인한다.
"""
from __future__ import annotations

import ast
import contextlib
import gc
import hashlib
import math
import os

import ifcopenshell
import ifcopenshell.express.rule_executor as RX
import ifcopenshell.validate as V

from dobim_core import globalid as GI

W = ifcopenshell.ifcopenshell_wrapper
ENABLED = True   # 시험에서 끄면 예전 경로만 쓴다
LAST: dict = {}  # 마지막 호출이 어느 길로 갔는지(시험·진단용): mode, suspects, remapped

# 빠른 경로가 따라 하는 설치본의 판(줄바꿈을 LF 로 맞춘 SHA-256). 다르면 예전 경로로 돌아간다.
_VERSION = "0.9.0.post1"
_SOURCES = {"validate.py": "9b05409415c849308d0c244a1fa5b36791f67ec7eb72e1a3dd10089e6755a19d",
            "express/rule_executor.py": "9dcfb2a62c92a7321687eaffc1cfe102f8758375cefb84c73515dd197d788c63"}
# 결과를 다시 쓰는 규칙(MEMO)은 규칙 파일 내용이 확인한 것일 때만 쓴다(다른 스키마·판은 매번 부른다).
_MEMO_RULES_SHA = {"IFC4": "3774be7d7b88f6d4346ebf0bafd488967c61364cbe80044872722f639ca17d65"}

_EI = ifcopenshell.entity_instance
_RAW = W.entity_instance   # 파일에서 읽은 값의 실제 클래스(_EI 확인보다 싸다)
_trusted: bool | None = None
_rules_cache: dict = {}


def _sha(path: str) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read().replace(b"\r\n", b"\n")).hexdigest()


def trusted() -> bool:
    global _trusted
    if _trusted is None:
        try:
            root = os.path.dirname(ifcopenshell.__file__)
            _trusted = ifcopenshell.version == _VERSION and all(_sha(os.path.join(root, *p.split("/"))) == h for p, h in _SOURCES.items())
        except OSError:
            _trusted = False
    return _trusted


# ---------------------------------------------------------------- 스키마 검사 계획

def _never(v) -> bool:
    return False


def _float(v) -> bool:
    return type(v) is float and math.isfinite(v)   # NaN·무한대는 공식 검증기와 사본 경로에 맡긴다


def _floats(low: int, high: int):
    """실수 목록(좌표·방향 비율). 원소마다 함수를 부르지 않는 같은 검사다."""
    finite = math.isfinite

    def check(v):
        if type(v) is not tuple or len(v) < low or (high != -1 and len(v) > high):
            return False
        for x in v:
            if type(x) is not float or not finite(x):
                return False
        return True

    return check


def _value_checker(schema, t, cache):
    """공식 assert_valid(t, v) 가 통과할 때만 True 를 돌려주는 검사(False 는 '모름': 의심으로 넘긴다).
    엔티티 값이 될 수 없는 자료형은 값 검사 함수를 그대로 돌려준다(값마다의 호출 한 겹을 줄인다: 그 함수들은 인스턴스에 False 다)."""
    plain = t
    while isinstance(plain, (V.named_type, V.type_declaration)):   # 값이 인스턴스가 아니면 자료형 선언까지 벗긴다
        plain = plain.declared_type()
    wrapped = t
    while isinstance(wrapped, V.named_type):   # 값이 인스턴스면 이름만 벗긴다
        wrapped = wrapped.declared_type()

    if isinstance(plain, V.simple_type):
        py = V.simple_type_python_mapping[plain.declared_type()]
        if py is float:
            on_plain = _float
        elif type(py) is set:
            def on_plain(v):
                return not isinstance(v, _EI) and v in py
        elif type(py) is tuple:
            def on_plain(v):
                return type(v) in py and math.isfinite(v)
        else:
            def on_plain(v):
                return type(v) is py
    elif isinstance(plain, V.enumeration_type):
        items = frozenset(plain.enumeration_items())

        def on_plain(v):
            return not isinstance(v, _EI) and v in items
    elif isinstance(plain, V.aggregation_type):
        b1, b2 = plain.bound1(), plain.bound2()
        elem = _value_checker(schema, plain.type_of_element(), cache)
        if elem is _float:
            return _floats(b1, b2)

        def on_plain(v):
            if type(v) is not tuple or len(v) < b1 or (b2 != -1 and len(v) > b2):
                return False
            for x in v:
                if not elem(x):
                    return False
            return True
    else:
        on_plain = _never

    # 엔티티·선택형은 인스턴스만 받는다(벗긴 꼴도 같은 자료형이라 인스턴스가 아닌 값은 언제나 False 다)
    if isinstance(wrapped, V.entity_type):
        target = wrapped.name()
        seen: dict = {}

        def check(v):
            if type(v) is not _RAW and not isinstance(v, _EI):
                return False
            k = v.is_a()
            r = seen.get(k)
            if r is None:
                r = seen[k] = bool(v.is_a(target))
            return r
    elif isinstance(wrapped, V.select_type):
        members = V.get_select_members(schema, wrapped)

        def check(v):
            if type(v) is not _RAW and not isinstance(v, _EI):
                return False
            k = v.is_a()
            d = cache.get(k)
            if d is None:
                decl = schema.declaration_by_name(k)
                d = cache[k] = (True, None) if isinstance(decl, V.entity_type) else (False, _value_checker(schema, decl, cache))
            is_entity, inner = d
            if not is_entity and not inner(v.wrappedValue):
                return False
            return k in members
    else:
        return on_plain
    return check


class _Plan:
    __slots__ = ("abstract", "attrs", "gid", "inverses")

    def __init__(self, schema, name, cache):
        entity, attrs = V.get_entity_attributes(schema, name)
        self.abstract = entity.is_abstract()
        self.attrs = tuple((None if derived else _value_checker(schema, a.type_of_attribute(), cache), bool(a.optional()), bool(derived))
                           for a, derived in zip(attrs, entity.derived()))
        self.gid = next((i for i, a in enumerate(attrs) if a.name() == "GlobalId"), None)
        inv = []
        for a in entity.all_inverse_attributes():
            b1, b2 = a.bound1(), a.bound2()
            if b1 == 0 and b2 == -1:
                continue   # 개수가 어떻든 위반이 될 수 없다
            exact = (b1, b2) == (-1, -1)   # 정확히 1개
            inv.append((a.name(), b1, b2, exact))
        self.inverses = tuple(inv)


# ---------------------------------------------------------------- express 규칙

@contextlib.contextmanager
def _rare_gc():
    """규칙 파일 컴파일(assert 다시 쓰기)은 구문 트리 객체를 수백만 개 만들어 순환 수집기가 도는 데 시간의 절반이 든다. 끄지 않고 드물게만 돌린다
    (결과와 무관, 속도만)."""
    old = gc.get_threshold()
    gc.set_threshold(max(old[0], 100_000) if old[0] else 0, *old[1:])
    try:
        yield
    finally:
        gc.set_threshold(*old)


def _load_rules(schema_id: str):
    """설치본 rule_executor.run 과 같은 방법으로 규칙 파일을 적재한다(내용이 같으면 다시 컴파일하지 않는다)."""
    from _pytest import assertion
    path = os.path.join(os.path.dirname(RX.__file__), "rules", f"{schema_id}.py")
    with open(path, "r") as fh:
        source = fh.read()
    key = (path, hashlib.sha256(source.encode("utf-8", "surrogatepass")).hexdigest())
    hit = _rules_cache.get(key)
    if hit is None:
        scope: dict = {}
        with _rare_gc():
            tree = ast.parse(source)
            assertion.rewrite.rewrite_asserts(mod=tree, source=source)
            exec(compile(tree, f"{schema_id}.py", "exec"), scope)
        rules = [x for x in scope.values() if isinstance(getattr(x, "SCOPE", None), str)]
        hit = _rules_cache[key] = (rules, _MEMO_RULES_SHA.get(schema_id) == _sha(path))
    return hit


def _ratios(d):
    """IfcDirection 의 내용 열쇠. 다른 꼴이면 None 이 아니라 예외로 열쇠를 포기한다."""
    if d is None:
        return None
    if d.is_a() != "IfcDirection":
        raise LookupError(d.is_a())
    return repr(d[0])


def _key_axis_ref(i):
    return _ratios(i.Axis), _ratios(i.RefDirection)


def _key_axis(i):
    return _ratios(i.Axis)


def _key_ref(i):
    return _ratios(i.RefDirection)


def _key_provision(i):
    return i.Axis is None, i.RefDirection is None


def _key_extrusion(i):
    return _ratios(i.ExtrudedDirection)


# ---- 아래 열쇠들은 W2 백다섯 번째 PR(baseline.md 164절). 규칙 원문이 읽는 값만 담는다. 확신할 수 없는 꼴은 예외로 열쇠를 포기한다(매번 부른다).

def _classes(values):
    """엔티티 목록의 클래스 열(규칙이 typeof 로 클래스만 보는 경우)."""
    return tuple(v.is_a() for v in values)


def _point_dim(p):
    """점의 파생 속성 Dim 은 좌표 개수다(calc_IfcCartesianPoint_Dim)."""
    if p.is_a() != "IfcCartesianPoint":
        raise LookupError(p.is_a())
    return len(p.Coordinates)


def _key_same_dim(i):   # IfcPolyline.SameDim: 점마다의 Dim
    return tuple(map(_point_dim, i.Points))


def _key_point(i):   # IfcCartesianPoint.CP2Dor3D: 좌표 개수
    return len(i.Coordinates)


def _key_location(i):   # IfcAxis2Placement3D.LocationIs3D: Location.Dim
    return _point_dim(i.Location)


def _key_local_placement(i):   # IfcLocalPlacement.WR21: 두 속성의 클래스, 3차원 배치면 상위 배치의 RelativePlacement.Dim
    parent, own = i.PlacementRelTo, i.RelativePlacement
    kind = own.is_a()
    if parent is None:
        return None, kind
    above = parent.is_a()
    if above != "IfcLocalPlacement" or kind != "IfcAxis2Placement3D":
        return above, kind
    base = parent.RelativePlacement
    cls = base.is_a()
    if cls not in ("IfcAxis2Placement2D", "IfcAxis2Placement3D"):
        raise LookupError(cls)
    return above, kind, cls, _point_dim(base.Location)


def _key_outer_curve_dim(i):   # IfcArbitraryClosedProfileDef.WR1: OuterCurve.Dim. 폴리라인(첫 점의 Dim)만 다시 쓴다
    curve = i.OuterCurve
    if curve.is_a() != "IfcPolyline":
        raise LookupError(curve.is_a())
    return _point_dim(curve.Points[0])


def _key_outer_curve_class(i):   # IfcArbitraryClosedProfileDef.WR2·WR3: OuterCurve 의 클래스
    return i.OuterCurve.is_a()


def _inverse_shape(v):
    """unpack_non_aggregate_inverses 를 켠 역관계 값의 꼴: 없음·개수·하나(클래스)."""
    if v is None:
        return None
    if isinstance(v, tuple):
        return len(v)
    return v.is_a()


def _key_shape_model(i):   # IfcShapeModel.WR11: 역관계 셋의 개수
    return _inverse_shape(i.OfShapeAspect), _inverse_shape(i.OfProductRepresentation), _inverse_shape(i.RepresentationMap)


# 항목의 클래스만 보는 RepresentationType(IfcShapeRepresentationTypes). curve2d·surface3d 처럼 Dim 을, geometriccurveset 처럼 Elements 를 읽는 것은 뺀다
_CLASS_ONLY_REP_TYPES = frozenset(("point", "pointcloud", "curve", "surface", "fillarea", "text", "advancedsurface", "annotation2d", "geometricset",
                                   "tessellation", "surfaceorsolidmodel", "surfacemodel", "solidmodel", "sweptsolid", "advancedsweptsolid", "csg",
                                   "clipping", "brep", "advancedbrep", "boundingbox", "sectionedspine", "lightsource", "mappedrepresentation"))


def _key_items_for_type(i):   # IfcShapeRepresentation.CorrectItemsForType
    kind = i.RepresentationType
    if kind.lower() not in _CLASS_ONLY_REP_TYPES:
        raise LookupError(kind)
    return kind, _classes(i.Items)


def _key_item_classes(i):   # IfcShapeRepresentation.NoTopologicalItem
    return _classes(i.Items)


def _key_context(i):   # IfcShapeRepresentation.CorrectContext
    return i.ContextOfItems.is_a()


def _key_representations(i):   # IfcProductDefinitionShape.OnlyShapeModel
    return _classes(i.Representations)


def _key_associations(i):   # IfcBuildingElement.MaxOneMaterialAssociation
    return _classes(i.HasAssociations)


def _key_related_objects(i):   # IfcRelDefinesByProperties.NoRelatedTypeObject
    return _classes(i.RelatedObjects)


def _key_decomposes(i):   # IfcSpatialStructureElement.WR41: Decomposes 의 개수, 관계와 RelatingObject 의 클래스
    rels = i.Decomposes
    if len(rels) != 1:
        raise LookupError(len(rels))
    return rels[0].is_a(), rels[0].RelatingObject.is_a()


def _key_pset_names(i):
    """IfcObject.UniquePropertySetNames: 붙은 정의들의 클래스와 속성셋 이름. 규칙은 정의를 집합에 모으므로(같은 것은 한 번)
    이름이 겹치지 않을 때만 다시 쓴다(겹치면 같은 인스턴스인지에 따라 결과가 갈린다)."""
    key, names = [], []
    for rel in i.IsDefinedBy:
        d = rel.RelatingPropertyDefinition
        cls = d.is_a()
        if cls == "IfcPropertySet":
            name = d.Name
            names.append(name)
            key.append((cls, name))
        elif cls == "IfcElementQuantity":
            key.append((cls,))
        else:
            raise LookupError(cls)
    if len(set(names)) != len(names):
        raise LookupError("duplicate property set names")
    return tuple(key)


# (TYPE_NAME, RULE_NAME) -> 그 규칙이 읽는 값 전부(규칙 원문 확인)
MEMO = {("IfcAxis2Placement3D", "AxisToRefDirPosition"): _key_axis_ref,
        ("IfcAxis2Placement3D", "AxisIs3D"): _key_axis,
        ("IfcAxis2Placement3D", "RefDirIs3D"): _key_ref,
        ("IfcAxis2Placement3D", "AxisAndRefDirProvision"): _key_provision,
        ("IfcExtrudedAreaSolid", "ValidExtrusionDirection"): _key_extrusion,
        ("IfcAxis2Placement3D", "LocationIs3D"): _key_location,
        ("IfcCartesianPoint", "CP2Dor3D"): _key_point,
        ("IfcPolyline", "SameDim"): _key_same_dim,
        ("IfcLocalPlacement", "WR21"): _key_local_placement,
        ("IfcArbitraryClosedProfileDef", "WR1"): _key_outer_curve_dim,
        ("IfcArbitraryClosedProfileDef", "WR2"): _key_outer_curve_class,
        ("IfcArbitraryClosedProfileDef", "WR3"): _key_outer_curve_class,
        ("IfcShapeModel", "WR11"): _key_shape_model,
        ("IfcShapeRepresentation", "CorrectItemsForType"): _key_items_for_type,
        ("IfcShapeRepresentation", "NoTopologicalItem"): _key_item_classes,
        ("IfcShapeRepresentation", "CorrectContext"): _key_context,
        ("IfcProductDefinitionShape", "OnlyShapeModel"): _key_representations,
        ("IfcBuildingElement", "MaxOneMaterialAssociation"): _key_associations,
        ("IfcRelDefinesByProperties", "NoRelatedTypeObject"): _key_related_objects,
        ("IfcSpatialStructureElement", "WR41"): _key_decomposes,
        ("IfcObject", "UniquePropertySetNames"): _key_pset_names}


def _apply_rule(call, key_of, insts, sus: set) -> None:
    """엔티티 규칙 하나를 부른다. key_of 가 있으면 같은 열쇠로 이미 통과한 값은 다시 부르지 않는다(실패는 다시 쓰지 않는다)."""
    passed: set = set()
    for inst in insts:
        try:
            key = None
            if key_of is not None:
                try:
                    key = key_of(inst)
                except Exception:
                    key = None
                else:
                    if (key,) in passed:
                        continue
            call(inst)
            if key_of is not None and key is not None:
                passed.add((key,))
        except Exception:
            sus.add(inst.id())


def _type_checkers(schema, rules):
    """자료형 규칙(rule_executor 의 check 와 같은 순회). 반환: 선언 -> 검사 함수 또는 None(부를 규칙이 없다)."""
    subtypes: dict = {}
    for d in schema.declarations():
        if isinstance(d, W.type_declaration) and isinstance(d.declared_type(), W.named_type):
            subtypes.setdefault(d.declared_type().declared_type().name(), []).append(d.name())
    by_type: dict = {}
    for r in rules:
        if r.SCOPE != "type":
            continue

        def visit(nm, r=r):
            by_type.setdefault(nm, []).append(r)
            for n2 in subtypes.get(nm, ()):
                visit(n2)

        visit(r.TYPE_NAME)

    def type_name(ty):
        if isinstance(ty, W.named_type):
            return type_name(ty.declared_type())
        if isinstance(ty, (W.aggregation_type, W.simple_type)):
            return None
        return ty.name()

    memo: dict = {}

    def build(ty):
        own = by_type.get(type_name(ty), ())
        t = ty
        while isinstance(t, (W.named_type, W.type_declaration)):
            t = t.declared_type()
        elem = build(t.type_of_element()) if isinstance(t, W.aggregation_type) else None
        typed = isinstance(t, W.select_type)   # 선택형만 값 자체가 자료형을 단 인스턴스일 수 있다(아니면 스키마 검사가 의심으로 넘긴다)
        if not own and elem is None and not typed:
            return None

        def check(value):
            if value is None:
                return
            for R in own:
                R()(value)
            if isinstance(value, (list, tuple)):
                if elem is not None:
                    for x in value:
                        elem(x)
            elif typed and isinstance(value, _EI):
                name = value.is_a()
                if name not in memo:
                    decl = schema.declaration_by_name(name)
                    memo[name] = None if isinstance(decl, W.entity) else build(decl)
                if memo[name] is not None:
                    memo[name](value[0])

        return check

    return build


# ---------------------------------------------------------------- 훑기

class _Scan:
    """f 를 훑어 의심 엔티티 id(suspects)를 모은다. 형식이 무효한 GlobalId(사용자 id)는 내보내기에서 바뀔 것이라 그것만으로는 의심하지 않는다."""

    def __init__(self, f):
        self.f = f
        self.schema = W.schema_by_name(f.schema_identifier)
        self.suspects: set = set()
        self.used: dict = {}       # 유효한 GlobalId -> id
        self.invalid_gid = False
        self.max_id = 0
        self.classes: dict = {}    # 클래스 이름 -> 계획

    def schema_pass(self) -> None:
        f, sus, used, plans = self.f, self.suspects, self.used, self.classes
        cache: dict = {}
        derived_type = W.attribute_value_derived
        total = f.get_total_inverses
        by_id = f.by_id
        for i in f.entity_names():   # `for inst in f` 와 같은 순서·같은 값(file.__iter__). 번호를 다시 묻지 않는다
            inst = by_id(i)
            if i > self.max_id:
                self.max_id = i
            try:
                name = inst.is_a()
                plan = plans.get(name)
                if plan is None:
                    plan = plans[name] = _Plan(self.schema, name, cache)
                ok = not plan.abstract
                # inst[k] 는 범위 확인(len) 뒤 get_argument 를 부른다. k 는 계획의 속성 수 안이라 바로 부른다(값은 같다)
                get = inst.get_argument
                if plan.gid is not None:
                    g = get(plan.gid)
                    if g is None:   # 내보내기가 None 도 바꾸고 대응표에 싣는다: 사본을 만들어 봐야 한다
                        self.invalid_gid = True
                        ok = False
                    elif g in used:
                        sus.add(used[g])
                        ok = False
                    elif GI.is_valid(g):
                        if V.validate_guid(g) is None:
                            used[g] = i
                        else:
                            ok = False
                    else:
                        self.invalid_gid = True
                        ok = ok and isinstance(g, str)
                for k, (check, optional, derived) in enumerate(plan.attrs):
                    v = get(k)
                    if derived:
                        ok = ok and isinstance(v, derived_type)
                    elif v is None:
                        ok = ok and optional
                    elif ok:
                        ok = check(v)
                if ok and plan.inverses:
                    n = None
                    for attr, b1, b2, exact in plan.inverses:
                        if b1 == 0:
                            if n is None:
                                n = total(inst)
                            if n <= b2:
                                continue   # 모든 역참조를 합쳐도 상한 안이다
                        size = len(getattr(inst, attr))
                        if (size != 1) if exact else (size < b1 or (b2 != -1 and size > b2)):
                            ok = False
                            break
            except Exception:
                ok = False
            if not ok:
                sus.add(i)

    def express_pass(self) -> bool:
        """express 규칙을 부른다. 파일 규칙이 실패하면 False(전부 공식 실행기에 맡긴다)."""
        f, sus = self.f, self.suspects
        rules, memo_ok = _load_rules(f.schema_identifier)
        unpack = ifcopenshell.settings.unpack_non_aggregate_inverses
        compare = ifcopenshell.settings.compare_instances_by_value
        ifcopenshell.settings.unpack_non_aggregate_inverses = True
        ifcopenshell.settings.compare_instances_by_value = True
        try:
            file_ok = True
            for R in rules:
                if R.SCOPE == "file":
                    try:
                        R()(f)
                    except Exception:
                        file_ok = False
            build = _type_checkers(self.schema, rules)
            for name in self.classes:
                entity = self.schema.declaration_by_name(name)
                checks = [(k, c) for k, (a, derived) in enumerate(zip(entity.all_attributes(), entity.derived()))
                          if not derived and (c := build(a.type_of_attribute())) is not None]
                if not checks:
                    continue
                for inst in f.by_type(name, include_subtypes=False):
                    try:
                        for k, c in checks:
                            c(inst[k])
                    except Exception:
                        sus.add(inst.id())
            for R in rules:
                if R.SCOPE != "entity":
                    continue
                insts = f.by_type(R.TYPE_NAME)
                if not insts:
                    continue
                _apply_rule(R(), MEMO.get((R.TYPE_NAME, R.RULE_NAME)) if memo_ok else None, insts, sus)
            return file_ok
        finally:
            ifcopenshell.settings.unpack_non_aggregate_inverses = unpack
            ifcopenshell.settings.compare_instances_by_value = compare


# ---------------------------------------------------------------- 읽기가 어긋난 파일 가려내기

# 없으면 위반이 될 수 있는 규칙(express)이 읽는 역관계. 색인에만 남은 항목이 위반을 가릴 수 있다
_PRESENCE_INVERSES = frozenset(("Decomposes", "IsDecomposedBy", "OfShapeAspect", "RepresentationMap", "OfProductRepresentation", "DefinesType",
                                "ObjectTypeOf", "IsGroupedBy", "PartOfU", "PartOfV", "PartOfW"))


def _unlinked(f) -> bool:
    """파일에 참조가 하나도 없는데 역참조 색인은 있는가(읽기가 중간에 멈춘 파일). 정상 파일은 앞의 몇 개에서 참조를 만나 바로 끝난다."""
    for r in f.by_type("IfcRelAggregates")[:1]:   # 흔한 정상 파일은 여기서 바로 끝난다
        if isinstance(r.get_argument(4), _EI):
            return False
    by_id = f.by_id
    for i in f.entity_names():
        inst = by_id(i)
        for k in range(len(inst)):
            v = inst.get_argument(k)
            if type(v) is tuple:
                v = v[0] if v else None
                if type(v) is tuple:
                    v = v[0] if v else None
            if type(v) is _RAW or isinstance(v, _EI):
                if v.id():   # 번호 0 은 자료형을 단 값(IFCLABEL('a') 등)이다
                    return False
    total = f.get_total_inverses
    return any(total(by_id(i)) for i in f.entity_names())


def _stale(f, schema, names, express: bool) -> bool:
    """역관계 목록에 실제로는 그 객체를 가리키지 않는 엔티티가 있는가. 적어도 하나가 있어야 하는 역관계만 본다
    (색인에만 남은 항목은 개수를 늘리기만 해서, 상한 위반은 빠른 길이 의심으로 넘기고 공식 검증기가 사본에서 다시 본다)."""
    many: dict = {}   # (가리키는 엔티티 번호, 속성 번호) -> 목록이 가리키는 번호들
    for name in names:
        entity = schema.declaration_by_name(name)
        for a in entity.all_inverse_attributes():
            exact = (a.bound1(), a.bound2()) == (-1, -1)
            attr = a.name()
            if not (exact or a.bound1() > 0 or (express and attr in _PRESENCE_INVERSES)):
                continue
            target = a.attribute_reference().name()
            k = [x.name() for x in a.entity_reference().all_attributes()].index(target)
            for inst in f.by_type(name, include_subtypes=False):
                own = inst.id()
                for m in getattr(inst, attr):
                    key = (m.id(), k)
                    ids = many.get(key)
                    if ids is None:
                        v = m.get_argument(k)
                        ids = {x.id() for x in (v if type(v) is tuple else (v,)) if x is not None}
                        if len(ids) > 8:   # 긴 목록(층에 담긴 요소 수천 개 등)은 한 번만 읽는다: 요소마다 다시 읽으면 이차 시간이다(판정은 같다)
                            many[key] = ids
                    if own not in ids:
                        return True
    return False


# ---------------------------------------------------------------- 공식 검증기에 일부만 넘기기

class _Subset:
    """공식 검증기가 보는 파일: 순회와(express 에서는) 순회 뒤의 by_type 이 의심 엔티티만 돌려준다. 그 밖은 원본 그대로다."""

    def __init__(self, f, insts: list, ids: set):
        self._f, self._insts, self._ids, self._narrow = f, insts, ids, False

    @property
    def __class__(self):   # 공식 검증기의 isinstance(f, ifcopenshell.file) 을 통과한다
        return ifcopenshell.file

    @property
    def header(self):
        return self._f.header

    @property
    def schema_identifier(self):
        return self._f.schema_identifier

    def __iter__(self):
        self._narrow = True   # rule_executor 는 파일 규칙 뒤에 순회하고 그다음 엔티티 규칙에서 by_type 을 부른다
        return iter(self._insts)

    def by_type(self, name, include_subtypes=True):
        found = self._f.by_type(name, include_subtypes)
        return [e for e in found if e.id() in self._ids] if self._narrow else found

    def __getattr__(self, attr):
        return getattr(self._f, attr)


def _official_subset(f, insts: list, express: bool):
    ids = {e.id() for e in insts}
    lg = V.json_logger()
    V.validate(_Subset(f, insts, ids), lg, express_rules=False)
    if express:
        lg.set_state("instance", None)
        lg.set_state("attribute", None)
        with _rare_gc():   # 공식 실행기는 부를 때마다 규칙 파일을 다시 컴파일한다
            RX.run(_Subset(f, insts, ids), lg)
    return lg


def index_consistent(f) -> bool:
    """f 의 역참조 색인에 실제로는 가리키지 않는 항목이 없는가(가져오기가 원본을 한 번 확인해 프로젝트에 적는다)."""
    schema = ifcopenshell.ifcopenshell_wrapper.schema_by_name(f.schema_identifier)
    return not _stale(f, schema, set(f.types()), True)   # 파일에 있는 클래스 이름들: {e.is_a() for e in f} 와 같고 5만 요소에서 5초 안팎 덜 든다


def _fast(f, express: bool, index_ok):
    if len(f.by_type("IfcProject")) != 1:   # 대응표를 실을 곳이 모호한 모델: 내보내기가 GlobalId 를 바꾸지 않는다. 예전 경로 그대로
        LAST["mode"] = "full"
        return full(f, express)
    if index_ok is False:   # 가져온 원본의 색인에 가리키지 않는 항목이 있다고 확인된 프로젝트
        LAST.update(mode="full", reason="stale-inverse")
        return full(f, express)
    if _unlinked(f):   # 읽기가 멈춰 참조가 빈 파일: 색인만 남은 역참조를 공식 경로와 똑같이 보려면 전부 맡긴다
        LAST.update(mode="full", reason="unlinked")
        return full(f, express)
    scan = _Scan(f)
    feature = W.get_feature("use_attribute_value_derived")
    W.set_feature("use_attribute_value_derived", True)
    try:
        scan.schema_pass()
    finally:
        W.set_feature("use_attribute_value_derived", feature)
    # express 규칙은 공식 실행기처럼 원래 설정에서 부른다(켠 채로 부르면 "*" 값이 다르게 읽혀 위반을 놓친다)
    file_ok = scan.express_pass() if express else True
    sus = scan.suspects
    LAST.update(suspects=len(sus), remapped=scan.invalid_gid)
    if not scan.invalid_gid:   # 내보내기 사본이 원본과 같다
        if not sus and file_ok:
            lg = _official_subset(f, [], False)   # 머리말·IfcApplication 유일성 검사는 공식 함수가 그대로 한다
            LAST["mode"] = "clean"
            return lg
        LAST["mode"] = "subset"
        return _official_subset(f, [e for e in f if e.id() in sus], express)
    if index_ok is None and _stale(f, scan.schema, scan.classes, express):   # 사본(다시 읽은 글)에는 없는 역참조가 있다
        LAST.update(mode="full", reason="stale-inverse")
        return full(f, express)
    if not sus and file_ok and not any(p.Name == GI.IDMAP_PSET for p in f.by_type("IfcPropertySet")):
        lg = _official_subset(f, [], False)
        if not lg.statements:
            LAST["mode"] = "clean-remap"
            return lg
    copy, _ = GI.encoded_copy(f)
    if not set(f.entity_names()) <= set(copy.entity_names()) or _unlinked(copy):   # 다시 쓴 글을 끝까지 읽지 못했다
        LAST.update(mode="full", reason="copy-unreadable")
        return full(f, express)
    # 사본에서 달라진 것: 바꾼 GlobalId(겹치지 않게 뽑는다), 새로 붙은 대응표 엔티티, 그것을 받는 IfcProject
    extra = {p.id() for p in copy.by_type("IfcProject")}
    for e in copy:
        if e.id() > scan.max_id:
            extra.add(e.id())
            gid = getattr(e, "GlobalId", None)
            if gid in scan.used:
                extra.add(scan.used[gid])
    ids = sus | extra
    LAST["mode"] = "subset-copy"
    return _official_subset(copy, [e for e in copy if e.id() in ids], express)


def full(f, express: bool):
    """예전 경로: 내보낼 내용 전체를 공식 검증기로 본다. 예외는 그대로 낸다."""
    lg = V.json_logger()
    copy, _ = GI.encoded_copy(f)
    feature = W.get_feature("use_attribute_value_derived")
    try:
        V.validate(copy, lg, express_rules=express)
    finally:   # 공식 검증기는 예외가 나면 이 전역 설정을 되돌리지 않는다: 남으면 그 프로세스의 뒤 해시·가져오기가 "*" 값에서 모두 터진다
        W.set_feature("use_attribute_value_derived", feature)
    return lg


def run(f, express: bool, index_ok: bool | None = None):
    """공식 검증 결과를 담은 json_logger. 빠른 경로를 믿을 수 없거나 그 안에서 예외가 나면 예전 경로를 쓴다.
    index_ok: f 의 역참조 색인을 믿을 수 있는가를 부른 쪽이 안다(True: 코어가 만든 파일·확인한 원본, False: 확인해 보니 아님). None 이면 여기서 본다."""
    LAST.clear()
    if ENABLED and trusted():
        feature = W.get_feature("use_attribute_value_derived")
        try:
            return _fast(f, express, index_ok)
        except Exception as ex:
            LAST.update(mode="full", fallback=repr(ex))
            W.set_feature("use_attribute_value_derived", feature)
    else:
        LAST["mode"] = "full"
    return full(f, express)
