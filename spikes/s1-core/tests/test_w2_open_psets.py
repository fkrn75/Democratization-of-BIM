# SPDX-License-Identifier: MPL-2.0
"""W2 여든 번째 PR 기능 1(위상 모델 열기의 속성셋 쓰기 줄이기, baseline.md 139절).

위상을 쓴 5만 요소 모델은 열 때 속성셋 3만여 개를 `PsetWriter.add` 로 만든다(열기 4.2s 중 3.3s). 호출당 시간을 문장 단위로 재 보니(perf_counter)
GlobalId 설정(속성셋·관계 각각 약 25µs: ifcopenshell 네이티브)이 가장 크고, 그 다음이 `ifcopenshell.guid.new()` 두 번(약 10µs)과 요소마다 `IsDefinedBy` 를
훑는 일(약 12µs)이었다. 이번에 ① 난수 GlobalId 를 블록으로 한꺼번에 만들고(같은 형식), ② 처음부터 속성 관계가 없던 비외래 파일에서는 `IsDefinedBy` 를 훑지 않고
이 쓰기기가 만든 (요소, 이름)만 기억해 같은 결과를 낸다(속성 관계가 이미 있거나 외래 기반이면 예전처럼 훑는다), ③ 측정 형식 판정(`prop_measure`)은 패밀리
요소만 묻는다.
결과·해시·응답 바이트는 그대로여야 한다: 이 시험이 고정하는 것
1. 재현·열기 때 하는 작업 감소: 속성셋마다 `ifcopenshell.guid.new` 를 두 번 부르던 것이 0번, `IsDefinedBy` 훑기를 하는 쓰기기가 아니고, 속성마다 부르던 `prop_measure` 가 0번
2. 같은 값: 새 쓰기기 == main 쓰기기(STEP 텍스트·엔티티 번호·get_psets 키 순서·해시), 열고 첫 변경 명령·IFC4/IFC2X3 내보내기·닫고 다시 열기 뒤에도 같다
3. GlobalId: 블록 생성이 `ifcopenshell.guid.compress` 와 같은 글자를 낸다(고정 난수로 대조), 열고 난 뒤 속성셋·관계의 GlobalId 는 IFC GUID 형식이고 서로 다르다
4. 같은 이름 중복 방지: 같은 (요소, 속성셋)을 두 번 쓰려 하면 두 번째는 False, 속성 관계가 이미 있는 파일·외래 기반은 예전처럼 IsDefinedBy 로 막는다
합성 데이터만 쓴다."""
import json
import re
import sys

import ifcopenshell
import ifcopenshell.guid
import kit
import pytest

from conftest import ROOT
from dobim_core import engine as E
from dobim_core import fixture as F
from dobim_core import ifc_model as IM

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))

N_WALLS = 14


def ok(r):
    assert r["ok"], r
    return r["result"]


def wid(i: int) -> str:
    return "1" + f"{100 + i:021d}"


def data_text(f) -> str:
    """STEP 의 DATA 구역. 열 때는 난수 GlobalId 인 관계·속성셋(내보낼 때 결정값으로 바뀐다)은 가린다. 엔티티 번호·속성 값은 그대로 둔다."""
    t = f if isinstance(f, str) else f.to_string()
    t = t[t.index("DATA;"):]
    t = re.sub(r"(IFC(?:REL\w+|PROPERTYSET))\('[^']*'", r"\1('X'", t)
    # 집합을 훑는 순서가 프로세스마다 다른 참조 목록(단위 지정 등: 속성 쓰기와 무관)은 정렬해 견준다. 속성셋 줄(HasProperties 순서)은 그대로 둔다
    out = []
    for ln in t.splitlines():
        if not re.search(r"=IFC(PROPERTYSET|PROPERTYSINGLEVALUE|RELDEFINESBYPROPERTIES)\(", ln):
            ln = re.sub(r"\(((?:#\d+,)+#\d+)\)", lambda m: "(" + ",".join(sorted(m.group(1).split(","), key=lambda x: int(x[1:]))) + ")", ln)
        out.append(ln)
    return "\n".join(out)


