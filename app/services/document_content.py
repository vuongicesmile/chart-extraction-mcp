import json
from collections import defaultdict

from app.schemas.chart import Extraction
from app.schemas.document import DocumentBlock
from app.services.chart_service import EXTRACTOR_VERSION

# Tăng khi thứ tự, nội dung hoặc ranh giới chunk thay đổi để backend làm mới index.
ENRICHMENT_VERSION = f"{EXTRACTOR_VERSION}.4"


# Đầu vào: Extraction có nguồn và budget ký tự. Đầu ra: chunks theo hàng với context lặp.
def chart_chunks(item: Extraction, budget: int) -> list[str]:
    # Mỗi nhóm hàng mang lại tiêu đề, nguồn, đơn vị và mức chắc chắn khi truy xuất riêng lẻ.
    # Tách số liệu, ngữ cảnh và nguồn để không trộn câu hỏi người dùng vào nội dung index.
    chart, ctx, src = item.chart, item.context, item.source
    header = [f"### Chart: {chart.title or ctx.caption or item.chart_id}"]
    for key, value in (
        ("Section", ctx.heading),
        ("Caption", ctx.caption),
        ("Page", src.page),
        ("Source", src.url),
        ("Type", chart.chart_type or "unknown"),
        ("X axis", chart.x_axis),
        ("Y axis", chart.y_axis),
        ("Unit", chart.unit),
        ("Method", chart.method),
        ("Status", chart.status),
        ("Largest slice", chart.largest_slice),
    ):
        # Chỉ serialize thuộc tính hiện có; không đoán đơn vị/nhãn còn thiếu.
        if value is not None:
            # Đưa thuộc tính vào phần mở đầu được lặp ở mỗi chunk.
            header.append(f"- {key}: {value}")
    # Cảnh báo cũng phải đến model khi chỉ truy xuất một phần biểu đồ.
    header.extend(f"- Warning: {warning}" for warning in chart.warnings)
    prefix = "\n".join(header)
    # Hình chưa đọc được vẫn có placeholder với nguồn và trạng thái.
    if not chart.values:
        return [prefix + "\nValues: unknown."]
    # repr/str(float) bảo toàn giá trị trong schema. Tránh làm tròn như chuỗi hiển thị MCP.
    rows = []
    # Serialize theo thứ tự nhãn gốc; không tự sắp theo giá trị.
    for point in chart.values:
        # None là chưa biết, không phải số 0; str không làm tròn giá trị trong schema.
        value = "unknown" if point.value is None else str(point.value)
        if point.value is not None:
            # Số suy ra từ trục/góc hình học phải được đánh dấu xấp xỉ.
            if point.evidence in ("axis_estimate", "sector_estimate"):
                # Ký hiệu xấp xỉ nằm ngay trước số để model không đọc như số đo chính xác.
                value = "≈" + value
            # Chỉ gắn đơn vị có trong extraction, không suy đoán theo câu hỏi.
            if chart.unit:
                value += (" " if chart.unit != "%" else "") + chart.unit
        cells = (point.label, point.series or "", point.color_hex or "", value, point.evidence)
        # Escape ô để dấu | và nhãn nhiều dòng không tạo hàng/cột Markdown giả.
        rows.append(
            "| "
            + " | ".join(
                v.replace("\\", "\\\\").replace("|", "\\|").replace("\n", "<br>") for v in cells
            )
            + " |"
        )
    prefix += "\n\n| Label | Series | Color | Value | Evidence |\n|---|---|---|---|---|"
    # Tích lũy các nhóm hàng đã có đầy đủ prefix nguồn/đơn vị/evidence.
    chunks = []
    # Bắt đầu nhóm mới với nguyên context, tránh chunk thứ hai chỉ có số.
    current = prefix
    # Lấy hàng làm đơn vị chia thay vì cắt chuỗi theo ký tự.
    for row in rows:
        # Chỉ chuyển nhóm khi đã có hàng; hàng dài hơn budget vẫn phải nguyên vẹn.
        if current != prefix and len(current) + len(row) + 1 > budget:
            # Đóng nhóm hiện tại trước khi thêm hàng vượt ngân sách.
            chunks.append(current)
            # Bắt đầu nhóm mới với nguyên context, tránh chunk thứ hai chỉ có số.
            current = prefix
        # Thêm cả hàng để label, value và evidence luôn cùng chunk.
        current += "\n" + row
    # Trả cả nhóm cuối, kể cả khi chỉ có một nhóm.
    return [*chunks, current]


# Đầu vào: kết quả một chart. Đầu ra: Markdown đầy đủ để đọc toàn file, không gọi LLM.
def chart_to_markdown(extraction: Extraction) -> str:
    # Một bảng cho toàn hình, kể cả khi index sẽ chia bảng thành nhiều phần.
    return chart_chunks(extraction, 2**63)[0]


