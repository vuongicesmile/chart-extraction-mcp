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


# Đầu vào: hàng ô dạng chữ/None. Đầu ra: bool cho biết hàng có vẻ chứa số liệu.
def data_like(row):
    # Số lượng/giá là dấu hiệu của hàng dữ liệu; năm vẫn có thể là tên cột.
    return any(
        re.fullmatch(r"[+-]?[\d,.]+%?", (v or "").strip())
        and not re.fullmatch(r"(?:19|20)\d{2}", (v or "").strip())
        for v in row
    )


# Đầu vào: trang đang mở, nét vector, danh sách cảnh báo và trạng thái trang trước.
# Đầu ra: list[PDFTable]; warnings/tails được cập nhật tại chỗ cho lần quét trang kế.
def read_tables(page, drawings, warnings, tails=None):
    """Đọc ô theo hình học khi trang PDF còn mở và đang giữ khóa MuPDF."""
    # Tích lũy bảng hợp lệ riêng trên trang này, không dùng chung giữa tài liệu.
    result = []
    # Giữ tọa độ ô dữ liệu để xác minh bảng con nằm trong ô nào.
    cell_boxes = {}
    # Chụp trạng thái bảng cuối trang trước trước khi chuẩn bị trạng thái trang hiện tại.
    previous = list(tails or [])
    # Caller batch truyền list để theo dõi nối trang; caller độc lập có thể bỏ qua.
    if tails is not None:
        # Xóa trạng thái cũ để không nối nhầm qua một trang không có bảng.
        tails.clear()
    # Không có nét vector thì detector lines_strict không có bằng chứng tạo ô.
    if not drawings:
        # Trả các bảng đã đọc được; bảng bị bỏ qua vẫn còn chữ gốc trong loader.
        return result
    # Dùng cùng lớp dòng chữ với chart để liên kết heading/caption/đơn vị.
    lines = text_lines(page)
    captions = re.compile(r"^(?:table|bảng)\s*(?:\d+)?", re.IGNORECASE)
    # Đổi số trang nội bộ bắt đầu từ 0 sang số trang nguồn bắt đầu từ 1.
    number = page.number + 1
    # Giới hạn độ phức tạp trước khi gọi detector để tránh chi phí hình học quá lớn.
    if len(drawings) > 4000:
        warnings.append(f"Page {number}: table detection skipped at graphics limit.")
        # Trả các bảng đã đọc được; bảng bị bỏ qua vẫn còn chữ gốc trong loader.
        return result
    for index, table in enumerate(
        page.find_tables(strategy="lines_strict", paths=drawings).tables, 1
    ):
        # Bỏ vùng một cột hoặc không có hàng, tránh coi khung trang trí là bảng dữ liệu.
        if table.col_count < 2 or table.row_count < 1:
            continue
        # ID xác định theo trang và thứ tự detector để manifest liên kết được từng bảng.
        table_id = f"p{number}-table-{index}"
        # Giới hạn trước khi sao chép toàn bộ ô. Caller vẫn giữ chữ loader khi gặp bảng quá lớn.
        if table.row_count * table.col_count > 10000:
            warnings.append(f"{table_id}: table exceeds 10000 cells; retained loader text.")
            continue
        # Chuyển vùng ô đã phát hiện thành ma trận chữ, chưa ép số hoặc đoán tên cột.
        cells = table.extract()
        # PyMuPDF phân biệt header bên ngoài lưới và hàng đầu trong lưới.
        # Giữ ô trống đúng vị trí để số ở cột kế bên không bị dịch sang trái.
        # Header ngoài lưới lấy từ PyMuPDF; header trong lưới lấy hàng đầu.
        headers = table.header.names if table.header.external else cells[0]
        # Header ngoài lưới không tiêu thụ hàng dữ liệu đầu tiên.
        rows = cells if table.header.external else cells[1:]
        # Mặc định tên cột nằm cùng trang; chỉ đổi khi đủ bằng chứng bảng nối trang.
        header_page = number
        # Chuẩn hóa vùng bảng để so vị trí và lấy context lân cận.
        box = pymupdf.Rect(table.bbox)
        # Biên cột dùng kiểm tra hai phần bảng có cùng bố cục, không chỉ cùng số cột.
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
        # Chỉ tìm tín hiệu tiếp nối trong dải chữ ngay trên bảng.
        above = pymupdf.Rect(box.x0, max(0, box.y0 - 65), box.x1, box.y0)
        # Bảng phải gần đầu trang và có chữ tiếp nối rõ ràng trước khi mượn header.
        continued = box.y0 < 120 and _CONTINUED.search(page.get_textbox(above))
        # Chỉ nối khi có đúng một bảng trang trước thỏa biên cột.
        if continued and len(candidates) == 1:
            # Lấy bảng nguồn duy nhất để truy lại header và ngữ cảnh.
            prior = candidates[0]
            # Nếu trang mới in lại tên cột, bỏ hàng đó khỏi dữ liệu.
            if cells[0] == prior.headers:
                # Giữ header hiện tại và phần dữ liệu sau nó.
                headers, rows = cells[0], cells[1:]
            # Nếu đầu trang là hàng số liệu thì giữ hàng đó và mượn tên cột trang trước.
            elif data_like(cells[0]):
                # Giữ nguyên hàng đầu của trang tiếp nối khi header nằm ở trang trước.
                headers, header_page, rows = prior.headers, prior.header_page, cells
            else:
                # Không có header lặp hoặc hàng đầu có dấu hiệu dữ liệu thì không đoán tên cột.
                warnings.append(f"{table_id}: continuation header unclear; retained loader text.")
                continue
        # Bảng không có dữ liệu thực không cần tạo chunk rỗng.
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
        # Ánh xạ hàng dữ liệu về hình học; trang nối không header giữ cả hàng đầu.
        offset = 0 if table.header.external or header_page != number else 1
        cell_boxes[table_id] = [row.cells for row in table.rows[offset:]]
        # Header ngoài lưới phải được tính vào vùng nguồn của bảng hiện tại.
        if table.header.external and header_page == number:
            # Mở rộng bbox để nguồn bao gồm cả tên cột, không chỉ thân bảng.
            box |= pymupdf.Rect(table.header.bbox)
        # Ghi chú đơn vị thường ngắn như "Đơn vị: triệu đồng", vẫn cần lặp vào chunk.
        context = context_for(tuple(box), lines, captions, min_prose_length=1)
        if header_page != number:
            # Bảng nối trang giữ điều kiện/đơn vị của phần đầu, phần hiện tại bổ sung chú thích.
            context = prior.context.model_copy(
                update={k: v for k, v in context.model_dump().items() if v}
            )
        # Đóng gói bảng đã xác thực; giữ chuỗi và vị trí ô để serialization không lệch cột.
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
        # Chỉ bảng sát cuối trang mới là ứng viên nối sang trang kế tiếp.
        if tails is not None and page.rect.height - box.y1 < 110:
            # Lưu bản sao tên cột/context trong phạm vi PDF này, không lưu trạng thái toàn cục.
            tails.append(TableTail(number, header_page, list(headers), edges, context))
    # Liên kết sau khi đã có tất cả bảng, không phụ thuộc thứ tự detector trả về.
    link_nested_tables(page, result, cell_boxes, warnings)
    return result


