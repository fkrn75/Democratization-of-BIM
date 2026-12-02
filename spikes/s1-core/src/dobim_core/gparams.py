# SPDX-License-Identifier: MPL-2.0
"""글로벌 매개변수 (W2 서른여덟 번째 PR, DATA-04).

Revit 의 글로벌 매개변수는 요소와 무관한 프로젝트 전역의 이름 있는 값이다(길이·각도·수·문자·예/아니오, 값 또는 식). 요소 매개변수에 연결하면 글로벌 값을
바꿀 때 연결된 요소가 모두 따라 바뀐다. 이 모듈은 저장 규약·식 평가·검사 규칙(순수 계산)과 엔진 훅(enforce·unlink)을 맡는다. 명령은 commands_gparam.py.
ifcopenshell 을 import 하지 않고 파일·시각·난수가 없다.

저장(비 IFC 의도 요소 `gparam`, family_id global.param, 정의는 DoBIM_Defs 로 IFC 를 왕복한다):
    params = {"name": 이름, "type": 형식, "value": 값 | "expr": 식, ["group": 묶음], ["desc": 설명], ["binds": ["wall:<id>#height", ...]]}
    선택 키(group·desc·binds)는 쓸 때만 있다. binds 는 연결된 요소 매개변수 참조("종류:id#매개변수", 정렬·중복 없음)이고 요소 행은 건드리지 않는다
    (요소 행에 키를 두면 복사·분할·미러가 연결을 물려받아 같은 요소가 둘 연결되고, 벽·문·레벨 세 종류의 검사표를 모두 고쳐야 한다).

형식과 단위(결정적): length = mm, angle = 도, number = 단위 없는 수, integer = 정수, text = 문자열, bool = 참·거짓. 수는 소수 여섯째 자리로 반올림해 저장·비교한다.
    식은 값에 붙은 단위를 따지지 않고(차원 검사 없음) 위 수치 그대로 계산한다. 식 언어는 family.expr(ADR-0008: eval 없음, 허용 노드만 직접 해석,
    산술·비교·and/or/not·조건식·min max abs round floor ceil sqrt clamp). 식의 이름은 다른 글로벌 매개변수 이름이다.
    평가는 이름 순 깊이 우선으로 의존을 먼저 풀어 결정적이다. 순환(GPARAM_CYCLE)·미정의 이름·식 오류(GPARAM_EXPR)·형식 불일치(GPARAM_TYPE)는 거절한다.

연결(좁게): 벽 height·base_offset, 문 sill·height, 레벨 elevation(모두 길이 mm). 연결된 요소 매개변수는 글로벌 값으로 정해진다: 글로벌을 바꾸는 명령이 같은
    트랜잭션에서 기존 set 경로(wall.set·door.set·level.set)로 갱신하고(하나라도 실패하면 전체가 되돌아간다), 다른 편집이 값을 바꾸면 명령 직후
    훅(enforce)이 GPARAM_BOUND 로 거절한다. history.*·merge.*·ifc.* 는 이미 일관된 상태를 되살리거나 합치는 명령이라 풀지 않는다(그 뒤 어긋남은
    gparam.list 가 differs 로 알리고 gparam.sync 가 다시 맞춘다).
"""
from __future__ import annotations

import keyword
import re
from math import isfinite

from dobim_core.errors import DobimError
from dobim_core.family import expr as EX

TYPES = ("length", "angle", "number", "integer", "text", "bool")
NUM_TYPES = ("length", "angle", "number")
GPARAMS_MAX = 200               # 글로벌 매개변수 수 상한
BINDS_MAX = 150                 # 글로벌 하나에 연결할 수 있는 요소 매개변수 수(정의 텍스트 16KB 상한 안에 든다: 시험)
NUM_MAX = 1e9                   # 수 값 상한(길이 mm 기준 1,000km)
TEXT_MAX = 255                  # 문자 값·설명 상한(속성 문자열 상한과 같다)
GROUP_MAX = 64
NAME_RE = re.compile(r"^[A-Za-z가-힣][A-Za-z0-9가-힣_]{0,39}$")   # 파이썬 식별자이면서 NFKC 로 모양이 바뀌지 않는 글자만(식의 이름이 된다)
RESERVED = frozenset(EX.FUNCS) | frozenset(EX.CONSTS) | frozenset(keyword.kwlist) | {"None"}
BINDABLE = {"wall": ("height", "base_offset"), "door": ("sill", "height"), "level": ("elevation",)}   # 연결할 수 있는 요소 매개변수(길이 mm)
REF_RE = re.compile(r"^(wall|door|level):([0-9A-Za-z_$]{22})#([a-z_]+)$")
SKIP_PREFIX = ("history.", "merge.", "ifc.")   # 훅을 건너뛰는 명령(이미 일관된 상태를 되살리거나 합친다). gparam.* 도 훅을 지난다: 치수 구속 같은 다른 훅이 연결된 요소를 따라 옮기면 거절한다
TOL = 1e-9                      # 연결 값 비교 허용(mm). 같은 정규화 값을 쓰므로 사실상 같음 비교다
KEYS_REQUIRED = ("name", "type")
KEYS_OPTIONAL = ("value", "expr", "group", "desc", "binds")