def build(path):
    """벽에 위상(생성·철거)·여러 형식의 속성(글·정수·실수·불)·한 요소 여러 속성셋·템플릿 속성셋(예전 경로)·덮어쓰기·삭제를 섞은 프로젝트를 만들어 닫는다."""
    s = kit.Session(path)
    for name, args in F.SCRIPT:
        ok(s.run(name, args))
    ok(s.run("phase.rename", {"name": "신설", "new_name": "기존"}))
    ok(s.run("phase.add", {"name": "신설"}))
    ok(s.run("phase.add", {"name": "철거"}))
    ids = [wid(i) for i in range(N_WALLS)]
    for i, e in enumerate(ids):
        ok(s.run("wall.create", {"id": e, "level": F.LV1, "axis": [0, 5000 + 400 * i, 3000, 5000 + 400 * i], "thickness": 200, "height": 3000}))
    ok(s.run("phase.set", {"ids": ids[0::2], "created": "신설"}))
    ok(s.run("phase.set", {"ids": ids[1::4], "created": "신설", "demolished": "철거"}))   # 한 요소에 속성 둘
    for i, e in enumerate(ids):
        ok(s.run("pset.set", {"id": e, "pset": "Zone_Data", "prop": "Label", "value": f"구역{i}"}))
        if i % 3 == 0:
            ok(s.run("pset.set", {"id": e, "pset": "Zone_Data", "prop": "Count", "value": i}))
            ok(s.run("pset.set", {"id": e, "pset": "Zone_Data", "prop": "Ratio", "value": 0.25 * i}))
            ok(s.run("pset.set", {"id": e, "pset": "Zone_Data", "prop": "Flag", "value": i % 2 == 0}))
        if i % 4 == 1:
            ok(s.run("pset.set", {"id": e, "pset": "Pset_WallCommon", "prop": "FireRating", "value": "EI60"}))   # 템플릿이 있는 속성셋(예전 경로)
        if i % 5 == 2:
            ok(s.run("pset.set", {"id": e, "pset": "Alpha_Extra", "prop": "Note", "value": "메모"}))   # 한 요소에 속성셋 여럿
    ok(s.run("pset.set", {"id": ids[2], "pset": "Zone_Data", "prop": "Label", "value": "바뀜"}))   # 덮어쓰기
    ok(s.run("pset.delete", {"id": ids[0], "pset": "Zone_Data", "prop": "Label"}))                # 삭제
    s.close()


def old_add(self, eid, pset, items):
    """main(#154) 의 PsetWriter.add 그대로: 요소마다 IsDefinedBy 를 훑고 GlobalId 는 ifcopenshell.guid.new() 로 만든다."""
    if not self.ok:
        return False
    kinds = []
    for _, v in items:
        t = self._TYPES.get(type(v))
        if t is None:
            return False
        IM.check_value(v)
        kinds.append(t)
    e = self.ents[eid]
    cls = e.is_a()
    ok_ = self.classes.get(cls)
    if ok_ is None:
        ok_ = self.classes[cls] = e.is_a("IfcObject") or e.is_a("IfcContext")
    if not ok_ or not self._plain(pset):
        return False
    for r in e.IsDefinedBy or ():
        d = getattr(r, "RelatingPropertyDefinition", None)
        if d is not None and getattr(d, "Name", None) == pset:
            return False
    cr, new = self.f.create, ifcopenshell.guid.new
    ps = cr("IfcPropertySet")
    ps.set_attribute_value_py(0, new())
    ps.set_attribute_value_py(2, pset)
    rel = cr("IfcRelDefinesByProperties")
    rel.set_attribute_value_py(0, new())
    rel.set_attribute_value_py(4, [e])
    rel.set_attribute_value_py(5, ps)
    props = []
    for (name, v), t in zip(items, kinds):
        val = cr(t)
        val.set_attribute_value_py(0, v)
        p = cr("IfcPropertySingleValue")
        p.set_attribute_value_py(0, name)
        p.set_attribute_value_py(2, val)
        props.append(p)
    ps.set_attribute_value_py(4, props)
    return True


def psets_text(m) -> str:
    """모든 요소의 get_psets 결과를 키 순서까지 그대로 글로(sort_keys 없음)."""
    return json.dumps([[e, m.get_psets(e)] for e in m.ents], ensure_ascii=False, default=str)


