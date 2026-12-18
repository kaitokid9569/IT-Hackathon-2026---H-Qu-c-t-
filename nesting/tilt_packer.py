"""Bộ xếp dự phòng cho mảnh chỉ vừa tấm vải khi xoay xiên (tilted fit).

Vấn đề: lõi `sparrow` giải chuỗi bài toán xếp dải (strip packing) bằng cách thu ngắn chiều dài dải, nên luôn kéo
mảnh dài về nằm ngang; đường dự phòng `C1` chỉ dùng tập góc rời rạc. Một mảnh không vừa `L × W` ở bất kỳ góc
`0/90/180/270°` hay góc MRR nào (ví dụ thanh `6100 × 5 mm` trên tấm `6000 × 1500 mm`, chỉ vừa khi nghiêng ~10,4°)
khiến cả hai engine trả `n = 0` dù bài toán có nghiệm.

Cách làm (thuần Python + Shapely, không phụ thuộc `spyrrow`):

1. Với mỗi loại mảnh, quét góc `0–360°` bước 0,25° và chia đôi tại biên vừa/không vừa để lấy góc sát biên chính xác.
   Giữ vài góc tiêu biểu: hộp bao thấp nhất, thấp nhất ở họ góc đối xứng gương, hẹp nhất, nhỏ nhất.
2. Xếp tham lam theo từng bộ. Mỗi mảnh: sinh điểm xuất phát bằng cách "đẩy" mảnh ra khỏi các mảnh vừa đặt theo
   hướng `+y` / `+x` (tìm theo cấp số nhân rồi chia đôi tới khi đủ khe), cộng bốn góc tấm vải; sau đó trượt
   xuống dưới rồi sang trái hết mức (bottom-left, bước nhảy giảm dần). Bộ nào thiếu mảnh thì gỡ ra và dừng.
3. Khe giữa hai mảnh đo bằng khoảng cách Euclid chính xác của Shapely, chừa thêm `SAFE = 1e-4 mm`.
   Hình tròn được biểu diễn bằng tâm + bán kính (khoảng cách = khoảng cách tới tâm − bán kính), không xấp xỉ đa giác.
4. Thử vài biến thể thứ tự góc trong ngân sách thời gian, giữ kết quả nhiều bộ nhất, lượng tử hóa 9 chữ số thập phân
   và chỉ trả lời giải đã qua `validator.check()`.
"""
from __future__ import annotations

import json
import math
import time

import numpy as np
import shapely
from shapely.geometry import Point, Polygon

import validator

GAP = validator.GAP
SAFE = 1e-4          # biên an toàn cộng thêm vào khe dao (mm)
WALL = 1e-7          # biên trong mép tấm (mm); chạm mép được phép nhưng chừa sai số làm tròn
ANG_STEP = 0.25      # bước quét góc (độ)
MAX_PLACEMENTS = 20000
MAX_JSON_BYTES = 32 * 1024 * 1024


# ---------------------------------------------------------------- phát hiện ca cần nghiêng

def _mrr_deg(verts):
    try:
        c = list(Polygon(verts - verts.mean(axis=0)).minimum_rotated_rectangle.exterior.coords)
        (x0, y0), (x1, y1) = c[0], c[1]
        if abs(x1 - x0) + abs(y1 - y0) < 1e-12:
            return 0.0
        return (-math.degrees(math.atan2(y1 - y0, x1 - x0))) % 90.0
    except Exception:
        return 0.0


def _bbox_at(verts, deg):
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    xs = c * verts[:, 0] - s * verts[:, 1]
    ys = s * verts[:, 0] + c * verts[:, 1]
    return float(xs.max() - xs.min()), float(ys.max() - ys.min())


def needs_tilted_fit(inp, w_margin=0.004):
    """True khi có đa giác không vừa `L × (W − w_margin)` ở mọi góc trong `{0, 90, 180, 270}` ∪ góc MRR.

    `w_margin = 0,004 mm` khớp phần trục W mà `sparrow` (chế độ `wall_reclaim`) không dùng được, để mọi mảnh
    mà lõi chính không đặt nổi theo góc vuông đều được chuyển sang bộ xếp này."""
    try:
        L, W = float(inp["L"]), float(inp["W"])
        for p in inp["pieces"]:
            if "radius" in p:
                continue
            v = np.asarray(p["vertices"], dtype=float)
            t = _mrr_deg(v)
            angs = {0.0, 90.0, 180.0, 270.0} | {(t + 90.0 * k) % 360.0 for k in range(4)}
            if not any(w <= L + 1e-6 and h <= W - w_margin + 1e-6 for w, h in (_bbox_at(v, d) for d in angs)):
                return True
    except Exception:
        return False
    return False


