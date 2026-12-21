# SPDX-License-Identifier: MPL-2.0
"""W2 백 번째 PR(열기 뒤 첫 flush 단축, baseline.md 159절, 154.8 ②·158.10 이월).

프로젝트를 열고 처음 flush 할 때는 모든 요소를 IFC 로 투영한다. 5만 요소 합성 모델에서 약 340초였고, 구간 시계로 재 보니 시간의 59%가 "요소를 층에 하나씩 담는"
ifcopenshell 호출이었다(`assign_container` 는 요소 하나를 더할 때마다 관계의 대상 목록 전체를 읽어 `list(set(기존) | {새 요소})` 로 다시 쓴다: 요소마다 O(N)).
이번 조각은 그 목록 갱신을 flush 한 번 동안 모았다가 관계마다 한 번에 쓴다(`IfcModel.begin_bulk`/`end_bulk`). 같은 방식의 공간 집합(IfcRelAggregates),
개구부 붙이기(add_feature 의 행렬 왕복), 의도 속성셋(add_pset·edit_pset), 엔티티 생성의 파이썬 호출 비용도 줄였다. **내보낸 IFC 는 STEP 번호·목록 순서까지 main 과 같다.**
1. 순서 모사: 모아 쓴 목록의 순서 = 요소를 하나씩 담은 ifcopenshell 호출의 순서(집합 반복 순서: 같은 파일에서 두 길을 견준다)
2. 열쇠: 엔티티와 같은 해시를 내는 열쇠(complex)·대체 열쇠, 묶음 쓰기를 못 쓰는 파일(사람·조직, 되돌리기 기록 중, 이미 켜짐)
3. 하위호환(STEP 번호까지): 묶음 쓰기를 끈 프로세스와 켠 프로세스의 내보낸 IFC(GlobalId·시각만 가림)가 같다: 새 프로젝트·가져온 프로젝트, 무작위 편집 열
4. 호출 수: 같은 층에 요소가 N개여도 목록을 쓰는 호출은 관계 수만큼(요소 수와 무관). 끄면 요소 수만큼
5. 실패 주입: 첫 flush 중간에 DobimError·그 밖의 예외가 나도 장부(container_of)와 IFC 가 맞고 다음 flush 가 이어 해 새로 연 엔진과 같다
6. 라이브 = 새로 열기(반올림 없음), IFC4·IFC2X3 내보내기 검증 오류 0·왕복 해시
합성 데이터만 쓴다."""
import json
import os
import random
import subprocess
import sys
import textwrap
from collections import Counter
from pathlib import Path

import ifcopenshell
import ifcopenshell.api.aggregate as api_aggregate
import ifcopenshell.api.spatial as api_spatial
import ifcopenshell.validate as IV
import pytest

import kit
import test_w2_flush_spec_incremental as T
from test_w2_opening_placement_exact import same_exact
from test_w2_undo_covers_fresh_parity import authored, exported, imported_session, problems  # noqa: F401  (픽스처·도구 재사용)
from dobim_core import ifc_model as IM
from dobim_core import queries as Q
from dobim_core.errors import DobimError

MODES = ["new", "imported"]
mk = kit.mkid


# ---------------------------------------------------------------- 1. 순서 모사
def _guid():
    return ifcopenshell.guid.new()


def _file_with(n_el: int, cls: str):
    f = ifcopenshell.file(schema="IFC4")
    s1 = f.create_entity("IfcBuildingStorey", GlobalId=_guid())
    s2 = f.create_entity("IfcBuildingStorey", GlobalId=_guid())
    els = [f.create_entity(cls, GlobalId=_guid()) for _ in range(n_el)]
    return f, s1, s2, els


def _ids(rel, attr):
    return [e.id() for e in getattr(rel, attr)]