# ================================================================ 이름·값
def name_error(n) -> str | None:
    """글로벌 매개변수 이름의 문제(없으면 None). 식에서 그대로 쓰이므로 식별자 모양이고 예약어·함수 이름과 겹치지 않는다."""
    if not isinstance(n, str) or not NAME_RE.match(n):
        return "이름은 한글·영문으로 시작하고 한글·영문·숫자·밑줄만 쓴 40자 이하여야 한다(식에서 그대로 쓰인다)"
    if n in RESERVED:
        return f"예약어·식 함수 이름이다: {n}"
    return None


def norm_num(x) -> float:
    """수 값의 저장·비교 형태: 소수 여섯째 자리 반올림, -0.0 은 0.0."""
    return round(float(x), 6) + 0.0


def _text_ok(v) -> bool:
    return isinstance(v, str) and len(v) <= TEXT_MAX and "\x00" not in v and not any(0xD800 <= ord(c) <= 0xDFFF for c in v)


def value_ok(t, v) -> bool:
    """저장 형태의 값인가(정규화가 끝난 값만 true): 수는 float 이고 여섯째 자리로 반올림돼 있다, 정수는 int, 참·거짓은 bool, 문자는 str."""
    if t in NUM_TYPES:
        return type(v) is float and isfinite(v) and abs(v) <= NUM_MAX and norm_num(v) == v
    if t == "integer":
        return type(v) is int and abs(v) <= NUM_MAX
    if t == "bool":
        return type(v) is bool
    return t == "text" and _text_ok(v)


def coerce(t, v, what="값"):
    """입력·식 결과 v 를 형식 t 의 저장 형태로 바꾼다. 맞지 않으면 GPARAM_TYPE."""
    ok = False
    out = v
    if t in NUM_TYPES:
        ok = type(v) in (int, float) and isfinite(v) and abs(v) <= NUM_MAX
        out = norm_num(v) if ok else v
    elif t == "integer":
        ok = (type(v) is int or (type(v) is float and isfinite(v) and v == int(v))) and abs(v) <= NUM_MAX
        out = int(v) if ok else v
    elif t == "bool":
        ok = type(v) is bool
    elif t == "text":
        ok = _text_ok(v)
    if not ok:
        raise DobimError("GPARAM_TYPE", f"{what} {str(v)[:40]!r} 은 형식 {t} 에 맞지 않는다", path="/value",
                         hint={"length": "길이는 mm 수(유한, ±1e9 이내)", "angle": "각도는 도 수", "number": "수(유한, ±1e9 이내)", "integer": "정수",
                               "text": f"문자열({TEXT_MAX}자 이하)", "bool": "참·거짓"}.get(t), details={"type": t})
    return out


# ================================================================ 연결 참조
def ref_of(kind: str, eid: str, prop: str) -> str:
    return f"{kind}:{eid}#{prop}"


def parse_ref(s):
    """"종류:id#매개변수" -> (종류, id, 매개변수). 연결할 수 있는 요소 매개변수가 아니면 None."""
    m = REF_RE.match(s) if isinstance(s, str) else None
    if m is None or m.group(3) not in BINDABLE[m.group(1)]:
        return None
    return m.group(1), m.group(2), m.group(3)


def read_prop(row: dict, prop: str) -> float:
    """연결된 요소 매개변수의 지금 값(mm). 없으면 기본값(바닥 오프셋 0)."""
    p = row["params"]
    return float(p.get("base_offset", 0.0)) if prop == "base_offset" else float(p[prop])


