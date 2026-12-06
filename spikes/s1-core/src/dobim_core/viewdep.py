# SPDX-License-Identifier: MPL-2.0
"""뷰 복제·종속 뷰·맞춤선의 순수 규칙과 커맨드 공용 도우미 (W2 서른 번째 PR, VIEW-19).

이 모듈은 그래프·도면 모듈을 import 하지 않는다(병합·가져오기·커맨드가 가볍게 쓴다). 그래프 질의(종속 뷰가 보여 줄 부모 주석, 맞춤선 선분)는
viewdep_q.py 에 있다. ifcopenshell 을 import 하지 않는다.

종속 뷰(dependent_of) = 부모 뷰 id 를 가지는 뷰. 부모의 설정(종류·레벨·축척·가시성·필터·템플릿·뷰 범위·절단선·방위·맞춤선 …)은 종속 뷰 행에
**복사본으로 들고 있고**(그래서 도면·장면·시트·내보내기·IFC 정의 왕복이 종속 뷰를 보통 뷰처럼 다룬다) 부모를 고치는 커맨드가 같은 트랜잭션에서 복사본을 다시
맞춘다(sync). 종속 뷰가 자기 값으로 가지는 것은 이름과 자르기(crop)뿐이다. 읽을 때마다 부모를 찾아가는 방식은 뷰 행을 읽는 곳이 수십 곳이라 빠뜨리면 조용히
어긋나서 택하지 않았다(뷰 템플릿의 vg·filters 만 읽을 때 따라가고 축척은 복사하는 기존 규약과 같은 뿌리다).
"""
from __future__ import annotations

import copy
import re
from math import hypot

NOT_INHERITED = frozenset({"name", "crop", "dependent_of", "parent"})   # 종속 뷰가 자기 값으로 갖는 키(+ 부모 id 키들)
DEPENDENTS_MAX = 50                                                      # 부모 하나에 달 수 있는 종속 뷰 수
EPS = 1e-6
COPY_WORD, DEP_WORD = "사본", "종속"
MODES = ("plain", "detailing", "dependent")

# 뷰 종류별 복제 허용표(baseline.md 89.2 와 같다). 키 = 뷰 구분, 값 = 거절하는 모드 -> 이유(없으면 허용)
_KIND_NO_DEPENDENT = {
    "legend": "범례 뷰는 모델을 자르지 않아 자르기 영역이 없다",
    "drafting": "제도 뷰는 모델이 없고 2D 작도가 전부라 부모 설정을 따라갈 것이 없다",
}


def view_class(p: dict) -> str:
    """뷰 구분(허용표의 행): dependent·callout·rcp·area·plan·section·elevation·site·legend·drafting."""
    if "dependent_of" in p:
        return "dependent"
    if "parent" in p:
        return "callout"
    if p["type"] == "plan":
        return "rcp" if p.get("rcp") else "area" if "area" in p else "plan"
    return p["type"]


def duplicate_error(p: dict, mode: str) -> str | None:
    """뷰 하나를 mode 로 복제해도 되는가(안 되면 이유 문장). 종속 뷰는 모든 모드를 거절한다(독립 뷰로 굳힌 뒤 복제한다)."""
    c = view_class(p)
    if c == "dependent":
        return "종속 뷰는 복제하지 않는다(부모 뷰를 복제하거나 view.dependent.detach 로 독립 뷰로 굳힌 뒤 복제한다)"
    if mode == "dependent":
        if c == "callout":
            return "콜아웃 뷰는 종속 복제하지 않는다(부모 뷰에 매인 부위 확대 뷰다. 콜아웃 뷰의 일반 복제는 가능)"
        if c in _KIND_NO_DEPENDENT:
            return _KIND_NO_DEPENDENT[c]
    return None


def dependents(st, pid) -> list:
    """뷰 pid 를 부모로 두는 종속 뷰 id(정렬)."""
    return sorted(v for v in st.by_kind.get("view", ()) if st.el[v]["params"].get("dependent_of") == pid)


def dependents_map(st) -> dict:
    """{부모 id: [종속 뷰 id(정렬)]}. 종속 뷰가 없으면 빈 dict."""
    out: dict = {}
    for v in sorted(st.by_kind.get("view", ())):
        pid = st.el[v]["params"].get("dependent_of")
        if pid is not None:
            out.setdefault(pid, []).append(v)
    return out


def inherited(pp: dict) -> dict:
    """부모 params 중 종속 뷰가 그대로 따르는 것(깊은 복사)."""
    return {k: copy.deepcopy(v) for k, v in pp.items() if k not in NOT_INHERITED}


def dependent_params(pp: dict, name: str, crop, pid: str) -> dict:
    """부모 params(pp) 위에 종속 뷰 자신의 이름·자르기·부모 id 를 얹은 종속 뷰 params."""
    return {**inherited(pp), "name": name, "crop": list(crop), "dependent_of": pid}


