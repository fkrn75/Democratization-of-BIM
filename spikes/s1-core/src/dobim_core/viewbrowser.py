# SPDX-License-Identifier: MPL-2.0
"""뷰 분류 속성·브라우저 조직의 순수 규칙 (W2 서른여섯 번째 PR, VIEW-18).

Revit 프로젝트 탐색기는 뷰를 "브라우저 조직" 규칙으로 묶고 정렬하고 거른다. 이 모듈이 그 규칙의 정본이다(그래프·도면·ifcopenshell 을 부르지 않는다:
kinds·viewdefs·병합·커맨드가 가볍게 쓴다).

뷰 분류 속성(뷰 params 의 선택 키 3개. 없으면 키 자체가 없다: 분류하지 않은 뷰의 저장 형식·해시는 그대로다)
  discipline     분야. 고정 목록 6개(DISCIPLINES). 근거: Revit 의 뷰 매개변수 "분야"(Discipline)의 기본 값 목록이 건축·구조·기계·전기·배관·조정이다.
                 한국어 이름은 건축·구조·기계·전기·배관·조정(설비는 기계+배관에 나뉜다). 저장 값은 영문 코드, 표시는 한국어
  subdiscipline  하위 분야. 자유 문자열(1~64자). Revit 은 이 값을 사용자가 정한다
  view_group     뷰 그룹. 자유 문자열(1~64자). Revit 의 사용자 매개변수 "View Group"에 해당한다
브라우저 조직(borg 행) = 이름 + 묶음 필드(최대 3단) + 정렬 필드·방향 + 필터 조건(AND, 최대 6개). 내장 조직 "전체" = 뷰 종류 -> 이름순(저장하지 않는다).
현재 조직은 borg 행의 current 키(참인 행이 현재, 없으면 내장 조직)다.
결정적 순서: 묶음 안 순서는 필드마다 고정(뷰 종류는 평면·반사 천장·면적·단면·입면·배치도·범례·제도 순, 분야는 목록 순, 레벨은 고도 순, 축척은 수 순,
나머지는 자연 정렬), 값이 없는 묶음은 맨 뒤. 정렬은 뷰 이름의 자연 정렬 -> id 로 동률을 깨고 그 위에 정렬 필드를 안정 정렬로 얹는다.
"""
from __future__ import annotations

import re

NAME_MAX = 64
DISCIPLINES = ("architectural", "structural", "mechanical", "electrical", "plumbing", "coordination")
DISCIPLINE_LABEL = {"architectural": "건축", "structural": "구조", "mechanical": "기계", "electrical": "전기", "plumbing": "배관", "coordination": "조정"}
CLASS_KEYS = ("discipline", "subdiscipline", "view_group")
KIND_ORDER = ("plan", "rcp", "area", "section", "elevation", "site", "legend", "drafting")
KIND_LABEL = {"plan": "평면", "rcp": "반사 천장 평면", "area": "면적 평면", "section": "단면", "elevation": "입면", "site": "배치도", "legend": "범례", "drafting": "제도 뷰"}

DEFAULT_NAME = "전체"                      # 내장 조직의 이름(예약: 사용자 조직은 이 이름을 못 쓴다)
GROUP_FIELDS = ("kind", "discipline", "subdiscipline", "view_group", "level", "scale", "template")
SORT_FIELDS = ("name", "level", "scale", "kind", "discipline")
FILTER_FIELDS = GROUP_FIELDS + ("name", "on_sheet")
FILTER_OPS = ("eq", "ne", "contains", "has", "missing")
SORT_DIRS = ("asc", "desc")
GROUPS_MAX = 3                             # 묶음 단수 상한(Revit 의 묶음 기준 3단과 같다)
FILTERS_MAX = 6
ORGS_MAX = 100
NONE_LABEL = "(없음)"
BORG_KEYS = frozenset({"name", "group_by", "sort_by", "sort_dir", "filters"})

DEFAULT_ORG = {"id": None, "name": DEFAULT_NAME, "builtin": True, "group_by": ["kind"], "sort_by": "name", "sort_dir": "asc", "filters": []}
_OPS_BY_FIELD = {"kind": ("eq", "ne"), "discipline": ("eq", "ne", "has", "missing"), "scale": ("eq", "ne"), "name": ("eq", "ne", "contains"), "on_sheet": ("eq",)}


def text_ok(v) -> bool:
    """분류 문자열·조직 이름·필터 값: 1~64자, NUL 없음."""
    return isinstance(v, str) and 1 <= len(v) <= NAME_MAX and "\x00" not in v


def discipline_ok(v) -> bool:
    return isinstance(v, str) and v in DISCIPLINES


