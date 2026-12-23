# SPDX-License-Identifier: MPL-2.0
"""express 규칙 결과 재사용(validate_fast.MEMO, W2 백다섯 번째 PR).

규칙마다: 통과하는 값·위반하는 값, 같은 값 두 번(재사용), 읽는 값 하나만 다른 경우를 견준다.
읽는 속성을 빠뜨리지 않았는지는 원 규칙을 기록용 대리 객체로 불러 열쇠 함수가 읽은 것과 견준다.
"""
from __future__ import annotations

import ifcopenshell
import pytest

from dobim_core import validate_fast as VF
from test_w2_validate_speed import assert_same

_EI = ifcopenshell.entity_instance


# ---------------------------------------------------------------- 모델 조각

def _f():
    return ifcopenshell.file(schema="IFC4")


def _pt(f, *c):
    return f.createIfcCartesianPoint(tuple(float(x) for x in c))


def _dir(f, *c):
    return f.createIfcDirection(tuple(float(x) for x in c))


def _ax3(f, point=None, axis=None, ref=None):
    return f.createIfcAxis2Placement3D(point or _pt(f, 0, 0, 0), axis, ref)


def _line(f, *points):
    return f.createIfcPolyline(points or (_pt(f, 0, 0), _pt(f, 1, 0)))


def _gid(n):
    return f"0Memo{n:017d}"


def _profile(f, curve):
    return f.createIfcArbitraryClosedProfileDef("AREA", None, curve)


def _rep(f, items, kind="Curve", context=None, placed=1):
    context = context or f.createIfcGeometricRepresentationContext(None, "Model", 3, 1e-5, _ax3(f), None)
    r = f.createIfcShapeRepresentation(context, "Body", kind, items)
    for _ in range(placed):
        f.createIfcProductDefinitionShape(None, None, [r])
    return r


def _wall(f, n):
    return f.createIfcWall(_gid(n))


def _material(f, objs, n):
    return f.createIfcRelAssociatesMaterial(_gid(n), None, None, None, objs, f.createIfcMaterial("m"))


def _pset_rel(f, objs, name, n):
    ps = f.createIfcPropertySet(_gid(n), None, name, None, [f.createIfcPropertySingleValue("a", None, f.createIfcLabel("b"), None)])
    return f.createIfcRelDefinesByProperties(_gid(n + 1), None, None, None, objs, ps)


def _space(f, n, parent):
    s = f.createIfcSpace(_gid(n))
    if parent is not None:
        f.createIfcRelAggregates(_gid(n + 1), None, None, None, parent, [s])
    return s


# ---------------------------------------------------------------- 규칙마다: (통과 둘, 위반 둘)
# 통과하는 둘은 같은 값, 위반하는 것은 통과하는 것과 읽는 값 하나만 다르다.

def c_same_dim(f):
    return [_line(f), _line(f)], [_line(f, _pt(f, 0, 0), _pt(f, 1, 0, 0)), _line(f, _pt(f, 0, 0), _pt(f, 1, 0, 0))]


def c_point(f):
    return [_pt(f, 0, 0), _pt(f, 1, 1)], [_pt(f, 0), _pt(f, 1)]


def c_location(f):
    return [_ax3(f), _ax3(f)], [_ax3(f, _pt(f, 0, 0)), _ax3(f, _pt(f, 1, 1))]


def c_local_placement(f):
    def make(parent_location):
        parent = f.createIfcLocalPlacement(None, f.createIfcAxis2Placement3D(parent_location, None, None))
        return f.createIfcLocalPlacement(parent, _ax3(f))

    return [make(_pt(f, 0, 0, 0)), make(_pt(f, 1, 0, 0))], [make(_pt(f, 0, 0)), make(_pt(f, 1, 0))]


def c_outer_dim(f):
    three = lambda: _line(f, _pt(f, 0, 0, 0), _pt(f, 1, 0, 0))
    return [_profile(f, _line(f)), _profile(f, _line(f))], [_profile(f, three()), _profile(f, three())]


def c_outer_line(f):
    bad = lambda: f.createIfcLine(_pt(f, 0, 0), f.createIfcVector(_dir(f, 1, 0), 1.0))
    return [_profile(f, _line(f)), _profile(f, _line(f))], [_profile(f, bad()), _profile(f, bad())]


