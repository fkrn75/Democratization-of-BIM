# SPDX-License-Identifier: MPL-2.0
"""치수 잠금·균등(EQ) 구속 (W2 서른일곱 번째 PR, ANN-05).

Revit 은 치수를 구속으로 쓴다: 자물쇠를 잠그면 두 참조 사이 거리가 고정되어 한쪽을 옮기면 다른 쪽이 따라 움직이고(구속 전파), 연속 치수의 EQ 는
구간들을 같은 길이로 유지한다. 이 모듈이 그 구속의 저장 규약·해석(풀이)을 맡는다. 순수 계산(위치·오차)과 엔진 훅(enforce)만 있고 파일·시각·난수는 없다.

저장(선택 키라서 쓰지 않으면 치수 행·저장 바이트·IFC 가 그대로다):
    dim.params.lock = {"d": 잠근 거리, "u": [ux, uy]}  평면: a 선 → b 선의 수직 거리 d(>= 0), u = a 에서 b 쪽을 가리키는 법선(방향 부호의 기억)
                      {"d": 잠근 높이차}                  높이: z(b) - z(a) (부호 있음)
    dim.params.eq   = "eq" | "value"                  연속(chain) 치수 묶음의 모든 칸에 같이 쓴다. 도면 글: "eq" = 칸 값 대신 EQ, "value" = 값 그대로

구속 대상 참조는 좁게 정한다(그 요소를 평행 이동하거나 높이를 바꾸는 명령이 이미 있는 것만): 벽 중심선·면(wall axis·face.left·face.right),
통심선(grid line), 참조 평면(refplane line), 레벨 높이(level elevation). 점 참조(벽 끝·문틀·기둥 중심)·다른 높이(슬래브·벽 top)·원·호 참조는 거절한다.

규칙(결정적): 이동 명령이 끝난 직후(engine.mutate) 그 명령이 바꾼 요소 = "고정"이다. 구속이 어긋났으면 다른 쪽 요소가 어긋난 양만큼 따라 움직인다(평행 이동).
    따라 움직인 요소도 고정이 되어 그 요소의 다른 구속으로 전파된다. 어긋났는데 양쪽이 모두 고정이면(사용자가 둘 다 바꿨거나, 이미 따라 움직인 요소에 닿았거나,
    순환이 맞지 않는다) 과구속이라 오류(DIM_CONSTRAINT)로 전체 편집을 거절한다(트랜잭션이 되돌아가 아무것도 바뀌지 않는다). 구속 처리 순서는 치수 id 순이라 같은 입력은 같은 결과다.
    EQ: 끝 참조는 고정, 가운데 참조의 요소가 어긋난 만큼 움직인다(가운데 참조의 요소를 직접 옮기면 그 편집은 거절).
    history.*·merge.*·ifc.* 는 이미 일관된 상태를 되살리는 명령이라 풀지 않는다.
"""
from __future__ import annotations

from math import isfinite

from dobim_core import annot as AN
from dobim_core import kinds as K
from dobim_core.errors import DobimError

TOL = 1e-6                                  # mm. 이보다 작은 어긋남은 만족으로 본다
OWNER_KINDS = ("wall", "grid", "refplane", "level")   # 구속이 움직일 수 있는 요소 종류
LOCK_ROLES = {"wall": ("axis", "face.left", "face.right"), "grid": ("line",), "refplane": ("line",), "level": ("elevation",)}
EQ_SHOWS = ("eq", "value")
SKIP_PREFIX = ("history.", "merge.", "ifc.")   # 구속을 풀지 않는 명령(이미 일관된 상태를 되살리거나 합친다)
MAX_LISTED = 6                               # 경고에 싣는 따라 움직인 요소 수
assert EQ_SHOWS == K.DIM_EQ_SHOWS            # 가져오기 검사표(kinds)와 같아야 한다


# ================================================================ 참조·요소
def owner_of(ref):
    """구속할 수 있는 참조의 소유 요소 (종류, id). 구속할 수 없는 참조는 None."""
    p = AN.parse_ref(ref)
    if p is None:
        return None
    kind, eid, role = p
    return (kind, eid) if role in LOCK_ROLES.get(kind, ()) else None


