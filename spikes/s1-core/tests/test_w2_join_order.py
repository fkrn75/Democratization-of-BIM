# SPDX-License-Identifier: MPL-2.0
"""W2 아흔세 번째 PR(벽 접합 148.9 ④ 접합 순서 + 149.9 ⑥ 점검의 일괄 풀기, baseline.md 152절).

L 조인에서 어느 벽이 모서리를 닫는지(몸체가 상대 벽 반 두께만큼 더 나가 바깥 노치를 채우는 벽)는 지금까지 id 가 작은 벽으로 고정이었다.
이번 조각은 쌍마다 이것을 바꿀 수 있게 한다: `join.set` 의 선택 인자 `through`(큰 id 벽을 주면 그 벽이 닫는다, 작은 id 벽을 주면 기본으로 돌아간다).
저장은 관계 `join_through`(src = 닫는 큰 id 벽, dst = 작은 id 벽: 기본과 다른 쌍에만 있다). 또 `model.check` 의 `wall_join_off` 목록을 `join.clear` 의
`pairs` 인자로 한 번에 푼다(원자적).
1. 접합 순서: 평면 절단선·3D(IFC) 몸체·수량(줄 기초)·개구 범위가 함께 바뀌고, 정하지 않은 쌍은 이전과 같고, T·교차·나란한 쌍은 거절한다
2. 따라가기: 풀기·T 로 바꾸기·금지(no_join)·지우기·복사·분할·대칭·그룹·실행 취소가 순서를 맞춘다(전체 재생·새로 열기와 같다)
3. IFC: 정한 L 모서리만 RelatingPriorities·RelatedPriorities 로 나가고(정하지 않은 쌍은 이전과 같다), DoBIM_Intent 로 왕복한다
4. 일괄 풀기: join.clear pairs
합성 데이터만 쓴다."""
import sys
from math import sqrt

import pytest

import kit
from dobim_core import commands as C
from dobim_core import commands_family as CF
from dobim_core import drawing as D
from dobim_core import fixture as F
from dobim_core import queries as Q
from dobim_core.engine import Ctx, Engine

import ifcopenshell  # noqa: E402
import ifcopenshell.geom  # noqa: E402
import ifcopenshell.util.element  # noqa: E402
import ifcopenshell.validate  # noqa: E402
from conftest import ROOT  # noqa: E402

sys.path.insert(0, str(ROOT.parent / "s2-roundtrip"))
sys.path.insert(0, str(ROOT.parent / "s3-drawings"))
import s3lib  # noqa: E402
import scenarios as S  # noqa: E402

W1, W2, W3 = F.W1, F.W2, F.W3            # 기준 프로젝트: W1 (0,0)->(6000,0), W2 (6000,0)->(6000,4000), W3 (6000,4000)->(0,4000). W1-W2 만 조인
W5, W6, W7 = (kit.mkid("1", n) for n in (5, 6, 7))
V = F.V1
FD1, FD2 = kit.mkid("b", 51), kit.mkid("b", 52)
GA, GB = ("9" + "0" * 19 + x for x in ("a1", "b1"))


def ok(r):
    assert r["ok"], r
    return r["result"]


def err(r):
    assert not r["ok"], r
    return r["error"]


def g_of(s):
    s.eng.sync()
    s.eng._touch_pending()
    return s.eng.g


def wall(s, wid, axis, **kw):
    return ok(s.run("wall.create", {"id": wid, "level": F.LV1, "axis": axis, "thickness": 200, "height": 3000}, **kw))


def ext(s):
    g = g_of(s)
    return {w: g.q(Q.wall_extent, w) for w in (W1, W2, W3)}


def through(s, a, b, t, **kw):
    return s.run("join.set", {"a": a, "b": b, "through": t}, **kw)


def rels_of(s, w) -> dict:
    return ok(s.run("element.get", {"id": w}))["relations"]


def jt(s) -> list:
    return sorted(s.eng.st.jt)


def triple(s):
    h = s.eng.hashes()
    return (h["state"], h["derived"], h["ifc"])


def same_as_full(s):
    """모든 벽의 형상 범위가 캐시 없는 전체 계산과 같다."""
    g = g_of(s)
    full = s3lib.RefGraph(s3lib._Inputs(s.eng))
    for w in sorted(s.eng.st.by_kind["wall"]):
        assert g.q(Q.wall_extent, w) == full.q(Q.wall_extent, w), w


def file_errors(f) -> list:
    lg = ifcopenshell.validate.json_logger()
    ifcopenshell.validate.validate(f, lg, express_rules=True)
    return [x["message"][:160] for x in lg.statements if x["level"] in ("error", "critical") and "IfcGloballyUniqueId" not in x["message"]
            and "IfcSurfaceStyle" not in x["message"]]


