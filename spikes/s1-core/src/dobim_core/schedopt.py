# SPDX-License-Identifier: MPL-2.0
"""일람표·수량이 디자인 옵션(과 뷰의 위상 필터)을 따르는 규약 (W2 예순다섯 번째 PR, baseline.md 124절).

일람표(schedule.table·takeoff·export·categories·rows·summary)는 옵션을 몰라 A안·B안의 같은 벽이 함께 세어졌다. 이 모듈이 "이 일람표에서 빼는 요소"를 정한다.

  options 인자(요소 소속 옵션만 본다)
    생략·"main" : 주 모델 + 세트마다 주 옵션(옵션 세트가 없는 프로젝트는 아무것도 빼지 않는다 = 이전과 같다)
    {세트: 옵션}: 적은 세트는 그 옵션, 적지 않은 세트는 주 옵션(뷰의 선택 design_options 와 같은 규칙)
    "all"       : 아무것도 빼지 않는다(이전 동작: 모든 옵션 요소)
  view 인자(options 와 함께 줄 수 없다)
    그 뷰가 지금 보이는 요소만: 뷰(또는 뷰 템플릿)의 옵션 선택과 위상 필터(drawing._hidden_pred 와 같은 판정)를 따른다. 도면에 안 보이면 일람표에서도 뺀다.

판정은 요소 자신의 소속·위상만 본다(도면과 같다: 호스트 벽이 숨은 옵션에 있어도 문·창 자신이 주 모델이면 센다. dopt.assign 의 hosted 가 문·창을 같은 옵션에 넣는다).
순수 질의다(시각·파일 접근 없음). 뺄 요소가 없으면 None 을 돌려 호출한 쪽이 이전 경로 그대로 돈다.
"""
from __future__ import annotations

from dobim_core import dopts as DO
from dobim_core import viewopt as OPV
from dobim_core.errors import DobimError

OPTIONS_MODES = ("main", "all")


def _unknown(sets, s, o):
    ss = [n for n, _o, _m in sets]
    opts = next((list(x) for n, x, _m in sets if n == s), None)
    if opts is None:
        return DobimError("DOPT_UNKNOWN", f"옵션 세트가 없다: {s!r}", path="/options",
                          hint="dopt.list 로 세트·옵션 이름을 확인하세요(옵션을 쓰지 않은 프로젝트는 options 를 생략하거나 main·all 을 쓴다)",
                          details={"set": s, "option": o, "sets": ss})
    return DobimError("DOPT_UNKNOWN", f"세트 {s!r} 에 옵션이 없다: {o!r}", path="/options", hint="dopt.list 로 옵션 이름을 확인하세요",
                      details={"set": s, "option": o, "sets": ss, "options": opts})


def choice_for(g, options):
    """options 인자 -> (세트별 보일 옵션 {세트: 옵션}, 모드 이름). 목록에 없는 세트·옵션은 DOPT_UNKNOWN."""
    sets = g.q(OPV.option_sets)
    if isinstance(options, dict):
        for s, o in options.items():
            if not any(n == s and o in opts for n, opts, _m in sets):
                raise _unknown(sets, s, o)
        return DO.choice_of(sets, options), "select"
    return DO.choice_of(sets, None), ("all" if options == "all" else "main")


def option_hidden(g, choice) -> frozenset:
    """이 선택(세트별 보일 옵션)이 숨기는 요소."""
    return DO.hidden_ids(g.q(OPV.option_sets), g.q(OPV.option_map), choice)


def resolve(g, options, view):
    """(빼는 요소 판정 함수 또는 None, 응답에 더할 설명 dict 또는 None).
    판정 함수 = 요소 id -> 빼는가. None 이면 아무것도 빼지 않는다. 설명은 옵션 세트가 있거나 view 를 줬을 때만 있다(그 밖은 응답이 이전과 같다)."""
    from dobim_core import drawing as D
    from dobim_core import viewphase as PHV
    if view is not None:
        info = {"mode": "view", "view": view, "choice": g.q(OPV.view_choice, view)}
        ph = g.q(PHV.view_phase, view)
        if ph is not None:
            info["phase"] = {"phase": g.q(PHV.phase_names)[ph[0]], "filter": ph[1]}
        return D._hidden_pred(g, view), info
    sets = g.q(OPV.option_sets)
    if not sets:
        if isinstance(options, dict) and options:   # 세트가 없는 프로젝트에서 세트를 지정하면 모르는 세트다
            s0 = next(iter(options))
            raise _unknown(sets, s0, options[s0])
        return None, None
    if options == "all":   # 전체: 아무것도 빼지 않는다(세트별 선택이 없다)
        return None, {"mode": "all"}
    choice, mode = choice_for(g, options)
    info = {"mode": mode, "choice": choice}
    hid = option_hidden(g, choice)
    return (hid.__contains__ if hid else None), info