def open_with(path, monkeypatch, old: bool):
    if old:
        monkeypatch.setattr(IM.PsetWriter, "add", old_add)
    return kit.Session(path, create=False)


# ---------------------------------------------------------------- 1. 재현·열기 때 하는 작업 감소
def test_1_재현_열기가_속성셋마다_guid_new_를_두_번_부르지_않는다(tmp_path, monkeypatch):
    p = tmp_path / "a.dobim"
    build(p)
    q = tmp_path / "b.dobim"
    q.write_bytes(p.read_bytes())
    counts = {}
    for tag, old in (("old", True), ("new", False)):
        n = {"n": 0}
        real = ifcopenshell.guid.new

        def spy():
            n["n"] += 1
            return real()
        with monkeypatch.context() as m:
            m.setattr(ifcopenshell.guid, "new", spy)
            s = open_with(p if old else q, m, old)
            counts[tag] = n["n"]
            s.close()
    # 일괄 쓰기가 맡은 속성셋(31개)마다 main 은 두 번씩 부른다. 새 쓰기기는 한 번도 부르지 않고, 예전 경로(템플릿 속성셋·클래스마다 첫 신원 등)의 몫만 남는다
    assert counts["old"] - counts["new"] == 2 * 31, counts
    assert counts["new"] <= 30, counts


def test_1_재현_속성_관계가_없는_비외래_파일의_쓰기기는_IsDefinedBy_를_훑지_않는다(tmp_path, monkeypatch):
    p = tmp_path / "a.dobim"
    build(p)
    writers = []
    real = IM.IfcModel.pset_writer

    def spy(self):
        w = real(self)
        writers.append(w)
        return w
    monkeypatch.setattr(IM.IfcModel, "pset_writer", spy)
    s = kit.Session(p, create=False)
    try:
        w = writers[0]
        assert w.scan is False                       # 훑지 않는다
        assert len(w.made) >= 20                     # 만든 (요소, 속성셋)을 기억한다
        assert all(isinstance(k, tuple) and len(k) == 2 for k in w.made)
    finally:
        s.close()


def test_1_재현_속성마다_prop_measure_를_묻지_않는다(tmp_path, monkeypatch):
    p = tmp_path / "a.dobim"
    build(p)
    n = {"n": 0}
    real = E.Engine.prop_measure

    def spy(self, *a):
        n["n"] += 1
        return real(self, *a)
    monkeypatch.setattr(E.Engine, "prop_measure", spy)
    s = kit.Session(p, create=False)
    try:
        assert n["n"] == 0, n    # 벽에는 측정 형식(면적·체적) 속성이 없다: main 은 속성마다(40여 번) 물었다
        assert s.eng.ifc.get_psets(wid(2))["Zone_Data"]
    finally:
        s.close()


# ---------------------------------------------------------------- 2. 같은 값
def test_2_새_쓰기기가_연_IFC는_main_쓰기기와_STEP_글자_해시_속성_순서까지_같다(tmp_path, monkeypatch):
    p = tmp_path / "a.dobim"
    build(p)
    q = tmp_path / "b.dobim"
    q.write_bytes(p.read_bytes())
    with monkeypatch.context() as m:
        sa = open_with(p, m, old=True)
        old = (data_text(sa.eng.ifc.f), {k: v for k, v in sa.eng.hashes().items() if k != "rev"}, psets_text(sa.eng.ifc))
        sa.close()
    sb = open_with(q, monkeypatch, old=False)
    try:
        new = (data_text(sb.eng.ifc.f), {k: v for k, v in sb.eng.hashes().items() if k != "rev"}, psets_text(sb.eng.ifc))
    finally:
        sb.close()
    assert new[0] == old[0]                  # 엔티티 번호·글자(HasProperties 순서 포함)
    assert new[1] == old[1]                  # 모델 해시(state·derived·ifc)
    assert new[2] == old[2]                  # get_psets 결과(키 순서 포함)
    assert "PHASECREATED" in new[0].upper() and "Zone_Data" in new[0] and "EI60" in new[0] and "Alpha_Extra" in new[0]
    assert new[0].count("IFCPROPERTYSET(") >= 30


