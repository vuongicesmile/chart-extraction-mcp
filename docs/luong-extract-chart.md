# Luồng đọc Hình 1 trong PDF

Ví dụ dùng câu hỏi **“Chart 1 có những số liệu gì?”** và tệp `openwebui_chunking_blind_test.pdf`. Bản local bật OCR tiếng Việt và tiếng Anh. Vision LLM đang tắt.

## Sơ đồ từ câu hỏi đến câu trả lời

```mermaid
flowchart TD
    A["Đầu vào Open WebUI<br/>Câu hỏi tiếng Việt + PDF đính kèm"]
    B["Model gọi MCP extract_chart<br/>Đối số chart_number = 1"]
    C["Open WebUI chuyển phiên người dùng<br/>và ID cuộc chat, ID tin nhắn"]
    D["FileResolver xác định PDF trong nhánh chat<br/>và tải byte PDF qua API có xác thực"]
    E["PyMuPDF quét trang 1 và 2<br/>Chú thích Hình 1 khớp ở trang 2"]
    F["Vùng biểu đồ trên trang 2<br/>bbox = [65, 339, 530, 535] pt"]
    G{"Đã có kết quả trong cache?"}
    H["Cắt vùng PDF thành ảnh<br/>Ảnh OCR 1395 × 588 px"]
    I["Tìm các khối màu cùng đường đáy<br/>Ảnh nhận diện 320 × 135 px → 4 cột"]
    I2{"Có đúng một nhóm cột?"}
    X["Trả trạng thái unreadable<br/>Hình học cột thiếu hoặc mơ hồ"]
    J["Tesseract vie+eng đọc chữ và tọa độ<br/>15 dòng đạt điều kiện trong lần thử"]
    K["Ghép theo tâm ngang của từng cột<br/>Nhãn gần chân + số gần đỉnh"]
    K2{"Có nhãn gần chân cột?"}
    Y["Bỏ qua cột thiếu nhãn"]
    L{"Có số in gần đỉnh?"}
    M["Lấy số in<br/>evidence = label"]
    N{"Đủ mốc trục Y để ước lượng?"}
    O["Tính theo chiều cao cột<br/>evidence = axis_estimate"]
    P["Giữ nhãn, giá trị null<br/>evidence = unreadable"]
    Q["Lấy đơn vị tỷ đồng từ chú thích<br/>Trả danh sách nhãn, giá trị và nguồn"]
    R["Kết quả đã lưu<br/>Bỏ qua cắt ảnh và OCR"]
    S["MCP trả Extraction<br/>chart + display_values + source + context + cached"]
    T["Open WebUI hiển thị bốn giá trị<br/>và dẫn nguồn trang 2"]

    A --> B --> C --> D --> E --> F --> G
    G -->|Có| R --> S
    G -->|Chưa, biểu đồ dạng ảnh| H
    H --> I --> I2
    I2 -->|Không| X --> S
    I2 -->|Có| J --> K --> K2
    K2 -->|Không| Y --> Q
    K2 -->|Có| L
    L -->|Có| M --> Q
    L -->|Không| N
    N -->|Có| O --> Q
    N -->|Không| P --> Q
    Q --> S --> T
```

Sơ đồ theo nhánh ảnh của Hình 1. Với biểu đồ cột vector, tool lấy tọa độ cột từ hình vẽ và tọa độ chữ từ PDF rồi dùng cùng hàm ghép. Nếu nhiều PDF cùng được đính kèm ở lượt đang xét, tool yêu cầu chỉ rõ tệp.

## Đầu vào của tool

Đây là đối số MCP đủ để chạy ví dụ khi chat đã có tệp PDF. `file_id`, `page_number` và `chart_id` có thể truyền khi đã biết. Nếu có `page_number` hoặc `chart_id`, tool đi theo nhánh chỉ định trang hoặc biểu đồ trong trang thay cho việc tìm theo số Hình.

```json
{
  "chart_number": 1
}
```

ID chat và ID tin nhắn đi trong các header `X-Chart-Chat-Id` và `X-Chart-Message-Id`. Tool dùng phiên của người dùng để kiểm tra quyền đọc PDF. Các header này giúp xác định tệp gốc chứ không chứa nội dung PDF.

## Dữ liệu qua từng bước