def c_outer_offset(f):
    bad = lambda: f.createIfcOffsetCurve2D(_line(f), 1.0, False)
    return [_profile(f, _line(f)), _profile(f, _line(f))], [_profile(f, bad()), _profile(f, bad())]


def c_shape_model(f):
    return [_rep(f, [_line(f)]), _rep(f, [_line(f)])], [_rep(f, [_line(f)], placed=2), _rep(f, [_line(f)], placed=0)]


def c_items_for_type(f):
    return [_rep(f, [_line(f)]), _rep(f, [_line(f)])], [_rep(f, [_pt(f, 0, 0)]), _rep(f, [_line(f), _pt(f, 0, 0)])]


def c_topological(f):
    return [_rep(f, [_line(f)]), _rep(f, [_line(f)])], [_rep(f, [f.createIfcVertex()]), _rep(f, [f.createIfcVertex()])]


def c_context(f):
    return [_rep(f, [_line(f)]), _rep(f, [_line(f)])], [_rep(f, [_line(f)], context=_pt(f, 0, 0)), _rep(f, [_line(f)], context=_pt(f, 1, 0))]


def c_representations(f):
    good = lambda: f.createIfcProductDefinitionShape(None, None, [_rep(f, [_line(f)], placed=0)])
    bad = lambda: f.createIfcProductDefinitionShape(None, None, [f.createIfcStyledRepresentation(_pt(f, 0, 0), "s", "s", [f.createIfcStyledItem(None, [], None)])])
    return [good(), good()], [bad(), bad()]


def c_material(f):
    walls = [_wall(f, n) for n in range(4)]
    _material(f, walls, 10)
    _material(f, walls[2:], 11)
    return walls[:2], walls[2:]


def c_related_type(f):
    good = [_pset_rel(f, [_wall(f, n)], "P", 20 + 2 * n) for n in range(2)]
    bad = [_pset_rel(f, [f.createIfcWallType(_gid(30 + n))], "P", 40 + 2 * n) for n in range(2)]
    return good, bad


def c_decomposes(f):
    storey = f.createIfcBuildingStorey(_gid(50))
    wall = _wall(f, 51)
    return [_space(f, 60, storey), _space(f, 62, storey)], [_space(f, 64, wall), _space(f, 66, None)]


def c_pset_names(f):
    walls = [_wall(f, n) for n in range(70, 74)]
    n = 100
    for w, names in zip(walls, (("A", "B"), ("A", "B"), ("A", "A"), ("B", "B"))):
        for name in names:
            _pset_rel(f, [w], name, n)
            n += 2
    return walls[:2], walls[2:]


def c_axis_ref(f):
    d, e = _dir(f, 0, 0, 1), _dir(f, 1, 0, 0)
    return [_ax3(f, None, d, e), _ax3(f, None, _dir(f, 0, 0, 1), e)], [_ax3(f, None, d, d), _ax3(f, None, e, e)]


def c_axis_3d(f):
    d = lambda: _ax3(f, None, _dir(f, 0, 0, 1), _dir(f, 1, 0, 0))
    bad = lambda: _ax3(f, None, _dir(f, 0, 1), _dir(f, 1, 0, 0))
    return [d(), d()], [bad(), bad()]


def c_ref_3d(f):
    d = lambda: _ax3(f, None, _dir(f, 0, 0, 1), _dir(f, 1, 0, 0))
    bad = lambda: _ax3(f, None, _dir(f, 0, 0, 1), _dir(f, 1, 0))
    return [d(), d()], [bad(), bad()]


def c_provision(f):
    d = lambda: _ax3(f, None, _dir(f, 0, 0, 1), _dir(f, 1, 0, 0))
    bad = lambda: _ax3(f, None, _dir(f, 0, 0, 1), None)
    return [d(), d()], [bad(), bad()]


def c_extrusion(f):
    solid = lambda d: f.createIfcExtrudedAreaSolid(_profile(f, _line(f)), None, d, 1.0)
    return [solid(_dir(f, 0, 0, 1)), solid(_dir(f, 0, 0, 1))], [solid(_dir(f, 1, 0, 0)), solid(_dir(f, 1, 0, 0))]


