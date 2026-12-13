# SPDX-License-Identifier: MPL-2.0
"""W2 일흔일곱 번째 PR 기능 2(외래 IFC 위상 속성 채택 `ifc.import adopt_phases`, baseline.md 136절).

다른 도구(Revit)가 내보낸 IFC 는 요소마다 생성·철거 위상 이름을 속성으로 싣지만(매개변수 그룹 `Phasing` 의 `Phase Created`·`Phase Demolished`) 지금까지는 읽지 않았다(119.12).
IFC 에는 위상의 순서가 없어 순서 규칙(생성->철거 제약 위상 정렬·자연 정렬·호출이 준 순서)이 필요하다. 선택 인자를 켰을 때만 채택하고 끄면 이전과 같다.
1. 재현: 채택하지 않으면 위상 목록이 기본이고 외래 속성은 읽히지 않는다(끄면 응답·해시가 이전과 같다)
2. 채택: 목록·요소 표시·그림 판정  3. 순서·이름 규칙(자연 정렬·제약·순환·상한·잘못된 값·대소문자)  4. 인자 검사·건너뛰는 경우
5. 되돌리기·저장·IFC4·IFC2X3 검증·가져오기 왕복  6. 순수 규칙·읽기 함수
합성 데이터만 쓴다(외래 IFC 는 시험 안에서 만든다)."""
import sys

import ifcopenshell
import ifcopenshell.api
import numpy as np
import pytest

import kit  # noqa: F401
from conftest import ROOT
from dobim_core import dispatch
from dobim_core import fixture as F
from dobim_core import phase_adopt as PA
from dobim_core import phases as PH

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
import scenarios as S  # noqa: E402

P = "f.dobim"


def ok(r):
    assert r["ok"], r
    return r["result"]


def make_ifc(path, walls, *, pset="Phasing", storey_props=None):
    """외래 IFC(IFC4, mm). walls = {이름: 속성 dict 또는 None 또는 [dict, ...](속성셋이 여럿)}. 속성은 pset 이름의 속성셋 하나로 단다.
    DoBIM_Intent 가 없으므로 모든 벽이 외래(foreign)로 들어온다."""
    api = ifcopenshell.api
    f = api.run("project.create_file", version="IFC4")
    api.run("root.create_entity", f, ifc_class="IfcProject", name="P")
    api.run("unit.assign_unit", f, length={"is_metric": True, "raw": "MILLIMETERS"})
    model = api.run("context.add_context", f, context_type="Model")
    body = api.run("context.add_context", f, context_type="Model", context_identifier="Body", target_view="MODEL_VIEW", parent=model)
    site = api.run("root.create_entity", f, ifc_class="IfcSite", name="S")
    bld = api.run("root.create_entity", f, ifc_class="IfcBuilding", name="B")
    st = api.run("root.create_entity", f, ifc_class="IfcBuildingStorey", name="1F")
    st.Elevation = 0.0
    api.run("aggregate.assign_object", f, products=[site], relating_object=f.by_type("IfcProject")[0])
    api.run("aggregate.assign_object", f, products=[bld], relating_object=site)
    api.run("aggregate.assign_object", f, products=[st], relating_object=bld)
    if storey_props:
        ps = api.run("pset.add_pset", f, product=st, name=pset)
        api.run("pset.edit_pset", f, pset=ps, properties=storey_props)
    for i, (name, props) in enumerate(walls.items()):
        w = api.run("root.create_entity", f, ifc_class="IfcWall", name=name)
        rep = api.run("geometry.add_profile_representation", f, context=body, profile=f.createIfcRectangleProfileDef("AREA", None, None, 5000.0, 200.0), depth=2.8)   # 압출 형상(IFC2X3 로도 내려간다)
        api.run("geometry.assign_representation", f, product=w, representation=rep)
        m = np.eye(4)
        m[:3, 3] = (0.0, 4000.0 * i, 0.0)
        api.run("geometry.edit_object_placement", f, product=w, matrix=m, is_si=False)
        api.run("spatial.assign_container", f, products=[w], relating_structure=st)
        for pr in (props if isinstance(props, list) else [props]):
            if pr:
                ps = api.run("pset.add_pset", f, product=w, name=pset)
                api.run("pset.edit_pset", f, pset=ps, properties=pr)
    f.write(str(path))
    return f


GUID = "5d0b1a50-0000-4a00-8000-0d0b1a5000a1"   # 같은 프로젝트 UUID 로 가져와야 해시를 견줄 수 있다


