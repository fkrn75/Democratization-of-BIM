# SPDX-License-Identifier: MPL-2.0
"""parity 를 나눠 도는 길(W2 백세 번째 PR): 조각이 레지스트리를 빠짐·중복 없이 덮고, 합산이 빠짐·중복·조각 실패를 잡는다.
(실제 CLI·MCP 비교는 tools/parity.py 실행과 test_slow 의 패리티 시험이 한다.)"""
from __future__ import annotations

import copy

import pytest

import parity as P
from dobim_core import registry


@pytest.mark.parametrize("n", [1, 2, 7, 8, 16])
def test_조각의_합이_레지스트리와_오류_사례를_빠짐_중복_없이_덮는다(n):
    names = list(registry.load())
    plans = [P.shard_plan(names, len(P.ERROR_CASES), (i, n)) for i in range(1, n + 1)]
    assert sorted(c for p in plans for c in p[0]) == sorted(names)
    assert sorted(k for p in plans for k in p[1]) == list(range(len(P.ERROR_CASES)))
    assert [p[2] for p in plans] == [True] + [False] * (n - 1)


def test_조각_없이_부르면_전부다():
    names = list(registry.load())
    mine, errors, big = P.shard_plan(names, len(P.ERROR_CASES), None)
    assert mine == sorted(names) and errors == list(range(len(P.ERROR_CASES))) and big


@pytest.mark.parametrize("shard", [(0, 4), (5, 4)])
def test_조각_번호는_범위_안이어야_한다(shard):
    with pytest.raises(ValueError):
        P.shard_plan(["a.b"], 1, shard)


NAMES = ["a.one", "b.two", "c.three"]


def _rec(label, command):
    return {"label": label, "command": command, "same_envelope": True, "exit_code_matches_envelope": True, "state_hash_equal": True}


def _outs():
    outs = []
    for i in (1, 2):
        mine, errors, big = P.shard_plan(NAMES, 3, (i, 2))
        results = [_rec(f"ex-{c.replace('.', '_')}-0", c) for c in mine] + [_rec(f"err-{k}", "x") for k in errors]
        results += [_rec("big-batch", "batch")] if big else []
        outs.append({"shard": f"{i}/2", "assigned_commands": mine, "assigned_error_cases": errors, "big_batch": big, "results": results,
                     "negative_control_detects_divergence": True, "describe_parity_all_commands": True, "search_parity": True,
                     "risk_gating_enforced": True, "pass": True, "commands_in_registry": 3, "mcp_tools": ["t"], "fixture_hashes": {"rev": 1},
                     "mismatches": [], "cli_empty_output_retries": []})
    return outs


def test_합산은_한_번에_돈_것과_같은_순서와_값이다():
    res = P.merge_shards(list(reversed(_outs())), NAMES, 3)
    assert res["pass"] and res["mismatches"] == [] and res["commands_in_registry"] == 3 == res["commands_executed_with_examples"]
    assert res["coverage_percent"] == 100.0 and res["parity_C_percent"] == 100.0
    assert [r["label"] for r in res["results"]] == ["ex-a_one-0", "ex-b_two-0", "ex-c_three-0", "err-0", "err-1", "err-2", "big-batch"]
    assert (res["example_runs"], res["error_case_runs"]) == (3, 3)


@pytest.mark.parametrize("break_", [
    lambda o: o.pop(),                                                              # 조각 하나가 없다
    lambda o: o.append(copy.deepcopy(o[0])),                                        # 같은 조각이 두 번
    lambda o: o[1].__setitem__("negative_control_detects_divergence", False),       # 한 조각의 음성 대조 실패
    lambda o: o[1].__setitem__("assigned_commands", []),                            # 커맨드 빠짐
    lambda o: o[1].__setitem__("assigned_error_cases", [0]),                        # 오류 사례 겹침
    lambda o: o[1].__setitem__("big_batch", True),
    lambda o: o[1].__setitem__("mismatches", ["err-1: 다르다"]),
    lambda o: o[1].__setitem__("fixture_hashes", {"rev": 2}),
    lambda o: o[1]["results"].pop(0),                                               # 예시 결과 하나가 없다
])
def test_합산은_빠짐_중복_실패를_잡는다(break_):
    outs = _outs()
    break_(outs)
    res = P.merge_shards(outs, NAMES, 3)
    assert not res["pass"]