def ref_problem(st, ref):
    """참조를 구속할 수 없는 이유(글). 구속할 수 있으면 None."""
    p = AN.parse_ref(ref)
    if p is None:
        return f"참조 문법이 올바르지 않다: {ref[:40]}"
    kind, eid, role = p
    if role not in LOCK_ROLES.get(kind, ()):
        return (f"{kind}:{role} 참조는 구속할 수 없다: 구속은 벽 중심선·면(axis·face.left·face.right), 통심선(line), 참조 평면(line), "
                "레벨 높이(elevation) 참조만 쓴다(점·다른 높이·원·호 참조는 지원하지 않는다)")
    row = st.el.get(eid)
    if row is None or row["kind"] != kind:
        return f"참조 대상이 없다: {kind}:{eid}"
    if "arc" in row["params"]:
        return "곡선(원호) 벽·통심선의 선은 구속할 수 없다"
    if row["origin"] != "authored":
        return f"외래(foreign)·분리된 요소는 구속할 수 없다(IFC 가 정본이라 코어가 옮기지 않는다): {kind}:{eid}"
    return None


def ref_owner_label(o) -> str:
    return f"{o[0]}:{o[1]}"


# ================================================================ 값
def lock_state(g, p):
    """잠근 치수 하나의 상태 (상태, 어긋남 e, 법선 n). 상태: ok | orphan(참조 대상이 없다) | skew(선이 평행하지 않다) | bad(참조 종류가 달라졌다).
    e = (지금 거리) - (잠근 거리) (평면은 잠글 때의 방향 u 쪽 부호를 따른 법선으로 잰 부호 있는 거리)."""
    lk = p["lock"]
    ra, rb = g.q(AN.ref_resolve, p["a"]), g.q(AN.ref_resolve, p["b"])
    if ra[0] == "orphan" or rb[0] == "orphan":
        return "orphan", 0.0, None
    if "u" not in lk:   # 높이 치수
        if ra[0] != "z" or rb[0] != "z":
            return "bad", 0.0, None
        return "ok", (rb[1] - ra[1]) - lk["d"], None
    if ra[0] != "line" or rb[0] != "line":
        return "bad", 0.0, None
    if abs(ra[3] * rb[4] - ra[4] * rb[3]) > AN.PARALLEL_EPS:
        return "skew", 0.0, None
    nx, ny = -ra[4], ra[3]
    if nx * lk["u"][0] + ny * lk["u"][1] < 0:   # 잠글 때 정한 쪽(a 에서 b 방향)과 같은 부호의 법선
        nx, ny = -nx, -ny
    return "ok", (rb[1] - ra[1]) * nx + (rb[2] - ra[2]) * ny - lk["d"], (nx, ny)


def lock_for(ra, rb):
    """두 참조 해석 결과에서 잠금 값을 만든다: ({"d", "u"?}, None) 또는 (None, 이유)."""
    if ra[0] == "orphan" or rb[0] == "orphan":
        return None, "참조를 풀 수 없다"
    if ra[0] == "z" and rb[0] == "z":
        return {"d": rb[1] - ra[1]}, None
    if ra[0] != "line" or rb[0] != "line":
        return None, "선 참조 둘(또는 레벨 높이 둘)만 잠글 수 있다"
    if abs(ra[3] * rb[4] - ra[4] * rb[3]) > AN.PARALLEL_EPS:
        return None, "두 선이 평행하지 않다"
    nx, ny = -ra[4], ra[3]
    v = (rb[1] - ra[1]) * nx + (rb[2] - ra[2]) * ny
    if v < 0:
        nx, ny, v = -nx, -ny, -v
    if not (isfinite(v) and isfinite(nx) and isfinite(ny)):
        return None, "거리가 유한하지 않다"
    return {"d": v, "u": [nx + 0.0, ny + 0.0]}, None


# ---------------------------------------------------------------- 균등
def eq_chain(st, gid):
    """균등을 켠 연속 치수 묶음의 칸 id 를 이어진 순서로. 끊겼거나(칸을 지웠다·다시 묶었다) 칸이 둘 미만이면 None."""
    cells = {d: st.el[d]["params"] for d in st.cons if st.el[d]["params"].get("group") == gid and "eq" in st.el[d]["params"]}
    return _order(cells)


def _order(cells):
    if len(cells) < 2:
        return None
    bs = {p["b"] for p in cells.values()}
    starts = [d for d, p in cells.items() if p["a"] not in bs]
    by_a = {}
    for d, p in cells.items():
        if p["a"] in by_a:
            return None
        by_a[p["a"]] = d
    if len(starts) != 1:
        return None
    chain, cur = [], starts[0]
    while cur is not None and len(chain) <= len(cells):
        chain.append(cur)
        cur = by_a.get(cells[cur]["b"])
    return chain if len(chain) == len(cells) else None