| Bước | Đầu vào | Đầu ra ở Hình 1 |
| --- | --- | --- |
| Tìm PDF | ID chat và tin nhắn hoặc `file_id` | Byte của PDF được phép đọc |
| Tìm biểu đồ | PDF, `chart_number=1` | Trang 2, tọa độ vùng, chú thích Hình 1 |
| Nhận diện cột | Ảnh cắt từ PDF | 4 hộp tọa độ cột chung đáy |
| OCR | Ảnh cắt và ngôn ngữ `vie+eng` | Các dòng chữ với hộp tọa độ quy về hệ tọa độ PDF |
| Ghép nhãn và số | Hộp từng cột và các dòng OCR | `2022 → 95`, `2023 → 132`, `2024 → 176`, `2025 → 214` |
| Xác định đơn vị | Nhãn trục, ký hiệu mốc, chú thích và tiêu đề | `tỷ đồng` lấy từ chú thích |
| Trả về MCP | Dữ liệu, ngữ cảnh, tọa độ và trang | JSON `Extraction` để Open WebUI trình bày |

## Giá trị đầu ra

Đây là phần rút gọn của JSON `Extraction` khi chạy với cache trống.

```json
{
  "chart_id": "p2-9217da3f5e840d1b",
  "source": {
    "source_file": "openwebui_chunking_blind_test.pdf",
    "page": 2,
    "bbox": [65.0, 339.0, 530.0, 535.0]
  },
  "context": {
    "caption": "Hình 1. Doanh thu năm 2022–2025 (tỷ đồng)"
  },
  "chart": {
    "chart_type": "bar",
    "method": "ocr",
    "status": "ok",
    "unit": "tỷ đồng",
    "values": [
      {"label": "2022", "value": 95.0, "evidence": "label"},
      {"label": "2023", "value": 132.0, "evidence": "label"},
      {"label": "2024", "value": 176.0, "evidence": "label"},
      {"label": "2025", "value": 214.0, "evidence": "label"}
    ]
  },
  "display_values": [
    "2022: 95 tỷ đồng",
    "2023: 132 tỷ đồng",
    "2024: 176 tỷ đồng",
    "2025: 214 tỷ đồng"
  ],
  "cached": false
}
```

JSON đầy đủ còn có `source.url` để dẫn đúng trang và các trường ngữ cảnh khi đọc được. `evidence=label` xác nhận số đến từ chữ in trên cột. Số lấy từ thang đo có `evidence=axis_estimate` và hiện dấu `≈`. Nếu đã tìm được nhãn nhưng thiếu cả số in lẫn thang đo hợp lệ, `value=null` và dòng hiển thị có dấu `?`.

## Hàm nào gọi hàm nào

Hàm điều phối là `ChartService.extract()`. Hàm thực sự quyết định số của từng cột là `read_bars()`. Bảng đi theo thứ tự các lời gọi khi Hình 1 chưa có cache.

