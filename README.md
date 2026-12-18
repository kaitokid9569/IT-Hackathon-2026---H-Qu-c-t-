# FabricForge

Bộ giải xếp rập 2D phi quy tắc cho bài toán lập sơ đồ cắt vải của **IT Hackathon 2026 (ĐH Quốc tế)**, kèm validator hình học độc lập và web demo chạy offline.

Đội **Ngũ Long Công Chúa**.

- Xếp tối đa số **bộ rập hoàn chỉnh** lên tấm vải `6000 × 1500 mm`, xoay góc bất kỳ, không lật, khe dao cắt ≥ 1 mm giữa mọi cặp mảnh, chạm mép vải được phép.
- Hỗ trợ đa giác đơn lõm (3–256 đỉnh) và hình tròn (chỉ xuất `center`), đúng định dạng JSON của đề.
- Mọi lời giải được kiểm lại bằng validator vector trước khi ghi ra đĩa; chạy xong trong giới hạn 2 phút mỗi bộ.
- Không truy cập mạng khi giải, không nhận diện bộ test theo tên file hay mã băm.

## Hướng dẫn chạy thử cho Ban Giám khảo (khoảng 5 phút)

Phần này dẫn qua một ca demo từ đầu đến cuối. Không cần đọc phần còn lại của README để làm theo.

### Bước 1. Cài đặt và bật web

Cần Python 3.10 trở lên. Mở PowerShell (Windows) hoặc Terminal (macOS/Linux) rồi chạy lần lượt:

```powershell
git clone https://github.com/kaitokid9569/IT-Hackathon-2026---Web-tinh-toan-det-may.git
cd IT-Hackathon-2026---Web-tinh-toan-det-may\nesting
python -m pip install -r requirements.txt
python web/server.py
```

Trên macOS/Linux, thay `python` bằng `python3` và dùng dấu `/` trong đường dẫn `cd`.

Khi cửa sổ lệnh hiện dòng `FabricForge Web Demo đang chạy tại http://127.0.0.1:8000` là web đã chạy. Giữ nguyên cửa sổ này trong suốt lúc thử. Muốn tắt web thì bấm `Ctrl + C`.

> Nếu `pip install` báo lỗi ở gói `spyrrow`, chạy `python -m pip install -r requirements-base.txt` rồi bật web lại. Web vẫn chạy được, chỉ dùng engine dự phòng nên ra ít bộ hơn.

### Bước 2. Xem trang giới thiệu

Mở trình duyệt, vào **http://localhost:8000/**. Nên dùng màn hình máy tính, không dùng điện thoại.

1. Kéo xuống mục **Sơ đồ thật**. Đây là lời giải thật của đề `set_000045`: 23 bộ, 322 mảnh trên tấm 6 × 1,5 m.
2. Rê chuột lên một mảnh bất kỳ. Cả bộ chứa mảnh đó sáng lên, các bộ khác mờ đi.
3. Bấm **Soi khe hẹp nhất**. Sơ đồ phóng tới chỗ hai mảnh gần nhau nhất và ghi khoảng cách **1,000027 mm**, đúng yêu cầu khe ≥ 1 mm của đề. Bấm **Thu về cả tấm** để quay lại.

### Bước 3. Cho máy tự xếp một đề (ca demo chính)

Bấm nút **Mở bàn tối ưu** ở góc trên bên phải, hoặc vào thẳng **http://localhost:8000/app**.

1. Ở cột bên trái, mục **Nạp đề bài**, mở ô **— Chọn tệp mẫu —** và chọn `set_000000.json`. Đề này có 6 loại mảnh, 12 mảnh mỗi bộ.
2. Ở mục **Ngân sách thời gian**, bấm nút **30s** để demo nhanh. Bản nộp thi dùng 100 giây.
3. Bấm **Chạy tối ưu**.
4. Trong lúc chạy, mục **Nhật ký hoạt động** ở cuối trang cập nhật số bộ tốt nhất đã tìm được (17, 26, 27, 28…). Mỗi lần tăng đều đã được kiểm định lại.
5. Sau khoảng 30 giây, sơ đồ hiện ra. Dãy ô trên cùng cho biết:

