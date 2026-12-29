# SPDX-License-Identifier: MPL-2.0
"""W2 백열다섯 번째 PR(baseline.md 174절): 값이 여럿인 속성·나눠 쓰는 속성셋이 있는 요소를 지우고 되돌리고 다시 실행할 수 있다.

합성 좌표만 쓴다."""
import ifcopenshell.guid
import pytest

from dobim_core import dispatch, fixture as F

from test_w2_hash_order import (PROJECT, add_raw, clean, fresh_hashes, hashes, load, ok, parse, reopen, run,  # noqa: F401
                                single, text_of)


def label(f, v):
    return f.create_entity("IfcLabel", v)


def kinds(f) -> dict:
    """속성 종류별 만들기. 참조 대상·단위·설명·이름 없음을 섞는다."""
    two3 = f.schema_identifier == "IFC2X3"
    unit = lambda: f.create_entity("IfcSIUnit", UnitType="LENGTHUNIT", Name="METRE", Prefix="MILLI") if not two3 else f.by_type("IfcSIUnit")[0]   # noqa: E731
    out = {
        "enum": lambda: f.create_entity("IfcPropertyEnumeratedValue", Name="Status", EnumerationValues=[label(f, "NEW")],
                                        EnumerationReference=f.create_entity("IfcPropertyEnumeration", Name="PEnum_Status",
                                                                             EnumerationValues=[label(f, "NEW"), label(f, "EXISTING")])),
        "enum_plain": lambda: f.create_entity("IfcPropertyEnumeratedValue", Name="Status", EnumerationValues=[label(f, "NEW"), label(f, "EXISTING")]),
        "list": lambda: f.create_entity("IfcPropertyListValue", Name="L", Description="목록 설명", ListValues=[label(f, "c"), label(f, "a"), label(f, "b")]),
        "bounded": lambda: f.create_entity("IfcPropertyBoundedValue", Name="B", UpperBoundValue=f.create_entity("IfcReal", 9.0),
                                           LowerBoundValue=f.create_entity("IfcReal", 1.0), Unit=unit()),
        "table": lambda: f.create_entity("IfcPropertyTableValue", Name="T", DefiningValues=[f.create_entity("IfcReal", 1.0), f.create_entity("IfcReal", 2.0)],
                                         DefinedValues=[label(f, "x"), label(f, "y")]),
        "complex": lambda: f.create_entity("IfcComplexProperty", Name="C", UsageName="u", HasProperties=[
            single(f, "b", "IfcLabel", "2"), single(f, "a", "IfcLabel", None),
            f.create_entity("IfcComplexProperty", Name="in", UsageName="v", HasProperties=[single(f, "z", "IfcInteger", 3)])]),
        "ref_material": lambda: f.create_entity("IfcPropertyReferenceValue", Name="R", PropertyReference=f.create_entity("IfcMaterial", Name="참조재료")),
        "ref_org": lambda: f.create_entity("IfcPropertyReferenceValue", Name="R", UsageName="담당",
                                           PropertyReference=f.create_entity("IfcOrganization", Name="org")),
        "list_empty": lambda: f.create_entity("IfcPropertyListValue", Name="L0"),
    }
    return out


KINDS = ["enum", "enum_plain", "list", "bounded", "table", "complex", "ref_material", "ref_org", "list_empty"]


def defs(f_env, gid: str) -> list:
    """요소의 속성 정의를 순서대로 전부 풀어 쓴 것(클래스·값·단위·설명 포함, 엔티티 번호 제외)."""
    eng = f_env.env.engine(PROJECT)
    out = []
    for r in eng.ifc.ents[gid].IsDefinedBy:
        if r.is_a("IfcRelDefinesByProperties"):
            d = r.RelatingPropertyDefinition
            out.append(repr(d.get_info(recursive=True, include_identifier=False)) if d.is_a("IfcPropertySet") else d.is_a())
    return out


def roundtrip(w, gids, delete_id):
    before = hashes(w)
    had = {g: defs(w, g) for g in gids}
    got = ok(run(w, "element.get", {"id": delete_id}))
    ok(run(w, "element.delete", {"id": delete_id}))
    gone = hashes(w)
    assert gone == fresh_hashes(w)
    assert all(defs(w, g) == had[g] for g in gids if g != delete_id)   # 나눠 쓰던 쪽은 그대로다
    for _ in range(2):
        ok(run(w, "history.undo", {}))
        assert hashes(w) == before == fresh_hashes(w)
        assert {g: defs(w, g) for g in gids} == had
        assert ok(run(w, "element.get", {"id": delete_id})) == got
        ok(run(w, "history.redo", {}))
        assert hashes(w) == gone
    ok(run(w, "history.undo", {}))
    reopen(w)
    assert hashes(w) == before
    assert {g: defs(w, g) for g in gids} == had
    w.export("back.ifc")