def test_2_열고_첫_변경_명령_뒤에도_같다(tmp_path, monkeypatch):
    p = tmp_path / "a.dobim"
    build(p)
    q = tmp_path / "b.dobim"
    q.write_bytes(p.read_bytes())

    def run(path, old):
        with monkeypatch.context() as m:
            s = open_with(path, m, old)
            ok(s.run("phase.set", {"ids": [wid(7)], "demolished": "철거"}))        # 열기 뒤 새 속성셋(투영이 아니라 효과 경로)
            ok(s.run("pset.set", {"id": wid(3), "pset": "Zone_Data", "prop": "Label", "value": "또바뀜"}))
            ok(s.run("wall.move", {"id": wid(4), "dx": 100, "dy": 0}))
            out = (data_text(s.eng.ifc.f), {k: v for k, v in s.eng.hashes().items() if k != "rev"}, psets_text(s.eng.ifc))
            s.close()
            return out
    assert run(p, old=True) == run(q, old=False)


def test_2_IFC4_IFC2X3_내보내기와_닫고_다시_열기가_같다(tmp_path, monkeypatch):
    p = tmp_path / "a.dobim"
    build(p)
    q = tmp_path / "b.dobim"
    q.write_bytes(p.read_bytes())
    outs = {}
    for tag, old, path in (("old", True, p), ("new", False, q)):
        with monkeypatch.context() as m:
            s = open_with(path, m, old)
            for schema, name in (("IFC4", f"{tag}4.ifc"), ("IFC2X3", f"{tag}3.ifc")):
                args = {"path": str(tmp_path / name), "schema": schema}
                r = s.run("ifc.export", args)
                if not r["ok"] and r["error"]["code"] == "CONFIRM_REQUIRED":
                    r = s.run("ifc.export", args, confirm=r["error"]["details"]["confirm_token"])
                assert r["ok"], r
                outs[(tag, schema)] = data_text((tmp_path / name).read_bytes().decode("utf-8"))
            s.close()
        with monkeypatch.context() as m:   # 닫고 다시 연 뒤(저장된 로그에서 다시 만든다)도 같다
            s2 = open_with(path, m, old)
            outs[(tag, "reopen")] = data_text(s2.eng.ifc.f)
            s2.close()
    assert outs[("old", "IFC4")] == outs[("new", "IFC4")]
    assert outs[("old", "IFC2X3")] == outs[("new", "IFC2X3")]
    assert outs[("old", "reopen")] == outs[("new", "reopen")]
    assert "PHASECREATED" in outs[("new", "IFC4")].upper()


# ---------------------------------------------------------------- 3. GlobalId
def test_3_블록으로_만든_GlobalId_는_ifcopenshell_guid_compress_와_같은_글자다(monkeypatch):
    raw = bytes((i * 37 + 11) % 256 for i in range(16 * IM.PsetWriter._GUID_BLOCK))
    monkeypatch.setattr(IM.os, "urandom", lambda n: raw[:n])
    m = IM.IfcModel(F.GUID)
    w = IM.PsetWriter(m)
    got = w._guid_block()
    want = [ifcopenshell.guid.compress(raw[i:i + 16].hex()) for i in range(0, len(raw), 16)]
    assert got == want
    assert all(len(g) == 22 and g[0] in "0123" for g in got)
    assert all(ifcopenshell.guid.compress(ifcopenshell.guid.expand(g)) == g for g in got[:100])


def test_3_열고_난_뒤_속성셋_관계의_GlobalId_는_IFC_GUID_형식이고_서로_다르다(tmp_path):
    p = tmp_path / "a.dobim"
    build(p)
    s = kit.Session(p, create=False)
    try:
        f = s.eng.ifc.f
        gids = [x.GlobalId for x in f.by_type("IfcPropertySet")] + [x.GlobalId for x in f.by_type("IfcRelDefinesByProperties")]
        assert len(gids) >= 60
        assert all(re.fullmatch(r"[0-3][0-9A-Za-z_$]{21}", g) for g in gids)
        assert len(set(gids)) == len(gids)
        assert all(ifcopenshell.guid.compress(ifcopenshell.guid.expand(g)) == g for g in gids)
    finally:
        s.close()