@pytest.mark.parametrize("n", [1, 2, 3, 5, 9, 33, 200, 1500])
@pytest.mark.parametrize("start", [0, 4, 60])
def test_1_담기_목록_순서가_요소를_하나씩_담은_ifcopenshell_호출과_같다(n, start):
    """같은 파일에서 기준(층 하나에 요소를 하나씩 assign_container)과 모아 쓰기(다른 층의 관계에 _RelBulk)가 같은 순서를 낸다. start = 모으기 전에 이미 든 요소 수(한꺼번에 담은 것)."""
    f, s1, s2, els = _file_with(start + n, "IfcWall")
    if start:
        api_spatial.assign_container(f, products=els[:start], relating_structure=s1)
    else:
        api_spatial.assign_container(f, products=[els[0]], relating_structure=s1)   # 관계는 있어야 한다(첫 요소는 예전 경로로 만든다)
        start = 1
        n -= 1
        if n == 0:
            return
    rel1 = s1.ContainsElements[0]
    rel2 = f.create_entity("IfcRelContainedInSpatialStructure", GlobalId=_guid(), RelatedElements=list(rel1.RelatedElements), RelatingStructure=s2)
    bk = IM._RelBulk(rel2, "RelatedElements")
    for w in els[start:start + n]:
        api_spatial.assign_container(f, products=[w], relating_structure=s1)   # 기준: 하나씩
        bk.add(w)                                                                # 모아 쓰기
    bk.write()
    assert _ids(rel2, "RelatedElements") == _ids(rel1, "RelatedElements"), f"n={n} start={start}: 목록 순서가 다르다"
    assert len(rel2.RelatedElements) == start + n


@pytest.mark.parametrize("n", [1, 2, 5, 33, 400])
def test_1_집합_목록_순서가_요소를_하나씩_집합한_ifcopenshell_호출과_같다(n):
    """공간을 층에 집합(IfcRelAggregates.RelatedObjects)하는 assign_object 도 같다."""
    f, s1, s2, els = _file_with(n + 1, "IfcSpace")
    api_aggregate.assign_object(f, products=[els[0]], relating_object=s1)
    rel1 = s1.IsDecomposedBy[0]
    rel2 = f.create_entity("IfcRelAggregates", GlobalId=_guid(), RelatedObjects=list(rel1.RelatedObjects), RelatingObject=s2)
    bk = IM._RelBulk(rel2, "RelatedObjects")
    for sp in els[1:]:
        api_aggregate.assign_object(f, products=[sp], relating_object=s1)
        bk.add(sp)
    bk.write()
    assert _ids(rel2, "RelatedObjects") == _ids(rel1, "RelatedObjects")


def test_1_하나씩과_한꺼번에는_순서가_다르다_그래서_이력을_되풀이한다():
    """모사가 필요한 이유(재현): 한 번에 만든 집합의 반복 순서는 하나씩 더한 순서와 다르다. 이 모사가 `list(set(L) | {p})` 를 같은 이력으로 되풀이하지 않으면 바이트가 달라진다."""
    f, s1, s2, els = _file_with(400, "IfcWall")
    for w in els:
        api_spatial.assign_container(f, products=[w], relating_structure=s1)
    one_by_one = _ids(s1.ContainsElements[0], "RelatedElements")
    at_once = [e.id() for e in list(set(els))]
    assert one_by_one != at_once, "하나씩 담은 순서와 한꺼번에 만든 집합 순서가 우연히 같다(시험 전제가 깨졌다)"
    assert sorted(one_by_one) == sorted(at_once)


# ---------------------------------------------------------------- 2. 열쇠·켤 수 없는 파일
class _Fake:
    """엔티티를 흉내 낸 것: 해시와 번호만 있다."""

    def __init__(self, h, i):
        self._h, self._i = h, i

    def __hash__(self):
        return self._h

    def id(self):
        return self._i


EDGES = [0, 1, -2, 2, 1000002, 1000003, 1000004, (1 << 61) - 1, 1 << 61, (1 << 62), (1 << 63) - 1, -(1 << 63), -(1 << 61), -1000003, 2 ** 53, 2 ** 53 + 1, 12345678901234567]