def link_nested_tables(page, tables, cell_boxes, warnings):
    """Input: bảng + bbox ô; output: cập nhật quan hệ/rows, giữ source_rows để khớp loader."""
    # So sánh vùng thật, không suy đoán quan hệ từ cùng caption hoặc tên cột.
    by_id = {table.table_id: table for table in tables}
    for child in tables:
        candidates = []
        box = pymupdf.Rect(child.bbox)
        for parent in tables:
            if parent is child or pymupdf.Rect(parent.bbox).get_area() <= box.get_area():
                continue
            for row, cells in enumerate(cell_boxes.get(parent.table_id, [])):
                for column, cell in enumerate(cells):
                    # Chỉ liên kết ô chứa trọn bbox con; hai bảng cạnh nhau không phải bảng lồng.
                    if cell and pymupdf.Rect(cell).contains(box):
                        candidates.append((pymupdf.Rect(cell).get_area(), parent, row, column))
        if not candidates:
            continue
        candidates.sort(key=lambda entry: entry[0])
        if len(candidates) > 1 and candidates[0][0] == candidates[1][0]:
            warnings.append(f"{child.table_id}: ambiguous parent cell; nesting not inferred.")
            continue
        # Ô nhỏ nhất là cha trực tiếp, hỗ trợ bảng có nhiều tầng lồng nhau.
        _, parent, row, column = candidates[0]
        child.parent_table_id, child.parent_cell = parent.table_id, (row, column)

    # Chỉ lấy chữ ngoài bbox con trong ô cha để số liệu con không bị index thành dữ liệu cha.
    words = page.get_text("words", sort=True)
    for parent in tables:
        children = [child for child in tables if child.parent_table_id == parent.table_id]
        if not children:
            continue
        parent.source_rows = [list(row) for row in parent.rows]
        for row, column in {child.parent_cell for child in children}:
            nested = [child for child in children if child.parent_cell == (row, column)]
            cell = pymupdf.Rect(cell_boxes[parent.table_id][row][column])
            outside = []
            for word in words:
                center = (
                    pymupdf.Rect(word[:4]).tl
                    + (pymupdf.Rect(word[:4]).br - pymupdf.Rect(word[:4]).tl) / 2
                )
                if cell.contains(center) and not any(
                    pymupdf.Rect(c.bbox).contains(center) for c in nested
                ):
                    outside.append(word[4])
            # Giữ ghi chú trong ô và tham chiếu ID thay vì nhúng lại toàn bộ số liệu con.
            parent.rows[row][column] = " ".join(outside + [f"[Table {c.table_id}]" for c in nested])

    for child in tables:
        chain = [child]
        while chain[-1].parent_table_id:
            chain.append(by_id[chain[-1].parent_table_id])
        child.table_path = [table.table_id for table in reversed(chain)]
        context = []
        for descendant, parent in reversed(list(zip(chain, chain[1:], strict=False))):
            row, column = descendant.parent_cell
            # Lặp cả context tài liệu và các ô cùng hàng cha, trừ ô đang chứa bảng con.
            context.extend(
                f"Parent {key}: {value}"
                for key, value in parent.context.model_dump().items()
                if value
            )
            context.append(
                f"Parent table {parent.table_id}, row {row + 1}, column {parent.headers[column]}"
            )
            context.extend(
                f"{header}: {value}"
                for i, (header, value) in enumerate(
                    zip(parent.headers, parent.rows[row], strict=True)
                )
                if i != column
            )
        child.parent_context = "\n".join(context)