def ifc_range(tmp_path, s, w):
    """내보낸 IFC 파일에서 벽 w 의 실제 형상 범위(벽 축선 방향, mm). 엔진 코드와 독립이다."""
    name = f"e-{w[-3:]}-{len(list(tmp_path.glob('e-*.ifc')))}.ifc"
    r = s.run("ifc.export", {"path": name})
    if not r["ok"]:
        r = s.run("ifc.export", {"path": name}, confirm=r["error"]["details"]["confirm_token"])
    assert r["ok"], r
    f = ifcopenshell.open(str(tmp_path / name))
    st = ifcopenshell.geom.settings()
    st.set("use-world-coords", True)
    v = ifcopenshell.geom.create_shape(st, f.by_guid(w)).geometry.verts
    x1, y1, x2, y2 = s.eng.st.el[w]["params"]["axis"]
    ln = sqrt((x2 - x1) ** 2 + (y2 - y1) ** 2)
    c, sn = (x2 - x1) / ln, (y2 - y1) / ln
    ts = [(v[i] * 1000.0 - x1) * c + (v[i + 1] * 1000.0 - y1) * sn for i in range(0, len(v), 3)]
    return min(ts), max(ts)


@pytest.fixture
def fs(base):
    ok(base.run("view.create", {"id": V, "name": "1F", "type": "plan", "level": F.LV1, "cut_height": 1200}))
    return base


# ---------------------------------------------------------------- 1. 접합 순서
def test_1_재현_큰_id_벽을_through_로_주면_그_벽이_모서리를_닫는다(base, tmp_path):
    """main 에서는 join.set 이 through 인자를 모른다(SCHEMA_INVALID). 지금: 기본은 W1(작은 id)이 상대 반 두께만큼 더 나가고, 정하면 W2 가 W1 쪽으로 더 나간다."""
    assert ext(base) == {W1: (0.0, 6100.0), W2: (0.0, 4000.0), W3: (0.0, 6000.0)}              # 기본: 작은 id 벽이 닫는다
    assert ok(through(base, W1, W2, W2)) == {"joined": [W1, W2], "through": W2}
    assert ext(base) == {W1: (0.0, 6000.0), W2: (-100.0, 4000.0), W3: (0.0, 6000.0)}           # 큰 id 벽 W2 가 시작 쪽으로 100 더 나가 닫는다
    lo1, hi1 = ifc_range(tmp_path, base, W1)
    lo2, hi2 = ifc_range(tmp_path, base, W2)
    assert abs(lo1) < 1e-3 and abs(hi1 - 6000.0) < 1e-3                                         # 내보낸 IFC 의 실제 몸체도 같다(독립 확인)
    assert abs(lo2 + 100.0) < 1e-3 and abs(hi2 - 4000.0) < 1e-3
    assert jt(base) == [(W2, W1)] and rels_of(base, W2)["join_through"] == [W1]
    fp = g_of(base).q(Q.ifc_spec, W2)["footprint"]
    assert (fp[0][0], fp[1][0]) == (-100.0, 4000.0)                                              # IFC 투영 명세 윤곽
    assert g_of(base).q(D.wall_range, W2) == (-100.0, 4000.0)                                    # 도면이 쓰는 벽 범위
    assert g_of(base).q(Q.wall_trim, W1)[:2] == (0.0, 6000.0) and g_of(base).q(Q.wall_trim, W2)[:2] == (0.0, 4000.0)   # 논리 길이(치수·일람표)는 축선 교점 그대로
    same_as_full(base)


def test_1_작은_id_벽을_주면_기본으로_돌아가고_정하지_않은_모델과_같다(base):
    h0 = triple(base)
    ok(through(base, W1, W2, W2))
    assert triple(base) != h0
    assert ok(through(base, W2, W1, W1)) == {"joined": [W1, W2], "through": W1}                  # a·b 순서와 상관없이 through 가 어느 벽인지만 본다
    assert jt(base) == [] and triple(base) == h0                                                  # 쓰고 되돌린 모델 = 쓰지 않은 모델(상태·파생·IFC 해시)
    assert "join_through" not in rels_of(base, W2)


def test_1_through_를_주지_않으면_응답과_정한_순서가_이전과_같다(base):
    assert ok(base.run("join.set", {"a": W2, "b": W3})) == {"joined": [W2, W3]}                 # 응답 키 그대로
    ok(through(base, W2, W3, W3))
    assert ok(base.run("join.set", {"a": W2, "b": W3})) == {"joined": [W2, W3]}                 # 다시 걸어도(through 없음) 정한 순서는 그대로
    assert jt(base) == [(W3, W2)]
    assert ok(base.run("join.set", {"a": W1, "b": W2})) == {"joined": [W1, W2]}