def test_2_열쇠의_해시가_엔티티의_해시와_같다():
    """complex 열쇠: 어떤 64비트 해시도 정수 값 두 실수의 합으로 만든다. 같지 못하면 대체 열쇠(_OrdKey)도 같은 해시를 낸다."""
    rng = random.Random(7)
    emap: dict = {}
    for h in EDGES + [rng.randrange(-(1 << 63), 1 << 63) for _ in range(2000)]:
        ent = _Fake(h, len(emap) + 1)
        want = hash(ent)   # -1 은 -2 로 바뀐다
        k = IM._ord_key(ent, emap)
        assert hash(k) == want, (h, hash(k))
        assert emap[k] is ent


def test_2_같은_해시의_다른_엔티티는_다른_열쇠를_받고_같은_엔티티는_같은_열쇠다():
    emap: dict = {}
    a, b, c = _Fake(777, 1), _Fake(777, 2), _Fake(777, 1)   # c 는 a 와 같은 번호(목록에 두 번 든 같은 엔티티)
    ka, kb, kc = IM._ord_key(a, emap), IM._ord_key(b, emap), IM._ord_key(c, emap)
    assert ka != kb and hash(ka) == hash(kb)
    assert kc == ka
    assert emap[ka] is a and emap[kb] is b


def test_2_해시가_같은_두_엔티티가_섞여도_순서가_하나씩_담은_것과_같다(monkeypatch):
    """해시가 겹치는 엔티티(드물다)가 있어도 모사가 해시·삽입 순서만 쓰므로 같다(가짜 엔티티로 `list(set(L)|{p})` 와 직접 견준다)."""
    rng = random.Random(3)
    items = [_Fake(rng.choice([5, 5, 5, 17, 17, 123456789]) if i % 7 == 0 else rng.randrange(-(1 << 63), 1 << 63), i) for i in range(1, 300)]
    emap: dict = {}
    keys = [IM._ord_key(x, emap) for x in items]
    got = [emap[k].id() for k in IM._seq_union([], keys)]
    # 직접: 같은 연산을 가짜 엔티티 자체로(__eq__ 는 번호 비교가 아니라 동일성이라 해시가 같아도 다른 원소다)
    cur: list = []
    for x in items:
        cur = list(set(cur) | {x})
    assert got == [x.id() for x in cur]


def test_2_쓸_수_없는_파일에서는_묶음_쓰기가_꺼진다():
    m = IM.IfcModel("00000000-0000-0000-0000-000000000001")
    assert m.begin_bulk() is True
    assert m.begin_bulk() is False   # 이미 켜졌다(켠 쪽이 끝낸다)
    m.end_bulk()
    assert m._bulk is None and m._pw is None
    m.end_bulk()   # 꺼진 채 부르면 아무 일도 없다
    m.f.begin_transaction()
    assert m.begin_bulk() is False   # 되돌리기 기록 중
    m.f.end_transaction()
    m.f.create_entity("IfcPersonAndOrganization")
    m.f.create_entity("IfcApplication")
    assert m.begin_bulk() is False   # 사람·조직·응용이 있으면 API 가 소유자 기록을 붙인다


