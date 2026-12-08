# SPDX-License-Identifier: MPL-2.0
"""디자인 옵션 기초 (W2 예순두 번째 PR, 계획표 VIEW-23).

설계 단계에서는 같은 자리에 대안 여러 개(예: 로비 배치 A·B)를 두고 비교한다. 이 모듈은 위상(phases.py)과 같은 틀로 옵션의 저장 규약·값 검사·판정(순수 계산)과
명령이 끝난 직후 거는 엔진 훅(옵션 속성 검사)을 맡는다. 명령은 commands_dopt.py, 그래프 질의는 viewopt.py. ifcopenshell 을 import 하지 않는다.

저장
  - 옵션 세트 목록: 비 IFC 의도 요소 `doptions`(고정 id ID, 프로젝트당 하나, 정의는 DoBIM_Defs 로 IFC 를 왕복한다)
        params = {"name": "doptions", "sets": [{"name": 세트 이름, "options": [옵션 이름 ...], "main": 주 옵션 이름} ...]}
    세트 이름은 서로 다르다(1~SETS_MAX 개), 세트마다 옵션 이름은 서로 다르고(1~OPTIONS_MAX 개) 주 옵션이 정확히 하나다. **세트가 없으면 행이 없다**:
    옵션을 한 번도 쓰지 않은 프로젝트의 저장 파일·IFC·해시·도면은 이전과 같다(baseline.md 121절).
  - 요소의 소속 옵션: 속성셋 `DesignOption` 의 `OptionSet`(세트 이름)·`Option`(옵션 이름) 글. 보통 속성이라 pset.set·undo·병합·IFC 내보내기·가져오기가 그대로 따라가고
    옵션에 넣지 않은 요소(= 주 모델)에는 속성셋 자체가 없다. 두 속성은 함께 있거나 함께 없다. 요소는 옵션 하나에만 속한다(속성셋이 하나라 구조로 보장).
  - 뷰의 선택: 뷰·뷰 템플릿 params 의 선택 키 `design_options` = {세트 이름: 옵션 이름}. 정하지 않은 세트는 주 옵션이다. 템플릿이 키를 가지면 따르는 뷰의 값을 이긴다.

판정(visible): 주 모델 요소(속성 없음·알 수 없는 세트나 옵션)는 늘 보이고, 옵션 요소는 그 뷰가 그 세트에서 고른 옵션일 때만 보인다.
"""
from __future__ import annotations

import hashlib

NAME = "doptions"
SETS_MAX = 20
OPTIONS_MAX = 20
NAME_MAX = 64
PSET = "DesignOption"
P_SET = "OptionSet"
P_OPTION = "Option"
VIEW_KEY = "design_options"   # 뷰·뷰 템플릿의 선택 키: {세트 이름: 옵션 이름}


def _det_id(*parts) -> str:
    """commands._det_id 와 같은 규칙(22자 id). 이 모듈이 commands 를 import 하지 않게 한 벌 둔다(시험이 같음을 확인한다)."""
    alpha = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$"
    n = int.from_bytes(hashlib.sha256("\x1f".join(parts).encode("utf-8")).digest()[:16], "big")
    out = []
    for _ in range(22):
        out.append(alpha[n & 63])
        n >>= 6
    return "".join(reversed(out))


ID = _det_id("doptions", "project")   # 옵션 세트 목록 행의 고정 id(프로젝트당 하나)


# ================================================================ 값 검사 (kinds 가 부른다)
def _text_ok(v) -> bool:
    return isinstance(v, str) and 1 <= len(v) <= NAME_MAX and "\x00" not in v


def _names_ok(v, hi) -> bool:
    return isinstance(v, list) and 1 <= len(v) <= hi and all(_text_ok(n) for n in v) and len(set(v)) == len(v)


