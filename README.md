# Chart Extraction MCP

MCP server độc lập cho Open WebUI. Server tìm và đọc biểu đồ cột hoặc biểu đồ tròn trong PDF khi được gọi, rồi trả số liệu, ngữ cảnh và nguồn theo trang. Open WebUI có thể dùng cùng bộ đọc để lập chỉ mục biểu đồ khi upload PDF.

## Đọc biểu đồ ngay khi upload PDF

Nhánh này tích hợp enrichment vào backend Open WebUI v0.13.4. Khi bật, loader giữ văn bản gốc và adapter chèn dữ liệu chart và đọc bảng PDF vào đúng trang trước khi chia chunk. Open WebUI dùng embedding hiện có để index, áp quyền của file cho cả bảng và manifest. Truy vấn RAG có thể lấy số liệu trực tiếp từ index. Để tóm tắt tất cả hình của một file, đọc `GET /api/v1/files/{id}/charts`.

Cờ `CHART_ENRICHMENT_ENABLED` mặc định tắt. Stack thử trong `integration/compose.yml` bật sẵn adapter cho bản Open WebUI đầy đủ. [Cấu hình, sơ đồ kiến trúc, hợp đồng HTTP, ví dụ chunk và giới hạn](docs/chart-aware-ingestion.md)

## Chạy với Docker

Yêu cầu Docker Compose và một container Open WebUI đang chạy. Cấu hình mẫu dùng container tên `open-webui` và giao diện tại `http://127.0.0.1:3001`.

```bash
cp .env.example .env
docker network inspect chart-mcp-local >/dev/null 2>&1 || docker network create chart-mcp-local
docker network connect chart-mcp-local open-webui
docker compose up -d --build
curl -fsS http://127.0.0.1:8765/health
```

Bỏ qua lệnh `docker network connect` nếu Open WebUI đã tham gia mạng. Nếu tên container, cổng hoặc mạng khác, sửa các biến tương ứng trong `.env`. Khi tạo lại container Open WebUI, hãy nối lại mạng hoặc khai báo mạng trong Compose của nó. Docker image có Tesseract với dữ liệu tiếng Anh và tiếng Việt. Đặt `OCR_LANGUAGE=vie+eng` nếu cần cả hai.

## Kết nối Open WebUI