| Ô | Giá trị trên máy thử của đội | Ý nghĩa |
|---|---|---|
| Trạng thái strict | **Đạt chuẩn thi**, 0 lỗi | Validator độc lập chấm theo luật của đề, không có vi phạm nào |
| Số bộ hợp lệ | **29** (cận trên 35) | Số bộ rập hoàn chỉnh xếp được trên một tấm vải |
| Sử dụng vải | **80,85%** | Phần trăm diện tích tấm vải được dùng cho mảnh rập |
| Vải thừa | **1,72 m²** | Phần vải bỏ đi, `WA = L × W − n × A` |
| Khe nhỏ nhất | **1,004806 mm** | Khoảng cách gần nhất giữa hai mảnh, phải ≥ 1 mm |
| Thời gian | **29,70 s** | Tính cả thời gian khởi động, nằm trong giới hạn 2 phút |

Máy thử của đội có 16 nhân CPU. Máy ít nhân hơn có thể ra ít bộ hơn trong 30 giây. Điều quan trọng là ô trạng thái phải báo **Đạt chuẩn thi**.

6. Bấm **Tải lời giải JSON** ở cột trái để lấy file lời giải đúng định dạng của đề. File này nộp thẳng cho checker được.

### Bước 4. Xem ước tính vải cho đơn hàng

Ngay sau bước 3, bấm tab **Ước tính PPJ** ở thanh trên cùng. Bảng tính sẵn cho đơn hàng 10.000 bộ, giá vải 65.000 đồng/mét dài. Với 29 bộ mỗi tấm thì cần `⌈10.000 / 29⌉ = 345` tấm vải, tức 2.070 m vải, chi phí khoảng 134,55 triệu đồng. Có thể sửa số bộ đơn hàng và giá vải để xem kết quả đổi theo.

### Bước 5. So sánh hai thuật toán

Ở cột trái, mục **Kịch bản lưu sẵn**, bấm thẻ **Trans-SLP cứu +1 bộ (set_000045)**. Web chuyển sang tab **So sánh A/B** và đặt hai sơ đồ cạnh nhau: bản cũ C2 được 22 bộ, bản hiện tại C3.1 được 23 bộ.

Bấm lại tab **Ước tính PPJ**: với đơn 10.000 bộ, bản mới tiết kiệm **20 tấm vải**, tức 120 m vải và khoảng **7,8 triệu đồng**.

### Bước 6. Xem validator bắt lỗi

Ở mục **Kịch bản lưu sẵn**, bấm thẻ **Kiểm định QA: 3 lỗi cố ý**. Đây là một lời giải bị làm hỏng có chủ đích: kéo hai mảnh sát nhau dưới 1 mm, đẩy một mảnh ra ngoài tấm và xoá một mảnh khỏi một bộ.

Web báo **Không hợp lệ**, liệt kê 4 vi phạm (Vượt biên, Thiếu mảnh, hai lỗi Khe < 1 mm) và chấm **0 bộ** theo luật strict của đề. Bấm vào từng dòng lỗi để sơ đồ phóng tới đúng vị trí đó.

Muốn tự kiểm một file lời giải bất kỳ, mở tab **Kiểm định QA** rồi thả file JSON vào.

### Chạy thử bằng dòng lệnh (không cần web)

Vẫn đứng trong thư mục `nesting`:

```powershell
python solver.py ../data/ITHackathon/train/set_000000.json output.json --time 30
python validator.py ../data/ITHackathon/train/set_000000.json output.json
```

Lệnh thứ hai in ra kết quả chấm. Cần thấy `"valid": true` và `n_strict` là số bộ xếp được.

## Cấu trúc repo