# ================================================================ 행 검사 (kinds 가 부른다)
def params_error(p) -> str | None:
    """gparam 행 params 의 문제(없으면 None). 다른 글로벌 참조(미정의·순환)는 행 하나로는 알 수 없어 evaluate_all 이 본다."""
    if not isinstance(p, dict) or not set(KEYS_REQUIRED) <= set(p) or not set(p) <= set(KEYS_REQUIRED) | set(KEYS_OPTIONAL):
        return "gparam 의 파라미터 이름이 다르다"
    if name_error(p["name"]) is not None:
        return "gparam.name 값이 올바르지 않다"
    t = p["type"]
    if t not in TYPES:
        return "gparam.type 값이 올바르지 않다"
    if ("value" in p) == ("expr" in p):
        return "gparam 은 value·expr 중 하나만 가진다"
    if "value" in p and not value_ok(t, p["value"]):
        return "gparam.value 값이 올바르지 않다"
    if "expr" in p:
        if not (isinstance(p["expr"], str) and 1 <= len(p["expr"]) <= EX.MAX_LEN and p["expr"] == p["expr"].strip() and _text_ok_expr(p["expr"])):
            return "gparam.expr 값이 올바르지 않다"
        try:
            EX.compile_expr(p["expr"])
        except EX.ExprError:
            return "gparam.expr 식을 해석할 수 없다"
    if "group" in p and not (_text_ok(p["group"]) and 1 <= len(p["group"]) <= GROUP_MAX):
        return "gparam.group 값이 올바르지 않다"
    if "desc" in p and not (_text_ok(p["desc"]) and 1 <= len(p["desc"])):
        return "gparam.desc 값이 올바르지 않다"
    if "binds" in p:
        b = p["binds"]
        if not (isinstance(b, list) and 1 <= len(b) <= BINDS_MAX and b == sorted(set(b)) and all(parse_ref(x) for x in b)):
            return "gparam.binds 값이 올바르지 않다"
        if t != "length":
            return "연결된 글로벌 매개변수는 길이 형식이어야 한다"
    return None


def _text_ok_expr(s: str) -> bool:
    return "\x00" not in s and not any(0xD800 <= ord(c) <= 0xDFFF for c in s)


# ================================================================ 평가
def index_of(st) -> dict:
    """{이름: (id, params)}."""
    return {st.el[i]["params"]["name"]: (i, st.el[i]["params"]) for i in sorted(st.by_kind.get("gparam", ()))}


def deps_of(p: dict) -> list:
    """식이 부르는 다른 글로벌 이름(정렬). 식이 아니면 빈 목록."""
    return sorted(EX.compile_expr(p["expr"]).names) if "expr" in p else []


def _expr_error(name: str, ex) -> DobimError:
    code = "GPARAM_TYPE" if ex.code == "E_EXPR_TYPE" else "GPARAM_EXPR"
    return DobimError(code, f"글로벌 매개변수 {name} 의 식 오류: {ex.message}", path="/expr", hint=ex.hint, details={"name": name, "expr_code": ex.code})


def order_of(rows: dict) -> list:
    """의존을 먼저 푸는 평가 순서(이름 순 깊이 우선). 미정의 이름은 GPARAM_EXPR, 순환은 GPARAM_CYCLE."""
    deps: dict = {}
    for n in sorted(rows):
        try:
            deps[n] = deps_of(rows[n])
        except EX.ExprError as ex:
            raise _expr_error(n, ex) from None
        for d in deps[n]:
            if d not in rows:
                raise DobimError("GPARAM_EXPR", f"글로벌 매개변수 {n} 의 식이 없는 이름을 부른다: {d}", path="/expr",
                                 hint="식의 이름은 다른 글로벌 매개변수 이름이다(gparam.list 로 확인하세요)", details={"name": n, "undefined": d})
    out: list = []
    state: dict = {}   # 1 = 방문 중, 2 = 끝
    for root in sorted(rows):
        if state.get(root) == 2:
            continue
        stack = [(root, iter(deps[root]))]
        state[root] = 1
        path = [root]
        while stack:
            n, it = stack[-1]
            for d in it:
                if state.get(d) == 1:
                    cyc = path[path.index(d):] + [d]
                    raise DobimError("GPARAM_CYCLE", "글로벌 매개변수의 식이 순환한다: " + " -> ".join(cyc), path="/expr",
                                     hint="순환을 끊도록 식을 고치세요", details={"cycle": cyc})
                if state.get(d) is None:
                    state[d] = 1
                    stack.append((d, iter(deps[d])))
                    path.append(d)
                    break
            else:
                state[n] = 2
                out.append(n)
                stack.pop()
                path.pop()
    return out


