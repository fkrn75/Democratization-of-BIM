# SPDX-License-Identifier: MPL-2.0
"""W2 예순두 번째 PR 기능 2(baseline.md 121절): 뷰가 요소에서 자동으로 만드는 치수·문자(계단·승강기 dims)가 위상·디자인 옵션으로 숨은 요소를 참조하면 그리지 않는다.
위상·옵션이 없으면 지금과 같다(120.4 가 남긴 것). 합성 데이터만 쓴다."""
import kit
from dobim_core import drawing as D
from dobim_core import fixture as F

SET = "로비 배치"
A, B = "A안", "B안"
RUN = [1000, 2000, 5400, 2000]
V = "4" + "0" * 20 + "7"


def ok(r):
    assert r["ok"], r
    return r["result"]


def ref(s):
    from dobim_core.engine import _Inputs
    from dobim_core.graph import RefGraph
    return RefGraph(_Inputs(s.eng))


def stair_view(s):
    """계단(오름 3300)·승강기가 있고 dims 를 켠 평면 뷰(자동 치수·문자가 나온다)."""
    ok(s.run("stair.create", {"id": F.ST1, "level": F.LV1, "run": RUN, "width": 1200, "height": 3300, "risers": 19}))
    ok(s.run("elevator.create", {"id": F.EL1, "level": F.LV1, "shaft": [3000, 500, 4800, 2300], "rise": 6000}))
    ok(s.run("view.create", {"id": V, "name": "계단 평면", "type": "plan", "level": F.LV1, "scale": 50, "dims": True, "crop": [0, 0, 6000, 4000]}))


def auto(s, view=V):
    s.eng.sync()
    g = s.eng.g
    assert g.q(D.view_dims, view) == D.view_dims(ref(s), view) and g.q(D.view_dim_labels, view) == D.view_dim_labels(ref(s), view)   # 증분 == 전체
    return g.q(D.view_dims, view), g.q(D.view_dim_labels, view)


def test_재현_옵션이_숨긴_계단과_승강기의_자동_치수가_이전에는_그려졌다(base):
    stair_view(base)
    dims, labels = auto(base)
    assert dims and labels                                                                                 # 계단·승강기 치수와 단수 문자
    ok(base.run("dopt.set.add", {"name": SET, "options": [A, B]}))
    ok(base.run("dopt.assign", {"ids": [F.ST1], "set": SET, "option": B}))
    d2, l2 = auto(base)                                                                                    # 계단이 B안이고 뷰는 주 옵션(A안): 계단의 치수·문자가 빠진다
    assert len(d2) < len(dims) and len(l2) < len(labels) and d2 and not any("단" in x[2] for x in l2)
    ok(base.run("dopt.assign", {"ids": [F.EL1], "set": SET, "option": B}))
    d3, l3 = auto(base)
    assert d3 == () and l3 == ()                                                                           # 승강기도 B안이면 자동 치수가 없다
    ok(base.run("view.dopt.set", {"id": V, "set": SET, "option": B}))
    assert auto(base) == (dims, labels)                                                                    # 뷰가 B안을 고르면 처음과 같다


def test_위상_필터가_숨긴_계단의_자동_치수도_그리지_않는다(base):
    stair_view(base)
    dims, labels = auto(base)
    ok(base.run("phase.rename", {"name": "신설", "new_name": "기존"}))
    ok(base.run("phase.add", {"name": "신설"}))
    ok(base.run("phase.set", {"ids": [F.ST1], "created": "신설"}))
    ok(base.run("view.phase.set", {"id": V, "phase": "기존", "filter": "all"}))                             # 계단은 미래라 숨는다
    d2, l2 = auto(base)
    assert len(d2) < len(dims) and len(l2) < len(labels)
    ok(base.run("view.phase.set", {"id": V, "phase": "신설", "filter": "all"}))
    assert auto(base) == (dims, labels)
    ok(base.run("view.phase.set", {"id": V, "clear": True}))
    assert auto(base) == (dims, labels)


def test_위상도_옵션도_쓰지_않으면_자동_치수가_이전과_같고_숨길_요소_질의를_부르지_않는다(base):
    stair_view(base)
    before = auto(base)
    ok(base.run("dopt.set.add", {"name": SET, "options": [A, B]}))                                           # 세트만 있고 옵션 요소가 없어도 같다
    ok(base.run("dopt.assign", {"ids": [F.W1], "set": SET, "option": A}))                                    # 주 옵션 요소만 있으면 숨길 것이 없다
    assert auto(base) == before
    assert D._hidden_pred(base.eng.g, V) is None