```text
.
├── nesting/                  mã nguồn chính
│   ├── solver.py             điểm vào bộ giải (engine C3.1 dựa trên sparrow, dự phòng C1 thuần Python)
│   ├── tilt_packer.py        bộ xếp riêng cho mảnh chỉ vừa tấm khi xoay xiên
│   ├── validator.py          kiểm định độc lập theo quy ước của đề (ε = 1e-6 mm, chế độ strict)
│   ├── render.py             xuất SVG sơ đồ cắt
│   ├── web/                  web demo offline (server Python stdlib + HTML/CSS/JS)
│   ├── tests/                kiểm thử hồi quy, đối kháng và bám nguyên văn ví dụ của đề
│   ├── benchmarks/           đo đạc, A/B, bộ thử ngoài phân phối (OOD)
│   ├── docs/                 kiến trúc, nhật ký quyết định, chuẩn bị hỏi đáp giám khảo
│   ├── AI_DISCLOSURE.md      kê khai sử dụng công cụ AI (Điều 10 Thể lệ)
│   └── THIRD_PARTY_NOTICES.md  giấy phép mã nguồn mở
└── data/ITHackathon/train/   1000 file đề mẫu của Ban Tổ chức (set_000000.json … set_000999.json)
```

## Yêu cầu

- Python **3.10 trở lên** (đã chạy trên 3.11, 3.12 Windows và 3.13 Linux).
- Không cần Docker, không cần cơ sở dữ liệu, không cần khóa API.

## Cài đặt và chạy thử

Windows PowerShell:

```powershell
git clone https://github.com/kaitokid9569/IT-Hackathon-2026---Web-tinh-toan-det-may.git
cd IT-Hackathon-2026---Web-tinh-toan-det-may\nesting
python -m pip install -r requirements.txt
python scripts/smoke_check.py --require-sparrow
python web/server.py
```

macOS / Linux:

```bash
git clone https://github.com/kaitokid9569/IT-Hackathon-2026---Web-tinh-toan-det-may.git
cd IT-Hackathon-2026---Web-tinh-toan-det-may/nesting
python3 -m pip install -r requirements.txt
python3 scripts/smoke_check.py --require-sparrow
python3 web/server.py
```

Nếu máy chấm không cài được wheel Rust `spyrrow`, dùng `requirements-base.txt` và kiểm tra bằng `python scripts/smoke_check.py --force-c1`. Bộ giải tự phát hiện và chuyển sang đường dự phòng thuần Python.

### Web demo

Sau khi chạy `python web/server.py`:

| Đường dẫn | Nội dung |
|---|---|
| http://localhost:8000/ | Trang giới thiệu, sơ đồ cắt thật 322 mảnh, số liệu thực nghiệm |
| http://localhost:8000/app | Bàn tối ưu: nạp đề JSON, chạy solver, xem sơ đồ, kiểm định, tải lời giải |

Bàn tối ưu có bốn tab:

1. **Tối ưu**: chọn một trong 1000 đề mẫu hoặc tải file đề của bạn, đặt ngân sách thời gian, bấm "Chạy tối ưu". Xong thì tải `solution.json` hoặc SVG.
2. **So sánh A/B**: đặt hai engine cạnh nhau trên cùng một đề.
3. **Kiểm định QA**: thả một file lời giải bất kỳ vào để xem danh sách vi phạm và cặp điểm gần nhất.
4. **Ước tính PPJ**: từ số bộ đã kiểm định, tính số tấm vải và chi phí sơ bộ cho một đơn hàng.

Đổi cổng: đặt biến môi trường `PORT`, ví dụ `$env:PORT=18080; python web/server.py` (PowerShell) hoặc `PORT=18080 python3 web/server.py`.

### Dòng lệnh

```bash
# giải một đề (mặc định ngân sách 100 s, chừa biên an toàn so với giới hạn 120 s)
python solver.py ../data/ITHackathon/train/set_000000.json output.json --time 100 -v

# kiểm định lời giải theo quy ước của đề
python validator.py ../data/ITHackathon/train/set_000000.json output.json

# vẽ SVG
python render.py ../data/ITHackathon/train/set_000000.json output.json so-do.svg
```

`validator.py` in ra JSON gồm `valid`, `n_strict`, `WA_strict` (mm²), `utilization_strict` và danh sách lỗi. Hai cách đếm được báo song song:

- `n_raw`: trừ đi các bộ có vi phạm, đúng câu "số bộ cuối cùng được ghi nhận là số bộ sau khi đã trừ các bộ bị vi phạm".
- `n_strict`: chỉ một vi phạm là cả lời giải tính `n = 0`, theo cách chấm bảo thủ của mục "Công bố và chấm điểm". Bộ giải luôn nhắm `n_strict`.

### Kiểm thử

```bash
python -m pip install pytest
python -m pytest -q                             # toàn bộ (vài phút, có test chạy solver thật)
python -m pytest -q tests/test_spec_examples.py # bám nguyên văn ví dụ và quy ước của đề
```

## Đối chiếu với đề thi

| Yêu cầu của đề | Cách đáp ứng | Kiểm ở đâu |
|---|---|---|
| Xoay góc bất kỳ trong [0°, 360°), không lật, không đổi kích thước | Solver chỉ dùng phép xoay + dời; validator khớp cứng bằng trung bình đỉnh và phép quay số phức, từ chối ảnh gương | `tests/test_validator.py`, `tests/test_spec_examples.py` |
| Mảnh chỉ vừa khi xoay xiên vẫn phải được xếp | `tilt_packer.py` chọn góc sát biên chính xác và xếp bottom-left; trả rỗng ngay khi chứng minh được không vừa | `tests/test_tilt_packer.py` |
| Khe dao ≥ 1 mm giữa mọi cặp mảnh, chạm mép được | Khoảng cách Euclid chính xác trên bản khớp, dung sai ε = 1e-6 mm | `test_spec_gap_exactly_one_mm_and_epsilon` |
| Hình tròn chỉ nộp `center` | Đầu ra solver không kèm `vertices` cho hình tròn | `test_solver_output_format_on_spec_example` |
| Chỉ tính bộ hoàn chỉnh, `set_id` là số nguyên | Validator đếm theo `set_id`, đủ loại và đúng `quantity` | `test_incomplete_set_and_raw_vs_strict` |
| Danh sách rỗng hợp lệ, `WA = L × W` | Khi không xếp được bộ nào, solver ghi `{"placements": []}` | `test_spec_empty_placements_is_valid_zero` |
| In tọa độ ≥ 9 chữ số thập phân, cấm NaN/Inf | Ghi nguyên tử 9 chữ số thập phân, kiểm lại file sau khi ghi | `tests/test_solver_p0.py` |
| ≤ 2 phút mỗi bộ | Ngân sách end-to-end mặc định 100 s, hạn cứng và kill tiến trình con | `tests/test_c21_lifecycle.py` |
| Không truy cập mạng, không nhận diện bộ test | Solver không import thư viện mạng, không đọc tên file hay mã băm để chọn bố cục | đọc mã `solver.py`, `sparrow_engine.py` |

## Mảnh chỉ vừa tấm khi xoay xiên

Đề cho xoay góc bất kỳ, nên một mảnh dài hơn 6 m vẫn có thể vừa tấm nếu đặt chéo. Ví dụ thanh `6100 × 5 mm` không vừa ở góc 0° hay 90°, nhưng vừa khi nghiêng khoảng 10,4°. Lõi `sparrow` thu ngắn dải nên luôn kéo mảnh về nằm ngang, còn `C1` chỉ dùng góc rời rạc, nên cả hai trả `n = 0`.

`solver.py` phát hiện ca này trước khi chạy lõi chính (mất dưới 1 ms) và chuyển sang [nesting/tilt_packer.py](nesting/tilt_packer.py):

1. **Chứng minh không xếp được**: quét góc 0,01° với cận sai số Lipschitz trên hộp bao xoay. Nếu có mảnh không vừa ở mọi góc thì trả ngay `{"placements": []}` (tối ưu, `WA = L × W`) trong khoảng 1 giây, thay vì chạy hết ngân sách.
2. **Chọn góc**: quét 0–360° bước 0,25°, chia đôi tại biên vừa/không vừa để lấy góc sát nhất, giữ vài góc tiêu biểu và bản xoay 180° của chúng.
3. **Xếp bottom-left chính xác**: đẩy mảnh ra khỏi các mảnh đã đặt tới khi đủ khe, rồi trượt xuống, sang trái hết mức. Khe đo bằng khoảng cách Euclid của Shapely, chừa thêm 0,0001 mm; hình tròn dùng tâm và bán kính thật.
4. **Hai chế độ**: xếp từng bộ một, và gom theo loại với số bộ mục tiêu tăng dần (để mảnh lớn cùng góc xếp chồng song song trước). Chỉ nhận lời giải đã qua `validator.check()`.

