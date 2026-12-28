# SPDX-License-Identifier: MPL-2.0
"""W2 백열네 번째 PR(baseline.md 173절): 이름 없는·형이 맞지 않는 속성에서 INTERNAL 이 나지 않고, 결함 파일의 편집 직후가 다시 연 세션과 같다.

합성 좌표만 쓴다."""
import sys
from pathlib import Path

import ifcopenshell
import ifcopenshell.api.pset as api_pset
import ifcopenshell.guid
import pytest

from dobim_core import dispatch, fixture as F

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
import scenarios as S  # noqa: E402


def ok(r):
    assert r["ok"], r
    return r["result"]


@pytest.fixture(scope="module")
def clean(tmp_path_factory):
    w = S.Bench(tmp_path_factory.mktemp("psetgaps"))
    S.build_authored(w)
    return w.export("a.ifc").read_text(encoding="utf-8")


def parse(text: str):
    return ifcopenshell.file.from_string(text)


def no_intent(f, gid: str) -> None:
    """요소의 의도 속성셋을 떼어 외래 요소로 가져오게 한다."""
    for rel in list(f.by_guid(gid).IsDefinedBy):
        if getattr(rel, "RelatingPropertyDefinition", None) is not None and rel.RelatingPropertyDefinition.Name == "DoBIM_Intent":
            f.remove(rel)


def load(tmp_path, f) -> S.Bench:
    w = S.Bench(tmp_path)
    (w.ws / "s.ifc").write_text(f.to_string(), encoding="utf-8")
    ok(w.import_ifc("s.ifc"))
    return w


def model_hash(w) -> str:
    return ok(w.run("model.hash", {}))["ifc"]


def reopened(w) -> str:
    w.env.close()
    w.env = dispatch.Env(w.ws, "s2")
    return model_hash(w)


def run_confirm(w, name, args):
    r = w.run(name, args)
    if not r["ok"] and r["error"]["code"] == "CONFIRM_REQUIRED":
        r = w.run(name, args, confirm=r["error"]["details"]["confirm_token"])
    return r


def add_pset(f, product, name, props: dict):
    ps = api_pset.add_pset(f, product=product, name=name)
    api_pset.edit_pset(f, pset=ps, properties=props)
    return ps


def add_raw(f, product, name, *props):
    ps = f.create_entity("IfcPropertySet", GlobalId=ifcopenshell.guid.new(), Name=name, HasProperties=list(props))
    f.create_entity("IfcRelDefinesByProperties", GlobalId=ifcopenshell.guid.new(), RelatedObjects=[product], RelatingPropertyDefinition=ps)
    return ps


def single(f, name, measure, value):
    return f.create_entity("IfcPropertySingleValue", Name=name, NominalValue=None if value is None else f.create_entity(measure, value))


# ---------------------------------------------------------------- 조회
@pytest.mark.parametrize("limit", [1, 2, 3])
def test_속성_쪽_넘김은_이름_없는_속성셋과_속성에서도_빠짐없다(tmp_path, clean, limit):
    f = parse(clean)
    wall = f.by_guid(F.W2)
    made = [add_pset(f, wall, n, {"p1": "x", "p2": "y", "p3": "z"}) for n in ("Aa_One", "Bb_Two", "Cc_Three")]
    made[0].HasProperties[0].Name = ""
    made[1].Name = None
    made[2].HasProperties[1].Name = ""
    w = load(tmp_path, f)
    full = w.run("element.get", {"id": F.W2, "limit": 500})
    want = [(s, p, v) for s, d in ok(full)["psets"].items() for p, v in d.items()]
    got, cursor = [], None
    for _ in range(100):
        r = w.run("element.get", {"id": F.W2, "limit": limit, **({"cursor": cursor} if cursor else {})})
        got += [(s, p, v) for s, d in ok(r)["psets"].items() for p, v in d.items()]
        cursor = r["page"]["next_cursor"]
        if not cursor:
            break
    assert got == want and len(got) >= 9


def test_재료_목록은_커서로_이어_읽는다(tmp_path):
    w = S.Bench(tmp_path)
    S.build_authored(w)
    for name in ("가", "나", "다"):
        ok(w.run("material.define", {"name": name, "color": [10, 20, 30]}))
    want = [x["name"] for x in ok(w.run("material.list", {}))["items"]]
    got, cursor = [], None
    for _ in range(100):
        r = w.run("material.list", {"limit": 1, **({"cursor": cursor} if cursor else {})})
        got += [x["name"] for x in ok(r)["items"]]
        cursor = r["page"]["next_cursor"]
        if not cursor:
            break
    assert got == want and len(got) >= 3


# ---------------------------------------------------------------- 쓰기
def rich(clean):
    f = parse(clean)
    wall = f.by_guid(F.W2)
    no_intent(f, F.W2)
    label = lambda v: f.create_entity("IfcLabel", v)
    enum = f.create_entity("IfcPropertyEnumeration", Name="e", EnumerationValues=[label("a"), label("b")])
    add_raw(f, wall, "Zz_Kinds",
            f.create_entity("IfcPropertyEnumeratedValue", Name="enum", EnumerationValues=[label("a")], EnumerationReference=enum),
            f.create_entity("IfcPropertyListValue", Name="list", ListValues=[label("a")]),
            f.create_entity("IfcPropertyBoundedValue", Name="bounded", UpperBoundValue=f.create_entity("IfcReal", 2.0)),
            single(f, "logical", "IfcLogical", True), single(f, "unknown", "IfcLogical", "UNKNOWN"), single(f, "empty", "IfcLabel", None))
    add_pset(f, wall, "Pset_WindowCommon", {"ThermalTransmittance": 0.2})
    return f