Trong **Admin Settings → Integrations → External Tool Servers**, thêm một kết nối với **MCP (Streamable HTTP)**, URL `http://chart-mcp:8765/mcp` và auth **Session**. Lưu rồi bật **Chart Extraction** trong chat có model hỗ trợ Native function calling. Giới hạn quyền dùng kết nối qua Access Control nếu có nhiều người dùng. [Tài liệu MCP của Open WebUI](https://docs.openwebui.com/features/extensibility/mcp/)

Để `extract_chart` tự chọn PDF trong chat đã lưu, thêm hai custom header vào kết nối MCP:

```json
{
  "X-Chart-Chat-Id": "{{CHAT_ID}}",
  "X-Chart-Message-Id": "{{MESSAGE_ID}}"
}
```

Đính kèm một PDF, bật **Chart Extraction** và hỏi:

> Chart 1 có những số liệu gì?

Để bật sẵn cho chat mới, chỉnh model trong **Admin Panel → Settings → Models → Available** nếu đó là model gốc từ nhà cung cấp, hoặc **Workspace → Models** nếu đó là preset. Chọn **Chart Extraction** ở dòng **Tools**, đặt **Advanced Params → Function Calling → Native** và lưu. Model sẽ tự chọn lúc cần gọi tool. Open WebUI **Tool Search** tìm trong các tool đã được cấp cho chat. [Tài liệu cấu hình tool mặc định](https://docs.openwebui.com/features/extensibility/plugin/tools/)

Tool tìm PDF ở tin nhắn hiện tại hoặc trong nhánh chat đang hỏi. Với nhiều PDF trong cùng tin nhắn, gửi riêng tài liệu cần đọc hoặc truyền UUID bằng `file_id`. Chat tạm thời và kết nối thiếu custom header cũng cần `file_id`. Các tool discovery và xác minh nguồn vẫn dùng UUID.

## Chạy Python trực tiếp trên máy

Cần `uv` và Open WebUI đang chạy tại `http://127.0.0.1:3001`. Chạy các lệnh từ thư mục dự án.

```sh
./scripts/local.sh build   # Cài theo uv.lock và build wheel, sdist trong dist/
./scripts/local.sh run     # Chạy Python trên cổng 8767, dùng cache local
./scripts/local.sh debug   # Chạy Python với DEBUG và bỏ qua cache
```

`run` và `debug` nạp `.env.local`. Lần đầu script tạo file này từ `.env.local.example`. MCP lắng nghe trên `127.0.0.1:8767`, có endpoint kiểm tra `http://127.0.0.1:8767/health` và dùng cache riêng ở `data/local/charts.sqlite3`.

Với Open WebUI trong Docker Desktop trên macOS, kết nối MCP dùng `http://host.docker.internal:8767/mcp`, auth **Session** và hai custom header như cấu hình ở trên. Nếu Open WebUI chạy trực tiếp trên máy, dùng `http://127.0.0.1:8767/mcp`.

OCR cần Tesseract có dữ liệu ngôn ngữ `vie` và `eng`. Script ưu tiên bản Tesseract có trong `PATH` trên máy. Khi thiếu, nó dùng Tesseract của service Docker `chart-mcp` đang chạy. Có thể xác minh với `tesseract --list-langs` hoặc `./scripts/ocr/tesseract --list-langs`.

### Debug bằng log hoặc breakpoint

- `./scripts/local.sh debug` bật log tiếng Việt, ghi chi tiết số dòng PDF, nhóm cột, độ tin cậy OCR và khoảng cách khi ghép nhãn với số. Đặt `CHART_LOG_VALUES=true` trong `.env.local` để thấy cả nhãn và giá trị.
- Trong VS Code, chọn cấu hình **Chart Extraction · Python local** ở **Run and Debug**. Dừng tiến trình đang nghe ở cổng 8767 trước khi nhấn **F5**. Đặt breakpoint ở `ChartService.extract()`, `read_raster()` và `read_bars()` để theo dõi dữ liệu qua từng bước. [Sơ đồ và chú thích lời gọi](docs/luong-extract-chart.md)
- Để kiểm tra breakpoint ở `app/tools/session.py` với một lời gọi chắc chắn đến `extract_chart`, chọn **Chart Extraction · Gọi MCP trực tiếp** rồi nhấn **F5**. Profile này chạy test HTTP `tools/call` trên PDF mẫu với Open WebUI giả lập. Nó không dùng cổng 8767 hoặc gọi model.

## Tools

| Tool | Input | Output |
| --- | --- | --- |
| `list_document_charts` | `file_id`, `start_page` tùy chọn | Biểu đồ và ứng viên theo trang, caption, bbox, `next_page` |
| `extract_chart` | Tùy chọn `question`, `file_id` và một trong `chart_number`, `page_number`, `chart_id` | Tiêu đề, trục, đơn vị, dữ liệu, ngữ cảnh, nguồn và trạng thái cache |
| `get_chart_source` | `file_id`, `chart_id` | URL PDF gốc, trang, bbox và ngữ cảnh |

Trang bắt đầu từ 1. Bbox là tọa độ PDF theo điểm, thứ tự `[x0, y0, x1, y1]`, với gốc ở góc trên bên trái của trang đã chuẩn hóa xoay. URL dùng phiên Open WebUI của người xem.

```json
{
  "chart_number": 1,
  "question": "Chart 1 có những số liệu gì?"
}
```

Khi dùng số biểu đồ, tool ưu tiên số in trong chú thích. Tool có thể dùng thứ tự phát hiện trên các trang khi ứng viên theo thứ tự không mang số chú thích khác. Giới hạn tìm tự động mặc định là 10 trang đầu. Với trang xa hơn, truyền `page_number` hoặc dùng `list_document_charts` từ trang cần tìm để lấy `chart_id`. Tool trả toàn bộ dữ liệu đọc được và các dòng `display_values` đã ghép nhãn, chuỗi, đơn vị và dấu `≈` cho số ước lượng. Nhiều câu hỏi về cùng biểu đồ dùng lại kết quả đã cache.

## Cách xử lý

```mermaid
flowchart LR
    A[Open WebUI] --> B[MCP Streamable HTTP]
    B --> C[Open WebUI file API]
    C --> D[Định vị trang và vùng biểu đồ]
    D --> E{Kết quả đã cache}
    E -->|Có| H[JSON và nguồn]
    E -->|Chưa| F[Hình học PDF hoặc OCR]
    F --> G[Vision tùy chọn nếu thiếu dữ liệu]
    G --> H
```

- Server xác nhận bearer session với Open WebUI và tải PDF qua endpoint nội dung của **chính phiên đó**. Cache chỉ được tra sau khi Open WebUI cho phép đọc file. API không nhận đường dẫn hệ thống hoặc URL do model cung cấp.
- PyMuPDF nhận diện nhóm cột đứng và vùng hình. Dữ liệu vector ưu tiên số in trên biểu đồ. Nếu đủ mốc trục tuyến tính bắt đầu từ 0, số đọc theo chiều cao được đánh dấu `axis_estimate`.
- Với biểu đồ ảnh phẳng, server tìm nhóm cột đồng màu và dùng Tesseract đọc nhãn. Ảnh có caption nhưng chưa phân loại được xuất hiện dưới dạng `candidate`.
- Server liên kết heading, caption và vài dòng văn bản trước/sau dựa trên vị trí. Giá trị không xác định trả `null`. Trạng thái `partial`, `unreadable` và `unsupported` cho biết khi thiếu dữ liệu.
- SQLite lưu kết quả trích xuất theo hash PDF, trang/vùng, phiên bản extractor và cấu hình OCR/Vision. Cache hit bỏ qua OCR/Vision. File vẫn được xác quyền, tải và định vị lại. Mặc định cache hết hạn sau 168 giờ.
- Biểu đồ tròn vector đơn giản được đọc từ các cung và màu tô trong PDF. `largest_slice` xác định lát lớn nhất nếu hình học phân biệt được. Phần trăm theo góc cung có evidence `sector_estimate`. Nhãn là tên màu gần đúng hoặc mã hex, chưa ghép với mục chú giải.
- Với biểu đồ cột nhóm dạng ảnh, tool ghép nhãn dưới đáy cho cả nhóm và đọc từng chuỗi theo màu trong chú giải. Kết quả có trường `series`. Nếu thiếu nhãn nhóm hoặc không xác minh được ánh xạ màu với chú giải, tool báo không đọc được chuỗi. Khi OCR toàn ảnh bỏ sót nhãn hoặc số, tool thử OCR lại vùng nhỏ quanh chân hoặc đỉnh từng cột.
- Phạm vi đã xác minh gồm biểu đồ cột đứng một chuỗi, biểu đồ cột nhóm dạng ảnh có chú giải màu và biểu đồ tròn vector khép kín. Biểu đồ đường, cột chồng, nhiều trục, vành khuyên và lát tách rời chưa được hỗ trợ.

### Vision tùy chọn

Đặt `VISION_BASE_URL`, `VISION_MODEL` và `VISION_API_KEY` trong `.env`, rồi chạy lại Docker Compose. Khi bật, server có thể gửi **ảnh crop của biểu đồ** tới provider cấu hình nếu hình học hoặc OCR còn thiếu thông tin. Dữ liệu do model đọc có evidence `vision` để người dùng đối chiếu nguồn. Bản chạy local mặc định chỉ xử lý bằng hình học và OCR. Với biểu đồ tròn raster, Vision có thể nhận diện lát lớn nhất khi hình rõ. Phần trăm không in rõ trả `null`. [Báo cáo gốc về biểu đồ trong PDF](https://github.com/open-webui/open-webui/discussions/11496#discussioncomment-19727262)

### Log trích xuất

Chạy `docker compose logs -f chart-mcp` để xem log INFO bằng tiếng Việt. Các dòng log cho thấy trang nào được quét, chú thích nào khớp, vùng ảnh nào được cắt, Tesseract đọc được bao nhiêu dòng và vì sao mỗi cột dùng số in, dùng số ước lượng hay để trống. Log cũng ghi nguồn đơn vị và cho biết khi dùng lại cache.

Đặt `CHART_LOG_VALUES=true` trong `.env` và chạy `docker compose up -d` để ghi thêm chú thích, từng cặp nhãn và giá trị, cùng đơn vị của tài liệu vào log local. Mặc định tùy chọn này tắt.

## Kiểm thử

```bash
uv sync --locked
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
```

Kiểm thử bao gồm quyền truy cập theo session, discovery qua HTTP, thống nhất tọa độ và trang, kết quả cache, số liệu vector và ngữ cảnh. Bài OCR cần Tesseract trên môi trường chạy pytest. [Báo cáo kiểm thử](docs/validation.md) mô tả thử nghiệm Open WebUI và cách chạy bộ 12 câu hỏi.
