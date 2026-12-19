# SPDX-License-Identifier: MPL-2.0
"""W2 아흔일곱 번째 PR(가져온 프로젝트에서 호스트 벽 삭제를 되돌린 뒤 라이브 IFC 와 새로 연 엔진의 IFC 불일치 수정, baseline.md 155.8 ① -> 156절).

가져온(외래 기반) 프로젝트에서 벽 스윕(IfcCovering 마감재 + IfcRelCoversBldgElements)이 붙은 호스트 벽을 지웠다가 되돌리면 라이브 IFC 에 대상이 빈
IfcRelCoversBldgElements(IFC4 `RelatedCoverings : SET [1:?]` 위반)가 남았고, 다음 투영이 같은 GlobalId 의 관계를 하나 더 만들어 GlobalId 도 겹쳤다.
원인: 지우기 전 외래 부속 스냅숏(capture_attachments)이 투영이 소유한 스윕 덮개 관계까지 외래 관계로 떴다. 지우면 부속(덮개)이 먼저 사라져 되돌릴 때 대상이 없다.
파일을 새로 열면 원본 IFC 의 관계가 그대로 있어 이 문제가 없다(라이브와 새로 열기는 언제나 같아야 한다).
1. 최소 재현: 가져온 프로젝트의 호스트 벽 삭제 -> 되돌리기 -> 다시 하기 -> 되돌리기, 라이브 = 새로 열기(엔티티 다중집합까지)
2. 같은 부류 훑기: 가져온 프로젝트의 요소를 하나씩 삭제·되돌리기·다시 하기(매 단계 flush·flush 없이), 다른 도구가 붙인 관계(타입·수량 세트·분류·그룹·덮개·
   실 경계·연결·문서·재료·스타일)가 붙은 요소의 삭제도 같다
3. 보 삭제 뒤 고아 프로필(이름 있는 프로필은 ifcopenshell 이 남긴다)
4. 가져온 프로젝트의 무작위 편집 열(삭제·되돌리기·다시 하기 포함): 증분 flush = 전체 순회 쌍둥이 = 새로 연 엔진
5. 내보낸 IFC4·IFC2X3 가 스키마 검증을 통과한다
합성 데이터만 쓴다."""
import random
import shutil
from collections import Counter
from pathlib import Path

import ifcopenshell
import ifcopenshell.api.classification as api_class
import ifcopenshell.api.document as api_doc
import ifcopenshell.api.group as api_group
import ifcopenshell.api.material as api_material
import ifcopenshell.api.pset as api_pset
import ifcopenshell.api.root as api_root
import ifcopenshell.api.spatial as api_spatial
import ifcopenshell.api.type as api_type
import ifcopenshell.guid
import ifcopenshell.validate as IV
import pytest

import kit
import test_w2_flush_spec_incremental as T
from test_w2_flush_spec_incremental import projlog  # noqa: F401  (픽스처 재사용: IfcModel.project 호출 기록)
from dobim_core import fixture as F
from dobim_core.engine import Engine

WIN, COL, WIN2, DOOR, DOOR2 = (kit.mkid("9", n) for n in (90, 91, 92, 93, 94))
BEAM = kit.mkid("9", 37)
SWEEP = kit.mkid("9", 74)
CURT = kit.mkid("9", 22)


def ok(r):
    assert r["ok"], r
    return r["result"]


# ---------------------------------------------------------------- 도구
def authored(tmp_path, name="src.dobim"):
    """기준 프로젝트(여러 요소 종류 + 벽 스윕 + 모델 그룹 + 창 하나·기둥 하나: T.build_all)에 창 하나·문 둘을 더 놓고 투영한 저작 세션."""
    s = T.build_twin(tmp_path, name)
    for a in (dict(id=WIN2, family="window.fixed", host=F.W3, offset=2500), dict(id=DOOR, family="door.single", host=F.W2, offset=1200),
              dict(id=DOOR2, family="door.single", host=F.W2, offset=2600)):
        ok(s.run("family.place", a))
    s.eng.flush_ifc()
    return s


