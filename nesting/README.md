# Giác sơ đồ cắt vải: IT Hackathon 2026 (vòng loại)

Solver cho bài toán xếp rập 2D bất quy tắc (irregular nesting): xếp tối đa số **bộ rập hoàn chỉnh** lên tấm vải `6000 × 1500 mm`, xoay tự do (không lật/không scale), khe cắt Euclid giữa mọi cặp mảnh `≥ 1 mm` (chạm mép vải được phép), giới hạn `≤ 120 s`/bộ test. Repo gồm solver hai tầng (mặc định **`C3.1`** dựa trên lõi `sparrow` gia cố + khử đối xứng quay chính xác + nén hậu xử lý `Trans-SLP/HiGHS` + cứng hóa vòng đời/HMAC, và dự phòng **`C1`** raster/FFT nén chính xác), validator hình học vector độc lập và web demo xem sơ đồ cắt.

## Cài đặt

Cần Python **3.10 trở lên** (đã kiểm nghiệm thực tế trên **Python 3.11.8** Windows và **Python 3.13** Linux Kaggle).

**1. Cài đặt đầy đủ (khuyên dùng — bật engine mặc định `C3.1` với `spyrrow==0.10.0`):**

```bash
pip install -r requirements.txt
python scripts/smoke_check.py --require-sparrow
```

**2. Cài đặt thuần Python (nếu môi trường chấm không cài được wheel Rust `spyrrow` hoặc chạy offline không có wheel `spyrrow`):**

```bash
pip install -r requirements-base.txt
python scripts/smoke_check.py --force-c1
```

