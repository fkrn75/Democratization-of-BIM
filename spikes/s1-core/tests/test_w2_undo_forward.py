# SPDX-License-Identifier: MPL-2.0
"""W2 백열두 번째 PR(baseline.md 171절): 결함 파일에서 편집 직후의 살아 있는 세션과 다시 연 세션의 IFC 가 같다.

합성 좌표만 쓴다."""
import ifcopenshell
import pytest

from dobim_core import fixture as F
from test_w2_defect_undo import exported, ifc_hash, imported, ok, reopened_hash, run
from test_w2_import_robust import S, args_of, clean, edit, first  # noqa: F401  (clean 은 픽스처)


# ------------------------------------------------------------ 결함 파일: 편집 직후 = 다시 연 것


def check_live_is_fresh(w, name: str, args: dict) -> None:
    ifc_hash(w)
    run(w, name, args)
    live = ifc_hash(w)
    assert reopened_hash(w) == live


@pytest.mark.parametrize("end,gone", [(5, F.W1), (6, F.W2)])
def test_한쪽_끝이_빈_조인_관계는_벽을_지운_직후와_다시_연_것이_같다(tmp_path, clean, end, gone):
    rel = first(clean, "IFCRELCONNECTSPATHELEMENTS")
    w = imported(tmp_path, edit(clean, rel, end, "$"))
    check_live_is_fresh(w, "element.delete", {"id": gone})
    run(w, "history.undo")
    assert all(r.RelatingElement is not None and r.RelatedElement is not None
               for r in exported(w, "a.ifc").by_type("IfcRelConnectsPathElements") if r.Description == "DoBIM wall join")


def test_대상이_빈_커튼월_재료_지정은_커튼월을_지운_직후와_다시_연_것이_같다(tmp_path_factory, tmp_path):
    src = S.Bench(tmp_path_factory.mktemp("cw"))
    S.build_authored(src)
    ok(src.run("curtain.create", {"id": "0" * 21 + "9", "level": F.LV1, "axis": [0, -8000, 6000, -8000], "height": 3000, "u_grid": {"rule": "count", "value": 3},
                                  "v_grid": {"rule": "count", "value": 2}}))
    text = src.export("a.ifc").read_text(encoding="utf-8")
    f = ifcopenshell.file.from_string(text)
    rel = next(r for r in f.by_type("IfcRelAssociatesMaterial") if r.RelatedObjects[0].is_a("IfcPlate"))
    curtain = f.by_type("IfcCurtainWall")[0].GlobalId
    w = imported(tmp_path, edit(text, str(rel.id()), 4, "()"))
    check_live_is_fresh(w, "element.delete", {"id": curtain})


def test_층_담기_관계에_제품이_아닌_것이_섞여도_편집_직후와_다시_연_것이_같다(tmp_path, clean):
    f = ifcopenshell.file.from_string(clean)
    rel = f.by_type("IfcRelContainedInSpatialStructure")[0]
    shape = f.by_type("IfcProductDefinitionShape")[0].id()
    body = next(line for line in clean.splitlines() if line.startswith(f"#{rel.id()}="))
    elements = args_of(body[body.index("(") + 1:body.rindex(")")])[4]
    w = imported(tmp_path, edit(clean, str(rel.id()), 4, f"{elements[:-1]},#{shape})"))
    check_live_is_fresh(w, "door.place", {"host": F.W1, "offset": 300, "width": 700, "height": 2000})
