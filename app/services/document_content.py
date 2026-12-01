import json
from collections import defaultdict

from app.schemas.chart import Extraction
from app.schemas.document import DocumentBlock
from app.services.chart_service import EXTRACTOR_VERSION

# Tăng khi thứ tự, nội dung hoặc ranh giới chunk thay đổi để backend làm mới index.
ENRICHMENT_VERSION = f"{EXTRACTOR_VERSION}.1"


def chart_chunks(item: Extraction, budget: int) -> list[str]:
    # Mỗi nhóm hàng mang lại tiêu đề, nguồn, đơn vị và mức chắc chắn khi truy xuất riêng lẻ.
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
        if value is not None:
            header.append(f"- {key}: {value}")
    header.extend(f"- Warning: {warning}" for warning in chart.warnings)
    prefix = "\n".join(header)
    if not chart.values:
        return [prefix + "\nValues: unknown."]
    # repr/str(float) bảo toàn giá trị trong schema. Tránh làm tròn như chuỗi hiển thị MCP.
    rows = []
    for point in chart.values:
        value = "unknown" if point.value is None else str(point.value)
        if point.value is not None:
            if point.evidence in ("axis_estimate", "sector_estimate"):
                value = "≈" + value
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
    chunks = []
    current = prefix
    for row in rows:
        if current != prefix and len(current) + len(row) + 1 > budget:
            chunks.append(current)
            current = prefix
        current += "\n" + row
    return [*chunks, current]


def chart_to_markdown(extraction: Extraction) -> str:
    # Một bảng cho toàn hình, kể cả khi index sẽ chia bảng thành nhiều phần.
    return chart_chunks(extraction, 2**63)[0]


def chart_block(item: Extraction, budget: int) -> DocumentBlock:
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
    chunks = chart_chunks(item, budget)
    # Một hàng hoặc tiêu đề quá dài vẫn phải đi cùng bằng chứng, báo rõ phần vượt ngân sách.
    if any(len(chunk) > budget for chunk in chunks):
        meta["chunk_size_warning"] = (
            "One row plus required chart context exceeds the character budget."
        )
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
    bands = sorted(text, key=lambda block: block.bbox[1])
    active = []
    columns = False
    for block in bands:
        active = [other for other in active if other.bbox[3] > block.bbox[1]]
        if any(
            other.bbox[2] + 8 < block.bbox[0] or block.bbox[2] + 8 < other.bbox[0]
            for other in active
        ):
            columns = True
            break
        active.append(block)
    ordered = text if columns else sorted(text, key=lambda b: (b.bbox[1], b.bbox[0]))
    slots = defaultdict(list)
    seen = set()
    for chart in sorted(charts, key=lambda b: (b.bbox[1], b.bbox[0])):
        if chart.block_id in seen:
            continue
        seen.add(chart.block_id)
        # Caption khớp và gần nhất ưu tiên hơn tọa độ chung, kể cả caption nằm phía trên hình.
        caption = chart.metadata.get("caption")
        matches = [i for i, b in enumerate(ordered) if caption and caption in b.content]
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
        slots[slot].append(chart)
    result = []
    for i, block in enumerate(ordered):
        result.extend(slots[i])
        result.append(block)
    return result + slots[len(ordered)]