CASES = {("IfcPolyline", "SameDim"): c_same_dim,
         ("IfcCartesianPoint", "CP2Dor3D"): c_point,
         ("IfcAxis2Placement3D", "LocationIs3D"): c_location,
         ("IfcLocalPlacement", "WR21"): c_local_placement,
         ("IfcArbitraryClosedProfileDef", "WR1"): c_outer_dim,
         ("IfcArbitraryClosedProfileDef", "WR2"): c_outer_line,
         ("IfcArbitraryClosedProfileDef", "WR3"): c_outer_offset,
         ("IfcShapeModel", "WR11"): c_shape_model,
         ("IfcShapeRepresentation", "CorrectItemsForType"): c_items_for_type,
         ("IfcShapeRepresentation", "NoTopologicalItem"): c_topological,
         ("IfcShapeRepresentation", "CorrectContext"): c_context,
         ("IfcProductDefinitionShape", "OnlyShapeModel"): c_representations,
         ("IfcBuildingElement", "MaxOneMaterialAssociation"): c_material,
         ("IfcRelDefinesByProperties", "NoRelatedTypeObject"): c_related_type,
         ("IfcSpatialStructureElement", "WR41"): c_decomposes,
         ("IfcObject", "UniquePropertySetNames"): c_pset_names,
         ("IfcAxis2Placement3D", "AxisToRefDirPosition"): c_axis_ref,
         ("IfcAxis2Placement3D", "AxisIs3D"): c_axis_3d,
         ("IfcAxis2Placement3D", "RefDirIs3D"): c_ref_3d,
         ("IfcAxis2Placement3D", "AxisAndRefDirProvision"): c_provision,
         ("IfcExtrudedAreaSolid", "ValidExtrusionDirection"): c_extrusion}


# ---------------------------------------------------------------- 규칙 부르기

@pytest.fixture(scope="module")
def rules():
    found, memo_ok = VF._load_rules("IFC4")
    assert memo_ok, "확인한 규칙 파일이 아니다"
    return {(r.TYPE_NAME, r.RULE_NAME): r for r in found if r.SCOPE == "entity"}


@pytest.fixture(autouse=True)
def settings():
    """express_pass 와 같은 설정."""
    w = VF.W
    feature = w.get_feature("use_attribute_value_derived")
    unpack = ifcopenshell.settings.unpack_non_aggregate_inverses
    compare = ifcopenshell.settings.compare_instances_by_value
    w.set_feature("use_attribute_value_derived", True)
    ifcopenshell.settings.unpack_non_aggregate_inverses = True
    ifcopenshell.settings.compare_instances_by_value = True
    yield
    w.set_feature("use_attribute_value_derived", feature)
    ifcopenshell.settings.unpack_non_aggregate_inverses = unpack
    ifcopenshell.settings.compare_instances_by_value = compare


def test_모든_재사용_규칙에_시험이_있다():
    assert set(CASES) == set(VF.MEMO)


@pytest.mark.parametrize("rule", sorted(CASES))
def test_재사용해도_실패하는_엔티티가_같다(rules, rule):
    f = _f()
    good, bad = CASES[rule](f)
    insts = [good[0], bad[0], good[1], bad[1], good[0]]
    calls = []
    call = rules[rule]()

    def counted(inst):
        calls.append(inst.id())
        call(inst)

    plain: set = set()
    VF._apply_rule(call, None, insts, plain)
    memo: set = set()
    VF._apply_rule(counted, VF.MEMO[rule], insts, memo)
    assert plain == memo == {b.id() for b in bad}
    assert calls.count(good[0].id()) == 1 and good[1].id() not in calls, "같은 값은 다시 부르지 않는다"
    assert calls.count(bad[0].id()) == 1 and calls.count(bad[1].id()) == 1, "실패한 값은 다시 쓰지 않는다"
    key_of = VF.MEMO[rule]
    assert key_of(good[0]) == key_of(good[1])


# ---------------------------------------------------------------- 읽는 값