@pytest.mark.parametrize("schema", ["IFC4", "IFC2X3"])
@pytest.mark.parametrize("kind", KINDS)
def test_값이_여럿인_속성이_있는_요소를_지우고_되돌린다(tmp_path, clean, kind, schema):
    f = parse(clean[schema])
    add_raw(f, [f.by_guid(F.W2)], "Aa_Held", single(f, "first", "IfcLabel", "1"), kinds(f)[kind](), single(f, "last", "IfcLabel", None))
    add_raw(f, [f.by_guid(F.W2)], "Zz_Single", single(f, "s", "IfcLabel", "v"))
    w = load(tmp_path, text_of(f))
    roundtrip(w, [F.W2], F.W2)


@pytest.mark.parametrize("schema", ["IFC4", "IFC2X3"])
@pytest.mark.parametrize("share", ["rel", "two_rels", "prop", "unnamed", "type", "enum_shared"])
def test_나눠_쓰는_속성셋과_타입의_속성셋(tmp_path, clean, share, schema):
    f = parse(clean[schema])
    a, b = f.by_guid(F.W2), f.by_guid(F.W3)
    enum = kinds(f)["enum_plain"]
    if share == "rel":
        add_raw(f, [a, b], "Shared", single(f, "s", "IfcLabel", "v"))
    elif share == "enum_shared":
        add_raw(f, [a, b], "Shared", enum())
    elif share == "two_rels":
        ps = add_raw(f, [a], "Shared", single(f, "s", "IfcLabel", "v"), single(f, "t", "IfcLabel", "w"))
        f.create_entity("IfcRelDefinesByProperties", GlobalId=ifcopenshell.guid.new(), OwnerHistory=a.OwnerHistory, RelatedObjects=[b],
                        RelatingPropertyDefinition=ps)
    elif share == "prop":
        p, q = enum(), single(f, "s", "IfcLabel", "v")
        add_raw(f, [a], "One", p, q)
        add_raw(f, [b], "Two", p, q)
    elif share == "unnamed":
        ps = add_raw(f, [a], "x", enum(), single(f, "s", "IfcLabel", "v"))
        ps.Name = None
        ps.HasProperties[1].Name = ""
    else:
        add_raw(f, [a], "Aa_Own", enum())
        ps = f.create_entity("IfcPropertySet", GlobalId=ifcopenshell.guid.new(), OwnerHistory=a.OwnerHistory, Name="OnType",
                             HasProperties=[enum(), single(f, "s", "IfcLabel", "v")])
        t = f.create_entity("IfcWallType", GlobalId=ifcopenshell.guid.new(), OwnerHistory=a.OwnerHistory, Name="T1", HasPropertySets=[ps],
                            PredefinedType="STANDARD")
        f.create_entity("IfcRelDefinesByType", GlobalId=ifcopenshell.guid.new(), OwnerHistory=a.OwnerHistory, RelatedObjects=[a, b], RelatingType=t)
    w = load(tmp_path, text_of(f))
    roundtrip(w, [F.W2, F.W3], F.W2)


def test_공유_속성셋을_가진_두_요소를_한꺼번에_지우고_되돌린다(tmp_path, clean):
    f = parse(clean["IFC4"])
    add_raw(f, [f.by_guid(F.W2), f.by_guid(F.W3)], "Shared", kinds(f)["enum_plain"]())
    w = load(tmp_path, text_of(f))
    before = hashes(w)
    had = [defs(w, F.W2), defs(w, F.W3)]
    assert dispatch.run_batch(w.env, [{"command": "element.delete", "args": {"id": i}} for i in (F.W2, F.W3)], project=PROJECT)["ok"]
    assert hashes(w) == fresh_hashes(w)
    ok(run(w, "history.undo", {}))
    assert hashes(w) == before == fresh_hashes(w)
    assert [defs(w, F.W2), defs(w, F.W3)] == had


def test_값이_여럿인_속성의_직접_편집은_계속_거절한다(tmp_path, clean):
    f = parse(clean["IFC4"])
    add_raw(f, [f.by_guid(F.W2)], "Aa_Held", kinds(f)["enum_plain"]())
    w = load(tmp_path, text_of(f))
    before = hashes(w)
    for name, args in (("pset.set", {"id": F.W2, "pset": "Aa_Held", "prop": "Status", "value": "x"}),
                       ("pset.delete", {"id": F.W2, "pset": "Aa_Held", "prop": "Status"})):
        assert run(w, name, args)["error"]["code"] == "UNSUPPORTED"
    assert hashes(w) == before


def test_지우기_dry_run_은_속성을_남긴다(tmp_path, clean):
    f = parse(clean["IFC4"])
    add_raw(f, [f.by_guid(F.W2)], "Aa_Held", kinds(f)["table"]())
    w = load(tmp_path, text_of(f))
    before, had = hashes(w), defs(w, F.W2)
    assert run(w, "element.delete", {"id": F.W2}, dry_run=True)["ok"]
    assert hashes(w) == before and defs(w, F.W2) == had