def export_ifc(s, path_name="t.ifc"):
    r = s.run("ifc.export", {"path": path_name})
    if not r["ok"]:
        r = s.run("ifc.export", {"path": path_name}, confirm=r["error"]["details"]["confirm_token"])
    assert r["ok"], r
    return r


def gid_map(s, f) -> dict:
    """저작 세션의 요소 id -> 내보낸 파일의 GlobalId. 내보낼 때 유효하지 않은 id(슬래브·실 등)는 다시 매겨지므로 (클래스, 이름)이 하나뿐인 요소를 이름으로 짝짓는다."""
    out = {}
    for eid, ent in s.eng.ifc.ents.items():
        cand = [x for x in f.by_type(ent.is_a(), include_subtypes=False) if x.Name == ent.Name and ent.Name]
        if len(cand) == 1:
            out[eid] = cand[0].GlobalId
    return out


def import_project(tmp_path, ifc_path, name="imp.dobim"):
    """IFC 를 가져와 프로젝트 파일(.dobim)을 만들고 그 경로를 돌려준다."""
    from dobim_core import dispatch
    env = dispatch.Env(tmp_path, "t")
    try:
        ok(dispatch.run(env, "ifc.import", {"source": str(ifc_path), "path": name}))
    finally:
        env.close()
    return tmp_path / name


@pytest.fixture(scope="module")
def exported(tmp_path_factory):
    """기준 프로젝트를 한 번 내보낸 IFC 와 id -> GlobalId 지도(변형마다 복사해 쓴다)."""
    d = tmp_path_factory.mktemp("w2cs_src")
    s = authored(d)
    try:
        export_ifc(s)
        f = ifcopenshell.open(str(d / "t.ifc"))
        return d / "t.ifc", gid_map(s, f)
    finally:
        s.close()


def imported_session(tmp_path, exported, mutate=None, name="imp.dobim"):
    """내보낸 IFC 를 (선택) 다른 도구가 고친 것처럼 mutate(f, E) 로 고쳐 가져온 프로젝트 세션. E(id) = 그 요소의 IFC 엔티티."""
    src, gm = exported
    p = tmp_path / "t.ifc"
    shutil.copy(src, p)
    if mutate is not None:
        f = ifcopenshell.open(str(p))
        mutate(f, lambda eid: f.by_guid(gm.get(eid, eid)))
        f.write(str(p))
    return open_imported(import_project(tmp_path, p, name))


def open_imported(path):
    s = kit.Session(path, create=False)
    assert s.eng.ifc.base_mode
    s.eng.flush_ifc()
    return s


def problems(eng) -> list:
    """IFC 안의 문제: GlobalId 중복, 1개 이상을 요구하는 집합 속성이 빈 관계, IFC4 express 위반(GlobalId 형식·표면 스타일 항목은 기존 시험과 같은 이유로 뺀다)."""
    f = eng.ifc.f
    out = []
    ids = Counter(e.GlobalId for e in f.by_type("IfcRoot"))
    out += [f"GlobalId 중복 {g}" for g, n in ids.items() if n > 1]
    sch = ifcopenshell.ifcopenshell_wrapper.schema_by_name(f.schema_identifier)
    req: dict = {}
    for r in f.by_type("IfcRelationship"):
        c = r.is_a()
        if c not in req:
            req[c] = [a.name() for a in sch.declaration_by_name(c).as_entity().all_attributes()
                      if isinstance(a.type_of_attribute(), ifcopenshell.ifcopenshell_wrapper.aggregation_type) and a.type_of_attribute().bound1() >= 1]
        out += [f"빈 관계 {c}.{k}" for k in req[c] if not getattr(r, k)]
    lg = IV.json_logger()
    IV.validate(f, lg, express_rules=True)
    out += [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"]
            and "IfcSurfaceStyle" not in x["message"]]
    return out


