import asyncio
from uuid import uuid4

import httpx
import pymupdf
import pytest
from conftest import bar_pdf
from starlette.testclient import TestClient
from test_pie_chart import pie_pdf

from app.main import create_app
from app.schemas.chart import ChartContext, ChartData, DataPoint, Extraction, Source
from app.schemas.document import DocumentBlock
from app.services.chart_service import ChartService
from app.services.document_content import chart_chunks, chart_to_markdown, merge_page_content
from app.services.enrichment import DocumentEnricher
from app.services.file_resolver import ChartError, ResolvedPDF
from app.settings import Settings


def fixture_doc(*, two_on_page=False):
    # Giữ nguyên đường vector của ReportLab khi ghép hai hình lên một trang, thêm trang cột.
    with pymupdf.open() as doc:
        for angles in ((216, 90, 54), (90, 54, 216)):
            with pymupdf.open(stream=pie_pdf(angles), filetype="pdf") as source:
                if two_on_page:
                    if not doc.page_count:
                        page = doc.new_page(width=1280, height=480)
                        x = 0
                    else:
                        x = 640
                    page.show_pdf_page(pymupdf.Rect(x, 0, x + 640, 480), source)
                else:
                    doc.insert_pdf(source)
        with pymupdf.open(stream=bar_pdf(), filetype="pdf") as source:
            doc.insert_pdf(source)
        page = doc.new_page()
        page.insert_text((30, 50), "Figure 4: operating margin by month")
        return ResolvedPDF(uuid4(), "report.pdf", doc.tobytes(), "/authorized/content")


def extraction():
    # Dữ liệu đầu vào có nhãn thiếu, pipe, thập phân dài và số 0 để bắt lỗi làm tròn/đoán nhãn.
    return Extraction(
        chart_id="fig-1",
        question="",
        cached=False,
        display_values=[],
        source=Source(
            file_id=uuid4(),
            source_file="report.pdf",
            page=2,
            bbox=(0, 0, 50, 50),
            url="/report#page=2",
        ),
        context=ChartContext(),
        chart=ChartData(
            method="vector",
            status="partial",
            unit="USD",
            values=[
                DataPoint(label="Q|1", value=1.2345678901234567, evidence="label"),
                DataPoint(label="Q2", series="North", value=0, evidence="axis_estimate"),
                DataPoint(label="", value=None, evidence="unreadable"),
            ],
            warnings=["Missing label."],
        ),
    )


def test_serialize_and_split_without_losing_evidence():
    item = extraction()
    result = chart_to_markdown(item)
    assert "### Chart: fig-1" in result and "- Caption:" not in result
    assert r"Q\|1" in result and "1.2345678901234567 USD" in result
    assert "| Q2 | North |  | ≈0.0 USD | axis_estimate |" in result
    assert "|  |  |  | unknown | unreadable |" in result
    assert len(chart_chunks(item, 10000)) == 1
    parts = chart_chunks(item, 15)
    assert len(parts) == 3 and all(
        "Unit: USD" in part and "Missing label." in part for part in parts
    )
    assert all(
        part.count("### Chart:") == 1 and len(part.splitlines()[-1].split("|")) >= 6
        for part in parts
    )


def test_merge_preserves_columns_caption_and_overlapping_text():
    def block(name, x, y, *, chart=False, caption=None):
        return DocumentBlock(
            block_id=name,
            block_type="chart" if chart else "text",
            page=1,
            bbox=(x, y, x + 25, y + 8),
            content=name,
            metadata={"caption": caption} if caption else {},
        )

    # Luồng loader đi hết cột trái rồi sang phải. Hai cột cùng cao độ không được xáo theo Y.
    texts = [
        block("A", 0, 5),
        block("caption A", 0, 40),
        block("B", 80, 5),
        block("B tail", 80, 50),
    ]
    chart = block("figure", 0, 40, chart=True, caption="caption A")
    result = merge_page_content(texts, [chart, chart, block("no anchor", 160, 20, chart=True)])
    assert [b.block_id for b in result] == ["A", "figure", "caption A", "B", "B tail", "no anchor"]
    assert "ordering_warning" in result[-1].metadata
    assert [b.content for b in merge_page_content(texts[:2][::-1], [])] == ["A", "caption A"]


def test_batch_multiple_charts_open_once_cache_and_coverage(tmp_path, monkeypatch):
    import app.services.enrichment as batch

    real = batch.open_pdf
    opens = []

    def counted(content):
        opens.append(1)
        return real(content)

    monkeypatch.setattr(batch, "open_pdf", counted)
    doc = fixture_doc(two_on_page=True)

    async def run():
        async with httpx.AsyncClient() as http:
            engine = ChartService(Settings(cache_path=tmp_path / "cache"), http)
            engine.cache.initialize()
            service = DocumentEnricher(engine)
            cold = await service.extract_all_charts(doc)
            warm = await service.extract_all_charts(doc)
            assert [c.source.page for c in cold.charts] == [1, 1, 2, 3]
            assert [c.chart.largest_slice for c in cold.charts[:2]] == ["blue", "green"]
            assert len({c.chart_id for c in cold.charts}) == 4
            assert cold.charts[-1].chart.status == "unsupported" and not cold.complete
            assert "Values: unknown." in cold.blocks[-2].content or any(
                "Values: unknown." in b.content for b in cold.blocks if b.page == 3
            )
            assert warm.processed_pages == warm.total_pages == 3
            assert cold.total_detected_charts == 4 and warm.cache_hits == 3
            assert cold.fallback_counts == {"vision": 0, "ocr": 0}
            assert len(opens) == 2
            engine.settings.chart_max_pages = 1
            engine.settings.chart_max_charts = 1
            limited = await service.extract_all_charts(doc)
            assert not limited.complete and len(limited.warnings) == 2
            assert (
                limited.processed_pages == len(limited.charts) == 1
                and limited.total_detected_charts == 2
            )
            only = await service.extract_all_charts(doc, start_page=2, end_page=2)
            assert [c.source.page for c in only.charts] == [2] and not only.complete
            with pytest.raises(ChartError):
                await service.extract_all_charts(doc, start_page=0)

    asyncio.run(run())