# Đầu vào: Extraction và budget. Đầu ra: block có bản toàn văn, chunks và metadata nguồn.
def chart_block(item: Extraction, budget: int) -> DocumentBlock:
    # Tách số liệu, ngữ cảnh và nguồn để không trộn câu hỏi người dùng vào nội dung index.
    chart, ctx, src = item.chart, item.context, item.source
    # Giữ ngữ cảnh quanh hình trong metadata, tránh nhân bản đoạn văn vào từng hàng dữ liệu.
    meta = {
        "file_id": str(src.file_id),
        "source_file": src.source_file,
        "source_url": src.url,
        "chart_id": item.chart_id,
        "chart_type": chart.chart_type or "unknown",
        "bbox": json.dumps(src.bbox),
        "page_number": src.page,
        "content_type": "chart",
        "unit": chart.unit or "",
        "title": chart.title or "",
        "extraction_status": chart.status,
        "extraction_method": chart.method,
        "extractor_version": EXTRACTOR_VERSION,
        "enrichment_version": ENRICHMENT_VERSION,
        "warnings": json.dumps(chart.warnings, ensure_ascii=False),
        **{key: value for key, value in ctx.model_dump().items() if value},
    }
    # Tạo ranh giới hàng trước bước embedding; adapter phải bảo vệ các ranh giới này.
    chunks = chart_chunks(item, budget)
    # Một hàng hoặc tiêu đề quá dài vẫn phải đi cùng bằng chứng, báo rõ phần vượt ngân sách.
    if any(len(chunk) > budget for chunk in chunks):
        meta["chunk_size_warning"] = (
            "One row plus required chart context exceeds the character budget."
        )
    # Gói cả bản toàn văn và bản chia hàng để tóm tắt và retrieval dùng đúng dạng.
    return DocumentBlock(
        block_id=item.chart_id,
        block_type="chart",
        page=src.page,
        bbox=src.bbox,
        content=chart_to_markdown(item),
        metadata=meta,
        chunks=chunks,
    )


def merge_page_content(
    text: list[DocumentBlock], charts: list[DocumentBlock]
) -> list[DocumentBlock]:
    # Thứ tự block do PDF cung cấp là mốc cho trang nhiều cột. Với một cột sắp từ trên xuống.
    # Hai khối chữ cùng cao độ nhưng tách ngang là tín hiệu giữ thứ tự luồng gốc.
    # Duyệt cao độ chỉ để phát hiện cột, chưa thay đổi thứ tự nguồn.
    bands = sorted(text, key=lambda block: block.bbox[1])
    # Các block còn chồng khoảng dọc với block đang xét.
    active = []
    # Mặc định một cột; đổi khi thấy hai vùng chữ tách ngang cùng cao độ.
    columns = False
    # Quét các dải chữ từ trên xuống để phát hiện bố cục nhiều cột.
    for block in bands:
        # Bỏ vùng đã kết thúc trước dòng hiện tại khỏi phép kiểm chồng dọc.
        active = [other for other in active if other.bbox[3] > block.bbox[1]]
        if any(
            other.bbox[2] + 8 < block.bbox[0] or block.bbox[2] + 8 < other.bbox[0]
            for other in active
        ):
            # Có dấu hiệu nhiều cột thì giữ thứ tự loader/PDF, không sort Y toàn trang.
            columns = True
            break
        # Giữ block hiện tại để so với các block kế tiếp.
        active.append(block)
    ordered = text if columns else sorted(text, key=lambda b: (b.bbox[1], b.bbox[0]))
    # Mỗi khe giữa hai block chữ có thể chứa nhiều chart.
    slots = defaultdict(list)
    # Tập chart_id đã chèn, tránh cùng một hình sinh hai block.
    seen = set()
    for chart in sorted(charts, key=lambda b: (b.bbox[1], b.bbox[0])):
        # Bỏ chart lặp lại trong cùng lượt merge trang.
        if chart.block_id in seen:
            continue
        # Đánh dấu trước khi tìm vị trí chèn.
        seen.add(chart.block_id)
        # Caption khớp và gần nhất ưu tiên hơn tọa độ chung, kể cả caption nằm phía trên hình.
        caption = chart.metadata.get("caption")
        matches = [i for i, b in enumerate(ordered) if caption and caption in b.content]
        # Caption khớp chữ nguồn là mốc ưu tiên để gắn đúng section.
        if matches:
            i = min(matches, key=lambda j: abs(ordered[j].bbox[1] - chart.bbox[3]))
            slot = i + int(ordered[i].bbox[3] <= chart.bbox[1])
        else:
            neighbors = [
                i
                for i, b in enumerate(ordered)
                if b.bbox[2] >= chart.bbox[0] and b.bbox[0] <= chart.bbox[2]
            ]
            below = [i for i in neighbors if ordered[i].bbox[1] >= chart.bbox[1]]
            slot = (
                min(below, key=lambda j: ordered[j].bbox[1])
                if below
                else (neighbors[-1] + 1 if neighbors else len(ordered))
            )
            if columns or not neighbors:
                chart.metadata["ordering_warning"] = (
                    "Approximate insertion on source page; no matching caption."
                )
        # Đưa chart vào khe đã chọn; chữ gốc kể cả label/caption vẫn được giữ.
        slots[slot].append(chart)
    # Tạo danh sách xen kẽ chart và chữ theo thứ tự trang.
    result = []
    # Duyệt từng block chữ và chèn chart ở khe ngay trước nó.
    for i, block in enumerate(ordered):
        # Chèn các chart thuộc khe này theo thứ tự tọa độ đã xác định.
        result.extend(slots[i])
        # Giữ nguyên text block, kể cả khi bbox chồng chart.
        result.append(block)
    # Bổ sung chart có khe cuối trang để không mất hình không có đoạn chữ phía sau.
    return result + slots[len(ordered)]
