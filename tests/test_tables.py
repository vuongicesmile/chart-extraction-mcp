from io import BytesIO

import pymupdf
from reportlab.lib import colors
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Table, TableStyle


def inventory_pdf():
    # PDF có bảng dài để hàng cuối chắc chắn rơi khỏi chunk chứa đơn vị của các cột.
    out = BytesIO()
    canvas = Canvas(out, pagesize=(560, 650))
    canvas.drawString(45, 610, "Warehouse inventory from ledger.")
    rows = [["Product", "Units in stock", "Unit price (USD)"]]
    rows.extend([[f"Standard item {i}", str(30 + i), f"{i}.50"] for i in range(1, 19)])
    rows.append(["Aurora telescope", "417", "26.75"])
    table = Table(rows, colWidths=[160, 125, 135], rowHeights=22)
    table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 1, colors.black)]))
    table.wrapOn(canvas, 500, 600)
    table.drawOn(canvas, 45, 135)
    canvas.drawString(45, 90, "Closing note outside inventory.")
    canvas.save()
    return out.getvalue()


def test_native_table_matrix_preserves_headers_and_cell_order():
    from app.services.pdf_tables import read_tables

    # Cùng fixture với live test: đối chiếu các chuỗi số gốc trước khi render Markdown.
    with pymupdf.open(stream=inventory_pdf()) as pdf:
        page = pdf[0]
        warnings = []
        (table,) = read_tables(page, page.get_drawings(), warnings)
        assert not warnings and table.headers == ["Product", "Units in stock", "Unit price (USD)"]
        assert table.rows[-1] == ["Aurora telescope", "417", "26.75"]
        assert len(table.rows) == 19 and table.table_id == "p1-table-1"


def test_header_crosses_page_only_with_continuation_and_matching_columns():
    from app.services.pdf_tables import read_tables

    # Dấu “continued” đúng tỉ lệ cột của trang 1 cho phép lặp header trên trang 2.
    # Bảng ở trang 3 không mang dấu nối; không được dùng số liệu làm tên cột.
    out = BytesIO()
    canvas = Canvas(out, pagesize=(560, 650))
    for i in range(3):
        rows = (
            [["Product", "Stock", "USD"], ["Orion", "50", "15"]]
            if i == 0
            else [["Aurora", "417", "26.75"], ["Nova", "", "15.75"]]
        )
        if i == 1:
            canvas.drawString(45, 605, "Inventory (continued)")
        table = Table(rows, colWidths=[120, 100, 80], rowHeights=20)
        table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 1, colors.black)]))
        table.wrapOn(canvas, 500, 500)
        table.drawOn(canvas, 45, 35 if i == 0 else 550)
        canvas.showPage()
    canvas.save()
    tails, warnings, results = [], [], []
    with pymupdf.open(stream=out.getvalue()) as doc:
        for page in doc:
            results.extend(read_tables(page, page.get_drawings(), warnings, tails))
    assert len(results) == 2 and results[1].header_page == 1 and results[1].page == 2
    assert results[1].headers == ["Product", "Stock", "USD"]
    assert results[1].rows == [["Aurora", "417", "26.75"], ["Nova", "", "15.75"]]
    assert any("p3-table" in warning for warning in warnings)
