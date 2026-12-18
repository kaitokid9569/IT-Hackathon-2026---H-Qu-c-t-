"""Web Demo & Bàn kiểm định trực quan (Pillar 3 — chỉ dùng Python stdlib, chạy 100% offline).

Khởi chạy:
    python web/server.py
Sau đó mở: http://127.0.0.1:8000 (trang giới thiệu) hoặc http://127.0.0.1:8000/app (bàn tối ưu).
"""
from __future__ import annotations

import atexit
from collections import deque
import ctypes
from dataclasses import dataclass, field
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlsplit
import uuid

WEB_DIR = Path(__file__).resolve().parent
NEST_DIR = WEB_DIR.parent
STATIC_DIR = WEB_DIR / "static"
DEFAULT_DEMOS_DIR = WEB_DIR / "demos"
DEFAULT_DATA_DIR = Path(os.environ.get("NEST_DATA", NEST_DIR.parent / "data" / "ITHackathon" / "train"))
DEFAULT_WORKER_PY = WEB_DIR / "job_worker.py"

if str(NEST_DIR) not in sys.path:
    sys.path.insert(0, str(NEST_DIR))

import validator  # noqa: E402

# Giới hạn an toàn chống DoS
MAX_INPUT_BODY = 5 * 1024 * 1024
MAX_CHECK_BODY = 8 * 1024 * 1024
MAX_RESULT_BYTES = 10 * 1024 * 1024
MAX_CONNS = 32
MAX_CHECKS = 2
SOCKET_TIMEOUT_S = 10.0
MAX_PIECES = 200
MAX_INPUT_VERTS = 10_000
MAX_PID_LEN = 256
MAX_PLACEMENTS = 20_000
MAX_OUTPUT_VERTS = 100_000
MAX_DIAG_VIOLATIONS = 200
MAX_RING_EVENTS = 250
MAX_STDOUT_LINE = 16_384
MAX_FINISHED_JOBS = 4
JOB_TTL_S = 1800.0
MAX_BODY_READ_S = 20.0
MAX_JSON_DEPTH = 64
CHECK_TIMEOUT_S = 12.0
INPROC_CHECK_MAX_PL = 250
INPROC_CHECK_MAX_VERTS = 128
HARD_COMPETITION_S = 120.0
WATCHDOG_CAP_S = 125.0

SAFE_JSON_NAME_RE = re.compile(r"\A[A-Za-z0-9_.-]+\.json\Z")
SAFE_ID_RE = re.compile(r"\A[A-Za-z0-9_-]{1,64}\Z")
DIGITS_RE = re.compile(r"\A[0-9]+\Z")
SURROGATE_RE = re.compile(r"[\ud800-\udfff]")
TERMINAL_STATES = frozenset({"completed", "cancelled", "timed_out", "failed"})

# Danh sách tĩnh duy nhất được phép phục vụ (không dùng SimpleHTTPRequestHandler để tránh lộ file/thư mục ngoài ý muốn)
STATIC_ASSETS: Dict[str, Tuple[str, str]] = {
    "/": ("landing.html", "text/html; charset=utf-8"),
    "/landing.css": ("landing.css", "text/css; charset=utf-8"),
    "/landing.js": ("landing.js", "application/javascript; charset=utf-8"),
    "/app": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
    "/logo.svg": ("logo.svg", "image/svg+xml"),
}

CSP_HEADER = (
    "default-src 'self'; "
    "img-src 'self' data: blob:; "
    "style-src 'self'; "
    "script-src 'self'; "
    "connect-src 'self'; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "frame-ancestors 'none'; "
    "form-action 'none'"
)

# Riêng landing page: cho phép nhúng video YouTube (chế độ không cookie) làm nền hero.
LANDING_CSP_HEADER = CSP_HEADER + "; frame-src https://www.youtube-nocookie.com"
LANDING_ROUTES = {"/"}


def _reject_json_const(c: str):
    raise ValueError(f"giá trị không hữu hạn trong JSON: {c}")


def _parse_finite_float(s: str) -> float:
    v = float(s)
    if not math.isfinite(v):
        raise ValueError(f"số thực tràn biên hữu hạn: {s}")
    return v


def _load_json_finite(text: str) -> Any:
    """M2: từ chối cả NaN/Infinity lẫn literal tràn float64 như `1e309` / `-1e309`."""
    return json.loads(text, parse_constant=_reject_json_const, parse_float=_parse_finite_float)


def _check_json_depth(obj: Any, max_depth: int = MAX_JSON_DEPTH) -> bool:
    """M3/R2-H2: kiểm độ sâu JSON lặp (không đệ quy) và chặn lone UTF-16 surrogate (`\\uD800`–`\\uDFFF`)."""
    stack: List[Tuple[Any, int]] = [(obj, 0)]
    while stack:
        cur, d = stack.pop()
        if d > max_depth:
            return False
        if isinstance(cur, str):
            if SURROGATE_RE.search(cur):
                return False
        elif isinstance(cur, list):
            for x in cur:
                if isinstance(x, (list, dict)):
                    stack.append((x, d + 1))
                elif isinstance(x, str) and SURROGATE_RE.search(x):
                    return False
        elif isinstance(cur, dict):
            for k, v in cur.items():
                if isinstance(k, str) and SURROGATE_RE.search(k):
                    return False
                if isinstance(v, (list, dict)):
                    stack.append((v, d + 1))
                elif isinstance(v, str) and SURROGATE_RE.search(v):
                    return False
    return True


def _norm_nums(obj: Any) -> Any:
    """M3: chuẩn hóa lặp (không đệ quy) `0.0` / `-0.0` / float nguyên thành `int` cho `_canonical_hash`."""
    def _atom(v: Any) -> Any:
        # R3-H1: chỉ ép float nguyên trong phạm vi JS safe integer (<= 2^53 - 1) để khớp JSON.stringify
        # và chặn phình 309 chữ số từ `1e308` (~125x RAM/CPU DoS)
        if isinstance(v, float) and not isinstance(v, bool) and math.isfinite(v) and v.is_integer() and abs(v) <= 9_007_199_254_740_991:
            return int(v)
        return v

    if not isinstance(obj, (list, dict)):
        return _atom(obj)
    root: Any = [] if isinstance(obj, list) else {}
    stack: List[Tuple[Any, Any]] = [(obj, root)]
    while stack:
        src, dst = stack.pop()
        if isinstance(src, list):
            for x in src:
                if isinstance(x, list):
                    ch: Any = []
                    dst.append(ch)
                    stack.append((x, ch))
                elif isinstance(x, dict):
                    ch = {}
                    dst.append(ch)
                    stack.append((x, ch))
                else:
                    dst.append(_atom(x))
        else:
            for k, v in src.items():
                if isinstance(v, list):
                    ch = []
                    dst[k] = ch
                    stack.append((v, ch))
                elif isinstance(v, dict):
                    ch = {}
                    dst[k] = ch
                    stack.append((v, ch))
                else:
                    dst[k] = _atom(v)
    return root


def _canonical_hash(obj: Any) -> str:
    # R3-H1: chỉ băm đúng trường hình học chuẩn `{L, W, pieces[{id, quantity, radius, vertices, circle}]}`
    # để khóa băm luôn bị chặn bởi `_check_input_bounds` (<= 200 mảnh, <= 10.000 đỉnh), miễn nhiễm khóa rác 5 MB
    target = obj
    if isinstance(obj, dict) and "L" in obj and "W" in obj and isinstance(obj.get("pieces"), list):
        pcs = []
        for p in obj["pieces"]:
            if isinstance(p, dict):
                pcs.append({k: p[k] for k in ("id", "quantity", "radius", "vertices") if k in p})
            else:
                pcs.append(p)
        target = {"L": obj["L"], "W": obj["W"], "pieces": pcs}
    raw = json.dumps(_norm_nums(target), sort_keys=True, separators=(",", ":"), allow_nan=False, ensure_ascii=True).encode("ascii")
    return hashlib.sha256(raw).hexdigest()


def _sanitize_msg(msg: str, max_len: int = 240) -> str:
    # L4/R2-H2/R2-L6: thay lone surrogate, cắt trước regex và ẩn đường dẫn Windows (\\, /, dấu cách) & UNC
    s = str(msg or "")[: max(max_len * 4, 256)].encode("utf-8", "replace").decode("utf-8")
    s = s.replace("\r", " ").replace("\n", " ").strip()
    # R3-L2: ưu tiên chặn đường dẫn Windows mở rộng `\\?\C:\...` / `\\.\C:\...` trước quy tắc UNC chung
    s = re.sub(r"\\\\[?.]\\[A-Za-z]:[\\/][^'\"\r\n:;,()]+", "<path>", s)
    s = re.sub(r"\\\\[^'\"\r\n:;,()]+", "<path>", s)
    s = re.sub(r"[A-Za-z]:[\\/][^'\"\r\n:;,()]+", "<path>", s)
    s = re.sub(r"/[A-Za-z0-9_./-]{12,}", "<path>", s)
    if len(s) > max_len:
        s = s[: max_len - 3] + "..."
    return s