def table(eng) -> Counter:
    """엔티티 다중집합(번호·GlobalId 를 뺀 클래스·속성). 라이브에만 있는 고아 엔티티도 잡는다(IFC 의미 해시는 보지 못한다)."""
    rows = []
    for e in eng.ifc.f:
        info = e.get_info(recursive=False, include_identifier=False)
        cls = info.pop("type")
        txt = []
        for k, v in sorted(info.items()):
            if k == "GlobalId":
                continue
            if hasattr(v, "is_a"):
                v = f"<{v.is_a()}>"
            elif isinstance(v, tuple):
                v = tuple(sorted(f"<{x.is_a()}>" if hasattr(x, "is_a") else str(x) for x in v))
            txt.append(f"{k}={v}")
        rows.append((cls, "; ".join(txt)))
    return Counter(rows)


def check(s, label, *, multiset=True, express=True):
    """flush 한 뒤 라이브 IFC = 파일을 새로 연 엔진(의미 해시 + 엔티티 다중집합), 라이브 IFC 에 문제(중복 GlobalId·빈 관계·express 위반)가 없다."""
    s.eng.flush_ifc()
    ref = Engine(s.path, "ref")
    try:
        ref.flush_ifc()
        assert s.eng.ifc_hash() == ref.ifc_hash(), f"{label}: 라이브 IFC 가 새로 연 엔진과 다르다"
        if multiset:
            a, b = table(s.eng), table(ref)
            assert a == b, f"{label}: 엔티티가 다르다 라이브에만={sorted((a - b).items())[:3]} 새로연쪽에만={sorted((b - a).items())[:3]}"
    finally:
        ref.close()
    if express:
        assert problems(s.eng) == [], f"{label}: {problems(s.eng)[:3]}"
    else:   # 값싼 검사만: GlobalId 중복·빈 관계
        f = s.eng.ifc.f
        ids = Counter(e.GlobalId for e in f.by_type("IfcRoot"))
        assert not [g for g, n in ids.items() if n > 1], f"{label}: GlobalId 중복"
        assert not [r for r in f.by_type("IfcRelCoversBldgElements") if not r.RelatedCoverings], f"{label}: 빈 덮개 관계"


def cycle(s, eid, label, *, lazy=False, express=True):
    """삭제 -> 되돌리기 -> 다시 하기 -> 되돌리기. lazy 면 단계 사이에 flush 하지 않고(삭제+되돌리기, 다시 하기+되돌리기) 한 번씩만 본다."""
    ok(s.run("element.delete", {"id": eid}))
    if not lazy:
        check(s, f"{label} 삭제", express=express)
    ok(s.run("history.undo", {}))
    check(s, f"{label} 되돌리기", express=express)
    ok(s.run("history.redo", {}))
    if not lazy:
        check(s, f"{label} 다시 하기", express=express)
    ok(s.run("history.undo", {}))
    check(s, f"{label} 다시 되돌리기", express=express)


# ---------------------------------------------------------------- 1. 최소 재현
def covers(eng):
    return [(r.GlobalId, r.RelatingBuildingElement.GlobalId, sorted(c.GlobalId for c in r.RelatedCoverings or ()))
            for r in eng.ifc.f.by_type("IfcRelCoversBldgElements")]


def test_1_재현_가져온_프로젝트의_스윕_벽을_지웠다_되돌려도_빈_덮개_관계가_남지_않는다(tmp_path, exported):
    """main 에서는 되돌린 뒤 RelatedCoverings 가 빈 IfcRelCoversBldgElements 가 라이브에만 남고(IFC4 위반), flush 가 같은 GlobalId 의 관계를 하나 더 만들었다."""
    s = imported_session(tmp_path, exported)
    try:
        before = covers(s.eng)
        assert len(before) == 1 and before[0][2], before   # 스윕 덮개 하나가 벽 W3 에 달려 있다
        ok(s.run("element.delete", {"id": F.W3}))
        s.eng.flush_ifc()
        assert covers(s.eng) == []                          # 호스트 벽과 함께 덮개와 그 관계가 사라진다
        ok(s.run("history.undo", {}))
        s.eng.flush_ifc()
        assert covers(s.eng) == before                       # 같은 GlobalId·같은 덮개로 하나만 돌아온다
        check(s, "되돌리기")
        ok(s.run("history.redo", {}))
        check(s, "다시 하기")
        ok(s.run("history.undo", {}))
        check(s, "다시 되돌리기")
        assert covers(s.eng) == before
    finally:
        s.close()


