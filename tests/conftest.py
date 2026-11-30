import pymupdf
import pytest


# Thay đổi — Thêm số hình và lưới để dựng ca nhầm số trang và đứt cột khi OCR.
# Đầu vào — figure=2 hoặc grid=True. Đầu ra — Byte PDF có caption hoặc lưới tương ứng.
def bar_pdf(
    values=(25, 50, 75), *, printed=True, raster=False, empty_first=False, figure=1, grid=False
):
    with pymupdf.open() as doc:
        if empty_first:
            doc.new_page().insert_text((40, 50), "Cover page")
        page = doc.new_page(width=620, height=530)
        page.insert_text((100, 68), "1. Quarterly revenue", fontsize=18, fontname="hebo")
        page.insert_text((100, 102), "Revenue includes sales from all three domestic regions.")
        page.insert_text((216, 168), "Revenue by quarter", fontsize=16)
        page.draw_line((170, 198), (170, 360))
        page.draw_line((170, 360), (442, 360))
        # Bỏ đơn vị ở trục trong ca có lưới để kiểm tra fallback từ caption.
        if not grid:
            page.insert_text((114, 320), "Revenue (USD)", rotate=90)
        for tick in (0, 25, 50, 75, 100):
            page.insert_text((142, 364 - tick * 1.6), str(tick), fontsize=9)
        for index, value in enumerate(values):
            middle = 220 + index * 87
            top = 360 - value * 1.6
            page.draw_rect((middle - 18, top, middle + 18, 360), fill=(0.13, 0.36, 0.69))
            page.insert_text((middle - 7, 378), f"Q{index + 1}", fontsize=12)
            if printed:
                page.insert_text((middle - 6, top - 6), str(value), fontsize=12)
            if grid:
                # Chèn dải mỏng trong cột để mô phỏng đường lưới cắt đứt màu của cột.
                for y in range(216, 359, 16):
                    if y > top:
                        page.draw_rect(
                            (middle - 18, y, middle + 18, y + 0.8),
                            color=None,
                            fill=(0.78, 0.78, 0.78),
                        )
        page.insert_text((282, 401), "Quarter", fontsize=10)
        # Caption nhận số khác trang để fixture bắt lỗi chọn theo thứ tự thay vì số in.
        page.insert_text((170, 430), f"Figure {figure}: Quarterly revenue comparison.", fontsize=11)
        page.insert_text(
            (170, 461), "The comparison uses the same reporting basis in each quarter."
        )
        if raster:
            region = pymupdf.Rect(94, 138, 465, 414)
            picture = page.get_pixmap(matrix=pymupdf.Matrix(2, 2), clip=region).tobytes("png")
            with pymupdf.open() as converted:
                image_page = converted.new_page(width=620, height=530)
                image_page.insert_image(region, stream=picture)
                # Giữ USD trong caption của ca lưới để kiểm tra nguồn đơn vị khi OCR ảnh.
                caption = "Figure 1: Quarterly revenue comparison"
                image_page.insert_text((170, 430), f"{caption} (USD)" if grid else caption + ".")
                return converted.tobytes()
        return doc.tobytes()


@pytest.fixture
def sample_pdf():
    return bar_pdf()