def imp(b, name="f.ifc", project=P, **kw):
    return dispatch.run(b.env, "ifc.import", {"source": name, "path": project, "guid": GUID, **kw})


def wall_ids(b, project=P):
    eng = b.env.engine(project)
    return {eng.st.el[e]["params"].get("name"): e for e in sorted(eng.st.by_kind["foreign"]) if eng.st.el[e]["ifc_class"] == "IfcWall"}


def marks(b, project=P):
    """벽 이름 -> 우리가 단 속성(Phasing 의 PhaseCreated·PhaseDemolished). 없으면 (None, None)."""
    eng = b.env.engine(project)
    out = {}
    for n, e in wall_ids(b, project).items():
        ps = eng.ifc.get_psets(e).get(PH.PSET, {})
        out[n] = (ps.get(PH.P_CREATED), ps.get(PH.P_DEMOLISHED))
    return out


def names(b, project=P):
    return [p["name"] for p in ok(b.run("phase.list", {}, project=project))["phases"]]


def hs(b, project=P):
    return {k: v for k, v in b.hashes(project).items() if k != "rev"}


REVIT = {
    "A": {"Phase Created": "Existing"},
    "B": {"Phase Created": "Existing", "Phase Demolished": "New Construction"},
    "C": {"Phase Created": "New Construction"},
    "D": None,
}


@pytest.fixture
def bench(tmp_path):
    b = S.Bench(tmp_path)
    yield b
    b.env.close()


# ---------------------------------------------------------------- 1. 재현
def test_1_재현_채택하지_않으면_외래_위상_속성을_읽지_않는다(bench, tmp_path):
    make_ifc(tmp_path / "f.ifc", REVIT)
    r = imp(bench)
    assert r["ok"], r
    assert "phases" not in r["result"]
    assert ok(bench.run("phase.list", {}, project=P))["default"] is True
    assert marks(bench) == {n: (None, None) for n in REVIT}   # 외래 `Phase Created` 는 그대로 있고 DoBIM 위상 속성은 없다


def test_1_끄면_생략한_것과_응답과_해시가_같다(bench, tmp_path):
    make_ifc(tmp_path / "f.ifc", REVIT)
    r1 = imp(bench, project="a.dobim")
    r2 = imp(bench, project="b.dobim", adopt_phases=False)
    assert r1["ok"] and r2["ok"]
    strip = lambda r: {k: v for k, v in r["result"].items() if k != "path"}   # noqa: E731
    assert strip(r1) == strip(r2) and "phases" not in r2["result"]
    assert hs(bench, "a.dobim") == hs(bench, "b.dobim")


# ---------------------------------------------------------------- 2. 채택
def test_2_Revit_이름으로_위상_목록과_요소_표시를_만든다(bench, tmp_path):
    make_ifc(tmp_path / "f.ifc", REVIT)
    r = imp(bench, adopt_phases=True)
    assert r["ok"], r
    info = r["result"]["phases"]
    assert info["adopted"] is True and info["names"] == ["Existing", "New Construction"] and info["pset"] == "Phasing"
    assert info["elements"] == 3 and info["created"] == 1 and info["demolished"] == 1   # 첫 위상 생성은 표시하지 않는다
    assert names(bench) == ["Existing", "New Construction"]
    assert marks(bench) == {"A": (None, None), "B": (None, "New Construction"), "C": ("New Construction", None), "D": (None, None)}
    # 외래 원본 속성은 그대로 남는다(우리 속성은 같은 속성셋 옆에 더해진다)
    eng = bench.env.engine(P)
    assert eng.ifc.get_psets(wall_ids(bench)["B"])["Phasing"]["Phase Created"] == "Existing"
    assert not r["result"]["warnings"], r["result"]["warnings"]


def test_2_뷰의_위상_판정이_따라온다(bench, tmp_path):
    make_ifc(tmp_path / "f.ifc", REVIT)
    assert imp(bench, adopt_phases=True)["ok"]
    ids = wall_ids(bench)
    # 마지막 위상(New Construction)을 기준으로: A 는 기존, B 는 철거(그 위상에서 헐린다), C 는 신설, 표시 없는 D 는 첫 위상이라 기존
    eng = bench.env.engine(P)
    from dobim_core import viewphase as PHV
    pm = eng.g.q(PHV.phase_eff)
    ns = PH.names_of(PH.row_params(eng.st))
    st = {}
    for n, e in ids.items():
        c, d = pm.get(e, (None, None))
        st[n] = PH.status(ns, c if c in ns else ns[0], d if d in ns else None, len(ns) - 1)
    assert st == {"A": "existing", "B": "demolished", "C": "new", "D": "existing"}