> Lưu ý đóng gói: tách riêng [requirements-base.txt](requirements-base.txt) (`numpy`, `scipy`, `shapely`) và [requirements.txt](requirements.txt) (`+ spyrrow==0.10.0`) để tránh việc `pip install` dừng lỗi trước khi solver kịp chạy. Khi thiếu `spyrrow`, solver tự phát hiện trong `< 1 ms` và chạy hoàn toàn bằng đường dự phòng thuần Python **`C1`**. Kiểm kê đầy đủ giấy phép bên thứ ba (`MIT`, `BSD-3-Clause`, `MPL-2.0`, `LGPL-2.1`) xem tại [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

Dữ liệu huấn luyện của ban tổ chức:

```bash
git clone https://github.com/miqua2308/ITHackathon.git ../data/ITHackathon
```

## Chạy

| Mục đích | Lệnh |
|---|---|
| Giải một bộ test (mặc định `C3.1`) | `python solver.py input.json output.json --time 100 -v` |
| Tái lập bản `C2.1` (tắt `sym_dedup` + `slp_rescue` + `geo_hybrid`) | `python solver.py input.json output.json --time 100 --override '{"sp_sym_dedup": false, "sp_slp_rescue": false, "geo_hybrid": false}'` |
| Chạy đường dự phòng `C1` (raster + nén chính xác) | `python solver.py input.json output.json --time 100 --override '{"engine": "raster"}'` |
| Tái lập bản `B0-fixed` | `python solver.py input.json output.json --time 100 --override '{"engine": "raster", "inc": false, "rr": false}'` |
| Kiểm tra lời giải (validator độc lập strict) | `python validator.py input.json output.json` |
| Vẽ SVG | `python render.py input.json output.json out.svg` |
| Chạy kiểm thử hồi quy & đối kháng | `python -m pytest -q` |
| Web demo offline (4 tab: Tối ưu, A/B, Visual QA, PPJ) | `python web/server.py`, sau đó mở `http://localhost:8000` (trang giới thiệu) hoặc `http://localhost:8000/app` (bàn tối ưu); đổi cổng bằng `PORT=18080` |
| Kiểm thử bám nguyên văn ví dụ của đề | `python -m pytest -q tests/test_spec_examples.py` |
| Kiểm thử bộ xếp mảnh xoay xiên (`tilt_packer.py`) | `python -m pytest -q tests/test_tilt_packer.py`; tắt nhánh bằng `--override '{"tilt_fallback": false}'` |
| Chạy kiểm thử ngoài phân phối OOD 83 ca (9 họ) | `python benchmarks/gen_ood_suite.py --run --time 30 --workers 4` |

`--time` là ngân sách **end-to-end** tính từ lúc tiến trình khởi động (mặc định `100 s`, chừa biên an toàn ~20 s so với giới hạn cứng `120 s` của đề). Dùng `--workers` để chỉ định số luồng/tiến trình nếu cần.

## Kiến trúc & thuật toán (`C3.1`)

1. **Quy đổi bài toán knapsack → chuỗi bài toán quyết định strip packing ([sparrow_engine.py](sparrow_engine.py)).** Với số bộ `n`, giải bài toán xếp dải cao `W`, `demand = n × quantity` bằng lõi nguồn mở `sparrow` (MIT, Gardeyn et al. 2025) / `jagua-rs` (MPL-2.0) qua `spyrrow 0.10.0`.
2. **Đóng góp kỹ thuật của đội trên lõi `sparrow`:**
   - **Thu hồi đệm mép vải (`wall_reclaim`):** `jagua-rs` tự chừa khoảng cách `sep` ở cả 4 mép biên (gây hao `2·sep` trên cả `W` và `L`), trong khi đề cho phép chạm mép vải. Solver chạy dải cao `H_eff = W + 2·sep − 0,004`, kiểm độ rộng thật `real_span ≤ (L, W)` trực tiếp trên luồng `ProgressQueue`, rồi tịnh tiến cứng toàn bộ bố cục về sát `(0, 0)` (bảo toàn 100% khoảng cách cặp và phép xoay cứng).
   - **Chọn góc xoay `mrr4` + khử đối xứng quay chính xác (`sym_dedup`) + mở góc chéo:** 4 góc vuông quanh hình chữ nhật bao xoay nhỏ nhất (MRR) giúp tăng mật độ mạnh so với xoay tự do thuần; các mảnh có đối xứng quay chính xác 90°/180° (kiểm toán không sai số bằng `fractions.Fraction` + KMP tuyến tính $O(k)$) được khử góc dư thừa giúp tăng tốc tìm kiếm mà không ảnh hưởng ca bất đối xứng; mảnh không vừa ở `mrr4` tự động mở sang xoay tự do.
   - **Bộ giải lai hình học thuần túy ([geometric_solver.py](geometric_solver.py)):** xử lý nhanh bằng giải tích (không phụ thuộc ID, cô lập subprocess kill cứng cho đầu vào lớn) cho các ca đơn loại có cấu trúc: hình tròn đồng nhất (lưới chữ nhật & tam giác so le, `r = 750 mm` đạt `3` bộ tối ưu trong `0,021 s`; `r = 1 mm` đạt trần an toàn `15.000` mảnh trong `0,723 s`), hình chữ nhật đồng nhất và đa giác sát biên `exact-fit`. Mặc định `geo_hybrid = None` (tự bật khi `engine == "sparrow"` để không phá các lệnh tái lập `C1`); trên `1.000/1.000` tệp `train` (đều có `> 1` loại mảnh), nhánh này thoát trước cả khi `import`.
   - **Nén hậu xử lý `Trans-SLP / HiGHS` trong cửa sổ dự phòng ([slp_rescue.py](slp_rescue.py)):** khi lượt biên `n = lo + 1` kết thúc sát nút (`L < real_span_x ≤ L + 45 mm`), solver chạy quy hoạch tuyến tính tuần tự tịnh tiến ở `float64` (HiGHS sparse LP + `STRtree` thuần hộp bao theo lô + backtrack chọn lọc + xác minh lại strict) trong cửa sổ nhàn rỗi `97,55→99,35 s`, cứu nội bộ lũy kế **`+20` ca (`slp_rescue_ok`) / `0` thua quan sát** qua **812 lượt chạy Kaggle 100 s** *(không phải 812 ca độc lập vì `E23a–d` lặp 5 nhánh trên cùng 60 ca `dev3`; gồm `602` ở `E23a–d/E24/E25` + `60` ở `ablation60` + `150` ở `holdout4`)*.
   - **Chống mất chính xác `f32`, an toàn vòng đời & khôi phục HMAC (`C2.1`/`C3.1`):** căn tâm đa giác ở `float64`, `sep = 1,005 mm`, `conc = (0,01, 0,01)`, đồng hồ `monotonic` thống nhất, IPC không chặn, `_BoundedValidator` khởi động song song với rào cản `_is_fast_prep_safe`, và checkpoint đĩa xác thực **HMAC-SHA256**.
   - **Leo thang có khung chống overshoot (`bracketed escalation`):** thăm dò `n_start = 0,5·UB` có giới hạn thời gian và tự lùi khi mật độ thấp; các bước nhảy `⌊n·L/w⌋` có trần thời gian và thu hẹp khung / nhị phân `O(log)` nếu nhảy quá đà; cấp trọn ngân sách ở đúng biên `lo + 1`.
3. **Đường dự phòng thuần Python `C1` ([solver.py](solver.py), [compact.py](compact.py)).** Raster bảo thủ (mặt nạ tròn chính xác + `safe_quad_segs`) + tương quan FFT BLF + nén chính xác từng mảnh ngay khi đặt (`Packer.run_inc`, Umetani & Murakami 2022) + `ruin_recreate` đuôi (Schrimpf et al. 2000), đa tiến trình `Process + Queue` có checkpoint và dừng cứng.
4. **Kiểm chứng bắt buộc ([validator.py](validator.py)).** Mọi nghiệm ứng viên và file JSON sau khi ghi ra đĩa (`dump` nguyên tử 9 chữ số thập phân, cấm `NaN/Inf`) đều được kiểm lại bằng validator hình học vector độc lập — tách 2 chế độ `competition_strict` (áp đúng giới hạn đề: `≤ 30` loại, `≤ 40` mảnh/bộ, `3–256` đỉnh, `L/W/radius` nguyên) và `research`, `signed_area` & `fit_rigid` bất biến tịnh tiến, `STRtree` thuần hộp bao theo lô chống OOM, chẩn đoán tùy chọn `min_gap_exact` & đoạn chứng nhân `p1–p2` phục vụ Visual QA, điểm **strict**: 1 lỗi bất kỳ ⇒ `n = 0`.
5. **Giao diện mở rộng cho Chung kết ([interfaces.py](interfaces.py)).** Chuẩn hóa `ProblemSpec`, `SolveConfig`, `SolveResult`, `ProgressEvent` (kèm bọc đơn điệu và lọc `NaN/Inf`).

## Kết quả thực nghiệm (Kaggle CPU 4 vCPU Xeon 2,2 GHz, `--time 100`, ghép cặp AB/BA)

| Tập đánh giá | So sánh | Tổng `n` strict | Tổng `WA_strict` (mm²) | Thắng / Thua / Hòa | Hiệu suất vải TB | Hợp lệ / Timeout | RSS đỉnh |
|---|---|---:|---:|---:|---:|---:|---:|
| `holdout` (150 ca, E13) | `B0-fixed` → `C1` | 2.511 → **2.585** (+74) | 387,80M → **359,33M** (−7,3%) | 70 / 0 / 80 | — | 150/150 · 0 | 1.986 → 1.889 MB |
| `dev2` (60 ca, E15/E17/E19a) | `C1` → `C2` | 1.019 → **1.117** (+98, +9,6%) | 145,57M → **105,38M** (−27,6%) | 56 / 0 / 4 | 73,04% → **80,49%** | 60/60 · 0 | 1.733 → 312 MB |
| `holdout2` (152 ca, E20 — lần dùng đầu) | `C1` → `C2` | 2.661 → **2.900** (+239, +9,0%) | 369,52M → **276,03M** (−25,3%) | 143 / 0 / 9 (`p < 1e-40`) | 72,99% → **79,82%** (72,4–86,0%) | 152/152 · 0 (wall max 98,4 s) | 1.946 → 380 MB |
| `holdout3` (150 ca unseen, E24 — **kết quả âm, đã bác `n_cont=30`**) | `C2` → `C3` cũ (`4b161d5`) | 2.827 → 2.827 (+0) | 264,81M → 265,04M (+0,088%) | 9 / 9 / 132 | — | 150/150 · 0 | 325 → 428 MB |
| **`holdout2` (152 ca, E25 — hồi quy ghép cặp)** | `C2` (`b0b4f4a`) → `C3.1` (`927d572`) | 2.900 → **2.904** (+4) | 275,51M → **274,29M** (−0,442%) | 9 / 5 / 138 (`p = 0,424`) | 79,86% → **79,95%** (72,4–87,8%) | 152/152 · 0 (max 99,39 s) | 381 → 474 MB |
| **`holdout4` (150 ca MỚI CHƯA DÙNG, Exp B — xác nhận mù 1 lượt)** | **`A0_free` → `HEAD` (`f2c0b93`)** | **2.629 → 2.717 (+88)** | **305,36M → 273,19M (−32,17 m², −10,54%)** | **83 / 0 / 67 (`p = 2,07×10⁻²⁵`)** | **77,38% → 79,76%** (69,6–85,9%) | **150/150 · 0** (med 97,88 s, max 99,50 s) | **453 → 509 MB** |

### Ablation công bằng 5 arm trên cùng lõi `sparrow` (`ablation60`, 60 ca mới chưa dùng, 100 s, cân bằng 12/12 vị trí)

`A0_free` là *Free-rotation Sparrow trong demand-search wrapper chung của Tấc, `sep = 1,005 mm`* (bật `sp_sep=1.005` để an toàn `f32`, tắt toàn bộ cơ chế tăng cường của đội). Báo cáo JSON đầy đủ: [results/p4_summary/expa_report.json](results/p4_summary/expa_report.json) và [expb_report.json](results/p4_summary/expb_report.json).

| Arm | Cấu hình tăng thêm | Tổng `n` strict | Tổng `WA_strict` (m²) | Hiệu suất TB | So với arm trước / `A0_free` (`W/L/T`) | Hợp lệ / TO |
|---|---|---:|---:|---:|---|---|
| `A0_free` | Free-rotation Sparrow (wrapper chung) | 1.049 | 123,57 | 77,12% | — | 60/60 · 0 |
| `A1_mrr4` | `+ mrr4` (4 góc MRR + mở góc chéo) | **1.087** (+38) | **109,44** (−14,13 m², −11,44%) | **79,73%** | **35 / 0 / 25** (`p = 5,82×10⁻¹¹`) | 60/60 · 0 |
| `A2_wall_conc` | `+ wall_reclaim + conc=(0.01,0.01)` | 1.087 (+0 vs A1) | 109,65 (+0,21 m²) | 79,70% | (`2W/2L/56T` vs A1, `p = 1,0`) | 60/60 · 0 |
| `A3_no_slp` | `+ sym_dedup + auto geo` (HEAD trừ SLP) | 1.088 (+1 vs A2) | 108,95 (−0,70 m²) | 79,83% | (`3W/2L/55T` vs A2, `p = 1,0`) | 60/60 · 0 |
| **`A4_head`** | **`+ Trans-SLP/HiGHS` (HEAD mặc định)** | **1.089 (+40)** | **108,61 (−14,96 m², −12,11%)** | **79,89%** | **37 / 0 / 23** (`p = 1,46×10⁻¹¹`) | **60/60 · 0** |

### Kiểm chứng tổng quát hóa ngoài phân phối (OOD 83 ca, 9 họ, Kaggle 4 vCPU @ 30 s)

- **`83 / 83` hợp lệ strict, `0` timeout (`wall_max = 28,92 s`), `0` ca dưới `known_min_n`** ([results/p4_summary/ood83_t30.json](results/p4_summary/ood83_t30.json)): `78/78` ca khả thi đạt `n ≥ known_min_n > 0`; `5/5` ca vô nghiệm trả đúng `n = 0`.
- `geometric_solver` thắng **`21 / 83`** ca (vd. `circle_r750_exact3`: `n = 3` trong `0,021 s`; `circle_r10_qty10`: `n = 1.500` trong `0,758 s`; `circle_r1_cap`: `n = 15.000` trong `0,723 s`); `sparrow:c3.1` giải `57 / 83`; `none` trên `5 / 83` vô nghiệm.

### Độ nhạy theo số worker `2 / 4 / 8` (cục bộ Windows, `legacy20`, 20 ca × 3 = 60 lượt @ 100 s)

Đo xen kẽ theo chu kỳ 6 hoán vị `[2, 4, 8]` (`20 = 3×6 + 2`, vị trí đầu `8/6/6`) trên laptop **Intel i5-1135G7 (4 nhân vật lý / 8 luồng logic, 7,7 GB RAM)**, ghim `OPENBLAS/OMP/MKL_NUM_THREADS=1`, báo cáo tại [results/p4_summary/workers_local_report.json](results/p4_summary/workers_local_report.json). Lưu ý 8 luồng logic (Hyper-Threading) **không** tương đương 8 nhân vật lý (`9/60` lượt vượt nhẹ `100 s` mềm, `0/60` vượt `120 s` cứng).

| Worker | `valid_pos / valid_zero / invalid / TO` | Tổng `n` strict | `WA_strict` (m²) | Hiệu suất TB | `wall p50 / max` (s) | RSS đỉnh (MB) | Fallback `C1` |
|---|---|---:|---:|---:|---|---:|---:|
| `w = 2` | `19 / 1 / 0 / 0` | 358 | 48,17 | 73,24% | 99,49 / 101,67 | 453,4 | 1 (`*`) |
| **`w = 4`** *(đúng số nhân vật lý)* | **`20 / 0 / 0 / 0`** | **373** | **40,17** | **77,68%** | 99,36 / 101,28 | 296,8 | 0 |
| `w = 8` *(8 luồng HT)* | `20 / 0 / 0 / 0` | 371 | 40,66 | 77,41% | 99,34 / 99,92 | 250,9 | 0 |

*(`*`) Trung thực về 1 ca `valid_zero` ở `w = 2` (`set_000850.json`):* trên laptop Windows 7,7 GB RAM đang tải thấp bộ nhớ trống, `mp.spawn` bị kẹt khởi tạo (`child_entered=null`, `spawn_start_timeout` sau `26,58 s`), solver chuyển sang `C1` tìm được `n = 11`, rồi bước kiểm định `vcheck` cũng quá hạn (`vcheck_out_timeout`) nên **fail-closed an toàn** về `n = 0` (`rc = 0`, `wall = 100,98 s < 120 s`) thay vì xuất nghiệm chưa xác minh. Chính `set_000850.json` chạy ngay trước đó (`w = 4`) và ngay sau đó (`w = 8`) đều đạt **`n = 13/16`**. Trên môi trường Linux 31 GB RAM (Kaggle), `0 / 600` lượt gặp hiện tượng này. Khuyến nghị dùng `--workers` bằng số **nhân vật lý** (`4` trên máy 4C/8T).

**Lưu ý diễn giải trung thực:**
- Xếp hạng chung của đề thi dựa trên **tổng `WA_strict` nhỏ nhất trước**; thời gian chạy chỉ dùng phá hòa khi tổng `WA` chênh `< 0,01 mm²` (thống kê phụ đối đầu từng ca theo `WA+time` ở `E25`: `133W/19L`, chỉ là chẩn đoán vận hành).
- Trên `holdout4` (`150` ca, `115` cụm thành phần liên thông, cụm lớn nhất `20`), khoảng tin cậy **95% paired component-cluster bootstrap** (10.000 lần) cho tổng vải thừa tiết kiệm `D_i = WA_A0,i − WA_HEAD,i` là **`[+22,58, +46,13] m²`**. Tách phân tầng: `novel` (109 ca, 0 fingerprint trùng trực tiếp 1-hop với 652 tệp cũ, 94 cụm) đạt **`+58 bộ, 56W/0L/53T, −21,41 m² (−9,68%)`**, CI 95% **`[+16,55, +26,88] m²`**; `prior_overlap` (41 ca, 24 cụm) đạt **`+30 bộ, 27W/0L/14T, −10,76 m² (−12,79%)`**. *(`94 + 24 = 118 ≠ 115` do `3` cụm hỗn hợp `c001` 14/6, `c048` 1/1, `c068` 1/1; `8` tệp `novel` này liên kết 2-hop qua tệp `prior_overlap`.)* Toàn bộ **600/600** tệp output của `Exp A + Exp B` đã được **tái kiểm định độc lập cục bộ** ở chế độ `competition_strict` (`0` sai lệch, `16/16` shard khớp SHA-256 commit `f2c0b93`). `138` tệp `finals_reserve` tiếp tục được giữ nguyên vẹn cho Vòng Chung kết.
- `E20` (`WA 276,03M`) và `E25` (`WA 275,51M`) là **hai lần chạy độc lập** của `C2`; không so chéo hai baseline này. `0` lỗi trên `150` ca vẫn tương ứng cận trên 95% một phía `≈ 1,98%` (dưới giả định độc lập).
- Mức giảm `WA_strict` đo phần diện tích **vải thừa** trên tấm cố định 6 m, **không** đồng nhất trực tiếp với phần trăm giảm chi phí mua vải thực tế của nhà máy (trên `holdout4`, `WA −10,54%` tương ứng hiệu suất `77,38% → 79,76%`, tức tiết kiệm `32,17 m²` trên `150` tấm `9 m²`).
- **Tách bạch `Trans-SLP`:** Trong nội bộ lượt chạy, `slp_rescue` cứu lũy kế **`+20` ca (`slp_rescue_ok`) / `0` thua quan sát** qua **812 lượt chạy Kaggle 100 s** *(không phải 812 ca độc lập vì `E23a–d` lặp 5 nhánh trên cùng 60 ca `dev3`; gồm `4` ca cứu trên `18` lượt thử ở `holdout4`: `set_000261`, `set_000315`, `set_000534`, `set_000629`)*. Tuy nhiên, khi so **end-to-end** (`A4_head` vs `A3_no_slp` trên `ablation60`: `+1 bộ, 2W/1L/57T, p = 1,0`, **`0/5` lượt thử SLP cứu trên `ablation60`** nên `+1` là nhiễu ngẫu nhiên; `E25`: `+4 bộ, 9W/5L/138T, p = 0,424`), chênh lệch nhỏ và chưa đủ ý nghĩa thống kê độc lập. Nhật ký đầy đủ: [docs/05_DECISION_LOG.md](docs/05_DECISION_LOG.md) và [docs/08_JURY_QA_PREP.md](docs/08_JURY_QA_PREP.md).

## Cấu trúc

```
solver.py           CLI và điều phối chính (mặc định C3.1 + geo_hybrid; dự phòng C1 raster/FFT + inc + rr)
sparrow_engine.py   engine C3.1: quy đổi knapsack->strip, wall_reclaim, mrr4+sym_dedup, leo thang có khung, HMAC/IPC
geometric_solver.py bộ giải lai hình học thuần túy (tròn đồng nhất, chữ nhật, exact-fit, cô lập subprocess)
slp_rescue.py       nén hậu xử lý Trans-SLP / HiGHS float64 cứu các ca sát biên trong cửa sổ dự phòng
interfaces.py       chuẩn ProblemSpec, SolveConfig, SolveResult, ProgressEvent (điểm cắm cho Chung kết 24h)
compact.py          nén vector chính xác và nhồi thêm bộ (đường B0-fixed)
validator.py        oracle hình học vector độc lập 2 chế độ (competition_strict / research, chẩn đoán p1-p2)
checker.py          tương thích ngược (ủy quyền sang validator.py)
render.py           xuất SVG
run_batch.py        đánh giá hàng loạt, ghi CSV
benchmarks/         harness đo wall/RSS/strict, A/B xen kẽ AB/BA, splits cố định, Kaggle builder
tests/              bộ kiểm thử hồi quy, an toàn raster, deadline cứng và đối kháng biên
web/                web demo offline (server Python chuẩn + HTML/SVG an toàn XSS)
docs/               hồ sơ audit, kiến trúc, nghiên cứu, quyết định thực nghiệm và handoff
```

## Kê khai sử dụng AI & mã nguồn mở

Xem [AI_DISCLOSURE.md](AI_DISCLOSURE.md) và [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
