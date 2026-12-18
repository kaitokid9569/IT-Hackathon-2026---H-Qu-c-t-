"""Bộ xếp mảnh chỉ vừa tấm khi xoay xiên (`tilt_packer.py`) và nhánh nối vào `solver.py`."""
import json
import pathlib
import subprocess
import sys
import time

import pytest

NEST = pathlib.Path(__file__).resolve().parents[1]
DATA = NEST.parent / "data" / "ITHackathon" / "train"
if str(NEST) not in sys.path:
    sys.path.insert(0, str(NEST))

import tilt_packer  # noqa: E402
from validator import check  # noqa: E402

L, W = 6000, 1500


def _bar(length, thick, pid="bar", qty=1):
    return {"id": pid, "quantity": qty, "vertices": [[0, 0], [length, 0], [length, thick], [0, thick]]}


BAR = {"L": L, "W": W, "pieces": [_bar(6100, 5)]}              # chỉ vừa khi nghiêng ~10,4°
THICK = {"L": L, "W": W, "pieces": [_bar(6100, 200)]}          # không vừa ở bất kỳ góc nào
TWO = {"L": L, "W": W, "pieces": [_bar(6020, 8, "b1", 2), _bar(6150, 12, "b2", 1)]}
MIX = {"L": L, "W": W, "pieces": [
    _bar(6050, 30),
    {"id": "rect", "quantity": 2, "vertices": [[0, 0], [200, 0], [200, 100], [0, 100]]},
    {"id": "disc", "quantity": 1, "radius": 40},
    {"id": "L", "quantity": 1, "vertices": [[0, 0], [250, 0], [250, 60], [60, 60], [60, 300], [0, 300]]},
]}


def test_detection_tilted_and_infeasible():
    assert tilt_packer.needs_tilted_fit(BAR)
    assert not tilt_packer.proven_infeasible(BAR)
    assert tilt_packer.needs_tilted_fit(THICK) and tilt_packer.proven_infeasible(THICK)
    big_circle = {"L": L, "W": W, "pieces": [{"id": "c", "quantity": 1, "radius": 751}]}
    assert tilt_packer.proven_infeasible(big_circle)
    ok_circle = {"L": L, "W": W, "pieces": [{"id": "c", "quantity": 1, "radius": 750}]}
    assert not tilt_packer.proven_infeasible(ok_circle)


@pytest.mark.skipif(not DATA.is_dir(), reason="thiếu dữ liệu train")
def test_training_data_never_takes_tilt_branch():
    """Rập quần thật luôn vừa tấm ở góc vuông/MRR: nhánh mới không được thay đổi kết quả trên dữ liệu thi."""
    files = sorted(DATA.glob("set_*.json"))[:200]
    assert files
    for f in files:
        assert not tilt_packer.needs_tilted_fit(json.loads(f.read_text(encoding="utf-8"))), f.name


@pytest.mark.parametrize("inp,n_min", [(BAR, 60), (TWO, 3), (MIX, 10)])
def test_tilt_packer_valid_and_dense(inp, n_min):
    res = tilt_packer.solve(inp, deadline=time.monotonic() + 45)
    assert res is not None
    rep = check(inp, res["out"], input_mode="competition_strict")
    assert rep["valid"] and rep["n_strict"] == res["n_strict"] >= n_min
    for pl in res["out"]["placements"]:
        assert isinstance(pl["set_id"], int)
        if pl["piece_id"] == "disc":
            assert "center" in pl and "vertices" not in pl


def test_tilt_packer_respects_deadline():
    t0 = time.monotonic()
    tilt_packer.solve(MIX, deadline=t0 + 3.0)
    assert time.monotonic() - t0 < 6.0


def _run_cli(tmp_path, inp, budget):
    ip, op = tmp_path / "in.json", tmp_path / "out.json"
    ip.write_text(json.dumps(inp), encoding="utf-8")
    t0 = time.monotonic()
    r = subprocess.run([sys.executable, "solver.py", str(ip), str(op), "--time", str(budget), "-v"],
                       cwd=NEST, capture_output=True, text=True, encoding="utf-8", timeout=budget + 30)
    wall = time.monotonic() - t0
    assert r.returncode == 0, r.stderr[-1500:]
    out = json.loads(op.read_text(encoding="utf-8"))
    return out, wall, r.stderr


@pytest.mark.slow
def test_solver_cli_uses_tilt_packer(tmp_path):
    out, wall, err = _run_cli(tmp_path, BAR, 30)
    rep = check(BAR, out, input_mode="competition_strict")
    assert rep["valid"] and rep["n_strict"] >= 60, err[-800:]
    assert "tilt_packer=" in err and wall < 32


@pytest.mark.slow
def test_solver_cli_proven_infeasible_returns_fast(tmp_path):
    out, wall, err = _run_cli(tmp_path, THICK, 100)
    assert out == {"placements": []}
    assert check(THICK, out)["valid"]
    assert wall < 15, wall