def test_1_flush_없이_되돌려도_빈_덮개_관계가_없다(tmp_path, exported):
    """지우고 곧바로 되돌린 직후(투영 전)에도 라이브 IFC 에 빈 관계가 없다: 투영 소유 관계는 되살리지 않는다."""
    s = imported_session(tmp_path, exported)
    try:
        ok(s.run("element.delete", {"id": F.W3}))
        ok(s.run("history.undo", {}))
        assert [r for r in s.eng.ifc.f.by_type("IfcRelCoversBldgElements") if not r.RelatedCoverings] == []
        check(s, "flush 없이 되돌린 뒤")
    finally:
        s.close()


def test_1_스윕만_지우고_되돌려도_같다(tmp_path, exported):
    s = imported_session(tmp_path, exported)
    try:
        cycle(s, SWEEP, "스윕 삭제")
    finally:
        s.close()


# ---------------------------------------------------------------- 2. 같은 부류 훑기: 가져온 프로젝트의 요소를 하나씩
def _ids(s):
    """가져온 프로젝트에서 지울 수 있는 요소 종류마다 하나 이상(벽은 조인 벽·호스트 벽·그룹 구성원 포함)."""
    g = T.GRID
    return [F.W1, F.W2, F.W3, g[8], g[0], F.D1, WIN, COL, DOOR, F.S1, F.SP1, F.ST1, F.RL1, F.RF1, F.SO1, CURT, kit.mkid("9", 25), BEAM, kit.mkid("9", 71), SWEEP, T.OP1]


@pytest.mark.parametrize("lazy", [False, True])
def test_2_가져온_프로젝트의_요소를_하나씩_지우고_되돌려도_라이브가_새로_연_엔진과_같다(tmp_path, exported, lazy):
    """요소 종류별 삭제 -> 되돌리기 -> 다시 하기 -> 되돌리기(매 단계 flush 하거나 하지 않거나). 보는 따로 본다(3)."""
    s = imported_session(tmp_path, exported)
    try:
        ids = [i for i in _ids(s) if i in s.eng.st.el]
        assert len(ids) >= 18, ids
        for k, eid in enumerate(ids):
            cycle(s, eid, f"{k}:{s.eng.st.el[eid]['kind']}", lazy=lazy, express=(k % 4 == 0))   # express 검사는 느려 몇 개마다
        problems_end = problems(s.eng)
        assert problems_end == [], problems_end
    finally:
        s.close()


# ---------------------------------------------------------------- 2b. 다른 도구가 붙인 관계
def _cov(f, name, ptype="CEILING"):
    c = api_root.create_entity(f, ifc_class="IfcCovering", name=name, predefined_type=ptype)
    api_spatial.assign_container(f, products=[c], relating_structure=f.by_type("IfcBuildingStorey")[0])
    return c


def _g():
    return ifcopenshell.guid.new()


def v_types(f, E):
    for eid, nm in ((F.W2, "FT-W2"), (F.W3, "FT-W3")):
        api_type.assign_type(f, related_objects=[E(eid)], relating_type=api_root.create_entity(f, ifc_class="IfcWallType", name=nm))
    api_type.assign_type(f, related_objects=[E(F.S1)], relating_type=api_root.create_entity(f, ifc_class="IfcSlabType", name="FT-S"))


def v_qto(f, E):
    for eid, nm in ((F.W2, "Qto_WallBaseQuantities"), (F.S1, "Qto_SlabBaseQuantities"), (F.D1, "Qto_DoorBaseQuantities"), (F.SP1, "Qto_SpaceBaseQuantities")):
        api_pset.edit_qto(f, qto=api_pset.add_qto(f, product=E(eid), name=nm), properties={"Length": 1000.0})