| Chỗ gọi → hàm được gọi | Đầu vào | Logic của hàm được gọi | Đầu ra ở Hình 1 |
| --- | --- | --- | --- |
| Open WebUI → [`extract_chart()`](../app/tools/extract_chart.py) | `chart_number=1` và metadata của lượt chat | FastMCP nhận đối số. Tool lấy ID chat và tin nhắn từ header để chuyển xuống service. | Lời gọi `call(ctx, service.extract, ...)` |
| `extract_chart()` → [`call()`](../app/tools/session.py) → [`ChartService.extract()`](../app/services/chart_service.py) | Hàm `service.extract`, đối số tool và phiên Open WebUI | `call()` lấy header xác thực và truyền thành `authorization`. Service điều phối bước tìm PDF, chọn biểu đồ, kiểm tra cache và trích xuất. | `Extraction` trả ngược lại cho tool |
| `ChartService.extract()` → [`FileResolver.attachment()` và `resolve()`](../app/services/file_resolver.py) | ID chat, ID tin nhắn và phiên, hoặc `file_id` đã biết | `attachment()` tìm PDF từ tin nhắn hiện tại hoặc nhánh chat đã lưu. `resolve()` tải PDF bằng cùng phiên, kiểm tra chữ ký PDF và giới hạn kích thước. Nếu đã biết `file_id`, service gọi thẳng `resolve()`. | `ResolvedPDF` chứa UUID, tên, byte PDF và URL |
| `ChartService.extract()` → [`locate_number()`](../app/services/chart_service.py) | PDF và số Hình `1` | Quét theo trang bằng `detect()`. Ưu tiên biểu đồ có số chú thích khớp. Nếu quét hết phạm vi và thiếu chú thích khớp, dùng thứ tự biểu đồ phát hiện được. | `LocatedChart` gồm vùng biểu đồ trang 2 và các dòng chữ của trang |
| `locate_number()` → [`detect()`](../app/services/chart_detector.py) | Một trang PDF và danh sách `TextLine` | Tìm cột hoặc lát tròn từ hình vẽ PDF và xét các ảnh nhúng. Gắn chú thích gần vùng tìm được dựa trên tọa độ. | Trang 1 có 0 vùng. Trang 2 có 1 vùng mang chú thích Hình 1 |
| `ChartService.extract()` → [`render_chart()`](../app/services/chart_service.py) → [`render()`](../app/services/pdf_parser.py) | Byte PDF, trang 2, vùng `[65, 339, 530, 535]` | Cắt đúng vùng trên trang bằng PyMuPDF khi cần đọc ảnh. | PNG `1395 × 588` px |
| `ChartService.extract()` → [`read_raster()`](../app/services/chart_extractor.py) → [`raster_groups()`](../app/services/chart_detector.py) | PNG và thông tin vùng biểu đồ | Thu nhỏ ảnh để dò khối màu. Ghép các đoạn màu theo chiều dọc, nối qua tối đa 2 hàng pixel ngắt và nhóm các cột chung đường đáy. Bộ đọc cột ảnh cần đúng một nhóm. | 4 hộp cột theo pixel trên ảnh `320 × 135` |
| `read_raster()` → [`ocr_chart_labels()` → `tesseract()`](../app/services/chart_extractor.py) | PNG gốc, vùng biểu đồ, hộp các cột và `vie+eng` | Tesseract trả bảng TSV có chữ, tọa độ và độ tin cậy. Hàm gom các từ đạt điều kiện theo dòng và đổi tọa độ chữ về hệ điểm PDF. Hộp cột cũng được đổi từ pixel sang điểm PDF để so sánh được. | 15 dòng OCR, gồm các nhãn năm và số in trên cột |
| `read_raster()` → [`read_bars()`](../app/services/chart_extractor.py) | Hộp cột và `TextLine` trong cùng hệ tọa độ | Lấy nhãn gần chân cột trước, rồi chọn số gần đỉnh. Tìm đơn vị ở trục, mốc trục, chú thích hoặc tiêu đề theo thứ tự. | `ChartData` gồm `2022 → 95`, `2023 → 132`, `2024 → 176`, `2025 → 214` và đơn vị `tỷ đồng` |
| `ChartService.extract()` → [`Extraction` và `ChartData.display_values()`](../app/schemas/chart.py) | `ChartData`, vùng, chú thích, URL trang và trạng thái cache | Định dạng các dòng hiển thị rồi đóng gói dữ liệu có cấu trúc, nguồn và ngữ cảnh. | `2022: 95 tỷ đồng` cùng dữ liệu JSON để Open WebUI diễn đạt |

`page_number` hoặc `chart_id` đưa service sang `locate()` trên trang chỉ định. Nếu cache khớp sau khi xác thực PDF và xác định vùng, service dùng lại `ChartData` và bỏ qua cắt ảnh, OCR và ghép từng cột.

## Code quyết định giá trị của cột

Trong `read_bars()`, trước đoạn này tool đã chọn nhãn dưới chân cho cột và giới hạn danh sách `printed` theo khoảng cách ngang tới tâm cột và khoảng cách dọc tới đỉnh.

1. **Tìm nhãn ở chân.** Tính tâm ngang `(x0 + x1) / 2` của cột. Lọc chữ nằm gần đường đáy, rồi chọn chữ có tâm ngang gần tâm cột nhất. Nhãn đã gán cho cột khác được bỏ qua. Nếu thiếu nhãn, bỏ qua cột.
2. **Tìm số ở đỉnh.** Lọc dòng OCR đọc được thành số. Đáy hộp chữ phải quanh đỉnh cột trong khoảng `-3 ≤ đỉnh_cột - đáy_chữ ≤ 16` điểm PDF. Tâm ngang của số cũng phải đủ gần tâm cột. Trong các số còn lại, lấy số có đáy hộp gần đỉnh cột nhất.
3. **Xử lý số bị thiếu.** Nếu đã có nhãn nhưng chưa tìm được số in, chỉ ước lượng khi có ít nhất ba mốc trục Y, cùng ký hiệu đơn vị, mốc 0 gần chân cột và các mốc khớp thang tuyến tính. Nếu cột nằm trong thang đo, lấy chiều cao nhân tỷ lệ trục. Nếu thiếu căn cứ, giữ nhãn và trả `null`.

Ở cột đầu của Hình 1, log cho thấy tâm ngang `148.6 pt`, đỉnh `456.6 pt`, một nhãn gần chân là `2022` và một số gần đỉnh là `95`. Tool trả `DataPoint(label="2022", value=95.0, evidence="label")`.