def test_2_위상_하나뿐이면_이름만_바뀌고_표시할_요소가_없다(bench, tmp_path):
    make_ifc(tmp_path / "f.ifc", {"A": {"Phase Created": "공사 전"}, "B": {"Phase Created": "공사 전"}})
    r = imp(bench, adopt_phases=True)
    assert r["result"]["phases"]["names"] == ["공사 전"] and r["result"]["phases"]["created"] == 0
    assert names(bench) == ["공사 전"]
    assert marks(bench) == {"A": (None, None), "B": (None, None)}


def test_2_DoBIM_이름과_속성셋_이름_표기는_글자만_견준다(bench, tmp_path):
    make_ifc(tmp_path / "f.ifc", {"A": {"phase_created": "첫째"}, "B": {"PHASE DEMOLISHED": "둘째", "Phase Created": "첫째"}}, pset="phasing")
    r = imp(bench, adopt_phases=True)
    assert r["result"]["phases"]["names"] == ["첫째", "둘째"], r["result"]
    assert marks(bench)["B"] == (None, "둘째")


def test_2_같은_요소에_DoBIM_이름과_다른_표기가_함께_있으면_DoBIM_이름이_이긴다(bench, tmp_path):
    make_ifc(tmp_path / "f.ifc", {"A": {"Phase Created": "R", "PhaseCreated": "D"}, "B": {"PhaseCreated": "D", "Phase Created": "R"}, "C": {"Phase Created": "R", "Phase Demolished": "D"}})
    r = imp(bench, adopt_phases=True)
    assert r["ok"], r
    assert r["result"]["phases"]["names"] == ["R", "D"]   # C 의 제약(R 생성 -> D 철거)이 자연 정렬(D < R)을 이긴다
    assert marks(bench) == {"A": ("D", None), "B": ("D", None), "C": (None, "D")}   # A·B 는 DoBIM 이름(D)을 읽었고 R 은 첫 위상이라 표시가 없다


# ---------------------------------------------------------------- 3. 순서·이름 규칙
def plan(pairs, explicit=()):
    return PA.plan({f"e{i}": p for i, p in enumerate(pairs)}, explicit)


def test_3_제약이_없으면_자연_정렬이다():
    p = plan([("Phase 10", None), ("Phase 2", None), ("Phase 1", None), ("phase 3", None)])
    assert p["names"] == ["Phase 1", "Phase 2", "phase 3", "Phase 10"]


def test_3_생성_철거_제약이_자연_정렬보다_먼저다():
    p = plan([("Z 신설", "A 철거"), ("A 철거", None), ("Z 신설", None)])
    assert p["names"] == ["Z 신설", "A 철거"]
    assert p["stamps"] == {"e0": (None, "A 철거"), "e1": ("A 철거", None)}


def test_3_순환이면_자연_정렬_키가_앞선_것부터_하고_모순_요소의_철거는_버린다():
    p = plan([("A", "B"), ("B", "A")])
    assert p["names"] == ["A", "B"]
    assert p["report"]["contradiction"] == 1
    assert p["stamps"] == {"e0": (None, "B"), "e1": ("B", None)}


def test_3_호출이_준_순서가_앞에_오고_파일에_없는_이름은_무시한다():
    p = plan([("A", None), ("B", None), ("C", "A")], explicit=("B", "없음", "B", "A"))
    assert p["names"] == ["B", "A", "C"] and p["report"]["unknown_order"] == ["없음"]
    assert p["report"]["contradiction"] == 1   # C 생성·A 철거는 순서가 A 가 앞이라 모순: 철거를 버린다
    assert p["stamps"] == {"e0": ("A", None), "e2": ("C", None)}   # B 는 첫 위상이라 표시 없음


def test_3_이름_상한을_넘으면_앞_상한_개만_쓴다():
    pairs = [(f"P{i:02d}", None) for i in range(PH.NAMES_MAX + 3)]
    p = plan(pairs)
    assert len(p["names"]) == PH.NAMES_MAX and p["report"]["over_limit"] == 3


def test_3_공백을_떼고_잘못된_값은_없는_것으로_센다():
    p = plan([("  A  ", None), ("A", None), ("x" * 65, None), ("", None), ("a", None), ("B\x00", None)])
    assert p["names"] == ["A", "a"] and p["report"]["invalid"] == 2   # 대소문자는 다른 이름
    assert PA.clean(None) == (None, False) and PA.clean("  ") == (None, False)


