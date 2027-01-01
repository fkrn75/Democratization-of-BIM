# SPDX-License-Identifier: MPL-2.0
"""W2 백열여섯 번째 PR(baseline.md 175절): 되살린 요소의 속성이 고치기 전과 다르게 읽히면, 맞지 않을 것이 뻔한 견주기를 건너뛰고 바로 다시 만든다.

합성 좌표만 쓴다."""
import ifcopenshell
import ifcopenshell.guid

from dobim_core.ifc_model import IfcModel

from test_w2_broken_rels import Bench, W1, clean, ok  # noqa: F401


def with_empty_property(text: str) -> str:
    """W1 에 값이 빈($) 속성 하나를 담은 속성셋을 더한다(지우기를 되돌려도 로그의 값으로는 되살릴 수 없다)."""
    f = ifcopenshell.file.from_string(text)
    prop = f.create_entity("IfcPropertySingleValue", "E", None, None, None)
    ps = f.create_entity("IfcPropertySet", ifcopenshell.guid.new(), None, "Probe", None, [prop])
    f.create_entity("IfcRelDefinesByProperties", ifcopenshell.guid.new(), None, None, None, [f.by_guid(W1)], ps)
    return f.to_string()


def test_되살린_벽의_첫_읽기는_전체_해시를_계산하지_않는다(tmp_path, clean, monkeypatch):
    w = Bench(tmp_path, with_empty_property(clean["IFC4"]))
    assert w.imported["ok"], w.imported
    ok(w.run("model.hash"))
    before = ok(w.run("element.get", {"id": W1}))["psets"]
    assert before["Probe"] == {"E": None}, before
    ok(w.run("element.delete", {"id": W1}))
    ok(w.run("history.undo"))
    calls = []
    real = IfcModel.semantic_hash
    monkeypatch.setattr(IfcModel, "semantic_hash", lambda self: calls.append(1) or real(self))
    assert ok(w.run("element.get", {"id": W1}))["psets"] == before
    assert not calls
    monkeypatch.setattr(IfcModel, "semantic_hash", real)
    w.same_as_reopened()