def params_error(p) -> str | None:
    """doptions 행 params 의 문제(없으면 None). 세트가 하나도 없는 목록은 정규형이 아니라 거절한다(그런 프로젝트는 행이 없다)."""
    if not isinstance(p, dict) or p.get("name") != NAME or not {"name", "sets"} <= set(p) or not set(p) <= {"name", "sets", "work"}:
        return "doptions 의 파라미터 이름이 다르다"
    sets = p["sets"]
    if not isinstance(sets, list) or not 1 <= len(sets) <= SETS_MAX:
        return f"doptions.sets 는 옵션 세트 1~{SETS_MAX}개여야 한다(세트가 없으면 행이 없다)"
    names = set()
    for s in sets:
        if not isinstance(s, dict) or set(s) != {"name", "options", "main"}:
            return "옵션 세트는 name·options·main 만 가진다"
        if not _text_ok(s["name"]) or s["name"] in names:
            return "옵션 세트 이름이 올바르지 않거나 겹친다"
        names.add(s["name"])
        if not _names_ok(s["options"], OPTIONS_MAX):
            return f"옵션 세트의 옵션은 서로 다른 이름 1~{OPTIONS_MAX}개여야 한다"
        if s["main"] not in s["options"]:
            return "옵션 세트의 주 옵션이 옵션 목록에 없다"
    if "work" in p:   # 작업 옵션(W2 예순세 번째 PR): 없으면 키가 없다(새 요소는 주 모델에 속한다)
        w = p["work"]
        if not isinstance(w, dict) or set(w) != {"set", "option"}:
            return "doptions.work 는 set·option 만 가진다"
        if not any(s["name"] == w["set"] and w["option"] in s["options"] for s in sets):
            return "doptions.work 의 세트·옵션이 목록에 없다"
    return None


def params_of(sets, work=None) -> dict | None:
    """저장 params(정규형). 세트가 없으면 None(행이 없다). sets 는 [{name, options, main}] (순서는 그대로).
    work 는 작업 옵션 (세트 이름, 옵션 이름) 또는 None(없음 = 새 요소는 주 모델): 없으면 키 자체를 두지 않아 옵션만 쓴 프로젝트의 저장 바이트가 이전과 같다."""
    sets = [{"name": s["name"], "options": list(s["options"]), "main": s["main"]} for s in sets]
    if not sets:
        return None
    out = {"name": NAME, "sets": sets}
    if work is not None:
        out["work"] = {"set": work[0], "option": work[1]}
    return out


def work_of(params):
    """작업 옵션 (세트 이름, 옵션 이름) 또는 None. 행이 없거나 정하지 않았으면 None."""
    w = params.get("work") if params is not None else None
    return (w["set"], w["option"]) if w else None


def view_key_error(v) -> str | None:
    """뷰·템플릿 params 의 design_options 값 검사(kinds 의 뷰 검사가 부른다). 세트·옵션 이름이 목록에 있는지는 명령이 본다."""
    if not isinstance(v, dict) or not 1 <= len(v) <= SETS_MAX or not all(_text_ok(k) and _text_ok(x) for k, x in v.items()):
        return f"view.design_options 는 {{세트 이름: 옵션 이름}} 1~{SETS_MAX}개여야 한다"
    return None


# ================================================================ 읽기 도우미
def sets_of(params) -> tuple:
    """((세트 이름, (옵션 이름 ...), 주 옵션) ...). 행이 없으면 빈 튜플."""
    return tuple((s["name"], tuple(s["options"]), s["main"]) for s in params["sets"]) if params is not None else ()


def row_params(st):
    """상태(State)에서 옵션 세트 행 params 또는 None."""
    r = st.el.get(ID)
    return r["params"] if r is not None and r["kind"] == "doptions" else None


def view_key(p, tp=None):
    """뷰 params(p) 와 그 뷰가 따르는 템플릿 params(tp, 없으면 None) -> 지금 적용되는 design_options 값(없으면 None).
    템플릿이 가진 키는 템플릿 값이고(뷰 자신의 값은 무시) 템플릿에 없으면 뷰 자신의 값이다(옵션 키가 없는 템플릿은 뷰에 아무 영향이 없다)."""
    return tp[VIEW_KEY] if tp is not None and VIEW_KEY in tp else p.get(VIEW_KEY)


def choice_of(sets, sel) -> dict:
    """세트별로 지금 보일 옵션 {세트 이름: 옵션 이름}. 뷰가 정하지 않았거나 목록에 없는 값이면 주 옵션이다."""
    sel = sel or {}
    return {n: (sel[n] if sel.get(n) in opts else main) for n, opts, main in sets}