# ---------------------------------------------------------------- 3. 하위호환: STEP 번호까지 같다(프로세스 쌍)
RUNNER = textwrap.dedent('''
    import hashlib, json, os, random, re, sys
    from pathlib import Path
    import ifcopenshell
    import kit
    import test_w2_flush_spec_incremental as T
    from test_w2_undo_covers_fresh_parity import imported_session
    from dobim_core import ifc_model as IM

    import uuid
    _rnd = random.Random(99)
    uuid.uuid4 = lambda: uuid.UUID(int=_rnd.getrandbits(128), version=4)   # 프로젝트 GUID(= 자동 id 의 씨앗)를 프로세스마다 같게: 두 프로세스의 텍스트를 견주려면 무작위 id 가 없어야 한다

    mode, seed, tmp = sys.argv[1], int(sys.argv[2]), Path(sys.argv[3])
    if os.environ.get("NOBULK"):
        IM.IfcModel.begin_bulk = lambda self: False
    writes = [0]
    orig = IM._RelBulk.write

    def write(self):
        writes[0] += 1
        return orig(self)
    IM._RelBulk.write = write

    def mtext(eng):
        t = eng.ifc.f.to_string()
        t = "\\n".join(ln for ln in t.split("\\n") if not ln.startswith("FILE_NAME"))
        t = re.sub(r"'[0-9A-Za-z_$]{22}'", "'G'", t)
        return hashlib.sha256(t.encode()).hexdigest()[:16]

    if mode == "new":
        s = T.new_sess(tmp, "a.dobim")
        T.build_all(s)
    else:
        # 가져올 IFC 는 부모 프로세스가 한 번 내보낸 같은 파일이다(내보낼 때마다 일부 요소의 GlobalId·이름이 무작위로 다시 매겨져 프로세스마다 만들면 두 쪽이 다르다)
        gm = json.loads(Path(sys.argv[5]).read_text(encoding="utf-8"))
        d2 = tmp / "imp"
        d2.mkdir()
        s = imported_session(d2, (Path(sys.argv[4]), gm))
    T.bulk(s, 24)
    for i in range(0, 24, 2):
        r = s.run("family.place", {"id": kit.mkid("9", 600 + i), "family": "window.fixed", "host": kit.mkid("1", 500 + i), "offset": 800})
        assert r["ok"], r
    chain = []
    s.eng.flush_ifc()
    chain.append(mtext(s.eng))
    rng = random.Random(seed)
    ops = T.gen_ops(rng, 40, {})
    for k, (name, args) in enumerate(ops):
        if name == "opening.wall" and "id" not in args:   # id 를 안 주면 무작위 id(= 이름)가 매겨져 두 프로세스의 텍스트가 달라진다
            ops[k] = (name, dict(args, id=kit.mkid("9", 700 + k)))
    i = 0
    while i < len(ops):
        m = rng.choice([1, 2, 3])
        for name, args in ops[i:i + m]:
            s.run(name, args)
        i += m
        s.eng.flush_ifc()
        chain.append(mtext(s.eng))
    print(json.dumps({"chain": chain, "writes": writes[0], "elements": len(s.eng.st.el)}))
    s.close()
''')


def _run_pair(tmp_path, mode, seed, exported_=None):
    """묶음 쓰기를 끈 프로세스와 켠 프로세스에서 같은 일을 하고 단계마다 낸 IFC 텍스트(GlobalId·머리말 시각만 가림)의 해시 열을 돌려준다.
    엔티티 해시는 프로세스 전체의 인스턴스 생성 순번에서 나와 한 프로세스 안에서는 두 파일을 견줄 수 없다: 프로세스를 나누고 해시 시드를 고정한다."""
    outs = {}
    here = Path(__file__).resolve().parent
    extra: list = []
    if mode == "imported":
        src, gm = exported_
        gm_path = tmp_path / "gm.json"
        gm_path.write_text(json.dumps(gm), encoding="utf-8")
        extra = [str(src), str(gm_path)]
    env = dict(os.environ, PYTHONHASHSEED="0", PYTHONIOENCODING="utf-8", PYTHONUTF8="1",
               PYTHONPATH=os.pathsep.join([str(here.parent / "src"), str(here.parent / "tools"), str(here)]))
    for tag, nobulk in (("off", True), ("on", False)):
        d = tmp_path / tag
        d.mkdir()
        e = dict(env)
        if nobulk:
            e["NOBULK"] = "1"
        r = subprocess.run([sys.executable, "-c", RUNNER, mode, str(seed), str(d), *extra], capture_output=True, text=True, env=e, timeout=900)
        assert r.returncode == 0, r.stderr[-2000:]
        outs[tag] = json.loads(r.stdout.strip().splitlines()[-1])
    return outs


