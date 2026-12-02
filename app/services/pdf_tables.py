import re
from dataclasses import dataclass

import pymupdf

from app.schemas.chart import ChartContext
from app.schemas.document import PDFTable
from app.services.context_linker import context_for
from app.services.pdf_parser import text_lines


@dataclass
class TableTail:
    # Trạng thái riêng một PDF, chỉ giữ chữ và tọa độ của bảng sát cuối trang trước.
    page: int
    header_page: int
    headers: list[str]
    edges: tuple[float, ...]
    context: ChartContext


_CONTINUED = re.compile(r"\b(?:continued|tiếp theo|tiếp tục)\b", re.IGNORECASE)


def data_like(row):
    # Số lượng/giá là dấu hiệu của hàng dữ liệu; năm vẫn có thể là tên cột.
    return any(
        re.fullmatch(r"[+-]?[\d,.]+%?", (v or "").strip())
        and not re.fullmatch(r"(?:19|20)\d{2}", (v or "").strip())
        for v in row
    )


def read_tables(page, drawings, warnings, tails=None):
    """Đọc ô theo hình học khi trang PDF còn mở và đang giữ khóa MuPDF."""
    result = []
    previous = list(tails or [])
    if tails is not None:
        tails.clear()
    if not drawings:
        return result
    lines = text_lines(page)
    captions = re.compile(r"^(?:table|bảng)\s*(?:\d+)?", re.IGNORECASE)
    number = page.number + 1
    if len(drawings) > 4000:
        warnings.append(f"Page {number}: table detection skipped at graphics limit.")
        return result
    for index, table in enumerate(
        page.find_tables(strategy="lines_strict", paths=drawings).tables, 1
    ):
        if table.col_count < 2 or table.row_count < 1:
            continue
        table_id = f"p{number}-table-{index}"
        # Giới hạn trước khi sao chép toàn bộ ô. Caller vẫn giữ chữ loader khi gặp bảng quá lớn.
        if table.row_count * table.col_count > 10000:
            warnings.append(f"{table_id}: table exceeds 10000 cells; retained loader text.")
            continue
        cells = table.extract()
        # PyMuPDF phân biệt header bên ngoài lưới và hàng đầu trong lưới.
        # Giữ ô trống đúng vị trí để số ở cột kế bên không bị dịch sang trái.
        headers = table.header.names if table.header.external else cells[0]
        rows = cells if table.header.external else cells[1:]
        header_page = number
        box = pymupdf.Rect(table.bbox)
        edges = (box.x0, *(cell[2] for cell in table.rows[0].cells if cell))
        # Chỉ nối bảng khi trang kế có dấu “continued/tiếp theo”, biên cột trùng và
        # hai bảng gần mép phân trang. Hai bảng độc lập cùng số cột không đủ bằng chứng.
        candidates = [
            t
            for t in previous
            if t.page == number - 1
            and len(t.edges) == len(edges)
            and len(edges) == table.col_count + 1
            and all(abs(a - b) <= 2 for a, b in zip(t.edges, edges, strict=True))
        ]
        above = pymupdf.Rect(box.x0, max(0, box.y0 - 65), box.x1, box.y0)
        continued = box.y0 < 120 and _CONTINUED.search(page.get_textbox(above))
        if continued and len(candidates) == 1:
            prior = candidates[0]
            if cells[0] == prior.headers:
                headers, rows = cells[0], cells[1:]
            elif data_like(cells[0]):
                # Giữ nguyên hàng đầu của trang tiếp nối khi header nằm ở trang trước.
                headers, header_page, rows = prior.headers, prior.header_page, cells
            else:
                # Không có header lặp hoặc hàng đầu có dấu hiệu dữ liệu thì không đoán tên cột.
                warnings.append(f"{table_id}: continuation header unclear; retained loader text.")
                continue
        if not rows or not any(any(cell for cell in row) for row in rows):
            continue
        if not all(h and h.strip() for h in headers) or not any(
            ch.isalpha() for h in headers for ch in h
        ):
            warnings.append(f"{table_id}: column header unclear; retained loader text.")
            continue
        if header_page == number and data_like(headers):
            # Dòng bắt đầu bằng dữ liệu như “Aurora | 417 | 26.75” không được dùng làm tên cột.
            warnings.append(f"{table_id}: first row resembles data; retained loader text.")
            continue
        if table.header.external and header_page == number:
            box |= pymupdf.Rect(table.header.bbox)
        # Ghi chú đơn vị thường ngắn như "Đơn vị: triệu đồng", vẫn cần lặp vào chunk.
        context = context_for(tuple(box), lines, captions, min_prose_length=1)
        if header_page != number:
            # Bảng nối trang giữ điều kiện/đơn vị của phần đầu, phần hiện tại bổ sung chú thích.
            context = prior.context.model_copy(
                update={k: v for k, v in context.model_dump().items() if v}
            )
        result.append(
            PDFTable(
                table_id=table_id,
                page=number,
                bbox=tuple(box),
                context=context,
                headers=headers,
                header_page=header_page,
                rows=[[v or "" for v in row] for row in rows],
            )
        )
        if tails is not None and page.rect.height - box.y1 < 110:
            tails.append(TableTail(number, header_page, list(headers), edges, context))
    return result