def proven_infeasible(inp, step_deg=0.01):
    """True khi chứng minh được có mảnh không vừa tấm ở bất kỳ góc nào, tức nghiệm tối ưu là `n = 0`.

    Chứng minh chặt: hộp bao xoay `w(θ), h(θ)` là hàm Lipschitz với hằng số không vượt đường kính `D` của mảnh.
    Nếu tồn tại góc vừa `θ*`, mẫu góc gần nhất cách `≤ step/2` có `w ≤ L + δ` và `h ≤ W + δ` với `δ = D·step/2`.
    Vậy không mẫu nào thỏa điều kiện nới `δ` thì không góc nào vừa. Hình tròn: `2r > min(L, W)`."""
    try:
        L, W = float(inp["L"]), float(inp["W"])
        degs = np.arange(0.0, 180.0, step_deg)  # hộp bao tuần hoàn chu kỳ 180°
        rad = np.radians(degs)
        c, s = np.cos(rad)[:, None], np.sin(rad)[:, None]
        for p in inp["pieces"]:
            if "radius" in p:
                if 2.0 * float(p["radius"]) > min(L, W):
                    return True
                continue
            v = np.asarray(p["vertices"], dtype=float)
            v = v - v.mean(axis=0)
            diam = float(np.sqrt(((v[:, None, :] - v[None, :, :]) ** 2).sum(-1)).max())
            delta = diam * math.radians(step_deg) * 0.5 * 1.01 + 1e-6
            xs = c * v[None, :, 0] - s * v[None, :, 1]
            ys = s * v[None, :, 0] + c * v[None, :, 1]
            w = xs.max(axis=1) - xs.min(axis=1)
            h = ys.max(axis=1) - ys.min(axis=1)
            if not np.any((w <= L + delta) & (h <= W + delta)):
                return True
    except Exception:
        return False
    return False


# ---------------------------------------------------------------- hình học mảnh

def _centroid(v):
    x, y = v[:, 0], v[:, 1]
    xn, yn = np.roll(x, -1), np.roll(y, -1)
    cr = x * yn - xn * y
    a = cr.sum() / 2.0
    if abs(a) < 1e-12:
        return v.mean(axis=0)
    return np.array([((x + xn) * cr).sum() / (6 * a), ((y + yn) * cr).sum() / (6 * a)])


def _fit_angles(vc, L, W):
    """Tập góc (độ) mà mảnh (đã dời về trọng tâm) vừa tấm, gồm cả góc biên chính xác."""
    degs = np.arange(0.0, 360.0, ANG_STEP)
    rad = np.radians(degs)
    c, s = np.cos(rad)[:, None], np.sin(rad)[:, None]
    xs = c * vc[None, :, 0] - s * vc[None, :, 1]
    ys = s * vc[None, :, 0] + c * vc[None, :, 1]
    w = xs.max(axis=1) - xs.min(axis=1)
    h = ys.max(axis=1) - ys.min(axis=1)
    # Chừa thêm 1e-6 mm để vị trí sát hai mép không bị sai số dấu phẩy động đẩy ra ngoài `[WALL, L − WALL]`
    lim_l, lim_w = L - 2 * WALL - 1e-6, W - 2 * WALL - 1e-6
    fit = (w <= lim_l) & (h <= lim_w)

    def fits(d):
        bw, bh = _bbox_at(vc, d)
        return bw <= lim_l and bh <= lim_w

    out = [float(d) for d in degs[fit]]
    n = len(degs)
    for i in range(n):
        j = (i + 1) % n
        if fit[i] == fit[j]:
            continue
        a = float(degs[i])
        b = float(degs[j]) if j else 360.0
        good, bad = (a, b) if fit[i] else (b, a)
        for _ in range(48):
            mid = 0.5 * (good + bad)
            if fits(mid):
                good = mid
            else:
                bad = mid
        out.append(good % 360.0)
    return out