def v_class(f, E):
    cl = api_class.add_classification(f, classification="Uniclass")
    for eid, ident in ((F.W3, "Ss_25"), (F.S1, "Ss_30"), (F.D1, "Ss_32"), (F.SP1, "SL_10")):
        api_class.add_reference(f, products=[E(eid)], identification=ident, name="x" + ident, classification=cl)


def v_group(f, E):
    api_group.assign_group(f, products=[E(F.W1), E(F.W2), E(F.D1)], group=api_group.add_group(f, name="FG"))
    api_group.assign_group(f, products=[E(F.W3)], group=api_group.add_group(f, name="FG2"))   # 구성원이 하나뿐인 그룹


def v_cover(f, E):
    """다른 도구의 마감재가 호스트에 붙는다: 슬래브·벽·(스윕 덮개가 이미 달린 W3 는 같은 호스트에 관계가 둘)·실."""
    f.createIfcRelCoversBldgElements(_g(), None, None, None, E(F.S1), [_cov(f, "FC-slab")])
    f.createIfcRelCoversBldgElements(_g(), None, None, None, E(F.W2), [_cov(f, "FC-w2", "CLADDING")])
    f.createIfcRelCoversBldgElements(_g(), None, None, None, E(F.W3), [_cov(f, "FC-w3", "SKIRTINGBOARD")])
    f.createIfcRelCoversSpaces(_g(), None, None, None, E(F.SP1), [_cov(f, "FC-space", "FLOORING")])


def v_hybrid(f, E):
    """스윕 덮개(코어 소유)와 다른 도구의 마감재가 한 관계에 같이 들어 있다."""
    rel = [r for r in f.by_type("IfcRelCoversBldgElements") if r.RelatingBuildingElement == E(F.W3)][0]
    rel.RelatedCoverings = list(rel.RelatedCoverings) + [_cov(f, "FC-hybrid", "SKIRTINGBOARD")]


def v_spaceb(f, E):
    for eid in (F.W1, F.W2, F.D1):
        f.createIfcRelSpaceBoundary(_g(), None, None, None, E(F.SP1), E(eid), None, "PHYSICAL", "INTERNAL")


def v_connects(f, E):
    f.createIfcRelConnectsElements(_g(), None, "외래 연결", None, None, E(F.W1), E(F.W2))
    f.createIfcRelConnectsPathElements(_g(), None, "외래 경로", None, None, E(F.W2), E(F.W3), [], [], "ATEND", "ATSTART")


def v_doc(f, E):
    info = api_doc.add_information(f)
    info.Name = "DOC"
    api_doc.assign_document(f, products=[E(F.W2), E(F.S1)], document=api_doc.add_reference(f, information=info))


def v_mat(f, E):
    for eid in (F.W3, F.S1):
        ls = api_material.add_material_set(f, name="LS" + eid[-2:], set_type="IfcMaterialLayerSet")
        api_material.add_layer(f, layer_set=ls, material=api_material.add_material(f, name="Brick" + eid[-2:]))
        api_material.assign_material(f, products=[E(eid)], type="IfcMaterialLayerSetUsage", material=ls)


def v_style(f, E):
    for eid, nm in ((F.W3, "red"), (F.D1, "blue")):
        for rep in E(eid).Representation.Representations:
            for it in rep.Items:
                if it.is_a("IfcExtrudedAreaSolid"):
                    col = f.createIfcColourRgb(None, 1.0, 0.0, 0.0)
                    ssr = f.createIfcSurfaceStyleRendering(col, None, None, None, None, None, None, None, "FLAT")
                    f.createIfcStyledItem(it, [f.createIfcSurfaceStyle(nm, "BOTH", [ssr])], None)
                    break


def v_misc(f, E):
    f.createIfcRelAssignsToProduct(_g(), None, None, None, [_cov(f, "FC-ref")], None, E(F.W2))
    f.createIfcRelReferencedInSpatialStructure(_g(), None, None, None, [E(F.W1)], f.by_type("IfcBuildingStorey")[1])