def test_1_through_는_a_또는_b_여야_한다(base):
    e = err(through(base, W1, W2, W3))
    assert e["code"] == "CONSTRAINT" and e["path"] == "/through"
    assert err(base.run("join.set", {"a": W1, "b": W2, "through": "x"}))["code"] == "SCHEMA_INVALID"
    assert jt(base) == []


def test_1_조인_전인_쌍에도_through_를_함께_줄_수_있다(base):
    assert ok(through(base, W2, W3, W3)) == {"joined": [W2, W3], "through": W3}                  # W2-W3 는 아직 조인 전: 조인과 순서를 함께 건다
    assert W3 in rels_of(base, W2)["joins"] and jt(base) == [(W3, W2)]
    e = ext(base)
    assert e[W2] == (0.0, 4000.0) and e[W3] == (-100.0, 6000.0)                                  # W3 이 닫는다: W2 끝은 교점에서 멈추고 W3 시작이 W2 반 두께만큼 더 나간다


def test_1_T_교차_나란한_쌍은_순서를_정할_수_없다(base):
    wall(base, W5, [4500, 0, 4500, 3000])
    ok(base.run("join.set", {"a": W1, "b": W5}))                                                  # 표식 없는 T(W5 시작이 W1 중간)
    e = err(through(base, W1, W5, W5))
    assert e["code"] == "CONSTRAINT" and e["path"] == "/through"
    ok(base.run("join.tee", {"stem": W5, "host": W1}))                                            # 표식 있는 T
    assert err(through(base, W1, W5, W5))["path"] == "/through"
    wall(base, W6, [2500, -3000, 2500, 3000])
    ok(base.run("join.set", {"a": W1, "b": W6}))                                                  # 교차
    assert err(through(base, W1, W6, W6))["path"] == "/through"
    wall(base, W7, [0, 500, 6000, 500])                                                           # 나란함(교점 없음)
    ok(base.run("join.set", {"a": W1, "b": W7}))
    assert err(through(base, W1, W7, W7))["path"] == "/through"
    assert ok(through(base, W1, W5, W1)) == {"joined": [W1, W5], "through": W1}                  # 기본 쪽(작은 id)을 주는 것은 어느 쌍에서나 된다(순서를 지운다)
    assert jt(base) == []


def test_1_T_로_바뀐_쌍의_순서는_잠들고_L_로_돌아오면_다시_작동한다(base):
    ok(through(base, W1, W2, W2))
    assert ext(base)[W2] == (-100.0, 4000.0)
    ok(base.run("wall.move", {"id": W2, "dx": -1500, "dy": 0}))                                   # W2 (4500,0)->(4500,4000): W1 중간에 닿는 T
    assert g_of(base).q(Q.wall_extent, W2) == g_of(base).q(Q.wall_trim, W2)[:2]                   # 모서리 연장 없음(T): 순서가 형상에 영향을 주지 않는다
    assert jt(base) == [(W2, W1)]                                                                 # 관계는 그대로(편집을 막지 않는다)
    ok(base.run("wall.move", {"id": W2, "dx": 1500, "dy": 0}))
    assert ext(base)[W2] == (-100.0, 4000.0)                                                      # L 로 돌아오면 다시 작동


def test_1_join_tee_는_접합_순서를_뗀다(base):
    ok(through(base, W1, W2, W2))
    assert jt(base) == [(W2, W1)]
    ok(base.run("join.tee", {"stem": W2, "host": W1}))                                            # W2 를 W1 의 줄기로 바꾸면 T 라 순서가 없다
    assert jt(base) == [] and ok(base.run("element.get", {"id": W2}))["params"]["tee"] == ["start"]
    ok(base.run("history.undo"))
    assert jt(base) == [(W2, W1)] and "tee" not in ok(base.run("element.get", {"id": W2}))["params"]


def test_1_조인을_풀면_순서도_풀린다_실행_취소는_함께_돌아온다(base):
    ok(through(base, W1, W2, W2))
    h = triple(base)
    ok(base.run("join.clear", {"a": W1, "b": W2}))
    assert jt(base) == [] and ext(base)[W1] == (0.0, 6000.0) and ext(base)[W2] == (0.0, 4000.0)   # 조인이 없는 벽 그대로
    ok(base.run("history.undo"))                                                                  # 한 번에 조인·순서가 돌아온다
    assert jt(base) == [(W2, W1)] and triple(base) == h
    ok(base.run("history.redo"))
    assert jt(base) == []


def test_1_금지_no_join_로_조인이_풀리면_순서도_풀린다(base):
    ok(through(base, W1, W2, W2))
    assert ok(base.run("wall.set", {"id": W2, "no_join": ["start"]}))["unjoined"] == [W1]
    assert jt(base) == []
    ok(base.run("history.undo"))
    assert jt(base) == [(W2, W1)]