@pytest.mark.parametrize("pset,prop,value,code", [
    ("Zz_Kinds", "enum", "b", "UNSUPPORTED"), ("Zz_Kinds", "list", 1, "UNSUPPORTED"), ("Zz_Kinds", "bounded", 1.0, "UNSUPPORTED"),
    ("Zz_Kinds", "unknown", "x", "CONSTRAINT"), ("Pset_WindowCommon", "ThermalTransmittance", "높음", "CONSTRAINT"),
    ("Pset_WindowCommon", "ThermalTransmittance", "", "CONSTRAINT")])
def test_처리하지_못하는_속성_쓰기는_원인을_알리고_아무것도_바꾸지_않는다(tmp_path, clean, pset, prop, value, code):
    w = load(tmp_path, rich(clean))
    before = model_hash(w)
    rev = ok(w.run("history.list", {"limit": 1}))["items"][0]
    args = {"id": F.W2, "pset": pset, "prop": prop, "value": value}
    for extra in ({"dry_run": True}, {}):
        r = w.run("pset.set", args, **extra)
        assert not r["ok"] and r["error"]["code"] == code, r
        assert f"{pset}.{prop}" in r["error"]["message"]
    r = dispatch.run_batch(w.env, [{"name": "pset.set", "args": args}], project="p.dobim")
    assert not r["ok"] and r["error"]["code"] == code, r
    assert model_hash(w) == before and ok(w.run("history.list", {"limit": 1}))["items"][0] == rev
    assert reopened(w) == before


@pytest.mark.parametrize("prop,value", [("logical", "글"), ("logical", 3), ("logical", False), ("logical", None),
                                        ("empty", "글"), ("empty", 3)])
def test_논리_속성과_빈_속성의_쓰기는_되돌리면_원래와_같다(tmp_path, clean, prop, value):
    w = load(tmp_path, rich(clean))
    before = model_hash(w)
    name, args = ("pset.delete", {"id": F.W2, "pset": "Zz_Kinds", "prop": prop}) if value is None else (
        "pset.set", {"id": F.W2, "pset": "Zz_Kinds", "prop": prop, "value": value})
    ok(w.run(name, args, dry_run=True))
    assert model_hash(w) == before
    ok(run_confirm(w, name, args))
    after = model_hash(w)
    assert reopened(w) == after
    ok(w.run("history.undo", {}))
    assert model_hash(w) == before
    assert reopened(w) == before
    ok(w.run("history.redo", {}))
    assert model_hash(w) == after


def test_단일_값이_아닌_속성이_있는_요소의_삭제는_거절하고_바꾸지_않는다(tmp_path, clean):
    f = parse(clean)
    add_raw(f, f.by_guid(F.W3), "Zz_Kinds", f.create_entity("IfcPropertyListValue", Name="list", ListValues=[f.create_entity("IfcLabel", "a")]))
    w = load(tmp_path, f)
    before = model_hash(w)
    r = run_confirm(w, "element.delete", {"id": F.W3})
    assert not r["ok"] and r["error"]["code"] == "UNSUPPORTED" and "Zz_Kinds" in r["error"]["message"], r
    assert model_hash(w) == before
    assert reopened(w) == before


def test_이름_없는_속성이_있는_요소를_지우고_되돌린다(tmp_path, clean):
    f = parse(clean)
    made = [add_pset(f, f.by_guid(F.W3), n, {"p1": "x", "p2": "y"}) for n in ("Aa_One", "Bb_Two")]
    made[0].HasProperties[0].Name = ""
    made[1].Name = None
    w = load(tmp_path, f)
    before = model_hash(w)
    ok(run_confirm(w, "element.delete", {"id": F.W3}))
    after = model_hash(w)
    assert reopened(w) == after
    ok(w.run("history.undo", {}))
    assert model_hash(w) == before
    assert reopened(w) == before


# ---------------------------------------------------------------- 결함 파일: 편집 직후 = 다시 연 세션
def test_건물이_없는_파일에서_지우기를_되돌릴_수_있다(tmp_path, clean):
    f = parse(clean)
    f.remove(f.by_type("IfcBuilding")[0])
    w = load(tmp_path, f)
    items = ok(w.run("element.query", {"limit": 500}))["items"]
    targets = [next(x["id"] for x in items if x["kind"] == k and "origin" not in x) for k in ("door", "wall")]
    for eid in targets:
        before = model_hash(w)
        ok(run_confirm(w, "element.delete", {"id": eid}))
        ok(w.run("history.undo", {}))
        assert model_hash(w) == before, eid
        assert reopened(w) == before, eid


def test_외래_요소가_표현_지도를_쓰는_타입을_지워도_다시_연_것과_같다(tmp_path):
    src = S.Bench(tmp_path / "src")
    S.build_authored(src)
    inst = "2" + "0" * 19 + "w2"
    ok(src.run("family.place", {"id": inst, "family": "window.framed", "type_values": {"width": 1200, "height": 1200}, "host": F.W2, "offset": 2000, "elevation": 800}))
    f = parse(src.export("a.ifc").read_text(encoding="utf-8"))
    no_intent(f, inst)
    w = load(tmp_path / "w", f)
    ftype = next(x["id"] for x in ok(w.run("element.query", {"kind": "ftype"}))["items"])
    before = model_hash(w)
    ok(run_confirm(w, "element.delete", {"id": ftype}))
    after = model_hash(w)
    assert reopened(w) == after
    ok(w.run("history.undo", {}))
    assert model_hash(w) == before
    assert reopened(w) == before
