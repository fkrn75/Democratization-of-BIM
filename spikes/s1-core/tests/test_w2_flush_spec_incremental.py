# SPDX-License-Identifier: MPL-2.0
"""W2 아흔다섯 번째 PR(flush_ifc 요소별 IFC 명세 질의의 증분화, baseline.md 154절, 153절 남은 것 ①).

벽 조인 몫을 없앤 뒤(153절)에도 5만 요소 모델에서 편집 1개 뒤의 flush 는 약 0.09초였다: 거의 전부가 투영 대상 요소 전부(약 5만 2천 개)에
ifc_spec 을 묻고 투영 스탬프를 견주는 순회(요소 종류별 sorted 포함)였다. 그래프는 이미 바뀐 입력만 무효화하므로, 명세 값이 달라질 수 있는 요소는
"확인 필요"로 표시된 노드(Graph.on_mark -> Engine._spec_dirty)와 효과가 건드렸거나 스탬프를 지운 요소(Engine._spec_todo)뿐이다.
이번 조각은 flush 가 그 요소만 보게 한다. 결과(투영하는 요소와 그 순서·IFC)는 전체 순회와 같아야 한다.
1. 증분 길(재현): 편집 1개 뒤 flush 는 ifc_spec 을 몇 개만 묻는다(main 은 투영 대상 전부), 아무것도 안 고치면 0개, 열기·복구 뒤 첫 flush 는 전체
2. 간접 의존: 한 요소의 편집이 다른 요소의 명세를 바꾸는 경우(조인 상대·호스트 문·층·타입·개구·스윕·그룹·위상 …)마다 증분이 전체와 같다
3. 같음: 무작위 편집 열(여러 요소 종류의 생성·편집·삭제·타입 변경·층 변경·조인·호스트·되돌리기·다시 하기)마다 증분 flush = 전체 순회 쌍둥이 = 새로 연 엔진
4. 전체로 떨어지는 경우: 그래프 훅을 다른 곳이 가져가면 전체, 투영이 실패하면 다음 flush 가 다시 본다
합성 데이터만 쓴다."""
import random

import pytest

import kit
from dobim_core import fixture as F
from dobim_core import queries as Q
from dobim_core.engine import Engine
from dobim_core.graph import CLEAN, Graph
from dobim_core.ifc_model import IfcModel
from dobim_core.kinds import PROJECTED_KINDS

W5 = kit.mkid("1", 5)
GRID = [kit.mkid("1", 20 + i) for i in range(12)]   # 격자: 가로 4(0..3)·세로 4(4..7), 네모 고리 4(8..11)
WT1, WT2 = kit.mkid("9", 23), kit.mkid("9", 24)
BT1 = kit.mkid("9", 36)
FT1 = kit.mkid("9", 70)
OP1 = kit.mkid("9", 21)


def ok(r):
    assert r["ok"], r
    return r["result"]


def mkwall(s, wid, axis, **kw):
    return s.run("wall.create", {"id": wid, "level": F.LV1, "axis": axis, "thickness": 200, "height": 3000, **kw})


# ---------------------------------------------------------------- 공통 도구
@pytest.fixture
def projlog(monkeypatch):
    """IfcModel.project 호출을 (엔진별) 순서대로 적는다: 전체 순회와 증분이 같은 요소를 같은 순서로 투영하는지 본다."""
    log: dict = {}
    alive: dict = {}   # 적은 모델을 붙잡아 둔다: 읽히지 않은 기록이 남은 채 모델이 사라지면 새 모델이 같은 주소(id)를 받아 남의 기록이 섞였다
    orig = IfcModel.project

    def spy(self, eid, spec):
        alive[id(self)] = self
        log.setdefault(id(self), []).append(eid)
        return orig(self, eid, spec)
    monkeypatch.setattr(IfcModel, "project", spy)
    return log


def take(log, s) -> list:
    """이 세션의 엔진이 마지막으로 투영한 요소들(순서대로). 읽으면 비운다."""
    return log.pop(id(s.eng.ifc), [])


def flush(s, log, *, full=False) -> list:
    """flush 하고 투영된 요소들을 돌려준다. full=True 면 전체 순회로 강제한다(기준)."""
    if full:
        s.eng._spec_full = True
    take(log, s)
    s.eng.flush_ifc()
    return take(log, s)


def complete(eng, label=""):
    """flush 뒤 불변식: 투영 대상(저작) 요소 전부가 지금 명세 스탬프로 투영돼 있다 = 전체 순회가 더 투영할 것이 없다."""
    for kind in PROJECTED_KINDS:
        for eid in eng.st.by_kind.get(kind, ()):
            if eng.st.el[eid]["origin"] != "authored":
                continue
            eng.g.q(Q.ifc_spec, eid)
            assert eng._proj_stamp.get(eid) == eng.g.nodes[(Q.ifc_spec, eid)].changed, f"{label}: {kind} {eid} 가 낡은 투영으로 남았다"