def _check_input_bounds(inp: Any) -> Optional[str]:
    if not isinstance(inp, dict):
        return "Đầu vào phải là JSON object"
    L, W = inp.get("L"), inp.get("W")
    if not (validator._is_num(L) and validator._is_num(W)):
        return "Kích thước tấm vải L/W không hợp lệ"
    Lf, Wf = float(L), float(W)
    if not (1.0 <= Lf <= 1e7 and 1.0 <= Wf <= 1e7):
        return "Kích thước L/W phải nằm trong [1, 10^7] mm trên giao diện Web"
    pieces = inp.get("pieces")
    if not isinstance(pieces, list):
        return "Trường pieces phải là mảng"
    if len(pieces) > MAX_PIECES:
        return f"Số loại mảnh ({len(pieces)}) vượt giới hạn Web ({MAX_PIECES})"
    tot_v = 0
    for k, p in enumerate(pieces):
        if not isinstance(p, dict):
            return f"pieces[{k}] không phải object"
        pid = p.get("id")
        if not isinstance(pid, str) or not pid or len(pid) > MAX_PID_LEN:
            return f"pieces[{k}]: id phải là chuỗi độ dài 1..{MAX_PID_LEN}"
        if "quantity" in p and (isinstance(p["quantity"], (list, dict, str, bool)) or p["quantity"] is None):
            return f"pieces[{k}]: quantity phải là số nguyên"
        if "radius" in p and (isinstance(p["radius"], (list, dict, str, bool)) or p["radius"] is None):
            return f"pieces[{k}]: radius phải là số thực"
        if "circle" in p:
            if not isinstance(p["circle"], bool):
                return f"pieces[{k}]: circle phải là boolean"
            if p["circle"] and "radius" not in p:
                return f"pieces[{k}]: mảnh circle phải có radius"
        if "vertices" in p:
            vs = p["vertices"]
            if not isinstance(vs, list):
                return f"pieces[{k}]: vertices phải là mảng"
            tot_v += len(vs)
            if tot_v > MAX_INPUT_VERTS:
                return f"Tổng số đỉnh đầu vào vượt giới hạn Web ({MAX_INPUT_VERTS})"
    return None


def _check_output_bounds(out: Any) -> Optional[str]:
    if not isinstance(out, dict):
        return "Lời giải phải là JSON object"
    ps = out.get("placements")
    if not isinstance(ps, list):
        return "Trường placements phải là mảng"
    if len(ps) > MAX_PLACEMENTS:
        return f"Số placement ({len(ps)}) vượt giới hạn Web ({MAX_PLACEMENTS})"
    tot_v = 0
    for pl in ps:
        if not isinstance(pl, dict):
            continue
        # H1/R2-M2: chặn khuếch đại bộ nhớ/response qua `set_id`/`piece_id` siêu dài, số nguyên > 64-bit hoặc list/dict
        for key in ("set_id", "piece_id"):
            val = pl.get(key)
            if isinstance(val, (list, dict)):
                return f"Trường {key} không được là mảng/object"
            if isinstance(val, int) and not isinstance(val, bool) and val.bit_length() > 63:
                return f"Giá trị {key} vượt giới hạn số nguyên 64-bit"
            if isinstance(val, str) and len(val) > MAX_PID_LEN:
                return f"Độ dài {key} vượt giới hạn Web ({MAX_PID_LEN} ký tự)"
        if isinstance(pl.get("vertices"), list):
            tot_v += len(pl["vertices"])
            if tot_v > MAX_OUTPUT_VERTS:
                return f"Tổng số đỉnh trong lời giải vượt giới hạn Web ({MAX_OUTPUT_VERTS})"
    return None


def _spyrrow_info() -> Tuple[bool, Optional[str]]:
    try:
        import spyrrow
        return True, str(getattr(spyrrow, "__version__", "unknown"))
    except Exception:
        return False, None


