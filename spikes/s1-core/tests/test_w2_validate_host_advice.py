# SPDX-License-Identifier: MPL-2.0
"""W2 백두 번째 PR: model.validate 가 호스트 권장을 벗어난 패밀리 인스턴스를 경고로 다시 보고한다.

W2 열세 번째 PR(ARC-23)로 호스트 문맥 제약(host_thickness >= leaf_t + 20 등)은 거절이 아니라 바꾸는 명령의 응답 경고가 됐다.
그 응답을 놓쳐도 model.validate 로 다시 찾을 수 있어야 한다(errors 는 0 그대로, result.warnings 에 세고 응답 warnings 에 문장).
벗어난 것이 없는 모델의 응답은 이전과 같다. 합성 데이터만 쓴다."""
import kit  # noqa: F401
from dobim_core import fixture as F
from dobim_core import limits

D1, D2, D3, W1, TW = ("2" + "0" * 19 + x for x in ("h1", "h2", "h3", "h4", "h5"))
MSG = "벽이 문짝 두께보다 20mm 이상 두꺼워야 한다"
CLEAN = {"errors": 0, "warnings": 0, "violations": []}


def ok(r):
    assert r["ok"], r
    return r["result"]


def validate(s):
    r = s.run("model.validate", {})
    ok(r)
    return r


def door(s, eid, host, offset):
    return ok(s.run("family.place", {"id": eid, "family": "door.single", "host": host, "offset": offset}))


def thin(s, wid, thickness):
    return s.run("wall.set", {"id": wid, "thickness": thickness})


def test_벗어난_것이_없으면_응답은_이전과_같다(base):
    r = validate(base)
    assert r["result"] == CLEAN and r["warnings"] == []
    door(base, D1, F.W3, 1500)
    ok(base.run("family.place", {"id": D2, "family": "window.fixed", "host": F.W3, "offset": 4500}))
    ok(thin(base, F.W3, 60))                                    # 경계: 문짝(40) + 20
    r = validate(base)
    assert r["result"] == CLEAN and r["warnings"] == []
    r = base.run("model.validate", {"express_rules": False})
    assert ok(r) == CLEAN and r["warnings"] == []


def test_얇은_벽의_문을_인스턴스_호스트_레시피_메시지로_보고한다(base):
    door(base, D1, F.W3, 1500)
    ok(base.run("family.place", {"id": D2, "family": "window.fixed", "host": F.W3, "offset": 4500}))   # 창에는 호스트 제약이 없다
    ok(thin(base, F.W3, 50))
    rev, h = base.eng.rev, base.eng.hashes()
    for args in ({}, {"express_rules": False}):
        r = base.run("model.validate", args)
        v = ok(r)
        assert v == {"errors": 0, "warnings": 1, "violations": []}, r
        [line] = r["warnings"]
        assert D1 in line and F.W3 in line and MSG in line and D2 not in line, line
        assert "두께 50mm" in line and "높이 3000mm" in line
    assert base.eng.rev == rev and base.eng.hashes() == h          # 조회는 아무것도 바꾸지 않는다
    ok(thin(base, F.W3, 200))                                      # 고치면 사라진다
    r = validate(base)
    assert r["result"] == CLEAN and r["warnings"] == []


def test_같은_값의_문이_다른_벽에_있으면_각자의_호스트를_댄다(base):
    ok(base.run("wall.create", {"id": TW, "level": F.LV1, "axis": [0, 8000, 6000, 8000], "thickness": 45, "height": 2800}))
    door(base, D1, TW, 1500)
    door(base, D2, TW, 4000)
    door(base, D3, F.W3, 1500)
    ok(thin(base, F.W3, 50))
    r = validate(base)
    assert r["result"]["errors"] == 0 and r["result"]["warnings"] == 3
    lines = r["warnings"]
    assert len(lines) == 3 and all(MSG in x for x in lines)
    for d, host, t in ((D1, TW, 45), (D2, TW, 45), (D3, F.W3, 50)):
        [line] = [x for x in lines if d in x]
        assert host in line and f"두께 {t}mm" in line, line
    ok(base.run("element.delete", {"id": D2}))                     # 지운 문은 보고에서 빠진다
    r = validate(base)
    assert r["result"]["warnings"] == 2 and not any(D2 in x for x in r["warnings"])
    ok(base.run("history.undo", {}))
    assert validate(base)["result"]["warnings"] == 3


def test_많으면_응답_크기_상한_안에서_담고_남은_개수를_적는다(base):
    n = 40
    ok(base.run("wall.create", {"id": TW, "level": F.LV1, "axis": [0, 9000, n * 1000 + 1000, 9000], "thickness": 40, "height": 2800}))
    for i in range(n):
        door(base, f"2{'0' * 17}m{i:03d}", TW, 700 + i * 1000)
    r = validate(base)
    assert r["result"]["errors"] == 0 and r["result"]["warnings"] == n
    assert limits.jsize(r) <= limits.RESPONSE_CAP_BYTES and limits.est_tokens(r) <= limits.RESPONSE_CAP_TOKENS
    lines = r["warnings"]
    shown = len(lines) - 1
    assert 1 <= shown < n and f"{n - shown}개 더 있다(모두 {n}개)" in lines[-1], lines[-2:]
    assert all(TW in x and MSG in x and len(x) <= limits.MAX_WARNING_CHARS for x in lines[:-1])
    assert len({x.split()[2] for x in lines[:-1]}) == shown      # 줄마다 다른 인스턴스
    assert validate(base)["warnings"] == lines                   # 결정적
