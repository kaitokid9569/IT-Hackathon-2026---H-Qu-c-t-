"""Solver xếp rập (2D irregular nesting) cho đề IT Hackathon 2026.

Ý tưởng:
  1. Mỗi loại mảnh được xoay sẵn theo một số góc ứng viên.
  2. Raster bảo thủ: mỗi mảnh được nới (buffer) thêm g/2 + biên an toàn + nửa đường chéo ô lưới,
     rồi đánh dấu mọi ô có tâm nằm trong. Hai mặt nạ không chồng nhau => hai mảnh thật cách nhau > g.
     Vì vậy mọi vị trí tìm trên lưới đều hợp lệ khi kiểm bằng hình học vector chính xác.
  3. Bottom-Left Fill: với mỗi mảnh (lớn trước), tìm vị trí trái nhất / thấp nhất mà mặt nạ không đụng,
     dùng tương quan FFT trên cửa sổ quanh "mặt trước" đang xếp.
  4. Nếu một mảnh không xếp được, cả bộ chứa nó bị bỏ (gỡ khỏi lưới) để không có bộ dở dang.
  5. Thử nhiều cấu hình (độ phân giải, thứ tự), giữ lời giải nhiều bộ nhất trong giới hạn thời gian.

Dùng:  python solver.py input.json output.json [--time 100]
"""
import time

T_ENTRY = time.monotonic()  # mốc thời gian monotonic end-to-end: lấy trước khi nạp numpy/scipy/shapely

import argparse
import hashlib
import hmac
import json
import math
import multiprocessing as mp
import os
import queue
import sys
import tempfile
import threading
import uuid

# Giới hạn luồng BLAS trước khi nạp numpy: tránh mỗi tiến trình con giữ bộ đệm cho mọi nhân CPU
for _v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "1")

import numpy as np
from scipy.ndimage import binary_dilation
from scipy.fft import irfft2, next_fast_len, rfft2
from shapely import contains_xy
from shapely.affinity import rotate as shp_rotate
from shapely.geometry import Point, Polygon

GAP = 1.0
FFT_WORKERS = -1  # trong pool song song đặt = 1 để tránh quá tải CPU
SAFETY = 0.02  # mm, biên an toàn lớn hơn nhiều so với eps 1e-6 của checker


def safe_quad_segs(rb, tol=0.9 * SAFETY):
    """Số đoạn mỗi góc phần tư cho buffer của GEOS sao cho dây cung lệch vào trong cung thật <= tol.
    GEOS đặt đỉnh trên cung tròn bán kính rb, dây cung nằm trong => vùng buffer chứa offset thật
    bán kính rb - sagitta, sagitta = rb(1 - cos(pi / (4q))). Chọn q để sagitta <= tol < SAFETY;
    khi đó mặt nạ vẫn phủ mọi tâm ô cách hình thật <= g/2 + h*sqrt(2)/2 (điều kiện của lập luận raster)."""
    if rb <= tol:
        return 8
    return max(8, int(math.ceil(math.pi / (4 * math.acos(1 - tol / rb)))))


def circle_cover(X, Y, cx, cy, rad):
    """Mặt nạ chính xác cho hình tròn đã nới: tâm ô cách tâm tròn <= rad (không xấp xỉ đa giác)."""
    return (X - cx) ** 2 + (Y - cy) ** 2 <= rad * rad


def poly_area(v):
    x, y = v[:, 0], v[:, 1]
    return abs(np.dot(x, np.roll(y, -1)) - np.dot(np.roll(x, -1), y)) / 2


class Orientation:
    """Một loại mảnh ở một góc xoay cụ thể, đã chuẩn hóa để góc dưới-trái bbox = (0, 0)."""

    def __init__(self, ptype, angle_deg, res):
        self.ptype = ptype
        self.angle = angle_deg
        if ptype["circle"]:
            r = ptype["radius"]
            self.local = None
            self.w = self.h = 2.0 * r
            buf = r + GAP / 2 + SAFETY + res * math.sqrt(2) / 2 + 0.01
            shape = None  # mặt nạ tròn tính chính xác bên dưới (P0: buffer quad_segs=32 thiếu phủ khi r lớn)
        else:
            th = math.radians(angle_deg)
            c, s = math.cos(th), math.sin(th)
            v = ptype["verts"] @ np.array([[c, s], [-s, c]])
            mn = v.min(axis=0)
            v = v - mn
            self.local = v
            self.w, self.h = v[:, 0].max(), v[:, 1].max()
            buf = GAP / 2 + SAFETY + res * math.sqrt(2) / 2
            shape = Polygon(v).buffer(buf, quad_segs=safe_quad_segs(buf))
        # mặt nạ: ô (i, j) có tâm ((i+0.5)res, (j+0.5)res) tính từ gốc mặt nạ = -pad*res
        self.pad = int(math.ceil((GAP / 2 + SAFETY + res) / res)) + 2
        nx = int(math.ceil(self.w / res)) + 2 * self.pad + 1
        ny = int(math.ceil(self.h / res)) + 2 * self.pad + 1
        xs = (np.arange(nx) + 0.5 - self.pad) * res
        ys = (np.arange(ny) + 0.5 - self.pad) * res
        X, Y = np.meshgrid(xs, ys)  # shape (ny, nx)
        if shape is None:
            mask = circle_cover(X, Y, self.w / 2, self.h / 2, buf)
        else:
            mask = contains_xy(shape, X, Y)
        # cắt bớt hàng/cột rỗng ở rìa nhưng giữ đúng pad
        self.mask = mask.astype(np.float32)
        # vành tiếp xúc: các ô ngay ngoài mặt nạ, dùng để chấm điểm độ ôm sát
        ring = binary_dilation(mask, iterations=1) & ~mask
        self.ring = ring.astype(np.float32)
        self.ring_len = float(ring.sum())
        self.mh, self.mw = self.mask.shape
        self.area_cells = float(mask.sum())

    def place(self, ox, oy):
        """Tọa độ chính xác của mảnh khi góc dưới-trái bbox ở (ox, oy)."""
        if self.local is None:
            r = self.ptype["radius"]
            return {"center": [ox + r, oy + r]}
        th = math.radians(self.angle)
        c, s = math.cos(th), math.sin(th)
        # tính lại từ đỉnh gốc để giữ đúng thứ tự đỉnh
        v = self.ptype["verts"] @ np.array([[c, s], [-s, c]])
        v = v - v.min(axis=0) + np.array([ox, oy])
        return {"vertices": v.tolist()}


def candidate_angles(verts, n_extra):
    """Các góc thử: bội 90°, góc làm hình chữ nhật bao nhỏ nhất, và một số góc đều thêm."""
    angs = {0.0, 90.0, 180.0, 270.0}
    if verts is not None:
        mrr = Polygon(verts).minimum_rotated_rectangle
        c = np.asarray(mrr.exterior.coords)
        d = c[1] - c[0]
        a = -math.degrees(math.atan2(d[1], d[0]))
        for k in range(4):
            angs.add(round((a + 90 * k) % 360, 9))
    for k in range(n_extra):
        angs.add(round(360.0 * (k + 0.5) / n_extra, 9))
    return sorted(angs)