def test_1_벽을_지우면_순서도_지워지고_실행_취소로_돌아온다(base):
    ok(through(base, W1, W2, W2))
    h = triple(base)
    ok(base.run("element.delete", {"id": W2}))
    assert jt(base) == []
    ok(base.run("history.undo"))
    assert jt(base) == [(W2, W1)] and triple(base) == h
    ok(base.run("element.delete", {"id": W1}))                                                    # 작은 id 쪽을 지워도 같다
    assert jt(base) == []
    ok(base.run("history.undo"))
    assert jt(base) == [(W2, W1)]


def test_1_평면_절단선과_채움이_바뀌고_증분이_전체와_같다(fs):
    g = g_of(fs)
    lines0, fills0 = g.q(D.view_lines, V), g.q(D.view_fills, V)
    ok(through(fs, W1, W2, W2))
    g = g_of(fs)
    lines1, fills1 = g.q(D.view_lines, V), g.q(D.view_fills, V)
    assert (lines1, fills1) != (lines0, fills0)                                                   # 절단선이 바뀐다
    full = s3lib.RefGraph(s3lib._Inputs(fs.eng))
    assert (lines1, fills1) == (full.q(D.view_lines, V), full.q(D.view_fills, V))                # 증분 == 전체
    ok(through(fs, W1, W2, W1))
    g = g_of(fs)
    assert (g.q(D.view_lines, V), g.q(D.view_fills, V)) == (lines0, fills0)                       # 되돌리면 처음 도면과 같다


def test_1_수량_줄_기초의_부피가_따라가고_벽_일람표의_논리_값은_그대로다(fs):
    ok(fs.run("foundation.strip.create", {"id": FD1, "host": W1, "width": 900, "thickness": 400}))
    ok(fs.run("foundation.strip.create", {"id": FD2, "host": W2, "width": 900, "thickness": 400}))

    def vols():
        return {x["id"]: x["volume_m3"] for x in ok(fs.run("foundation.list", {}))["items"]}

    def walls():
        return ok(fs.run("schedule.table", {"category": "walls", "fields": ["id", "length", "area", "volume"], "units": "m"}))
    v0, t0 = vols(), walls()
    ok(through(fs, W1, W2, W2))
    v1, t1 = vols(), walls()
    d = 0.45 * 0.9 * 0.4                                                                          # 모서리 채움 폭(기초 폭의 반) x 기초 폭 x 두께
    assert v1[FD1] == pytest.approx(v0[FD1] - d) and v1[FD2] == pytest.approx(v0[FD2] + d)        # 닫는 벽이 바뀌면 줄 기초의 모서리 채움도 옮겨 간다
    assert t1 == t0                                                                               # 벽 일람표(길이·면적·부피)는 축선 교점 기준 논리 값이라 그대로다
    ok(fs.run("history.undo"))
    assert vols() == v0


def test_1_개구_범위_host_range_가_같은_규칙을_따른다(base):
    """창·문 개구가 놓일 수 있는 벽 범위(commands_family.host_range)도 wall_extent 와 같은 벽이 모서리를 닫는다."""
    def rng(w):
        return CF.host_range(Ctx(base.eng, 0, "t", True), w)
    assert rng(W1) == (0.0, 6100.0) and rng(W2) == (0.0, 4000.0)
    ok(through(base, W1, W2, W2))
    assert rng(W1) == (0.0, 6000.0) and rng(W2) == (-100.0, 4000.0)
    g = g_of(base)
    for w in (W1, W2):
        a, b = g.q(Q.wall_extent, w)
        length = sqrt(sum((x - y) ** 2 for x, y in ((base.eng.st.el[w]["params"]["axis"][2], base.eng.st.el[w]["params"]["axis"][0]),
                                                      (base.eng.st.el[w]["params"]["axis"][3], base.eng.st.el[w]["params"]["axis"][1]))))
        assert rng(w) == (min(0.0, a), max(length, b))                                           # 범위는 축선 [0, 길이]와 형상 범위의 합집합이다


def test_1_곡선_벽이_낀_모서리도_순서를_따른다(base):
    """곡선 벽(W2 ARC-04)과 직선 벽의 L: 닫는 벽을 바꾸면 연장이 옮겨 간다."""
    AR = kit.mkid("1", 12)
    ok(base.run("wall.arc", {"id": AR, "level": F.LV1, "points": [[0, 8000], [1500, 9500], [3000, 8000]], "thickness": 200, "height": 3000}))
    wall(base, W5, [3000, 8000, 6000, 8000])
    ok(base.run("join.auto", {"level": F.LV1}))
    lo, hi = sorted((AR, W5))
    assert hi in rels_of(base, lo)["joins"]
    e0 = [g_of(base).q(Q.wall_extent, w) for w in (lo, hi)]
    ok(through(base, lo, hi, hi))
    e1 = [g_of(base).q(Q.wall_extent, w) for w in (lo, hi)]
    assert e1 != e0
    same_as_full(base)
    ok(through(base, lo, hi, lo))
    assert [g_of(base).q(Q.wall_extent, w) for w in (lo, hi)] == e0