def new_sess(tmp_path, name="a.dobim"):
    s = kit.Session(tmp_path / name)
    for n, a in F.SCRIPT:
        ok(s.run(n, a))
    return s


def build_all(s):
    """여러 요소 종류가 섞인 모델(합성): 벽 격자·조인·문·창·기둥·슬래브·실·계단·난간·지붕·솔리드·커튼월·개구·벽 유형·스택 벽·보·기초·스윕·그룹."""
    for i in range(4):
        ok(mkwall(s, GRID[i], [20000, 3000 * i, 29000, 3000 * i]))
        ok(mkwall(s, GRID[4 + i], [20000 + 3000 * i, 0, 20000 + 3000 * i, 9000]))
    for i in range(4):
        for j in range(4):
            if (i + j) % 3 != 0:
                s.run("join.set", {"a": GRID[i], "b": GRID[4 + j]})
    for i, (x1, y1, x2, y2) in enumerate([(30000, 0, 34000, 0), (34000, 0, 34000, 4000), (34000, 4000, 30000, 4000), (30000, 4000, 30000, 0)]):
        ok(mkwall(s, GRID[8 + i], [x1, y1, x2, y2]))
    for i in range(4):
        s.run("join.set", {"a": GRID[8 + i], "b": GRID[8 + (i + 1) % 4]})
    run = s.run
    ok(run("slab.create", {"id": F.S1, "level": F.LV1, "boundary": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]], "thickness": 200}))
    ok(run("space.create", {"id": F.SP1, "level": F.LV1, "boundary": [[100, 100], [5900, 100], [5900, 3900], [100, 3900]], "name": "실", "category": "업무"}))
    ok(run("stair.create", {"id": F.ST1, "level": F.LV1, "run": [1000, 1000, 5000, 1000], "width": 1200, "height": 3000, "risers": 18}))
    ok(run("railing.create", {"id": F.RL1, "level": F.LV1, "path": [[0, -500], [3000, -500]], "height": 1100}))
    ok(run("roof.create", {"id": F.RF1, "level": F.LV2, "boundary": [[0, 0], [6000, 0], [6000, 4000], [0, 4000]], "form": "shed", "dir": 0, "pitch": 15}))
    ok(run("solid.create", {"id": F.SO1, "level": F.LV1, "category": "buttress", "form": "prism", "polygon": [[0, -2000], [800, -2000], [800, -1500]], "z0": 0, "z1": 1000}))
    ok(run("family.place", {"id": kit.mkid("9", 90), "family": "window.fixed", "host": F.W3, "offset": 1500}))
    ok(run("family.place", {"id": kit.mkid("9", 91), "family": "column.section", "type_values": {"section": "round", "width": 500, "depth": 500}, "level": F.LV1, "position": [3000, 2000]}))
    ok(run("opening.wall", {"id": OP1, "host": F.W2, "offset": 2800, "sill": 900, "width": 800, "height": 1200}))
    ok(run("curtain.create", {"id": kit.mkid("9", 22), "level": F.LV1, "axis": [0, -2000, 6000, -2000], "height": 3000, "u_grid": {"rule": "spacing", "value": 1500},
                              "v_grid": {"rule": "count", "value": 2}}))
    ok(run("walltype.create", {"id": WT1, "name": "외벽", "layers": [{"material": "벽돌", "thickness": 90}, {"material": "콘크리트", "thickness": 200}]}))
    ok(run("walltype.create", {"id": WT2, "name": "칸막이", "thickness": 100}))
    ok(run("stackwall.create", {"id": kit.mkid("9", 25), "level": F.LV1, "axis": [0, -6000, 6000, -6000], "height": 3000, "segments": [{"type": WT1, "height": 1000}, {"type": WT2}]}))
    ok(run("beamtype.create", {"id": BT1, "name": "G1", "width": 400, "depth": 700}))
    ok(run("beam.create", {"id": kit.mkid("9", 37), "level": F.LV2, "type": BT1, "start": [0, 4000], "end": [6000, 4000]}))
    ok(run("fndtype.create", {"id": FT1, "name": "독립", "form": "isolated", "width": 2000, "length": 2000, "thickness": 600}))
    ok(run("foundation.isolated.create", {"id": kit.mkid("9", 71), "level": F.LV1, "center": [9000, 9000], "type": FT1}))
    ok(run("wall.sweep.create", {"id": kit.mkid("9", 74), "host": F.W3, "face": "interior", "depth": 20, "height": 120, "use": "skirting"}))
    ok(run("mgroup.create", {"ids": [GRID[8]], "name": "세대"}))