class Packer:
    def __init__(self, inp, res, n_extra_angles, back_mm):
        self.L, self.W = inp["L"], inp["W"]
        self.res = res
        self.back = int(back_mm / res)
        self.types = []
        for p in inp["pieces"]:
            circle = "radius" in p
            verts = None if circle else np.asarray(p["vertices"], float)
            area = math.pi * p["radius"] ** 2 if circle else poly_area(verts)
            t = {"id": p["id"], "qty": p["quantity"], "circle": circle,
                 "radius": p.get("radius"), "verts": verts, "area": area}
            angs = [0.0] if circle else candidate_angles(verts, n_extra_angles)
            t["oris"] = [Orientation(t, a, res) for a in angs]
            self.types.append(t)
        self.set_area = sum(t["qty"] * t["area"] for t in self.types)
        self.maxpad = max(o.pad for t in self.types for o in t["oris"])
        P = self.maxpad + 2
        self.P = P
        self.gx = int(math.floor(self.L / res)) + 2 * P + 2
        self.gy = int(math.floor(self.W / res)) + 2 * P + 2
        self.beta = 0.0
        # tường: các ô nằm ngoài tấm vải (tính là "tiếp xúc" để mảnh ôm mép vải)
        self.wall = np.ones((self.gy, self.gx), np.float32)
        self.wall[P:P + int(self.W / res), P:P + int(self.L / res)] = 0
        self.maxmw = max(o.mw for t in self.types for o in t["oris"])
        self.maxmh = max(o.mh for t in self.types for o in t["oris"])
        self.WW = min(self.gx, self.back + self.maxmw + 4)
        self.F = (next_fast_len(self.gy, real=True), next_fast_len(self.WW, real=True))
        self._specs = {}
        self.deadline = None
        self.hit_deadline = False

    def _spec(self, ori, which):
        """Phổ FFT (liên hợp) của mặt nạ/vành, tính một lần cho mỗi góc xoay."""
        key = (id(ori), which)
        sp = self._specs.get(key)
        if sp is None:
            arr = ori.mask if which == "m" else ori.ring
            sp = np.conj(rfft2(arr, s=self.F, workers=FFT_WORKERS)).astype(np.complex64)
            self._specs[key] = sp
        return sp

    def _eval_window(self, grid, t, x0, best):
        res, P, beta = self.res, self.P, self.beta
        WW = self.WW
        G = rfft2(grid[:, x0:x0 + WW], s=self.F, workers=FFT_WORKERS)
        if beta > 0:
            src = (grid[:, x0:x0 + WW] > 0.5).astype(np.float32) + self.wall[:, x0:x0 + WW]
            S = rfft2(src, s=self.F, workers=FFT_WORKERS)
        for ori in t["oris"]:
            if self.deadline and time.monotonic() > self.deadline:  # hết giờ giữa lúc quét: dừng ngay
                self.hit_deadline = True
                return best
            max_cx = int(math.floor((self.L - ori.w) / res + 1e-9))
            max_cy = int(math.floor((self.W - ori.h) / res + 1e-9))
            if max_cx < 0 or max_cy < 0:
                continue
            ny, nx = self.gy - ori.mh + 1, WW - ori.mw + 1
            # E01b: chỉ xử lý vùng chỉ số hợp lệ (0 <= cx <= max_cx, 0 <= cy <= max_cy). Giá trị và thứ tự hàng-cột
            # trong vùng giữ nguyên nên argmin/argmax cho cùng vị trí như khi xử lý cả cửa sổ (kiểm bằng parity.py).
            off = ori.pad - P
            i0, i1 = max(0, -off - x0), min(nx, max_cx - off - x0 + 1)
            j0, j1 = max(0, -off), min(ny, max_cy - off + 1)
            if i0 >= i1 or j0 >= j1:
                continue
            conf = irfft2(G * self._spec(ori, "m"), s=self.F, workers=FFT_WORKERS)[j0:j1, i0:i1]
            # conf[j, i]: va chạm khi gốc mặt nạ ở hàng j0+j, cột x0+i0+i  =>  cx = x0+i0+i+pad-P
            ok = conf < 0.5
            if not ok.any():
                continue
            cols = np.arange(i0, i1) + x0 + off
            rows = np.arange(j0, j1) + off
            if beta > 0:
                touch = irfft2(S * self._spec(ori, "r"), s=self.F, workers=FFT_WORKERS)[j0:j1, i0:i1]
                # điểm = mép phải (mm) - beta * độ dài tiếp xúc (mm) + chút ưu tiên thấp
                val = (cols[None, :] * res + ori.w) - beta * touch * res + 1e-3 * rows[:, None]
                val = np.where(ok, val, np.inf)
                k = int(np.argmin(val))
                rj, ci = divmod(k, i1 - i0)
                score = (float(val[rj, ci]), 0)
            else:
                ci = int(np.argmax(ok.any(axis=0)))
                rj = int(np.argmax(ok[:, ci]))
                score = (cols[ci] * res + ori.w, rows[rj])
            if best is None or score < best[0]:
                best = (score, ori, int(cols[ci]), int(rows[rj]))
        return best

    def find(self, grid, t, frontier, full):
        best = None
        if full:
            step = self.WW - self.maxmw
            x0 = 0
            while True:
                xx = min(x0, self.gx - self.WW)
                best = self._eval_window(grid, t, xx, best)
                if xx >= self.gx - self.WW:
                    break
                x0 += step
        else:
            x0 = min(max(0, frontier - self.back), self.gx - self.WW)
            best = self._eval_window(grid, t, x0, best)
        return best

    def run(self, n_target, order="area", deadline=None, rng=None, group=1, grid=None, frontier0=None):
        """Xếp tối đa n_target bộ. Có thể bắt đầu từ lưới đã có sẵn mảnh (grid)."""
        res, P = self.res, self.P
        self.hit_deadline = False
        self.deadline = deadline
        if grid is None:
            grid = np.zeros((self.gy, self.gx), np.float32)
        # xếp theo nhóm `group` bộ một lần; trong nhóm, mảnh lớn trước
        if order == "random":
            keys = {ti: self.types[ti]["area"] * rng.uniform(0.6, 1.4) for ti in range(len(self.types))}
        elif order == "bylen":
            keys = {ti: max(self.types[ti]["oris"][0].w, self.types[ti]["oris"][0].h) for ti in range(len(self.types))}
        else:
            keys = {ti: self.types[ti]["area"] for ti in range(len(self.types))}

        def items_by_group():
            # sinh lười từng nhóm (P0: tránh list U*qty phần tử khi cận trên U rất lớn); thứ tự giống hệt
            # B0: sort ổn định theo (s // group, -key)
            for s0 in range(0, n_target, group):
                its = [(s, ti) for s in range(s0, min(s0 + group, n_target))
                       for ti, t in enumerate(self.types) for _ in range(t["qty"])]
                its.sort(key=lambda it: -keys[it[1]])
                yield from its
                if stop:
                    return

        stop = False
        dropped = set()
        placed = {}  # s -> list of (ori, cx, cy)
        frontier = P if frontier0 is None else frontier0  # cột phải nhất đã dùng (ô lưới)
        for (s, ti) in items_by_group():
            if s in dropped:
                continue
            if deadline and time.monotonic() > deadline:
                # P0: hết giờ thì vẫn trả các bộ đã hoàn chỉnh (B0 trả None, vứt cả lời giải)
                self.hit_deadline = True
                break
            t = self.types[ti]
            best = self.find(grid, t, frontier, full=False)
            if best is None and not self.hit_deadline:
                # cuối tấm: quét toàn bộ để lấp lỗ trống phía sau
                best = self.find(grid, t, frontier, full=True)
            if self.hit_deadline:
                break  # kết quả quét dở không đáng tin: không đặt, không gỡ bộ
            if best is None:
                # bỏ cả bộ s
                dropped.add(s)
                for (ori, cx, cy) in placed.pop(s, []):
                    gx0, gy0 = cx - ori.pad + P, cy - ori.pad + P
                    grid[gy0:gy0 + ori.mh, gx0:gx0 + ori.mw] -= ori.mask
                # tấm đã đầy: không mở thêm nhóm bộ mới (tránh quét vô ích)
                stop = True
                continue
            _, ori, cx, cy = best
            gx0, gy0 = cx - ori.pad + P, cy - ori.pad + P
            grid[gy0:gy0 + ori.mh, gx0:gx0 + ori.mw] += ori.mask
            placed.setdefault(s, []).append((ori, cx, cy))
            frontier = max(frontier, gx0 + ori.mw)
        # chỉ giữ bộ đủ mảnh
        need = sum(t["qty"] for t in self.types)
        full = {s: v for s, v in placed.items() if len(v) == need}
        return full

    # --- E07: nén chính xác từng mảnh ngay khi đặt (R3 Alg.5 Construct+Compact; xem docs/05 E07) ---
    def _cover_exact(self, g):
        """Mặt nạ lưới của hình chính xác g ở vị trí bất kỳ: ô có tâm cách g <= g/2 + SAFETY + h√2/2 (như Layout.raster)."""
        res, P = self.res, self.P
        buf = GAP / 2 + SAFETY + res * math.sqrt(2) / 2
        shape = g.buffer(buf, quad_segs=safe_quad_segs(buf))
        bx0, by0, bx1, by1 = shape.bounds
        c0 = max(0, int(math.floor(bx0 / res)) + P - 1)
        c1 = min(self.gx, int(math.ceil(bx1 / res)) + P + 1)
        r0 = max(0, int(math.floor(by0 / res)) + P - 1)
        r1 = min(self.gy, int(math.ceil(by1 / res)) + P + 1)
        xs = (np.arange(c0, c1) - P + 0.5) * res
        ys = (np.arange(r0, r1) - P + 0.5) * res
        X, Y = np.meshgrid(xs, ys)
        return r0, r1, c0, c1, contains_xy(shape, X, Y).astype(np.float32)

    @staticmethod
    def _slide_exact(ori, ox, oy, axis, geoms, boxes):
        """Trượt mảnh sang trái (axis 0) / xuống (axis 1) tới khi khoảng cách chính xác tới mảnh khác còn GAP + SAFETY."""
        import shapely
        g = Polygon(ori.local + np.array([ox, oy]))
        x0, y0, x1, y1 = g.bounds
        M = 600.0
        lo = (x0 - M - 2, y0 - 2, x1 + 2, y1 + 2) if axis == 0 else (x0 - 2, y0 - M - 2, x1 + 2, y1 + 2)
        cand = []
        if len(boxes):  # boxes: mảng (n, 4), geoms: mảng object (n,) — giữ sẵn, không dựng lại mỗi lần (tránh O(n²))
            B = boxes
            m = (B[:, 0] <= lo[2]) & (B[:, 2] >= lo[0]) & (B[:, 1] <= lo[3]) & (B[:, 3] >= lo[1])
            cand = geoms[m]
        total, step = 0.0, 1.0
        limit = min(M, ox if axis == 0 else oy)
        best = None
        while step > 0.01 and total < limit:
            d = min(total + step, limit)
            nx, ny = (ox - d, oy) if axis == 0 else (ox, oy - d)
            gg = Polygon(ori.local + np.array([nx, ny]))
            if len(cand) == 0 or bool(np.all(shapely.distance(gg, cand) >= GAP + SAFETY)):
                total, best = d, (nx, ny, gg)
                step = min(step * 2, 8.0)
            else:
                step /= 2
        return (ox, oy, g) if best is None else best

    def run_inc(self, n_target, order="area", deadline=None, rng=None, group=1, init=None):
        """Như run() nhưng mỗi mảnh vừa đặt được trượt chính xác trái/xuống/trái rồi đóng dấu lại lưới bằng hình thật.
        Trả {s: [(ori, ox_mm, oy_mm), ...]} chỉ gồm bộ đủ mảnh (tọa độ mm, không phải ô lưới).
        init (E12): bản ghi (s, ori, ox, oy, stamp, geom) giữ cố định, đóng dấu trước; bộ mới đánh số tiếp theo.
        self.last_recs: bản ghi các bộ đủ mảnh của lần chạy này (dùng cho ruin & recreate)."""
        self.last_recs = []
        if any(t["circle"] for t in self.types):  # chưa hỗ trợ trượt hình tròn: dùng run() gốc
            full = self.run(n_target, order, deadline, rng, group)
            return {s: [(o, cx * self.res, cy * self.res) for (o, cx, cy) in v] for s, v in full.items()}
        P = self.P
        self.hit_deadline = False
        self.deadline = deadline
        grid = np.zeros((self.gy, self.gx), np.float32)
        if order == "random":
            keys = {ti: self.types[ti]["area"] * rng.uniform(0.6, 1.4) for ti in range(len(self.types))}
        elif order == "bylen":
            keys = {ti: max(self.types[ti]["oris"][0].w, self.types[ti]["oris"][0].h) for ti in range(len(self.types))}
        else:
            keys = {ti: self.types[ti]["area"] for ti in range(len(self.types))}
        stop = False

        def items_by_group():
            for s0 in range(s_start, n_target, group):
                its = [(s, ti) for s in range(s0, min(s0 + group, n_target))
                       for ti, t in enumerate(self.types) for _ in range(t["qty"])]
                its.sort(key=lambda it: -keys[it[1]])
                yield from its
                if stop:
                    return

        dropped = set()
        placed = {}  # s -> list of (ori, ox, oy, stamp, idx)
        cap = 1024
        G = np.empty(cap, dtype=object)  # hình chính xác đã đặt
        B = np.empty((cap, 4))           # bbox tương ứng
        nb = 0
        frontier = P
        s_start = 0

        def push(g_):
            nonlocal G, B, nb, cap
            if nb == cap:
                cap *= 2
                G2, B2 = np.empty(cap, dtype=object), np.empty((cap, 4))
                G2[:nb], B2[:nb] = G[:nb], B[:nb]
                G, B = G2, B2
            G[nb] = g_
            B[nb] = g_.bounds
            nb += 1

        for (s0_, o_, x_, y_, st_, g_) in (init or []):
            grid[st_[0]:st_[1], st_[2]:st_[3]] += st_[4]
            placed.setdefault(s0_, []).append((o_, x_, y_, st_, nb))
            push(g_)
            frontier = max(frontier, st_[3])
            s_start = max(s_start, s0_ + 1)
        for (s, ti) in items_by_group():
            if s in dropped:
                continue
            if deadline and time.monotonic() > deadline:
                self.hit_deadline = True
                break
            t = self.types[ti]
            best = self.find(grid, t, frontier, full=False)
            if best is None and not self.hit_deadline:
                best = self.find(grid, t, frontier, full=True)
            if self.hit_deadline:
                break
            if best is None:
                dropped.add(s)
                alive = np.ones(nb, bool)
                for (_, _, _, (r0, r1, c0, c1, cov), idx) in placed.pop(s, []):
                    grid[r0:r1, c0:c1] -= cov
                    alive[idx] = False
                # gỡ khỏi mảng và đánh lại chỉ số trong placed
                remap = np.cumsum(alive) - 1
                k_ = int(alive.sum())
                G[:k_], B[:k_] = G[:nb][alive], B[:nb][alive]
                nb = k_
                placed = {k: [(o, x, y, st, int(remap[i])) for (o, x, y, st, i) in v] for k, v in placed.items()}
                stop = True
                continue
            _, ori, cx, cy = best
            ox, oy, g = cx * self.res, cy * self.res, None
            for axis in (0, 1, 0):
                ox, oy, g = self._slide_exact(ori, ox, oy, axis, G[:nb], B[:nb])
            stamp = self._cover_exact(g)
            r0, r1, c0, c1, cov = stamp
            grid[r0:r1, c0:c1] += cov
            placed.setdefault(s, []).append((ori, ox, oy, stamp, nb))
            push(g)
            frontier = max(frontier, c1)
        need = sum(t["qty"] for t in self.types)
        self.last_recs = [(s, o, x, y, st, G[i]) for s, v in placed.items() if len(v) == need for (o, x, y, st, i) in v]
        return {s: [(o, x, y) for (o, x, y, _, _) in v] for s, v in placed.items() if len(v) == need}

    def to_output_mm(self, full_mm):
        out = []
        for k, s in enumerate(sorted(full_mm)):
            for (ori, ox, oy) in full_mm[s]:
                d = {"set_id": k + 1, "piece_id": ori.ptype["id"]}
                d.update(ori.place(ox, oy))
                out.append(d)
        return {"placements": out}

    def to_output(self, full):
        out = []
        for k, s in enumerate(sorted(full)):
            for (ori, cx, cy) in full[s]:
                d = {"set_id": k + 1, "piece_id": ori.ptype["id"]}
                d.update(ori.place(cx * self.res, cy * self.res))
                out.append(d)
        return {"placements": out}


def ruin_recreate(pk, recs, deadline, rng, ub):
    """E11/E12 — ruin & recreate (R9, Schrimpf et al. 2000) cho đuôi bố cục: gỡ k ∈ [1, 3] bộ có mép phải lớn nhất, xếp lại
    bằng run_inc (thứ tự + beta ngẫu nhiên) từ phần giữ cố định; nhận nếu thêm bộ, hoặc cùng số bộ mà chiều dài dùng ngắn hơn."""
    def key(rs):
        return (len({r[0] for r in rs}), -max((r[2] + r[1].w for r in rs), default=0.0))

    best, tries, acc = recs, 0, 0
    pk.rr_t_acc = None  # chẩn đoán: thời điểm (monotonic) lần nhận cuối
    while time.monotonic() < deadline:
        right = {}
        for r in best:
            right[r[0]] = max(right.get(r[0], 0.0), r[2] + r[1].w)
        sets = sorted(right, key=right.get)
        if not sets:
            break
        k = int(rng.integers(1, min(3, len(sets)) + 1))
        ruined = set(sets[-k:])
        ids = {s: i for i, s in enumerate(sorted(s for s in right if s not in ruined))}
        keep = [(ids[r[0]],) + tuple(r[1:]) for r in best if r[0] not in ruined]
        pk.beta = float(rng.uniform(0.4, 1.6))
        pk.run_inc(ub, "random", deadline, rng, 1, init=keep)
        tries += 1
        if pk.hit_deadline:
            break
        if key(pk.last_recs) > key(best):
            best, acc = pk.last_recs, acc + 1
            pk.rr_t_acc = time.monotonic()
    return best, tries, acc