def hidden_ids(sets, omap, choice) -> frozenset:
    """옵션 속성 표 omap({요소: (세트, 옵션)})에서 이 선택이 숨기는 요소. 세트·옵션이 목록에 없는 요소(= 알 수 없는 값)는 주 모델처럼 늘 보인다."""
    opts = {n: o for n, o, _m in sets}
    return frozenset(e for e, (s, o) in omap.items() if s in choice and o in opts[s] and o != choice[s])


def membership(sets, entry):
    """속성 표 항목 (세트, 옵션) -> 알려진 소속이면 그대로, 아니면 None(주 모델로 본다)."""
    if entry is None:
        return None
    s, o = entry
    for n, opts, _m in sets:
        if n == s and o in opts:
            return (s, o)
    return None


# ================================================================ 엔진 훅
def enforce(ctx, name: str) -> None:
    """엔진 훅: 커맨드 하나가 끝난 직후, 이 커맨드가 옵션 속성(DesignOption)을 쓴 요소의 최종 값을 검사한다: 세트·옵션이 목록에 있어야 하고(DOPT_UNKNOWN)
    두 속성은 함께 있거나 함께 없어야 한다. 오류면 트랜잭션이 되돌아가 아무것도 바뀌지 않는다. 되돌리기·병합이 만든 효과는 이미 검사한 값의 복원이라 건너뛴다.
    옵션 속성이 없는 커맨드는 효과를 한 번 훑고 끝난다."""
    if not ctx.effects or name.startswith(("history.", "merge.")):
        return
    touched = {e[1] for e in ctx.effects if e[0] == "pset" and e[2] == PSET}
    st = ctx.st
    work = work_of(row_params(st)) if st.do else None   # 작업 옵션(W2 예순세 번째 PR): 없으면(옵션을 쓰지 않은 프로젝트 포함) 새 요소는 주 모델이라 이전과 같다
    if work is not None and not name.startswith(("dopt.", "phase.")):
        from dobim_core import phases as PH
        if PH.stamps(name):   # 새 요소를 처음부터 만드는 커맨드(위상의 생성 위상 표시와 같은 규칙): 복사·분할로 나온 요소는 원본의 속성이 따라오는 대로 둔다
            ok_kinds = PH.phaseable_kinds()
            born = [e[1] for e in ctx.effects if e[0] == "el" and e[2] is None and e[3] is not None]
            for eid in born:
                r = st.el.get(eid)
                if r is None or r["kind"] not in ok_kinds or r["kind"] == "foreign":
                    continue
                if ctx.eng.ifc.get_psets(eid).get(PSET, {}).get(P_SET) is None:   # 복사해 온 소속이 있으면 그대로 둔다
                    ctx.set_prop(eid, PSET, P_SET, work[0])
                    ctx.set_prop(eid, PSET, P_OPTION, work[1])
                    touched.add(eid)
    if not touched:
        return
    from dobim_core.errors import DobimError
    sets = sets_of(row_params(st))
    opts = {n: o for n, o, _m in sets}
    for eid in sorted(touched):
        if st.el.get(eid) is None or eid not in ctx.eng.ifc.ents:
            continue
        props = ctx.eng.ifc.get_psets(eid).get(PSET, {})
        s, o = props.get(P_SET), props.get(P_OPTION)
        if s is None and o is None:
            continue
        if s is None or o is None or not isinstance(s, str) or not isinstance(o, str) or s not in opts or o not in opts[s]:
            raise DobimError("DOPT_UNKNOWN", f"{eid} 의 디자인 옵션 소속이 올바르지 않다: 세트 {s!r}, 옵션 {o!r}(둘 다 목록에 있어야 한다)", path="/id",
                             hint="소속은 두 속성이 함께 있어야 하므로 dopt.assign·dopt.unassign 으로 바꾸세요. dopt.list 로 세트·옵션 이름을 확인하거나 dopt.set.add 로 더한 뒤 넣으세요",
                             details={"element": eid, "set": s, "option": o, "sets": [n for n, _o, _m in sets]})