def test_3_가져오기에서_모순과_이름_경고가_나온다(bench, tmp_path):
    make_ifc(tmp_path / "f.ifc", {"A": {"Phase Created": "A", "Phase Demolished": "B"}, "B": {"Phase Created": "B", "Phase Demolished": "A"}, "C": {"Phase Created": "x" * 65}})
    r = imp(bench, adopt_phases=True)
    assert r["ok"], r
    info = r["result"]["phases"]
    assert info["names"] == ["A", "B"] and info["skipped"] == {"invalid": 1, "over_limit": 0, "contradiction": 1}
    assert any("철거 위상이 생성 위상보다 앞서는" in w for w in r["result"]["warnings"]) and any("쓸 수 없는 값" in w for w in r["result"]["warnings"])
    assert marks(bench)["B"] == ("B", None)


def test_3_phase_order_로_순서를_정한다(bench, tmp_path):
    make_ifc(tmp_path / "f.ifc", {"A": {"Phase Created": "Demolition"}, "B": {"Phase Created": "Existing"}, "C": {"Phase Created": "New"}})
    assert names_after(bench, adopt_phases=True) == ["Demolition", "Existing", "New"]
    assert names_after(bench, project="o.dobim", adopt_phases=True, phase_order=["Existing", "Demolition", "New"]) == ["Existing", "Demolition", "New"]


def names_after(bench, project=P, **kw):
    r = imp(bench, project=project, **kw)
    assert r["ok"], r
    return names(bench, project)


# ---------------------------------------------------------------- 4. 인자·건너뛰기
def test_4_phase_pset_phase_order_는_adopt_phases_와_함께만(bench, tmp_path):
    make_ifc(tmp_path / "f.ifc", REVIT)
    for kw in ({"phase_pset": "X"}, {"phase_order": ["A"]}):
        r = imp(bench, **kw)
        assert not r["ok"] and r["error"]["code"] == "SCHEMA_INVALID", r
    assert not (tmp_path / P).exists()


def test_4_다른_속성셋_이름을_줄_수_있다(bench, tmp_path):
    make_ifc(tmp_path / "f.ifc", {"A": {"Phase Created": "Old"}, "B": {"Phase Created": "New"}}, pset="Pset_PhaseInformation")
    r = imp(bench, adopt_phases=True)
    assert r["ok"] and r["result"]["phases"]["adopted"] is False and r["result"]["phases"]["reason"] == "no_phase_properties"
    assert any("Phasing" in w for w in r["result"]["warnings"])
    assert names(bench) == [PH.DEFAULT]
    r = imp(bench, project="g.dobim", adopt_phases=True, phase_pset="pset_phase_information")
    assert r["result"]["phases"]["adopted"] is True and names(bench, "g.dobim") == ["New", "Old"]   # 제약이 없으면 자연 정렬(New < Old)


def test_4_위상_속성이_없으면_채택하지_않고_경고만(bench, tmp_path):
    make_ifc(tmp_path / "f.ifc", {"A": None, "B": {"Other": "x"}})
    r = imp(bench, adopt_phases=True)
    assert r["ok"] and r["result"]["phases"] == {"adopted": False, "reason": "no_phase_properties", "pset": "Phasing", "invalid": 0}
    assert r["result"]["warnings"]
    assert ok(bench.run("phase.list", {}, project=P))["default"] is True
    assert hs(bench) == hs(bench) and bench.env.engine(P).rev == 0   # 아무것도 쓰지 않았다


def test_4_외래_층의_위상_값도_읽는다(bench, tmp_path):
    """층(IfcBuildingStorey)도 외래 요소라 위상을 가질 수 있다: 벽과 같은 규칙으로 읽는다."""
    make_ifc(tmp_path / "f.ifc", {"A": {"Phase Created": "X"}}, storey_props={"Phase Created": "층전용", "Phase Demolished": "층전용2"})
    info = imp(bench, adopt_phases=True)["result"]["phases"]
    assert info["adopted"] is True and info["elements"] == 2
    assert info["names"] == ["X", "층전용", "층전용2"]


def test_4_이미_위상_목록이_있는_파일은_건너뛴다(bench, tmp_path):
    S.build_authored(bench)
    ok(bench.run("phase.rename", {"name": "신설", "new_name": "기존"}))
    ok(bench.run("phase.add", {"name": "신설"}))
    ok(bench.run("phase.set", {"ids": [F.W2], "created": "기존", "demolished": "신설"}))
    out = bench.export("t.ifc")
    (tmp_path / "t2.ifc").write_bytes(out.read_bytes())
    r = imp(bench, "t2.ifc", project="r.dobim", adopt_phases=True)
    assert r["ok"] and r["result"]["phases"] == {"adopted": False, "reason": "already_has_phases"}, r
    assert names(bench, "r.dobim") == ["기존", "신설"]