@pytest.mark.parametrize("mode,seed", [("new", 11), ("new", 20261221), ("imported", 5)])
def test_3_묶음_쓰기를_켠_프로세스의_IFC_가_끈_프로세스와_STEP_번호까지_같다(tmp_path, exported, mode, seed):
    outs = _run_pair(tmp_path, mode, seed, exported)
    off, on = outs["off"], outs["on"]
    assert len(off["chain"]) >= 10 and off["elements"] > 80
    assert off["writes"] == 0, "끈 쪽이 모아 쓰기를 했다(시험 도구 오류)"
    assert on["writes"] >= 1, "켠 쪽이 모아 쓰기를 하지 않았다(재현이 안 된다)"
    assert on["chain"] == off["chain"], "단계별 IFC 텍스트가 다르다: " + str([i for i, (a, b) in enumerate(zip(on["chain"], off["chain"])) if a != b][:5])


# ---------------------------------------------------------------- 4. 호출 수(시간 문턱이 아니라 호출 수로 증가율을 고정)
@pytest.fixture
def api_counts(monkeypatch):
    cnt: Counter = Counter()

    def spy(mod, name):
        orig = getattr(mod, name)

        def w(*a, **k):
            cnt[name] += 1
            return orig(*a, **k)
        monkeypatch.setattr(mod, name, w)
    spy(IM.api_spatial, "assign_container")
    spy(IM.api_aggregate, "assign_object")
    spy(IM.api_feature, "add_feature")
    spy(IM.api_pset, "add_pset")
    orig_w = IM._RelBulk.write

    def write(self):
        cnt["rel_write"] += 1
        return orig_w(self)
    monkeypatch.setattr(IM._RelBulk, "write", write)
    return cnt


def _first_flush_counts(tmp_path, n, api_counts, bulk=True):
    s = T.new_sess(tmp_path, f"c{n}{bulk}.dobim")
    T.bulk(s, n)
    api_counts.clear()   # 명령이 일하는 동안의 호출은 세지 않는다: 열기 뒤 첫 flush 만
    s.eng.flush_ifc()
    cnt = Counter(api_counts)
    api_counts.clear()
    projected = sum(len(s.eng.st.by_kind.get(k, ())) for k in ("wall", "door", "space", "slab"))
    s.close()
    return cnt, projected


def test_4_첫_flush_의_목록_쓰기_호출은_관계_수만큼이다_요소_수와_무관하다(tmp_path, api_counts):
    c1, n1 = _first_flush_counts(tmp_path, 10, api_counts)
    c2, n2 = _first_flush_counts(tmp_path, 60, api_counts)
    assert n2 >= n1 + 100
    # 같은 층에 요소가 늘어도 예전 경로(assign_container·assign_object·add_feature·add_pset)를 부르는 횟수는 그대로다(층마다 첫 요소 하나뿐)
    for k in ("assign_container", "assign_object", "add_feature", "add_pset"):
        assert c1[k] == c2[k], (k, c1[k], c2[k])
    # 속성셋이 이미 걸린 요소(기준 프로젝트의 몇 개)는 예전 경로로 간다: 요소 수와 무관한 몇 개뿐이다
    assert c1["assign_container"] <= 8 and c1["add_pset"] <= 4 and c1["add_feature"] == 0
    assert c1["rel_write"] == c2["rel_write"] >= 1   # 관계마다 한 번씩 쓴다