# ---------------------------------------------------------------- 조직 파라미터 검사(kinds._borg_params 가 부른다)
def filter_error(f) -> str | None:
    """필터 조건 {field, op, value} 하나의 문제(없으면 None)."""
    if not isinstance(f, dict) or set(f) != {"field", "op", "value"}:
        return "필터 조건은 field·op·value 만 가진다"
    fld, op, val = f["field"], f["op"], f["value"]
    if not isinstance(fld, str) or fld not in FILTER_FIELDS:
        return f"필터 field 는 {', '.join(FILTER_FIELDS)} 중 하나다"
    if not isinstance(op, str) or op not in _OPS_BY_FIELD.get(fld, FILTER_OPS):
        return f"{fld} 필드의 연산은 {', '.join(_OPS_BY_FIELD.get(fld, FILTER_OPS))} 만 쓴다"
    if not isinstance(val, str) or "\x00" in val:
        return "필터 value 는 문자열이다"
    if op in ("has", "missing"):
        return None if val == "" else "has·missing 은 value 를 비운다"
    if not text_ok(val):
        return "필터 value 는 1~64자다"
    if fld == "kind" and val not in KIND_ORDER:
        return f"kind 값은 {', '.join(KIND_ORDER)} 중 하나다"
    if fld == "discipline" and val not in DISCIPLINES:
        return f"discipline 값은 {', '.join(DISCIPLINES)} 중 하나다"
    if fld == "scale" and not (val.isascii() and val.isdigit() and 1 <= int(val) <= 1000 and str(int(val)) == val):
        return "scale 값은 1~1000 의 정수 문자열이다"
    if fld == "on_sheet" and val not in ("true", "false"):
        return "on_sheet 값은 true 또는 false 다"
    return None


def org_error(p) -> str | None:
    """borg 행 params 의 문제(없으면 None). 키 집합은 정확히 BORG_KEYS(+ 선택 current)다."""
    if not isinstance(p, dict) or set(p) - {"current"} != BORG_KEYS:
        return "borg 의 파라미터 이름이 다르다"
    if not text_ok(p["name"]) or p["name"] == DEFAULT_NAME:
        return "borg.name 값이 올바르지 않다"
    g = p["group_by"]
    if not (isinstance(g, list) and len(g) <= GROUPS_MAX and all(isinstance(x, str) and x in GROUP_FIELDS for x in g) and len(set(g)) == len(g)):
        return "borg.group_by 값이 올바르지 않다"
    if not (isinstance(p["sort_by"], str) and p["sort_by"] in SORT_FIELDS) or not (isinstance(p["sort_dir"], str) and p["sort_dir"] in SORT_DIRS):
        return "borg.sort_by·sort_dir 값이 올바르지 않다"
    fl = p["filters"]
    if not (isinstance(fl, list) and len(fl) <= FILTERS_MAX):
        return "borg.filters 값이 올바르지 않다"
    for f in fl:
        if (why := filter_error(f)) is not None:
            return f"borg.filters: {why}"
    if "current" in p and p["current"] is not True:
        return "borg.current 값이 올바르지 않다"
    return None


# ---------------------------------------------------------------- 현재 조직
def orgs(st) -> list:
    """저장된 조직 id(정렬)."""
    return sorted(st.by_kind.get("borg", ()))


def current_id(st):
    """현재 조직 id(current 가 참인 행 중 id 가 가장 작은 것: 병합이 둘을 만들어도 결정적이다). 없으면 None(내장 조직)."""
    return next((o for o in orgs(st) if st.el[o]["params"].get("current")), None)


def org_view(st, oid) -> dict:
    """조직 하나의 사람용 모양(내장 조직은 oid=None)."""
    if oid is None:
        return {**DEFAULT_ORG, "group_by": list(DEFAULT_ORG["group_by"]), "filters": []}
    p = st.el[oid]["params"]
    return {"id": oid, "name": p["name"], "builtin": False, "group_by": list(p["group_by"]), "sort_by": p["sort_by"], "sort_dir": p["sort_dir"],
            "filters": [dict(f) for f in p["filters"]]}


# ---------------------------------------------------------------- 뷰 -> 필드 값
def kind_of(p: dict) -> str:
    """뷰 종류 코드(KIND_ORDER): 평면 뷰는 반사 천장·면적 평면을 따로 센다. 콜아웃·종속 뷰는 바탕 뷰와 같은 종류다."""
    if p["type"] == "plan":
        return "rcp" if p.get("rcp") else "area" if "area" in p else "plan"
    return p["type"]


def placed_views(st) -> frozenset:
    """시트에 올라간 뷰 id(시트 정의의 views 합집합: 시트 배치 정보에서 파생한다. 키 플랜 지정은 올린 것으로 세지 않는다)."""
    out: set = set()
    for s in st.by_kind.get("sheet", ()):
        out.update(st.el[s]["params"].get("views", ()))
    return frozenset(out)


