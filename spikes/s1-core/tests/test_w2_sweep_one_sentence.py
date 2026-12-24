# SPDX-License-Identifier: MPL-2.0
"""W2 백여덟 번째 PR(baseline.md 167절): 형상이 없는 벽 밖 스윕·리빌을 두 문장이 말하지 않는다(ext 가 길이보다 크게 줄인 항목 등).

합성 좌표만 쓴다."""
import pytest

import kit
from dobim_core import fixture as F

W = "2" + "0" * 19 + "q1"


@pytest.fixture
def session(tmp_path):
    s = kit.Session(tmp_path / "p.dobim")
    for n, a in F.SCRIPT:
        assert s.run(n, a)["ok"]
    assert s.run("wall.create", {"id": W, "level": F.LV1, "axis": [0, 30000, 6000, 30000], "thickness": 200, "height": 3000})["ok"]
    yield s
    s.close()


def warnings(r):
    assert r["ok"], r
    return r.get("warnings", [])


@pytest.mark.parametrize("kind,size", [("sweep", {"depth": 30, "height": 100}), ("reveal", {"depth": 20, "height": 40})])
def test_형상이_없는_항목은_한_문장만(session, kind, size):
    out = warnings(session.run(f"wall.{kind}.create", {"host": W, "z": 3500, "ext": [-4000, -4000], **size}))
    assert len(out) == 1 and out[0].startswith("형상이 없다"), out
    assert "나간다" in str(session.run("model.validate", {}))   # 검증은 그대로 알린다


@pytest.mark.parametrize("kind,size", [("sweep", {"depth": 30, "height": 100}), ("reveal", {"depth": 20, "height": 40})])
def test_걸친_항목은_높이_문장_하나(session, kind, size):
    out = warnings(session.run(f"wall.{kind}.create", {"host": W, "z": 2980, **size}))
    assert len(out) == 1 and "위로" in out[0] and "형상이 없다" not in out[0], out


def test_고쳐서_밖으로_보낸_항목도_한_문장(session):
    r = session.run("wall.sweep.create", {"host": W, "z": 1000, "depth": 30, "height": 100})
    assert warnings(r) == []
    out = warnings(session.run("wall.sweep.set", {"id": r["result"]["id"], "z": 3500, "ext": [-4000, -4000]}))
    assert len(out) == 1 and out[0].startswith("형상이 없다"), out


def test_다음_커맨드의_높이_경고는_그대로(session):
    """앞 커맨드의 표시가 남아 다른 커맨드의 경고를 삼키지 않는다."""
    assert len(warnings(session.run("wall.sweep.create", {"host": W, "z": 3500, "ext": [-4000, -4000], "depth": 30, "height": 100}))) == 1
    out = warnings(session.run("wall.set", {"id": W, "height": 2500}))
    assert len(out) == 1 and "위로" in out[0], out
