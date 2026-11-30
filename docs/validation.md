# Kiểm thử Chart Extraction MCP

## Phương pháp

Bộ 12 câu hỏi trong `scripts/benchmark.py` dùng PDF giả lập có ba giá trị Q1/Q2/Q3 là 25/50/75. So sánh hai chat độc lập trên cùng model. Lượt RAG dùng tệp đính kèm ở chế độ toàn văn. Lượt MCP bật kết nối Chart Extraction và yêu cầu model gọi `extract_chart` với đúng UUID tệp. Chương trình ghi đáp án, tool thực sự được gọi, nguồn và độ trễ dưới dạng JSONL.

Chạy trên Open WebUI thử nghiệm đã kết nối MCP. `OPENWEBUI_TEST_TOKEN` là token đăng nhập của tài khoản thử có quyền dùng kết nối. Chỉ dùng dữ liệu giả lập với provider bên ngoài.

```bash
PYTHONPATH=tests uv run python -c 'from conftest import bar_pdf; from pathlib import Path; Path("/tmp/quarterly-revenue-test.pdf").write_bytes(bar_pdf(raster=True))'
uv run python scripts/benchmark.py /tmp/quarterly-revenue-test.pdf \
  --url http://127.0.0.1:3002 > results.jsonl
```

Độ trễ tính từ lúc gửi yêu cầu chat tới lúc có câu trả lời đã hoàn tất trong Open WebUI. Báo cáo chấm theo đáp án ngắn mong đợi và ghi riêng việc model thực sự gọi tool. Bộ thử giả lập nhỏ để tái hiện, nên kết quả chưa đại diện cho mọi bố cục PDF hoặc model.

## Kết quả trên Open WebUI v0.13.4 và GLM-4-Flash

| Chỉ số | RAG-only | RAG + MCP |
| --- | ---: | ---: |
| Đáp đúng | 1/12 | 11/12 |
| Lượt gọi thành công `extract_chart` | 0/12 | 12/12 |
| Có nguồn trong câu trả lời hoặc metadata | 12/12 | 12/12 |
| Độ trễ trung vị | 2,0 giây | 11,1 giây |

PDF benchmark nhúng ảnh biểu đồ nên phần text layer chỉ có caption. Lượt MCP còn sai ở câu hỏi tính khoảng chênh lệch. Model nêu đúng hai giá trị 75 và 25 nhưng không thực hiện phép trừ. Số liệu đọc từ tool vẫn đầy đủ.

Đã kiểm tra thêm bằng Open WebUI thử nghiệm, sử dụng hai tài khoản riêng. Chủ tệp đọc được Q2 = 50, lần gọi lại báo cache hit, tài khoản còn lại bị từ chối trên đúng UUID đó. Docker OCR đọc được tiêu đề, hai trục, đơn vị USD và 25/50/75 từ biểu đồ ảnh mẫu. Vision tùy chọn đã đọc được cùng bộ số trên ảnh crop giả lập bằng `glm-4v-flash`.

Ứng dụng chính đã lưu kết nối **Chart Extraction** với auth **Session** và quyền mặc định cho admin. So sánh 12 câu thực hiện trong môi trường riêng với dữ liệu giả lập.

## Đối chứng biểu đồ tròn trong PDF