def chain_order(st, cells: list):
    """묶음의 칸 id 들을 이어진 순서로(연속 치수). 이어지지 않으면(기준선 치수 등) None."""
    return _order({d: st.el[d]["params"] for d in cells})


def chain_refs(st, chain):
    ps = [st.el[d]["params"] for d in chain]
    return [ps[0]["a"]] + [p["b"] for p in ps]


def eq_u(st, chain):
    """균등 묶음의 재는 방향 u(평면) 또는 None(높이)."""
    p = st.el[chain[0]]["params"]
    return None if "along" not in p else p["along"]


def _pos(r, u):
    return r[1] if u is None else r[1] * u[0] + r[2] * u[1]


def eq_state(g, st, chain):
    """균등 묶음의 상태 (상태, [칸 가운데 참조 i 의 어긋남 e_i]). 상태: ok | orphan | bad. e_i = 지금 위치 - 같은 간격 목표 위치."""
    refs = chain_refs(st, chain)
    u = eq_u(st, chain)
    rs = [g.q(AN.ref_resolve, r) for r in refs]
    if any(r[0] == "orphan" for r in rs):
        return "orphan", []
    if any(r[0] != ("z" if u is None else "line") for r in rs):
        return "bad", []
    s = [_pos(r, u) for r in rs]
    n = len(rs) - 1
    return "ok", [s[i] - (s[0] + i * (s[n] - s[0]) / n) for i in range(1, n)]


# ================================================================ 이동
def _shift(ctx, owner, vec):
    """요소 하나를 vec=(dx, dy, dz) 만큼 옮긴다: 벽·통심선·참조 평면은 평행 이동(dx, dy), 레벨은 높이 dz. 기존 이동 명령을 그대로 부른다."""
    from dobim_core import commands as C
    from dobim_core import commands_edit as CE
    from dobim_core import commands_refplane as CRP
    kind, eid = owner
    try:
        if kind == "wall":
            C.wall_move(ctx, C.WallMove(id=eid, dx=vec[0], dy=vec[1]))
        elif kind == "grid":
            C.grid_move(ctx, C.GridMove(id=eid, dx=vec[0], dy=vec[1]))
        elif kind == "refplane":
            CRP.refplane_move(ctx, CRP.RefPlaneMove(id=eid, dx=vec[0], dy=vec[1]))
        else:
            CE.level_set(ctx, CE.LevelSet(id=eid, elevation=ctx.st.el[eid]["params"]["elevation"] + vec[2]))
    except DobimError as ex:
        raise DobimError("DIM_CONSTRAINT", f"치수 구속을 지키려고 {ref_owner_label(owner)} 를 따라 옮길 수 없다: {ex.message}", path=ex.path,
                         hint="구속을 풀거나(annot.dim.unlock·annot.dim.eq.set on=false) 그 요소를 옮길 수 있게 한 뒤 다시 하세요",
                         details={"reason": "follower_blocked", "element": eid, "cause": ex.code}) from None


# ================================================================ 풀이
def changed_owners(effects) -> set:
    """명령이 바꾼 구속 대상 요소(행의 params 가 달라진 벽·통심선·참조 평면·레벨)."""
    out = set()
    for e in effects:
        if e[0] != "el" or e[2] is None or e[3] is None:
            continue
        k = e[3]["kind"]
        if k in OWNER_KINDS and e[2]["params"] != e[3]["params"]:
            out.add((k, e[1]))
    return out


