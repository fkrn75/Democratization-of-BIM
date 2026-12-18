# SPDX-License-Identifier: MPL-2.0
"""W2 아흔네 번째 PR(벽 조인 IFC 연결 관계의 증분 갱신, baseline.md 153절, 151.9 ⑧).

벽 조인을 IfcRelConnectsPathElements 로 투영한 뒤(151절) 5만 요소 모델에서 벽 하나를 고친 뒤의 flush 가 느려졌다:
flush 마다 모든 벽 조인 쌍을 훑어 표를 다시 만들고(wallconn_map) 동기화가 전체 집합을 견줬기 때문이다.
이번 조각은 바뀐 벽(행·신원이 바뀐 벽)과 바뀐 조인·접합 순서 쌍이 낀 쌍만 다시 계산하고 IFC 관계를 고친다(Engine.wallconn_update, IfcModel.sync_wall_connects 의 touched·dirty).
전체 계산은 열기·복구 뒤 첫 flush 와 넓은 변경(바뀐 것이 max(64, 벽 수/2) 넘음)에서만 한다. 결과는 어느 길로든 같아야 한다.
1. 증분 길: 벽 하나를 고친 flush 는 전체 표를 만들지 않고 낀 쌍만 다시 본다(재현), 열기·복구 뒤 첫 flush 는 전체
2. 같음: 무작위 편집 열(벽 이동·축 변경·두께·층·조인·풀기·T·접합 순서·분할·삭제·생성·되돌리기·다시 하기)마다 증분 결과 = 전체 재계산(표·IFC 관계·끝 종류·우선순위·해시),
   전체만 도는 쌍둥이 세션과도 같다, 넓은 변경 기준을 낮춰 두 길이 섞여도 같다
3. 가져온 프로젝트: 파일에서 읽은 관계(외래 관계 포함)가 있어도 같다
4. 실패 복구: 동기화가 실패하면 다음 flush 가 전체를 다시 계산한다
합성 데이터만 쓴다."""
import random

import pytest

import kit
from dobim_core import commands as C
from dobim_core import fixture as F
from dobim_core.engine import Engine

import ifcopenshell  # noqa: E402
import ifcopenshell.guid  # noqa: E402

W1, W2, W3 = F.W1, F.W2, F.W3                  # 기준 프로젝트: W1 (0,0)->(6000,0), W2 (6000,0)->(6000,4000), W3 (6000,4000)->(0,4000). W1-W2 만 조인
W5, W6, W7 = (kit.mkid("1", n) for n in (5, 6, 7))
GRID = [kit.mkid("1", 20 + i) for i in range(12)]   # 무작위 시험의 벽: 가로 4개(0..3)·세로 4개(4..7)의 격자(교차·T)와 네모 고리 4개(8..11, 모서리 L 넷: 접합 순서를 정할 수 있다)


def ok(r):
    assert r["ok"], r
    return r["result"]


def snap(eng) -> list:
    """flush 뒤 IFC 의 벽 조인 관계 전부(GlobalId·쪽·끝 종류·우선순위)."""
    eng.flush_ifc()
    eng.__dict__.setdefault("seen_modes", set()).add(eng._wc_mode)   # 편집 뒤 첫 flush 가 탄 길(check 가 해시를 구하며 다시 flush 해 마지막 방식은 덮인다)
    return sorted((r.GlobalId, r.RelatingElement.GlobalId, r.RelatedElement.GlobalId, r.RelatingConnectionType, r.RelatedConnectionType,
                   tuple(r.RelatingPriorities or ()), tuple(r.RelatedPriorities or ()), r.Description)
                  for r in eng.ifc.f.by_type("IfcRelConnectsPathElements"))


def check(s, label=""):
    """증분 결과 = 전체 재계산: 표(_wc_res)가 wallconn_map() 과 같고, IFC 관계·해시가 파일을 새로 연 엔진(전체 계산)과 같다."""
    got = snap(s.eng)
    assert s.eng._wc_res == s.eng.wallconn_map(), f"{label}: 표가 전체 재계산과 다르다"
    ref = Engine(s.path, "ref")
    try:
        assert snap(ref) == got, f"{label}: IFC 관계가 새로 연 엔진과 다르다"
        assert ref.ifc_hash() == s.eng.ifc_hash(), f"{label}: IFC 해시가 새로 연 엔진과 다르다"
    finally:
        ref.close()
    return got