def evaluate_all(rows: dict) -> dict:
    """rows {이름: params} -> {이름: 값}. 값은 저장 형태(수는 float 여섯째 자리, 정수 int, bool, str)다. 실패는 DobimError(GPARAM_*)."""
    vals: dict = {}
    for n in order_of(rows):
        p = rows[n]
        if "expr" not in p:
            vals[n] = p["value"]
            continue
        c = EX.compile_expr(p["expr"])
        try:
            r = EX.evaluate(c, {k: vals[k] for k in c.names})
        except EX.ExprError as ex:
            raise _expr_error(n, ex) from None
        try:
            vals[n] = coerce(p["type"], r, what=f"글로벌 매개변수 {n} 의 식 결과")
        except DobimError as ex:
            ex.path = "/expr"
            ex.details = {**ex.details, "name": n}
            raise
    return vals


def bad_names(rows: dict) -> set:
    """풀 수 없는 글로벌 이름들(가져오기가 되살리지 않을 것): 식 문법·없는 이름·순환·형식 불일치인 것과 그것을 (간접으로) 부르는 것."""
    bad: set = set()
    for n in sorted(rows):
        clo: set = set()
        todo = [n]
        ok = True
        while todo and ok:
            k = todo.pop()
            if k in clo:
                continue
            if k not in rows:
                ok = False
                break
            clo.add(k)
            try:
                todo.extend(deps_of(rows[k]))
            except EX.ExprError:
                ok = False
        if ok:
            try:
                evaluate_all({k: rows[k] for k in clo})
            except DobimError:
                ok = False
        if not ok:
            bad.add(n)
    return bad


def used_by(rows: dict) -> dict:
    """{이름: 그 이름을 식에서 부르는 글로벌 이름들(정렬)}."""
    out: dict = {n: [] for n in rows}
    for n in sorted(rows):
        try:
            ds = deps_of(rows[n])
        except EX.ExprError:
            continue
        for d in ds:
            if d in out:
                out[d].append(n)
    return out


# ================================================================ 엔진 훅
def enforce(ctx, name: str) -> None:
    """엔진 훅: 명령 하나가 끝난 직후(연결이 있는 프로젝트에서만). 그 명령이 바꾼 요소의 연결된 매개변수가 글로벌 값과 다르면 GPARAM_BOUND 로 거절한다
    (트랜잭션이 되돌아가 아무것도 바뀌지 않는다). 같은 값을 다시 쓰는 편집은 통과한다."""
    if name.startswith(SKIP_PREFIX):
        return
    st = ctx.st
    touched = {e[1] for e in ctx.effects if e[0] == "el" and e[3] is not None and e[3]["kind"] in BINDABLE}
    if not touched:
        return
    hits = []
    for gid in sorted(st.gb):
        gp = st.el[gid]["params"]
        for ref in gp.get("binds", ()):
            kind, eid, prop = parse_ref(ref)
            if eid in touched and eid in st.el and st.el[eid]["kind"] == kind:
                hits.append((gp["name"], kind, eid, prop))
    if not hits:
        return
    try:
        vals = evaluate_all({n: p for n, (_, p) in index_of(st).items()})
    except DobimError as ex:   # 병합·가져오기로 식이 깨진 프로젝트: 편집을 막지 않고 알린다(gparam.list 의 error 로 드러난다)
        ctx.warn(f"글로벌 매개변수를 평가할 수 없어 연결 검사를 건너뛴다: {ex.message}")
        return
    for g, kind, eid, prop in hits:
        cur = read_prop(st.el[eid], prop)
        if abs(cur - vals[g]) > TOL:
            raise DobimError("GPARAM_BOUND", f"글로벌 매개변수 {g} 에 연결된 {kind}.{prop} 는 직접 바꿀 수 없다: {eid}(글로벌 값 {vals[g]:g}, 편집 값 {cur:g})",
                             path="/id", hint="gparam.set 으로 글로벌 값을 바꾸거나, gparam.unbind 로 연결을 푼 뒤 바꾸세요",
                             details={"global": g, "element": eid, "property": f"{kind}.{prop}", "value": vals[g], "attempted": cur})


def unlink(ctx, eid: str) -> None:
    """요소를 지울 때 그 요소의 연결을 글로벌 매개변수에서 뺀다(같은 트랜잭션이라 실행 취소가 함께 되살린다). 연결이 없으면 아무것도 하지 않는다."""
    st = ctx.st
    for gid in sorted(st.gb):
        gp = st.el[gid]["params"]
        keep = [r for r in gp["binds"] if parse_ref(r)[1] != eid]
        if len(keep) != len(gp["binds"]):
            q = {k: v for k, v in gp.items() if k != "binds"}
            if keep:
                q["binds"] = keep
            ctx.put_el(gid, dict(st.el[gid], params=q))
