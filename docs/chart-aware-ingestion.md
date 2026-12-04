# Đưa số liệu biểu đồ PDF vào RAG của Open WebUI

## Kiến trúc đã triển khai

```mermaid
flowchart TD
    U[Upload PDF] --> A[Open WebUI kiểm quyền file và collection]
    A --> L[Storage và PDF loader]
    L --> T[Văn bản theo thứ tự của loader]
    L --> H[Adapter gửi byte PDF một lần qua HTTP nội bộ]
    H --> D[PyMuPDF mở một PDF và quét từng trang]
    D --> E[Bộ đọc chart và bảng vector PyMuPDF]
    E --> V[Vector chart trước, OCR/Vision tùy chọn trên crop]
    V --> B[Chart JSON, bbox, Markdown và các nhóm hàng]
    B --> M[Ghép chart và bảng vào chữ gốc cùng trang]
    T --> M
    M --> F[SQL file.data.content và manifest có ACL]
    M --> C[Splitter cũ cho chữ, chunk chart/bảng có lặp header]
    C --> I[Embedding hiện có của Open WebUI và vector DB]
    I --> Q[Truy vấn ngữ nghĩa]
    F --> S[Đọc toàn văn hoặc tất cả chart theo file_id]
```

Adapter nhắm **Open WebUI v0.13.4 bản đầy đủ**. [Bản adapter ban đầu](https://github.com/vuongicesmile/open-webui/commit/daa6634). Bài test live sau thay đổi bảng chạy trên image được build trực tiếp từ patch cập nhật pin v0.13.4. Trong repo Open WebUI, `backend/open_webui/routers/retrieval.py` gọi `chart_ingestion.enrich()` trong `index_file()` sau `loader.aload()`. Khi ghi vector, `_chunk_docs()` giữ các phần chart đã chia và gọi splitter cấu hình sẵn cho phần chữ. `save_docs_to_vector_db()` vẫn dùng model embedding và client vector sẵn có. PR #1 của Chart MCP là nền tảng đọc pie vector. Nhánh ingestion được tách từ nhánh có thêm đọc cột ghép và OCR. [PR #1](https://github.com/vuongicesmile/chart-extraction-mcp/pull/1)

## Chạy

Stack dưới đây dùng bản vá đi kèm cho image Open WebUI v0.13.4, Tesseract trong container chart và Chroma trong volume riêng. Cổng UI chỉ mở ở loopback. Lệnh `port` in địa chỉ để mở bằng trình duyệt. Lưu hai biến bí mật trong môi trường triển khai nếu cần tái tạo container và giữ phiên đăng nhập.

```bash
export CHART_INGESTION_KEY="$(openssl rand -hex 32)"
export WEBUI_SECRET_KEY="$(openssl rand -hex 32)"
docker compose -f integration/compose.yml up -d --build
docker compose -f integration/compose.yml port webui 8080
```

Tạo tài khoản trong UI thử, đính kèm PDF hoặc thêm vào Workspace → Knowledge. Với một file đã có, chạy lại **Reindex** cho Knowledge liên quan. Một truy vấn top‑K dùng embedding trong collection. Để tóm tắt đủ các hình, đọc manifest theo UUID của file. API toàn văn trả nội dung theo thứ tự trang.

| Giao diện | Dữ liệu nhận và trả |
|---|---|
| `POST /ingestion/v1/files/{uuid}?chunk_size=1024` trên service chart | Backend đã kiểm quyền gửi `Content-Type: application/pdf`, byte PDF, `Authorization: Bearer <service-key>` và tên file percent-encoded trong `X-PDF-Name`. Trả `EnrichedDocument` với coverage, chart có nguồn, block theo thứ tự và số liệu vận hành. UUID dùng để gắn nguồn cho byte trong chính request. |
| `GET /api/v1/files/{uuid}/charts` trên WebUI | Dùng phiên người đọc. Trả manifest SQL, gồm tất cả chart đã trích, theo thứ tự và các cảnh báo. `404` khi thiếu quyền hoặc chưa có manifest. |
| `GET /api/v1/files/{uuid}/data/content` | Cùng ACL file, trả văn bản và bảng Markdown đã ghép. |
| `POST /api/v1/retrieval/query/doc` | Với `collection_name: "file-<uuid>"`, `query`, `k`, trả hit từ index cùng metadata. |
| `POST /api/v1/retrieval/process/file` | Với `{"file_id":"<uuid>"}`, xử lý lại bản gốc. Thêm `collection_name` để đồng bộ một Knowledge có quyền ghi từ nội dung đã lưu. |

Cho hệ thống hiện có, chạy Open WebUI từ nhánh adapter hoặc build `integration/Dockerfile`, rồi đặt các biến sau. Chỉ trỏ URL tới service tin cậy có thể nhận PDF của người dùng. Trên hai máy khác nhau, dùng kênh riêng hoặc HTTPS.

| Biến | Nơi đặt | Mặc định và tác dụng |
|---|---|---|
| `CHART_ENRICHMENT_ENABLED` | Cả hai | `false` trong ứng dụng. Stack thử bật sẵn. |
| `CHART_INGESTION_URL` | WebUI | Base URL nội bộ, ví dụ `http://chart:8765`. |
| `CHART_INGESTION_KEY` | Cả hai | Cùng một khóa service. Khóa dùng riêng cho ingestion. |
| `CHART_VISION_FALLBACK_ENABLED` | Chart | `false`. Khi bật, dùng cấu hình Vision sẵn có và chỉ gửi ảnh crop. Vector chạy độc lập. |
| `CHART_MAX_PAGES`, `CHART_MAX_CHARTS` | Chart | `100` trang và `100` chart mỗi tài liệu. Giới hạn chart vẫn cho phép đếm ứng viên trên các trang được quét. |
| `CHART_CONCURRENCY` | Chart | `2` tài liệu mỗi process. Bên trong một PDF, xử lý tuần tự và dùng cùng khóa MuPDF với MCP. Backend WebUI cho phép hai lượt gửi PDF đồng thời mỗi worker. |
| `CHART_MAX_PDF_BYTES` / `MAX_PDF_BYTES` | WebUI / Chart | Mỗi bên mặc định 25.000.000 byte. |
| `CHUNK_SIZE` | Cấu hình RAG WebUI | Truyền ngân sách vào bộ chia hàng của chart. Đơn vị chart là ký tự. Text tiếp tục dùng splitter character/token đang cấu hình. |

Các biến của Compose chính cho service chart được liệt kê trong [.env.example](../.env.example). Adapter là thay đổi ở backend Open WebUI. Chỉ cập nhật server MCP trên một bản WebUI nguyên gốc sẽ tiếp tục cho luồng tool on-demand.

## Ghép trang và chia chunk

1. PyMuPDF lấy text block đầy đủ, tọa độ, các dòng dùng cho nhận diện, drawing và ảnh nhúng. Detector trả ID, bbox và ngữ cảnh. Caption đánh số mà detector chưa nhận ra vùng vẽ tạo một placeholder `unsupported` với bbox của caption. Một chart hỏng vẫn có nguồn và cảnh báo.
2. Bộ đọc nhận bảng có đường kẻ bằng `Page.find_tables(strategy="lines_strict", paths=drawings)` ngay trên PDF đã mở. Hàng đầu chỉ dùng làm header khi có chữ thay vì chỉ là số. Nếu thiếu header, xử lý giữ nguyên text loader và ghi cảnh báo. Header tách ở trang khác chỉ được nối khi trang tiếp theo ghi “continued/tiếp theo” và đường biên cột trùng. Trang tiếp theo giữ metadata `page_number` riêng và `header_page` chỉ ra nguồn tên cột.
3. Bộ đọc chart dùng chung tra cache theo hash byte PDF, vùng, phiên bản và cấu hình OCR/Vision. Trên cache miss, bộ đọc ưu tiên hình học. Service dựng bảng từ dữ liệu đã xác thực, ghi riêng evidence từng hàng, giữ `unknown` khi thiếu số và `≈` cho ước lượng.
4. Trên từng trang, service ghép chart cạnh caption tương ứng và nối bảng vector đúng vị trí hàng chữ tương ứng. Với trang một cột, dùng Y rồi X. Khi có các khối chữ song song, dùng thứ tự block PDF để chọn các dòng làm mốc. Bước dedupe dùng `chart_id`. Chữ nằm trong vùng chart luôn được giữ.
5. Adapter dùng chính chuỗi của loader để chèn tại caption hoặc các dòng mốc duy nhất, có thể khớp khoảng trắng khác nhau. Nhờ vậy thứ tự chữ hai cột, OCR bổ sung, nhãn và chú thích gốc được bảo toàn. Nếu thiếu mốc, adapter chèn ở cuối **trang đó** và ghi `ordering_warning`. Với loader tùy biến thiếu ranh giới trang, adapter lưu các chart trong manifest, index chữ gốc và báo thiếu chart trong index.
6. SQL giữ một bảng đầy đủ cho mỗi chart hoặc bảng. Mỗi đoạn bảng lặp lại toàn bộ tên cột và dòng phân cách, kèm hàng dữ liệu trọn vẹn. Header luôn nằm trong nội dung được embedding cùng từng hàng, nên truy vấn top‑1 không phụ thuộc chunk trước. Các bảng Markdown có header/dòng gạch ngang cũng được nhận diện trước splitter. Markdown và bảng vector dùng metadata `content_type=table`, `table_id`, `table_headers`, `table_part`, `table_parts`. Với PDF chia trang, header lặp lại trong chunk dữ liệu và manifest ghi riêng trang của header.
7. SQL giữ một bảng đầy đủ cho mỗi chart, kể cả khi cần nhiều chunk để embedding. Mỗi chart chunk lặp tiêu đề, nguồn, đơn vị, trạng thái và cảnh báo, rồi chứa một hoặc nhiều hàng trọn vẹn. Nếu riêng tiêu đề cộng một hàng đã quá dài, metadata có `chunk_size_warning`. Metadata có cả `file_id`, `chart_id`, `page_number` bắt đầu từ 1, `page` bắt đầu từ 0 theo loader WebUI, `chart_part`, `chart_parts`, phiên bản và bbox mã hóa JSON.
8. Khi lập lại index, fingerprint gồm phiên bản và layout có ranh giới hàng. Mỗi file sử dụng ID chunk xác định. Backend ghi bản mới, rồi xóa ID cũ của chính file trong collection. Cả hai đường thêm vào Knowledge dùng manifest đã lưu trong SQL. Xóa file dọn collection riêng, dữ liệu Knowledge liên quan và hàng SQL chứa manifest. Cache số liệu theo hash có TTL như ở MCP.

## Ví dụ trước và sau

Fixture ReportLab trên trang 2 chỉ có một dòng chữ trong text layer.

```text
Synthetic pie chart for visual PDF testing
```

Sau enrichment, cùng trang giữ dòng trên và thêm bảng sau. UUID trong đường dẫn minh họa đại diện cho file được cấp quyền.

```markdown
### Chart: p2-0976c7da175e89be
- Page: 2
- Source: /api/v1/files/00000000-0000-0000-0000-000000000001/content#page=2
- Type: pie
- Unit: %
- Method: vector
- Status: ok
- Largest slice: blue
- Warning: Percentages are geometry estimates. Labels are inferred from fill colors; legend categories were not resolved.

| Label | Series | Color | Value | Evidence |
|---|---|---|---|---|
| blue |  | #3169c3 | ≈60.0% | sector_estimate |
| red |  | #d65940 | ≈25.0% | sector_estimate |
| green |  | #55a868 | ≈15.0% | sector_estimate |
```

Trang 1 có phần chữ giới thiệu doanh thu, số rời trên trục, caption và đoạn giải thích. Adapter chèn bảng cạnh caption `Figure 1: Quarterly revenue comparison.`. Một hit của Chroma ở ngân sách mặc định có nội dung và metadata như sau (trích các trường liên quan).

```json
{
  "page_content": "### Chart: Revenue by quarter\n- Section: 1. Quarterly revenue\n- Caption: Figure 1: Quarterly revenue comparison.\n- Page: 1\n- Source: /api/v1/files/00000000-0000-0000-0000-000000000001/content#page=1\n- Type: bar\n- X axis: Quarter\n- Y axis: Revenue (USD)\n- Unit: USD\n- Method: vector\n- Status: ok\n\n| Label | Series | Color | Value | Evidence |\n|---|---|---|---|---|\n| Q1 |  |  | 25.0 USD | label |\n| Q2 |  |  | 50.0 USD | label |\n| Q3 |  |  | 75.0 USD | label |",
  "metadata": {
    "content_type": "chart", "chart_id": "p1-4a89c1cbb653bce3",
    "file_id": "00000000-0000-0000-0000-000000000001",
    "page": 0, "page_number": 1, "bbox": "[107.0, 151.32, 450.0, 402.0]",
    "chart_type": "bar", "unit": "USD", "extraction_method": "vector",
    "extraction_status": "ok", "chart_part": 0, "chart_parts": 1,
    "extractor_version": "7", "enrichment_version": "7.1"
  }
}
```

## Kiểm tra và phạm vi

```bash
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
uv run pytest -qs tests/live_openwebui.py
```

Bộ mặc định gồm **35 test đạt**, bao gồm phát hiện bảng kẻ khung, giữ số/ô rỗng, bỏ qua trang header không rõ, nhận Markdown ngoài fenced code block, xử lý ô có dấu pipe, chia hàng với header, nối bảng qua trang có marker và đường cột khớp. Bộ dùng pytest, PyMuPDF, ReportLab và Tesseract. Trên Mac đã có container OCR của repo, thêm `scripts/ocr` vào `PATH` để dùng wrapper Tesseract. Bài live tạo stack có tên ngẫu nhiên, dùng model embedding đi kèm image, kiểm tra hai tài khoản người dùng và dọn riêng volume của stack. Không cần khóa LLM bên ngoài.

Coverage đo các **ứng viên detector quan sát được**. `processed_pages`, `total_pages`, `total_detected_charts`, `complete` và `warnings` cho biết phạm vi quét, hình thiếu dữ liệu và các giới hạn. Khi hết số trang, tổng chart phát hiện chỉ áp dụng cho phần đã quét. Dữ liệu đọc theo hình học có thể sai số ngay cả khi trạng thái là `ok`. Biểu đồ không caption và không có dấu hiệu detector hỗ trợ có thể bị bỏ sót.

Open WebUI bản đầy đủ dùng PDFLoader có trang hoặc mode single với dấu phân trang. Bản slim cần một loader đọc được PDF trước khi chạy adapter. Trên triển khai nhiều WebUI worker, các lần cập nhật khác nội dung cho **cùng** một file cần được điều phối giữa worker; khóa hiện có phạm vi process. E2E dùng một worker, Chroma và embedding thật. Với hệ thống dùng pgvector hoặc loader riêng, nên chạy lại cùng bộ ca trên backend đích. Bài live sau bổ sung bảng hoàn tất trong **90,65 giây**. Chất lượng retrieval trên PDF thực tế và tóm tắt nhiều tài liệu cần đánh giá bằng bộ tài liệu đại diện. Manifest cung cấp đầu vào cho tóm tắt toàn file; lựa chọn hoặc xây dựng UI gọi luồng đó là bước tiếp theo.

## Các file triển khai

| Repo | File | Vai trò |
|---|---|---|
| Chart MCP | `app/services/chart_service.py`, `app/services/chart_detector.py` | Bộ đọc chung theo ứng viên, cache, crop lười và tái sử dụng drawings/ảnh đã đọc trên trang. |
| Chart MCP | `app/schemas/document.py`, `app/services/enrichment.py` | Schema block/báo cáo, vòng lặp batch, giới hạn, số liệu vận hành và cô lập lỗi từng hình. |
| Chart MCP | `app/services/document_content.py` | Serialize evidence, chia hàng, sắp block và chọn vị trí caption. |
| Chart MCP | `app/services/ingestion_http.py`, `app/main.py`, `app/settings.py` | Hợp đồng HTTP nội bộ, xác thực service, giới hạn byte và đăng ký route khi bật. |
| Chart MCP | `.env.example`, `docker-compose.yml` | Cấu hình cho service bên cạnh WebUI. |
| Chart MCP | `integration/Dockerfile`, `integration/compose.yml`, `integration/openwebui-v0.13.4.patch` | Image thử có đường ingestion thật, stack biệt lập và bản vá đầy đủ cho backend đích. |
| Chart MCP | `tests/test_enrichment.py`, `tests/live_openwebui.py` | Unit/HTTP contract và E2E upload → Chroma của Open WebUI. |
| Chart MCP | `README.md`, `docs/chart-aware-ingestion.md` | Cấu hình, ví dụ, phạm vi và kết quả kiểm thử. |
| Open WebUI | `backend/open_webui/retrieval/chart_ingestion.py` | Đọc bản gốc do Storage phân giải, ghép vào kết quả loader, lưu/khôi phục manifest. |
| Open WebUI | `backend/open_webui/routers/retrieval.py` | Upload, Knowledge, bảo vệ chart chunk trước splitter, ghi và thay thế vector theo file. |
| Open WebUI | `backend/open_webui/routers/files.py` | API đọc manifest dùng ACL file và dọn collection sau khi xóa. |

## Kết quả đo

Bộ mặc định có **35 test đạt**, bao gồm các test MCP trước đó và các ca dữ liệu ước lượng, thiếu nhãn, nhiều chart cùng trang, caption không nhận diện được, một hình lỗi, giới hạn coverage, OCR và Vision mock. Ruff lint và kiểm tra format đạt.

Bài live đầu hoàn tất trong **62,10 giây**, gồm khởi động và dọn stack thử. Phần enrichment hai trang đo được **29,61 ms** ở lượt đầu và **6,16 ms** ở lượt có hai cache hit. Bài live dùng Open WebUI v0.13.4, SQLite, Chroma và `sentence-transformers/all-MiniLM-L6-v2`. PDF đầu vào có hai trang và hai biểu đồ vector. E2E tạo riêng một bảng ReportLab 20 hàng và một bảng Markdown 20 hàng, đặt ngân sách chunk mặc định để hàng cuối `Aurora telescope | 417 | 26.75` rơi khỏi chunk đầu. Với ngân sách chunk mặc định, index ban đầu có **5 chunk, trong đó có 2 chart**. Tắt container chart rồi truy vấn thì top‑1 cho câu hỏi lát tròn vẫn chứa **blue ≈60%**; truy vấn doanh thu tìm được **Q3 = 75 USD** trong top‑3. Hai đường thêm file vào Knowledge giữ chart chunk. Lập index lại cùng cấu hình giữ nguyên tập ID. Giảm giới hạn xuống một chart loại số liệu cũ khỏi index và vẫn giữ chữ ở trang hai. Với ngân sách 240 ký tự, ba hàng doanh thu thành ba chart chunk, mỗi phần có nguồn và đơn vị; SQL giữ một bảng duy nhất. Kiểm tra xóa đếm trực tiếp trong Chroma SQLite và thấy 0 hàng mang file ID đó. Bài thử cũng kiểm tra tài khoản khác bị từ chối, lỗi service vẫn ingest text, và upload khi tắt tính năng đi qua luồng cũ. Với bảng PDF ReportLab và bảng Markdown riêng, mỗi bảng tạo 4 chunk. Query top‑1 trả hàng Aurora telescope | 417 | 26.75 cùng header Product | Units in stock | Unit price (USD). Re-index giữ tập ID, thêm vào Knowledge giữ cả bốn chunk, còn toàn văn PDF chỉ có một header và một bản hàng dữ liệu. Truy vấn top‑1 cho cả PDF và Markdown trả kèm `Product`, `Units in stock` và `Unit price (USD)`. Re-index giữ ID bảng và thêm vào Knowledge giữ đủ bốn chart/table chunk, đúng header.

Đo riêng `extract_all_charts` trên Mac arm64 với PDF 23.549 byte, 10 trang xen kẽ 5 chart cột / 5 chart tròn. Năm cặp chạy, mỗi cặp tạo SQLite mới cho lượt đầu, sau đó đọc lại đúng PDF. Trung vị là **42,05 ms khi cache trống**, **25,20 ms khi cả 10 chart đã cache**. Thời gian này gồm quét PDF, phát hiện, ghép trang và tạo block; embedding và HTTP được đo trong bài live riêng. Đây là fixture vector nhỏ, tốc độ xử lý PDF scan phụ thuộc OCR.

## Ngữ cảnh trong table extraction

Phiên bản enrichment 7.3 trả thêm context cho từng bảng PDF gồm heading, caption theo mẫu Table/Bảng và đoạn giải thích gần phía trước/sau theo tọa độ. Mỗi chunk PDF embedding lặp context, tên cột, trang của bảng và trang header. Đường dẫn nguồn nằm trong metadata `source_url`; nội dung chunk bảng hiện chưa lặp đường dẫn này. Khi bảng tiếp nối đã được xác minh qua dấu tiếp tục và biên cột, context đầu bảng được giữ để các điều kiện hoặc đơn vị còn đi cùng hàng ở trang sau. Markdown dùng heading và phần văn bản sát bảng, bỏ qua dòng bảng và marker code fence khi lấy phần giải thích.

Ngân sách chunk tính cả context. Nếu header, context và một hàng vượt giới hạn, chunk giữ nguyên hàng và ghi cảnh báo vượt ngân sách. Những trường chưa tìm thấy được để trống. Vị trí gần bảng chỉ là bằng chứng liên kết không gian, tài liệu nhiều cột hoặc ghi chú ở trang xa có thể cần đối chiếu thủ công.


## Cách đọc code và kết quả kiểm tra khi mở PR

Các hàm mới có chú thích tiếng Việt tại từng bước xử lý, giải thích đầu vào, đầu ra và lý do giữ dữ liệu. Các dòng cùng một biểu thức nhiều dòng dùng chung chú thích trước biểu thức. Có thể đọc theo thứ tự sau:

1. `app/services/ingestion_http.py`: nhận byte PDF từ backend đã kiểm quyền, kiểm khóa service và giới hạn upload.
2. `app/services/enrichment.py`: mở PDF một lần, gọi detector/extractor, gộp coverage và xử lý lỗi từng hình.
3. `app/services/pdf_tables.py`: nhận dạng ô, xác minh header, nối trang có bằng chứng và lấy context.
4. `app/services/document_content.py`: serialize số liệu/evidence, chia chart theo hàng, chèn cùng trang.
5. Open WebUI `backend/open_webui/retrieval/chart_ingestion.py`: ghép với loader, giữ manifest và tạo `StructuredChunk`.
6. Open WebUI `backend/open_webui/retrieval/table_chunks.py`: lặp context và header trong từng nhóm hàng.
7. Open WebUI `backend/open_webui/routers/retrieval.py`: đưa chunk cấu trúc nguyên vẹn vào embedding/index hiện có; cập nhật và dọn ID khi re-index.

Ví dụ dưới đây minh họa chunk bảng khi nguồn có đủ heading, caption và ghi chú đơn vị. Không suy ra trường thiếu từ tên cột hoặc câu hỏi.

```text
Table p1-table-1 — page 1, header page 1
heading: Inventory report
caption: Table 1. Inventory
before: Prices in USD.

| Product | Units in stock | Unit price (USD) |
| --- | --- | --- |
| Aurora telescope | 417 | 26.75 |
```

Khi bảng dài, mỗi nhóm hàng sau vẫn có phần context và tên cột trên. Chữ gốc quanh bảng tiếp tục tồn tại trong toàn văn. Ranh giới này được giữ bằng `StructuredChunk` trước bước splitter thông thường.

Lượt bổ sung chú thích đối chiếu AST của 38 file Python với phiên bản trước, không có thay đổi cây cú pháp. Bài live gần nhất trước lượt chỉ thêm chú thích đạt 1 test trong 66,37 giây trên stack riêng. Các số đo 4 chunk bảng ở mục trước thuộc phiên bản trước khi lặp đầy đủ context; số chunk hiện phụ thuộc độ dài context và ngân sách, không cố định là 4.

Tích hợp đã kiểm thử trên stack Docker biệt lập. UI local đang chạy tại cổng 3001 chưa được triển khai bản này. Cần build adapter, bật cấu hình ở cả hai service và re-index tài liệu cũ để số liệu bảng/chart có mặt trong index.

## Bảng lồng trong ô bảng cha

Enrichment 7.4 liên kết các bảng vector đã được PyMuPDF phát hiện nếu bbox bảng con nằm trọn trong một ô dữ liệu của bảng cha. Khi có nhiều tầng, ô chứa nhỏ nhất là cha trực tiếp. Hai ứng viên bằng diện tích gây mơ hồ sẽ được cảnh báo, không tự chọn quan hệ. Các bảng cạnh nhau không được nối chỉ vì có cùng header.

`PDFTable` bổ sung `parent_table_id`, `parent_cell` (hàng dữ liệu/cột bắt đầu từ 0), `table_path` và `parent_context`. `source_rows` giữ ma trận nguyên văn để adapter còn khớp đúng text loader. `rows` của bảng cha giữ chữ ngoài vùng con và tham chiếu ID bảng con, tránh serialize lại số liệu con như dữ liệu của cha. Bản PDF gốc không bị sửa.

Ví dụ bảng cha có `Region=North` và ô `Details` chứa bảng con `Product | USD`:

```text
Table path: p1-table-1 > p1-table-2
Parent table p1-table-1, row 1, column Details
Region: North

| Product | USD |
| --- | --- |
| Aurora | 417 |
```

Mỗi nhóm hàng con lặp context hàng cha và header của chính nó. Nhiều tầng lồng nhau giữ context các tổ tiên theo thứ tự từ gốc. Metadata vector mã hóa đường dẫn và tọa độ ô thành chuỗi JSON để tương thích Chroma. Manifest toàn file vẫn giữ cả bảng cha lẫn con.

Phạm vi hiện tại là bảng PDF có lưới vector mà detector tìm được riêng từng bảng. Bảng scan, bảng không kẻ đường, HTML table lồng, header phân cấp/ô gộp phức tạp hoặc bảng con tràn nhiều ô chưa được bảo đảm. Bảng lồng không được phát hiện riêng thì không có quan hệ cha–con để truyền vào chunk. Cần re-index PDF cũ để áp dụng phiên bản 7.4.

Kiểm thử mới gồm PDF ReportLab có bảng lồng thật, quan hệ ba tầng, bảng độc lập không bị nhận nhầm, số liệu con không lặp ở cha và header/context lặp trong chunk con. Bộ mặc định có 39 test, gồm kiểm tra không đoán cha khi hai ô chứa mơ hồ. Bài live bổ sung upload bảng lồng, retrieval top-1 cùng context cha và re-index giữ ID; đạt 1 test trong 66,96 giây trên stack riêng.