def test_4_편집_하나_뒤_flush_는_층의_관계_목록을_읽지_않는다(tmp_path, monkeypatch):
    """새 요소가 하나뿐인 flush(문 하나 놓기)에서 모으기 시작할 때의 목록(층 요소 수만큼)을 열쇠로 만들면 5만 요소 모델에서 한 번에 십수 ms 가 더 든다(bench 의 family place +38%)."""
    s = _sess(tmp_path, "one.dobim", 30)
    try:
        s.eng.flush_ifc()
        calls = {"n": 0}
        orig = IM._ord_key

        def spy(e, emap):
            calls["n"] += 1
            return orig(e, emap)
        monkeypatch.setattr(IM, "_ord_key", spy)
        w = kit.mkid("1", 500)
        assert s.run("door.place", {"id": kit.mkid("2", 900), "host": w, "offset": 300, "width": 600, "height": 2000})["ok"]
        s.eng.flush_ifc()
        assert calls["n"] == 0, f"새 요소 하나인데 열쇠를 {calls['n']}개 만들었다"
        assert s.run("door.place", {"id": kit.mkid("2", 901), "host": w, "offset": 1700, "width": 600, "height": 2000})["ok"]
        assert s.run("door.place", {"id": kit.mkid("2", 902), "host": w, "offset": 2300, "width": 500, "height": 2000})["ok"]
        s.eng.flush_ifc()
        assert 0 < calls["n"] <= 200   # 새 요소가 둘 이상이면 그 층의 목록을 한 번 읽는다(요소마다가 아니다)
        contain_ok(s.eng)
    finally:
        s.close()


def test_4_재현_묶음_쓰기를_끄면_호출이_요소_수만큼이다(tmp_path, api_counts, monkeypatch):
    monkeypatch.setattr(IM.IfcModel, "begin_bulk", lambda self: False)
    c1, n1 = _first_flush_counts(tmp_path, 10, api_counts, bulk=False)
    c2, n2 = _first_flush_counts(tmp_path, 60, api_counts, bulk=False)
    assert c2["assign_container"] >= c1["assign_container"] + 100 and c2["add_feature"] >= c1["add_feature"] + 50 and c2["add_pset"] >= c1["add_pset"] + 100
    assert c1["rel_write"] == c2["rel_write"] == 0


# ---------------------------------------------------------------- 5. 실패 주입
def contain_ok(eng):
    """투영 장부(container_of)가 가리키는 층과 IFC 의 담기·집합 관계가 일치한다(모아 둔 목록이 빠짐없이 쓰였다)."""
    m = eng.ifc
    assert m._bulk is None, "묶음 쓰기가 꺼지지 않았다"
    for eid, lv in m.container_of.items():
        e = m.ents.get(eid)
        if e is None:
            continue
        if m.kinds.get(eid) in ("space", "site"):
            rels = [r for r in e.Decomposes or ()]
            assert len(rels) == 1 and rels[0].RelatingObject.GlobalId == lv, (eid, "집합")
        else:
            rels = list(e.ContainedInStructure or ())
            assert len(rels) == 1 and rels[0].RelatingStructure.GlobalId == lv, (eid, "담기")


def _sess(tmp_path, name, n=8):
    s = T.new_sess(tmp_path, name)
    T.bulk(s, n)
    return s


@pytest.fixture
def failing(monkeypatch):
    """IfcModel.project 를 k 번째 호출에서 지정한 예외로 한 번 실패시킨다."""
    state = {"n": 0, "at": None, "exc": None, "fired": 0}
    orig = IM.IfcModel.project

    def spy(self, eid, spec):
        state["n"] += 1
        if state["at"] is not None and state["n"] == state["at"]:
            state["fired"] += 1
            raise state["exc"]
        return orig(self, eid, spec)
    monkeypatch.setattr(IM.IfcModel, "project", spy)

    def arm(at, exc):
        state.update(n=0, at=at, exc=exc)
    state["arm"] = arm
    return state