def bulk(s, n):
    """띄엄띄엄 놓은 벽 n 개와 문 n 개(서로 아무 관계가 없다): 요소 수를 늘려 증분이 요소 수와 무관한지 본다."""
    for i in range(n):
        w = kit.mkid("1", 500 + i)
        ok(mkwall(s, w, [60000 + 4000 * (i % 20), 5000 * (i // 20), 60000 + 4000 * (i % 20) + 3000, 5000 * (i // 20)]))
        ok(s.run("door.place", {"id": kit.mkid("2", 500 + i), "host": w, "offset": 1500, "width": 900, "height": 2100}))


def build_twin(tmp_path, name):
    s = new_sess(tmp_path, name)
    build_all(s)
    return s


def run_both(sa, sb, name, args):
    ra, rb = sa.run(name, args), sb.run(name, args)
    assert ra["ok"] == rb["ok"], (name, args, ra, rb)
    return ra["ok"]


def step(sa, sb, log, label):
    """한 번 flush: 증분(sa)과 전체 강제(sb)가 같은 요소를 같은 순서로 투영하고, 뒤에 남는 것이 없고, IFC 해시가 같다."""
    pa, pb = flush(sa, log), flush(sb, log, full=True)
    assert pa == pb, f"{label}: 투영한 요소(순서)가 전체 순회와 다르다\n증분={pa}\n전체={pb}"
    complete(sa.eng, label)
    assert sa.eng.ifc_hash() == sb.eng.ifc_hash(), f"{label}: IFC 해시가 전체 순회와 다르다"
    return pa


def fresh_equal(s, label):
    """파일을 새로 연 엔진(첫 flush = 전체)의 IFC 해시와 같다."""
    s.eng.flush_ifc()
    ref = Engine(s.path, "ref")
    try:
        ref.flush_ifc()
        assert ref.ifc_hash() == s.eng.ifc_hash(), f"{label}: IFC 해시가 새로 연 엔진과 다르다"
    finally:
        ref.close()


# ---------------------------------------------------------------- 1. 증분 길
def test_1_재현_편집_1개_뒤_flush_는_바뀐_요소만_묻는다(tmp_path, monkeypatch):
    """main 에서는 flush 마다 투영 대상 전부에 ifc_spec 을 물었다(요소 수만큼). 지금: 첫 flush 는 전체, 그 뒤 편집 1개 뒤는 몇 개만, 무편집은 0개."""
    s = new_sess(tmp_path)
    try:
        build_all(s)
        bulk(s, 60)
        asked = {"n": 0}
        oq = Graph.q

        def q(self, fn, *a):
            if fn is Q.ifc_spec:
                asked["n"] += 1
            return oq(self, fn, *a)
        monkeypatch.setattr(Graph, "q", q)
        total = sum(len(s.eng.st.by_kind.get(k, ())) for k in PROJECTED_KINDS)
        assert total > 150
        s.eng.flush_ifc()
        assert s.eng._spec_mode == "full" and asked["n"] >= total          # 열기 뒤 첫 flush: 전체
        asked["n"] = 0
        s.eng.flush_ifc()                                                   # 바뀐 것 없음
        assert s.eng._spec_mode == "delta" and asked["n"] == 0 and s.eng._spec_seen == 0
        ok(s.run("wall.set", {"id": GRID[0], "name": "고침"}))
        asked["n"] = 0
        n = s.eng.flush_ifc()
        assert n >= 1 and s.eng._spec_mode == "delta"
        assert asked["n"] <= 12 and asked["n"] < total // 10, (asked["n"], total)   # 벽 하나와 그 이웃·문 몇 개뿐(전체의 일부)
        complete(s.eng)
    finally:
        s.close()


def test_1_열기_뒤_첫_flush_는_전체고_그_뒤는_증분이다(tmp_path):
    s = new_sess(tmp_path)
    try:
        build_all(s)
        s.eng.flush_ifc()
    finally:
        s.close()
    s = kit.Session(tmp_path / "a.dobim", create=False)
    try:
        assert s.eng._spec_full
        s.eng.flush_ifc()
        assert s.eng._spec_mode == "full" and not s.eng._spec_full
        ok(s.run("wall.move", {"id": GRID[1], "dx": 0, "dy": 300}))
        s.eng.flush_ifc()
        assert s.eng._spec_mode == "delta"
        complete(s.eng)
        fresh_equal(s, "열기 뒤")
    finally:
        s.close()


def test_1_복구가_엔진을_다시_만들면_첫_flush_는_다시_전체다(tmp_path, monkeypatch):
    """IFC 호출이 실패해 오염되면 로그에서 다시 만든다(그래프·스탬프 표가 새것). 그 뒤 첫 flush 는 전체를 훑어야 낡은 장부를 믿지 않는다."""
    s = new_sess(tmp_path)
    try:
        build_all(s)
        s.eng.flush_ifc()
        ok(s.run("wall.set", {"id": GRID[2], "name": "A"}))
        orig = IfcModel.project
        calls = {"n": 0}

        def boom(self, eid, spec):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("테스트용 실패")
            return orig(self, eid, spec)
        monkeypatch.setattr(IfcModel, "project", boom)
        with pytest.raises(Exception):
            s.eng.flush_ifc()
        monkeypatch.setattr(IfcModel, "project", orig)
        assert s.eng._spec_full                                            # 다시 만든 엔진: 장부가 새것이라 전체
        s.eng.flush_ifc()
        assert s.eng._spec_mode == "full"
        complete(s.eng)
        fresh_equal(s, "복구 뒤")
    finally:
        s.close()


def test_4_투영이_중간에_실패해도_다음_flush_가_못_한_요소를_다시_본다(tmp_path, monkeypatch):
    """DobimError 처럼 오염이 아닌 실패는 엔진을 다시 만들지 않는다: 장부(_spec_dirty·_spec_todo)에 못 한 요소가 남아 다음 flush 가 이어 한다."""
    from dobim_core.errors import DobimError
    s = new_sess(tmp_path)
    try:
        build_all(s)
        s.eng.flush_ifc()
        ok(s.run("wall.set", {"id": GRID[0], "name": "A"}))
        ok(s.run("wall.set", {"id": GRID[1], "name": "B"}))
        orig = IfcModel.project
        calls = {"n": 0}

        def boom(self, eid, spec):
            calls["n"] += 1
            if calls["n"] == 2:
                raise DobimError("INTERNAL", "테스트용 실패(오염 아님)")
            return orig(self, eid, spec)
        monkeypatch.setattr(IfcModel, "project", boom)
        with pytest.raises(DobimError):
            s.eng.flush_ifc()
        assert not s.eng._spec_full and (GRID[0] in s.eng._spec_dirty or GRID[1] in s.eng._spec_dirty or GRID[1] in s.eng._spec_todo)
        monkeypatch.setattr(IfcModel, "project", orig)
        s.eng.flush_ifc()
        complete(s.eng)
        fresh_equal(s, "실패 뒤")
    finally:
        s.close()


def test_4_그래프_훅을_다른_곳이_가져가면_전체로_떨어진다(tmp_path):
    """표시를 쌓는 훅(Graph.on_mark)이 바뀌면 장부를 믿을 수 없다: 전체 순회로 떨어진다(결과는 같다)."""
    s = new_sess(tmp_path)
    try:
        build_all(s)
        s.eng.flush_ifc()
        s.eng.g.on_mark = lambda n: None
        ok(s.run("wall.set", {"id": GRID[0], "name": "A"}))
        s.eng.flush_ifc()
        assert s.eng._spec_mode == "full"
        complete(s.eng)
        s.eng.g.on_mark = s.eng._spec_mark                                    # 훅을 되돌리면 증분
        ok(s.run("wall.set", {"id": GRID[0], "name": "B"}))
        s.eng.flush_ifc()
        assert s.eng._spec_mode == "delta"
        complete(s.eng)
        fresh_equal(s, "훅 교체 뒤")
    finally:
        s.close()


# ---------------------------------------------------------------- 2. 간접 의존
def _dep_kinds(eng, eid):
    """ifc_spec(eid) 가 (간접으로) 읽은 다른 요소의 종류 집합: 그래프에 기록된 의존을 따라 요소 입력(el)·인스턴스 목록을 모은다."""
    seen, out, stack = set(), set(), [eng.g.nodes[(Q.ifc_spec, eid)]]
    while stack:
        n = stack.pop()
        if id(n) in seen:
            continue
        seen.add(id(n))
        if n.key[0] == "el" and n.key[1] != eid and n.value is not None:
            out.add(n.value["kind"])
        stack.extend(n.deps)
    return out


def test_2_간접_의존_표_다른_요소의_편집이_명세를_바꾸는_경로(tmp_path):
    """종류별로 ifc_spec 이 읽는 다른 종류(그래프가 실제로 기록한 의존). 아래 기대는 명세 코드(queries.ifc_spec·intent_of)를 읽고 적은 것과 같아야 한다:
    조인 상대(벽-벽)·호스트(문·창-벽)·타입(인스턴스-ftype·벽-벽 유형)·층(레벨 행)·개구(벽·슬래브-독립 개구)·스윕/리빌(벽)·기초(호스트 벽/기둥)·보(기둥·벽 자르기)."""
    s = new_sess(tmp_path)
    try:
        build_all(s)
        s.eng.flush_ifc()
        deps = {}
        for kind in PROJECTED_KINDS:
            for eid in s.eng.st.by_kind.get(kind, ()):
                if s.eng.st.el[eid]["origin"] == "authored":
                    deps.setdefault(kind, set()).update(_dep_kinds(s.eng, eid))
        # 실제로 기록된 표(deps_dump.py): 종류 -> 읽은 다른 요소 행 종류. 한 요소의 편집이 다른 요소의 명세를 바꾸는 길이 이 표의 쌍이다
        assert {"wall", "level", "opening", "walltype", "wallsweep", "door", "finst", "ftype"} <= deps["wall"]   # 조인 이웃·층·독립 개구·벽 유형·스윕·(문·창의 함께 자르기)
        assert deps["door"] == {"wall"}                                        # 호스트 벽
        assert {"ftype", "wall"} <= deps["finst"]                              # 창: 타입·호스트 벽
        assert "opening" in deps["slab"] and "opening" in deps["roof"] and "opening" in deps["solid"]   # 독립 개구
        assert {"level", "ftype", "finst"} <= deps["beam"]                     # 보: 층·기둥(자르기)
        assert "level" in deps["foundation"]
        for k in ("space", "stair", "railing", "stackwall", "curtwall", "ftype"):   # 다른 요소 행을 읽지 않는다(층 관계만): 자기 행·층 관계가 바뀔 때만 다시 투영한다
            assert not deps.get(k), (k, deps.get(k))
    finally:
        s.close()


WIN, COL = kit.mkid("9", 90), kit.mkid("9", 91)
EDITS = [   # (이름표, [(커맨드, 인자) ...], 반드시 투영돼야 하는 요소 id 들) — 한 요소의 편집이 다른 요소의 명세를 바꾸는 경로. "@type:<id>" 는 그 인스턴스의 유형 id 로 바꾼다
    ("조인 상대: 벽 이동이 이웃 벽의 끝 모양을 바꾼다", [("wall.move", {"id": GRID[9], "dx": 300, "dy": 0})], [GRID[9], GRID[8], GRID[10]]),
    ("조인 상대: 벽 두께가 이웃 벽을 바꾼다", [("wall.set", {"id": GRID[10], "thickness": 400})], [GRID[10], GRID[9]]),
    ("조인 풀기: 두 벽이 모두 바뀐다", [("join.clear", {"a": GRID[8], "b": GRID[9]})], [GRID[8], GRID[9]]),
    ("호스트 문: 벽 두께가 문의 명세(벽 두께)를 바꾼다", [("wall.set", {"id": F.W1, "thickness": 300})], [F.W1, F.D1]),
    ("호스트 문: 호스트 벽을 지우면 문·창·스윕이 함께 사라진다", [("element.delete", {"id": F.W3})], []),
    ("층: 레벨 이름·높이는 그 레벨의 명세를 바꾼다", [("level.set", {"id": F.LV2, "elevation": 3600})], [F.LV2]),
    ("타입: 벽 유형 두께가 그 유형의 벽을 바꾼다", [("wall.type.set", {"ids": [GRID[0]], "type": WT2}), ("walltype.set", {"id": WT2, "thickness": 150})], [GRID[0]]),
    ("독립 개구: 개구를 옮기면 호스트 벽의 명세가 바뀐다", [("opening.set", {"id": OP1, "offset": 1500})], [F.W2]),
    ("슬래브 개구: 수직 개구가 슬래브 명세를 바꾼다", [("opening.vertical", {"host": F.S1, "boundary": [[1000, 1000], [1800, 1000], [1800, 1800], [1000, 1800]]})], [F.S1]),
    ("패밀리 유형: 유형 값이 그 유형을 쓰는 인스턴스를 바꾼다", [("family.type.set", {"type": "@type:" + WIN, "values": {"width": 1300.0}})], [WIN]),
    ("패밀리 인스턴스: 호스트 위치를 옮긴다", [("family.set", {"id": WIN, "offset": 2500})], [WIN]),
    ("스윕: 호스트 벽을 고치면 스윕이 낀 벽 명세가 바뀐다", [("wall.set", {"id": F.W3, "height": 2800})], [F.W3]),
    ("보 유형: 유형 단면이 보를 바꾼다", [("beamtype.set", {"id": BT1, "width": 450})], [kit.mkid("9", 37)]),
    ("기초 유형: 유형 크기가 기초를 바꾼다", [("fndtype.set", {"id": FT1, "thickness": 700})], [kit.mkid("9", 71)]),
    ("위상: 위상 속성(요소 밖 입력)은 명세를 바꾸지 않는다", [("phase.add", {"name": "P1"}), ("phase.set", {"ids": [GRID[1]], "created": "P1"})], []),
    ("속성: 속성 편집은 명세를 바꾸지 않는다", [("pset.set", {"id": GRID[2], "pset": "Pset_WallCommon", "prop": "FireRating", "value": "EI60"})], []),
    ("되돌리기: 조인 이웃을 건드린 이동을 되돌리면 이웃이 돌아온다", [("wall.move", {"id": GRID[9], "dx": 300, "dy": 0}), ("history.undo", {})], []),
]


def _resolve(s, args):
    return {k: (s.eng.st.el[v[len("@type:"):]]["params"]["type"] if isinstance(v, str) and v.startswith("@type:") else v) for k, v in args.items()}


@pytest.mark.parametrize("idx", range(len(EDITS)))
def test_2_간접_의존마다_증분_flush_가_전체_순회와_같다(tmp_path, projlog, idx):
    """편집 하나를 두 세션에 넣고, 증분 flush 가 전체 순회(기준)와 같은 요소를 같은 순서로 투영하는지, 그 안에 간접 의존으로 바뀌는 요소가 들어 있는지 본다."""
    label, cmds, need = EDITS[idx]
    sa, sb = build_twin(tmp_path, "a.dobim"), build_twin(tmp_path, "b.dobim")
    try:
        step(sa, sb, projlog, "처음")
        for name, args in cmds:
            ra, rb = sa.run(name, _resolve(sa, args)), sb.run(name, _resolve(sb, args))
            assert ra["ok"] and rb["ok"], (label, name, ra)             # 편집은 받아들여졌다(거절돼 시험이 비지 않게)
        got = step(sa, sb, projlog, label)
        assert set(need) <= set(got), f"{label}: 간접 의존으로 바뀌어야 할 요소가 투영되지 않았다 {set(need) - set(got)}"
        if not need:
            assert len(got) <= 3, (label, got)
    finally:
        sa.close()
        sb.close()

# ---------------------------------------------------------------- 3. 무작위 편집 열
def gen_ops(rng, n: int, state: dict) -> list:
    """무작위 편집 열(이름, 인자) n 개. 거절되는 것도 섞인다(같은 열이 두 세션에 똑같이 거절된다). 요소 종류가 고루 섞인다."""
    ops = []
    walls = list(GRID) + [F.W1, F.W2, F.W3]
    nid = state.setdefault("nid", 200)
    doors = [F.D1, F.D2]
    fam = [kit.mkid("9", 90), kit.mkid("9", 91)]
    for _ in range(n):
        k = rng.choice(["move", "move", "thick", "name", "set", "clear", "tee", "split", "delete", "create", "auto", "undo", "undo", "redo", "level", "walltype",
                        "door_place", "door_set", "door_set", "slab", "roof", "stair", "space", "solid", "open", "open_move", "fam", "beam", "layers", "pset",
                        "phase", "railing", "curtain", "h", "mat", "found", "group"])
        a, b = rng.sample(walls, 2)
        if k == "move":
            ops.append(("wall.move", {"id": a, "dx": rng.choice([-1500, -500, 0, 500, 1500]), "dy": rng.choice([-1500, -500, 0, 500])}))
        elif k == "thick":
            ops.append(("wall.set", {"id": a, "thickness": rng.choice([100, 200, 300])}))
        elif k == "name":
            ops.append(("wall.set", {"id": a, "name": f"n{rng.randrange(1000)}"}))
        elif k == "h":
            ops.append(("wall.set", {"id": a, "height": rng.choice([2800, 3000, 3200])}))
        elif k == "layers":
            m = rng.choice([1, 2, 3])
            ops.append(("wall.layers", {"id": a, "layers": [{"material": f"M{i}", "thickness": 300 // m} for i in range(m)]}))
        elif k == "set":
            ops.append(("join.set", {"a": a, "b": b}))
        elif k == "clear":
            ops.append(("join.clear", {"a": a, "b": b}))
        elif k == "tee":
            ops.append(("join.tee", {"stem": a, "host": b}))
        elif k == "split":
            ops.append(("wall.split", {"id": a, "at": rng.choice([1000, 2000, 3000])}))
        elif k == "delete":
            pool = walls + doors + fam + [F.S1, F.SP1, F.ST1, F.RL1, F.RF1, F.SO1, OP1]
            ops.append(("element.delete", {"id": rng.choice(pool)}))
        elif k == "create":
            nid += 1
            w = kit.mkid("1", nid)
            x, y = rng.choice([0, 3000, 6000, 9000]) + 40000, rng.choice([0, 3000, 6000, 9000])
            ops.append(("wall.create", {"id": w, "level": rng.choice([F.LV1, F.LV2]), "axis": [x, y, x + 3000, y], "thickness": 200, "height": 3000}))
            walls.append(w)
        elif k == "auto":
            ops.append(("join.auto", {"level": F.LV1, "tee": rng.random() < 0.5}))
        elif k == "undo":
            ops.append(("history.undo", {}))
            if rng.random() < 0.5:
                ops.append(("history.redo", {}))
        elif k == "redo":
            ops.append(("history.redo", {}))
        elif k == "level":
            ops.append(("level.set", {"id": rng.choice([F.LV1, F.LV2]), "elevation": rng.choice([0, 100, 3300, 3600])}))
        elif k == "walltype":
            if rng.random() < 0.5:
                ops.append(("wall.type.set", {"ids": [a], "type": rng.choice([WT1, WT2])}))
            else:
                ops.append(("walltype.set", {"id": rng.choice([WT1, WT2]), "thickness": rng.choice([100, 150, 250])}))
        elif k == "door_place":
            nid += 1
            d = kit.mkid("2", nid)
            ops.append(("door.place", {"id": d, "host": a, "offset": rng.choice([800, 1500, 2200]), "width": 900, "height": 2100}))
            doors.append(d)
        elif k == "door_set":
            ops.append(("door.set", {"id": rng.choice(doors), "offset": rng.choice([800, 1500, 2200, 3000]), "width": rng.choice([800, 900, 1000]), "name": f"d{rng.randrange(99)}"}))
        elif k == "slab":
            ops.append(("slab.set", {"id": F.S1, "thickness": rng.choice([150, 200, 250]), "top_offset": rng.choice([0, 50])}))
        elif k == "roof":
            ops.append(("roof.set", {"id": F.RF1, "pitch": rng.choice([10, 15, 30]), "overhang": rng.choice([0, 300])}))
        elif k == "stair":
            ops.append(("stair.set", {"id": F.ST1, "width": rng.choice([1000, 1200, 1400])}))
        elif k == "space":
            ops.append(("space.set", {"id": F.SP1, "name": f"s{rng.randrange(99)}"}))
        elif k == "solid":
            ops.append(("solid.move", {"id": F.SO1, "dx": rng.choice([-200, 0, 300]), "dy": 0}))
        elif k == "open":
            ops.append(("opening.wall", {"host": a, "offset": rng.choice([800, 1500, 2500]), "sill": 900, "width": 800, "height": 1200}))
        elif k == "open_move":
            ops.append(("opening.move", {"id": OP1, "offset": rng.choice([1000, 1500, 2800])}))
        elif k == "fam":
            ops.append(("family.place", {"family": "window.fixed", "host": a, "offset": rng.choice([800, 1500, 2500])}))
            if rng.random() < 0.5:
                ops.append(("family.set", {"id": rng.choice(fam), "offset": rng.choice([900, 1600, 2600])}))
            if rng.random() < 0.5:   # family.set_type(type_values): 투영한 인스턴스의 타입을 바꾼다(W2 아흔여섯 번째 PR 이 라이브 = 새로 열기로 고쳤다: baseline.md 155절)
                ops.append(("family.set_type", {"id": rng.choice(fam), "type_values": {"width": rng.choice([600, 900, 1200])}}))
        elif k == "beam":
            ops.append(("beam.set", {"id": kit.mkid("9", 37), "offset": rng.choice([2400, 2800])}))
        elif k == "pset":
            ops.append(("pset.set", {"id": a, "pset": "Pset_WallCommon", "prop": "FireRating", "value": rng.choice(["EI30", "EI60"])}))
        elif k == "phase":
            ops.append(("phase.set", {"ids": [a], "created": "P1"}))
        elif k == "railing":
            ops.append(("railing.set", {"id": F.RL1, "height": rng.choice([1000, 1100])}))
        elif k == "curtain":
            ops.append(("curtain.set", {"id": kit.mkid("9", 22), "height": rng.choice([2800, 3000])}))
        elif k == "mat":
            ops.append(("material.set", {"id": a, "name": rng.choice(["Concrete", "Steel"])}))
        elif k == "found":
            ops.append(("foundation.move", {"id": kit.mkid("9", 71), "dx": rng.choice([-300, 0, 300]), "dy": 0}))
        elif k == "group":
            ops.append(("mgroup.place", {"group": "세대", "at": [rng.choice([0, 500]), rng.choice([0, 500])]}))
    state["nid"] = nid
    return ops


@pytest.mark.parametrize("seed", [20261219, 7, 424242, 31337, 99])
def test_3_무작위_편집_열마다_증분이_전체_순회와_새로_연_엔진과_같다(tmp_path, projlog, seed):
    """같은 편집 열을 (가) 증분 세션과 (나) 매 flush 전체 순회로 강제한 세션에 넣고, 몇 편집마다 flush 해 투영한 요소(순서)·IFC 해시·불변식을 대조한다.
    열 70 편집(여러 종류의 생성·편집·삭제·타입·층·조인·호스트·되돌리기·다시 하기). 몇 번은 파일을 새로 연 엔진(전체)과도 대조한다."""
    rng = random.Random(seed)
    sa, sb = build_twin(tmp_path, "a.dobim"), build_twin(tmp_path, "b.dobim")
    try:
        step(sa, sb, projlog, "처음")
        ops = gen_ops(rng, 70, {})
        accepted, kinds, i, deltas, fresh_n = 0, set(), 0, 0, 0
        while i < len(ops):
            m = rng.choice([1, 1, 2, 3])                       # 한 번에 1~3 편집을 하고 flush(여러 편집이 쌓인 flush 도 본다)
            for name, args in ops[i:i + m]:
                if run_both(sa, sb, name, args):
                    accepted += 1
                    kinds.add(name)
            i += m
            step(sa, sb, projlog, f"seed {seed} op {i}")
            deltas += sa.eng._spec_mode == "delta"
            if i % 17 < m:
                fresh_equal(sa, f"seed {seed} op {i}")
                fresh_n += 1
        assert deltas > 5, deltas                                # 증분 길을 실제로 탔다
        assert accepted >= 30 and len(kinds) >= 14, (accepted, sorted(kinds))   # 거절만 되는 열이 아니다: 여러 종류의 편집이 받아들여졌다
        assert fresh_n >= 1
        assert sa.eng.ifc_hash() == sb.eng.ifc_hash()
    finally:
        sa.close()
        sb.close()


def test_3_조인과_접합_순서와_층_수가_바뀌는_열도_같다(tmp_path, projlog):
    """153 시험의 편집(L->T 이동·접합 순서·층 수·T·분할·삭제·되돌리기)을 그대로 이 길에 넣는다."""
    sa, sb = build_twin(tmp_path, "a.dobim"), build_twin(tmp_path, "b.dobim")
    try:
        step(sa, sb, projlog, "처음")
        steps = [
            ("wall.move", {"id": F.W2, "dx": -1500, "dy": 0}), ("wall.move", {"id": F.W2, "dx": 1500, "dy": 0}),
            ("join.set", {"a": F.W1, "b": F.W2, "through": F.W2}),
            ("wall.layers", {"id": F.W2, "layers": [{"material": "A", "thickness": 100}, {"material": "B", "thickness": 100}]}),
            ("wall.set", {"id": F.W1, "thickness": 300}),
            ("join.set", {"a": F.W1, "b": F.W2, "through": F.W1}),
            ("wall.create", {"id": W5, "level": F.LV1, "axis": [4500, 0, 4500, 3000], "thickness": 200, "height": 3000}),
            ("join.tee", {"stem": W5, "host": F.W1}),
            ("wall.split", {"id": F.W1, "at": 3000}),
            ("element.delete", {"id": F.W2}),
            ("history.undo", {}), ("history.undo", {}), ("history.redo", {}),
        ]
        for i, (name, args) in enumerate(steps):
            run_both(sa, sb, name, args)
            step(sa, sb, projlog, f"{i}:{name}")
        fresh_equal(sa, "끝")
    finally:
        sa.close()
        sb.close()


def test_3_가져온_프로젝트의_편집도_증분과_전체가_같다(tmp_path, projlog):
    """IFC 를 내보냈다 가져온 프로젝트(외래·기반 모드): 들어온 엔티티가 이미 투영이라 첫 flush 가 건너뛴 요소가 많다. 그 뒤 편집도 같다."""
    s = new_sess(tmp_path, "src.dobim")
    try:
        build_all(s)
        s.eng.flush_ifc()
        r = s.run("ifc.export", {"path": "t.ifc"})
        if not r["ok"]:
            r = s.run("ifc.export", {"path": "t.ifc"}, confirm=r["error"]["details"]["confirm_token"])
        assert r["ok"], r
    finally:
        s.close()
    from dobim_core import dispatch
    env = dispatch.Env(tmp_path, "t")
    try:
        r = dispatch.run(env, "ifc.import", {"source": "t.ifc", "path": "imp.dobim"})
        assert r["ok"], r
    finally:
        env.close()
    sa = kit.Session(tmp_path / "imp.dobim", create=False)
    try:
        assert sa.eng.ifc.base_mode
        take(projlog, sa)
        sa.eng.flush_ifc()
        complete(sa.eng, "가져온 뒤")
        rng = random.Random(5)
        for i, (name, args) in enumerate(gen_ops(rng, 30, {})):
            sa.run(name, args)
            sa.eng.flush_ifc()
            complete(sa.eng, f"{i}:{name}")
        fresh_equal(sa, "가져온 프로젝트")
    finally:
        sa.close()
