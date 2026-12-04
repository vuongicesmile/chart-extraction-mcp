import importlib.util
from pathlib import Path


def table_tools(tmp_path):
    # Nạp đúng adapter nằm trong patch pin Open WebUI, không cần checkout hoặc cài WebUI.
    patch = Path(__file__).resolve().parents[1] / "integration" / "openwebui-v0.13.4.patch"
    lines = patch.read_text().splitlines(keepends=True)
    start = next(
        i
        for i, line in enumerate(lines)
        if line.rstrip() == "+++ b/backend/open_webui/retrieval/table_chunks.py"
    )
    code = []
    for line in lines[start + 1 :]:
        if line.startswith("diff --git "):
            break
        if line.startswith("+") and not line.startswith("+++"):
            code.append(line[1:])
    source = tmp_path / "table_chunks.py"
    source.write_text("".join(code))
    spec = importlib.util.spec_from_file_location("openwebui_table_chunks", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_markdown_tables_keep_context_in_every_chunk_and_skip_code(tmp_path):
    module = table_tools(tmp_path)
    header = "| Product | Units in stock | Unit price (USD) |"
    target = "| Aurora telescope | 417 | 26.75 |"
    rows = [f"| Standard {i} | 20 | 1.50 |" for i in range(18)] + [target]
    table = "\n".join([header, "|---|---|---|", *rows])
    source = "```md\n" + table + "\n```\n" + table
    tables = list(module.markdown_tables(source, 240))
    assert len(tables) == 1
    _, _, chunks, meta = tables[0]
    assert meta["content_type"] == "table" and len(chunks) > 1
    assert all(header in chunk and "|---|---|---|" in chunk for chunk in chunks)
    assert sum(target in chunk for chunk in chunks) == 1


def test_pdf_table_header_and_rows_share_every_indexed_chunk(tmp_path):
    module = table_tools(tmp_path)
    header = ["Product", "Units in stock", "Unit price (USD)"]
    rows = [[f"Standard {i}", str(i), f"{i}.50"] for i in range(18)] + [
        ["Aurora telescope", "417", "26.75"]
    ]
    table = {
        "table_id": "p1-table-1",
        "page": 1,
        "bbox": [0, 1, 4, 5],
        "headers": header,
        "rows": rows,
    }
    _, _, content, chunks, metadata = module.native_table("", table, 240)
    assert len(chunks) > 1 and header[0] in content
    assert all("| Product | Units in stock | Unit price (USD) |" in chunk for chunk in chunks)
    assert sum("Aurora telescope" in chunk for chunk in chunks) == 1
    assert metadata["header_page"] == 1
    _, _, _, continued, meta = module.native_table(
        "Aurora telescope 417 26.75", {**table, "page": 2, "header_page": 1}, 240
    )
    assert all("| Product | Units in stock | Unit price (USD) |" in chunk for chunk in continued)
    assert meta["page_number"] == 2 and meta["header_page"] == 1


def test_table_context_repeated_with_every_row(tmp_path):
    module = table_tools(tmp_path)
    context = {
        "heading": "2025 Inventory",
        "caption": "Table 1. Stock",
        "before": "Values exclude returned goods.",
        "after": "Prices exclude tax.",
    }
    table = {
        "table_id": "p1-table-1",
        "page": 1,
        "header_page": 1,
        "bbox": [0, 0, 20, 20],
        "headers": ["Item", "USD"],
        "rows": [["A", "25"], ["B", "50"]],
        "context": context,
    }
    # Ngân sách nhỏ buộc chia hàng. Mỗi phần phải mang đầy đủ điều kiện loại trừ và đơn vị.
    _, _, _, chunks, meta = module.native_table("Item USD A 25 B 50", table, 60)
    assert len(chunks) == 2
    assert all(all(value in chunk for value in context.values()) for chunk in chunks)
    assert meta["caption"] == context["caption"]
    assert "chunk_size_warning" in meta


def test_nested_chunks_repeat_parent_context_without_flattening(tmp_path):
    import pymupdf
    from test_tables import nested_pdf

    from app.services.pdf_tables import read_tables

    module = table_tools(tmp_path)
    with pymupdf.open(stream=nested_pdf()) as doc:
        tables = read_tables(doc[0], doc[0].get_drawings(), [])
        text = doc[0].get_text()
    parent, child = tables
    # Bảng cha khớp bằng source_rows nhưng chỉ serialize tham chiếu con.
    left, right, content, _, _ = module.native_table(text, parent.model_dump(), 80)
    assert right > left and "417" not in content
    _, _, _, chunks, meta = module.native_table(text, child.model_dump(), 80)
    assert len(chunks) == 2
    assert all("Region: North" in chunk and "| Product | USD |" in chunk for chunk in chunks)
    assert sum("417" in chunk for chunk in chunks) == 1
    assert meta["parent_table_id"] == parent.table_id
