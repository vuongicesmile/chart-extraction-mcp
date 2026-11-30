import math
from collections import defaultdict
from dataclasses import dataclass

from app.schemas.chart import Box, ChartData, DataPoint

# Mỗi tên màu có một RGB đại diện để dùng khi diễn giải màu tô của PDF.
PALETTE = {
    "blue": (49, 105, 195),
    "red": (214, 65, 54),
    "green": (85, 168, 104),
    "orange": (244, 153, 56),
    "yellow": (231, 212, 55),
    "purple": (135, 85, 170),
    "pink": (220, 119, 169),
    "gray": (141, 141, 141),
    "brown": (135, 83, 50),
    "teal": (46, 153, 155),
}


@dataclass(frozen=True)
class Sector:
    # Tâm và bán kính dùng điểm PDF, angle và sweep dùng độ.
    x: float
    y: float
    radius: float
    angle: float
    sweep: float
    rgb: tuple[int, int, int]


# Thay đổi — Nhận diện từng lát từ vector vì phần chữ trong PDF có thể thiếu toàn bộ số.
# Đầu vào — Một nét vẽ có fill và items. Đầu ra — Sector có tâm, góc và RGB, hoặc None.
def read_sector(drawing: dict) -> Sector | None:
    # drawing lấy từ page.get_drawings(), fill là RGB chuẩn hóa về khoảng 0–1.
    items = drawing["items"]
    color = drawing.get("fill")
    # Bỏ nét trang trí thiếu màu tô hoặc hình quá phức tạp để hạn chế nhận sai thành lát.
    if not color or len(color) != 3 or not 3 <= len(items) <= 8:
        return None
    # Một lát bắt đầu bằng đoạn thẳng từ tâm, tiếp theo là cung Bézier và đoạn về tâm.
    if items[0][0] != "l" or items[-1][0] != "l" or any(s[0] != "c" for s in items[1:-1]):
        return None
    center, start = items[0][1:]
    # Hai cạnh thẳng phải chung tâm. Bán kính là khoảng cách từ tâm đến đầu cung.
    if center.distance_to(items[-1][2]) > 0.8:
        return None
    radius = start.distance_to(center)
    # Giới hạn kích thước để loại dấu chấm và các hình lớn bất thường trên trang.
    if radius < 20 or radius > 1400:
        return None
    # PyMuPDF trả tọa độ xấp xỉ, nên cho sai số tăng theo kích thước cung.
    tolerance = max(0.8, radius * 0.02)
    sweep = 0.0
    previous = start
    for _, left, control1, control2, right in items[1:-1]:
        # Công thức Bézier tại t=0,5 cho điểm giữa để kiểm tra độ cong của cung.
        mid = (left + control1 * 3 + control2 * 3 + right) / 8
        # Các đoạn phải nối liền và ba điểm mẫu phải cách tâm xấp xỉ bán kính.
        if left.distance_to(previous) > tolerance or any(
            abs(point.distance_to(center) - radius) > tolerance for point in (left, mid, right)
        ):
            return None
        # atan2 lấy góc cực. remainder giữ chênh lệch góc theo đúng chiều qua mốc 0°.
        a = math.atan2(left.y - center.y, left.x - center.x)
        b = math.atan2(right.y - center.y, right.x - center.x)
        angle = math.degrees(math.remainder(b - a, math.tau))
        # Bỏ cung quá nhỏ, quá lớn hoặc đảo chiều so với các đoạn đã cộng.
        if not 0.2 < abs(angle) <= 110 or (sweep and angle * sweep <= 0):
            return None
        sweep += angle
        previous = right
    # Đầu đoạn thẳng cuối phải khớp với điểm kết thúc của cung.
    if previous.distance_to(items[-1][1]) > tolerance:
        return None
    angle = math.degrees(math.atan2(start.y - center.y, start.x - center.x))
    rgb = tuple(round(channel * 255) for channel in color)
    # Chuẩn hóa góc bắt đầu về [0, 360), giữ dấu sweep để biết chiều quay.
    return Sector(center.x, center.y, radius, angle % 360, sweep, rgb)


