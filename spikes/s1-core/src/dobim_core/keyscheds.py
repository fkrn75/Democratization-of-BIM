# SPDX-License-Identifier: MPL-2.0
"""키 일람표 (W2 서른아홉 번째 PR, DOC-11).

Revit 의 키 일람표는 "키 이름 -> 여러 매개변수 값" 행으로 된 표다. 요소(예: 실)에 키 값을 지정하면 그 키 행의 값들이 요소 매개변수로 한꺼번에 들어가고,
키 행을 고치면 그 키를 쓴 요소가 모두 바뀐다(예: 실 마감 키 "A" -> 바닥·벽·천장 마감). 이 모듈은 저장 규약·검사 규칙(순수 계산)과 엔진 훅(enforce·unlink)을 맡는다.
명령은 commands_keysched.py. ifcopenshell 을 import 하지 않고 파일·시각·난수가 없다.

저장(비 IFC 의도 요소 `keysched`, family_id key.schedule, 정의는 DoBIM_Defs 로 IFC 를 왕복한다):
    params = {"name": 이름, "category": 대상 범주, "key_field": 키 열 이름,
              "columns": [{"name": 열 이름, "pset": 속성셋, "prop": 속성, "type": text|number|bool}, ...],
              "rows": [{"key": 키, "values": [열마다 값 또는 None(빈칸), ...]}, ...(키 순)],
              ["assign": {키: [요소 id, ...(정렬)], ...}]}
    assign 은 쓸 때만 있다(키를 지정한 요소가 없으면 키 자체가 없다). 요소 행은 건드리지 않는다: 요소 행에 키를 두면 복사·분할·미러가 params 를 통째로
    복사해 지정을 물려받아 같은 요소가 둘 지정되고 요소 종류마다 검사표를 고쳐야 한다(글로벌 매개변수의 연결 binds 와 같은 이유, 97절).

대상 범주(좁게): 실(rooms = space)·벽(walls = wall)·문(doors = door)·바닥(floors = 용도가 지붕·기초·패드가 아닌 slab). 요소 하나가 가리키는 키는 일람표마다 하나다.
열은 요소의 속성셋.속성이다(IFC 속성이라 키로 정해진 값은 일반 속성 그대로 IFC 에 나간다: 예 실의 Pset_SpaceCoveringRequirements.FloorCovering).
열 형식: text(문자 32자 이하)·number(유한 수, 정수 또는 소수 여섯째 자리)·bool. 값이 None 이면 빈칸: 지정된 요소에서 그 속성은 없다.

규칙: 키가 지정된 요소의 그 열 속성은 키 행의 값으로 정해진다. 키 행을 바꾸거나 키를 지정하는 명령은 같은 트랜잭션에서 기존 속성 쓰기 경로(pset.set·pset.delete)로
요소를 갱신하고(하나라도 실패하면 전체가 되돌아간다), 다른 편집이 그 속성을 바꾸면 명령 직후 훅(enforce)이 KEYSCHED_BOUND 로 거절한다. history.*·merge.*·ifc.* 는
이미 일관된 상태를 되살리거나 합치는 명령이라 점검하지 않는다(그 뒤 어긋남은 schedule.key.list 가 differs 로 알리고 schedule.key.sync 가 다시 맞춘다).
"""
from __future__ import annotations

import json
import re
from math import isfinite

from dobim_core.errors import DobimError

CATEGORIES = {"rooms": "space", "walls": "wall", "doors": "door", "floors": "slab"}   # 대상 범주 -> 요소 종류
COL_TYPES = ("text", "number", "bool")
NAME_MAX = 40            # 일람표 이름
KEY_MAX = 24             # 키 이름·키 열 이름·열 이름
TEXT_MAX = 32            # 문자 값
COLS_MAX = 6             # 열 수 상한
ROWS_MAX = 24            # 키 행 수 상한
ASSIGN_MAX = 300         # 일람표 하나에 키를 지정할 수 있는 요소 수(정의 텍스트 16KB 상한 안에 든다: 시험이 한글 최대 길이 행으로 확인)
KEYSCHEDS_MAX = 20       # 키 일람표 수 상한
PARAMS_CHARS_MAX = 16000  # 정의 JSON(한글 등은 \uXXXX 6자) 길이 상한: IFC 정의 텍스트 상한(viewdefs.MAX_DEF_CHARS 16384)에서 감싸는 필드(검사값·종류)를 뺀 값. 요소 수·행 수 상한과 별개로 총 크기가 먼저 걸릴 수 있다
NUM_MAX = 1e9
ID_RE = re.compile(r"^[0-9A-Za-z_$]{22}$")
PSET_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,39}$")
PSET_RESERVED = frozenset({"DoBIM_Intent", "DoBIM_Defs"})   # 코어가 소유한 예약 속성셋
SKIP_PREFIX = ("history.", "merge.", "ifc.")   # 훅을 건너뛰는 명령(이미 일관된 상태를 되살리거나 합친다). schedule.key.* 도 훅을 지난다
KEYS_REQUIRED = ("name", "category", "key_field", "columns", "rows")
KEYS_OPTIONAL = ("assign",)
_MISSING = object()