def _pick_angles(vc, angs):
    """Chọn tối đa 4 góc tiêu biểu theo hình dạng hộp bao."""
    if not angs:
        return []
    rows = []
    for d in angs:
        w, h = _bbox_at(vc, d)
        fam = 0 if (d % 180.0) < 90.0 else 1  # hai họ góc đối xứng gương qua trục
        rows.append((d, w, h, fam))
    chosen = []

    def add(d):
        if all(abs(((d - e + 180.0) % 360.0) - 180.0) > 1e-7 for e in chosen):
            chosen.append(d)

    lowest = min(rows, key=lambda r: (r[2], r[1]))
    add(lowest[0])                                                  # thấp nhất
    other = [r for r in rows if r[3] != lowest[3]]
    if other:
        add(min(other, key=lambda r: (r[2], r[1]))[0])              # thấp nhất ở họ gương
    # Bản xoay 180° có cùng hộp bao nhưng mảnh không đối xứng (chữ L, rập quần) lồng vào nhau tốt hơn
    for d in list(chosen):
        add((d + 180.0) % 360.0)
    add(min(rows, key=lambda r: (r[1], r[2]))[0])                   # hẹp nhất
    add(min(rows, key=lambda r: (r[1] * r[2], r[2]))[0])            # hộp bao nhỏ nhất
    return chosen


class _Shape:
    """Một loại mảnh ở một góc cố định, tọa độ tương đối quanh trọng tâm."""

    __slots__ = ("pid", "r", "rv", "bb", "deg")

    def __init__(self, pid, vc=None, deg=0.0, r=0.0):
        self.pid, self.r, self.deg = pid, float(r), float(deg)
        if vc is None:  # hình tròn
            self.rv = None
            self.bb = np.array([-r, -r, r, r], dtype=float)
        else:
            a = math.radians(deg)
            rot = np.array([[math.cos(a), -math.sin(a)], [math.sin(a), math.cos(a)]])
            self.rv = vc @ rot.T
            self.bb = np.array([self.rv[:, 0].min(), self.rv[:, 1].min(), self.rv[:, 0].max(), self.rv[:, 1].max()])

    def geom(self, t):
        if self.rv is None:
            return Point(float(t[0]), float(t[1]))
        return Polygon(self.rv + t)


# ---------------------------------------------------------------- bộ xếp

class _Sheet:
    def __init__(self, L, W):
        self.L, self.W = float(L), float(W)
        self.geoms, self.radii, self.bbs, self.items = [], [], [], []
        self._ga = self._ra = self._ba = None

    def _arrays(self):
        if self._ga is None or len(self._ga) != len(self.geoms):
            self._ga = np.array(self.geoms, dtype=object)
            self._ra = np.array(self.radii, dtype=float)
            self._ba = np.array(self.bbs, dtype=float).reshape(-1, 4)
        return self._ga, self._ra, self._ba

    def feasible(self, shp, t):
        bb = shp.bb + (t[0], t[1], t[0], t[1])
        if bb[0] < WALL or bb[1] < WALL or bb[2] > self.L - WALL or bb[3] > self.W - WALL:
            return False
        if not self.geoms:
            return True
        need = GAP + SAFE
        ga, ra, ba = self._arrays()
        m = (ba[:, 0] < bb[2] + need) & (ba[:, 2] > bb[0] - need) & (ba[:, 1] < bb[3] + need) & (ba[:, 3] > bb[1] - need)
        if not m.any():
            return True
        g = shp.geom(t)
        d = shapely.distance(ga[m], g) - ra[m] - shp.r
        return bool(np.all(d >= need))

    def add(self, shp, t, set_id):
        self.geoms.append(shp.geom(t))
        self.radii.append(shp.r)
        self.bbs.append(shp.bb + (t[0], t[1], t[0], t[1]))
        self.items.append((set_id, shp, np.array(t, dtype=float)))

    def pop(self, k):
        for _ in range(k):
            self.geoms.pop(); self.radii.pop(); self.bbs.pop(); self.items.pop()


def _push(sheet, shp, start, d, deadline):
    """Từ `start` (có thể chồng lấn) đẩy theo hướng `d` tới vị trí khả thi đầu tiên (cấp số nhân rồi chia đôi)."""
    start = np.asarray(start, dtype=float)
    d = np.asarray(d, dtype=float)
    lo, s = 0.0, 0.5
    if sheet.feasible(shp, start):
        return start
    while True:
        if time.monotonic() > deadline:
            return None
        t = start + s * d
        bb = shp.bb + (t[0], t[1], t[0], t[1])
        if (d[1] > 0 and bb[3] > sheet.W) or (d[0] > 0 and bb[2] > sheet.L):
            return None
        if sheet.feasible(shp, t):
            hi = s
            break
        lo, s = s, s * 2.0
    for _ in range(24):
        if hi - lo < 1e-3:
            break
        mid = 0.5 * (lo + hi)
        if sheet.feasible(shp, start + mid * d):
            hi = mid
        else:
            lo = mid
    return start + hi * d