# ---------------------------------------------------------------- 2. 따라가기
def test_2_복사는_둘_다_복사한_쌍의_순서를_옮긴다(base):
    ok(through(base, W1, W2, W2))
    r = ok(base.run("element.copy", {"ids": [W1, W2], "dx": 0, "dy": -5000}))
    n1, n2 = r["ids"][:2]
    assert C.closes_corner(base.eng.st, n2, n1) and not C.closes_corner(base.eng.st, n1, n2)    # 복사본에서도 W2 의 복사본이 닫는다
    assert g_of(base).q(Q.wall_extent, n2)[0] == -100.0
    same_as_full(base)
    ok(base.run("history.undo"))
    assert jt(base) == [(W2, W1)]


def test_2_간격띄우기_복사도_순서를_옮긴다(base):
    ok(through(base, W1, W2, W2))
    r = ok(base.run("wall.offset", {"ids": [W1, W2], "distance": 1000, "keep": True}))
    n1, n2 = r["ids"][:2]
    assert C.closes_corner(base.eng.st, n2, n1) and not C.closes_corner(base.eng.st, n1, n2)
    same_as_full(base)


def test_2_한쪽만_복사하거나_정하지_않은_쌍은_순서가_늘지_않는다(base):
    ok(through(base, W1, W2, W2))
    ok(base.run("element.copy", {"ids": [W2], "dx": 0, "dy": 9000}))
    assert jt(base) == [(W2, W1)]
    ok(base.run("join.set", {"a": W2, "b": W3}))
    ok(base.run("element.copy", {"ids": [W2, W3], "dx": 0, "dy": 9000}))                          # W2-W3 은 정하지 않은 쌍
    assert jt(base) == [(W2, W1)]


def _split_walls(s):
    return sorted(w for w in s.eng.st.by_kind["wall"] if w not in (W1, W2, W3))


def test_2_분할로_모서리를_닫던_벽의_조인이_끝_쪽_조각으로_넘어가면_순서가_따라간다(base):
    """A 의 끝과 B 의 끝이 만나는 L 에서 B(큰 id)가 닫도록 정한 뒤 B 를 분할한다: 조인 지점이 있는 끝 쪽 조각이 닫는다."""
    wall(base, W5, [0, 9000, 3000, 9000])
    wall(base, W6, [3000, 12000, 3000, 9000])
    ok(through(base, W5, W6, W6))
    e0 = g_of(base).q(Q.wall_extent, W5)
    assert e0 == (0.0, 3000.0) and g_of(base).q(Q.wall_extent, W6) == (0.0, 3100.0)             # W6 의 끝(조인 쪽)이 W5 반 두께만큼 더 나간다
    ok(base.run("wall.split", {"id": W6, "at": 1000}))
    (n,) = [w for w in _split_walls(base) if w not in (W5, W6)]
    assert C.closes_corner(base.eng.st, n, W5)                                                     # 끝 쪽 조각 n 이 W5 와의 모서리를 닫는다
    assert g_of(base).q(Q.wall_extent, W5) == e0 and g_of(base).q(Q.wall_extent, n) == (0.0, 2100.0)
    same_as_full(base)


def test_2_분할에서_상대_벽이_닫던_쌍은_그대로_상대_벽이_닫는다(base):
    ok(through(base, W1, W2, W2))                                                                 # W2 가 닫는다
    e2 = g_of(base).q(Q.wall_extent, W2)
    ok(base.run("wall.split", {"id": W1, "at": 3000}))                                            # 조인 지점(W1 끝)이 있는 끝 쪽 조각 n 이 W2 와 조인한다
    (n,) = _split_walls(base)
    assert C.closes_corner(base.eng.st, W2, n) and g_of(base).q(Q.wall_extent, W2) == e2
    same_as_full(base)


def test_2_조인_지점이_시작_쪽_조각에_남으면_순서도_그대로다(base):
    ok(through(base, W1, W2, W2))
    ok(base.run("wall.split", {"id": W2, "at": 2000}))                                            # W2 시작(W1 과의 조인)은 W2 에 남는다
    assert jt(base) == [(W2, W1)] and ext(base)[W2][0] == -100.0
    same_as_full(base)


def test_2_대칭_복사는_순서를_옮긴다(base):
    ok(through(base, W1, W2, W2))
    r = ok(base.run("element.mirror", {"ids": [W1, W2], "axis": [3000, -1000, 3000, 5000], "keep": True}))
    n1, n2 = r["ids"][:2]
    assert C.closes_corner(base.eng.st, n2, n1) and not C.closes_corner(base.eng.st, n1, n2)
    same_as_full(base)