| Ca thử | Trước | Sau |
|---|---|---|
| Thanh 6100 × 5 mm | 0 bộ | 64 bộ, 6 s (đúng mức tối đa khi xếp song song ở góc đó) |
| 2 thanh 6020 × 8 + 1 thanh 6150 × 12 mỗi bộ | 0 bộ | 4 bộ |
| Thanh 6050 × 30 + chữ nhật, hình tròn, chữ L | 0 bộ | 22 bộ |
| Thanh 6100 × 200 (không vừa ở góc nào) | 0 bộ sau 75 s | 0 bộ sau 1 s |

Không file nào trong 1000 file mẫu đi qua nhánh này, nên kết quả trên dữ liệu thi giữ nguyên. Tắt nhánh bằng `--override '{"tilt_fallback": false}'`. Kiểm thử: `python -m pytest -q tests/test_tilt_packer.py`.

## Giới hạn đã biết

- **Mảnh chỉ vừa khi xoay xiên** được xử lý bằng bộ xếp riêng `tilt_packer.py` (xem mục dưới). Bộ này xếp tham lam theo vị trí, không tối ưu toàn cục như lõi `sparrow`, nên số bộ ở các ca này là nghiệm tốt chứ chưa chứng minh tối ưu.
- **Sơ đồ trong lúc chạy**: bàn tối ưu cập nhật số bộ tốt nhất theo thời gian thực, còn sơ đồ chỉ hiện khi một lượt giải hoàn tất và qua kiểm định.
- **Thời gian chạy phụ thuộc máy**: số liệu trong `nesting/README.md` đo trên Kaggle CPU 4 vCPU. Trên laptop yếu hoặc khi máy đang bận, nên đặt `--workers` bằng số nhân vật lý. Một test đo vòng đời tiến trình (`test_cli_c21_telemetry_and_graceful_finish_pad`) có thể báo sai khi máy đang chạy tác vụ nặng khác.
- **Video nền ở trang giới thiệu** cần mạng (nhúng từ YouTube). Khi offline, phần đầu trang chỉ hiện nền màu, mọi chức năng khác vẫn chạy.

## Nguồn và giấy phép

- Lõi xếp dải: [sparrow](https://github.com/JeroenGar/sparrow) (MIT) qua [spyrrow](https://github.com/PaulDL-RS/spyrrow) (MIT), lõi va chạm jagua-rs (MPL-2.0). Danh sách đầy đủ trong [nesting/THIRD_PARTY_NOTICES.md](nesting/THIRD_PARTY_NOTICES.md).
- Dữ liệu đề mẫu: [miqua2308/ITHackathon](https://github.com/miqua2308/ITHackathon) do Ban Tổ chức cung cấp.
- Video nền trang giới thiệu: [Tổng Công ty CP Phong Phú, kênh YouTube chính thức](https://www.youtube.com/watch?v=duydav1cDEI), phát qua trình nhúng của YouTube. FabricForge không liên kết chính thức với Phong Phú.
- Kê khai công cụ AI: [nesting/AI_DISCLOSURE.md](nesting/AI_DISCLOSURE.md).
- Giấy phép của mã nguồn đội viết: chủ repo quyết định trước khi công bố.

## Nộp bài

```bash
git status --short          # xem file thay đổi
git add -A
git diff --cached --stat    # kiểm tra lại file sắp commit
git commit -m "Mô tả thay đổi"
git push origin <tên-nhánh>
git tag nop-bai-vong-loai && git push origin nop-bai-vong-loai   # thể lệ chấm theo tag tại thời điểm hết giờ
```
