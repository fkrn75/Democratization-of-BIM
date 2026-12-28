# SPDX-License-Identifier: MPL-2.0
"""W2 백열세 번째 PR(baseline.md 172절): 이름 없는 속성셋·속성이 있는 결함 파일.

합성 좌표만 쓴다."""
import ifcopenshell
import pytest

from dobim_core import fixture as F
from dobim_core.names import by_name, name_key
from test_w2_defect_undo import S, ifc_hash, imported, ok, reopened_hash, run


@pytest.fixture(scope="module")
def authored(tmp_path_factory) -> str:
    """저작 픽스처를 내보낸 뒤 벽 W2 의 의도를 떼어 외래 벽으로 만든다."""
    src = S.Bench(tmp_path_factory.mktemp("src"))
    S.build_authored(src)
    f = ifcopenshell.file.from_string(src.export("a.ifc").read_text(encoding="utf-8"))
    for rel in list(f.by_guid(F.W2).IsDefinedBy):
        if getattr(rel, "RelatingPropertyDefinition", None) is not None and rel.RelatingPropertyDefinition.Name == "DoBIM_Intent":
            f.remove(rel)
    return f.to_string()


def with_unnamed(text: str, what: str, eid: str) -> str:
    """벽 eid 에 속성셋 하나를 붙이고, 그 속성셋 또는 속성 하나의 이름을 비운다."""
    f = ifcopenshell.file.from_string(text)
    wall = f.by_guid(eid)
    props = [f.create_entity("IfcPropertySingleValue", Name="a", NominalValue=f.create_entity("IfcLabel", "1")),
             f.create_entity("IfcPropertySingleValue", Name="b", NominalValue=f.create_entity("IfcLabel", "2"))]
    pset = f.create_entity("IfcPropertySet", GlobalId="3" + "A" * 21, Name="Aaa", HasProperties=props)
    f.create_entity("IfcRelDefinesByProperties", GlobalId="3" + "B" * 21, RelatedObjects=[wall], RelatingPropertyDefinition=pset)
    other = f.create_entity("IfcPropertySet", GlobalId="3" + "C" * 21, Name="Bbb",
                            HasProperties=[f.create_entity("IfcPropertySingleValue", Name="c", NominalValue=f.create_entity("IfcLabel", "3"))])
    f.create_entity("IfcRelDefinesByProperties", GlobalId="3" + "D" * 21, RelatedObjects=[wall], RelatingPropertyDefinition=other)
    if what == "pset":
        pset.Name = None
    else:
        props[1].Name = None
    return f.to_string()


def test_이름_열쇠는_글의_순서를_바꾸지_않고_빈_이름을_뒤에_둔다():
    names = ["b", "가", "a", "Z", "Pset_WallCommon", ""]
    assert sorted(names, key=name_key) == sorted(names)
    assert sorted([None, "b", 3, "a"], key=name_key)[:2] == ["a", "b"]
    assert [k for k, _ in by_name([(None, 1), ("x", 2)])] == ["x", None]


@pytest.mark.parametrize("what", ["pset", "prop"])
def test_외래_요소의_이름_없는_속성셋은_조회와_해시에서_내부_오류를_내지_않는다(tmp_path, authored, what):
    w = imported(tmp_path, with_unnamed(authored, what, F.W2))
    assert w.env.engine("p.dobim").st.el[F.W2]["origin"] == "foreign"
    before = ifc_hash(w)
    run(w, "element.get", {"id": F.W2})
    run(w, "pset.set", {"id": F.W2, "pset": "Ccc", "prop": "d", "value": "4"})
    ifc_hash(w)
    run(w, "history.undo")
    assert ifc_hash(w) == before
    assert reopened_hash(w) == before


@pytest.mark.parametrize("what", ["pset", "prop"])
def test_이름_없는_속성셋이_붙은_저작_요소를_지우고_되돌리면_다시_연_것과_같다(tmp_path, authored, what):
    w = imported(tmp_path, with_unnamed(authored, what, F.W3))
    assert w.env.engine("p.dobim").st.el[F.W3]["origin"] == "authored"
    before = ifc_hash(w)
    run(w, "element.get", {"id": F.W3})
    run(w, "element.delete", {"id": F.W3})
    ifc_hash(w)
    run(w, "history.undo")
    after = ifc_hash(w)
    run(w, "element.get", {"id": F.W3})
    assert reopened_hash(w) == after
    assert after == before