VARIANTS = {   # 이름: (파일 고치기, 지울 요소들)
    "types": (v_types, [F.W2, F.W3, F.S1]), "qto": (v_qto, [F.W2, F.S1, F.D1, F.SP1]), "class": (v_class, [F.W3, F.S1, F.D1, F.SP1]),
    "group": (v_group, [F.W1, F.W2, F.D1, F.W3]), "cover": (v_cover, [F.S1, F.W2, F.W3, F.SP1]), "hybrid": (v_hybrid, [F.W3, SWEEP]),
    "spaceb": (v_spaceb, [F.SP1, F.W1, F.W2, F.D1]), "connects": (v_connects, [F.W1, F.W2, F.W3]), "doc": (v_doc, [F.W2, F.S1]),
    "mat": (v_mat, [F.W3, F.S1]), "style": (v_style, [F.W3, F.D1]), "misc": (v_misc, [F.W2, F.W1]),
}


@pytest.mark.parametrize("name", list(VARIANTS))
def test_2_다른_도구가_관계를_붙인_요소도_지우고_되돌려도_라이브가_새로_연_엔진과_같다(tmp_path, exported, name):
    """내보낸 IFC 에 다른 도구가 붙인 관계(타입·수량 세트·분류·그룹·덮개·실 경계·연결·문서·재료·스타일·스윕 덮개와 한 관계에 든 마감재)를 더해 가져온 뒤
    그 호스트·피호스트를 하나씩 지운다. 라이브 = 새로 열기, 중복 GlobalId·빈 관계·express 위반 없음, 붙인 관계가 되살아난다."""
    mutate, targets = VARIANTS[name]
    s = imported_session(tmp_path, exported, mutate)
    try:
        for k, eid in enumerate(targets):
            assert eid in s.eng.st.el, (name, eid)
            cycle(s, eid, f"{name}:{k}", lazy=(k % 2 == 1))
    finally:
        s.close()


def test_2_다른_도구의_마감재가_스윕_덮개와_한_관계에_있어도_되돌리면_둘_다_돌아온다(tmp_path, exported):
    s = imported_session(tmp_path, exported, v_hybrid)
    try:
        def shape():
            return [(r.GlobalId, sorted(c.Name.rsplit("-", 1)[-1] if "FC" not in c.Name else c.Name for c in r.RelatedCoverings))
                    for r in s.eng.ifc.f.by_type("IfcRelCoversBldgElements")]
        before = shape()
        assert len(before) == 1 and len(before[0][1]) == 2, before
        ok(s.run("element.delete", {"id": F.W3}))
        s.eng.flush_ifc()
        ok(s.run("history.undo", {}))
        s.eng.flush_ifc()
        assert shape() == before
        # 스윕만 지워도(벽은 그대로) 다른 도구의 마감재는 관계에 남는다
        ok(s.run("element.delete", {"id": SWEEP}))
        s.eng.flush_ifc()
        left = shape()
        assert len(left) == 1 and left[0][0] == before[0][0] and len(left[0][1]) == 1 and "FC" in left[0][1][0], left
        check(s, "스윕만 지움")
        ok(s.run("history.undo", {}))
        check(s, "스윕 되돌림")
        assert shape() == before
    finally:
        s.close()


@pytest.mark.parametrize("host", [F.W3, F.W2])
def test_2_되돌린_직후_투영_전에_다시_지우고_되돌려도_창_문의_개구부_GlobalId_가_파일과_같다(tmp_path, exported, host):
    """무작위 열(seed 10)이 찾았다: 지움 -> flush -> 되돌리기 -> (투영 전에) 다시 지움 -> flush -> 되돌리기. 되살아난 창·문은 아직 개구부 엔티티가 없어
    두 번째 지우기의 부속 스냅숏이 이어받을 개구부 GlobalId(_opening_gid)를 놓쳤고 마지막 되돌리기가 새 GlobalId 로 개구부를 만들어 새로 열기와 갈라졌다."""
    s = imported_session(tmp_path, exported)
    try:
        def openings():
            return sorted((o.Name, o.GlobalId) for o in s.eng.ifc.f.by_type("IfcOpeningElement"))
        before = openings()
        assert len(before) >= 4, before
        ok(s.run("element.delete", {"id": host}))
        s.eng.flush_ifc()
        ok(s.run("history.undo", {}))                      # flush 하지 않는다
        ok(s.run("element.delete", {"id": host}))
        check(s, "다시 지움")
        ok(s.run("history.undo", {}))
        check(s, "되돌림")
        assert openings() == before                        # 개구부 GlobalId 가 파일의 것 그대로다
    finally:
        s.close()