def new_sess(tmp_path, name="a.dobim"):
    s = kit.Session(tmp_path / name)
    for n, a in F.SCRIPT:
        ok(s.run(n, a))
    return s


def mkwall(s, wid, axis, **kw):
    return s.run("wall.create", {"id": wid, "level": F.LV1, "axis": axis, "thickness": 200, "height": 3000, **kw})


def spy(monkeypatch):
    """전체 표 계산(wallconn_map)과 쌍 계산(_wc_pair)·join_conn 호출 수를 센다."""
    n = {"map": 0, "pair": 0, "conn": 0}
    om, op, oc = Engine.wallconn_map, Engine._wc_pair, C.join_conn

    def wm(self):
        n["map"] += 1
        return om(self)

    def wp(self, *a):
        n["pair"] += 1
        return op(self, *a)

    def jc(*a):
        n["conn"] += 1
        return oc(*a)
    monkeypatch.setattr(Engine, "wallconn_map", wm)
    monkeypatch.setattr(Engine, "_wc_pair", wp)
    monkeypatch.setattr(C, "join_conn", jc)
    return n


# ---------------------------------------------------------------- 1. 증분 길
def test_1_재현_벽_하나를_고친_flush_는_전체_표를_다시_만들지_않고_낀_쌍만_본다(tmp_path, monkeypatch):
    """main 에서는 flush 마다 wallconn_map(벽·조인 전체 훑기)이 불리고 증분 길(wallconn_update)이 없다.
    지금: 첫 flush 는 전체, 그 뒤 벽 하나를 고친 flush 는 전체 표를 만들지 않고 그 벽이 낀 조인 쌍만 다시 계산한다."""
    s = new_sess(tmp_path)
    try:
        # 조인이 여럿(벽 6개 사슬): 하나를 고쳐도 나머지 쌍은 그대로다
        ids = [kit.mkid("1", 40 + i) for i in range(6)]
        for i, w in enumerate(ids):   # 계단 꼴: 가로·세로가 번갈아 끝과 시작이 맞닿는다(L 조인)
            x, y = 20000 + 3000 * ((i + 1) // 2), 3000 * (i // 2)
            ok(mkwall(s, w, [x, y, x + 3000, y] if i % 2 == 0 else [x, y, x, y + 3000]))
        for a, b in zip(ids, ids[1:]):
            ok(s.run("join.set", {"a": a, "b": b}))
        n = spy(monkeypatch)
        s.eng.flush_ifc()
        assert s.eng._wc_mode == "full" and n["map"] == 1                      # 처음은 전체
        assert len(s.eng._wc_res) == 6                                         # W1-W2 와 사슬 5쌍
        n["map"] = n["pair"] = n["conn"] = 0
        ok(s.run("wall.set", {"id": ids[2], "name": "고침"}))                   # 이름만 바꿔도 행 객체가 바뀐다: 그 벽이 낀 쌍(둘)을 다시 본다
        s.eng.flush_ifc()
        assert s.eng._wc_mode == "delta" and n["map"] == 0                      # 전체 표는 만들지 않았다
        assert n["pair"] == 2 and n["conn"] == 2, n                             # 낀 쌍 둘(ids[1]-ids[2], ids[2]-ids[3])만 계산했다(나머지 4쌍은 건드리지 않음)
        n["map"] = n["pair"] = n["conn"] = 0
        s.eng.flush_ifc()                                                       # 바뀐 것이 없으면 아무 쌍도 보지 않는다
        assert s.eng._wc_mode == "delta" and n["pair"] == 0 and n["map"] == 0
        check(s)
    finally:
        s.close()


def test_1_열기_뒤_첫_flush_는_전체고_그_뒤는_증분이다(tmp_path):
    s = new_sess(tmp_path)
    try:
        s.eng.flush_ifc()
        assert s.eng._wc_mode == "full"
    finally:
        s.close()
    s = kit.Session(tmp_path / "a.dobim", create=False)
    try:
        assert s.eng._wc_res is None
        s.eng.flush_ifc()
        assert s.eng._wc_mode == "full" and s.eng._wc_res == s.eng.wallconn_map()
        ok(s.run("wall.move", {"id": W2, "dx": 0, "dy": 500}))
        s.eng.flush_ifc()
        assert s.eng._wc_mode == "delta"
        check(s)
    finally:
        s.close()


def test_1_조인이_없는_프로젝트는_관계가_없고_조인이_생기면_증분으로_만든다(tmp_path):
    s = kit.Session(tmp_path / "a.dobim")
    try:
        ok(s.run("level.create", {"id": F.LV1, "name": "1F", "elevation": 0}))
        ok(mkwall(s, W1, [0, 0, 6000, 0]))
        ok(mkwall(s, W2, [6000, 0, 6000, 4000]))
        assert snap(s.eng) == [] and s.eng._wc_res == {}
        ok(s.run("join.set", {"a": W1, "b": W2}))
        got = check(s)
        assert s.eng._wc_mode == "delta" and [(g[1], g[2], g[3], g[4]) for g in got] == [(W1, W2, "ATEND", "ATSTART")]
        ok(s.run("join.clear", {"a": W1, "b": W2}))
        assert check(s) == []
    finally:
        s.close()


def test_1_지시한_편집마다_증분이_전체와_같다(tmp_path):
    """끝 종류가 바뀌는 이동·접합 순서(우선순위)·층 수 변화·T·분할·지우기·되돌리기·다시 하기를 하나씩 해 보고 매번 전체 재계산과 대조한다."""
    s = new_sess(tmp_path)
    try:
        check(s, "처음")
        steps = [
            ("wall.move", {"id": W2, "dx": -1500, "dy": 0}),                       # L -> T(조인점이 W1 중간): W1 쪽 ATEND -> ATPATH
            ("wall.move", {"id": W2, "dx": 1500, "dy": 0}),                        # 되돌림
            ("join.set", {"a": W1, "b": W2, "through": W2}),                        # 접합 순서: 우선순위가 붙는다
            ("wall.layers", {"id": W2, "layers": [{"material": "A", "thickness": 100}, {"material": "B", "thickness": 100}]}),   # 층 수 2: 우선순위 길이가 바뀐다
            ("wall.layers", {"id": W1, "layers": [{"material": "A", "thickness": 50}, {"material": "B", "thickness": 50}, {"material": "C", "thickness": 100}]}),
            ("wall.set", {"id": W1, "thickness": 300}),
            ("join.set", {"a": W1, "b": W2, "through": W1}),                        # 기본으로 돌아간다: 우선순위가 사라진다
            ("wall.create", {"id": W5, "level": F.LV1, "axis": [4500, 0, 4500, 3000], "thickness": 200, "height": 3000}),
            ("join.tee", {"stem": W5, "host": W1}),
            ("wall.split", {"id": W1, "at": 3000}),
            ("join.auto", {"level": F.LV1, "tee": True}),
            ("element.delete", {"id": W2}),
            ("history.undo", {}), ("history.undo", {}), ("history.redo", {}),
            ("wall.set", {"id": W3, "axis": [6000, 4000, 0, 4000]}),
            ("join.clear", {"a": W1, "b": W5}),
            ("history.undo", {}),
            ("wall.set", {"id": W5, "no_join": ["start"]}),
        ]
        for i, (name, args) in enumerate(steps):
            s.run(name, args)
            check(s, f"{i}:{name}")
        assert "delta" in s.eng.seen_modes
    finally:
        s.close()


# ---------------------------------------------------------------- 2. 무작위 편집 열
def gen_ops(rng, n: int, walls: list) -> list:
    """무작위 편집 열(이름, 인자) n 개. 거절되는 것도 섞인다(같은 열이 두 세션에 똑같이 거절된다)."""
    ops = []
    ids = list(walls)
    nid = 100
    for _ in range(n):
        k = rng.choice(["move", "move", "axis", "thick", "layers", "set", "set", "clear", "tee", "through", "through", "split", "delete", "create", "auto",
                        "undo", "undo", "redo", "clearpairs", "name"])
        a, b = rng.sample(ids, 2)
        if k == "move":
            ops.append(("wall.move", {"id": a, "dx": rng.choice([-1500, -500, 0, 500, 1500, 3000]), "dy": rng.choice([-1500, -500, 0, 500, 1500])}))
        elif k == "axis":
            x, y = rng.choice([0, 3000, 6000, 9000]) + 20000, rng.choice([0, 3000, 6000, 9000])
            ops.append(("wall.set", {"id": a, "axis": [x, y, x + rng.choice([3000, 6000]), y + rng.choice([0, 3000])]}))
        elif k == "thick":
            ops.append(("wall.set", {"id": a, "thickness": rng.choice([100, 200, 300])}))
        elif k == "name":
            ops.append(("wall.set", {"id": a, "name": f"n{rng.randrange(1000)}"}))
        elif k == "layers":
            m = rng.choice([1, 2, 3])
            ops.append(("wall.layers", {"id": a, "layers": [{"material": f"M{i}", "thickness": 300 // m} for i in range(m)]}))
            ops.append(("wall.set", {"id": a, "thickness": 300 // m * m}))
        elif k == "set":
            ops.append(("join.set", {"a": a, "b": b}))
        elif k == "through":   # 고리의 이웃 둘: L 모서리라 접합 순서(through)가 걸린다
            i = rng.randrange(4)
            a, b = GRID[8 + i], GRID[8 + (i + 1) % 4]
            ops.append(("join.set", {"a": a, "b": b, "through": rng.choice([a, b])}))
        elif k == "clear":
            ops.append(("join.clear", {"a": a, "b": b}))
        elif k == "tee":
            ops.append(("join.tee", {"stem": a, "host": b}))
        elif k == "split":
            ops.append(("wall.split", {"id": a, "at": rng.choice([1000, 2000, 3000])}))
        elif k == "delete":
            ops.append(("element.delete", {"id": a}))
        elif k == "create":
            nid += 1
            w = kit.mkid("1", nid)
            x, y = rng.choice([0, 3000, 6000, 9000]) + 20000, rng.choice([0, 3000, 6000, 9000])
            ops.append(("wall.create", {"id": w, "level": F.LV1, "axis": [x, y, x + 3000, y], "thickness": 200, "height": 3000}))
            ids.append(w)
        elif k == "auto":
            ops.append(("join.auto", {"level": F.LV1, "tee": rng.random() < 0.5}))
        elif k == "undo":
            ops.append(("history.undo", {}))
            if rng.random() < 0.5:   # 되돌린 뒤 바로 다시 하기도 섞는다
                ops.append(("history.redo", {}))
        elif k == "redo":
            ops.append(("history.redo", {}))
        elif k == "clearpairs":
            ops.append(("join.clear", {"pairs": [[a, b], [b, rng.choice(ids)]]}))
    return ops


def build_grid(s):
    """벽 12개를 만든다: 격자(가로 4·세로 4)는 교점마다 조인(T·교차), 네모 고리(4)는 모서리마다 L 조인."""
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


@pytest.mark.parametrize("seed", [20261218, 7, 424242, 31337])
def test_2_무작위_편집_열마다_증분이_전체_재계산과_쌍둥이_세션과_같다(tmp_path, seed):
    """같은 편집 열을 (가) 증분 세션과 (나) 전체만 도는 세션(넓은 변경 기준 0)에 넣고, 몇 편집마다 두 세션과 파일을 새로 연 엔진(전체)을 대조한다.
    열 길이 60 편집 + 되돌리기·다시 하기가 섞인다. 증분 길을 실제로 탔는지(delta)와 두 세션의 IFC 의미 해시까지 본다."""
    rng = random.Random(seed)
    sa, sb = new_sess(tmp_path, "a.dobim"), new_sess(tmp_path, "b.dobim")
    try:
        sb.eng.WC_WIDE_MIN, sb.eng.WC_WIDE_DIV = 0, 10 ** 9    # (나): 바뀐 것이 하나라도 있으면 전체
        for s in (sa, sb):
            build_grid(s)
        ops = gen_ops(rng, 60, GRID)
        i = 0
        while i < len(ops):
            m = rng.choice([1, 1, 2, 3])                       # 한 번에 1~3 편집을 하고 flush(여러 편집이 쌓인 flush 도 본다)
            for name, args in ops[i:i + m]:
                ra, rb = sa.run(name, args), sb.run(name, args)
                assert ra["ok"] == rb["ok"], (name, args, ra, rb)
            i += m
            ga, gb = check(sa, f"seed {seed} op {i}"), snap(sb.eng)
            assert sb.eng._wc_res == sb.eng.wallconn_map()
            assert ga == gb, f"seed {seed} op {i}: 증분 세션과 전체만 도는 세션의 관계가 다르다"
        assert "delta" in sa.eng.seen_modes and "full" in sb.eng.seen_modes, (sa.eng.seen_modes, sb.eng.seen_modes)
        assert sa.eng.ifc_hash() == sb.eng.ifc_hash()   # 두 세션의 IFC 의미 해시도 같다(내보낸 파일은 머리말 시각·집합 순서 때문에 바이트가 같지 않다)
        r = kit.full_check(sa, tmp_path, validate=True)
        assert r["ok"], r["diffs"]
    finally:
        sa.close()
        sb.close()


@pytest.mark.parametrize("seed", [11, 99])
def test_2_넓은_변경_기준을_낮추면_전체와_증분이_섞여도_같다(tmp_path, seed):
    """기준을 max(2, 0) 으로 낮춰 바뀐 것이 셋 넘으면 전체·아니면 증분으로 가게 한다: 두 길이 번갈아 나오고 결과는 같다."""
    rng = random.Random(seed)
    s = new_sess(tmp_path)
    try:
        s.eng.WC_WIDE_MIN, s.eng.WC_WIDE_DIV = 2, 10 ** 9
        build_grid(s)
        ops = gen_ops(rng, 50, GRID)
        i = 0
        while i < len(ops):
            m = rng.choice([1, 2, 4])
            for name, args in ops[i:i + m]:
                s.run(name, args)
            i += m
            check(s, f"seed {seed} op {i}")
        assert {"full", "delta"} <= s.eng.seen_modes, s.eng.seen_modes
    finally:
        s.close()


def test_2_넓은_변경의_기준은_바뀐_수와_벽_수로_정한다(tmp_path):
    """바뀐 벽·쌍이 max(64, 벽 수/2) 이하면 증분, 넘으면 전체(결과는 같다)."""
    s = new_sess(tmp_path)
    try:
        s.eng.flush_ifc()
        ok(s.run("wall.move", {"id": W2, "dx": 0, "dy": 100}))
        s.eng.flush_ifc()
        assert s.eng._wc_mode == "delta"
        assert Engine.WC_WIDE_MIN == 64 and Engine.WC_WIDE_DIV == 2
        s.eng._wc_dirty.update(f"x{i}" for i in range(65))                      # 바뀐 벽이 65 개(벽 수의 1/2 은 2): 넓은 변경
        s.eng.flush_ifc()
        assert s.eng._wc_mode == "full"
        check(s)
    finally:
        s.close()


# ---------------------------------------------------------------- 3. 가져온 프로젝트
def test_3_가져온_프로젝트의_편집도_증분과_전체가_같고_외래_관계는_그대로다(tmp_path):
    s = new_sess(tmp_path, "src.dobim")
    try:
        build_grid(s)
        s.eng.flush_ifc()
        r = s.run("ifc.export", {"path": "t.ifc"})
        if not r["ok"]:
            r = s.run("ifc.export", {"path": "t.ifc"}, confirm=r["error"]["details"]["confirm_token"])
        assert r["ok"], r
    finally:
        s.close()
    f = ifcopenshell.open(str(tmp_path / "t.ifc"))
    f.create_entity("IfcRelConnectsPathElements", GlobalId=ifcopenshell.guid.new(), Name="ext", RelatingElement=f.by_guid(W3), RelatedElement=f.by_guid(W1),
                    RelatingPriorities=[], RelatedPriorities=[], RelatedConnectionType="ATPATH", RelatingConnectionType="ATPATH")
    f.write(str(tmp_path / "ext.ifc"))
    from dobim_core import dispatch
    env = dispatch.Env(tmp_path, "t")
    try:
        r = dispatch.run(env, "ifc.import", {"source": "ext.ifc", "path": "imp.dobim"})
        assert r["ok"], r
    finally:
        env.close()
    s = kit.Session(tmp_path / "imp.dobim", create=False)
    try:
        assert s.eng.ifc.base_mode
        ext0 = [g for g in snap(s.eng) if g[7] != "DoBIM wall join"]
        assert len(ext0) == 1 and s.eng._wc_mode == "full"                      # 첫 flush 는 전체(파일의 관계를 훑는다)
        rng = random.Random(5)
        for name, args in gen_ops(rng, 40, GRID):
            s.run(name, args)
            got = check(s, name)
            assert [g for g in got if g[7] != "DoBIM wall join"] == ext0       # 외래 관계는 늘 그대로
        assert "delta" in s.eng.seen_modes
    finally:
        s.close()


# ---------------------------------------------------------------- 4. 실패 복구
def test_4_동기화가_실패하면_다음_flush_가_전체를_다시_계산한다(tmp_path, monkeypatch):
    from dobim_core.ifc_model import IfcModel
    s = new_sess(tmp_path)
    try:
        build_grid(s)
        check(s)
        ok(s.run("wall.move", {"id": GRID[0], "dx": 0, "dy": 300}))
        orig = IfcModel.sync_wall_connects
        calls = {"n": 0}

        def boom(self, *a, **k):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("테스트용 실패")
            return orig(self, *a, **k)
        monkeypatch.setattr(IfcModel, "sync_wall_connects", boom)
        with pytest.raises(Exception):
            s.eng.flush_ifc()
        assert s.eng._wc_res is None   # 실패한 flush 의 표는 믿지 않는다(복구가 상태를 다시 만들었다): 다음은 전체
        monkeypatch.setattr(IfcModel, "sync_wall_connects", orig)
        got = check(s, "실패 뒤")
        assert got
    finally:
        s.close()


# ---------------------------------------------------------------- 5. 동기화 단위
def test_5_행이_바뀐_벽이_낀_기존_관계는_표에_없고_다시_볼_쌍에도_없어도_다시_본다(tmp_path):
    """한쪽이 저작이 아니어서 남겨 둔 관계(외래·분리 벽 낀)는 그 벽이 저작으로 돌아오면(되돌리기) 표에 없는 관계라 지워야 한다.
    전체 동기화는 매번 모든 관계를 보지만 증분은 바뀐 벽(dirty)의 관계를 따로 봐야 같다."""
    s = new_sess(tmp_path)
    try:
        eng = s.eng
        snap(eng)
        ifc = eng.ifc
        pair = (W1, W3)
        ifc.sync_wall_connects({pair: ("ATEND", "ATSTART")}, lambda w: True)             # 표에 있어 만든다
        assert pair in ifc._wc
        ifc.sync_wall_connects({}, lambda w: w != W1)                                      # 표에서 빠졌지만 W1 이 저작이 아니라 남긴다
        assert pair in ifc._wc
        ifc.sync_wall_connects({}, lambda w: True, set(), set())                           # 바뀐 것이 없다고 하면 그대로(증분이라 보지 않는다)
        assert pair in ifc._wc
        ifc.sync_wall_connects({}, lambda w: True, set(), {W1})                            # W1 의 행이 바뀌었다(저작으로 돌아왔다): 다시 보고 지운다
        assert pair not in ifc._wc and not [r for r in ifc.f.by_type("IfcRelConnectsPathElements") if r.RelatingElement.GlobalId == W1 and r.RelatedElement.GlobalId == W3]
    finally:
        s.close()
