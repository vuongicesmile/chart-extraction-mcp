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


def nested_pdf():
    # Bảng con có lưới độc lập trong ô Details; Region=North thuộc hàng cha.
    out = BytesIO()
    canvas = Canvas(out, pagesize=(600, 600))
    for x in (40, 180, 550):
        canvas.line(x, 200, x, 500)
    for y in (200, 460, 500):
        canvas.line(40, y, 550, y)
    for x, y, text in ((50, 475, "Region"), (190, 475, "Details"), (50, 420, "North")):
        canvas.drawString(x, y, text)
    for x in (210, 350, 510):
        canvas.line(x, 260, x, 410)
    for y in (260, 310, 360, 410):
        canvas.line(210, y, 510, y)
    for y, label, value in (
        (380, "Product", "USD"),
        (330, "Aurora", "417"),
        (280, "Nova", "26.75"),
    ):
        canvas.drawString(220, y, label)
        canvas.drawString(360, y, value)
    canvas.save()
    return out.getvalue()


def test_nested_table_geometry_preserves_parent_and_child():
    from app.services.pdf_tables import read_tables

    # Kiểm PDF thật: không gán số liệu con vào ô dữ liệu cha sau khi chuẩn hóa.
    with pymupdf.open(stream=nested_pdf()) as doc:
        warnings = []
        tables = read_tables(doc[0], doc[0].get_drawings(), warnings)
    assert not warnings and len(tables) == 2
    parent, child = tables
    assert child.parent_table_id == parent.table_id and child.parent_cell == (0, 1)
    assert child.table_path == [parent.table_id, child.table_id]
    assert "Region: North" in child.parent_context
    assert child.headers == ["Product", "USD"]
    assert child.rows == [["Aurora", "417"], ["Nova", "26.75"]]
    assert "417" not in str(parent.rows) and "417" in str(parent.source_rows)
    assert child.table_id in parent.rows[0][1]


def test_nested_parent_selection_and_multilevel_context():
    from app.schemas.document import PDFTable
    from app.services.pdf_tables import link_nested_tables

    # Ba tầng hình học: chọn ô nhỏ nhất làm cha trực tiếp, giữ context từ cả hai tổ tiên.
    with pymupdf.open() as doc:
        page = doc.new_page()
        tables = [
            PDFTable(
                table_id=name,
                page=1,
                header_page=1,
                bbox=box,
                headers=["Region", "Details"],
                rows=[[value, ""]],
            )
            for name, box, value in (
                ("root", (0, 0, 500, 500), "North"),
                ("middle", (100, 100, 400, 400), "Warehouse A"),
                ("leaf", (200, 200, 300, 300), "Aurora"),
                ("separate", (510, 0, 590, 100), "South"),
            )
        ]
        cells = {
            "root": [[(0, 0, 50, 500), (50, 0, 500, 500)]],
            "middle": [[(100, 100, 150, 400), (150, 100, 400, 400)]],
        }
        link_nested_tables(page, tables, cells, [])
    assert tables[2].table_path == ["root", "middle", "leaf"]
    assert "North" in tables[2].parent_context and "Warehouse A" in tables[2].parent_context
    assert tables[3].parent_table_id is None


def test_ambiguous_parent_is_reported_instead_of_guessed():
    from app.schemas.document import PDFTable
    from app.services.pdf_tables import link_nested_tables

    # Hai bảng cha trùng vùng ô là dữ liệu mơ hồ, không được chọn theo thứ tự detector.
    tables = [
        PDFTable(
            table_id=name,
            page=1,
            header_page=1,
            bbox=box,
            headers=["Name", "Data"],
            rows=[["North", ""]],
        )
        for name, box in (
            ("a", (0, 0, 500, 500)),
            ("b", (0, 0, 500, 500)),
            ("child", (100, 100, 200, 200)),
        )
    ]
    cells = {name: [[(0, 0, 50, 500), (50, 0, 500, 500)]] for name in ("a", "b")}
    warnings = []
    with pymupdf.open() as doc:
        link_nested_tables(doc.new_page(), tables, cells, warnings)
    assert tables[2].parent_table_id is None
    assert any("ambiguous parent cell" in warning for warning in warnings)
