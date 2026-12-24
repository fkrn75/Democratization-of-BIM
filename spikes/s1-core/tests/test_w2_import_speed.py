# SPDX-License-Identifier: MPL-2.0
"""W2 백여덟 번째 PR(baseline.md 167절): 가져오기의 속도. 임시 투영의 묶음 쓰기와 색인 확인의 목록 재사용이 결과를 바꾸지 않는다.

합성 좌표만 쓴다."""
import json

import ifcopenshell
import ifcopenshell.guid
import pytest

import test_w2_import_trust as T
from test_solid_ops import ROLLER
import scenarios as S  # noqa: E402
from dobim_core import fixture as F, globalid as GI, validate_fast as VF
from dobim_core.foreign import plan_import
from dobim_core.ifc_model import IfcModel, open_ifc_bytes

exported = T.exported   # 모양 개구부·독립 개구·리빌·문·창·지붕·천장이 모두 있는 내보낸 파일(fixture)


def tampered(text: str) -> str:
    """형상이 의도와 다른 요소, 의도를 해석할 수 없는 요소, 개구가 없어진 호스트를 섞는다."""
    f = ifcopenshell.file.from_string(text)
    for door in f.by_type("IfcDoor")[:1]:
        door.OverallWidth = door.OverallWidth + 50.0
    props = [p for p in f.by_type("IfcPropertySingleValue") if p.Name == "Intent"]
    props[-1].NominalValue = f.create_entity("IfcLabel", "{")
    op = [o for o in f.by_type("IfcOpeningElement") if not o.HasFillings][0]
    for rel in list(op.VoidsElements):
        f.remove(rel)
    f.remove(op)
    return f.to_string()


@pytest.mark.parametrize("edit", [False, True])
def test_묶음_쓰기를_꺼도_계획이_같다(exported, monkeypatch, edit):
    text = tampered(exported["IFC4"]) if edit else exported["IFC4"]
    data = GI.prepare_import(text.encode("utf-8"))
    used = []
    orig = IfcModel.begin_bulk
    monkeypatch.setattr(IfcModel, "begin_bulk", lambda self: used.append(orig(self)) or used[-1])
    fast = plan_import(data)
    assert used and used[0] is True
    monkeypatch.setattr(IfcModel, "begin_bulk", lambda self: False)
    slow = plan_import(data)
    for k in ("rows", "rels", "warnings", "detached", "skeleton", "skipped", "index_ok"):
        assert getattr(fast, k) == getattr(slow, k), k
    assert bool(fast.detached) is edit


def test_긴_목록의_색인_확인은_남은_항목을_놓치지_않는다(exported):
    """집합 관계의 목록이 8개를 넘어 한 번만 읽는 길: 정상은 참, 같은 번호를 두 번 써 색인만 남은 항목이 있으면 거짓."""
    f = ifcopenshell.file.from_string(exported["IFC4"])
    rel = f.by_type("IfcBuilding")[0].IsDecomposedBy[0]
    extra = [f.create_entity("IfcBuildingStorey", ifcopenshell.guid.new(), None, f"층{i}") for i in range(10)]
    rel.RelatedObjects = list(rel.RelatedObjects) + extra
    lines = f.to_string().split("\n")
    at = next(i for i, x in enumerate(lines) if x.startswith(f"#{rel.id()}="))
    head, body = lines[at].split("=", 1)
    before, refs = body.split(",(", 1)
    refs, after = refs.split(")", 1)
    refs = refs.split(",")
    assert len(refs) > 8
    assert VF.index_consistent(open_ifc_bytes("\n".join(lines).encode("utf-8"))) is True
    fewer = ",".join(refs[:-1])
    lines.insert(at, f"{head}={before},({fewer}){after}")   # 앞 줄이 남는다: 뒤 줄에만 있는 층에는 색인만 남는다
    assert VF.index_consistent(open_ifc_bytes("\n".join(lines).encode("utf-8"))) is False


def test_자립_패밀리_인스턴스와_같은_층의_요소도_묶음_쓰기에서_담김을_잃지_않는다(tmp_path):
    """일괄로 미뤄 담는 자립 인스턴스와 묶음 쓰기가 같은 층 관계를 고친다: 모아 둔 목록이 미뤄 담은 것을 덮어쓰면 분리된다."""
    b = S.Bench(tmp_path)
    try:
        S.build_authored(b)
        (tmp_path / "f.json").write_text(json.dumps(ROLLER, ensure_ascii=False), encoding="utf-8")
        tid = T.ok(b.run("family.register", {"path": "f.json", "type_values": {"dia": 250}}))["id"]
        for x in (1000, 2500):
            T.ok(b.run("family.place", {"type": tid, "level": F.LV1, "position": [x, 6000]}))
        out = b.export("fam.ifc")
        r = T.ok(b.import_ifc("fam.ifc", "imp.dobim"))
        assert r["elements"]["detached"] == 0 and not r["warnings"], r
        assert b.export("again.ifc", "imp.dobim").read_bytes() == out.read_bytes()
    finally:
        b.close()