class Solver:
    """구속 풀이. fixed = 이미 정해진(움직일 수 없는) 요소 집합. verify=True 면 움직여야 할 일이 생기면 오류(잠금을 걸 때의 점검)."""

    def __init__(self, ctx, fixed, verify=False):
        self.ctx = ctx
        self.st = ctx.st
        self.verify = verify
        self.fixed = set(fixed)
        self.moved: list = []        # 따라 움직인 요소(순서대로)
        self.cons = self._load()
        self.by_owner: dict = {}
        for i, c in enumerate(self.cons):
            for o in c["owners"]:
                self.by_owner.setdefault(o, []).append(i)
        self._g = None

    # ---- 구속 목록(치수 id 순: 결정적)
    def _load(self):
        st = self.st
        out = []
        for d in sorted(x for x in st.cons if "lock" in st.el[x]["params"]):
            p = st.el[d]["params"]
            owners = [owner_of(p["a"]), owner_of(p["b"])]
            if None in owners:
                continue   # 바뀐 정의(가져온 파일)로 구속할 수 없는 참조가 된 잠금: 건너뛴다(constraint.list 가 unsupported 로 알린다)
            out.append({"t": "lock", "id": d, "owners": owners})
        for gid in sorted({st.el[x]["params"]["group"] for x in st.cons if "eq" in st.el[x]["params"]}):
            chain = eq_chain(st, gid)
            if chain is None:
                continue   # 끊긴 묶음: 풀지 않는다
            owners = [owner_of(r) for r in chain_refs(st, chain)]
            if None in owners:
                continue
            out.append({"t": "eq", "id": gid, "chain": chain, "owners": owners})
        return out

    def graph(self):
        if self._g is None:
            self._g = self.ctx.fresh()   # 지금 메모리 상태를 직접 읽는 기준 그래프(앞 이동의 효과가 보인다)
        return self._g

    # ---- 오류
    def _fail(self, msg, reason, con, **details):
        label = self.st.el[con["id"]]["params"].get("name", con["id"]) if con["t"] == "lock" else con["id"]
        raise DobimError("DIM_CONSTRAINT", f"{msg}: {'잠근 치수' if con['t'] == 'lock' else '균등 치수 묶음'} {label}({con['id']})",
                         hint="구속을 어기는 편집이라 거절했다. 구속을 풀거나(annot.dim.unlock·annot.dim.eq.set on=false) 구속에 맞게 편집하세요",
                         details={"reason": reason, "constraint": con["id"], "kind": con["t"], **details})

    def _move(self, con, owner, vec, why):
        if self.verify:
            self._fail("잠금을 걸기 전에 이미 구속이 어긋나 있다", "violated", con, element=owner[1])
        _shift(self.ctx, owner, vec)
        self.fixed.add(owner)
        self.moved.append(owner)
        self._g = None
        return owner

    # ---- 구속 하나
    def apply(self, con):
        """구속 하나를 맞춘다. 요소를 움직였으면 그 요소, 이미 맞거나 풀 수 없는 상태(고아)면 None."""
        if con["t"] == "lock":
            return self._lock(con)
        return self._eq(con)

    def _lock(self, con):
        p = self.st.el[con["id"]]["params"]
        status, e, n = lock_state(self.graph(), p)
        if status == "orphan":
            return None
        if status != "ok":
            self._fail("평행하지 않거나 참조 종류가 달라져 거리를 지킬 수 없다", "skew" if status == "skew" else "bad_ref", con)
        if abs(e) <= TOL:
            return None
        if self.verify:
            self._fail("잠금을 걸기 전에 이미 구속이 어긋나 있다", "violated", con, error_mm=round(e, 6))
        oa, ob = con["owners"]
        fa, fb = oa in self.fixed, ob in self.fixed
        if fa and fb:
            self._fail("양쪽 참조 요소가 모두 이미 정해져 거리를 지킬 수 없다(과구속)", "overconstrained", con, error_mm=round(e, 6),
                       elements=[oa[1], ob[1]])
        if fb:   # b 쪽이 고정: a 를 옮긴다(a 의 선이 +e 만큼 움직여야 b - a 가 d 가 된다)
            sgn, owner = 1.0, oa
        else:    # a 가 고정(또는 첫 동기 대상): b 를 -e 만큼
            sgn, owner = -1.0, ob
        vec = (sgn * e * n[0], sgn * e * n[1], 0.0) if n is not None else (0.0, 0.0, sgn * e)
        return self._move(con, owner, vec, "lock")

    def _eq(self, con):
        st = self.st
        status, errs = eq_state(self.graph(), st, con["chain"])
        if status == "orphan":
            return None
        if status != "ok":
            self._fail("참조 종류가 달라져 균등 간격을 지킬 수 없다", "bad_ref", con)
        u = eq_u(st, con["chain"])
        for i, e in enumerate(errs, start=1):   # 가운데 참조를 앞에서부터 하나씩: 하나 움직이면 다음 판에서 다시 본다
            if abs(e) <= TOL:
                continue
            if self.verify:
                self._fail("균등을 걸기 전에 이미 구속이 어긋나 있다", "violated", con, error_mm=round(e, 6))
            o = con["owners"][i]
            if o in self.fixed:
                self._fail("균등 구속된 가운데 참조의 요소를 직접 옮길 수 없다(또는 이미 다른 구속이 정했다)", "overconstrained", con, error_mm=round(e, 6), element=o[1])
            vec = (-e * u[0], -e * u[1], 0.0) if u is not None else (0.0, 0.0, -e)
            return self._move(con, o, vec, "eq")
        return None

    def run(self):
        dirty = {o for o in self.fixed if o in self.by_owner}
        passes, limit = 0, len(self.by_owner) + 2
        while dirty:
            passes += 1
            if passes > limit:   # 요소마다 많아야 한 번 움직이므로 이 횟수를 넘으면 안 된다(방어: 결정적 종료)
                raise DobimError("DIM_CONSTRAINT", "치수 구속이 수렴하지 않는다(순환)", details={"reason": "cycle"},
                                 hint="구속을 풀어 순환을 끊으세요")
            nxt = set()
            for i in sorted({i for o in dirty for i in self.by_owner[o]}):
                o = self.apply(self.cons[i])
                if o is not None:
                    nxt.add(o)
            dirty = nxt
        self._final()
        return self.moved

    def _final(self):
        """마무리 점검: 고정·이동된 요소가 닿는 구속이 모두 만족인지 다시 본다(풀이가 놓친 어긋남이 있으면 편집을 거절한다)."""
        todo = sorted({i for o in self.fixed if o in self.by_owner for i in self.by_owner[o]})
        g = self.graph()
        for i in todo:
            c = self.cons[i]
            if c["t"] == "lock":
                status, e, _ = lock_state(g, self.st.el[c["id"]]["params"])
                if status == "ok" and abs(e) > TOL:
                    self._fail("구속이 풀리지 않는다", "violated", c, error_mm=round(e, 6))
            else:
                status, errs = eq_state(g, self.st, c["chain"])
                if status == "ok" and any(abs(e) > TOL for e in errs):
                    self._fail("구속이 풀리지 않는다", "violated", c, error_mm=round(max(errs, key=abs), 6))