@pytest.mark.parametrize("at", [1, 7, 23])
def test_5_첫_flush_중간에_DobimError_가_나도_모아_둔_담기가_쓰이고_다음_flush_가_이어_한다(tmp_path, failing, at):
    s = _sess(tmp_path, "f.dobim")
    try:
        failing["arm"](at, DobimError("USAGE", "주입한 실패"))
        with pytest.raises(DobimError):
            s.eng.flush_ifc()
        assert failing["fired"] == 1
        contain_ok(s.eng)
        assert s.eng.tainted is None
        failing["arm"](None, None)
        s.eng.flush_ifc()
        T.complete(s.eng, "이어 한 flush")
        contain_ok(s.eng)
        same_exact(s, f"DobimError {at}번째")
    finally:
        s.close()


@pytest.mark.parametrize("at", [3, 19])
def test_5_첫_flush_중간에_다른_예외가_나면_오염으로_표시하고_로그에서_다시_만든다(tmp_path, failing, at):
    s = _sess(tmp_path, "g.dobim")
    try:
        failing["arm"](at, RuntimeError("주입한 내부 오류"))
        with pytest.raises(RuntimeError):
            s.eng.flush_ifc()
        assert s.eng.tainted is None, "다시 만들었어야 한다"
        failing["arm"](None, None)
        s.eng.flush_ifc()
        T.complete(s.eng, "복구 뒤 flush")
        contain_ok(s.eng)
        same_exact(s, f"내부 오류 {at}번째")
    finally:
        s.close()


def test_5_모아_둔_목록을_쓰다_실패해도_오염으로_표시하고_다음_flush_가_복구한다(tmp_path, monkeypatch):
    s = _sess(tmp_path, "h.dobim")
    try:
        orig = IM._RelBulk.write
        hit = {"n": 0}

        def bad(self):
            hit["n"] += 1
            if hit["n"] == 1:
                raise RuntimeError("주입한 쓰기 실패")
            return orig(self)
        monkeypatch.setattr(IM._RelBulk, "write", bad)
        with pytest.raises(RuntimeError):
            s.eng.flush_ifc()
        assert hit["n"] >= 1
        assert s.eng.tainted is None
        s.eng.flush_ifc()
        T.complete(s.eng, "쓰기 실패 뒤")
        contain_ok(s.eng)
        same_exact(s, "쓰기 실패")
    finally:
        s.close()


def test_5_명세_질의가_중간에_실패해도_이미_투영한_요소의_담기가_쓰인다(tmp_path):
    s = _sess(tmp_path, "q.dobim")
    try:
        n = {"k": 0}
        orig = s.eng.g.q

        def q(query, *a, **kw):
            if query is Q.ifc_spec:
                n["k"] += 1
                if n["k"] == 15:
                    raise DobimError("USAGE", "주입한 질의 실패")
            return orig(query, *a, **kw)
        s.eng.g.q = q
        with pytest.raises(DobimError):
            s.eng.flush_ifc()
        contain_ok(s.eng)
        assert len(s.eng.ifc.container_of) >= 10
        s.eng.g.q = orig
        s.eng.flush_ifc()
        T.complete(s.eng, "질의 실패 뒤")
        same_exact(s, "질의 실패")
    finally:
        s.close()


def test_5_배치를_놓다_실패해도_담긴_요소가_장부와_IFC_에서_같다(tmp_path, monkeypatch):
    """`_contain` 뒤 `_place` 가 실패하는 경우(요소는 담겼고 배치가 없다): main 과 같은 상태에서 다시 투영해 새로 연 엔진과 같아진다."""
    s = _sess(tmp_path, "p.dobim")
    try:
        orig = IM.IfcModel._place
        n = {"k": 0}

        def place(self, *a, **kw):
            n["k"] += 1
            if n["k"] == 9:
                raise DobimError("USAGE", "주입한 배치 실패")
            return orig(self, *a, **kw)
        monkeypatch.setattr(IM.IfcModel, "_place", place)
        with pytest.raises(DobimError):
            s.eng.flush_ifc()
        contain_ok(s.eng)
        monkeypatch.setattr(IM.IfcModel, "_place", orig)
        s.eng.flush_ifc()
        T.complete(s.eng, "배치 실패 뒤")
        contain_ok(s.eng)
        same_exact(s, "배치 실패")
    finally:
        s.close()