def used_length(full, res):
    """res=None: tọa độ đã là mm (run_inc)."""
    r = 1.0 if res is None else res
    return max((cx * r + ori.w for v in full.values() for (ori, cx, cy) in v), default=0.0)


# Mặc định C3.1 từ 16/12/2026 (nâng cấp trên nền C2 + cứng hóa vòng đời/HMAC C2.1; CHỈ giữ các cải tiến toán học
# chính xác không overfit sau kiểm chứng 150 ca holdout3 E24):
#   - `sp_sym_dedup=True`: khử đối xứng quay chính xác bằng `fractions.Fraction` + KMP O(k) (0 tác dụng phụ trên ca bất đối xứng).
#   - `sp_slp_rescue=True` (`1.8s` trong cửa sổ dự phòng `97,55->99,35s`, chừa 0,08s đóng validator + 0,12s khôi phục đĩa
#     trước `recover_dl=99,55s` và `dump_dl=99,90s`): Trans-SLP/HiGHS float64 cứu đơn điệu (+16 bộ / 0 ca thua qua 602 lượt
#     chạy Kaggle 100 s: 5 nhánh trên 60 ca dev3 + 150 ca holdout3 + 152 ca holdout2; 0 lỗi, 0 quá giờ).
#   - Giữ nguyên `n_container_samples=50` mặc định của sparrow (loại `n_cont=30` do overfit dev3 khi xác nhận holdout3)
#     và thu hồi đầy đủ ~1,6s thời gian spyrrow nhờ tiền xử lý nhanh có rào cản an toàn + khởi động song song tiến trình validator.
# Tái lập C2.1:               --override '{"sp_sym_dedup": false, "sp_slp_rescue": false, "geo_hybrid": false}'
# Tái lập C1 (raster+inc+rr): --override '{"engine": "raster"}'
# Tái lập B0-fixed:           --override '{"engine": "raster", "inc": false, "rr": false}'
DEFAULT_CFG = {
    "engine": "sparrow",
    "geo_hybrid": None,  # None = tự động bật khi engine == "sparrow"; False = tắt hẳn; True = ép bật
    "sp_orient": "mrr4",
    "sp_sep": 1.005,
    "sp_wall_reclaim": True,
    "sp_conc": [0.01, 0.01],
    "sp_sym_dedup": True,
    "sp_slp_rescue": True,
    "sp_slp_max_s": 1.8,
    "inc": True,
    "rr": True,
}
CFG_OVERRIDE = dict(DEFAULT_CFG)  # thí nghiệm: ép khóa cấu hình cho mọi lượt (--override '{"engine": "raster"}')


def random_config(rng, k):
    """Lượt 0 là cấu hình tốt nhất đã đo; các lượt sau lấy ngẫu nhiên quanh nó."""
    if k == 0:
        return dict(dict(res=4.0, extra=0, back=800, order="area", group=1, beta=1.0), **CFG_OVERRIDE)
    return _rand_cfg(rng)


def _rand_cfg(rng):
    c = dict(res=float(rng.choice([4.0, 4.0, 3.0])), extra=0, back=800,
                order="random", group=int(rng.choice([1, 1, 2])), beta=float(rng.uniform(0.4, 1.6)))
    c.update(CFG_OVERRIDE)  # rng đã rút đủ số lần như B0 => chuỗi ngẫu nhiên không đổi
    return c