# ---------------------------------------------------------------- 5. 되돌리기·왕복
def test_5_채택은_한_번의_실행_취소로_되돌아간다(bench, tmp_path):
    make_ifc(tmp_path / "f.ifc", REVIT)
    assert imp(bench, project="plain.dobim")["ok"]
    assert imp(bench, adopt_phases=True)["ok"]
    assert hs(bench) != hs(bench, "plain.dobim")
    ok(bench.run("history.undo", {}, project=P))
    assert hs(bench) == hs(bench, "plain.dobim")
    assert names(bench) == [PH.DEFAULT]
    ok(bench.run("history.redo", {}, project=P))
    assert names(bench) == ["Existing", "New Construction"]


def test_5_저장하고_다시_열어도_같다(bench, tmp_path):
    make_ifc(tmp_path / "f.ifc", REVIT)
    assert imp(bench, adopt_phases=True)["ok"]
    h, m = hs(bench), marks(bench)
    bench.env.close()
    b2 = S.Bench(tmp_path)
    try:
        assert hs(b2) == h and marks(b2) == m and names(b2) == ["Existing", "New Construction"]
    finally:
        b2.env.close()


def test_5_IFC4_IFC2X3_검증_오류가_없고_다시_가져오면_같은_해시다(bench, tmp_path):
    import test_w2_phases_basic as PB
    make_ifc(tmp_path / "f.ifc", REVIT)
    assert imp(bench, adopt_phases=True)["ok"]
    h = hs(bench)
    out = bench.export("t.ifc", P)
    f = ifcopenshell.open(str(out))
    assert PB._ifc_errors(f) == []
    r = bench.run("ifc.export", {"path": "x2.ifc", "schema": "IFC2X3"}, project=P)
    assert bench.run("ifc.export", {"path": "x2.ifc", "schema": "IFC2X3"}, project=P, confirm=r["error"]["details"]["confirm_token"])["ok"]
    assert PB._ifc_errors(ifcopenshell.open(str(tmp_path / "x2.ifc"))) == []
    r_ = imp(bench, "t.ifc", project="imp.dobim")
    assert r_["ok"], r_
    assert {k: v for k, v in hs(bench, "imp.dobim").items()} == h
    assert names(bench, "imp.dobim") == ["Existing", "New Construction"]
    assert bench.export("t3.ifc", "imp.dobim").read_bytes() == out.read_bytes()
    # 다시 채택하려 해도 이미 위상 목록이 있어 건너뛴다(같은 값을 두 번 쓰지 않는다)
    r2 = imp(bench, "t.ifc", project="imp2.dobim", adopt_phases=True)
    assert r2["result"]["phases"] == {"adopted": False, "reason": "already_has_phases"}
    assert hs(bench, "imp2.dobim") == h


def test_5_채택한_프로젝트의_일람표_그림_해시는_위상을_쓴_프로젝트와_같은_경로다(bench, tmp_path):
    make_ifc(tmp_path / "f.ifc", REVIT)
    assert imp(bench, adopt_phases=True)["ok"]
    eng = bench.env.engine(P)
    assert eng.derived_hash() == eng.derived_hash(reference=True)


# ---------------------------------------------------------------- 6. 읽기 함수
def test_6_phase_marks_는_속성_관계를_한_번_훑어_원문을_돌려준다(bench, tmp_path):
    make_ifc(tmp_path / "f.ifc", {"A": {"Phase Created": " 공백 ", "Phase Demolished": "철"}, "B": [{"Phase Created": "x"}, {"Phase Demolished": "y"}], "C": {"Phase Created": "z", "PhaseCreated": "dobim"}, "D": {"Count": 3}})
    assert imp(bench)["ok"]
    eng = bench.env.engine(P)
    ids = wall_ids(bench)
    m = eng.ifc.phase_marks()
    assert m[ids["A"]] == (" 공백 ", "철")                      # 원문 그대로(공백 정리는 계획 단계의 일)
    assert m[ids["B"]] == ("x", "y")                              # 속성셋이 둘이어도 필드마다 먼저 읽은 값
    assert m[ids["C"]] == ("dobim", None)                         # DoBIM 이름이 이긴다
    assert ids["D"] not in m
    assert eng.ifc.phase_marks("없는셋") == {}