def test_2_인스턴스를_모두_지운_채_다시_연_엔진에서_같은_타입의_새_인스턴스를_놓아도_IFC_가_온전하다(tmp_path, exported):
    """무작위 열(seed 31337)이 찾았다: 가져온 뒤 어떤 타입의 인스턴스를 모두 지운 채 파일을 다시 열면(prune) 비어 지워진 타입 관계가 장부(typerels)에 남아
    그 타입의 새 인스턴스가 지워진 관계에 이어졌다(인스턴스의 IsTypedBy 가 지워진 엔티티를 가리켜 읽으면 오류, 라이브와 새로 연 엔진이 갈라짐)."""
    s = imported_session(tmp_path, exported)
    try:
        ok(s.run("element.delete", {"id": F.W3}))   # 이 벽의 창 둘(같은 타입)이 함께 지워진다
        path = s.path
    finally:
        s.close()
    s = kit.Session(path, create=False)               # 지운 채로 다시 연 엔진
    try:
        ok(s.run("family.place", {"family": "window.fixed", "host": T.GRID[4], "offset": 800}))
        s.eng.flush_ifc()
        for w in s.eng.ifc.f.by_type("IfcWindow"):    # 역참조가 지워진 엔티티를 가리키면 여기서 RuntimeError
            assert len(w.IsTypedBy or ()) == 1
        check(s, "다시 연 엔진에서 새 인스턴스")
        ok(s.run("history.undo", {}))
        check(s, "되돌림")
        ok(s.run("history.undo", {}))   # 벽 삭제도 되돌린다: 창 둘이 같은 타입 관계로 돌아온다
        check(s, "벽 삭제도 되돌림")
    finally:
        s.close()


# ---------------------------------------------------------------- 3. 보 삭제 뒤 고아 프로필
def test_3_보를_지웠다_되돌려도_고아_프로필이_남지_않고_새로_연_엔진과_엔티티가_같다(tmp_path, exported):
    """이름 있는 보 프로필(R-400x700)은 ifcopenshell 이 프로필 라이브러리로 보고 남겨 라이브에만 고아 엔티티 4개(프로필·배치·점·방향)가 쌓였다."""
    s = imported_session(tmp_path, exported)
    try:
        def orphans():
            f = s.eng.ifc.f
            return [e for e in f.by_type("IfcProfileDef") if not f.get_inverse(e)]
        assert orphans() == []
        for k in range(2):
            ok(s.run("element.delete", {"id": BEAM}))
            s.eng.flush_ifc()
            assert orphans() == [], f"삭제 {k}"
            ok(s.run("history.undo", {}))
            check(s, f"보 되돌리기 {k}")
            assert orphans() == []
    finally:
        s.close()


def test_3_새_프로젝트에서도_보를_지우면_고아_프로필이_없다(tmp_path):
    s = authored(tmp_path)
    try:
        ok(s.run("element.delete", {"id": BEAM}))
        s.eng.flush_ifc()
        f = s.eng.ifc.f
        assert [e for e in f.by_type("IfcProfileDef") if not f.get_inverse(e)] == []
        ok(s.run("history.undo", {}))
        check(s, "새 프로젝트 보 되돌리기")
    finally:
        s.close()