def sync(ctx, pid) -> list:
    """부모 뷰 pid 의 설정이 바뀐 뒤 종속 뷰들의 복사본을 다시 맞춘다. 바뀐 종속 뷰 id 를 돌려준다(없으면 빈 목록, 아무 효과도 없다)."""
    st = ctx.st
    r = st.el.get(pid)
    if r is None or r["kind"] != "view" or "dependent_of" in r["params"]:
        return []
    changed = []
    for d in dependents(st, pid):
        dr = st.el[d]
        new = dependent_params(r["params"], dr["params"]["name"], dr["params"]["crop"], pid)
        if new != dr["params"]:
            ctx.put_el(d, dict(dr, params=new))
            changed.append(d)
    return changed


def sync_many(ctx, ids) -> None:
    for v in sorted(set(ids)):
        sync(ctx, v)


# ---------------------------------------------------------------- 이름
_NAME_RE = {COPY_WORD: re.compile(rf"^(.*) {COPY_WORD} (\d+)$"), DEP_WORD: re.compile(rf"^(.*) {DEP_WORD} (\d+)$")}


def free_name(st, name: str, word: str) -> str:
    """'<이름> 사본 N'(종속은 '<이름> 종속 N') 중 겹치지 않는 가장 작은 N. 이미 '사본 N' 이 붙은 이름은 그 앞부분을 기준으로 삼는다."""
    m = _NAME_RE[word].match(name)
    base = m.group(1) if m else name
    taken = {st.el[v]["params"]["name"] for v in st.by_kind.get("view", ())}
    n = 1
    while True:
        suffix = f" {word} {n}"
        cand = base[: 64 - len(suffix)] + suffix
        if cand not in taken:
            return cand
        n += 1


# ---------------------------------------------------------------- 주석 복사
_AUTO = {"dim": "DIM-", "tag": "TAG-", "draft": "DR-"}


def _renamed(kind: str, name, old: str, new: str):
    """자동 이름(DIM-·TAG-·DR- + id 끝 6자)은 새 id 의 끝 6자로 바꾼다. 사용자가 준 이름은 그대로."""
    pre = _AUTO[kind]
    if isinstance(name, str) and name == f"{pre}{old[-6:]}":
        return f"{pre}{new[-6:]}"
    return name


def copy_annots(ctx, src: str, dst: str, only=None) -> dict:
    """뷰 src 에 속한 주석(치수·태그·2D 작도)을 새 id 로 복사해 뷰 dst 에 둔다. only 가 있으면 그 id 만. 개수 {"dim", "tag", "draft"} 를 돌려준다.
    연속·기준선 치수 묶음(group)은 복사본끼리 새 묶음이 된다. 참조(치수·태그의 대상)는 그대로 모델 요소를 가리킨다."""
    st = ctx.st
    ids = [a for a in sorted(ctx.rels_in("annot_of", src)) if st.el[a]["kind"] in _AUTO and (only is None or a in only)]
    newid = {a: ctx.new_id(st.el[a]["kind"]) for a in ids}
    counts = {"dim": 0, "tag": 0, "draft": 0}
    for a in ids:
        r = st.el[a]
        kind, nid = r["kind"], newid[a]
        p = copy.deepcopy(r["params"])
        p["view"] = dst
        p["name"] = _renamed(kind, p.get("name"), a, nid)
        if kind == "dim" and "group" in p:   # 묶음 id = 묶음 첫 치수의 id: 복사본의 첫 치수 id 로 옮긴다(묶음의 첫 치수가 복사 대상이 아니면 복사본 중 첫째)
            first = newid.get(p["group"]) or newid[min(i for i in ids if st.el[i]["params"].get("group") == p["group"])]
            p["group"] = first
        ctx.put_el(nid, dict(r, params=p))
        ctx.rel("annot_of", nid, dst, True)
        counts[kind] += 1
    return counts


def detach(ctx, did: str, with_annots: bool = True, with_links: bool = True) -> dict:
    """종속 뷰 did 를 독립 뷰로 굳힌다: dependent_of 키만 떼고 복사해 둔 설정·자르기는 그대로 둔다(도면이 갑자기 바뀌지 않는다: 뷰 템플릿을 뗄 때와 같은 규약).
    with_annots 면 지금 이 종속 뷰에 보이는 부모 주석(자르기 안에 걸린 치수·태그·2D 작도)을 새 id 로 복사해 이 뷰의 것으로 만든다. 복사한 개수를 돌려준다.
    with_links 면 이어받던 부모 CAD 링크(W2 쉰여섯 번째 PR, baseline.md 115절)를 배치 그대로 새 id 로 복사하되 clip 키를 둬 이 뷰의 자르기로 계속 자른다(분리 전후 보이는 것이 같다).
    부모에 링크가 있을 때만 결과에 "link" 키가 있다(없으면 이전과 같은 모양). 프로젝트 256개·뷰마다 32개 상한을 넘으면 아무것도 바꾸지 않고 CONSTRAINT."""
    st = ctx.st
    p = st.el[did]["params"]
    pid = p["dependent_of"]
    counts = {"dim": 0, "tag": 0, "draft": 0}
    if with_annots and st.el.get(pid) is not None:
        from dobim_core import viewdep_q as VQ   # 지연 import: 이 모듈은 그래프·도면 모듈을 부르지 않는 가벼운 모듈로 둔다
        g = ctx.fresh()
        seen = set(g.q(VQ.parent_annot_ids, did)) | set(g.q(VQ.parent_draft_ids, did))
        if seen:
            counts = copy_annots(ctx, pid, did, only=seen)
    if with_links and st.el.get(pid) is not None:
        from dobim_core import cadlink as CL   # 지연 import: 링크 모듈은 이 모듈을 import 한다(순환 방지)
        n = len(CL.copy_links(ctx, pid, did, clip=True, what="링크를 이어받아 복사하면"))
        if n:
            counts["link"] = n
    ctx.put_el(did, dict(st.el[did], params={k: v for k, v in p.items() if k != "dependent_of"}))
    return counts