def normalize_check(
    rep: Dict[str, Any],
    inp: Dict[str, Any],
    input_mode: str,
    input_hash: str,
    *,
    time_verified: bool = False,
    wall_seconds: Optional[float] = None,
    solver_seconds: Optional[float] = None,
    engine_used: str = "",
    warnings: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Chuẩn hóa duy nhất hợp đồng báo cáo kiểm định strict cho frontend & A/B & PPJ."""
    L = float(inp.get("L", 0.0))
    W = float(inp.get("W", 0.0))
    plate_area = max(0.0, L * W)
    valid = bool(rep.get("valid", False))
    incomplete = bool(rep.get("incomplete", False))
    n_strict = int(rep.get("n_strict", 0)) if (valid and not incomplete) else 0
    wa_strict = float(rep.get("WA_strict", plate_area)) if (valid and not incomplete) else plate_area
    util_strict = float(rep.get("utilization_strict", 0.0)) if (valid and not incomplete) else 0.0
    ub = int(rep.get("upper_bound", 0))
    # Chuyển UB quá lớn (> 2^53) thành chuỗi để tránh JS float mất chính xác
    ub_safe: Any = ub if ub <= 9_007_199_254_740_991 else str(ub)

    within_120s: Optional[bool] = None
    if time_verified and wall_seconds is not None and math.isfinite(float(wall_seconds)):
        within_120s = float(wall_seconds) <= HARD_COMPETITION_S

    if incomplete:
        verdict = "incomplete"
    elif not valid:
        verdict = "invalid"
    elif n_strict == 0:
        verdict = "empty"
    elif input_mode == "competition_strict" and time_verified and within_120s:
        verdict = "valid_competition"
    elif input_mode == "competition_strict" and time_verified and within_120s is False:
        # M7: phân biệt rõ quá hạn 120s với chưa đo giờ
        verdict = "valid_over_time"
    elif input_mode == "competition_strict":
        verdict = "valid_unverified_time"
    else:
        verdict = "valid_research"

    raw_block = {
        "n_raw": int(rep.get("n_raw", 0)),
        "WA_raw": float(rep.get("WA_raw", plate_area)),
        "utilization_raw": float(rep.get("utilization", 0.0)),
    }
    def _clean_ids(seq: Any) -> List[str]:
        if not isinstance(seq, list):
            return []
        return [_sanitize_msg(str(x)[:64], 64) for x in seq[:16]]

    def _clean_idx(seq: Any) -> List[int]:
        if not isinstance(seq, list):
            return []
        return [int(x) for x in seq if validator._is_int(x)][:8]

    def _clean_pt(pt: Any) -> Optional[List[float]]:
        if isinstance(pt, list) and len(pt) == 2 and validator._is_num(pt[0]) and validator._is_num(pt[1]):
            return [float(pt[0]), float(pt[1])]
        return None

    viols_in = rep.get("violations") if isinstance(rep.get("violations"), list) else []
    viols_clean = []
    for v in viols_in[:MAX_DIAG_VIOLATIONS]:
        if not isinstance(v, dict):
            continue
        viols_clean.append({
            "kind": _sanitize_msg(str(v.get("kind", ""))[:32], 32),
            "indices": _clean_idx(v.get("indices")),
            "set_ids": _clean_ids(v.get("set_ids")),
            "piece_ids": _clean_ids(v.get("piece_ids")),
            "gap_mm": v.get("gap_mm") if validator._is_num(v.get("gap_mm")) else None,
            "p1": _clean_pt(v.get("p1")),
            "p2": _clean_pt(v.get("p2")),
            "message": _sanitize_msg(str(v.get("message", "")), 240),
        })
    tp_in = rep.get("tightest_pair")
    tp_clean = None
    if isinstance(tp_in, dict):
        tp_clean = {
            "indices": _clean_idx(tp_in.get("indices")),
            "set_ids": _clean_ids(tp_in.get("set_ids")),
            "piece_ids": _clean_ids(tp_in.get("piece_ids")),
            "gap_mm": tp_in.get("gap_mm") if validator._is_num(tp_in.get("gap_mm")) else None,
            "p1": _clean_pt(tp_in.get("p1")),
            "p2": _clean_pt(tp_in.get("p2")),
        }
    diag_block = {
        "violations": viols_clean,
        "violations_truncated": bool(rep.get("violations_truncated", False)),
        "min_gap_mm": rep.get("min_gap_mm") if validator._is_num(rep.get("min_gap_mm")) else None,
        "min_gap_exact": bool(rep.get("min_gap_exact", False)),
        "tightest_pair": tp_clean,
    }
    raw_errs = rep.get("errors") if isinstance(rep.get("errors"), list) else []
    raw_ec = rep.get("error_count")
    err_cnt = int(raw_ec) if (validator._is_int(raw_ec) and raw_ec >= len(raw_errs)) else len(raw_errs)
    errs = [_sanitize_msg(e) for e in raw_errs[:MAX_DIAG_VIOLATIONS]]
    warns = [_sanitize_msg(w) for w in (warnings if isinstance(warnings, list) else [])[:50]]

    return {
        "verdict": verdict,
        "valid": valid and not incomplete,
        "incomplete": incomplete,
        "input_mode": input_mode,
        "input_hash": input_hash,
        "L": L,
        "W": W,
        "set_area": float(rep.get("set_area", 0.0)),
        "upper_bound": ub_safe,
        "n_strict": n_strict,
        "WA_strict": wa_strict,
        "utilization_strict": util_strict,
        "raw": raw_block,
        "diagnostics": diag_block,
        "errors": errs,
        "error_count": err_cnt,
        "bad_sets": sorted((_sanitize_msg(str(s)[:64], 64) for s in (rep.get("bad_sets") if isinstance(rep.get("bad_sets"), (list, set, tuple)) else [])), key=lambda x: (len(x), x))[:100],
        "warnings": warns,
        "time_verified": bool(time_verified),
        "within_120s": within_120s,
        "wall_seconds": None if wall_seconds is None else round(float(wall_seconds), 3),
        "solver_seconds": None if solver_seconds is None else round(float(solver_seconds), 3),
        "engine_used": str(engine_used or ""),
        # Khóa tương thích ngược cho adapter `/api/solve` (luôn dùng giá trị raw của validator gốc? KHÔNG — giữ nguyên trường
        # cũ `n_raw`/`WA_raw` trong `raw` và đặt `n=n_strict`, `WA=wa_strict`, `utilization=util_strict` để không bao giờ đánh lừa!)
        "n": n_strict,
        "WA": wa_strict,
        "utilization": util_strict,
    }


def _safe_resolve_json(base_dir: Path, name: str) -> Optional[Path]:
    if not isinstance(name, str) or not SAFE_JSON_NAME_RE.match(name) or ".." in name:
        return None
    try:
        base_res = base_dir.resolve(strict=True)
        cand = (base_res / name).resolve(strict=True)
        if cand.parent != base_res or not cand.is_file():
            return None
        return cand
    except OSError:
        return None


# ---------- Win32 Job Object (KILL_ON_JOB_CLOSE) cho true cancel trên Windows ----------

class _WinJobObject:
    """Bọc tối giản Win32 Job Object qua ctypes; khi `close()` được gọi, OS tự chấm dứt toàn bộ cây tiến trình."""

    def __init__(self) -> None:
        self._handle = None
        if os.name != "nt":
            return
        try:
            k32 = ctypes.windll.kernel32
            k32.CreateJobObjectW.restype = ctypes.c_void_p
            k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
            h = k32.CreateJobObjectW(None, None)
            if not h:
                return

            class _IO_COUNTERS(ctypes.Structure):
                _fields_ = [(n, ctypes.c_uint64) for n in (
                    "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                    "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
                )]

            class _BASIC_LIMIT(ctypes.Structure):
                _fields_ = [
                    ("PerProcessUserTimeLimit", ctypes.c_int64),
                    ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", ctypes.c_uint32),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", ctypes.c_uint32),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", ctypes.c_uint32),
                    ("SchedulingClass", ctypes.c_uint32),
                ]

            class _EXT_LIMIT(ctypes.Structure):
                _fields_ = [
                    ("BasicLimitInformation", _BASIC_LIMIT),
                    ("IoInfo", _IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t),
                ]

            info = _EXT_LIMIT()
            info.BasicLimitInformation.LimitFlags = 0x00002000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            k32.SetInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
            k32.SetInformationJobObject.restype = ctypes.c_int
            if not k32.SetInformationJobObject(h, 9, ctypes.byref(info), ctypes.sizeof(info)):
                k32.CloseHandle.argtypes = [ctypes.c_void_p]
                k32.CloseHandle.restype = ctypes.c_int
                k32.CloseHandle(ctypes.c_void_p(h))
                return
            self._handle = h
        except Exception:
            self._handle = None

    def assign(self, proc: subprocess.Popen) -> bool:
        if not self._handle or os.name != "nt":
            return False
        try:
            k32 = ctypes.windll.kernel32
            k32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
            k32.AssignProcessToJobObject.restype = ctypes.c_int
            return bool(k32.AssignProcessToJobObject(self._handle, ctypes.c_void_p(int(proc._handle))))
        except Exception:
            return False

    def close(self) -> None:
        h = self._handle
        self._handle = None
        if h and os.name == "nt":
            try:
                k32 = ctypes.windll.kernel32
                k32.CloseHandle.argtypes = [ctypes.c_void_p]
                k32.CloseHandle(ctypes.c_void_p(h))
            except Exception:
                pass


def _kill_process_tree(proc: subprocess.Popen, win_job: Optional[_WinJobObject]) -> bool:
    """Chấm dứt toàn bộ cây tiến trình con và xác nhận tiến trình gốc đã thoát."""
    if win_job is not None:
        win_job.close()
    try:
        if os.name != "nt":
            # L6/R2-L6: start_new_session=True nên proc.pid chính là PGID; gọi kể cả khi proc gốc đã reap
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError, OSError):
                pass
        elif proc.poll() is None:
            try:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3.0, check=False,
                )
            except Exception:
                pass
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.wait(timeout=3.0)
        except Exception:
            pass
    except Exception:
        pass
    return proc.poll() is not None


def _run_bounded_check(inp: Dict[str, Any], out: Dict[str, Any], mode: str, spec: Dict[str, Any], timeout_s: float = CHECK_TIMEOUT_S) -> Tuple[Dict[str, Any], List[str]]:
    """H2: chạy `validator.check` có giới hạn thời gian cứng — cô lập trong `--check-worker` cho layout lớn để chặn DoS O(N^2)."""
    ps = out.get("placements") if isinstance(out, dict) else None
    n_pl = len(ps) if isinstance(ps, list) else 0
    tot_v = sum(len(pl["vertices"]) for pl in ps if isinstance(pl, dict) and isinstance(pl.get("vertices"), list)) if isinstance(ps, list) else 0
    if n_pl <= INPROC_CHECK_MAX_PL and tot_v <= INPROC_CHECK_MAX_VERTS:
        rep = validator.check(
            inp, out, spec=spec, input_mode=mode,
            max_placements=MAX_PLACEMENTS, include_diagnostics=True,
            max_diag_violations=MAX_DIAG_VIOLATIONS,
        )
        return rep, list(spec.get("warnings") or [])

    tdir = Path(tempfile.mkdtemp(prefix="tac_chk_"))
    res_p = tdir / "chk.json"
    tf_in = None
    proc = None
    win_job = None
    killed = False
    try:
        raw_in = json.dumps({
            "input": inp, "output": out, "mode": mode,
            "max_placements": MAX_PLACEMENTS, "max_diag_violations": MAX_DIAG_VIOLATIONS,
        }, separators=(",", ":"), allow_nan=False, ensure_ascii=False).encode("utf-8", "replace")
        tf_in = tempfile.TemporaryFile()
        tf_in.write(raw_in)
        tf_in.flush()
        tf_in.seek(0)
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        py_path = env.get("PYTHONPATH", "")
        if str(NEST_DIR) not in py_path.split(os.pathsep):
            env["PYTHONPATH"] = str(NEST_DIR) + (os.pathsep + py_path if py_path else "")
        pkw: Dict[str, Any] = dict(stdin=tf_in, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
        if os.name == "nt":
            pkw["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            win_job = _WinJobObject()
        else:
            pkw["start_new_session"] = True
        proc = subprocess.Popen([sys.executable, "-u", str(DEFAULT_WORKER_PY), "--check-worker", str(res_p)], **pkw)
        if win_job is not None:
            win_job.assign(proc)
        try:
            rc = proc.wait(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            killed = True
            _kill_process_tree(proc, win_job)
            return {
                "valid": False, "incomplete": True, "n_strict": 0, "n_raw": 0,
                "WA_strict": spec["L"] * spec["W"], "utilization_strict": 0.0,
                "set_area": spec["set_area"], "upper_bound": validator.upper_bound(spec),
                "errors": [f"Kiểm định quá thời hạn Web ({timeout_s:.0f}s) — bố cục quá phức tạp/nhiều cặp chồng AABB"],
                "bad_sets": [], "violations": [], "violations_truncated": True,
            }, list(spec.get("warnings") or [])
        if rc == 0 and res_p.is_file():
            try:
                if res_p.stat().st_size <= MAX_RESULT_BYTES:
                    data = _load_json_finite(res_p.read_bytes().decode("utf-8"))
                    if _check_json_depth(data) and isinstance(data, dict) and isinstance(data.get("rep"), dict):
                        wl = data.get("warnings")
                        return data["rep"], (list(wl) if isinstance(wl, list) else [])
            except Exception:
                pass
        return {
            "valid": False, "incomplete": True, "n_strict": 0, "n_raw": 0,
            "WA_strict": spec["L"] * spec["W"], "utilization_strict": 0.0,
            "set_area": spec["set_area"], "upper_bound": validator.upper_bound(spec),
            "errors": ["Không hoàn tất được tiến trình kiểm định cô lập"],
            "bad_sets": [], "violations": [], "violations_truncated": True,
        }, list(spec.get("warnings") or [])
    finally:
        if proc is not None and not killed and (proc.poll() is None or os.name != "nt"):
            _kill_process_tree(proc, win_job)
        if win_job is not None:
            win_job.close()
        if tf_in is not None:
            try:
                tf_in.close()
            except OSError:
                pass
        shutil.rmtree(tdir, ignore_errors=True)


# ---------- Single-owner Job Manager ----------

@dataclass
class JobRecord:
    id: str
    input_hash: str
    input_mode: str
    input_name: str
    engine: str
    time_limit: float
    workers: Optional[int]
    L: float
    W: float
    created_mono: float
    hard_deadline: float
    watchdog_s: float
    work_dir: Path
    result_path: Path
    input_obj: Optional[Dict[str, Any]] = None  # chỉ giữ trong lúc chờ validate cuối, xóa ngay sau khi terminal
    status: str = "starting"
    error: Optional[str] = None
    cancel_guarantee: str = "best_effort"
    engine_used: str = ""
    solver_seconds: Optional[float] = None
    wall_seconds: Optional[float] = None
    finished_mono: Optional[float] = None
    check: Optional[Dict[str, Any]] = None
    has_result_file: bool = False
    cancel_event: threading.Event = field(default_factory=threading.Event)
    done_event: threading.Event = field(default_factory=threading.Event)
    next_seq: int = 1
    oldest_seq: int = 1
    events_lost: int = 0
    events: deque = field(default_factory=lambda: deque(maxlen=MAX_RING_EVENTS))
    latest: Dict[str, Any] = field(default_factory=lambda: {
        "kind": "starting",
        "elapsed_s": 0.0,
        "engine": "",
        "n_best": 0,
        "n_try": None,
        "w_best_mm": None,
        "rescue_active": False,
        "detail": "",
    })
    done_meta: Optional[Dict[str, Any]] = None
    worker_err: Optional[str] = None


class JobManager:
    """Quản lý đúng 1 slot solve đồng thời với 1 luồng supervisor sở hữu duy nhất wait/cleanup/release."""

    def __init__(self, worker_cmd: Optional[List[str]] = None) -> None:
        self._lock = threading.Lock()
        self._active_id: Optional[str] = None
        self._jobs: Dict[str, JobRecord] = {}
        self._finished_order: deque = deque()
        self._worker_cmd = worker_cmd  # mặc định: [sys.executable, "-u", str(DEFAULT_WORKER_PY)]
        self._shutdown = False

    def active_job_id(self) -> Optional[str]:
        with self._lock:
            return self._active_id

    def _evict_locked(self, now: float) -> List[Path]:
        to_rm: List[Path] = []
        while len(self._finished_order) > MAX_FINISHED_JOBS:
            jid = self._finished_order.popleft()
            rec = self._jobs.pop(jid, None)
            if rec is not None:
                to_rm.append(rec.work_dir)
        keep = deque()
        while self._finished_order:
            jid = self._finished_order.popleft()
            rec = self._jobs.get(jid)
            if rec is not None and rec.finished_mono is not None and (now - rec.finished_mono) > JOB_TTL_S:
                self._jobs.pop(jid, None)
                to_rm.append(rec.work_dir)
            else:
                keep.append(jid)
        self._finished_order = keep
        return to_rm

    @staticmethod
    def _cleanup_dirs(dirs: List[Path]) -> None:
        for d in dirs:
            try:
                shutil.rmtree(d, ignore_errors=True)
            except Exception:
                pass

    def submit(
        self,
        inp: Dict[str, Any],
        input_hash: str,
        input_mode: str,
        time_limit: float,
        workers: Optional[int],
        engine: str,
        input_name: str = "",
        watchdog_override_s: Optional[float] = None,
    ) -> Tuple[Optional[JobRecord], Optional[str]]:
        now = time.monotonic()
        busy_ret: Optional[str] = None
        rec: Optional[JobRecord] = None
        with self._lock:
            stale = self._evict_locked(now)
            if self._shutdown:
                busy_ret = "Máy chủ đang tắt"
            elif self._active_id is not None:
                busy_ret = self._active_id
            else:
                jid = uuid.uuid4().hex[:12]
                wdir = Path(tempfile.mkdtemp(prefix=f"tac_job_{jid}_"))
                grace_s = 18.0 if os.name == "nt" else 10.0
                wd_s = watchdog_override_s if watchdog_override_s is not None else min(WATCHDOG_CAP_S, float(time_limit) + grace_s)
                rec = JobRecord(
                    id=jid,
                    input_hash=input_hash,
                    input_mode=input_mode,
                    input_name=_sanitize_msg(input_name, 80),
                    engine=engine,
                    time_limit=float(time_limit),
                    workers=workers,
                    L=float(inp["L"]),
                    W=float(inp["W"]),
                    created_mono=now,
                    hard_deadline=now + max(1.0, float(wd_s)),
                    watchdog_s=max(1.0, float(wd_s)),
                    work_dir=wdir,
                    result_path=wdir / "result.json",
                    input_obj=inp,
                )
                self._jobs[jid] = rec
                self._active_id = jid
        # L5: dọn thư mục cũ NGOÀI self._lock
        self._cleanup_dirs(stale)
        if rec is None:
            return None, busy_ret
        th = threading.Thread(target=self._supervise, args=(rec,), name=f"job-sup-{rec.id}", daemon=True)
        th.start()
        return rec, None

    def request_cancel(self, jid: str) -> Tuple[Optional[str], bool]:
        """Chỉ gửi yêu cầu hủy (idempotent). Không bao giờ tự release slot hay xóa file."""
        with self._lock:
            rec = self._jobs.get(jid)
            if rec is None:
                return None, False
            if rec.status in TERMINAL_STATES:
                return rec.status, False
            rec.cancel_event.set()
            if rec.status != "cancelling":
                rec.status = "cancelling"
            return rec.status, True

    def get_snapshot(self, jid: str, since: int = 0, include_result: bool = True) -> Optional[Dict[str, Any]]:
        res_path: Optional[Path] = None
        now = time.monotonic()
        with self._lock:
            rec = self._jobs.get(jid)
            if rec is None:
                return None
            since_i = max(0, int(since))
            evs = [e for e in rec.events if e["seq"] > since_i]
            # L3: không cộng dồn double-count `events_lost`
            lost = rec.events_lost if since_i == 0 else max(0, (rec.oldest_seq - 1) - since_i)
            el = rec.wall_seconds if rec.wall_seconds is not None else round(max(0.0, now - rec.created_mono), 3)
            snap: Dict[str, Any] = {
                "id": rec.id,
                "status": rec.status,
                "input_hash": rec.input_hash,
                "input_mode": rec.input_mode,
                "input_name": rec.input_name,
                "engine": rec.engine,
                "engine_used": rec.engine_used,
                "time_limit": rec.time_limit,
                "workers": rec.workers,
                "elapsed_s": el,
                "solver_seconds": rec.solver_seconds,
                "cancel_guarantee": rec.cancel_guarantee,
                "error": rec.error,
                "latest": dict(rec.latest),
                "events": evs,
                "next_seq": rec.next_seq,
                "oldest_seq": rec.oldest_seq,
                "events_lost": lost,
            }
            if rec.status == "completed":
                snap["check"] = rec.check
                if include_result and rec.has_result_file:
                    res_path = rec.result_path
        if res_path is not None:
            try:
                if res_path.stat().st_size <= MAX_RESULT_BYTES:
                    snap["output"] = _load_json_finite(res_path.read_bytes().decode("utf-8"))
                else:
                    snap["error"] = "Tệp kết quả vượt giới hạn dung lượng Web"
            except Exception:
                snap["error"] = "Không đọc được tệp kết quả"
        return snap

    def list_jobs(self) -> List[Dict[str, Any]]:
        now = time.monotonic()
        with self._lock:
            out = []
            for rec in sorted(self._jobs.values(), key=lambda r: r.created_mono, reverse=True):
                el = rec.wall_seconds if rec.wall_seconds is not None else round(max(0.0, now - rec.created_mono), 3)
                out.append({
                    "id": rec.id,
                    "status": rec.status,
                    "input_hash": rec.input_hash,
                    "input_name": rec.input_name,
                    "engine": rec.engine,
                    "engine_used": rec.engine_used,
                    "time_limit": rec.time_limit,
                    "elapsed_s": el,
                    "n_strict": rec.check["n_strict"] if rec.check else rec.latest.get("n_best", 0),
                    "verdict": rec.check["verdict"] if rec.check else None,
                })
            return out

    def wait_for(self, jid: str, timeout: Optional[float] = None) -> Optional[Dict[str, Any]]:
        with self._lock:
            rec = self._jobs.get(jid)
        if rec is None:
            return None
        rec.done_event.wait(timeout=timeout)
        return self.get_snapshot(jid, since=10**9, include_result=True)

    def shutdown(self) -> None:
        with self._lock:
            self._shutdown = True
            act_id = self._active_id
            act = self._jobs.get(act_id) if act_id else None
        if act is not None:
            act.cancel_event.set()
            act.done_event.wait(timeout=4.0)
        with self._lock:
            dirs = [r.work_dir for r in self._jobs.values()]
            self._jobs.clear()
            self._finished_order.clear()
            self._active_id = None
        self._cleanup_dirs(dirs)

    def _record_event(self, rec: JobRecord, ev: Dict[str, Any]) -> None:
        with self._lock:
            seq = rec.next_seq
            rec.next_seq += 1
            if len(rec.events) == MAX_RING_EVENTS:
                rec.events_lost += 1
            item = {
                "seq": seq,
                "kind": str(ev.get("kind", ""))[:40],
                "elapsed_s": float(ev["elapsed_s"]) if validator._is_num(ev.get("elapsed_s")) else 0.0,
                "engine": str(ev.get("engine", ""))[:64],
                "n_best": int(ev.get("n_best", 0)) if validator._is_int(ev.get("n_best", 0)) else 0,
                "n_try": ev.get("n_try") if validator._is_int(ev.get("n_try")) else None,
                "w_best_mm": ev.get("w_best_mm") if validator._is_num(ev.get("w_best_mm")) else None,
                "detail": _sanitize_msg(str(ev.get("detail", "")), 160),
            }
            rec.events.append(item)
            rec.oldest_seq = rec.events[0]["seq"]
            # Không bao giờ để event mới làm giảm `n_best` đã xác nhận trước đó (P1)
            prev_nb = int(rec.latest.get("n_best", 0))
            new_nb = max(prev_nb, item["n_best"])
            rescue_active = bool(rec.latest.get("rescue_active", False))
            if item["kind"] == "rescue_started":
                rescue_active = True
            elif item["kind"] in ("rescue_finished", "job_completed"):
                rescue_active = False
            if item["engine"]:
                rec.engine_used = item["engine"]
            rec.latest = {
                "kind": item["kind"],
                "elapsed_s": item["elapsed_s"],
                "engine": rec.engine_used,
                "n_best": new_nb,
                "n_try": item["n_try"] if item["n_try"] is not None else rec.latest.get("n_try"),
                "w_best_mm": item["w_best_mm"] if item["w_best_mm"] is not None else rec.latest.get("w_best_mm"),
                "rescue_active": rescue_active,
                "detail": item["detail"],
            }

    def _supervise(self, rec: JobRecord) -> None:
        proc: Optional[subprocess.Popen] = None
        tf_in = None
        win_job: Optional[_WinJobObject] = None
        stdout_done = threading.Event()
        final_status = "failed"
        final_err: Optional[str] = None
        final_check: Optional[Dict[str, Any]] = None
        has_result = False
        reaped = True
        inp_ref = rec.input_obj

        try:
            payload = {
                "input": inp_ref,
                "time_limit": rec.time_limit,
                "workers": rec.workers,
                "engine": rec.engine,
                "input_mode": rec.input_mode,
            }
            raw_in = json.dumps(payload, separators=(",", ":"), allow_nan=False, ensure_ascii=False).encode("utf-8", "replace")
            tf_in = tempfile.TemporaryFile()
            tf_in.write(raw_in)
            tf_in.flush()
            tf_in.seek(0)

            base_cmd = list(self._worker_cmd) if self._worker_cmd is not None else [sys.executable, "-u", str(DEFAULT_WORKER_PY)]
            cmd = base_cmd + [str(rec.result_path)]
            env = dict(os.environ)
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONUNBUFFERED"] = "1"
            py_path = env.get("PYTHONPATH", "")
            if str(NEST_DIR) not in py_path.split(os.pathsep):
                env["PYTHONPATH"] = str(NEST_DIR) + (os.pathsep + py_path if py_path else "")

            if rec.cancel_event.is_set():
                final_status = "cancelled"
                return

            popen_kw: Dict[str, Any] = dict(
                stdin=tf_in,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=env,
            )
            if os.name == "nt":
                popen_kw["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
                win_job = _WinJobObject()
            else:
                popen_kw["start_new_session"] = True

            proc = subprocess.Popen(cmd, **popen_kw)
            if os.name == "nt":
                assigned = win_job.assign(proc) if win_job is not None else False
                guarantee = "job_object" if assigned else "best_effort"
            else:
                guarantee = "process_group"

            with self._lock:
                rec.cancel_guarantee = guarantee
                if not rec.cancel_event.is_set():
                    rec.status = "running"

            # Luồng đọc stdout riêng biệt với giới hạn kích thước mỗi dòng (P0.2 — chống deadlock & chống tràn RAM)
            def _reader() -> None:
                assert proc is not None and proc.stdout is not None
                discarding = False
                try:
                    while True:
                        chunk = proc.stdout.readline(MAX_STDOUT_LINE)
                        if not chunk:
                            break
                        if not chunk.endswith(b"\n"):
                            discarding = True
                            continue
                        if discarding:
                            discarding = False
                            continue
                        line = chunk[:-1].rstrip(b"\r")
                        if line.startswith(b"EV "):
                            try:
                                obj = _load_json_finite(line[3:].decode("utf-8"))
                                if isinstance(obj, dict):
                                    self._record_event(rec, obj)
                            except Exception:
                                pass
                        elif line.startswith(b"DONE "):
                            try:
                                obj = _load_json_finite(line[5:].decode("utf-8"))
                                if isinstance(obj, dict):
                                    with self._lock:
                                        rec.done_meta = obj
                            except Exception:
                                pass
                        elif line.startswith(b"ERR "):
                            try:
                                obj = _load_json_finite(line[4:].decode("utf-8"))
                                if isinstance(obj, dict):
                                    with self._lock:
                                        rec.worker_err = _sanitize_msg(obj.get("message", "Lỗi worker"))
                            except Exception:
                                pass
                except BaseException:
                    pass
                finally:
                    stdout_done.set()

            rth = threading.Thread(target=_reader, name=f"job-rd-{rec.id}", daemon=True)
            rth.start()

            # Vòng watchdog độc lập dựa trên time.monotonic() (không bao giờ treo vì stdout im lặng!)
            killed_reason: Optional[str] = None
            while True:
                if rec.cancel_event.is_set():
                    killed_reason = "cancelled"
                    break
                if time.monotonic() >= rec.hard_deadline:
                    killed_reason = "timed_out"
                    break
                if proc.poll() is not None and stdout_done.is_set():
                    break
                rec.cancel_event.wait(timeout=0.1)

            if killed_reason is not None:
                reaped = _kill_process_tree(proc, win_job)
                rth.join(timeout=0.5)
                if not reaped:
                    final_status = "failed"
                    final_err = "Không xác nhận được tiến trình solver đã dừng"
                else:
                    final_status = killed_reason
                    if killed_reason == "timed_out":
                        final_err = f"Quá thời hạn giám sát cứng ({rec.watchdog_s:.0f}s cho ngân sách {rec.time_limit:.0f}s)"
                return

            # Đóng Job Object / killpg ngay sau khi worker thoát bình thường (kể cả khi có cancel_event, R4-L2)
            if win_job is not None:
                win_job.close()
            elif os.name != "nt":
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError, OSError):
                    pass

            with self._lock:
                if rec.cancel_event.is_set():
                    final_status = "cancelled"
                    return
                rec.status = "finalizing"
            rth.join(timeout=1.0)
            rc = proc.returncode
            with self._lock:
                done_meta = rec.done_meta
                w_err = rec.worker_err

            if rc != 0 or done_meta is None:
                final_status = "failed"
                final_err = w_err or f"Tiến trình tối ưu kết thúc bất thường (mã {rc})"
                return
            if not rec.result_path.is_file():
                final_status = "failed"
                final_err = "Không tìm thấy tệp kết quả từ worker"
                return
            if rec.result_path.stat().st_size > MAX_RESULT_BYTES:
                final_status = "failed"
                final_err = "Tệp kết quả vượt giới hạn dung lượng Web"
                return
            raw_res = rec.result_path.read_bytes()
            out_obj = _load_json_finite(raw_res.decode("utf-8"))
            if not _check_json_depth(out_obj):
                final_status = "failed"
                final_err = "Tệp kết quả lồng quá sâu hoặc chứa ký tự surrogate không hợp lệ"
                return
            b_err = _check_output_bounds(out_obj)
            if b_err:
                final_status = "failed"
                final_err = b_err
                return

            assert inp_ref is not None
            spec = validator.validate_input(inp_ref, mode=rec.input_mode)
            rep, warns_l = _run_bounded_check(inp_ref, out_obj, rec.input_mode, spec, timeout_s=CHECK_TIMEOUT_S)
            wall_s = max(0.0, time.monotonic() - rec.created_mono)
            sol_s = done_meta.get("solver_seconds")
            sol_sf = float(sol_s) if validator._is_num(sol_s) else None
            eng_used = str(done_meta.get("engine_used") or rec.engine_used or rec.engine)
            final_check = normalize_check(
                rep, inp_ref, rec.input_mode, rec.input_hash,
                time_verified=True, wall_seconds=wall_s, solver_seconds=sol_sf,
                engine_used=eng_used, warnings=warns_l,
            )
            if rec.cancel_event.is_set():
                final_status = "cancelled"
                final_check = None
                return
            final_status = "completed"
            has_result = True
            with self._lock:
                rec.engine_used = eng_used
                rec.solver_seconds = sol_sf
                rec.latest["n_best"] = max(int(rec.latest.get("n_best", 0)), final_check["n_strict"])
        except Exception as e:
            final_status = "failed"
            final_err = _sanitize_msg(f"Lỗi giám sát tác vụ ({type(e).__name__})")
            if proc is not None and proc.poll() is None:
                reaped = _kill_process_tree(proc, win_job)
        finally:
            if win_job is not None:
                win_job.close()
            if proc is not None and proc.poll() is not None and proc.stdout is not None:
                try:
                    proc.stdout.close()
                except (OSError, ValueError):
                    pass
            if tf_in is not None:
                try:
                    tf_in.close()
                except OSError:
                    pass
            if not has_result:
                try:
                    if rec.result_path.exists():
                        rec.result_path.unlink()
                except OSError:
                    pass
            now_end = time.monotonic()
            unlink_res = False
            with self._lock:
                # M6: kiểm lại `cancel_event` BÊN TRONG lock để loại bỏ TOCTOU `cancelling -> completed`
                if final_status == "completed" and rec.cancel_event.is_set():
                    final_status = "cancelled"
                    final_check = None
                    has_result = False
                    unlink_res = True
                rec.input_obj = None  # giải phóng snapshot RAM
                rec.status = final_status
                rec.error = final_err
                rec.check = final_check
                rec.has_result_file = has_result
                rec.wall_seconds = round(max(0.0, now_end - rec.created_mono), 3)
                rec.finished_mono = now_end
                # Chỉ nhả slot và đưa vào hàng đợi dọn khi tiến trình đã chắc chắn kết thúc (P0.1/L5)
                if reaped:
                    if self._active_id == rec.id:
                        self._active_id = None
                    if final_status in TERMINAL_STATES and rec.id not in self._finished_order:
                        self._finished_order.append(rec.id)
                stale = self._evict_locked(now_end)
            if unlink_res:
                try:
                    if rec.result_path.exists():
                        rec.result_path.unlink()
                except OSError:
                    pass
            self._cleanup_dirs(stale)
            rec.done_event.set()


# ---------- HTTP Server & Handler ----------

class BoundedHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: Tuple[str, int],
        handler_cls,
        *,
        data_dir: Path,
        demos_dir: Path,
        jobs: JobManager,
    ) -> None:
        self.conn_sem = threading.Semaphore(MAX_CONNS)
        self.check_sem = threading.Semaphore(MAX_CHECKS)
        self.data_dir = data_dir
        self.demos_dir = demos_dir
        self.jobs = jobs
        self.spyrrow_ok, self.spyrrow_ver = _spyrrow_info()
        super().__init__(server_address, handler_cls)

    def process_request(self, request, client_address) -> None:
        if not self.conn_sem.acquire(blocking=False):
            try:
                request.sendall(b"HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            except OSError:
                pass
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.conn_sem.release()
            raise

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.conn_sem.release()

    def server_close(self) -> None:
        try:
            atexit.unregister(self.jobs.shutdown)
        except Exception:
            pass
        try:
            self.jobs.shutdown()
        finally:
            super().server_close()


class TacHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: BoundedHTTPServer

    def setup(self) -> None:
        super().setup()
        try:
            self.request.settimeout(SOCKET_TIMEOUT_S)
        except OSError:
            pass

    def log_message(self, fmt: str, *args: Any) -> None:
        if os.environ.get("TAC_WEB_QUIET") == "1":
            return
        super().log_message(fmt, *args)

    def _send_common_headers(self, is_api: bool, csp: str = CSP_HEADER) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", csp)
        if is_api:
            self.send_header("Cache-Control", "no-store")
        else:
            self.send_header("Cache-Control", "public, max-age=60")

    def _send_bytes(self, body: bytes, content_type: str, code: int = 200, *, is_api: bool = False, head_only: bool = False, close: bool = False, csp: str = CSP_HEADER) -> None:
        # R3-L1: luôn nâng HTTP/0.9 -> HTTP/1.1 để mọi phản hồi (kể cả lỗi Host từ do_GET) đều có status line & CSP
        if getattr(self, "request_version", "HTTP/0.9") == "HTTP/0.9":
            self.request_version = "HTTP/1.1"
        if close:
            self.close_connection = True
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self._send_common_headers(is_api=is_api, csp=csp)
        if close:
            self.send_header("Connection", "close")
        self.end_headers()
        if not head_only:
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass

    def _json(self, obj: Any, code: int = 200, *, head_only: bool = False, close: bool = False) -> None:
        body = json.dumps(obj, ensure_ascii=False, allow_nan=False).encode("utf-8", "replace")
        self._send_bytes(body, "application/json; charset=utf-8", code=code, is_api=True, head_only=head_only, close=close)

    def _allowed_hosts(self) -> set:
        port = self.server.server_port
        allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if port == 80:
            allowed.update({"127.0.0.1", "localhost"})
        return allowed

    def send_error(self, code: int, message: Optional[str] = None, explain: Optional[str] = None) -> None:
        # L7/R2-L5: luôn trả đủ dòng trạng thái HTTP/1.1 + JSON + security headers (kể cả khi parse_request để HTTP/0.9)
        if getattr(self, "request_version", "HTTP/0.9") == "HTTP/0.9":
            self.request_version = "HTTP/1.1"
        head_only = (getattr(self, "command", "") == "HEAD")
        self._json({"error": f"Yêu cầu không hợp lệ hoặc không được hỗ trợ (HTTP {code})"}, code=int(code), head_only=head_only, close=True)

    def parse_request(self) -> bool:
        # R3-M1/R3-L1: chặn bare `\r`, `\x00`, obs-fold (` `, `\t` đầu dòng header) và HTTP/0.9 ngay khi đọc raw header
        self._bad_raw_header = False
        rl = getattr(self, "raw_requestline", b"") or b""
        if b"\x00" in rl or (b"\r" in (rl[:-2] if rl.endswith(b"\r\n") else rl)):
            self.requestline = ""
            self.command = None
            self.send_error(400)
            return False
        words = rl.rstrip(b"\r\n").split()
        if len(words) == 2 or (len(words) >= 3 and words[-1].startswith(b"HTTP/0.")):
            self.requestline = rl.rstrip(b"\r\n").decode("iso-8859-1", "replace")
            self.command = words[0].decode("iso-8859-1", "replace")
            self.send_error(505 if len(words) >= 3 else 400)
            return False

        orig_rfile = self.rfile
        handler = self

        class _StrictHeaderReader:
            def readline(self, size: int = -1) -> bytes:
                line = orig_rfile.readline(size)
                if line and line not in (b"\r\n", b"\n"):
                    body_part = line[:-2] if line.endswith(b"\r\n") else line[:-1] if line.endswith(b"\n") else line
                    if b"\r" in body_part or b"\x00" in body_part or line[0] in (0x20, 0x09):
                        handler._bad_raw_header = True
                return line

        self.rfile = _StrictHeaderReader()  # type: ignore[assignment]
        try:
            ok = super().parse_request()
        finally:
            self.rfile = orig_rfile
        if ok and self._bad_raw_header:
            self._json({"error": "Định dạng header HTTP không hợp lệ"}, 400, head_only=(self.command == "HEAD"), close=True)
            return False
        return ok

    def handle_expect_100(self) -> bool:
        # R2-L5/R3-M1: không phát `100 Continue` cho request sai Host/Origin hoặc header chứa bare `\r`/obs-fold
        cmd = getattr(self, "command", "")
        if getattr(self, "_bad_raw_header", False):
            self._json({"error": "Định dạng header HTTP không hợp lệ"}, 400, head_only=(cmd == "HEAD"), close=True)
            return False
        if not self._check_host_and_origin(require_origin_match=(cmd == "POST"), head_only=(cmd == "HEAD")):
            return False
        return super().handle_expect_100()

    def _check_host_and_origin(self, require_origin_match: bool = False, *, head_only: bool = False) -> bool:
        # R2-M3/R3-M1: RFC 9112 §5.1–5.2 — chặn defects/payload/unixfrom, `\r`/`\n`/`\x00` trong giá trị, tên header không hợp lệ
        if (
            getattr(self, "_bad_raw_header", False)
            or getattr(self.headers, "defects", None)
            or self.headers.get_payload()
            or self.headers.get_unixfrom()
        ):
            self._json({"error": "Định dạng header HTTP không hợp lệ"}, 400, head_only=head_only, close=True)
            return False
        if any((not k) or any(c.isspace() or ord(c) < 33 or ord(c) > 126 for c in k) for k in self.headers.keys()):
            self._json({"error": "Tên header HTTP không hợp lệ"}, 400, head_only=head_only, close=True)
            return False
        if any(("\r" in v or "\n" in v or "\x00" in v) for v in self.headers.values()):
            self._json({"error": "Giá trị header HTTP không hợp lệ"}, 400, head_only=head_only, close=True)
            return False
        hosts = self.headers.get_all("Host") or []
        if len(hosts) != 1:
            self._json({"error": "Thiếu hoặc trùng header Host"}, 400, head_only=head_only, close=True)
            return False
        host = hosts[0].strip(" \t").lower()
        if host not in self._allowed_hosts():
            self._json({"error": "Host không được phép"}, 403, head_only=head_only, close=True)
            return False
        if require_origin_match:
            origins = self.headers.get_all("Origin") or []
            if len(origins) > 1:
                self._json({"error": "Header Origin không hợp lệ"}, 403, head_only=head_only, close=True)
                return False
            if len(origins) == 1:
                origin = origins[0].strip(" \t").lower()
                if origin != f"http://{host}":
                    self._json({"error": "Origin không khớp Host"}, 403, head_only=head_only, close=True)
                    return False
        return True

    def _read_json_body(self, max_body: int, *, allow_empty: bool = False) -> Tuple[Optional[Any], bool]:
        """Đọc body chặt chẽ (chặn Transfer-Encoding, trùng Content-Length, số âm/rác, quá cỡ, EOF sớm)."""
        if self.headers.get_all("Transfer-Encoding"):
            self._json({"error": "Không hỗ trợ Transfer-Encoding"}, 400, close=True)
            return None, False
        cl_list = self.headers.get_all("Content-Length") or []
        if len(cl_list) > 1:
            self._json({"error": "Trùng header Content-Length"}, 400, close=True)
            return None, False
        if len(cl_list) == 0:
            if allow_empty:
                return {}, True
            self._json({"error": "Thiếu header Content-Length"}, 411, close=True)
            return None, False
        cl_raw = cl_list[0].strip(" \t")
        if not DIGITS_RE.match(cl_raw):
            self._json({"error": "Content-Length không hợp lệ"}, 400, close=True)
            return None, False
        if len(cl_raw) > 16:
            self._json({"error": f"Dữ liệu vượt giới hạn ({max_body // (1024 * 1024)} MB)"}, 413, close=True)
            return None, False
        n = int(cl_raw)
        if n > max_body:
            self._json({"error": f"Dữ liệu vượt giới hạn ({max_body // (1024 * 1024)} MB)"}, 413, close=True)
            return None, False
        if n == 0:
            if allow_empty:
                return {}, True
            self._json({"error": "Body JSON không được rỗng"}, 400, close=True)
            return None, False
        ct = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip(" \t").lower()
        if ct != "application/json":
            self._json({"error": "Yêu cầu Content-Type: application/json"}, 415, close=True)
            return None, False

        chunks = []
        rem = n
        # M4: tổng hạn cứng đọc body để chặn slowloris nhỏ giọt 1 byte / 9s
        read_dl = time.monotonic() + MAX_BODY_READ_S
        try:
            while rem > 0:
                left = read_dl - time.monotonic()
                if left <= 0.0:
                    self._json({"error": "Quá tổng thời gian đọc dữ liệu"}, 408, close=True)
                    return None, False
                try:
                    self.request.settimeout(min(SOCKET_TIMEOUT_S, max(0.1, left)))
                except OSError:
                    pass
                # R2-M1: dùng `read1` (tối đa 1 lần recv) thay vì `read` để vòng lặp kiểm hạn MAX_BODY_READ_S mỗi gói
                chunk = self.rfile.read1(min(65536, rem))
                if not chunk:
                    self._json({"error": "Kết nối ngắt sớm trước khi nhận đủ dữ liệu"}, 400, close=True)
                    return None, False
                chunks.append(chunk)
                rem -= len(chunk)
        except (TimeoutError, OSError):
            self._json({"error": "Quá thời gian đọc dữ liệu"}, 408, close=True)
            return None, False
        finally:
            try:
                self.request.settimeout(SOCKET_TIMEOUT_S)
            except OSError:
                pass
        try:
            obj = _load_json_finite(b"".join(chunks).decode("utf-8"))
        except Exception:
            self._json({"error": "JSON không hợp lệ hoặc chứa NaN/Infinity"}, 400)
            return None, False
        if not isinstance(obj, dict):
            self._json({"error": "Body JSON phải là object"}, 400)
            return None, False
        if not _check_json_depth(obj, MAX_JSON_DEPTH):
            self._json({"error": f"JSON lồng quá sâu (tối đa {MAX_JSON_DEPTH} tầng) hoặc chứa ký tự surrogate không hợp lệ"}, 400)
            return None, False
        return obj, True

    def _load_manifest(self) -> Dict[str, Any]:
        mp = self.server.demos_dir / "manifest.json"
        if not mp.is_file():
            return {"version": 1, "demos": []}
        try:
            data = _load_json_finite(mp.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {"version": 1, "demos": []}
        except Exception:
            return {"version": 1, "demos": []}

    def _handle_get_or_head(self, head_only: bool) -> None:
        if not self._check_host_and_origin(require_origin_match=False, head_only=head_only):
            return
        # H3: chặn request smuggling CL.0 / TE.0 trên GET/HEAD có body chưa đọc
        if self.headers.get_all("Transfer-Encoding"):
            return self._json({"error": "GET/HEAD không chấp nhận Transfer-Encoding"}, 400, head_only=head_only, close=True)
        cl_list = self.headers.get_all("Content-Length") or []
        if len(cl_list) > 1 or any(c.strip(" \t") != "0" for c in cl_list):
            return self._json({"error": "GET/HEAD không chấp nhận body"}, 400, head_only=head_only, close=True)
        parsed = urlsplit(self.path)
        route = parsed.path
        qs = parse_qs(parsed.query, keep_blank_values=False)

        if route == "/api/health":
            return self._json({
                "status": "ok",
                "spyrrow_available": self.server.spyrrow_ok,
                "spyrrow_version": self.server.spyrrow_ver,
                "cpus": max(1, os.cpu_count() or 1),
                "active_job_id": self.server.jobs.active_job_id(),
                "max_input_bytes": MAX_INPUT_BODY,
                "max_check_bytes": MAX_CHECK_BODY,
                "max_placements": MAX_PLACEMENTS,
                "max_output_verts": MAX_OUTPUT_VERTS,
            }, head_only=head_only)

        if route == "/api/samples":
            dd = self.server.data_dir
            files = sorted(p.name for p in dd.glob("*.json") if SAFE_JSON_NAME_RE.match(p.name))[:1000] if dd.is_dir() else []
            return self._json({"samples": files, "available": bool(files)}, head_only=head_only)

        if route.startswith("/api/sample/"):
            raw_name = unquote(route[len("/api/sample/"):])
            p = _safe_resolve_json(self.server.data_dir, raw_name)
            if p is None:
                return self._json({"error": "Không tìm thấy tệp mẫu"}, 404, head_only=head_only)
            try:
                if p.stat().st_size > MAX_INPUT_BODY:
                    return self._json({"error": "Tệp mẫu vượt giới hạn Web"}, 413, head_only=head_only)
                inp = _load_json_finite(p.read_text(encoding="utf-8"))
                return self._json({"input": inp, "name": p.name, "input_hash": _canonical_hash(inp)}, head_only=head_only)
            except Exception:
                return self._json({"error": "Không đọc được tệp mẫu"}, 500, head_only=head_only)

        if route == "/api/demos":
            return self._json(self._load_manifest(), head_only=head_only)

        if route.startswith("/api/demo/load/"):
            did = unquote(route[len("/api/demo/load/"):])
            if not SAFE_ID_RE.match(did):
                return self._json({"error": "Mã demo không hợp lệ"}, 400, head_only=head_only)
            return self._serve_demo_load(did, head_only=head_only)

        if route.startswith("/api/demo/"):
            raw_name = unquote(route[len("/api/demo/"):])
            p = _safe_resolve_json(self.server.demos_dir, raw_name)
            if p is None or p.name == "manifest.json":
                return self._json({"error": "Không tìm thấy tệp demo"}, 404, head_only=head_only)
            try:
                if p.stat().st_size > MAX_CHECK_BODY:
                    return self._json({"error": "Tệp demo vượt giới hạn"}, 413, head_only=head_only)
                data = p.read_bytes()
                return self._send_bytes(data, "application/json; charset=utf-8", is_api=True, head_only=head_only)
            except OSError:
                return self._json({"error": "Không đọc được tệp demo"}, 500, head_only=head_only)

        if route == "/api/jobs":
            return self._json({"jobs": self.server.jobs.list_jobs(), "active_job_id": self.server.jobs.active_job_id()}, head_only=head_only)

        if route.startswith("/api/jobs/"):
            jid = route[len("/api/jobs/"):]
            if not SAFE_ID_RE.match(jid):
                return self._json({"error": "Mã job không hợp lệ"}, 400, head_only=head_only)
            since_raw = (qs.get("since") or ["0"])[0]
            since = int(since_raw) if (DIGITS_RE.match(since_raw) and len(since_raw) <= 18) else 0
            include_result = (qs.get("meta") or ["0"])[0] != "1"
            snap = self.server.jobs.get_snapshot(jid, since=since, include_result=include_result)
            if snap is None:
                return self._json({"error": "Không tìm thấy job"}, 404, head_only=head_only)
            return self._json(snap, head_only=head_only)

        if route in STATIC_ASSETS:
            fname, ctype = STATIC_ASSETS[route]
            try:
                base = STATIC_DIR.resolve(strict=True)
                fpath = (base / fname).resolve(strict=True)
                if fpath.parent != base or not fpath.is_file():
                    return self._json({"error": "Không tìm thấy tài nguyên"}, 404, head_only=head_only)
                csp = LANDING_CSP_HEADER if route in LANDING_ROUTES else CSP_HEADER
                return self._send_bytes(fpath.read_bytes(), ctype, is_api=False, head_only=head_only, csp=csp)
            except OSError:
                return self._json({"error": "Không đọc được tài nguyên"}, 500, head_only=head_only)

        return self._json({"error": "Không tìm thấy đường dẫn"}, 404, head_only=head_only)

    def _serve_demo_load(self, did: str, head_only: bool) -> None:
        man = self._load_manifest()
        entry = next((d for d in man.get("demos", []) if isinstance(d, dict) and d.get("id") == did), None)
        if entry is None:
            return self._json({"error": "Không tìm thấy kịch bản demo"}, 404, head_only=head_only)
        if not self.server.check_sem.acquire(blocking=False):
            return self._json({"error": "Hệ thống đang kiểm định tác vụ khác, vui lòng thử lại"}, 429, head_only=head_only)
        try:
            in_p = _safe_resolve_json(self.server.demos_dir, str(entry.get("input_file", "")))
            if in_p is None:
                return self._json({"error": "Thiếu tệp đề của demo"}, 500, head_only=head_only)
            in_b = in_p.read_bytes()
            if entry.get("input_sha256") and hashlib.sha256(in_b).hexdigest() != entry["input_sha256"]:
                return self._json({"error": "SHA-256 tệp đề demo không khớp manifest"}, 500, head_only=head_only)
            inp = _load_json_finite(in_b.decode("utf-8"))
            mode = str(entry.get("mode", "competition_strict"))
            spec = validator.validate_input(inp, mode=mode)
            in_hash = _canonical_hash(inp)

            def _load_run(meta: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
                if not isinstance(meta, dict):
                    return None
                rp = _safe_resolve_json(self.server.demos_dir, str(meta.get("file", "")))
                if rp is None:
                    raise FileNotFoundError("missing run file")
                rb = rp.read_bytes()
                if meta.get("sha256") and hashlib.sha256(rb).hexdigest() != meta["sha256"]:
                    raise ValueError("sha256 mismatch")
                out_obj = _load_json_finite(rb.decode("utf-8"))
                rep = validator.check(
                    inp, out_obj, spec=spec, input_mode=mode,
                    max_placements=MAX_PLACEMENTS, include_diagnostics=True,
                    max_diag_violations=MAX_DIAG_VIOLATIONS,
                )
                chk = normalize_check(
                    rep, inp, mode, in_hash,
                    time_verified=bool(meta.get("time_verified_offline", False)),
                    wall_seconds=meta.get("wall_s"),
                    solver_seconds=meta.get("wall_s"),
                    engine_used=str(meta.get("engine", "")),
                    warnings=spec.get("warnings"),
                )
                return {"meta": meta, "output": out_obj, "check": chk}

            run_a = _load_run(entry.get("run_a"))
            run_b = _load_run(entry.get("run_b"))
            return self._json({
                "demo": entry,
                "input": inp,
                "input_hash": in_hash,
                "run_a": run_a,
                "run_b": run_b,
            }, head_only=head_only)
        except Exception:
            return self._json({"error": "Không nạp hoặc kiểm định được kịch bản demo"}, 500, head_only=head_only)
        finally:
            self.server.check_sem.release()

    def do_GET(self) -> None:
        self._handle_get_or_head(head_only=False)

    def do_HEAD(self) -> None:
        self._handle_get_or_head(head_only=True)

    def do_POST(self) -> None:
        if not self._check_host_and_origin(require_origin_match=True):
            return
        route = urlsplit(self.path).path

        if route.startswith("/api/jobs/") and route.endswith("/cancel"):
            jid = route[len("/api/jobs/"):-len("/cancel")]
            if not SAFE_ID_RE.match(jid):
                return self._json({"error": "Mã job không hợp lệ"}, 400, close=True)
            _, ok = self._read_json_body(4096, allow_empty=True)
            if not ok:
                return
            st, changed = self.server.jobs.request_cancel(jid)
            if st is None:
                return self._json({"error": "Không tìm thấy job"}, 404)
            return self._json({"id": jid, "status": st, "cancel_requested": changed})

        if route == "/api/validate":
            req, ok = self._read_json_body(MAX_INPUT_BODY)
            if not ok or req is None:
                return
            if not self.server.check_sem.acquire(blocking=False):
                return self._json({"error": "Đang có tác vụ kiểm định khác, vui lòng thử lại"}, 429)
            try:
                inp = req.get("input")
                mode = str(req.get("mode", "competition_strict"))
                if mode not in validator.VALID_INPUT_MODES:
                    return self._json({"error": "Chế độ kiểm định không hợp lệ"}, 400)
                b_err = _check_input_bounds(inp)
                if b_err:
                    return self._json({"error": b_err}, 400)
                spec = validator.validate_input(inp, mode=mode)
                ub = validator.upper_bound(spec)
                return self._json({
                    "valid": True,
                    "input_hash": _canonical_hash(inp),
                    "mode": mode,
                    "L": spec["L"],
                    "W": spec["W"],
                    "n_types": len(spec["types"]),
                    "total_qty": sum(int(t["qty"]) for t in spec["types"].values()),
                    "set_area": spec["set_area"],
                    "upper_bound": ub if ub <= 9_007_199_254_740_991 else str(ub),
                    "warnings": [_sanitize_msg(w) for w in spec.get("warnings", [])[:50]],
                })
            except validator.InputError as e:
                return self._json({"error": _sanitize_msg(str(e))}, 400)
            except Exception:
                return self._json({"error": "Lỗi xử lý nội bộ"}, 500)
            finally:
                self.server.check_sem.release()

        if route == "/api/check":
            req, ok = self._read_json_body(MAX_CHECK_BODY)
            if not ok or req is None:
                return
            if not self.server.check_sem.acquire(blocking=False):
                return self._json({"error": "Đang có 2 tác vụ kiểm định song song, vui lòng chờ giây lát"}, 429)
            try:
                inp = req.get("input")
                out = req.get("output")
                mode = str(req.get("mode", "research"))
                if mode not in validator.VALID_INPUT_MODES:
                    return self._json({"error": "Chế độ kiểm định không hợp lệ"}, 400)
                b_in = _check_input_bounds(inp)
                if b_in:
                    return self._json({"error": b_in}, 400)
                spec = validator.validate_input(inp, mode=mode)
                in_hash = _canonical_hash(inp)
                b_out = _check_output_bounds(out)
                if b_out:
                    # Trả trạng thái `incomplete` thay vì im lặng (P0.8)
                    rep_inc = {
                        "valid": False, "incomplete": True, "n_strict": 0, "n_raw": 0,
                        "WA_strict": spec["L"] * spec["W"], "utilization_strict": 0.0,
                        "set_area": spec["set_area"], "upper_bound": validator.upper_bound(spec),
                        "errors": [b_out], "bad_sets": [], "violations": [], "violations_truncated": True,
                    }
                    return self._json({"check": normalize_check(rep_inc, inp, mode, in_hash, time_verified=False, warnings=spec.get("warnings"))})
                rep, warns_l = _run_bounded_check(inp, out, mode, spec, timeout_s=CHECK_TIMEOUT_S)
                return self._json({"check": normalize_check(rep, inp, mode, in_hash, time_verified=False, warnings=warns_l)})
            except validator.InputError as e:
                return self._json({"error": _sanitize_msg(str(e))}, 400)
            except Exception:
                return self._json({"error": "Lỗi xử lý nội bộ"}, 500)
            finally:
                self.server.check_sem.release()

        if route == "/api/jobs":
            req, ok = self._read_json_body(MAX_INPUT_BODY)
            if not ok or req is None:
                return
            try:
                inp = req.get("input")
                mode = str(req.get("mode", "competition_strict"))
                if mode not in validator.VALID_INPUT_MODES:
                    return self._json({"error": "Chế độ kiểm định không hợp lệ"}, 400)
                engine = str(req.get("engine", "auto"))
                if engine not in ("auto", "sparrow", "raster"):
                    return self._json({"error": "Engine phải thuộc {auto, sparrow, raster}"}, 400)
                if engine == "sparrow" and not self.server.spyrrow_ok:
                    return self._json({"error": "Engine sparrow chưa khả dụng (chưa cài spyrrow); hãy chọn auto hoặc raster"}, 400)
                raw_t = req.get("time", 30)
                if not validator._is_num(raw_t):
                    return self._json({"error": "Thời gian chạy phải là số thực hữu hạn"}, 400)
                t_val = float(min(max(float(raw_t), 5.0), 110.0))
                raw_w = req.get("workers", None)
                workers: Optional[int] = None
                if raw_w is not None:
                    max_cpu = max(1, os.cpu_count() or 1)
                    if not validator._is_int(raw_w) or raw_w < 1 or raw_w > max_cpu:
                        return self._json({"error": f"Số worker phải là số nguyên trong [1, {max_cpu}]"}, 400)
                    workers = int(raw_w)
                b_in = _check_input_bounds(inp)
                if b_in:
                    return self._json({"error": b_in}, 400)
                if not self.server.check_sem.acquire(blocking=False):
                    return self._json({"error": "Hệ thống đang kiểm định tác vụ khác, vui lòng thử lại"}, 429)
                try:
                    validator.validate_input(inp, mode=mode)
                    in_hash = _canonical_hash(inp)
                finally:
                    self.server.check_sem.release()
                rec, busy = self.server.jobs.submit(
                    inp, in_hash, mode, t_val, workers, engine,
                    input_name=str(req.get("name", "")),
                )
                if rec is None:
                    if busy and SAFE_ID_RE.match(busy):
                        return self._json({"error": "Đang có một tiến trình tối ưu khác chạy, vui lòng chờ hoặc hủy", "active_job_id": busy}, 429)
                    return self._json({"error": busy or "Không thể tạo job"}, 503)
                snap = self.server.jobs.get_snapshot(rec.id, since=0, include_result=False)
                return self._json(snap, 202)
            except validator.InputError as e:
                return self._json({"error": _sanitize_msg(str(e))}, 400)
            except Exception:
                return self._json({"error": "Lỗi xử lý nội bộ"}, 500)

        if route == "/api/solve":
            # Adapter tương thích ngược (P0.9): mặc định 30s, kẹp [30, 110], chấp nhận chuỗi số, dùng chung solve slot
            req, ok = self._read_json_body(MAX_INPUT_BODY)
            if not ok or req is None:
                return
            try:
                inp = req.get("input")
                raw_t = req.get("time", 30)
                if isinstance(raw_t, bool):
                    return self._json({"error": "Thời gian chạy không hợp lệ"}, 400)
                try:
                    t_f = float(raw_t)
                except (TypeError, ValueError, OverflowError):
                    return self._json({"error": "Thời gian chạy không hợp lệ"}, 400)
                if not math.isfinite(t_f):
                    return self._json({"error": "Thời gian chạy không hợp lệ"}, 400)
                t_val = float(min(max(t_f, 30.0), 110.0))
                b_in = _check_input_bounds(inp)
                if b_in:
                    return self._json({"error": b_in}, 400)
                if not self.server.check_sem.acquire(blocking=False):
                    return self._json({"error": "Hệ thống đang kiểm định tác vụ khác, vui lòng thử lại"}, 429)
                try:
                    validator.validate_input(inp, mode="research")
                    in_hash = _canonical_hash(inp)
                finally:
                    self.server.check_sem.release()
                rec, busy = self.server.jobs.submit(inp, in_hash, "research", t_val, None, "auto", input_name="api_solve")
                if rec is None:
                    if busy and SAFE_ID_RE.match(busy):
                        return self._json({"error": "Đang có một tiến trình tối ưu khác chạy, vui lòng chờ xong", "active_job_id": busy}, 429)
                    return self._json({"error": busy or "Không thể tạo job"}, 503)
                wait_grace = (18.0 if os.name == "nt" else 10.0) + CHECK_TIMEOUT_S + 8.0
                snap = self.server.jobs.wait_for(rec.id, timeout=t_val + wait_grace)
                if snap is None or snap.get("status") != "completed":
                    msg = (snap or {}).get("error") or "Tiến trình tối ưu không hoàn tất"
                    code = 499 if (snap or {}).get("status") == "cancelled" else 500
                    return self._json({"error": msg}, code)
                return self._json({
                    "output": snap.get("output"),
                    "check": snap.get("check"),
                    "seconds": snap.get("elapsed_s", 0.0),
                })
            except validator.InputError as e:
                return self._json({"error": _sanitize_msg(str(e))}, 400)
            except Exception:
                return self._json({"error": "Lỗi xử lý nội bộ"}, 500)

        return self._json({"error": "Không có endpoint"}, 404, close=True)


def create_server(
    host: str = "127.0.0.1",
    port: int = 8000,
    *,
    data_dir: Optional[Path] = None,
    demos_dir: Optional[Path] = None,
    worker_cmd: Optional[List[str]] = None,
) -> BoundedHTTPServer:
    jobs = JobManager(worker_cmd=worker_cmd)
    srv = BoundedHTTPServer(
        (host, int(port)),
        TacHandler,
        data_dir=Path(data_dir) if data_dir is not None else DEFAULT_DATA_DIR,
        demos_dir=Path(demos_dir) if demos_dir is not None else DEFAULT_DEMOS_DIR,
        jobs=jobs,
    )
    atexit.register(jobs.shutdown)
    return srv


def _force_utf8_stdio() -> None:
    """Console Windows mặc định dùng cp1252/cp1258: in tiếng Việt sẽ ném UnicodeEncodeError và làm sập server."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


if __name__ == "__main__":
    _force_utf8_stdio()
    port = int(os.environ.get("PORT", 8000))
    srv = create_server("127.0.0.1", port)
    print(f"FabricForge Web Demo đang chạy tại http://127.0.0.1:{srv.server_port} (spyrrow={srv.spyrrow_ver or 'chưa cài'})")
    print(f"  Trang giới thiệu: http://127.0.0.1:{srv.server_port}/")
    print(f"  Bàn tối ưu:       http://127.0.0.1:{srv.server_port}/app", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nĐang dừng máy chủ...")
    finally:
        srv.server_close()