# ================================================================ 이름·값
def text_ok(s, lo: int, hi: int) -> bool:
    """길이 lo..hi, 앞뒤 공백·제어 문자·홑서로게이트 없음(이름·키·열 이름·문자 값 공통)."""
    return (isinstance(s, str) and lo <= len(s) <= hi and s == s.strip()
            and not any(ord(c) < 0x20 or 0x7F <= ord(c) < 0xA0 or 0xD800 <= ord(c) <= 0xDFFF for c in s))


def name_ok(s) -> bool:
    return text_ok(s, 1, NAME_MAX)


def key_ok(s) -> bool:
    return text_ok(s, 1, KEY_MAX)


def norm_num(x):
    """수 값의 저장 형태: 정수는 그대로, 소수는 여섯째 자리 반올림(-0.0 은 0.0)."""
    return x if type(x) is int else round(float(x), 6) + 0.0


def value_ok(t, v) -> bool:
    """저장 형태의 값인가(None 은 빈칸이라 호출 쪽이 먼저 거른다)."""
    if t == "text":
        return text_ok(v, 1, TEXT_MAX)
    if t == "number":
        if type(v) is int:
            return abs(v) <= NUM_MAX
        return type(v) is float and isfinite(v) and abs(v) <= NUM_MAX and norm_num(v) == v
    return t == "bool" and type(v) is bool


def coerce(t, v, what="값"):
    """입력 v 를 열 형식 t 의 저장 형태로 바꾼다. 맞지 않으면 CONSTRAINT."""
    ok = False
    out = v
    if t == "text":
        ok = text_ok(v, 1, TEXT_MAX)
    elif t == "number":
        ok = type(v) in (int, float) and isfinite(v) and abs(v) <= NUM_MAX
        out = norm_num(v) if ok else v
    elif t == "bool":
        ok = type(v) is bool
    if not ok:
        raise DobimError("CONSTRAINT", f"{what} {str(v)[:40]!r} 은 열 형식 {t} 에 맞지 않는다", path="/values",
                         hint={"text": f"문자 1~{TEXT_MAX}자(앞뒤 공백·제어 문자 없음). 빈칸은 clear 로", "number": "유한한 수(±1e9 이내)", "bool": "참·거짓"}.get(t))
    return out


def same(a, b) -> bool:
    """속성값 비교: 값과 형이 모두 같다(1 과 True, 1 과 1.0 은 다르다: IFC 속성 형식이 다르다)."""
    return type(a) is type(b) and a == b


def in_category(row: dict, cat: str) -> bool:
    """요소 행이 대상 범주에 드는가(schedules.category_of 와 같은 판정: 시험이 고정한다)."""
    kind = CATEGORIES[cat]
    if row["kind"] != kind:
        return False
    return row["params"].get("use") not in ("roof", "foundation", "pad") if kind == "slab" else True


# ================================================================ 행 검사 (kinds 가 부른다)
def _col_ok(c) -> bool:
    return (isinstance(c, dict) and set(c) == {"name", "pset", "prop", "type"} and key_ok(c["name"]) and isinstance(c["pset"], str) and bool(PSET_RE.match(c["pset"]))
            and c["pset"] not in PSET_RESERVED and isinstance(c["prop"], str) and bool(PSET_RE.match(c["prop"])) and c["prop"] != "id" and c["type"] in COL_TYPES)


def params_error(p) -> str | None:
    """keysched 행 params 의 문제(없으면 None). 요소 참조(assign)가 가리키는 요소의 종류는 행 하나로는 알 수 없어 가져오기·명령이 본다."""
    if not isinstance(p, dict) or not set(KEYS_REQUIRED) <= set(p) or not set(p) <= set(KEYS_REQUIRED) | set(KEYS_OPTIONAL):
        return "keysched 의 파라미터 이름이 다르다"
    if not name_ok(p["name"]):
        return "keysched.name 값이 올바르지 않다"
    if p["category"] not in CATEGORIES:
        return "keysched.category 값이 올바르지 않다"
    if not key_ok(p["key_field"]):
        return "keysched.key_field 값이 올바르지 않다"
    cols = p["columns"]
    if not (isinstance(cols, list) and 1 <= len(cols) <= COLS_MAX and all(_col_ok(c) for c in cols)):
        return "keysched.columns 값이 올바르지 않다"
    if len({c["name"] for c in cols}) != len(cols) or len({(c["pset"], c["prop"]) for c in cols}) != len(cols) or p["key_field"] in {c["name"] for c in cols}:
        return "keysched.columns 의 열 이름·속성이 겹치거나 키 열 이름과 같다"
    rows = p["rows"]
    if not (isinstance(rows, list) and len(rows) <= ROWS_MAX and all(isinstance(r, dict) and set(r) == {"key", "values"} and key_ok(r["key"]) for r in rows)):
        return "keysched.rows 값이 올바르지 않다"
    keys = [r["key"] for r in rows]
    if keys != sorted(set(keys)):
        return "keysched.rows 는 키 순이고 키가 겹치면 안 된다"
    for r in rows:
        v = r["values"]
        if not (isinstance(v, list) and len(v) == len(cols) and all(x is None or value_ok(c["type"], x) for x, c in zip(v, cols))):
            return "keysched.rows 의 값이 열과 맞지 않는다"
    if "assign" in p:
        a = p["assign"]
        if not (isinstance(a, dict) and a and all(k in keys for k in a)):
            return "keysched.assign 값이 올바르지 않다"
        flat = []
        for k in sorted(a):
            ids = a[k]
            if not (isinstance(ids, list) and ids and ids == sorted(set(ids)) and all(isinstance(x, str) and ID_RE.match(x) for x in ids)):
                return "keysched.assign 값이 올바르지 않다"
            flat += ids
        if len(flat) > ASSIGN_MAX or len(flat) != len(set(flat)):
            return "keysched.assign 의 요소가 너무 많거나 한 요소가 키 둘에 지정돼 있다"
    if len(json.dumps(p, sort_keys=True, separators=(",", ":"), allow_nan=False)) > PARAMS_CHARS_MAX:   # IFC 정의 텍스트 상한: 왕복할 수 있는 크기만 만든다(한글 값이 많으면 요소 수 상한 전에 걸린다)
        return f"keysched 정의가 너무 크다(JSON {PARAMS_CHARS_MAX}자 이하여야 한다: 키 행·열·지정 요소를 줄이거나 일람표를 나누세요)"
    return None