def test_failed_chart_does_not_hide_following_charts(tmp_path, monkeypatch):
    async def run():
        async with httpx.AsyncClient() as http:
            engine = ChartService(Settings(chart_cache_enabled=False), http)
            original = engine.extract_detected_chart

            async def fail_first(document, chart, lines, **kwargs):
                if chart.reference.page == 1:
                    raise RuntimeError("sensitive PDF content")
                return await original(document, chart, lines, **kwargs)

            monkeypatch.setattr(engine, "extract_detected_chart", fail_first)
            result = await DocumentEnricher(engine).extract_all_charts(fixture_doc())
            assert [c.chart.status for c in result.charts] == [
                "unreadable",
                "ok",
                "ok",
                "unsupported",
            ]
            assert result.failed_charts == 2 and not result.complete
            assert "sensitive PDF content" not in result.model_dump_json()

    asyncio.run(run())


def test_ingestion_contract_auth_size_and_disabled(tmp_path):
    doc = fixture_doc()
    route = f"/ingestion/v1/files/{doc.file_id}"
    # Khóa sai, UUID, byte quá mức và cờ tắt không cho đọc cache hay gọi Vision.
    settings = Settings(
        chart_ingestion_key="internal",
        chart_enrichment_enabled=True,
        cache_path=tmp_path / "cache",
        allowed_hosts="testserver",
        max_pdf_bytes=1024,
    )
    headers = {"Authorization": "Bearer internal"}
    with TestClient(create_app(settings)) as client:
        assert client.post(route, content=b"fake").status_code == 401
        assert client.post(route, headers=headers, content=doc.content).status_code == 413
        assert client.post(route, headers=headers, content=b"fake").status_code == 422
        assert client.post(route + "?chunk_size=-1", headers=headers).status_code == 400
        settings.max_pdf_bytes = 1_000_000
        result = client.post(route, headers=headers, content=doc.content)
        assert result.status_code == 200 and result.json()["total_detected_charts"] == 4
        assert client.get(route, headers=headers).status_code == 405
    settings.chart_enrichment_enabled = False
    with TestClient(create_app(settings)) as client:
        assert client.post(route, headers=headers, content=doc.content).status_code == 404


@pytest.mark.parametrize("enabled", [False, True])
def test_batch_vision_requires_opt_in_and_sends_only_crop(monkeypatch, enabled):
    import io

    from PIL import Image

    from app.services import chart_service

    # Ảnh đồng màu cạnh caption là ứng viên chưa phân loại; mock OCR không đọc được.
    # Cả hai lần đều có cấu hình Vision, chỉ lần bật cờ ingest mới được gửi ảnh cắt.
    image = io.BytesIO()
    Image.new("RGB", (180, 140), "navy").save(image, format="PNG")
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=600, height=700)
        page.insert_image((40, 100, 220, 240), stream=image.getvalue())
        page.insert_text((40, 260), "Figure 1: distribution")
        document = ResolvedPDF(uuid4(), "chart.pdf", pdf.tobytes(), "/content")
    monkeypatch.setattr(
        chart_service, "read_raster", lambda *a, **kw: ChartData(status="unreadable", method="ocr")
    )
    crops = []

    async def mock_vision(settings, png, http):
        with Image.open(io.BytesIO(png)) as im:
            crops.append(im.size)
        return ChartData(
            status="partial", method="vision", chart_type="pie", unit="%", largest_slice="blue"
        )

    monkeypatch.setattr(chart_service, "read_vision", mock_vision)

    async def run():
        async with httpx.AsyncClient() as http:
            engine = ChartService(
                Settings(
                    chart_cache_enabled=False,
                    vision_model="mock",
                    vision_base_url="http://invalid.test",
                    vision_api_key="fixture",
                    chart_vision_fallback_enabled=enabled,
                ),
                http,
            )
            result = await DocumentEnricher(engine).extract_all_charts(document)
            assert result.fallback_counts == {"ocr": 1, "vision": int(enabled)}
            assert [c.chart.method for c in result.charts] == ["vision" if enabled else "ocr"]

    asyncio.run(run())
    assert crops == ([(540, 420)] if enabled else [])


def test_detection_error_retains_original_page_text(monkeypatch):
    import app.services.enrichment as batch

    # Giả lập lỗi đọc drawings sau khi loader đã đọc chữ, trang đầu vẫn đủ text trong block.
    original = batch.detect

    def detect(page, *args, **kwargs):
        if page.number == 0:
            raise RuntimeError
        return original(page, *args, **kwargs)

    monkeypatch.setattr(batch, "detect", detect)

    async def run():
        async with httpx.AsyncClient() as http:
            engine = ChartService(Settings(chart_cache_enabled=False), http)
            result = await DocumentEnricher(engine).extract_all_charts(fixture_doc())
            assert not result.complete and any("detection failed" in w for w in result.warnings)
            assert any(b.page == 1 and "Synthetic pie chart" in b.content for b in result.blocks)
            assert any(c.source.page == 2 and c.chart.status == "ok" for c in result.charts)

    asyncio.run(run())