# Thay đổi — Xác minh các lát tạo thành cả vòng trước khi dùng 360° làm mẫu số.
# Đầu vào — Nét vector của trang. Đầu ra — Từng cặp hộp hình tròn và tuple lát hợp lệ.
def find_pies(drawings: list[dict]) -> list[tuple[Box, tuple[Sector, ...]]]:
    # Làm tròn tâm và bán kính để các lát chung vòng vẫn ghép được khi tọa độ có sai số nhỏ.
    groups = defaultdict(list)
    for drawing in drawings[:4000]:
        sector = read_sector(drawing)
        if sector:
            groups[(round(sector.x), round(sector.y), round(sector.radius))].append(sector)
    charts = []
    for wedges in groups.values():
        # Cần ít nhất hai lát và màu của từng lát phải phân biệt được.
        if not 2 <= len(wedges) <= 24 or len({w.rgb for w in wedges}) != len(wedges):
            continue
        direction = 1 if wedges[0].sweep > 0 else -1
        if any(w.sweep * direction <= 0 for w in wedges):
            continue
        # Sắp theo chiều quay chung và kiểm tra cuối lát trước khớp đầu lát sau.
        ordered = sorted(wedges, key=lambda w: (w.angle * direction) % 360)
        if any(
            abs(math.remainder((a.angle + a.sweep - b.angle), 360)) > 1.5
            for a, b in zip(ordered, ordered[1:] + ordered[:1], strict=True)
        ):
            continue
        # Loại vòng thiếu lát để tránh lấy tổng 360° làm mẫu số cho biểu đồ chưa đủ dữ liệu.
        if abs(sum(abs(w.sweep) for w in ordered) - 360) > 1.5:
            continue
        x, y, r = ordered[0].x, ordered[0].y, ordered[0].radius
        # Trả hộp hình tròn để bộ phát hiện lưu vị trí nguồn trên trang.
        charts.append(((x - r, y - r, x + r, y + r), tuple(ordered)))
    return charts


# Thay đổi — Chuẩn hóa góc và màu thành số liệu có nguồn ước lượng cho model.
# Đầu vào — Các lát đã ghép kín. Đầu ra — ChartData, ví dụ blue ≈60% khi sweep=216°.
def read_pie(sectors: tuple[Sector, ...]) -> ChartData:
    # Đổi RGB sang mã hex và tìm tên màu gần nhất theo khoảng cách RGB.
    hex_codes = ["#" + "".join(f"{channel:02x}" for channel in w.rgb) for w in sectors]
    names = [min(PALETTE, key=lambda label: math.dist(w.rgb, PALETTE[label])) for w in sectors]
    # Khi hai lát trùng tên màu gần đúng, dùng mã hex để giữ nhãn phân biệt.
    labels = [
        code if names.count(name) > 1 else name for name, code in zip(names, hex_codes, strict=True)
    ]
    # Tỷ lệ của lát bằng góc tuyệt đối chia 360°, quy đổi sang phần trăm.
    values = [
        DataPoint(
            label=label,
            color_hex=code,
            value=round(abs(w.sweep) * 100 / 360, 2),
            evidence="sector_estimate",
        )
        for w, label, code in zip(sectors, labels, hex_codes, strict=True)
    ]
    ordered = sorted(values, key=lambda point: point.value, reverse=True)
    # Chừa 0,5 điểm phần trăm vì sai số đo góc có thể đảo thứ tự hai lát gần bằng nhau.
    largest = ordered[0].label if ordered[0].value - ordered[1].value > 0.5 else None
    return ChartData(
        chart_type="pie",
        status="ok",
        method="vector",
        unit="%",
        values=values,
        largest_slice=largest,
        warnings=[
            "Percentages are geometry estimates. Labels are inferred from fill colors; "
            "legend categories were not resolved."
        ],
    )