def test_2_모델_그룹_배치와_동기화가_순서를_따른다(base):
    ok(through(base, W1, W2, W2))
    ok(base.run("mgroup.create", {"id": GA, "ids": [W1, W2], "name": "세대 A", "origin": [0, 0]}))
    ok(base.run("mgroup.place", {"id": GA, "at": [0, 10000], "new_id": GB}))
    p = base.eng.st.el[GB]["params"]
    m = dict(zip(p["keys"], p["members"]))
    assert C.closes_corner(base.eng.st, m[1], m[0]) and not C.closes_corner(base.eng.st, m[0], m[1])   # 원본이 W2(번호 1)가 닫으니 배치도 같다
    same_as_full(base)
    ok(through(base, W1, W2, W1))                                                                  # 원본을 기본으로 돌리고 동기화하면 배치도 기본으로 돌아간다
    ok(base.run("mgroup.sync", {"id": GA}))
    assert (m[1], m[0]) not in base.eng.st.jt and (m[0], m[1]) not in base.eng.st.jt              # 관계가 없다(복사본의 기본 규칙은 새 id 의 크기 순서를 따른다)
    same_as_full(base)


def test_2_전체_재생_새로_열기_실행_취소가_증분과_같다(base, tmp_path):
    ok(through(base, W2, W3, W3))
    ok(through(base, W1, W2, W2))
    ok(base.run("history.undo"))
    ok(base.run("history.redo"))
    r = kit.full_check(base, tmp_path, validate=True)
    assert r["ok"], r["diffs"]
    h = base.eng.hashes()
    base.eng.close()
    eng = Engine(tmp_path / "t.dobim", "t", create=False)
    try:
        h2 = eng.hashes()
        assert (h2["state"], h2["derived"], h2["ifc"]) == (h["state"], h["derived"], h["ifc"])
        assert sorted(eng.st.jt) == [(W2, W1), (W3, W2)] and eng.intent_consistency() == []
    finally:
        eng.close()


# ---------------------------------------------------------------- 3. IFC
def conn(path) -> list:
    f = ifcopenshell.open(str(path))
    return sorted((r.RelatingElement.GlobalId, r.RelatedElement.GlobalId, r.RelatingConnectionType, r.RelatedConnectionType,
                   tuple(r.RelatingPriorities or ()), tuple(r.RelatedPriorities or ())) for r in f.by_type("IfcRelConnectsPathElements"))


def build(tmp_path, name="w"):
    b = S.Bench(tmp_path / name)
    S.build_authored(b)
    return b


def test_3_정하지_않은_모델의_IFC_는_우선순위가_비어_있고_정한_L_모서리만_우선순위가_붙는다(tmp_path):
    b = build(tmp_path)
    try:
        assert conn(b.export("t.ifc")) == [(W1, W2, "ATEND", "ATSTART", (), ())]                  # 이전과 같다
        ok(through(b, W1, W2, W2))
        assert conn(b.export("t2.ifc")) == [(W1, W2, "ATEND", "ATSTART", (0,), (100,))]           # 큰 id(Related) 벽이 닫는다: 높은 우선순위
        ok(b.run("wall.layers", {"id": W2, "layers": [{"material": "A", "thickness": 100}, {"material": "B", "thickness": 100}]}))
        assert conn(b.export("t3.ifc")) == [(W1, W2, "ATEND", "ATSTART", (0,), (100, 100))]       # 층마다 값 하나
        ok(through(b, W1, W2, W1))
        assert conn(b.export("t4.ifc")) == [(W1, W2, "ATEND", "ATSTART", (), ())]                 # 기본으로 돌아가면 빈 목록
    finally:
        b.close()


def test_3_T_로_바뀌면_우선순위를_내지_않는다(tmp_path):
    b = build(tmp_path)
    try:
        ok(through(b, W1, W2, W2))
        ok(b.run("wall.move", {"id": W2, "dx": -1500, "dy": 0}))                                   # T: 순서가 형상에 영향이 없다
        assert conn(b.export("t.ifc")) == [(W1, W2, "ATPATH", "ATSTART", (), ())]
    finally:
        b.close()