```python
nearest = min(printed, key=lambda line: abs(bar[1] - line.box[3]), default=None)
if nearest:
    value, _ = number(nearest.text)
    point = DataPoint(label=label.text, value=value, evidence="label")
    reason = "dùng số in gần đỉnh cột nhất"
elif scale is not None and bar[1] >= ticks[-1][0] - 3:
    approximate = round((bar[3] - bar[1]) * scale, 2)
    point = DataPoint(label=label.text, value=approximate, evidence="axis_estimate")
    reason = "ước lượng từ chiều cao cột và thang đo trục Y"
else:
    point = DataPoint(label=label.text, evidence="unreadable")
    reason = "bỏ trống vì thiếu số in và không đủ căn cứ để ước lượng"
values.append(point)
```

### Mở các tệp liên quan

- [Tool `extract_chart` và tham số](../app/tools/extract_chart.py)
- [Xác thực phiên và tìm tệp PDF](../app/services/file_resolver.py)
- [Tìm trang, gọi bộ đọc và quản lý cache](../app/services/chart_service.py)
- [Nhận diện hình chữ nhật từ ảnh](../app/services/chart_detector.py)
- [OCR, ghép nhãn và đọc số từng cột](../app/services/chart_extractor.py)
- [Schema JSON và định dạng `display_values`](../app/schemas/chart.py)

## Ghi chú cho các thay đổi cấu hình và công cụ phát triển

| Tệp hoặc nhóm cấu hình | Thay đổi và lý do | Đầu vào | Đầu ra |
| --- | --- | --- | --- |
| [`.vscode/launch.json`](../.vscode/launch.json), profile **Python local** | VS Code chạy đúng môi trường của repo để debug luồng từ Open WebUI. Cờ DEBUG và tắt cache giúp mỗi lượt đi qua đủ bước trích xuất. | `.venv/bin/python`, `.env.local`, module `app.main`, thư mục dự án và PATH tìm OCR | Tiến trình MCP local, mặc định ở cổng 8767, với breakpoint trong source |
| [`.vscode/launch.json`](../.vscode/launch.json), profile **Gọi MCP trực tiếp** | Dùng lời gọi HTTP của fixture để thử breakpoint ở `call()` dù model chưa phát sinh `tools/call`. | Module `pytest` và ca `test_chart_number_and_pdf_from_chat_branch` | Request MCP với PDF giả lập và nhánh chat có tệp |
| [`.env.local.example`](../.env.local.example) và [`.env.example`](../.env.example) | Tách cổng, host, cache và ngôn ngữ OCR của Python local khỏi Compose. Cờ ghi số liệu mặc định tắt để dữ liệu trong PDF nằm ngoài log. | Ví dụ `PORT=8767`, `OCR_LANGUAGE=vie+eng`, `CHART_LOG_VALUES=false` | Địa chỉ MCP, phiên OCR và chính sách log của từng tiến trình |
| [`docker-compose.yml`](../docker-compose.yml) | Chuyển cờ ghi giá trị vào container vì Python chỉ đọc biến đã xuất ra môi trường. | `CHART_LOG_VALUES` trong env của Compose. Mặc định `false` | Log INFO gồm thông tin xử lý. Khi bật cờ, log có thêm caption, nhãn và giá trị |
| [`scripts/local.sh`](../scripts/local.sh) và [`scripts/ocr/tesseract`](../scripts/ocr/tesseract) | Dùng chung lockfile cho build, run và debug. Thêm đường tìm Tesseract từ container khi máy chưa có binary native. | `./scripts/local.sh debug`, env local và PNG đưa vào OCR qua stdin | Server MCP DEBUG. OCR trả chữ hoặc TSV qua stdout |
| [`pyproject.toml`](../pyproject.toml), `uv.lock` và [`.gitignore`](../.gitignore) | ReportLab phục vụ fixture vector. Bộ đóng gói chỉ tìm `app` để thư mục dữ liệu local không bị nhận thành package. Git giữ các mẫu env và bỏ qua sản phẩm build. | Ràng buộc package, lockfile và checkout đã có cache | Môi trường có phiên bản cố định, wheel/sdist trong `dist/` và cache riêng |

Thông tin về ReportLab và phụ thuộc được ghi ở [phần dependency của PR biểu đồ tròn](validation.md#ghi-chú-về-dependency-của-pr). JSON của VS Code và lockfile giữ nguyên định dạng dành cho công cụ.