def view_info(st, vid: str, placed) -> dict:
    """뷰 하나의 묶음·정렬·필터용 값. 없는 값은 None."""
    p = st.el[vid]["params"]
    lv = p.get("level")
    lr = st.el.get(lv) if lv else None
    tp = p.get("template")
    tr = st.el.get(tp) if tp else None
    return {"id": vid, "name": p["name"], "kind": kind_of(p), "scale": p["scale"],
            "discipline": p.get("discipline"), "subdiscipline": p.get("subdiscipline"), "view_group": p.get("view_group"),
            "level_id": lv if lr is not None else None, "level": (lr["params"].get("name") or lv) if lr is not None else None,
            "elevation": lr["params"].get("elevation") if lr is not None else None,
            "template_id": tp if tr is not None else None, "template": tr["params"].get("name") if tr is not None else None,
            "on_sheet": vid in placed,
            "dependent_of": p.get("dependent_of"), "parent": p.get("parent")}


def leaf_of(i: dict) -> dict:
    """트리 잎 하나의 응답 모양(값이 없는 선택 항목은 뺀다)."""
    out = {"id": i["id"], "name": i["name"], "kind": i["kind"], "scale": i["scale"], "on_sheet": i["on_sheet"]}
    for k in ("level", "discipline", "subdiscipline", "view_group", "template", "dependent_of", "parent"):
        if i[k] is not None:
            out[k] = i[k]
    return out


# ---------------------------------------------------------------- 정렬 도우미
_DIGITS = re.compile(r"([0-9]+)")


def natural(s: str) -> tuple:
    """자연 정렬 키: 숫자 덩어리는 수로, 나머지는 대소문자 무시로 비교한다("1F" < "2F" < "10F"). 마지막에 원문으로 동률을 깬다."""
    return tuple((0, int(t), "") if t[0] in "0123456789" else (1, 0, t.casefold()) for t in _DIGITS.split(s) if t != "") + ((2, 0, s),)


def _none_last(v, desc: bool = False):
    return (1, 0) if v is None else (0, -v if desc else v)


def _group_token(i: dict, field: str) -> tuple:
    """(묶음 순서 키, 키, 표시 이름). 값이 없으면 맨 뒤 묶음(키 "")."""
    if field == "kind":
        return ((0, KIND_ORDER.index(i["kind"])), i["kind"], KIND_LABEL[i["kind"]])
    if field == "scale":
        return ((0, i["scale"]), str(i["scale"]), f"1:{i['scale']}")
    if field == "discipline":
        d = i["discipline"]
        return ((1, 0), "", NONE_LABEL) if d is None else ((0, DISCIPLINES.index(d)), d, DISCIPLINE_LABEL[d])
    if field == "level":
        if i["level"] is None:
            return ((1, 0), "", NONE_LABEL)
        return ((0, _none_last(i["elevation"]), natural(i["level"])), i["level_id"], i["level"])
    if field == "template":
        if i["template"] is None:
            return ((1, 0), "", NONE_LABEL)
        return ((0, natural(i["template"])), i["template_id"], i["template"])
    v = i[field]   # subdiscipline·view_group
    return ((1, 0), "", NONE_LABEL) if v is None else ((0, natural(v)), v, v)


def _sort_val(i: dict, sort_by: str):
    """정렬 값(없으면 None: 값이 없는 뷰는 방향과 무관하게 맨 뒤다)."""
    if sort_by == "name":
        return natural(i["name"])
    if sort_by == "scale":
        return i["scale"]
    if sort_by == "kind":
        return KIND_ORDER.index(i["kind"])
    if sort_by == "discipline":
        return None if i["discipline"] is None else DISCIPLINES.index(i["discipline"])
    return i["elevation"] if i["level"] is not None else None   # level: 레벨 고도(레벨이 없는 뷰·고도를 모르는 외래 층은 맨 뒤)


def sort_views(infos: list, sort_by: str, sort_dir: str) -> list:
    """뷰 이름(자연 정렬)·id 로 동률을 깬 위에 정렬 필드를 안정 정렬로 얹는다(내림차순도 동률은 이름 오름차순). 값이 없는 뷰는 맨 뒤에 둔다."""
    base = sorted(infos, key=lambda i: (natural(i["name"]), i["id"]))
    vals = {i["id"]: _sort_val(i, sort_by) for i in base}
    have = [i for i in base if vals[i["id"]] is not None]
    miss = [i for i in base if vals[i["id"]] is None]
    return sorted(have, key=lambda i: vals[i["id"]], reverse=(sort_dir == "desc")) + miss