def _phase_marks(g, edited):
    """따라 움직인 요소 o 의 위상·옵션 표시 판정 o -> 문자열(W2 여든다섯 번째 PR, baseline.md 144절). 구속은 위상·옵션과 무관하게 지켜지므로(143.3) 철거·다른 옵션 요소도 따라 움직인다:
    사용자가 편집한 요소(edited)와 위상·옵션 속성이 다른 요소에는 그 속성을 표시해 알린다(예: `(철거 신설)`·`(옵션 배치/A안)`). 속성이 없는 요소나 편집한 요소와 같은 속성이면 빈 문자열이다.
    위상도 옵션도 쓰지 않은 프로젝트는 모든 표시가 빈 문자열이라 경고가 이전과 같다."""
    from dobim_core import dopts as DO
    from dobim_core import viewopt as OPV
    from dobim_core import viewphase as PHV
    pm = g.q(PHV.phase_eff)
    sets = g.q(OPV.option_sets)
    om = g.q(OPV.option_eff) if sets else {}
    if not pm and not om:
        return lambda o: ""

    def parts(o):
        out = []
        c, d = pm.get(o[1], (None, None))
        if c:
            out.append(f"생성 {c}")
        if d:
            out.append(f"철거 {d}")
        m = DO.membership(sets, om.get(o[1])) if om else None
        if m is not None:
            out.append(f"옵션 {m[0]}/{m[1]}")
        return tuple(out)
    base = {parts(o) for o in edited}

    def mark(o):
        p = parts(o)
        return f"({'·'.join(p)})" if p and p not in base else ""
    return mark


def enforce(ctx, name: str) -> None:
    """엔진 훅: 명령 하나가 끝난 직후 호출한다(구속이 있는 프로젝트에서만). 그 명령이 바꾼 요소에 닿은 구속을 맞춘다."""
    if name.startswith(SKIP_PREFIX):
        return
    user = changed_owners(ctx.effects)
    if not user:
        return
    sv = Solver(ctx, user)
    if not any(o in sv.by_owner for o in user):
        return
    moved = sv.run()
    if moved:
        mark = _phase_marks(sv.graph(), user)
        shown = ", ".join(ref_owner_label(o) + mark(o) for o in moved[:MAX_LISTED]) + (f" 외 {len(moved) - MAX_LISTED}개" if len(moved) > MAX_LISTED else "")
        ctx.warn(f"치수 구속에 따라 {len(moved)}개 요소를 함께 옮겼다: {shown}")


def verify(ctx, owners) -> None:
    """잠금·균등을 걸기 전 점검: 그 요소들에 닿은 구속이 지금 모두 만족인지 본다(어긋나 있으면 DIM_CONSTRAINT)."""
    Solver(ctx, set(owners), verify=True).run()