def test_3_DoBIM_Intent_는_정한_벽에만_thru_를_싣고_IFC4_IFC2X3_검증_오류_0(tmp_path):
    b = build(tmp_path)
    try:
        ok(through(b, W1, W2, W2))
        f = ifcopenshell.open(str(b.export("t.ifc")))
        t2 = ifcopenshell.util.element.get_psets(f.by_guid(W2))["DoBIM_Intent"]["Intent"]
        t1 = ifcopenshell.util.element.get_psets(f.by_guid(W1))["DoBIM_Intent"]["Intent"]
        assert f'"thru":["{W1}"]' in t2.replace(" ", "") and "thru" not in t1
        assert file_errors(f) == []
        r3 = b.destructive("ifc.export", {"path": "t3.ifc", "schema": "IFC2X3"})
        assert r3["ok"], r3
        f3 = ifcopenshell.open(str(b.ws / "t3.ifc"))
        assert f3.schema == "IFC2X3" and file_errors(f3) == []
        assert [(tuple(r.RelatingPriorities), tuple(r.RelatedPriorities)) for r in f3.by_type("IfcRelConnectsPathElements")] == [((0,), (100,))]
        assert ok(b.run("model.validate", {}))["errors"] == 0
    finally:
        b.close()


def test_3_왕복은_순서와_해시와_재내보내기_바이트가_같다(tmp_path):
    b = build(tmp_path)
    try:
        ok(through(b, W2, W3, W3))
        ok(through(b, W1, W2, W2))
        h = b.hashes()
        out = b.export("t.ifc")
        r = b.import_ifc("t.ifc", "imp.dobim")
        assert r["ok"] and not r["result"]["warnings"], r
        assert S.trip(b.hashes("imp.dobim")) == S.trip(h)
        assert b.export("t2.ifc", "imp.dobim").read_bytes() == out.read_bytes()
        assert conn(b.ws / "t2.ifc") == conn(out) and len(conn(out)) == 2
        assert b.origins("imp.dobim").get("foreign", 0) == 0 and b.origins("imp.dobim").get("detached", 0) == 0
        assert ok(b.run("element.get", {"id": W3}, project="imp.dobim"))["relations"]["join_through"] == [W2]
        assert ok(b.run("model.validate", {}, project="imp.dobim"))["errors"] == 0
        # 가져온 프로젝트에서 순서를 바꾸고 풀면 IFC 가 따라간다(투영 소유 관계가 외래 부속으로 잡히지 않는다)
        ok(b.run("join.set", {"a": W2, "b": W3, "through": W2}, project="imp.dobim"))
        assert [c[4:] for c in conn(b.export("t3.ifc", "imp.dobim")) if c[:2] == (W2, W3)] == [((), ())]
        ok(b.run("join.clear", {"a": W1, "b": W2}, project="imp.dobim"))
        assert [c[:2] for c in conn(b.export("t4.ifc", "imp.dobim"))] == [(W2, W3)]
        ok(b.run("history.undo", {}, project="imp.dobim"))
        ok(b.run("history.undo", {}, project="imp.dobim"))
        assert S.trip(b.hashes("imp.dobim")) == S.trip(h)
    finally:
        b.close()


def test_3_순서를_쓰지_않은_파일은_그대로_가져오고_잘못된_접합_순서는_외래로_둔다(tmp_path):
    b = build(tmp_path)
    try:
        assert "thru" not in b.export("t.ifc").read_text(encoding="utf-8", errors="ignore")      # 순서를 쓰지 않은 파일: 의도에 thru 가 없다
        r = b.import_ifc("t.ifc", "imp.dobim")
        assert r["ok"] and not r["result"]["warnings"], r
        ok(through(b, W1, W2, W2))
        text = b.export("t2.ifc").read_text(encoding="utf-8", errors="ignore")
        good = '"thru":["' + W1 + '"]'
        assert good.replace('"', '\\"') in text or good in text
        for pat in ('\\"thru\\":[\\"' + W1 + '\\"]', '"thru":["' + W1 + '"]'):
            if pat in text:
                bad = text.replace(pat, pat.replace(W1, W3))                                      # 조인 상대가 아닌 벽을 가리킨다
                break
        (b.ws / "bad.ifc").write_text(bad, encoding="utf-8")
        r2 = b.import_ifc("bad.ifc", "bad.dobim")
        assert r2["ok"] and any("접합 순서" in w for w in r2["result"]["warnings"]), r2
    finally:
        b.close()


# ---------------------------------------------------------------- 4. 점검의 일괄 풀기
def stale_pairs(s, n=3):
    """금지(no_join)를 건 뒤 벽을 옮겨 금지한 끝에 걸린 조인 n 쌍(model.check 의 wall_join_off): A_i 의 시작 금지 -> A_i 를 조인 지점으로 옮긴다."""
    out = []
    for i in range(n):
        a, b = kit.mkid("1", 20 + 2 * i), kit.mkid("1", 21 + 2 * i)
        y = 10000 + 5000 * i
        wall(s, a, [0, y, 3000, y])
        wall(s, b, [3000, y, 3000, y + 3000])
        ok(s.run("join.set", {"a": a, "b": b}))
        ok(s.run("wall.set", {"id": a, "no_join": ["start"]}))                                     # 지금 조인 지점은 a 의 끝이라 풀리지 않는다
        ok(s.run("wall.set", {"id": a, "axis": [3000, y, 6000, y]}))                               # 조인 지점이 금지한 시작으로 옮겨 간다
        out.append(sorted([a, b]))
    return out