Hai PDF giả lập có cùng text layer và khác lát màu chiếm 60%. Đây là cặp mẫu của [báo cáo Open WebUI](https://github.com/open-webui/open-webui/discussions/11496#discussioncomment-19727262). Trên Open WebUI v0.13.4, `glm-4v-flash` đoán sai hoặc trả lời không xác định khi chỉ nhận PDF, nhưng đọc đúng cả hai trang dưới dạng ảnh. Với MCP mới, `glm-4-flash` gọi `extract_chart` qua Session và đọc được cả hai PDF gốc, trong môi trường thử nghiệm bật MCP và tắt Vision fallback.

| Lát thực tế | PDF qua extractor mặc định | PDF qua MCP |
| --- | --- | --- |
| Xanh dương | Đỏ | Xanh dương, khoảng 60%, trang 1 |
| Xanh lá | Không xác định | Xanh lá, khoảng 60%, trang 1 |

`tests/test_pie_chart.py` tạo lại hai PDF bằng ReportLab và kiểm tra kết quả qua MCP HTTP, gồm phát hiện, trích xuất, nguồn và cache. Các ca bổ sung kiểm tra hình không khép kín, các lát bằng nhau và kết quả Vision khi ảnh raster có lát lớn nhất nhưng thiếu nhãn số. Bài Vision raster dùng provider giả lập. Hai lượt chat với PDF vector dùng Open WebUI và model Z.ai thật.

### Hàm nào gọi hàm nào

| Hàm | Đầu vào | Từng bước xử lý | Đầu ra |
| --- | --- | --- | --- |
| `extract_chart()` → `ChartService.extract()` | UUID tệp, câu hỏi, trang hoặc mã biểu đồ, phiên Open WebUI | Tải PDF bằng phiên người dùng. Xác định vùng biểu đồ. Tra cache theo hash PDF, mã vùng và cấu hình trích xuất. Nếu vùng có `sectors` và cache trống, gọi `read_pie()`. | `Extraction` gồm dữ liệu, nguồn, ngữ cảnh và `cached` |
| `detect()` → `find_pies()` | Các nét vẽ vector từ `page.get_drawings()` | Gọi `read_sector()` cho từng nét trong tối đa 4.000 nét đầu. Gom các lát theo tâm và bán kính đã làm tròn. Chỉ nhận nhóm khoảng 2–24 lát với màu riêng, cùng chiều quay, các cạnh liên tiếp khớp và tổng góc gần 360°. | Từng cặp `(bbox, sectors)` cho biểu đồ nhận diện được |
| `read_sector()` | Một hình vẽ có màu tô và các đoạn thẳng, Bézier | Lấy tâm và bán kính từ cạnh đầu. Kiểm tra cạnh cuối về cùng tâm. Lấy mẫu đầu, giữa, cuối của mỗi đoạn cong để kiểm tra bán kính và tính liên tục. Dùng `atan2` và `remainder` để tính chênh góc có dấu, sau đó cộng dồn theo chiều quay. | `Sector(x, y, radius, angle, sweep, rgb)` hoặc `None` nếu hình học không phù hợp |
| `read_pie()` | Tuple `Sector` của một vòng tròn khép kín | Đổi màu tô thành mã hex. Ghép với tên gần nhất trong `PALETTE` theo khoảng cách RGB. Tính `abs(sweep) × 100 / 360`, làm tròn 2 chữ số. So sánh hai lát lớn nhất. | `ChartData`, mỗi lát có nhãn màu, mã hex, phần trăm và `evidence=sector_estimate` |

`find_pies()` trả hộp ôm sát hình tròn. `detect()` nới hộp một khoảng nhỏ để lưu vùng nguồn kèm ngữ cảnh. Mã biểu đồ định danh vùng đã phát hiện, vì vậy hai tệp có cùng bố cục có thể có cùng mã. Hash nội dung PDF giúp cache phân biệt hai tệp đó.

### Ví dụ đầu vào và đầu ra của từng lượt gọi

Đối số `extract_chart` trong PR này dùng UUID giả lập dưới đây. Open WebUI gửi phiên người dùng trong header xác thực.

```json
{
  "file_id": "00000000-0000-4000-8000-000000000001",
  "page_number": 1,
  "question": "Lát màu nào lớn nhất và chiếm khoảng bao nhiêu phần trăm?"
}
```

Đây là các trường chính trong kết quả lần đầu của PDF A, với góc lát xanh dương, đỏ và xanh lá lần lượt là 216°, 90° và 54°.

```json
{
  "chart_id": "p1-0976c7da175e89be",
  "source": {
    "page": 1,
    "bbox": [170.0, 105.0, 470.0, 417.0]
  },
  "chart": {
    "chart_type": "pie",
    "method": "vector",
    "status": "ok",
    "unit": "%",
    "largest_slice": "blue",
    "values": [
      {"label": "blue", "color_hex": "#3169c3", "value": 60.0, "evidence": "sector_estimate"},
      {"label": "red", "color_hex": "#d65940", "value": 25.0, "evidence": "sector_estimate"},
      {"label": "green", "color_hex": "#55a868", "value": 15.0, "evidence": "sector_estimate"}
    ]
  },
  "cached": false
}
```

| Lượt | Đầu vào | Đầu ra của tool |
| --- | --- | --- |
| 1 | PDF A, trang 1, cache trống | `blue ≈ 60%`, `red ≈ 25%`, `green ≈ 15%`. `largest_slice=blue`, `cached=false`. |
| 2 | Cùng PDF A và vùng, phiên vẫn có quyền | Các tỷ lệ và lát lớn nhất giữ nguyên. `cached=true` vì dữ liệu biểu đồ được đọc từ cache. Tool vẫn kiểm tra quyền tải PDF. |
| 3 | PDF B có cùng text layer, góc xanh dương, đỏ và xanh lá là 90°, 54°, 216° | `blue ≈ 25%`, `red ≈ 15%`, `green ≈ 60%`. `largest_slice=green`, `cached=false` khi chưa đọc PDF B. |
| 4 | PDF có ba lát bằng nhau, mỗi lát 120° | Mỗi lát khoảng 33,33%. `largest_slice=null` vì chênh lệch giữa hai lát dẫn đầu không vượt 0,5 điểm phần trăm. |

Chạy lại các ví dụ bằng `uv run pytest -q tests/test_pie_chart.py`. Test dựng PDF tại chỗ và xác nhận màu lớn nhất, tỷ lệ, nguồn trang, cache, trường hợp lát bằng nhau và hình tròn thiếu một phần.

### Ghi chú về dependency của PR

`pyproject.toml` thêm ReportLab vào nhóm dev để fixture dựng PDF theo góc đặt trước. `uv.lock` lưu ReportLab 4.5.1, phụ thuộc `charset-normalizer` 3.5.2, tham chiếu Pillow và các artifact tương ứng. Đầu vào là ràng buộc ReportLab 4.x. Đầu ra là phiên bản cố định để môi trường thử có thể tái tạo cùng PDF.
