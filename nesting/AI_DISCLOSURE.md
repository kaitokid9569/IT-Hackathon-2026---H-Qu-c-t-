# Kê khai sử dụng công cụ AI và mã nguồn mở (Điều 9 & Điều 10 Thể lệ)

> Đội cần điền lại theo mẫu chính thức mà Ban Tổ chức công bố trên fanpage trước khi nộp, đồng thời ký xác nhận phần rà soát của từng thành viên ở mục 4.

## 1. Công cụ AI hỗ trợ phát triển

| Công cụ | Phạm vi | Mục đích |
|---|---|---|
| Claude Code (Anthropic, model Claude Opus 5.5) | Sinh mã nguồn solver ban đầu (`B0`), checker, nén vector, web demo; bản nháp README và thuyết minh | Hỗ trợ lập trình và soạn tài liệu |
| Claude Code (Anthropic, model Claude Opus 5.5), phiên 14–15/12/2026 | Audit mã; viết `validator.py`, `tests/`, `benchmarks/`; sửa raster hình tròn, deadline/incumbent, `run_inc`, `ruin_recreate`, tích hợp bước đầu `sparrow_engine.py`; tài liệu `docs/00`–`07` | Kiểm tra tính đúng, đo lường, nghiên cứu & tích hợp |
| Antigravity (Google DeepMind, Gemini), phiên 16/12/2026 | Phân tích A/B E15/E17/E18/E19/E20; gia cố `sparrow_engine.py` (leo thang có khung chống overshoot/mật độ thấp, căn tâm `float64`, thu hồi đệm mép vải `wall_reclaim`, kiểm biên tròn/góc chéo); viết `tests/test_sparrow_hardening.py`; vá XSS/offline web demo; cập nhật tài liệu | Audit đối kháng, tối ưu hình học, xác nhận thực nghiệm trên `holdout2` |
| Antigravity (Google DeepMind, Gemini) + OpenAI Codex CLI (`gpt-6.3-astra`), phiên 16–17/12/2026 | Phản biện lộ trình & đánh giá vai Ban Giám khảo; cứng hóa vòng đời `C2.1` (đồng hồ monotonic, IPC không chặn, `_BoundedValidator`, checkpoint HMAC-SHA256); khử đối xứng quay chính xác `Fraction` + KMP $O(k)$ (`sym_dedup`); nén hậu xử lý `Trans-SLP/HiGHS` (`slp_rescue.py`); chuỗi thí nghiệm Kaggle `E22–E25` chốt `C3.1`; **Trụ cột 1–4**: `THIRD_PARTY_NOTICES.md`, `scripts/smoke_check.py`, `validator.py` 2 chế độ + chẩn đoán `p1–p2`, `geometric_solver.py`, `interfaces.py`, `gen_ood_suite.py` (83 ca), `web/` offline (4 màn hình + 3 demo SHA-256), `make_splits4.py` / `p4_harness.py` / `analyze_p4.py`, `Exp A` (`ablation60`, 5 arm) & `Exp B` (`holdout4`, 150 ca) & `OOD83`; 16 vòng audit đối kháng không ngữ cảnh tổng cộng (6 vòng `C3.1/SLP`, 2 vòng Trụ cột 1, 4 vòng Trụ cột 2, 4 vòng Trụ cột 3) | Phản biện độc lập, cứng hóa an toàn hệ thống/bảo mật, tối ưu hậu xử lý LP, xây sản phẩm Web offline và kiểm chứng thực nghiệm |
| Claude Code (Anthropic, model Claude Opus 5.5), phiên 18/12/2026 | Đổi tên hiển thị thành FabricForge; viết trang giới thiệu `web/static/landing.*` (nhúng video YouTube của Phong Phú, hiệu ứng cuộn); sửa lỗi server sập khi in tiếng Việt trên console Windows; viết `tests/test_spec_examples.py` đối chiếu ví dụ của đề; `README.md` ở gốc repo; rà soát đối chiếu đề thi; viết `tilt_packer.py` (xếp mảnh chỉ vừa khi xoay xiên, chứng minh không xếp được) cùng nhánh nối trong `solver.py` và `tests/test_tilt_packer.py` | Hoàn thiện sản phẩm demo và hồ sơ nộp bài |
| ChatGPT (OpenAI; phiên bản cụ thể do đội điền: `[ĐỘI ĐIỀN]`) | Đọc snapshot và soạn master prompt chỉ đạo | Lập kế hoạch |

## 2. Minh bạch AI & Tuân thủ Luật Trí tuệ nhân tạo số 134/2025/QH15 (Điều 10)