class _Rec:
    """entity_instance 대리: 속성·클래스를 읽을 때마다 (경로, 이름) 을 적는다. 파생 속성 Dim 은 규칙 파일의 계산 함수를 대리로 불러 그 안의 읽기도 적는다."""

    def __init__(self, inst, path, log, scope):
        self.__dict__.update(_i=inst, _p=path, _l=log, _s=scope)

    @property
    def __class__(self):
        return _EI

    def _wrap(self, v, path):
        if isinstance(v, tuple):
            return tuple(self._wrap(x, path + ("*",)) for x in v)
        if isinstance(v, _EI):
            return _Rec(v, path, self._l, self._s)
        return v

    def __getattr__(self, name):
        if name == "Dim":
            self._l.add((self._p, "is_a"))
            decl = VF.W.schema_by_name("IFC4").declaration_by_name(self._i.is_a())
            while decl is not None:
                calc = self._s.get(f"calc_{decl.name()}_Dim")
                if calc:
                    return calc(self)
                decl = decl.supertype()
            raise AttributeError(name)
        v = getattr(self._i, name)
        if name[:1].isupper():   # IFC 속성만(this 같은 바인딩 내부 이름은 값이 아니다)
            self._l.add((self._p, name))
        return self._wrap(v, self._p + (name,))

    def __getitem__(self, k):
        return getattr(self, self._i.attribute_name(k))

    def is_a(self, *a):
        if not a or a[0] is True:
            self._l.add((self._p, "is_a"))
        return self._i.is_a(*a)

    def id(self):
        return self._i.id()

    def __len__(self):
        return len(self._i)

    def __bool__(self):
        return True

    def __eq__(self, other):
        return self._i == getattr(other, "_i", other)

    def __hash__(self):
        return hash(self._i)


def _reads(fn, inst, scope):
    log: set = set()
    try:
        fn(_Rec(inst, (), log, scope))
    except AssertionError:
        pass
    return log


@pytest.mark.parametrize("rule", sorted(CASES))
def test_규칙이_읽는_값을_열쇠가_모두_읽는다(rules, rule):
    scope = rules[rule].__call__.__globals__
    f = _f()
    good, bad = CASES[rule](f)
    checked = 0
    for inst in good + bad:
        try:
            VF.MEMO[rule](inst)
        except Exception:
            continue   # 열쇠를 포기한 값은 다시 쓰지 않는다
        missing = _reads(rules[rule](), inst, scope) - _reads(VF.MEMO[rule], inst, scope)
        assert not missing, (rule, inst, missing)
        checked += 1
    assert checked >= 2


def test_읽는_값을_빠뜨린_열쇠는_잡힌다(rules):
    scope = rules[("IfcPolyline", "SameDim")].__call__.__globals__
    line = _line(_f())
    short = lambda i: len(i.Points)
    missing = _reads(rules[("IfcPolyline", "SameDim")](), line, scope) - _reads(short, line, scope)
    assert (("Points", "*"), "Coordinates") in missing


@pytest.mark.parametrize("case", ["duplicate_instance", "curve2d", "composite", "two_decompositions"])
def test_확신할_수_없는_꼴은_열쇠를_포기한다(case):
    f = _f()
    if case == "duplicate_instance":
        w = _wall(f, 1)
        rel = _pset_rel(f, [w], "A", 2)
        f.createIfcRelDefinesByProperties(_gid(9), None, None, None, [w], rel.RelatingPropertyDefinition)
        fn, inst = VF._key_pset_names, w
    elif case == "curve2d":
        fn, inst = VF._key_items_for_type, _rep(f, [_line(f)], kind="Curve2D")
    elif case == "composite":
        fn, inst = VF._key_outer_curve_dim, _profile(f, f.createIfcCompositeCurve([f.createIfcCompositeCurveSegment("CONTINUOUS", True, _line(f))], False))
    else:
        s = _space(f, 1, f.createIfcBuildingStorey(_gid(3)))
        f.createIfcRelAggregates(_gid(4), None, None, None, f.createIfcBuildingStorey(_gid(5)), [s])
        fn, inst = VF._key_decomposes, s
    with pytest.raises(LookupError):
        fn(inst)


def test_별표_값은_공식_실행기와_같이_읽는다():
    """속성셋 이름 자리에 '*' 가 있으면 공식 실행기는 값 없음으로 읽어 벽의 규칙이 예외로 실패한다(express 를 파생 표시를 켠 채 부르면 놓친다)."""
    VF.W.set_feature("use_attribute_value_derived", False)   # 검증을 부르는 바깥 설정(autouse 설정을 되돌린다)
    ifcopenshell.settings.unpack_non_aggregate_inverses = False
    ifcopenshell.settings.compare_instances_by_value = False
    f = _f()
    f.createIfcProject(_gid(900))
    w = _wall(f, 901)
    _pset_rel(f, [w], "A", 902)
    text = f.to_string().replace("$,'A',$", "$,*,$")
    assert "$,*,$" in text
    old, info = assert_same(ifcopenshell.file.from_string(text), True)
    assert any("UniquePropertySetNames" in str(line) for line in old[1]), old