def worker(args, report=None):
    """Một luồng tìm kiếm đa khởi tạo. report(kind, result) gửi checkpoint (lời giải hoàn chỉnh) sớm."""
    global FFT_WORKERS
    inp, wid, deadline, fftw = args[:4]
    if len(args) > 4:
        CFG_OVERRIDE.update(args[4])
    FFT_WORKERS = fftw
    from compact import Layout, improve, improve_layout
    rng = np.random.default_rng(1000 + wid)
    t_start = time.monotonic()
    greedy_end = t_start + float(CFG_OVERRIDE.get("greedy_frac", 0.4)) * (deadline - t_start)  # E09: tỉ lệ thời gian greedy
    packers = {}
    best = None  # (n, -length, pk, full, cfg)
    k = wid
    run_times = []  # thời gian mỗi lượt greedy (gồm dựng Packer nếu có)
    guard = bool(CFG_OVERRIDE.get("greedy_guard"))
    gns, t_best = [], None  # chẩn đoán: n từng lượt greedy, thời điểm có bản greedy tốt nhất
    while time.monotonic() < greedy_end or best is None:
        if time.monotonic() > deadline and best is not None:
            break
        if guard and best is not None and time.monotonic() + max(run_times) > greedy_end:
            break  # E03b: lượt mới nhiều khả năng vượt mốc greedy -> để thời gian cho improve
        t_run = time.monotonic()
        cfg = random_config(rng, k)
        k += 1000
        key = (cfg["res"], cfg["extra"], cfg["back"])
        if key not in packers:
            packers[key] = Packer(inp, cfg["res"], cfg["extra"], cfg["back"])
        pk = packers[key]
        pk.beta = cfg["beta"]
        ub = int(inp["L"] * inp["W"] // pk.set_area)
        # P0: không còn "deadline + 15 s"; hết giờ thì run trả các bộ đã hoàn chỉnh
        inc = bool(cfg.get("inc"))
        if inc:  # E07: tọa độ mm
            full = pk.run_inc(ub, cfg["order"], deadline, rng, cfg["group"])
        else:
            full = pk.run(ub, cfg["order"], deadline, rng, cfg["group"])
        run_times.append(time.monotonic() - t_run)
        gns.append(len(full))
        cand = (len(full), -used_length(full, None if inc else pk.res))
        if best is None or cand > best[:2]:
            best = (cand[0], cand[1], pk, full, cfg, list(pk.last_recs) if inc else None)
            t_best = round(time.monotonic() - t_start, 1)
            if report is not None:  # checkpoint ngay khi có lời giải tốt hơn
                report("ckpt", (best[0], best[1], _out(pk, full, cfg), cfg))
        if pk.hit_deadline:
            break
    if best is None:
        return None
    n, negl, pk, full, cfg, recs = best
    diag = dict(g_runs=len(gns), g_ns=sorted(set(gns)), t_gbest=t_best)
    if report is not None:
        report("ckpt", (n, negl, _out(pk, full, cfg), cfg))
    if cfg.get("inc") and CFG_OVERRIDE.get("rr") and recs:
        # E12: thay improve bằng ruin & recreate đuôi trong thời gian còn lại
        ub = int(inp["L"] * inp["W"] // pk.set_area)
        recs2, tries, acc = ruin_recreate(pk, recs, deadline, rng, ub)
        full2 = {}
        for (s_, o_, x_, y_, _, _) in recs2:
            full2.setdefault(s_, []).append((o_, x_, y_))
        t_acc = None if pk.rr_t_acc is None else round(pk.rr_t_acc - t_start, 1)
        cfg = dict(cfg, n_greedy=n, rr_tries=tries, rr_acc=acc, t_rr_acc=t_acc, t_greedy_end=None, **diag)
        return (len(full2), -used_length(full2, None), pk.to_output_mm(full2), cfg)
    cfg = dict(cfg, n_greedy=n, t_greedy_end=round(time.monotonic() - t_start, 2), **diag)  # E03a: đo đóng góp của improve
    try:
        if cfg.get("inc"):
            lay = improve_layout(pk, Layout.from_mm(pk, full), deadline, rng)
        else:
            lay = improve(pk, full, deadline, rng)
        if lay.n_sets() >= n:
            return (lay.n_sets(), -lay.used_length(), lay.to_output(), cfg)
    except Exception as e:  # nén lỗi thì vẫn giữ lời giải lưới
        print("improve lỗi:", e, file=sys.stderr)
    return (n, negl, _out(pk, full, cfg), cfg)


def _out(pk, full, cfg):
    return pk.to_output_mm(full) if cfg.get("inc") else pk.to_output(full)


def _proc_main(wargs, conn):
    """Thân tiến trình con C1: gửi checkpoint + kết quả cuối qua Pipe một chiều (không dùng mp.Queue chặn);
    lỗi không làm mất checkpoint đã gửi."""
    wid = wargs[1]
    fault = os.environ.get("NEST_FAULT", "")  # chỉ dùng cho test: "crash:<wid>" hoặc "hang:<wid>"

    def report(kind, r):
        conn.send((kind, wid, r))
        if fault == f"hang:{wid}":
            time.sleep(10 ** 6)

    try:
        if fault == f"crash:{wid}":
            raise RuntimeError("fault injection")
        res = worker(wargs, report=report)
        conn.send(("final", wid, res))
    except BaseException as e:  # gồm MemoryError
        try:
            conn.send(("error", wid, f"{type(e).__name__}: {e}"))
        except BaseException:
            pass
    finally:
        try:
            conn.close()
        except Exception:
            pass


def select_valid(inp, results, verbose=False, deadline=None, verify_serialized=False):
    """Chọn ứng viên tốt nhất (n, -length) ĐÃ qua validator độc lập. Khi có `deadline` (đồng hồ monotonic),
    mọi lượt kiểm định đều chạy cô lập có hạn cứng để không bao giờ ăn vào ngân sách `reserve` (H4).
    Khi `verify_serialized=True`, kèm sẵn `rep['verified_json']` đã tái kiểm định JSON để `dump()` xuất bản trực tiếp
    không cần spawn lại validator (H2). Không ứng viên nào hợp lệ thì thử gỡ các bộ vi phạm rồi kiểm lại toàn bộ;
    cuối cùng trả bố cục rỗng."""
    def _vcheck(obj):
        if deadline is not None:
            rem = deadline - time.monotonic()
            if rem <= 0.05:
                return None, True
            try:
                import sparrow_engine
                rep, verr = sparrow_engine.bounded_vcheck_out(inp, obj, deadline, verify_serialized=verify_serialized)
            except Exception as ve:
                _safe_stderr(f"[validator] lỗi khởi tạo kiểm định có hạn: {type(ve).__name__}: {ve}")
                return None, False
            if verr is not None:
                _safe_stderr(f"[validator] kiểm định có hạn lỗi/quá hạn: {verr}")
                is_budget = any(k in str(verr) for k in ("deadline", "timeout", "overtime"))
                return None, is_budget
            return rep, False
        from validator import check as vcheck, load_json_strict
        rep = vcheck(inp, obj)
        if verify_serialized and rep["valid"] and int(rep["n_strict"]) > 0:
            n_s = int(rep["n_strict"])
            import sparrow_engine
            for maker in (lambda: sparrow_engine._round_out_9(obj), lambda: obj):
                try:
                    raw_s = json.dumps(maker(), allow_nan=False)
                    rep_s = vcheck(inp, load_json_strict(raw_s))
                    if rep_s["valid"] and int(rep_s["n_strict"]) == n_s:
                        rep["verified_json"] = raw_s
                        break
                except Exception:
                    continue
        return rep, False

    results = sorted((r for r in results if r is not None), key=lambda r: (r[0], r[1]), reverse=True)
    first_cand_rep = None
    best_unserialized = None
    for idx, r in enumerate(results):
        if deadline is not None and time.monotonic() >= deadline - 0.05:
            break
        rep, hit_budget = _vcheck(r[2])
        if rep is None:
            # M2: chỉ dừng vòng kiểm định khi thực sự cạn ngân sách thời gian; lỗi spawn/IPC thoáng qua thì thử ứng viên kế!
            if hit_budget:
                break
            continue
        if first_cand_rep is None:
            first_cand_rep = (r[2], rep)
        if rep["valid"]:
            # H2: khi yêu cầu `verify_serialized=True`, chỉ dừng ngay nếu có `verified_json` xuất bản được;
            # nếu không tái kiểm định được JSON -> giữ dự phòng và tiếp tục tìm checkpoint xuất bản được!
            if (not verify_serialized) or int(rep.get("n_strict") or 0) == 0 or rep.get("verified_json"):
                return r[2], rep
            if best_unserialized is None:
                best_unserialized = (r[2], rep)
            _safe_stderr(f"[validator] ứng viên n={r[0]} thiếu verified_json sau serialize, tìm checkpoint xuất bản được")
            continue
        _safe_stderr(f"[validator] loại ứng viên n={r[0]}: {rep['errors'][:2]}")
    if first_cand_rep is not None and (deadline is None or time.monotonic() < deadline - 0.1):
        # M1: sửa đúng ứng viên tương ứng với báo cáo `bad_sets` đã tạo ra nó
        out, first_rep = first_cand_rep
        bad = set(first_rep["bad_sets"])
        keep = [p for p in out["placements"] if str(p.get("set_id")) not in bad]
        ids = {s: k + 1 for k, s in enumerate(sorted({p["set_id"] for p in keep}))}
        out2 = {"placements": [dict(p, set_id=ids[p["set_id"]]) for p in keep]}
        rep2, _ = _vcheck(out2)
        if rep2 is not None and rep2["valid"]:
            if (not verify_serialized) or int(rep2.get("n_strict") or 0) == 0 or rep2.get("verified_json"):
                return out2, rep2
            if best_unserialized is None or int(rep2.get("n_strict") or 0) > int(best_unserialized[1].get("n_strict") or 0):
                best_unserialized = (out2, rep2)
    if best_unserialized is not None:
        return best_unserialized
    out = {"placements": []}
    return out, {"valid": True, "n_strict": 0, "errors": [], "bad_sets": []}


def _cgroup_cpu_quota():
    """Đọc giới hạn CPU cgroup Linux (v2 rồi v1) để tránh oversubscription trong container (M4)."""
    try:
        with open("/sys/fs/cgroup/cpu.max", "r", encoding="utf-8") as f:
            parts = f.read().strip().split()
            if len(parts) >= 2 and parts[0] != "max":
                q, p = int(parts[0]), int(parts[1])
                if q > 0 and p > 0:
                    return max(1, q // p)
    except (OSError, ValueError):
        pass
    try:
        with open("/sys/fs/cgroup/cpu/cpu.cfs_quota_us", "r", encoding="utf-8") as fq, \
             open("/sys/fs/cgroup/cpu/cpu.cfs_period_us", "r", encoding="utf-8") as fp:
            q, p = int(fq.read().strip()), int(fp.read().strip())
            if q > 0 and p > 0:
                return max(1, q // p)
    except (OSError, ValueError):
        pass
    return None


def _available_cpus():
    avail = None
    if hasattr(os, "sched_getaffinity"):
        try:
            n = len(os.sched_getaffinity(0))
            if n >= 1:
                avail = n
        except OSError:
            pass
    if avail is None:
        avail = max(1, os.cpu_count() or 4)
    cg = _cgroup_cpu_quota()
    if cg is not None:
        avail = max(1, min(avail, cg))
    return avail


def _safe_workers(workers, cap, default_val):
    """Chuẩn hóa tham số `workers` an toàn (H3): từ chối bool/NaN/Inf/chuỗi bẩn -> rơi về `default_val`,
    sau đó kẹp cứng vào `[1, min(cap, avail)]`."""
    avail = _available_cpus()
    hi = max(1, min(int(cap), avail))
    if workers is None or isinstance(workers, bool) or type(workers).__name__ in ("bool", "bool_"):
        return max(1, min(int(default_val), hi))
    try:
        if isinstance(workers, float):
            if not math.isfinite(workers):
                return max(1, min(int(default_val), hi))
            w_int = int(workers)
        else:
            w_int = int(workers)
    except (TypeError, ValueError, OverflowError):
        return max(1, min(int(default_val), hi))
    return max(1, min(w_int, hi))


def _default_sp_workers(workers):
    avail = _available_cpus()
    if "sp_workers" in CFG_OVERRIDE and CFG_OVERRIDE["sp_workers"] is not None:
        return _safe_workers(CFG_OVERRIDE["sp_workers"], 16, min(8, avail))
    if workers is not None:
        return _safe_workers(workers, 16, min(8, avail))
    return max(1, min(8, avail))


def _safe_count_sets(out):
    """Đếm số bộ an toàn (bắt cả MemoryError -> 0 để dùng trong nhánh telemetry/cleanup không làm rớt incumbent)."""
    try:
        return _count_sets_in_out(out)
    except MemoryError:
        return 0


def _write_hmac_ckpt_atomic(ckpt_path, ckpt_key, raw_json, new_n=None):
    """Ghi nguyên tử checkpoint HMAC-SHA256 đúng định dạng `<hex_sig>\\n<raw_json>` bằng chế độ nhị phân `"wb"`
    (H2: không bị Windows đổi `\\n` thành `\\r\\n` làm hỏng HMAC; không bao giờ ghi đè checkpoint đĩa mạnh hơn
    hoặc khi đọc checkpoint đĩa gặp lỗi I/O thoáng qua)."""
    if not ckpt_path or not ckpt_key or not raw_json:
        return False
    if new_n is not None:
        try:
            import sparrow_engine as _sp_ck
            disk_n = _sp_ck._disk_ckpt_n(ckpt_path, ckpt_key=ckpt_key)
            if disk_n is None or int(new_n) <= int(disk_n):
                return False
        except Exception:
            return False
    tmp_p = f"{ckpt_path}.geo.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        payload_b = raw_json.encode("utf-8")
        sig_b = hmac.new(str(ckpt_key).encode("utf-8"), payload_b, hashlib.sha256).hexdigest().encode("ascii")
        with open(tmp_p, "wb") as f:
            f.write(sig_b)
            f.write(b"\n")
            f.write(payload_b)
            f.flush()
        os.replace(tmp_p, ckpt_path)
        return True
    except Exception:
        try:
            os.remove(tmp_p)
        except OSError:
            pass
        return False


_STDERR_Q = None
_STDERR_TH = None
_STDERR_LOCK = threading.Lock()


def _stderr_writer(q):
    while True:
        msg = q.get()
        if msg is None:
            q.task_done()
            break
        try:
            # H3: ghi trực tiếp bằng mô tả tệp OS (`os.write`) khi stderr là fd thật, tuyệt đối KHÔNG
            # giữ khóa hay đổ vào bộ đệm Python `sys.stderr` -> `mp.Process.start()` và `Py_Finalize`
            # không bao giờ bị treo dù ống stderr phía consumer đầy cứng!
            fd = None
            try:
                if sys.stderr is not None and hasattr(sys.stderr, "fileno"):
                    fd = sys.stderr.fileno()
            except Exception:
                fd = None
            if fd is not None and isinstance(fd, int) and fd >= 0:
                data = (msg + "\n").encode("utf-8", errors="replace")
                mv = memoryview(data)
                written = 0
                while written < len(mv):
                    n_w = os.write(fd, mv[written:])
                    if n_w <= 0:
                        break
                    written += n_w
            elif sys.stderr is not None:
                sys.stderr.write(msg + "\n")
        except BaseException:
            pass
        finally:
            q.task_done()


def _safe_stderr(msg):
    """H2: ghi chẩn đoán PHI-CHẶN tuyệt đối ra stderr qua hàng đợi có giới hạn + luồng daemon.
    Kể cả khi ống stderr của harness bị đầy và người đọc bị treo, `_safe_stderr()` KHÔNG BAO GIỜ chặn
    đường nóng `solve()` / `dump()` hay làm trễ hạn cứng (kể cả khi verbose=False)."""
    global _STDERR_Q, _STDERR_TH
    try:
        with _STDERR_LOCK:
            if _STDERR_Q is None:
                q = queue.Queue(maxsize=128)
                th = threading.Thread(target=_stderr_writer, args=(q,), daemon=True)
                th.start()
                _STDERR_Q = q
                _STDERR_TH = th
        _STDERR_Q.put_nowait(str(msg))
    except BaseException:
        pass


def _flush_stderr(timeout=0.05):
    """Xả tối đa `timeout` giây hàng đợi stderr sau khi đã xuất bản xong file đích (không bao giờ treo)."""
    q = _STDERR_Q
    if q is None:
        return
    dl = time.monotonic() + max(0.0, float(timeout))
    while q.unfinished_tasks > 0 and time.monotonic() < dl:
        time.sleep(0.002)


def _call_bounded(fn, deadline):
    """H3: chạy tác vụ đọc/xác thực/phân tích cục bộ trong luồng daemon có hạn cứng `deadline`.
    Trả `(ok_bool, result_or_None, err_or_None)`; `ok_bool=False` khi hết hạn hoặc ngoại lệ."""
    if deadline is None:
        try:
            return True, fn(), None
        except Exception as e:
            return False, None, e
    rem = deadline - time.monotonic()
    if rem <= 0.0:
        return False, None, TimeoutError("deadline_expired")
    box = {}
    ev = threading.Event()

    def _work():
        try:
            box["res"] = fn()
        except BaseException as e:
            box["err"] = e
        finally:
            ev.set()

    try:
        threading.Thread(target=_work, daemon=True).start()
    except Exception as e:
        return False, None, e
    if not ev.wait(timeout=rem):
        return False, None, TimeoutError("bounded_timeout")
    if "err" in box:
        return False, None, box["err"]
    return True, box.get("res"), None


def _is_slp_active_cfg():
    """Khớp chính xác quy tắc bật `slp_rescue` trong `sparrow_engine._safe_nonneg_float` mà không cần import sớm."""
    if not bool(CFG_OVERRIDE.get("sp_slp_rescue", False)):
        return False
    raw = CFG_OVERRIDE.get("sp_slp_max_s", DEFAULT_CFG.get("sp_slp_max_s", 1.8))
    if raw is None or isinstance(raw, bool):
        return True
    try:
        f = float(raw)
    except (TypeError, ValueError):
        # Khớp đúng `sparrow_engine._safe_nonneg_float`: chuỗi/kiểu không ép float được rơi về mặc định 1.8 > 0.0 (M1)
        return float(DEFAULT_CFG.get("sp_slp_max_s", 1.8)) > 0.0
    return math.isfinite(f) and f > 0.0


def _sparrow_deadlines(t0, time_limit, reserve, hard, eff_reserve, dump_allowance, slp_active):
    """Tính bộ mốc thời gian đơn điệu nghiêm ngặt cho Sparrow + SLP rescue + disk recovery trên mọi `(time_limit, reserve)`:
      - Luôn bảo đảm `sp_hard <= sp_join <= (sp_rescue) < close_dl <= recover_dl - 0.12 < recover_dl < dump_dl`
        (`close_pad = 0.08s` cho `val_client.close()`, `rec_pad = 0.12s` cho `_recover_from_disk()`).
      - Tôn trọng `reserve > 3.05` tùy chỉnh của caller (không lấn qua `hard` và chặn cả rescue/recover ở `hard + 2.55s`).
      - Nội suy trơn theo `eff_reserve in [2.0, 3.0]` không bước nhảy khi `reserve <= 3.05`; tại `(100, 3.0)`:
        `sp_hard=97.45 < sp_join=97.75 < sp_rescue=99.35 < close<=99.43 < recover=99.55 < dump=99.90`."""
    t_lim = max(0.0, float(time_limit))
    t_end = t0 + t_lim
    res_req = float(reserve)
    if res_req > 3.05:
        rec_margin = max(0.35, 1.4 * dump_allowance)
        recover_dl = min(t_end - min(rec_margin, max(0.10, 0.45 * t_lim)), hard + 2.55)
        sp_hard_raw = hard - 0.5
        sp_join_raw = hard
    else:
        alpha = max(0.0, min(1.0, (eff_reserve - 2.0) / 1.0))
        rec_margin = max(0.35, (1.4 - 0.5 * alpha) * dump_allowance)
        recover_dl = t_end - min(rec_margin, max(0.10, 0.45 * t_lim))
        sp_hard_raw = hard - 0.5 + 0.95 * alpha
        sp_join_raw = hard + 0.75 * alpha

    # Giữ cố định 0.20s giữa `sp_rescue_dl` và `recover_dl` (khớp đúng `close_pad=0.08s` trong `sparrow_engine.ladder`
    # + `0.12s` tối thiểu cho `_recover_from_disk()`).
    if slp_active:
        sp_rescue_dl = recover_dl - 0.20
        sp_join_cap = sp_rescue_dl
    else:
        sp_rescue_dl = None
        sp_join_cap = recover_dl - 0.12

    sp_join_dl = min(sp_join_raw, sp_join_cap)
    join_gap = min(0.30, max(0.0, 0.25 * t_lim))
    sp_hard_dl = min(sp_hard_raw, sp_join_dl - join_gap)
    return sp_hard_dl, sp_join_dl, sp_rescue_dl, recover_dl


def _emit_progress(cb, t0, kind, engine="", n_best=0, n_try=None, w_best_mm=None, detail="", extra=None):
    """Phát sự kiện tiến độ an toàn ở tiến trình cha (0 chi phí khi `cb is None`; lỗi callback không làm gián đoạn solve)."""
    if cb is None:
        return
    try:
        from interfaces import ProgressEvent, safe_emit_progress
        safe_emit_progress(cb, ProgressEvent(
            kind=kind,
            elapsed_s=max(0.0, time.monotonic() - t0),
            engine=engine,
            n_best=int(n_best),
            n_try=n_try,
            w_best_mm=w_best_mm,
            detail=detail,
            extra=extra or {},
        ))
    except Exception:
        pass


def _solve_sparrow(inp, hard, verbose, workers=None, fallback_box=None, ckpt_path=None, ckpt_key=None,
                   recover_deadline=None, sp_hard_override=None, sp_join_override=None, sp_rescue_override=None,
                   progress_cb=None, n_floor=0, t_origin=None):
    """E15–C3.1: engine sparrow; None nếu thiếu spyrrow / lỗi khởi tạo / không ra lời giải (khi đó solve() chạy đường cũ)."""
    log = {}
    out = None
    try:
        import sparrow_engine
        sp_workers = _default_sp_workers(workers)
        opts = {}
        for k_cfg, k_opt in (
            ("sp_wall_reclaim", "wall_reclaim"),
            ("sp_conc", "conc"),
            ("sp_poly_simpl", "poly_simpl"),
            ("sp_expl_frac", "expl_frac"),
            ("sp_iter_lim", "iter_no_imprv_limit"),
            ("sp_strike_lim", "strike_limit"),
            ("sp_finish_pad", "finish_pad"),
            ("sp_sym_dedup", "sym_dedup"),
            ("sp_early_term", "early_termination"),
            ("sp_n_cont_samp", "n_container_samples"),
            ("sp_n_foc_samp", "n_focussed_samples"),
            ("sp_probe_cap_frac", "probe_cap_frac"),
            ("sp_jump_cap_frac", "jump_cap_frac"),
            ("sp_soft_ceil", "soft_ceil"),
            ("sp_ws_free", "ws_free"),
            ("sp_ws_frac", "ws_frac"),
            ("sp_ws_exact", "ws_exact"),
            ("sp_ws_et", "ws_et"),
            ("sp_ws_sep1", "ws_sep1"),
            ("sp_ws_sep2", "ws_sep2"),
            ("sp_ws_e2_frac", "ws_e2_frac"),
            ("sp_slp_rescue", "slp_rescue"),
            ("sp_slp_max_margin", "slp_max_margin"),
            ("sp_slp_max_s", "slp_max_s"),
        ):
            if k_cfg in CFG_OVERRIDE:
                opts[k_opt] = CFG_OVERRIDE[k_cfg]
        slp_active = bool(opts.get("slp_rescue")) and sparrow_engine._safe_nonneg_float(opts.get("slp_max_s"), 1.8) > 0.0
        if sp_rescue_override is not None:
            sp_rescue_dl = sp_rescue_override if slp_active else None
        else:
            sp_rescue_dl = (recover_deadline - 0.20) if (recover_deadline is not None and slp_active) else None
        if sp_join_override is not None:
            sp_join = sp_join_override
        elif recover_deadline is not None:
            sp_join = min(hard, sp_rescue_dl if sp_rescue_dl is not None else (recover_deadline - 0.12))
        else:
            sp_join = hard
        sp_hard = sp_hard_override if sp_hard_override is not None else min(hard - 0.5, sp_join - 0.30)
        out = sparrow_engine.ladder(
            inp,
            max(0.0, sp_hard - time.monotonic()),
            float(CFG_OVERRIDE.get("sp_start", 0.5)),
            sp_workers,
            float(CFG_OVERRIDE.get("sp_sep", DEFAULT_CFG["sp_sep"])),
            int(CFG_OVERRIDE.get("sp_seed", 0)),
            log,
            str(CFG_OVERRIDE.get("sp_orient", DEFAULT_CFG["sp_orient"])),
            opts=opts,
            hard_deadline=sp_hard,
            join_deadline=sp_join,
            ckpt_path=ckpt_path,
            ckpt_key=ckpt_key,
            rescue_deadline=sp_rescue_dl,
            progress_cb=progress_cb,
            n_floor=n_floor,
            t_origin=t_origin,
        )
    except Exception as e:
        _safe_stderr(f"sparrow lỗi: {type(e).__name__}: {e}")
        out = None
    finally:
        # Luôn trích `_verified_json` & `_fallback_out` kể cả khi `ladder()` ném ngoại lệ (H2/L6)
        fb_out = log.pop("_fallback_out", None)
        v_json = log.pop("_verified_json", None)
        v_json_n = int(log.pop("_verified_json_n", 0) or 0)
        if fallback_box is not None:
            if v_json is not None and v_json_n >= int(fallback_box.get("verified_json_n") or 0):
                fallback_box["verified_json"] = v_json
                fallback_box["verified_json_n"] = v_json_n
            if fb_out is not None and _safe_count_sets(fb_out) >= _safe_count_sets(fallback_box.get("out")):
                fallback_box["out"] = fb_out
    # H1: xếp hạng THỐNG NHẤT mọi nguồn hợp lệ (`out`, `fb_out`, `verified_json`) kể cả khi `out` không rỗng
    # (vd `ladder` trả 12 bộ nhưng `val_overtime` vừa kiểm xong 13 bộ trong `verified_json` -> public `solve()` phải trả 13!).
    try:
        out_n = _count_sets_in_out(out) if out is not None else 0
    except MemoryError:
        out_n = 0
    try:
        fb_n = _count_sets_in_out(fb_out) if fb_out is not None else 0
    except MemoryError:
        fb_n = 0
    best_cand = out
    best_n = out_n
    if fb_out is not None and fb_n > best_n:
        best_cand = fb_out
        best_n = fb_n
    if isinstance(v_json, str) and v_json and v_json_n > best_n:
        try:
            from validator import load_json_strict
            parsed_vj = load_json_strict(v_json)
            if isinstance(parsed_vj, dict) and parsed_vj.get("placements"):
                best_cand = parsed_vj
                best_n = v_json_n
        except Exception:
            pass
    # H1 + H3: khôi phục cả checkpoint HMAC đã xác thực trên đĩa ở tầng `solve()` (không chỉ riêng CLI `dump()`)
    # với giới hạn thời gian cứng `recover_deadline` (không bao giờ treo vượt `reserve` trên tệp lớn/ổ đĩa chậm).
    ckpt_io_err = False
    ckpt_n_disk = 0
    if ckpt_path and ckpt_key:
        def _recover_from_disk():
            import sparrow_engine
            ck_n_l, ck_p_l = None, None
            for _ck_try in range(2):
                if recover_deadline is not None and time.monotonic() >= recover_deadline:
                    return None, None, None
                ck_n_l, ck_p_l = sparrow_engine._read_verified_ckpt_payload(ckpt_path, ckpt_key=ckpt_key)
                if ck_n_l is not None:
                    break
                if _ck_try == 0:
                    slp = 0.03 if recover_deadline is None else min(0.03, max(0.0, recover_deadline - time.monotonic()))
                    if slp > 0.0:
                        time.sleep(slp)
            if ck_n_l is None:
                return None, None, None
            parsed_l = None
            if int(ck_n_l) > max(best_n, n_floor) and ck_p_l:
                from validator import load_json_strict
                parsed_l = load_json_strict(ck_p_l)
            return int(ck_n_l), ck_p_l, parsed_l

        ok_rec, res_rec, _err_rec = _call_bounded(_recover_from_disk, recover_deadline)
        if not ok_rec or res_rec is None or res_rec[0] is None:
            ckpt_io_err = True
        else:
            ckpt_n_disk, ck_payload, parsed_ck = res_rec
            if ckpt_n_disk > max(best_n, n_floor) and ck_payload:
                if isinstance(parsed_ck, dict) and parsed_ck.get("placements"):
                    best_cand = parsed_ck
                    best_n = ckpt_n_disk
                    if fallback_box is not None and ckpt_n_disk >= int(fallback_box.get("verified_json_n") or 0):
                        fallback_box["verified_json"] = ck_payload
                        fallback_box["verified_json_n"] = ckpt_n_disk
                        if _safe_count_sets(parsed_ck) >= _safe_count_sets(fallback_box.get("out")):
                            fallback_box["out"] = parsed_ck
                else:
                    ckpt_io_err = True
    if fallback_box is not None:
        fallback_box["ckpt_checked"] = True
        fallback_box["ckpt_io_err"] = ckpt_io_err
        fallback_box["ckpt_n_disk"] = ckpt_n_disk
        fallback_box["returned_n"] = best_n
    out = best_cand
    if out is None:
        if verbose and log:
            try:
                _safe_stderr("sparrow_skip=" + json.dumps(log))
            except Exception as le:
                _safe_stderr(f"sparrow log lỗi: {type(le).__name__}: {le}")
        return None
    if verbose:
        try:
            _safe_stderr("sparrow=" + json.dumps(log))
        except Exception as le:
            _safe_stderr(f"sparrow log lỗi: {type(le).__name__}: {le}")
    return out


def solve(inp, time_limit=100.0, verbose=False, workers=None, t_start=None, reserve=3.0, _fallback_box=None,
          _ckpt_path=None, _ckpt_key=None, progress_cb=None):
    """time_limit là ngân sách end-to-end tính từ t_start (đồng hồ monotonic; mặc định: lúc gọi solve).
    reserve: giây dành cho kiểm lời giải + ghi file sau khi dừng tìm kiếm (mặc định 3,0 s, thu hẹp cho test ngắn).
    progress_cb: callback tùy chọn nhận `interfaces.ProgressEvent` từ tiến trình cha (mặc định None = 0 chi phí)."""
    t0 = time.monotonic() if t_start is None else t_start
    # H3: bảo đảm cửa sổ kiểm định (`sel_dl - hard`) và cửa sổ xuất bản (`dump_allowance`) LUÔN dương kể cả ở ngân sách rất ngắn (<= 2s).
    eff_reserve = max(0.0, min(float(reserve), max(0.5, 0.25 * float(time_limit))))
    eff_reserve = max(0.0, min(eff_reserve, max(0.2, 0.6 * float(time_limit))))
    hard = t0 + float(time_limit) - eff_reserve  # coordinator dừng cứng tại đây
    deadline = hard - min(1.0, max(0.2, 0.25 * max(0.0, hard - t0)))  # worker dừng mềm sớm hơn để kịp gửi kết quả
    dump_allowance = min(0.5, 0.25 * eff_reserve)
    fb = _fallback_box if _fallback_box is not None else {}
    # M4: bọc progress_cb bằng lớp kẹp đơn điệu (elapsed_s, n_best) tại tiến trình cha
    eff_cb = progress_cb
    if progress_cb is not None:
        from dataclasses import replace as _dc_replace
        _mono_state = [0.0, 0]
        _raw_cb = progress_cb

        def _mono_cb(ev):
            el = float(getattr(ev, "elapsed_s", 0.0))
            if not math.isfinite(el) or el < _mono_state[0]:
                el = _mono_state[0]
            else:
                _mono_state[0] = el
            nb = int(getattr(ev, "n_best", 0))
            if nb < _mono_state[1]:
                nb = _mono_state[1]
            else:
                _mono_state[1] = nb
            _raw_cb(_dc_replace(ev, elapsed_s=el, n_best=nb))

        eff_cb = _mono_cb

    _emit_progress(eff_cb, t0, "job_started", detail=f"time_limit={float(time_limit):.1f}s")

    # Pillar 2: nhánh giải tích hình học thuần túy cho ca đơn loại có cấu trúc (hình tròn đồng nhất,
    # hình chữ nhật đồng nhất, đa giác sát biên exact-fit). Thoát trong < 0,05 ms trên mọi bài toán đa mảnh (1000/1000 file train).
    # H1: `geo_hybrid=None` (mặc định) chỉ bật khi `engine == "sparrow"` để không phá các lệnh tái lập C1/B0-fixed.
    # C1: chạy qua `try_solve_bounded` (cô lập subprocess kill cứng cho đầu vào lớn/nhiều đỉnh) để không bao giờ xuyên `hard`.
    geo_out = None
    geo_raw_json = None
    geo_n = 0
    geo_engine = ""
    _geo_cfg = CFG_OVERRIDE.get("geo_hybrid", None)
    _geo_enabled = (CFG_OVERRIDE.get("engine") == "sparrow") if _geo_cfg is None else bool(_geo_cfg)
    if (
        _geo_enabled
        and isinstance(inp, dict)
        and isinstance(inp.get("pieces"), list)
        and len(inp["pieces"]) == 1
        and hard > time.monotonic()
    ):
        try:
            import geometric_solver
            now_g = time.monotonic()
            rem_g = max(0.0, hard - now_g)
            if geometric_solver.is_fast_inprocess_safe(inp):
                geo_dl = min(hard - 0.05, now_g + min(0.8, 0.25 * rem_g))
            else:
                geo_dl = min(hard - 0.15, now_g + min(5.0, 0.80 * rem_g))
            geo_res = geometric_solver.try_solve_bounded(inp, deadline=geo_dl) if geo_dl > now_g else None
            if geo_res is not None and geo_res.get("n_strict", 0) > 0:
                geo_out = geo_res["out"]
                geo_n = int(geo_res["n_strict"])
                geo_engine = f"geometric:{geo_res['family']}"
                # C1: lượng tử hóa, xác minh & serialize đã xong trong `try_solve_bounded` -> lưu ngay `verified_json` + HMAC ckpt
                geo_raw_json = geo_res.get("raw_json") or json.dumps(geo_out, separators=(",", ":"), allow_nan=False)
                prev_vj_n = int(fb.get("verified_json_n") or 0)
                if geo_n >= prev_vj_n:
                    fb["verified_json"] = geo_raw_json
                    fb["verified_json_n"] = geo_n
                    fb["engine_used"] = geo_engine
                if geo_n >= _safe_count_sets(fb.get("out")):
                    fb["out"] = geo_out
                fb["returned_n"] = max(int(fb.get("returned_n") or 0), geo_n)
                is_geo_final = bool(geo_res.get("proven_optimal") or geo_res.get("hit_cap"))
                # M2: nếu sắp trả ngay, `fb["verified_json"]` đã có trong RAM cho `dump()` (không chặn đĩa);
                # chỉ ghi checkpoint HMAC đĩa (có hạn cứng `_call_bounded`) khi tiếp tục chạy Sparrow/C1 phía sau.
                if (not is_geo_final) and _ckpt_path and _ckpt_key and (hard - time.monotonic()) > 0.05:
                    ck_dl = min(hard, time.monotonic() + 0.25)
                    _call_bounded(lambda: _write_hmac_ckpt_atomic(_ckpt_path, _ckpt_key, geo_raw_json, new_n=geo_n), ck_dl)
                _emit_progress(eff_cb, t0, "engine_selected", engine=geo_engine, n_best=geo_n,
                               detail=f"family={geo_res['family']}")
                _emit_progress(eff_cb, t0, "incumbent_validated", engine=geo_engine, n_best=geo_n,
                               detail=("proven_optimal" if geo_res.get("proven_optimal") else ("hit_cap" if geo_res.get("hit_cap") else "floor")))
                if is_geo_final:
                    if verbose:
                        _safe_stderr("geometric=" + json.dumps({
                            "family": geo_res["family"], "n": geo_n,
                            "proven_optimal": bool(geo_res.get("proven_optimal")),
                            "hit_cap": bool(geo_res.get("hit_cap")),
                            "t": round(time.monotonic() - t0, 3),
                        }))
                    _emit_progress(eff_cb, t0, "job_completed", engine=geo_engine, n_best=geo_n)
                    return geo_out
        except Exception:
            geo_out = None
            geo_raw_json = None
            geo_n = 0

    # Mảnh chỉ vừa tấm khi xoay xiên (vd. thanh 6100 × 5 mm trên tấm 6000 × 1500): `sparrow` kéo mảnh về nằm ngang
    # còn C1 chỉ dùng góc rời rạc, nên cả hai trả n = 0. Chuyển sang bộ xếp riêng `tilt_packer` (thuần Python + Shapely),
    # chỉ kích hoạt khi phát hiện ca này; dữ liệu rập thông thường (1000/1000 file train) không đi qua nhánh này.
    if CFG_OVERRIDE.get("tilt_fallback", True) and geo_n == 0 and hard > time.monotonic():
        try:
            import tilt_packer
            if tilt_packer.needs_tilted_fit(inp) and tilt_packer.proven_infeasible(inp):
                # Chứng minh chặt (cận Lipschitz trên hộp bao xoay) có mảnh không vừa ở mọi góc: n = 0 là tối ưu,
                # trả ngay danh sách rỗng hợp lệ (WA = L × W) để thắng phá hòa theo thời gian chạy.
                if verbose:
                    _safe_stderr("tilt_packer=" + json.dumps({"n": 0, "proven_infeasible": True,
                                                              "t": round(time.monotonic() - t0, 3)}))
                _emit_progress(eff_cb, t0, "job_completed", engine="tilt_packer", n_best=0, detail="proven_infeasible")
                return {"placements": []}
            if tilt_packer.needs_tilted_fit(inp):
                now_t = time.monotonic()
                tilt_dl = hard - min(2.0, 0.2 * max(0.0, hard - now_t))
                tilt_log = {}
                _emit_progress(eff_cb, t0, "engine_selected", engine="tilt_packer", detail="tilted_fit")
                tilt_res = tilt_packer.solve(inp, deadline=tilt_dl, log=tilt_log)
                if verbose:
                    _safe_stderr("tilt_packer=" + json.dumps({
                        "n": int(tilt_res["n_strict"]) if tilt_res else 0,
                        "variants": tilt_log.get("variants"), "max_sets": tilt_log.get("max_sets"),
                        "t": round(time.monotonic() - t0, 3),
                    }))
                if tilt_res is not None and tilt_res.get("n_strict", 0) > 0:
                    t_n = int(tilt_res["n_strict"])
                    fb["verified_json"] = tilt_res["raw_json"]
                    fb["verified_json_n"] = t_n
                    fb["engine_used"] = "tilt_packer"
                    fb["out"] = tilt_res["out"]
                    fb["returned_n"] = max(int(fb.get("returned_n") or 0), t_n)
                    _emit_progress(eff_cb, t0, "incumbent_validated", engine="tilt_packer", n_best=t_n, detail="tilted_fit")
                    _emit_progress(eff_cb, t0, "job_completed", engine="tilt_packer", n_best=t_n)
                    return tilt_res["out"]
        except Exception as te:
            if verbose:
                _safe_stderr(f"tilt_packer_error={type(te).__name__}: {te}")

    # C1 + H1: tự cấp checkpoint HMAC tạm cho lời gọi public `solve()`, dọn sạch trong `finally`,
    # và tuyệt đối KHÔNG đặt `return` bên trong `finally:` để không ghi đè incumbent hợp lệ!
    if CFG_OVERRIDE.get("engine") == "sparrow":  # E15–C3.1
        own_ckpt = not _ckpt_path
        eff_ckpt_path = _ckpt_path
        eff_ckpt_key = _ckpt_key
        if own_ckpt:
            eff_ckpt_path = os.path.join(tempfile.gettempdir(), f"nest_solve_{os.getpid()}_{uuid.uuid4().hex[:12]}.ckpt")
            eff_ckpt_key = os.urandom(32).hex()
        sp_hard_dl, sp_join_dl, sp_rescue_dl, recover_dl = _sparrow_deadlines(
            t0, time_limit, reserve, hard, eff_reserve, dump_allowance, _is_slp_active_cfg(),
        )
        try:
            out = _solve_sparrow(
                inp, hard, verbose, workers=workers, fallback_box=fb,
                ckpt_path=eff_ckpt_path, ckpt_key=eff_ckpt_key, recover_deadline=recover_dl,
                sp_hard_override=sp_hard_dl, sp_join_override=sp_join_dl, sp_rescue_override=sp_rescue_dl,
                progress_cb=eff_cb, n_floor=geo_n, t_origin=t0,
            )
        finally:
            if own_ckpt and eff_ckpt_path:
                # H1: chỉ xóa checkpoint tạm do public `solve()` tự cấp khi đã kiểm đọc thành công,
                # không gặp lỗi I/O/tài nguyên thoáng qua, và kết quả trả về >= checkpoint trên đĩa.
                safe_del_own = (
                    bool(fb.get("ckpt_checked", False))
                    and not fb.get("ckpt_io_err", False)
                    and max(int(fb.get("returned_n", 0) or 0), geo_n) >= int(fb.get("ckpt_n_disk", 0) or 0)
                )
                if safe_del_own:
                    try:
                        os.remove(eff_ckpt_path)
                    except OSError:
                        pass
                else:
                    _safe_stderr(
                        f"giữ checkpoint dự phòng do lỗi phục hồi ({eff_ckpt_path}, "
                        f"ret={fb.get('returned_n', 0)}, ckpt={fb.get('ckpt_n_disk')}, io_err={fb.get('ckpt_io_err')})"
                    )
        if out is not None:
            sp_n = _safe_count_sets(out)
            if geo_out is not None and geo_n > sp_n:
                fb["out"] = geo_out
                if geo_raw_json and geo_n >= int(fb.get("verified_json_n") or 0):
                    fb["verified_json"] = geo_raw_json
                    fb["verified_json_n"] = geo_n
                fb["returned_n"] = max(int(fb.get("returned_n") or 0), geo_n)
                fb["engine_used"] = geo_engine
                _emit_progress(eff_cb, t0, "job_completed", engine=geo_engine, n_best=geo_n)
                return geo_out
            fb["returned_n"] = max(int(fb.get("returned_n") or 0), sp_n)
            fb["engine_used"] = "sparrow:c3.1"
            _emit_progress(eff_cb, t0, "job_completed", engine="sparrow:c3.1", n_best=sp_n)
            return out
        if hard - time.monotonic() < 2.0:  # không đủ thời gian khởi động pool dự phòng -> trả sàn hình học nếu có hoặc rỗng
            if geo_out is not None:
                fb["out"] = geo_out
                if geo_raw_json and geo_n >= int(fb.get("verified_json_n") or 0):
                    fb["verified_json"] = geo_raw_json
                    fb["verified_json_n"] = geo_n
                fb["returned_n"] = max(int(fb.get("returned_n") or 0), geo_n)
                fb["engine_used"] = geo_engine
                _emit_progress(eff_cb, t0, "job_completed", engine=geo_engine, n_best=geo_n)
                return geo_out
            fb["engine_used"] = "none"
            _emit_progress(eff_cb, t0, "job_completed", engine="none", n_best=0)
            return {"placements": []}
    avail_c1 = _available_cpus()
    workers = _safe_workers(workers, 12, max(1, avail_c1 // 2))
    pre_c1_n = max(geo_n, int(fb.get("verified_json_n") or 0))
    _emit_progress(eff_cb, t0, "engine_selected", engine="raster:c1", n_best=pre_c1_n, detail=f"workers={workers}")
    results, log = [], []
    # Mọi nhánh C1 (kể cả workers=1) đều chạy cô lập qua tiến trình con + Pipe không chặn + kill cứng tại `hard` (H4)
    for v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[v] = "1"  # tiến trình con kế thừa biến môi trường này
    ctx = mp.get_context("spawn")
    local_q = queue.Queue()
    procs, p_conns, readers = [], [], []
    best_by = {}
    first_by = {}
    finished = set()

    def _record_c1_cand(wid_, r_):
        """H3 + M1: giữ lại lịch sử checkpoint theo từng worker (luôn giữ bản đầu tiên + tối đa 23 bản mới nhất,
        KHÔNG khử trùng chỉ theo (n, -length) để bản final hợp lệ có cùng mục tiêu không bị bỏ sót)."""
        if r_ is None:
            return
        if wid_ not in first_by:
            first_by[wid_] = r_
        hist = best_by.setdefault(wid_, [])
        hist.append(r_)
        if len(hist) > 23:
            del hist[:-23]
    t_loop = time.monotonic()
    try:
        import sparrow_engine as _sp_start_mod
        _bounded_start = _sp_start_mod._start_proc_bounded
    except Exception:
        _bounded_start = None
    try:
        for w in range(max(1, int(workers))):
            if time.monotonic() >= hard:
                break
            p_conn = c_conn = None
            try:
                p_conn, c_conn = ctx.Pipe(duplex=False)
                fftw = -1 if int(workers) == 1 else 1
                p = ctx.Process(target=_proc_main, args=((inp, w, deadline, fftw, dict(CFG_OVERRIDE)), c_conn), daemon=True)
                if _bounded_start is not None:
                    ok_s, err_s = _bounded_start(p, hard)
                    if not ok_s:
                        raise RuntimeError(err_s or "start_failed")
                else:
                    p.start()
            except Exception as se:
                log.append(f"worker {w} spawn lỗi: {se}")
                if p_conn is not None:
                    try:
                        p_conn.close()
                    except Exception:
                        pass
                continue
            finally:
                if c_conn is not None:
                    try:
                        c_conn.close()
                    except Exception:
                        pass
            procs.append((w, p))
            p_conns.append(p_conn)

            def _c1_reader(wid_=w, conn_=p_conn):
                try:
                    while True:
                        msg = conn_.recv()
                        local_q.put(msg)
                        if isinstance(msg, tuple) and msg and msg[0] in ("final", "error"):
                            break
                except BaseException as re:
                    local_q.put(("eof", wid_, f"{type(re).__name__}: {re}"))

            try:
                rt = threading.Thread(target=_c1_reader, daemon=True)
                rt.start()
                readers.append(rt)
            except Exception as te:
                log.append(f"worker {w} reader lỗi: {te}")
                finished.add(w)

        n_started = len(procs)
        while len(finished) < n_started and time.monotonic() < hard:
            rem = hard - time.monotonic()
            if rem <= 0.0:
                break
            try:
                kind, wid, r = local_q.get(timeout=min(0.25, rem))
            except queue.Empty:
                if not any(p.is_alive() for _, p in procs) and not any(rt.is_alive() for rt in readers):
                    break  # mọi worker & luồng đọc đã thoát
                continue
            if kind in ("ckpt", "final") and r is not None:
                _record_c1_cand(wid, r)
            if kind in ("final", "error", "eof"):
                finished.add(wid)
                if kind == "error":
                    log.append(f"worker {wid}: {r}")
    finally:
        t_loop = time.monotonic()
        for _, p in procs:
            if p.is_alive():
                try:
                    p.kill()
                except OSError:
                    pass
        for _, p in procs:
            rem_j = max(0.0, hard + 0.3 - time.monotonic())
            try:
                p.join(timeout=min(0.2, rem_j))
            except Exception:
                pass
        # H3: đồng bộ luồng đọc trước VÀ sau khi đóng `p_conns` với đếm hoàn tất rõ ràng trước khi xả `local_q`
        for rt in readers:
            rem_r = max(0.0, hard + 0.30 - time.monotonic())
            if rem_r > 0.0:
                try:
                    rt.join(timeout=min(0.15, rem_r))
                except RuntimeError:
                    pass
        for c in p_conns:
            try:
                c.close()
            except Exception:
                pass
        for rt in readers:
            if rt.is_alive():
                rem_r2 = max(0.0, hard + 0.40 - time.monotonic())
                if rem_r2 > 0.0:
                    try:
                        rt.join(timeout=min(0.05, rem_r2))
                    except RuntimeError:
                        pass
        n_readers_alive = sum(1 for rt in readers if rt.is_alive())
        if n_readers_alive:
            log.append(f"c1_readers_alive={n_readers_alive}")
        # Xả sạch mọi bản tin checkpoint/final đã vào local_q sau khi các luồng đọc đã dừng (H2/H3)
        while True:
            try:
                kind, wid, r = local_q.get_nowait()
            except queue.Empty:
                break
            if kind in ("ckpt", "final") and r is not None:
                _record_c1_cand(wid, r)
            if kind in ("final", "error", "eof"):
                finished.add(wid)
                if kind == "error":
                    log.append(f"worker {wid}: {r}")
    n_started = len(procs)
    log.append(f"loop_end={t_loop - t0:.2f}s join_end={time.monotonic() - t0:.2f}s")
    results = []
    for wid_ in sorted(set(best_by) | set(first_by)):
        seen_ids = set()
        for cand in ([first_by[wid_]] if wid_ in first_by else []) + best_by.get(wid_, []):
            if id(cand) not in seen_ids:
                seen_ids.add(id(cand))
                results.append(cand)
    if len(finished) < n_started:
        log.append(f"{n_started - len(finished)} worker không kịp kết thúc, đã dừng cứng")
    sel_dl = t0 + float(time_limit) - dump_allowance
    out, rep = select_valid(inp, results, verbose, deadline=sel_dl, verify_serialized=True)
    if rep.get("valid") and int(rep.get("n_strict") or 0) > int(fb.get("verified_json_n") or 0):
        vj = rep.get("verified_json")
        if vj:
            fb["verified_json"] = vj
            fb["verified_json_n"] = int(rep["n_strict"])
            fb["out"] = out
    elif int(fb.get("verified_json_n") or 0) > int(rep.get("n_strict") or 0):
        # H1: nếu đường fallback C1 ra kết quả kém hơn nghiệm đã kiểm định từ Sparrow, trả nghiệm tốt hơn cho caller!
        if fb.get("out") is not None:
            out = fb["out"]
        elif isinstance(fb.get("verified_json"), str) and fb["verified_json"]:
            try:
                from validator import load_json_strict
                parsed_fb = load_json_strict(fb["verified_json"])
                if isinstance(parsed_fb, dict) and parsed_fb.get("placements"):
                    out = parsed_fb
            except Exception:
                pass
    log.append(f"select_end={time.monotonic() - t0:.2f}s")
    if verbose:
        try:
            ns = sorted((r[0] for r in results if r is not None), reverse=True)
            gi = [(r[3].get("n_greedy"), r[0], r[3].get("t_greedy_end")) for r in results if r is not None]
            dg = [{k: r[3].get(k) for k in ("res", "g_runs", "g_ns", "t_gbest", "rr_tries", "rr_acc", "t_rr_acc")}
                  for r in results if r is not None]
            _safe_stderr("diag=" + json.dumps(dg))
            _safe_stderr(f"n={rep['n_strict']} all={ns} greedy->final={gi} t={time.monotonic() - t0:.1f}s {'; '.join(log)}")
        except Exception as le:
            _safe_stderr(f"diag log lỗi: {type(le).__name__}: {le}")
    c1_n = int(rep.get("n_strict") or 0) if rep.get("valid") else 0
    cur_out_n = max(c1_n, _safe_count_sets(out))
    c1_improved = c1_n > 0 and c1_n > pre_c1_n
    # L4: giữ `geo_out` khi hòa điểm với C1 để `solve()`, `fb["verified_json"]`, `fb["engine_used"]` và CLI `dump()` đồng nhất 100%
    if geo_out is not None and (geo_n > cur_out_n or (geo_n == cur_out_n and not c1_improved)):
        fb["out"] = geo_out
        if geo_raw_json and geo_n >= int(fb.get("verified_json_n") or 0):
            fb["verified_json"] = geo_raw_json
            fb["verified_json_n"] = geo_n
        fb["returned_n"] = max(int(fb.get("returned_n") or 0), geo_n)
        fb["engine_used"] = geo_engine
        _emit_progress(eff_cb, t0, "job_completed", engine=geo_engine, n_best=geo_n)
        return geo_out
    fb["returned_n"] = max(int(fb.get("returned_n") or 0), cur_out_n)
    if c1_improved or (c1_n > 0 and c1_n == cur_out_n and not fb.get("engine_used")):
        fb["engine_used"] = "raster:c1"
    elif not fb.get("engine_used"):
        fb["engine_used"] = "raster:c1" if cur_out_n > 0 else "none"
    if c1_improved:
        _emit_progress(eff_cb, t0, "incumbent_validated", engine=fb["engine_used"], n_best=c1_n, detail="raster:c1")
    _emit_progress(eff_cb, t0, "job_completed", engine=fb["engine_used"], n_best=cur_out_n)
    return out


def _count_sets_in_out(out):
    """Đếm số bộ danh nghĩa an toàn với `set_id` unhashable hay `out` dị dạng (H4),
    NHƯNG luôn truyền thẳng `MemoryError` (H1) để caller đánh dấu trạng thái checkpoint bất định."""
    try:
        if not isinstance(out, dict):
            return 0
        ps = out.get("placements")
        if not isinstance(ps, list) or not ps:
            return 0
        sids = set()
        for p in ps:
            if isinstance(p, dict) and "set_id" in p:
                sid = p.get("set_id")
                if isinstance(sid, (int, str)) and not isinstance(sid, bool):
                    sids.add(sid)
        return len(sids)
    except (TypeError, ValueError, KeyError, AttributeError):
        return 0


def dump(out, path, inp=None, expected_n=None, fallback_out=None, deadline=None, verified_ckpt=None,
         verified_json=None, verified_json_n=0, verified_ckpt_key=None, _result_info=None):
    """Ghi JSON (làm tròn 9 chữ số, cấm NaN/Inf), ghi tạm rồi os.replace.
    Nếu có inp: đọc lại file tạm, kiểm bằng validator strict + đúng số bộ kỳ vọng (`expected_n`);
    khi có `deadline` (đồng hồ monotonic), kiểm định chạy qua tiến trình cô lập có hạn cứng.
    Giao thức checkpoint tự phục hồi & xếp hạng theo số bộ (H1): xếp mọi nguồn dự phòng (`verified_ckpt`,
    `verified_json`, `fallback_out`) giảm dần theo số bộ đã kiểm định, đồng thời báo trạng thái đọc checkpoint
    ra `_result_info` để CLI không bao giờ xóa checkpoint đĩa nếu đọc thoáng qua bị lỗi hoặc bản xuất thấp hơn."""
    def fmt(x):
        return float(f"{x:.9f}")

    def rounded(o):
        ps = []
        for p in o["placements"]:
            q = dict(p)
            if "vertices" in q:
                q["vertices"] = [[fmt(x), fmt(y)] for x, y in q["vertices"]]
            else:
                q["center"] = [fmt(c) for c in q["center"]]
            ps.append(q)
        return {"placements": ps}

    def _read_verified_ckpt():
        """Mở trực tiếp checkpoint đĩa ở chế độ nhị phân (không dùng os.path.exists tránh nuốt lỗi I/O),
        xác thực HMAC-SHA256 và bắt cả UnicodeDecodeError (H2). Trả `(n_sets, payload_str, had_io_error)`."""
        if not (verified_ckpt and verified_ckpt_key):
            return 0, None, False
        try:
            with open(verified_ckpt, "rb") as cf:
                raw_bytes = cf.read()
        except FileNotFoundError:
            return 0, None, False
        except (OSError, MemoryError) as e:
            _safe_stderr(f"[dump] lỗi I/O hoặc tài nguyên đọc verified_ckpt: {e}")
            return 0, None, True
        try:
            if b"\n" not in raw_bytes:
                _safe_stderr("[dump] từ chối verified_ckpt: thiếu chữ ký HMAC")
                return 0, None, False
            mac_b, payload_b = raw_bytes.split(b"\n", 1)
            mac = mac_b.decode("ascii").strip()
            expected_mac = hmac.new(
                verified_ckpt_key.encode("utf-8"), payload_b, hashlib.sha256,
            ).hexdigest()
            if not hmac.compare_digest(mac, expected_mac):
                _safe_stderr("[dump] từ chối verified_ckpt: chữ ký HMAC-SHA256 không khớp")
                return 0, None, False
            payload = payload_b.decode("utf-8")
            from validator import load_json_strict
            parsed_ck = load_json_strict(payload)
            if isinstance(parsed_ck, dict) and isinstance(parsed_ck.get("placements"), list) and parsed_ck["placements"]:
                return _count_sets_in_out(parsed_ck), payload, False
        except (MemoryError, OSError) as e:
            # Lỗi tài nguyên thoáng qua (M4): đánh dấu indeterminate (had_io_err=True) để cấm xóa checkpoint trên đĩa!
            _safe_stderr(f"[dump] lỗi tài nguyên giải mã verified_ckpt: {e}")
            return 0, None, True
        except (UnicodeDecodeError, ValueError, KeyError, TypeError) as e:
            _safe_stderr(f"[dump] lỗi giải mã verified_ckpt: {e}")
        return 0, None, False

    tmp = f"{path}.tmp{os.getpid()}.{uuid.uuid4().hex[:8]}"
    has_out_items = isinstance(out, dict) and isinstance(out.get("placements"), list) and bool(out["placements"])
    try:
        out_nom = _count_sets_in_out(out) if has_out_items else 0
    except MemoryError:
        out_nom = 0

    # H3: đọc/xác thực checkpoint đĩa có giới hạn thời gian cứng TRƯỚC hạn `deadline` (bỏ qua nếu đã sát/quá hạn)
    if verified_ckpt and verified_ckpt_key:
        ckpt_read_dl = None
        if deadline is not None:
            now_ck = time.monotonic()
            rem_ck = deadline - now_ck
            if rem_ck > 0.0:
                ckpt_read_dl = now_ck + min(rem_ck, max(0.04, 0.5 * rem_ck))
            else:
                ckpt_read_dl = now_ck - 1.0
        ok_ck, res_ck, _err_ck = _call_bounded(_read_verified_ckpt, ckpt_read_dl)
        if ok_ck and res_ck is not None:
            ckpt_n_disk, ckpt_payload_cached, ckpt_io_err = res_ck
        else:
            ckpt_n_disk, ckpt_payload_cached, ckpt_io_err = 0, None, True
    else:
        ckpt_n_disk, ckpt_payload_cached, ckpt_io_err = 0, None, False
    vmem_n = int(verified_json_n or 0) if isinstance(verified_json, str) and verified_json else 0
    try:
        fb_n = _count_sets_in_out(fallback_out) if fallback_out is not None else 0
    except MemoryError:
        fb_n = 0

    # Xếp hạng THỐNG NHẤT mọi ứng viên KHÔNG RỖNG theo số bộ giảm dần (H1):
    # - Ứng viên mạnh hơn (kể cả fallback_out khi out rỗng hoặc nhỏ hơn) LUÔN được kiểm trước.
    # - Bản rỗng `{"placements": []}` LUÔN đứng cuối cùng, chỉ xuất khi mọi ứng viên dương đều hỏng.
    ranked_nonempty = []
    if ckpt_n_disk > 0:
        ranked_nonempty.append((ckpt_n_disk, 5, ("verified_ckpt", None, ckpt_n_disk)))
    if vmem_n > 0:
        ranked_nonempty.append((vmem_n, 4, ("verified_mem", None, vmem_n)))
    if has_out_items:
        out_exp = expected_n if (expected_n is not None and expected_n > 0) else 1
        ranked_nonempty.append((out_nom, 3, ("rounded", lambda: rounded(out), out_exp)))
        ranked_nonempty.append((out_nom, 2, ("raw", lambda: out, out_exp)))
    if fallback_out is not None and fb_n > 0:
        ranked_nonempty.append((fb_n, 1, ("fallback", lambda: fallback_out, 1)))
    ranked_nonempty.sort(key=lambda x: (x[0], x[1]), reverse=True)

    # H3: khi đã sát/quá hạn cứng (`<= 0.10s`), ưu tiên tuyệt đối các payload đã kiểm định sẵn (xuất bản < 1 ms)
    # và bỏ qua ngay bước làm tròn/tuần tự hóa/ghi đĩa nặng của ứng viên chưa kiểm định TRƯỚC khi gọi `make()`!
    if deadline is not None and (deadline - time.monotonic()) <= 0.10:
        ranked_nonempty.sort(key=lambda x: (1 if x[2][0] in ("verified_ckpt", "verified_mem") else 0, x[0], x[1]), reverse=True)
    candidates = [c for _, _, c in ranked_nonempty]
    candidates.append(("empty", lambda: {"placements": []}, 0))

    preverified_tags = ("verified_ckpt", "verified_mem")
    verified_tmp = False
    published_n = 0
    published_tmp = None
    created_tmps = []
    for idx, (tag, make, exp_n) in enumerate(candidates):
        tmp_c = f"{tmp}.{idx}"
        if tag == "verified_ckpt":
            ckpt_n, payload_s = ckpt_n_disk, ckpt_payload_cached
            if ckpt_n > 0 and payload_s and (exp_n is None or ckpt_n >= exp_n):
                # H1: KHÔNG BAO GIỜ bỏ qua payload đã xác thực sẵn trong RAM để rơi xuống `empty` chỉ vì chạm `deadline`;
                # cấp cửa sổ ghi ngắn có chặn cứng (`>= 0.08s`) để xuất bản nghiệm hợp lệ tốt nhất thay vì phá hủy incumbent!
                w_dl_ck = max(deadline, time.monotonic() + 0.08) if deadline is not None else None
                def _write_ckpt_tmp(tc=tmp_c, ps=payload_s):
                    with open(tc, "w", encoding="utf-8") as mf:
                        mf.write(ps)
                    return True
                ok_w, _, err_w = _call_bounded(_write_ckpt_tmp, w_dl_ck)
                if ok_w:
                    created_tmps.append(tmp_c)
                    verified_tmp = True
                    published_n = ckpt_n
                    published_tmp = tmp_c
                    break
                if not isinstance(err_w, TimeoutError):
                    created_tmps.append(tmp_c)
                _safe_stderr(f"[dump] lỗi/quá hạn ghi payload verified_ckpt: {err_w}")
            continue
        if tag == "verified_mem":
            # H1: giữ nguyên quyền ưu tiên xuất bản `verified_mem` đã kiểm định sẵn trong RAM trước `empty` kể cả sát/quá hạn
            w_dl_mem = max(deadline, time.monotonic() + 0.08) if deadline is not None else None
            skip_reparse = (deadline is not None and (deadline - time.monotonic()) <= 0.08)
            def _write_vmem_tmp(tc=tmp_c, skip_rp=skip_reparse):
                with open(tc, "w", encoding="utf-8") as mf:
                    mf.write(verified_json)
                if not skip_rp:
                    from validator import load_json_strict
                    parsed = load_json_strict(verified_json)
                    if not (isinstance(parsed, dict) and isinstance(parsed.get("placements"), list) and parsed["placements"]):
                        return 0
                    return _count_sets_in_out(parsed)
                return vmem_n
            ok_m, mn_res, err_m = _call_bounded(_write_vmem_tmp, w_dl_mem)
            if ok_m and isinstance(mn_res, int) and mn_res > 0 and (exp_n is None or mn_res >= exp_n):
                created_tmps.append(tmp_c)
                verified_tmp = True
                published_n = mn_res
                published_tmp = tmp_c
                break
            if not isinstance(err_m, TimeoutError):
                created_tmps.append(tmp_c)
            _safe_stderr(f"[dump] lỗi/quá hạn ghi verified_json RAM: {err_m}")
            continue
        if tag != "empty" and inp is not None and deadline is not None and (deadline - time.monotonic()) <= 0.05:
            # H3: kiểm tra hạn cứng TRƯỚC khi dựng `rounded(out)` / tuần tự hóa JSON nặng
            _safe_stderr(f"[dump] sát/quá hạn cứng trước serialize, bỏ qua ({tag}) để kịp xuất bản phương án sẵn có")
            continue
        # M4: bọc dựng ứng viên + tuần tự hóa JSON + ghi tệp tạm trong `_call_bounded` để không vượt hạn trên nghiệm lớn/ổ chậm
        cand_write_dl = (
            (max(deadline, time.monotonic() + 0.08) if tag == "empty" else (deadline - 0.05))
            if deadline is not None else None
        )
        def _build_and_write(mk=make, tc=tmp_c):
            c_obj = mk()
            with open(tc, "w", encoding="utf-8") as f:
                json.dump(c_obj, f, allow_nan=False)
            return c_obj
        ok_bw, cand, err_bw = _call_bounded(_build_and_write, cand_write_dl)
        if not ok_bw:
            if not isinstance(err_bw, TimeoutError):
                created_tmps.append(tmp_c)
            _safe_stderr(f"[dump] không ghi được ({tag}): {type(err_bw).__name__}: {err_bw}")
            continue
        created_tmps.append(tmp_c)
        if inp is None:
            # M1: vẫn tôn trọng hợp đồng `exp_n` ngay cả khi không truyền `inp`
            cand_n = _count_sets_in_out(cand)
            if exp_n is None or cand_n >= exp_n or tag == "empty":
                verified_tmp = True
                published_n = cand_n
                published_tmp = tmp_c
                break
            continue
        if tag == "empty":
            if isinstance(cand, dict) and cand == {"placements": []}:
                verified_tmp = True
                published_n = 0
                published_tmp = tmp_c
                break
            continue
        try:
            # Mọi ứng viên dương chỉ được chấp nhận khi hợp lệ và đạt `>= exp_n` (tối thiểu 1 bộ; với `out` có `expected_n > 0`
            # phải đạt >= expected_n để không xuất lặng lẽ bản kém hơn nếu không qua fallback).
            if deadline is not None:
                rem_left = deadline - time.monotonic()
                if rem_left <= 0.05:
                    _safe_stderr(f"[dump] sát hạn cứng, bỏ qua kiểm định ({tag}) để kịp ghi phương án dự phòng")
                    continue
                n_rem = max(1, sum(1 for t_, _, _ in candidates[idx:] if t_ not in preverified_tags and t_ != "empty"))
                cand_dl = min(deadline - 0.05, time.monotonic() + rem_left * (0.55 if n_rem > 1 else 0.90))
                import sparrow_engine
                valid, n_strict, verr = sparrow_engine.bounded_vcheck_file(inp, tmp_c, cand_dl)
                if verr is not None:
                    _safe_stderr(f"[dump] kiểm định có hạn ({tag}) lỗi/quá hạn: {verr}")
                    continue
                if valid and (exp_n is None or n_strict >= exp_n):
                    verified_tmp = True
                    published_n = int(n_strict)
                    published_tmp = tmp_c
                    break
            else:
                from validator import check as vcheck, load_json_strict
                with open(tmp_c, encoding="utf-8") as f:
                    rep = vcheck(inp, load_json_strict(f.read()))
                if rep["valid"] and (exp_n is None or rep["n_strict"] >= exp_n):
                    verified_tmp = True
                    published_n = int(rep["n_strict"])
                    published_tmp = tmp_c
                    break
        except Exception as e:
            _safe_stderr(f"[dump] lỗi kiểm lại file tạm ({tag}): {e}")
            continue
        _safe_stderr(f"[dump] bản ghi ({tag}) không hợp lệ hoặc lệch số bộ sau serialize, thử phương án dự phòng")

    if not verified_tmp or published_tmp is None:
        for tc in created_tmps:
            try:
                os.remove(tc)
            except OSError:
                pass
        raise RuntimeError(f"dump thất bại: không có ứng viên hợp lệ để xuất ra {path}")
    # M4: xuất bản nguyên tử `os.replace` có giới hạn thời gian TRƯỚC khi dọn các file tạm dư để không phí thời gian trước xuất bản
    rep_dl = max(deadline, time.monotonic() + 0.15) if deadline is not None else None
    ok_rep, _, err_rep = _call_bounded(lambda: os.replace(published_tmp, path), rep_dl)
    if not ok_rep:
        try:
            os.remove(published_tmp)
        except OSError:
            pass
        raise RuntimeError(f"os.replace thất bại ({published_tmp} -> {path}): {err_rep}")
    for tc in created_tmps:
        if tc != published_tmp:
            if deadline is not None and time.monotonic() >= deadline + 0.05:
                break
            try:
                os.remove(tc)
            except OSError:
                pass
    if _result_info is not None:
        _result_info["published_n"] = published_n
        _result_info["ckpt_n_disk"] = ckpt_n_disk
        _result_info["ckpt_io_err"] = ckpt_io_err


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("input")
    ap.add_argument("output")
    ap.add_argument("--time", type=float, default=100.0)
    ap.add_argument("-v", action="store_true")
    ap.add_argument("--workers", type=int, default=None)
    ap.add_argument("--override", default="", help='JSON ép cấu hình, vd {"res": 3.0} (chỉ cho thí nghiệm)')
    a = ap.parse_args()
    if a.override:
        CFG_OVERRIDE.update(json.loads(a.override))
    from validator import load_json_strict
    with open(a.input, encoding="utf-8") as f:
        inp = load_json_strict(f.read())
    fallback_box = {}
    # Tên file & khóa HMAC bí mật duy nhất cho riêng lần chạy (PID + UUID + 256-bit random key, C1/H1/H4)
    ckpt_path = f"{a.output}.ckpt.{os.getpid()}.{uuid.uuid4().hex[:12]}"
    ckpt_key = os.urandom(32).hex()
    published = False
    dump_info = {}
    try:
        try:
            out = solve(
                inp, a.time, a.v, a.workers, t_start=T_ENTRY,
                _fallback_box=fallback_box, _ckpt_path=ckpt_path, _ckpt_key=ckpt_key,
            )
        except Exception as e:  # lỗi bất ngờ: vẫn ghi lời giải hợp lệ (ckpt HMAC hoặc rỗng) thay vì không có file
            out = {"placements": []}
            _safe_stderr(f"solve lỗi: {type(e).__name__}: {e}")
        try:
            try:
                exp_n = _count_sets_in_out(out)
            except MemoryError:
                exp_n = 0
            dump_dl = T_ENTRY + float(a.time) - 0.1
            dump(
                out, a.output, inp, expected_n=exp_n, fallback_out=fallback_box.get("out"),
                deadline=dump_dl, verified_ckpt=ckpt_path,
                verified_json=fallback_box.get("verified_json"),
                verified_json_n=fallback_box.get("verified_json_n", 0),
                verified_ckpt_key=ckpt_key,
                _result_info=dump_info,
            )
            published = True
        except Exception as e:
            _safe_stderr(f"dump lỗi: {type(e).__name__}: {e}")
            _flush_stderr(0.05)
            sys.exit(1)
    finally:
        # Chỉ xóa checkpoint khi xuất bản thành công, không gặp lỗi I/O đọc checkpoint, và bản xuất >= checkpoint (H1)
        safe_to_delete = (
            published
            and not dump_info.get("ckpt_io_err", False)
            and dump_info.get("published_n", 0) >= dump_info.get("ckpt_n_disk", 0)
        )
        if safe_to_delete:
            try:
                os.remove(ckpt_path)
            except OSError:
                pass
    if a.v:
        _safe_stderr(f"wall={time.monotonic() - T_ENTRY:.2f}s")
    _flush_stderr(0.05)