- **Phạm vi AI:** Các công cụ AI ở mục 1 chỉ được sử dụng trong quá trình **thiết kế, lập trình, kiểm toán mã và soạn tài liệu**.
- **Tại thời điểm chạy (runtime):** Bộ giải `Tấc` hoạt động hoàn toàn bằng **tối ưu hóa tổ hợp, hình học tính toán và quy hoạch tuyến tính (`HiGHS`)**, chạy **100% ngoại tuyến (offline)**, **không** gọi mô hình AI/LLM, **không** gửi dữ liệu ra mạng và **không** sinh nội dung AI tạo sinh.
- **Kiểm chứng độc lập:** Mọi lời giải đầu ra đều được xác minh bằng validator hình học vector độc lập (`validator.py`, mô phỏng đúng quy tắc chấm strict trong đề — lưu ý đây là validator của đội, không phải checker chính thức của BTC).
- **Bảo vệ dữ liệu & bí mật (Điều 10 khoản 4):** Trong quá trình phát triển có hỗ trợ AI, đội chỉ sử dụng bộ dữ liệu huấn luyện công khai do BTC cung cấp và các bài toán tổng hợp tự tạo; tuyệt đối **không** gửi dữ liệu cá nhân của bên thứ ba, dữ liệu bí mật của nhà tài trợ hay thông tin mật vào công cụ AI bên ngoài. *(Lưu ý cho đội: tự xác nhận lại tên model chính xác ở mục 1 khi điền mẫu chính thức của BTC.)*

## 3. Thư viện & mã nguồn mở bên thứ ba (Điều 9)

Chi tiết đầy đủ phiên bản kiểm chứng, SBOM CycloneDX, nguồn upstream và lưu ý tuân thủ `MPL-2.0` / `LGPL-2.1` được kiểm kê tại [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). *(Bảng dưới ghi phiên bản Windows cục bộ; các benchmark Kaggle Linux chạy trên Python `3.13`, `NumPy 2.1.3`, `SciPy 1.16.3`, `Shapely 2.2.0` / `GEOS 3.14.1`.)*

| Thư viện / Thành phần | Phiên bản kiểm chứng | Giấy phép | Sửa đổi | Vai trò & cách dùng |
|---|---|---|---|---|
| **NumPy** | `2.4.6` (`>= 1.26`) | **BSD-3-Clause** | Nguyên trạng | Tính toán mảng, đường dự phòng `C1` và validator |
| **SciPy** | `1.17.1` (`>= 1.11`) | **BSD-3-Clause** | Nguyên trạng | Tương quan FFT & phép giãn nhị phân cho `C1`; giao diện gọi LP `scipy.optimize.linprog` |
| **HiGHS** *(đóng gói trong SciPy)* | `1.12.0` *(kèm SciPy 1.17.1)* | **MIT** | Nguyên trạng | Bộ giải quy hoạch tuyến tính thưa (`method="highs"`) cho tầng nén hậu xử lý `Trans-SLP` (`slp_rescue.py`) |
| **Shapely** | `2.2.0` (`>= 2.0`) | **BSD-3-Clause** | Nguyên trạng | Wrapper Python cho hình học vector 2D trong `validator.py`, `compact.py`, `sparrow_engine.py`, `slp_rescue.py` |
| **GEOS** *(liên kết động trong wheel Shapely)* | `3.14.1` | **LGPL-2.1-or-later** | Nguyên trạng | Động cơ hình học C/C++ (STRtree, khoảng cách Euclid chính xác, đa giác) chạy phía dưới Shapely |
| **spyrrow** *(wrapper PyO3 cho `sparrow`)* | `0.10.0` *(tùy chọn)* | **MIT** | Nguyên trạng | Giao diện Python gọi `sparrow` trong `sparrow_engine.py` (nếu thiếu, solver tự fallback `< 1 ms` sang `C1`) |
| **sparrow** *(đóng gói trong `spyrrow 0.10.0`)* | `0.3.0` (`rev b8ef0331`) | **MIT** | Nguyên trạng | Thuật toán tối ưu strip packing 2D (Gardeyn, Vanden Berghe, Wauters 2025, arXiv:2509.13329) |
| **jagua-rs** *(đóng gói trong `spyrrow 0.10.0`)* | `2.0.0` | **MPL-2.0** | Nguyên trạng | Động cơ phát hiện va chạm 2D bất quy tắc (arXiv:2508.08341), dùng nguyên dạng không sửa tệp MPL |

## 4. Bảng phân công rà soát & chịu trách nhiệm của từng thành viên (Điều 10 khoản 2)

> **Hướng dẫn cho đội trước khi nộp (20/12):** Mỗi thành viên cần trực tiếp đọc mã, chạy test thuộc phân hệ mình phụ trách, điền tên thật và đánh dấu `[x]` sau khi đã sẵn sàng giải thích trực tiếp trước Ban Giám khảo. Không ghi "đã đọc toàn bộ" khi chưa tự kiểm tra.