def _compact(sheet, shp, t, dirs, deadline):
    """Trượt hết mức theo từng hướng (bước giảm dần), lặp tới khi đứng yên."""
    t = np.asarray(t, dtype=float).copy()
    for _ in range(4):
        moved = False
        for d in dirs:
            step = 256.0
            while step >= 0.004:
                if time.monotonic() > deadline:
                    return t
                cand = t + step * d
                if sheet.feasible(shp, cand):
                    t = cand
                    moved = True
                else:
                    step *= 0.5
        if not moved:
            break
    return t


DOWN, LEFT = np.array([0.0, -1.0]), np.array([-1.0, 0.0])


def _place_one(sheet, shapes, deadline, recent=10, top_k=3, dirs=(DOWN, LEFT)):
    """Tìm vị trí bottom-left tốt nhất cho một mảnh qua các góc trong `shapes`. Trả (shape, t) hoặc None."""
    starts = []
    anchors = [it[2] for it in sheet.items[-recent:]]
    for shp in shapes:
        corners = [
            (WALL - shp.bb[0], WALL - shp.bb[1]),
            (sheet.L - WALL - shp.bb[2], WALL - shp.bb[1]),
            (WALL - shp.bb[0], sheet.W - WALL - shp.bb[3]),
            (sheet.L - WALL - shp.bb[2], sheet.W - WALL - shp.bb[3]),
        ]
        for c in corners:
            c = np.array(c)
            if sheet.feasible(shp, c):
                starts.append((shp, c))
        for a in anchors:
            for d in ((0.0, 1.0), (1.0, 0.0)):
                p = _push(sheet, shp, a, d, deadline)
                if p is not None:
                    starts.append((shp, p))
        if time.monotonic() > deadline:
            break
    if not starts:
        return None

    def key(st):
        shp, t = st
        return (t[1] + 0.5 * (shp.bb[1] + shp.bb[3]), t[0])

    starts.sort(key=key)
    best = None
    for shp, t in starts[:top_k]:
        t2 = _compact(sheet, shp, t, dirs, deadline)
        cand = (shp, t2)
        if best is None or key(cand) < key(best):
            best = cand
    return best


def _materialize(inp, sheet, n_sets, cents):
    """Dựng JSON đầu ra theo đúng định dạng đề (đỉnh cùng thứ tự đầu vào; hình tròn chỉ có `center`)."""
    srcs = {p["id"]: p for p in inp["pieces"]}
    q9 = lambda x: float(f"{float(x):.9f}")
    placements = []
    for set_id, shp, t in sheet.items:
        if set_id > n_sets:
            continue
        p = srcs[shp.pid]
        if "radius" in p:
            placements.append({"set_id": int(set_id), "piece_id": shp.pid, "center": [q9(t[0]), q9(t[1])]})
        else:
            a = math.radians(shp.deg)
            ca, sa = math.cos(a), math.sin(a)
            g = cents[shp.pid]
            verts = []
            for x, y in p["vertices"]:
                dx, dy = float(x) - g[0], float(y) - g[1]
                verts.append([q9(ca * dx - sa * dy + t[0]), q9(sa * dx + ca * dy + t[1])])
            placements.append({"set_id": int(set_id), "piece_id": shp.pid, "vertices": verts})
    return {"placements": placements}


def _run_variant(inp, order, shape_lists, max_sets, deadline, dirs):
    sheet = _Sheet(inp["L"], inp["W"])
    n = 0
    while n < max_sets and time.monotonic() < deadline:
        sid = n + 1
        placed = 0
        ok = True
        for pid in order:
            res = _place_one(sheet, shape_lists[pid], deadline, dirs=dirs)
            if res is None:
                ok = False
                break
            sheet.add(res[0], res[1], sid)
            placed += 1
        if not ok:
            sheet.pop(placed)
            break
        n = sid
    return n, sheet


