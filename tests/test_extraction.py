import io
import shutil

import pytest
from conftest import bar_pdf
from PIL import Image, ImageDraw

from app.schemas.chart import ChartContext, ChartReference
from app.services.chart_detector import DetectedChart, detect
from app.services.chart_extractor import read_bars, read_raster
from app.services.pdf_parser import TextLine, open_pdf, render, text_lines


@pytest.mark.parametrize(
    ("values", "printed"),
    [
        ((25, 50, 75), True),
        ((12, 57, 99), True),
        ((34, 62, 86), False),
    ],
)
def test_reads_simple_bars(values, printed):
    with open_pdf(bar_pdf(values, printed=printed)) as doc:
        page = doc[0]
        lines = text_lines(page)
        [chart] = detect(page, lines)
        result = read_bars(chart, lines)
    assert result.status == "ok"
    assert result.title == "Revenue by quarter"
    assert result.y_axis == "Revenue (USD)"
    assert result.x_axis == "Quarter"
    assert result.unit == "USD"
    assert [point.label for point in result.values] == ["Q1", "Q2", "Q3"]
    assert [point.value for point in result.values] == pytest.approx(values, abs=0.2)
    assert all(p.evidence == ("label" if printed else "axis_estimate") for p in result.values)


def test_does_not_invent_values_without_labels_or_scale(sample_pdf):
    with open_pdf(sample_pdf) as doc:
        page = doc[0]
        lines = text_lines(page)
        [chart] = detect(page, lines)
        no_numbers = [line for line in lines if not line.text.isdecimal()]
        data = read_bars(chart, no_numbers)
    assert data.status == "unreadable"
    assert all(point.value is None for point in data.values)


# Thử cả ảnh thiếu chú giải vì gán Bắc/Nam khi thiếu bằng chứng sẽ trả số liệu sai.
# Đầu vào — Hai nhóm cột, có hoặc thiếu ô màu. Đầu ra — Bốn cặp đúng hoặc unsupported.
@pytest.mark.parametrize("has_legend", (True, False))
def test_grouped_raster_bars_require_a_verified_legend(monkeypatch, has_legend):
    image = Image.new("RGB", (320, 180), "white")
    draw = ImageDraw.Draw(image)
    blue, orange = (20, 90, 180), (250, 120, 10)
    lines = []
    # Dựng màu và tọa độ đã biết để kiểm tra ánh xạ hình học độc lập với lỗi Tesseract.
    for x, top, color, value in [
        (40, 80, blue, "42"),
        (60, 90, orange, "38"),
        (130, 55, blue, "71"),
        (150, 65, orange, "65"),
    ]:
        draw.rectangle((x, top, x + 19, 139), fill=color)
        lines.append(TextLine(value, (x + 6, top - 9, x + 14, top - 2), 7, False))
    lines.extend(
        [
            TextLine("2022", (47, 144, 72, 153), 9, False),
            TextLine("2024", (137, 144, 162, 153), 9, False),
        ]
    )
    if has_legend:
        # Ô màu nằm trước tên chuỗi để pipeline xác định màu nào là Bắc hoặc Nam.
        for name, y, color in [("Bắc", 20, blue), ("Nam", 32, orange)]:
            draw.rectangle((248, y - 2, 266, y + 2), fill=color)
            lines.append(TextLine(name, (270, y - 4, 286, y + 4), 8, False))
    # Cố định chữ OCR để chỉ kiểm tra thuật toán nhóm và ghép chú giải.
    monkeypatch.setattr("app.services.chart_extractor.ocr_chart_labels", lambda *_: lines)
    monkeypatch.setattr("app.services.chart_extractor.ocr_tile", lambda *_: "")
    bbox = (0, 0, 320, 180)
    context = ChartContext(caption="Hình 2. Doanh thu (tỷ đồng)")
    chart = DetectedChart(
        ChartReference(chart_id="test", page=3, bbox=bbox, kind="bar"), bbox, (), context
    )
    png = io.BytesIO()
    image.save(png, format="PNG")
    result = read_raster(chart, png.getvalue(), "vie+eng")
    # Có đủ bằng chứng thì Hình 2 giữ đúng từng chuỗi, thiếu chú giải thì trả values=[].
    if has_legend:
        assert result.status == "ok"
        assert result.display_values() == [
            "2022 (Bắc): 42 tỷ đồng",
            "2022 (Nam): 38 tỷ đồng",
            "2024 (Bắc): 71 tỷ đồng",
            "2024 (Nam): 65 tỷ đồng",
        ]
    else:
        assert result.status == "unsupported"
        assert result.values == []


# Kiểm chứng tích hợp Tesseract cho hai ảnh để phát hiện mất số hoặc đơn vị do lưới.
# Đầu vào — PNG cột, có hoặc thiếu lưới. Đầu ra mong đợi — Bộ 25/50/75 và đơn vị USD.
@pytest.mark.skipif(shutil.which("tesseract") is None, reason="Requires Tesseract")
@pytest.mark.parametrize("grid", [False, True])
def test_ocr_reads_raster_chart(grid):
    with open_pdf(bar_pdf(raster=True, grid=grid)) as doc:
        page = doc[0]
        [chart] = detect(page, text_lines(page))
        result = read_raster(chart, render(page, chart.reference.bbox), "eng")
    assert result.status == "ok"
    assert [point.value for point in result.values] == pytest.approx([25, 50, 75], abs=2)
    assert result.unit == "USD"


def test_vision_validates_values_and_rejects_non_bar_charts():
    import asyncio
    import json

    import httpx

    from app.services.chart_extractor import read_vision
    from app.settings import Settings

    settings = Settings(
        vision_base_url="https://vision.example/v1",
        vision_api_key="test",
        vision_model="vision",
    )

    async def run(result):
        def provider(request):
            assert request.url.path == "/v1/chat/completions"
            assert request.headers["Authorization"] == "Bearer test"
            payload = json.loads(request.content)
            image = payload["messages"][0]["content"][1]["image_url"]["url"]
            assert image.startswith("data:image/png;base64,")
            return httpx.Response(
                200, json={"choices": [{"message": {"content": json.dumps(result)}}]}
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as client:
            return await read_vision(settings, b"fake crop", client)

    bar = asyncio.run(
        run(
            {
                "chart_type": "bar",
                "unit": "USD",
                "values": [{"label": "A", "value": 20}, {"label": "B", "value": None}],
            }
        )
    )
    assert bar.status == "partial"
    assert [point.evidence for point in bar.values] == ["vision", "unreadable"]
    assert bar.values[1].value is None
    non_bar = asyncio.run(run({"chart_type": "other", "values": [{"label": "A", "value": 20}]}))
    assert non_bar.status == "unsupported"
    assert not non_bar.values


def test_unsupported_pdf_or_cross_host_redirect_fails_closed(tmp_path):
    import asyncio
    from uuid import uuid4

    import httpx

    from app.services.file_resolver import ChartError, FileResolver
    from app.settings import Settings

    async def run():
        seen = []

        def handler(request):
            seen.append(request.url.host)
            return httpx.Response(307, headers={"Location": "https://elsewhere.example/file"})

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            follow_redirects=False,
        ) as client:
            settings = Settings(openwebui_url="http://webui.local", cache_path=tmp_path / "test.db")
            with pytest.raises(ChartError, match="could not return"):
                await FileResolver(settings, client).resolve(uuid4(), "Bearer token")
        assert seen == ["webui.local"]

    asyncio.run(run())