| Phân hệ / Module | File chính | Phạm vi AI hỗ trợ | Thành viên phụ trách *(đội điền)* | Bằng chứng kiểm chứng & tự chủ | Trạng thái |
|---|---|---|---|---|---|
| Điều phối, vòng đời & CLI | `solver.py`, `scripts/smoke_check.py` | Thiết kế deadline, IPC, HMAC, audit | `[ĐỘI ĐIỀN: vd. Trần Khôi Nguyên]` | Chạy `test_c21_lifecycle.py`, giải thích sơ đồ deadline & fallback C1 | `[ ]` Chờ ký |
| Engine strip & hình học | `sparrow_engine.py`, `geometric_solver.py`, `compact.py` | `wall_reclaim`, `mrr4`, `sym_dedup` KMP, giải tích tròn/chữ nhật/exact-fit, audit | `[ĐỘI ĐIỀN]` | Giải thích `H_eff`, phản ví dụ biên/đối xứng, `test_sparrow_hardening.py`, `test_pillar2_ood.py` | `[ ]` Chờ ký |
| Nén hậu xử lý LP | `slp_rescue.py` | Dựng bài toán Trans-SLP/HiGHS, STRtree lô, audit | `[ĐỘI ĐIỀN]` | Giải thích ràng buộc tiếp xúc LP, backtrack chọn lọc, `test_slp_rescue.py` | `[ ]` Chờ ký |
| Validator & kiểm định | `validator.py`, `tests/test_validator.py` | Broad/narrow-phase, khớp rigid số phức | `[ĐỘI ĐIỀN]` | Chạy test đối kháng hình tròn/lõm/biên, đối chiếu quy tắc đề | `[ ]` Chờ ký |
| Web Demo & trực quan | `web/server.py`, `web/static/*` | API local, giao diện SVG & QA | `[ĐỘI ĐIỀN]` | Tự chạy demo offline, giải thích luồng job & kiểm định strict | `[ ]` Chờ ký |
| Thực nghiệm & hồ sơ | `benchmarks/`, `docs/*` | Chạy A/B Kaggle, tổng hợp log | `[ĐỘI ĐIỀN]` | Đối chiếu `records.jsonl`, phân biệt kết quả dương/âm & p-value | `[ ]` Chờ ký |

## 5. Phần đóng góp tự xây dựng của đội
- Quy đổi bài toán knapsack tối đa bộ hoàn chỉnh trên tấm vải cố định sang chuỗi bài toán quyết định strip packing có **leo thang khung chống overshoot & tự lùi mật độ thấp** (`sparrow_engine.py`).
- Kỹ thuật **thu hồi đệm mép vải (`wall_reclaim`)**: phát hiện và bù khoản đệm `2 × sep` của `jagua-rs` ở 4 biên (`H_eff = W + 2·sep − 0,004`, kiểm độ rộng thật `real_span`, tịnh tiến cứng bảo toàn khoảng cách về gốc).
- Chính sách chọn góc **`mrr4` + khử đối xứng quay chính xác (`sym_dedup`, `fractions.Fraction` + KMP $O(k)$) + tự mở góc tự do cho mảnh chỉ lọt góc chéo**, căn tâm `float64` chống mất chính xác `f32`, xử lý hình tròn ngoại tiếp và cơ chế fallback tức thì sang đường thuần Python `C1`.
- Tầng nén hậu xử lý **Trans-SLP `float64` (`slp_rescue.py`)** chạy trong cửa sổ dự phòng cuối giờ (HiGHS sparse LP + `STRtree` thuần hộp bao theo lô + backtrack chọn lọc + xác minh lại strict).
- Kiến trúc an toàn vòng đời **`C2.1`/`C3.1`**: đồng hồ `monotonic` thống nhất, IPC không chặn, `_BoundedValidator` cô lập khởi động song song, rào cản `_is_fast_prep_safe`, và khôi phục checkpoint đĩa xác thực **HMAC-SHA256**.
- Bộ giải dự phòng thuần Python **`C1`** (raster bảo thủ đã sửa hình tròn + FFT BLF + nén chính xác từng mảnh khi đặt + ruin & recreate đuôi, đa tiến trình anytime có hard deadline).
- **Validator độc lập 2 chế độ (`validator.py`)**, **bộ giải lai hình học thuần túy (`geometric_solver.py`)**, **bộ giao diện mở rộng (`interfaces.py`)**, bộ kiểm thử **`184 passed, 1 skipped`** (`test_legacy_solutions_still_valid` do không đóng gói 20 tệp B0 cũ), **`16 slow deselected`** (`-m "not slow" --ignore=tests/test_pillar3_web.py` trên Linux Kaggle) + **`11/11 passed`** (`test_pillar3_web.py` cục bộ), **bộ OOD 83 ca** (`benchmarks/gen_ood_suite.py`), **benchmark harness strict** (`benchmarks/p4_harness.py`, `analyze_p4.py`), **smoke test đóng gói** (`scripts/smoke_check.py`) và **web demo offline 4 màn hình** (`web/`).