def _run_grouped(inp, type_order, shape_lists, n_target, deadline, dirs):
    """Đặt toàn bộ mảnh của `n_target` bộ, gom theo loại (loại khó trước cho mọi bộ). Trả sheet hoặc None.

    Cách xếp từng bộ một có thể khóa chỗ: mảnh nhỏ của bộ 1 nằm ngay trên mảnh lớn, chặn mảnh lớn của bộ 2.
    Gom theo loại để các mảnh lớn cùng góc xếp chồng song song trước, phần còn lại lấp sau."""
    sheet = _Sheet(inp["L"], inp["W"])
    qty = {p["id"]: int(p["quantity"]) for p in inp["pieces"]}
    for pid in type_order:
        for k in range(n_target * qty[pid]):
            if time.monotonic() > deadline:
                return None
            res = _place_one(sheet, shape_lists[pid], deadline, dirs=dirs)
            if res is None:
                return None
            sheet.add(res[0], res[1], k // qty[pid] + 1)
    return sheet


def solve(inp, deadline, spec=None, log=None):
    """Trả `dict(out, raw_json, n_strict, family, check)` hoặc `None` nếu không tìm được bộ nào hợp lệ."""
    spec = spec or validator.validate_input(inp)
    L, W = float(inp["L"]), float(inp["W"])
    cents, shape_lists, size = {}, {}, {}
    for p in inp["pieces"]:
        pid = p["id"]
        if "radius" in p:
            r = float(p["radius"])
            if 2 * r > min(L, W) - 2 * WALL:
                return None
            shape_lists[pid] = [_Shape(pid, r=r)]
            size[pid] = (0, 4 * r * r)
            continue
        v = np.asarray(p["vertices"], dtype=float)
        g = _centroid(v)
        cents[pid] = g
        vc = v - g
        angs = _pick_angles(vc, _fit_angles(vc, L, W))
        if not angs:
            return None  # mảnh không vừa tấm ở bất kỳ góc nào
        shape_lists[pid] = [_Shape(pid, vc, d) for d in angs]
        s0 = shape_lists[pid][0]
        tilted = not any(abs(((d + 45.0) % 90.0) - 45.0) < 1e-9 for d in angs)
        size[pid] = (1 if tilted else 0, float((s0.bb[2] - s0.bb[0]) * (s0.bb[3] - s0.bb[1])))
        if time.monotonic() > deadline:
            return None

    per_set = sum(int(p["quantity"]) for p in inp["pieces"])
    max_sets = min(int(validator.upper_bound(spec)), MAX_PLACEMENTS // max(1, per_set))
    if max_sets <= 0:
        return None
    # Mảnh cần nghiêng và mảnh lớn đặt trước trong mỗi bộ
    base_order = []
    for p in sorted(inp["pieces"], key=lambda p: size[p["id"]], reverse=True):
        base_order += [p["id"]] * int(p["quantity"])

    variants = [
        ("low_first", lambda lst: lst, (DOWN, LEFT)),
        ("mirror_first", lambda lst: (lst[1:2] + lst[:1] + lst[2:]) if len(lst) > 1 else lst, (DOWN, LEFT)),
        ("left_first", lambda lst: lst, (LEFT, DOWN)),
    ]
    best = None
    tried = []

    def consider(n, sheet):
        nonlocal best
        if n > 0 and (best is None or n > best[0]):
            best = (n, sheet)

    # 1) Xếp từng bộ một, biến thể mặc định: cho nhanh một nghiệm sàn
    name, reorder, dirs = variants[0]
    n0, sh0 = _run_variant(inp, base_order, shape_lists, max_sets, deadline, dirs)
    tried.append((name, n0))
    consider(n0, sh0)

    # 2) Gom theo loại với số bộ mục tiêu tăng dần (nhảy cấp số nhân, chia đôi khi trượt)
    type_order = []
    for pid in base_order:
        if pid not in type_order:
            type_order.append(pid)
    lo = best[0] if best else 0
    hi = max_sets + 1
    step = 1
    while lo + 1 < hi and time.monotonic() < deadline:
        n_try = min(hi - 1, lo + step)
        sh = _run_grouped(inp, type_order, shape_lists, n_try, deadline, (DOWN, LEFT))
        if sh is not None:
            tried.append(("grouped", n_try))
            consider(n_try, sh)
            lo = n_try
            step *= 2
        elif time.monotonic() < deadline:
            hi = n_try
            step = 1
    # 3) Các biến thể từng bộ còn lại nếu còn giờ
    for name, reorder, dirs in variants[1:]:
        if time.monotonic() > deadline or (best is not None and best[0] >= max_sets):
            break
        sl = {pid: reorder(list(lst)) for pid, lst in shape_lists.items()}
        n, sheet = _run_variant(inp, base_order, sl, max_sets, deadline, dirs)
        tried.append((name, n))
        consider(n, sheet)
    if log is not None:
        log.update(variants=tried, max_sets=max_sets)
    if best is None:
        return None
    n, sheet = best
    out = _materialize(inp, sheet, n, cents)
    rep = validator.check(inp, out, spec=spec, fast_fail=True)
    if not (rep["valid"] and rep["n_strict"] > 0):
        if log is not None:
            log.update(check_errors=rep.get("errors", [])[:3])
        return None
    raw_json = json.dumps(out, separators=(",", ":"), allow_nan=False)
    if len(raw_json.encode("utf-8")) > MAX_JSON_BYTES:
        return None
    return {"out": out, "raw_json": raw_json, "n_strict": int(rep["n_strict"]), "family": "tilted_fit", "check": rep}