# ---------------------------------------------------------------- 필터
def _field_text(i: dict, field: str):
    if field == "on_sheet":
        return "true" if i["on_sheet"] else "false"
    if field == "scale":
        return str(i["scale"])
    return i[field]   # kind·discipline·subdiscipline·view_group·level·template·name


def matches(i: dict, f: dict) -> bool:
    v = _field_text(i, f["field"])
    op, want = f["op"], f["value"]
    if op == "has":
        return v is not None
    if op == "missing":
        return v is None
    if op == "eq":
        return v == want
    if op == "ne":
        return v != want
    return v is not None and want.casefold() in v.casefold()   # contains


# ---------------------------------------------------------------- 트리
def arrange(infos: list, group_by: list, sort_by: str, sort_dir: str) -> list:
    """뷰 정보를 묶음 규칙대로 정렬해 DFS 순서의 (경로, 잎) 목록으로 만든다. 경로 = [(키, 표시 이름, 묶음 전체 뷰 수), ...](묶음 단 수만큼)."""
    out: list = []

    def rec(items: list, depth: int, path: tuple):
        if depth == len(group_by):
            for i in sort_views(items, sort_by, sort_dir):
                out.append((list(path), i))
            return
        field = group_by[depth]
        groups: dict = {}
        for i in items:
            tok = _group_token(i, field)
            groups.setdefault((tok[1], tok[2]), (tok[0], []))[1].append(i)
        for (key, label), (order, members) in sorted(groups.items(), key=lambda kv: (kv[1][0], kv[0][0], kv[0][1])):
            rec(members, depth + 1, path + ((key, label, len(members)),))

    rec(infos, 0, ())
    return out


def nest(items: list) -> list:
    """arrange 의 (경로, 잎) 부분 목록을 묶음 노드 {key, label, count, children} 로 중첩한다. count 는 묶음 전체의 뷰 수(부분 목록이 아니다)."""
    root: list = []
    stack: list = []   # [(경로 요소, 자식 목록)]
    for path, leaf in items:
        n = 0
        while n < len(stack) and n < len(path) and stack[n][0] == path[n]:
            n += 1
        del stack[n:]
        kids = root if not stack else stack[-1][1]
        for pe in path[n:]:
            node = {"key": pe[0], "label": pe[1], "count": pe[2], "children": []}
            kids.append(node)
            stack.append((pe, node["children"]))
            kids = node["children"]
        kids.append(leaf)
    return root


def build(st, org: dict) -> tuple:
    """조직 규칙대로 뷰를 묶은 결과. (DFS 순서의 (경로, 잎 응답) 목록, 필터 전 뷰 수)."""
    placed = placed_views(st)
    infos = [view_info(st, v, placed) for v in sorted(st.by_kind.get("view", ()))]
    kept = [i for i in infos if all(matches(i, f) for f in org["filters"])]
    return [(p, leaf_of(i)) for p, i in arrange(kept, org["group_by"], org["sort_by"], org["sort_dir"])], len(infos)

# ---------------------------------------------------------------- 시트 쪽 조직(시트 번호 접두로 묶기)
SHEET_GROUPS = ("prefix", "none")


def sheet_prefix(number) -> str:
    """시트 번호의 접두: 첫 숫자 앞의 글자에서 끝의 구분자(공백·-·_·.)를 뗀 것("A-101" -> "A", "AR-A-201" -> "AR-A", "S201" -> "S"). 접두가 없으면 빈 글."""
    if not isinstance(number, str):
        return ""
    m = re.search(r"[0-9]", number)
    head = number if m is None else number[:m.start()]
    return head.strip().rstrip("-_. ").strip()


def sheet_build(st, group: str) -> tuple:
    """시트를 묶은 결과: (DFS 순서의 (경로, 잎) 목록, 시트 수). 잎 안은 시트 번호(자연 정렬) -> 이름 -> id 순, 묶음은 접두의 자연 정렬이고 접두가 없는 묶음은 맨 뒤다."""
    rows = []
    for sid in st.by_kind.get("sheet", ()):
        p = st.el[sid]["params"]
        rows.append({"id": sid, "number": p.get("sheet_number", ""), "name": p["name"], "views": len(p.get("views", ()))})
    rows.sort(key=lambda r: (natural(r["number"]), natural(r["name"]), r["id"]))
    if group == "none":
        return [([], r) for r in rows], len(rows)
    groups: dict = {}
    for r in rows:
        groups.setdefault(sheet_prefix(r["number"]), []).append(r)
    out: list = []
    for pre in sorted(groups, key=lambda k: (k == "", natural(k))):
        out += [([(pre, pre or NONE_LABEL, len(groups[pre]))], r) for r in groups[pre]]
    return out, len(rows)