# ---------------------------------------------------------------- 4. 가져온 프로젝트의 무작위 편집 열
@pytest.mark.parametrize("seed", [20261221, 7, 424242, 31337, 10])
def test_4_가져온_프로젝트의_무작위_편집_열에서도_증분이_전체_순회와_새로_연_엔진과_같다(tmp_path, exported, projlog, seed):
    """가져온 프로젝트를 두 세션(증분 / 매 flush 전체 순회 강제)으로 열고 #170 의 열(삭제·되돌리기·다시 하기 포함)을 넣어 단계마다 같은 요소를 같은 순서로 투영하고
    IFC 해시가 같은지, 몇 편집마다 새로 연 엔진과 같고 라이브 IFC 에 문제가 없는지 본다."""
    rng = random.Random(seed)
    da, db = tmp_path / "a", tmp_path / "b"
    da.mkdir()
    db.mkdir()
    shutil.copy(exported[0], da / "t.ifc")
    pa = import_project(da, da / "t.ifc")
    shutil.copy(pa, db / "imp.dobim")   # 쌍둥이는 같은 파일에서 시작한다(가져올 때마다 프로젝트 GUID 가 달라 id 를 서버가 정하는 편집의 결과가 달라진다)
    sa, sb = open_imported(pa), open_imported(db / "imp.dobim")
    try:
        T.take(projlog, sa)
        T.take(projlog, sb)
        sa.eng.flush_ifc()
        sb.eng.flush_ifc()
        ops = T.gen_ops(rng, 60, {})
        # 삭제·되돌리기를 더 자주 넣는다: 호스트 벽·스윕·그룹 구성원·보를 지웠다 되돌리는 편집 쌍
        for _ in range(8):
            ops.insert(rng.randrange(len(ops)), ("element.delete", {"id": rng.choice([F.W3, F.W2, T.GRID[8], F.D1, BEAM, SWEEP, F.S1])}))
            ops.insert(rng.randrange(len(ops)), ("history.undo", {}))
        accepted, deleted, i, fresh_n = 0, 0, 0, 0
        while i < len(ops):
            m = rng.choice([1, 1, 2, 3])
            for name, args in ops[i:i + m]:
                if T.run_both(sa, sb, name, args):
                    accepted += 1
                    deleted += name == "element.delete"
            i += m
            T.step(sa, sb, projlog, f"seed {seed} op {i}")
            if i % 11 < m:
                T.fresh_equal(sa, f"seed {seed} op {i}")
                fresh_n += 1
        assert accepted >= 30 and deleted >= 3 and fresh_n >= 1, (accepted, deleted, fresh_n)
        check(sa, f"seed {seed} 끝", multiset=False)
        assert sa.eng.ifc_hash() == sb.eng.ifc_hash()
    finally:
        sa.close()
        sb.close()


# ---------------------------------------------------------------- 5. 내보낸 IFC
def test_5_지웠다_되돌린_가져온_프로젝트의_IFC4_IFC2x3_내보내기는_스키마_검증을_통과하고_왕복한다(tmp_path, exported):
    s = imported_session(tmp_path, exported)
    try:
        ok(s.run("element.delete", {"id": F.W3}))
        ok(s.run("history.undo", {}))
        ok(s.run("element.delete", {"id": BEAM}))
        ok(s.run("history.undo", {}))
        for schema, fn in (("IFC4", "m4.ifc"), ("IFC2X3", "m2.ifc")):
            args = {"path": fn} if schema == "IFC4" else {"path": fn, "schema": schema}
            r = s.run("ifc.export", args)
            if not r["ok"]:
                r = s.run("ifc.export", args, confirm=r["error"]["details"]["confirm_token"])
            assert r["ok"], r
            f = ifcopenshell.open(str(tmp_path / fn))
            lg = IV.json_logger()
            IV.validate(f, lg, express_rules=True)
            errs = [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"]
                    and "IfcSurfaceStyle" not in x["message"]]
            assert errs == [], (schema, errs)
            assert not [r for r in f.by_type("IfcRelCoversBldgElements") if not r.RelatedCoverings]
        s.eng.flush_ifc()
        want = s.eng.ifc_hash()
        s.close()
        s = kit.Session(tmp_path / "imp.dobim", create=False)   # 왕복: 저장된 프로젝트를 다시 열어도 같은 해시
        assert s.eng.ifc_hash() == want
    finally:
        s.close()
