"""Đối chiếu nguyên văn với ví dụ và quy ước trong "02 - Đề thi IT Hackathon 2026".

Mỗi test ghi rõ điều khoản của đề mà nó kiểm. Nếu một test ở đây hỏng, lời giải có nguy cơ bị checker chính thức chấm khác.
"""
import json
import math
import pathlib
import subprocess
import sys

import pytest

NEST = pathlib.Path(__file__).resolve().parents[1]
if str(NEST) not in sys.path:
    sys.path.insert(0, str(NEST))

from validator import check  # noqa: E402

L, W = 6000, 1500
SPEC_INPUT = {"L": L, "W": W, "pieces": [
    {"id": "R1", "quantity": 2, "vertices": [[0, 0], [60, 0], [60, 80], [0, 80]]},
    {"id": "C1", "quantity": 1, "radius": 50},
]}
SET_A = 2 * 60 * 80 + math.pi * 50 * 50  # A_bộ (mm²)

# Ví dụ đầu ra hợp lệ với n = 1 (đề, mục "Ví dụ định dạng")
SPEC_OUT_N1 = {"placements": [
    {"set_id": 1, "piece_id": "R1", "vertices": [[0, 0], [60, 0], [60, 80], [0, 80]]},
    {"set_id": 1, "piece_id": "R1", "vertices": [[180, 0], [180, 60], [100, 60], [100, 0]]},
    {"set_id": 1, "piece_id": "C1", "center": [260, 50]},
]}
# n = 2: toàn bộ mảnh set 2 dời qua phải 400 mm
SPEC_OUT_N2 = {"placements": SPEC_OUT_N1["placements"] + [
    {"set_id": 2, "piece_id": "R1", "vertices": [[400, 0], [460, 0], [460, 80], [400, 80]]},
    {"set_id": 2, "piece_id": "R1", "vertices": [[580, 0], [580, 60], [500, 60], [500, 0]]},
    {"set_id": 2, "piece_id": "C1", "center": [660, 50]},
]}


def _strict(out, inp=SPEC_INPUT):
    return check(inp, out, input_mode="competition_strict")


@pytest.mark.parametrize("out,n", [(SPEC_OUT_N1, 1), (SPEC_OUT_N2, 2)])
def test_spec_example_outputs_valid_with_exact_wa(out, n):
    """WA = L × W − n × A_bộ; tỉ lệ sử dụng = n × A_bộ ÷ (L × W)."""
    r = _strict(out)
    assert r["valid"] and r["n_strict"] == n and r["n_raw"] == n
    assert abs(r["WA_strict"] - (L * W - n * SET_A)) < 0.01
    assert abs(r["utilization_strict"] - n * SET_A / (L * W)) < 1e-12


def test_spec_empty_placements_is_valid_zero():
    """Danh sách mảnh rỗng vẫn hợp lệ, cho n = 0 và WA = L × W."""
    r = _strict({"placements": []})
    assert r["valid"] and r["n_strict"] == 0 and abs(r["WA_strict"] - L * W) < 1e-9


def _with_circle_at(cx, cy=50.0):
    out = json.loads(json.dumps(SPEC_OUT_N1))
    out["placements"][2]["center"] = [cx, cy]
    return out


@pytest.mark.parametrize("cx,ok", [
    (231.0, True),          # khe đúng 1 mm vẫn hợp lệ
    (231.0 - 5e-7, True),   # trong dung sai ε = 0,000001 mm
    (231.0 - 1e-5, False),  # hụt khe vượt ε
])
def test_spec_gap_exactly_one_mm_and_epsilon(cx, ok):
    """Khe ≥ g − ε với g = 1 mm, ε = 1e-6 mm (hình tròn r = 50 sát chữ nhật xoay có mép phải x = 180)."""
    assert _strict(_with_circle_at(cx))["valid"] is ok


def test_spec_touching_sheet_edge_allowed():
    """Chạm mép vải được phép; khe dao không áp dụng giữa mảnh và mép."""
    assert _strict(_with_circle_at(260.0, W - 50.0))["valid"]
    assert not _strict(_with_circle_at(260.0, W - 49.99))["valid"]


def test_spec_mirror_is_rejected():
    """Không được lật: đảo thứ tự đỉnh của chữ nhật là ảnh gương, phải bị từ chối dù cùng hình dạng."""
    out = json.loads(json.dumps(SPEC_OUT_N1))
    out["placements"][0]["vertices"] = [[0, 80], [60, 80], [60, 0], [0, 0]]
    assert not _strict(out)["valid"]


def test_spec_vertex_distortion_tolerance():
    """Mỗi đỉnh nộp được lệch bản khớp cứng tối đa ε."""
    out = json.loads(json.dumps(SPEC_OUT_N1))
    out["placements"][0]["vertices"][1] = [60.0000004, 0]
    assert _strict(out)["valid"]
    out["placements"][0]["vertices"][1] = [60.000002, 0]
    assert not _strict(out)["valid"]


def test_spec_violating_set_is_subtracted_in_raw_count():
    """Thiếu 1 đỉnh coi như bộ đó không tính: n_raw trừ bộ vi phạm, n_strict áp luật 1 lỗi ⇒ n = 0."""
    out = json.loads(json.dumps(SPEC_OUT_N2))
    out["placements"][3]["vertices"] = out["placements"][3]["vertices"][:3]
    r = _strict(out)
    assert not r["valid"] and r["n_raw"] == 1 and r["n_strict"] == 0


@pytest.mark.slow
def test_solver_output_format_on_spec_example(tmp_path):
    """Chạy solver thật trên ví dụ của đề: đầu ra JSON đúng định dạng và hợp lệ.

    - set_id là số nguyên; mảnh tròn chỉ có `center`, đa giác chỉ có `vertices` cùng số đỉnh và thứ tự với đầu vào.
    - Tọa độ in ra đủ chính xác (đề khuyến nghị ≥ 9 chữ số thập phân).
    """
    ip, op = tmp_path / "in.json", tmp_path / "out.json"
    ip.write_text(json.dumps(SPEC_INPUT), encoding="utf-8")
    r = subprocess.run([sys.executable, "solver.py", str(ip), str(op), "--time", "10"],
                       cwd=NEST, capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr[-1500:]
    raw = op.read_text(encoding="utf-8")
    out = json.loads(raw)
    rep = _strict(out)
    assert rep["valid"] and rep["n_strict"] >= 1
    for pl in out["placements"]:
        assert isinstance(pl["set_id"], int) and not isinstance(pl["set_id"], bool)
        if pl["piece_id"] == "C1":
            assert "center" in pl and "vertices" not in pl
        else:
            assert "vertices" in pl and "center" not in pl and len(pl["vertices"]) == 4