def check_pairs(s) -> list:
    r = ok(s.run("model.check", {"checks": ["wall_join_off"]}))
    return [it["ids"] for it in r["items"] if it["check"] == "wall_join_off"]


def test_4_재현_점검_목록을_pairs_로_한_번에_풀고_한_번에_되돌린다(base, tmp_path):
    """main: join.clear 가 pairs 를 모른다(SCHEMA_INVALID)라 쌍마다 따로 불러야 했고 실행 취소도 쌍마다였다."""
    made = stale_pairs(base)
    pairs = check_pairs(base)
    assert sorted(pairs) == sorted(made) and len(pairs) == 3
    h = triple(base)
    assert ok(base.run("join.clear", {"pairs": pairs})) == {"cleared": pairs, "count": 3}
    assert check_pairs(base) == [] and all(rels_of(base, p[0]).get("joins") is None for p in pairs)
    ok(base.run("history.undo"))                                                                     # 한 번에 모두 돌아온다
    assert check_pairs(base) == pairs and triple(base) == h
    ok(base.run("history.redo"))
    assert check_pairs(base) == []
    r = kit.full_check(base, tmp_path, validate=True)
    assert r["ok"], r["diffs"]


def test_4_pairs_는_원자적이다_한_쌍이라도_잘못이면_아무것도_풀지_않는다(base):
    h = triple(base)
    e = err(base.run("join.clear", {"pairs": [[W1, W2], [W1, "9" * 22]]}))                           # 둘째 쌍의 벽이 없다
    assert e["path"] == "/pairs/1" and "pairs[1]" in e["message"]
    assert triple(base) == h and W2 in rels_of(base, W1)["joins"]
    e = err(base.run("join.clear", {"pairs": [[W1, W2], [W2, W2]]}))                                 # 같은 벽끼리
    assert e["code"] == "CONSTRAINT" and e["path"] == "/pairs/1"
    assert triple(base) == h


def test_4_pairs_의_모양이_틀리거나_a_b_와_함께_주면_거절한다(base):
    assert err(base.run("join.clear", {"a": W1, "b": W2, "pairs": [[W1, W2]]}))["code"] == "SCHEMA_INVALID"
    assert err(base.run("join.clear", {}))["code"] == "SCHEMA_INVALID"
    assert err(base.run("join.clear", {"a": W1}))["code"] == "SCHEMA_INVALID"
    assert err(base.run("join.clear", {"pairs": []}))["code"] == "SCHEMA_INVALID"
    assert err(base.run("join.clear", {"pairs": [[W1]]}))["code"] == "SCHEMA_INVALID"
    assert err(base.run("join.clear", {"pairs": [[W1, W2, W3]]}))["code"] == "SCHEMA_INVALID"
    assert err(base.run("join.clear", {"pairs": [[W1, W2]] * (C.MAX_CLEAR_PAIRS + 1)}))["code"] == "SCHEMA_INVALID"
    assert W2 in rels_of(base, W1)["joins"]


def test_4_pairs_는_순서가_뒤바뀐_쌍_중복_쌍_조인_없는_쌍을_받는다(base):
    ok(through(base, W2, W3, W3))
    r = ok(base.run("join.clear", {"pairs": [[W2, W1], [W1, W2], [W3, W2], [W1, W3]]}))            # 둘째는 중복, 넷째는 조인 없는 쌍
    assert r == {"cleared": [[W1, W2], [W2, W3], [W1, W3]], "count": 3}
    assert jt(base) == [] and "joins" not in rels_of(base, W1) and "joins" not in rels_of(base, W2)


def test_4_pairs_는_T_표식과_접합_순서도_함께_푼다(base):
    wall(base, W5, [4500, 0, 4500, 3000])
    ok(base.run("join.tee", {"stem": W5, "host": W1}))
    ok(through(base, W1, W2, W2))
    ok(base.run("join.clear", {"pairs": [[W1, W5], [W1, W2]]}))
    assert "tee" not in ok(base.run("element.get", {"id": W5}))["params"] and jt(base) == []


def test_4_단일_형태의_응답과_동작은_이전과_같다(base):
    assert ok(base.run("join.clear", {"a": W2, "b": W1})) == {"cleared": [W1, W2]}
    assert ok(base.run("join.clear", {"a": W1, "b": W2})) == {"cleared": [W1, W2]}                   # 이미 풀린 쌍도 같은 응답
    assert err(base.run("join.clear", {"a": W1, "b": W1}))["code"] == "CONSTRAINT"