# ================================================================ 읽기 도움
def index_of(st) -> dict:
    """{이름: (id, params)}."""
    return {st.el[i]["params"]["name"]: (i, st.el[i]["params"]) for i in sorted(st.by_kind.get("keysched", ()))}


def row_of(p: dict, key: str):
    return next((r for r in p["rows"] if r["key"] == key), None)


def inverse(p: dict) -> dict:
    """{요소 id: 키}."""
    return {e: k for k, ids in p.get("assign", {}).items() for e in ids}


def col_values(p: dict, key: str) -> dict:
    """{열 이름: 값 또는 None}."""
    return {c["name"]: v for c, v in zip(p["columns"], row_of(p, key)["values"])}


def total_assigned(p: dict) -> int:
    return sum(len(v) for v in p.get("assign", {}).values())


def with_assign(p: dict, assign: dict) -> dict:
    """assign 을 바꾼 새 params(빈 키·빈 assign 은 키 자체를 뺀다)."""
    q = {k: v for k, v in p.items() if k != "assign"}
    a = {k: sorted(v) for k, v in sorted(assign.items()) if v}
    if a:
        q["assign"] = a
    return q


# ================================================================ 엔진 훅
def enforce(ctx, name: str) -> None:
    """엔진 훅: 명령 하나가 끝난 직후(키를 지정한 요소가 있는 프로젝트에서만). 그 명령이 쓴 속성 중 키가 정하는 요소·열의 값이 키 행의 값과 다르면 KEYSCHED_BOUND 로
    거절한다(트랜잭션이 되돌아가 아무것도 바뀌지 않는다). 같은 값을 다시 쓰는 편집은 통과한다."""
    if name.startswith(SKIP_PREFIX):
        return
    st = ctx.st
    touched: dict = {}
    for e in ctx.effects:
        if e[0] == "pset":   # ["pset", 요소, 속성셋, 속성, 옛 값, 새 값]
            touched[(e[1], e[2], e[3])] = e[5]
    if not touched:
        return
    eids = {k[0] for k in touched}
    for sid in sorted(st.ks):
        p = st.el[sid]["params"]
        for key, ids in sorted(p["assign"].items()):
            vals = None
            for eid in ids:
                if eid not in eids:
                    continue
                vals = vals if vals is not None else row_of(p, key)["values"]
                for c, exp in zip(p["columns"], vals):
                    got = touched.get((eid, c["pset"], c["prop"]), _MISSING)
                    if got is not _MISSING and not same(got, exp):
                        raise DobimError("KEYSCHED_BOUND", f"키 일람표 {p['name']} 의 키 {key} 가 정하는 {c['pset']}.{c['prop']} 는 직접 바꿀 수 없다: {eid}(키 값 {exp!r}, 편집 값 {got!r})",
                                         path="/id", hint="schedule.key.row.set 으로 키 행의 값을 바꾸거나, schedule.key.assign 의 key 를 null 로 해제한 뒤 바꾸세요",
                                         details={"schedule": p["name"], "key": key, "element": eid, "property": f"{c['pset']}.{c['prop']}", "value": exp, "attempted": got})


def unlink(ctx, eid: str) -> None:
    """요소를 지울 때 그 요소의 키 지정을 키 일람표에서 뺀다(같은 트랜잭션이라 실행 취소가 함께 되살린다). 지정이 없으면 아무것도 하지 않는다."""
    st = ctx.st
    for sid in sorted(st.ks):
        p = st.el[sid]["params"]
        if eid in inverse(p):
            ctx.put_el(sid, dict(st.el[sid], params=with_assign(p, {k: [x for x in ids if x != eid] for k, ids in p["assign"].items()})))