# ---------------------------------------------------------------- 5-2. flush 동안 gc 를 멈추고 되돌린다
def test_5_flush_동안_gc_가_멈추고_끝나면_원래_상태로_돌아온다(tmp_path, monkeypatch):
    """5만 요소 모델에서 gc 전체 수집 한 번이 0.5~4초라 편집 flush 에 정지가 얹혔다(bench). flush 안에서는 멈추고, 부르기 전 상태(켜짐·꺼짐)를 되돌린다(예외 포함)."""
    import gc
    s = _sess(tmp_path, "gc.dobim", 4)
    try:
        seen = []
        orig = IM.IfcModel.project

        def spy(self, eid, spec):
            seen.append(gc.isenabled())
            return orig(self, eid, spec)
        monkeypatch.setattr(IM.IfcModel, "project", spy)
        assert gc.isenabled()
        s.eng.flush_ifc()
        assert seen and not any(seen), "투영하는 동안 gc 가 켜져 있었다"
        assert gc.isenabled(), "flush 뒤 gc 가 되돌아오지 않았다"
        gc.disable()   # 부르기 전에 꺼 둔 쪽(호출자의 선택)은 그대로 꺼져 있어야 한다
        try:
            s.eng.flush_ifc()
            assert not gc.isenabled()
        finally:
            gc.enable()

        def boom(self, eid, spec):
            raise DobimError("USAGE", "주입한 실패")
        s2 = _sess(tmp_path, "gc2.dobim", 3)
        try:
            monkeypatch.setattr(IM.IfcModel, "project", boom)
            with pytest.raises(DobimError):
                s2.eng.flush_ifc()
            assert gc.isenabled(), "실패한 flush 뒤 gc 가 되돌아오지 않았다"
        finally:
            s2.close()
    finally:
        s.close()


# ---------------------------------------------------------------- 6. 라이브 = 새로 열기, 검증
@pytest.mark.parametrize("mode", MODES)
def test_6_첫_flush_뒤와_무작위_편집_뒤의_라이브_IFC_가_새로_연_엔진과_반올림_없이_같다(tmp_path, exported, mode):
    s = authored(tmp_path) if mode == "new" else imported_session(tmp_path, exported)
    try:
        T.bulk(s, 12)
        same_exact(s, "처음", express=True)
        rng = random.Random(4242)
        ops = T.gen_ops(rng, 30, {})
        for i in range(0, len(ops), 3):
            for name, args in ops[i:i + 3]:
                s.run(name, args)
            s.eng.flush_ifc()
            contain_ok(s.eng)
        same_exact(s, "무작위 편집 뒤")
    finally:
        s.close()


def test_6_내보낸_IFC4_IFC2X3_의_검증_오류가_없고_왕복_해시가_같다(tmp_path):
    s = authored(tmp_path)
    try:
        T.bulk(s, 10)
        s.eng.flush_ifc()
        for schema, fn in (("IFC4", "m4.ifc"), ("IFC2X3", "m2.ifc")):
            a = {"path": fn} if schema == "IFC4" else {"path": fn, "schema": schema}
            r = s.run("ifc.export", a)
            if not r["ok"]:
                r = s.run("ifc.export", a, confirm=r["error"]["details"]["confirm_token"])
            assert r["ok"], r
            f = ifcopenshell.open(str(tmp_path / fn))
            lg = IV.json_logger()
            IV.validate(f, lg, express_rules=True)
            errs = [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"]
                    and "IfcSurfaceStyle" not in x["message"]]
            assert errs == [], (schema, errs)
        assert problems(s.eng) == []
        want, path = s.eng.ifc_hash(), s.path
        s.close()
        s = kit.Session(path, create=False)
        assert s.eng.ifc_hash() == want
    finally:
        s.close()