def test_3_연_프로젝트마다_GlobalId_가_다른_난수다(tmp_path):
    p = tmp_path / "a.dobim"
    build(p)
    seen = []
    for _ in range(2):
        s = kit.Session(p, create=False)
        seen.append({x.GlobalId for x in s.eng.ifc.f.by_type("IfcPropertySet")})
        s.close()
    assert not (seen[0] & seen[1])


# ---------------------------------------------------------------- 4. 같은 이름 중복 방지
def fresh_model(n=4):
    m = IM.IfcModel(F.GUID)
    m.create_identities([(wid(i), "wall", None) for i in range(n)])
    return m


def test_4_같은_요소_같은_속성셋은_두_번째가_False_이고_다른_이름은_둘_다_만든다():
    m = fresh_model()
    w = m.pset_writer()
    assert w is not None and w.scan is False
    e = wid(0)
    assert w.add(e, "Zone_Data", [("Label", "a")]) is True
    n0 = len(m.f.by_type("IfcPropertySet"))
    assert w.add(e, "Zone_Data", [("Label", "b")]) is False       # 이미 만든 이름: 아무것도 바꾸지 않는다
    assert len(m.f.by_type("IfcPropertySet")) == n0
    assert w.add(e, "Other_Data", [("Label", "c")]) is True        # 다른 이름은 만든다
    assert w.add(wid(1), "Zone_Data", [("Label", "d")]) is True    # 다른 요소는 만든다
    assert m.get_psets(e) == {"Zone_Data": {"Label": "a"}, "Other_Data": {"Label": "c"}}


def test_4_속성_관계가_이미_있는_파일은_예전처럼_IsDefinedBy_로_막는다():
    m = fresh_model()
    m.set_prop(wid(0), "Zone_Data", "Label", "먼저")        # 예전 경로(API)로 속성 관계가 하나 있다
    w = m.pset_writer()
    assert w is not None and w.scan is True
    n0 = len(m.f.by_type("IfcPropertySet"))
    assert w.add(wid(0), "Zone_Data", [("Label", "나중")]) is False   # 이미 걸려 있는 이름
    assert len(m.f.by_type("IfcPropertySet")) == n0
    assert m.get_psets(wid(0)) == {"Zone_Data": {"Label": "먼저"}}
    assert w.add(wid(1), "Zone_Data", [("Label", "다른 요소")]) is True


def test_4_외래_기반은_예전처럼_IsDefinedBy_로_막는다():
    src = IM.IfcModel(F.GUID)
    rows = [(kit.mkid("1", 1), "level", None)] + [(kit.mkid("3", i), "wall", None) for i in range(2, 6)]
    src.create_identities(rows)
    src.set_prop(kit.mkid("3", 2), "Zone_Data", "Label", "가져옴")
    data = src.f.to_string().encode("utf-8")
    m = IM.IfcModel(F.GUID, data)
    m.create_identities(rows)
    assert m.base_mode
    w = m.pset_writer()
    assert w is not None and w.scan is True
    assert w.add(kit.mkid("3", 2), "Zone_Data", [("Label", "덮으려는 값")]) is False   # 가져온 속성셋이 이미 있다
    assert w.add(kit.mkid("3", 3), "Zone_Data", [("Label", "새로")]) is True
    assert m.get_psets(kit.mkid("3", 2)) == {"Zone_Data": {"Label": "가져옴"}}


def test_4_맡지_못하는_경우는_예전처럼_False_이고_아무것도_바꾸지_않는다():
    m = fresh_model()
    w = m.pset_writer()
    n0 = len(m.f.by_type("IfcPropertySet"))
    assert w.add(wid(0), "Pset_WallCommon", [("FireRating", "EI60")]) is False   # 템플릿 속성셋
    assert w.add(wid(0), "Zone_Data", [("Label", None)]) is False                # 형식을 모르는 값
    assert w.add(wid(0), "Zone_Data", [("Label", [1])]) is False
    assert len(m.f.by_type("IfcPropertySet")) == n0
    assert not w.made                                                              # 만들지 않은 것은 기억하지 않는다
    with pytest.raises(Exception):
        w.add(wid(0), "Zone_Data", [("Ratio", float("nan"))])                      # 저장할 수 없는 값은 예전처럼 거른다