# ---------------------------------------------------------------- 기하
def rect_hits(pts, crop) -> bool:
    """점들의 경계 상자가 자르기 사각형 [x1, y1, x2, y2] 와 겹치는가(맞닿으면 겹침)."""
    if not pts:
        return False
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs) <= crop[2] + EPS and max(xs) >= crop[0] - EPS and min(ys) <= crop[3] + EPS and max(ys) >= crop[1] - EPS


def clip_segment(p1, p2, rect):
    """선분 p1-p2 를 사각형 rect=[x1,y1,x2,y2] 로 자른 선분 (a, b) 또는 None(밖). rect 가 None 이면 그대로."""
    if rect is None:
        return (tuple(p1), tuple(p2))
    x0, y0, x1, y1 = p1[0], p1[1], p2[0], p2[1]
    dx, dy = x1 - x0, y1 - y0
    t0, t1 = 0.0, 1.0
    for pp, qq in ((-dx, x0 - rect[0]), (dx, rect[2] - x0), (-dy, y0 - rect[1]), (dy, rect[3] - y0)):
        if abs(pp) < 1e-12:
            if qq < -EPS:
                return None
            continue
        r = qq / pp
        if pp < 0:
            if r > t1:
                return None
            t0 = max(t0, r)
        else:
            if r < t0:
                return None
            t1 = min(t1, r)
    if t1 - t0 < 1e-12:
        return None
    return ((x0 + t0 * dx, y0 + t0 * dy), (x0 + t1 * dx, y0 + t1 * dy))


def _side(m, pt) -> float:
    """맞춤선 m 의 진행 방향 왼쪽이 +, 오른쪽이 -(선 위면 0 가까움). 외적을 선 길이로 나눈 부호 있는 거리(mm)."""
    (x0, y0), (x1, y1) = m["p1"], m["p2"]
    ln = hypot(x1 - x0, y1 - y0) or 1.0
    return ((x1 - x0) * (pt[1] - y0) - (y1 - y0) * (pt[0] - x0)) / ln


def _center(c):
    return ((c[0] + c[2]) / 2.0, (c[1] + c[3]) / 2.0)


def _touch(c, m) -> bool:
    e = [c[0] - 1.0, c[1] - 1.0, c[2] + 1.0, c[3] + 1.0]   # 맞닿은 이웃 자르기는 선 위에서 만난다: 1mm 여유
    return clip_segment(m["p1"], m["p2"], e) is not None


def neighbors(st, vid, m) -> list:
    """종속 뷰 vid 의 맞춤선 m 건너편 이웃 종속 뷰: 같은 부모의 종속 뷰 중 자르기 중심이 선 반대쪽에 있고 자르기가 선에 닿는 것(정렬). 부모 뷰·독립 뷰는 이웃이 없다."""
    p = st.el[vid]["params"]
    pid = p.get("dependent_of")
    if pid is None or not _touch(p["crop"], m):
        return []
    s0 = _side(m, _center(p["crop"]))
    out = []
    for d in dependents(st, pid):
        if d == vid:
            continue
        c = st.el[d]["params"]["crop"]
        if s0 * _side(m, _center(c)) < 0 and _touch(c, m):
            out.append(d)
    return out


def matchline_items(st, on_views, refs) -> list:
    """시트에 올린 종속 뷰의 맞춤선마다 건너편 이웃 뷰의 참조(상세 번호 / 시트 번호): [{view, label, seg, refs}]. 참조가 없으면 빠진다(뷰 안의 선·이름은 뷰가 이미 그린다)."""
    out = []
    for v in sorted(on_views):
        r = st.el.get(v)
        if r is None or r["kind"] != "view" or "dependent_of" not in r["params"]:
            continue
        for m in r["params"].get("matchlines", ()):
            rf = [list(refs[n]) for n in neighbors(st, v, m) if n in refs]
            seg = clip_segment(m["p1"], m["p2"], r["params"]["crop"])
            if rf and seg is not None:
                out.append({"view": v, "label": m["label"], "seg": [seg[0][0], seg[0][1], seg[1][0], seg[1][1]], "refs": rf})
    return out
