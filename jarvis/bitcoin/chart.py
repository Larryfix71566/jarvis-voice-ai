"""Render the private daily chart to PNG bytes without writing or serving files."""

from io import BytesIO

from PIL import Image, ImageDraw, ImageFont

from .card import BitcoinCard

SIZE = (960, 540)
BACKGROUND = "#11171D"
INK = "#F2F5F8"
SUBTLE = "#BAC8D4"
SERIES = (
    ("Close", lambda p: p.close.usd, "#F2F5F8", "solid"),
    ("84-day high", lambda p: p.prior84_high, "#7DB7FB", "dash"),
    ("84-day low", lambda p: p.prior84_low, "#7DB7FB", "dot"),
    ("200-day average", lambda p: p.average200, "#EBC271", "solid"),
    ("Provisional low", lambda p: p.provisional_low.usd if p.provisional_low else None, "#E7A4CC", "dash"),
)
MARKERS = (
    ("Retest", "retest", "#E7A4CC", "circle"),
    ("Reversal", "reversed", "#F2A291", "cross"),
    ("Rule met", "fired", "#A6DFC0", "diamond"),
)


def _stroke(draw, points, color, pattern):
    """Draw sparse runs without inventing observations between missing fixes."""
    if len(points) == 1:
        x, y = points[0]
        draw.ellipse((x - 2, y - 2, x + 2, y + 2), fill=color)
    elif pattern == "solid":
        draw.line(points, fill=color, width=3, joint="curve")
    else:
        # Draw dashed/dotted on x so phase is constant through steep segments.
        on, off = (6, 4) if pattern == "dash" else (2, 4)
        for (x0, y0), (x1, y1) in zip(points, points[1:]):
            if x1 <= x0:
                continue
            x = x0
            while x < x1:
                phase = int(x) % (on + off)
                limit = min(x1, x + (on - phase if phase < on else on + off - phase))
                if phase < on:
                    pos = lambda f: y0 + (y1 - y0) * ((f - x0) / (x1 - x0))
                    draw.line((x, pos(x), limit, pos(limit)), fill=color, width=2)
                x = limit


def _marker(draw, x, y, color, shape):
    r = 5
    if shape == "circle":
        draw.ellipse((x - r, y - r, x + r, y + r), fill=BACKGROUND, outline=color, width=2)
    elif shape == "cross":
        draw.line((x - r, y - r, x + r, y + r), fill=color, width=3)
        draw.line((x - r, y + r, x + r, y - r), fill=color, width=3)
    else:
        draw.polygon([(x, y - r), (x + r, y), (x, y + r), (x - r, y)], fill=color)


def render_png(card: BitcoinCard) -> bytes | None:
    """Return PNG or None when the text fallback is all that can be shown."""
    if not card.points:
        return None
    points = card.points
    image = Image.new("RGB", SIZE, BACKGROUND)
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=15)
    heading = ImageFont.load_default(size=28)
    small = ImageFont.load_default(size=13)
    x0, x1, y0, y1 = 106, 918, 122, 421
    start = points[0].close.fix.date()
    end = points[-1].close.fix.date()
    days = (end - start).days
    values = [v for _, getter, _, _ in SERIES for p in points if (v := getter(p)) is not None]
    bottom, top = min(values), max(values)
    span = float(top - bottom)
    if span <= 0:
        span = max(float(top) * 0.08, 0.02)
        base = float(bottom) - span / 2
    else:
        base = float(bottom) - span * 0.06
        span *= 1.12

    def xy(point, value):
        elapsed = (point.close.fix.date() - start).days
        x = x0 + elapsed * (x1 - x0) / days if days else (x0 + x1) / 2
        y = y1 - (float(value) - base) / span * (y1 - y0)
        return x, y

    draw.text((30, 21), "Bitcoin daily close", font=heading, fill=INK)
    draw.text((31, 58), f"COIN METRICS PRICEUSD  /  FIX {end:%Y-%m-%d} 00:00 UTC", font=small, fill=SUBTLE)
    for k in range(5):
        y = y1 - (y1 - y0) * k / 4
        val = base + span * k / 4
        draw.line((x0, y, x1, y), fill="#354351", width=1)
        label = f"${val:,.0f}" if span >= 10 else f"${val:,.3f}"
        draw.text((x0 - 9, y), label, font=small, fill=SUBTLE, anchor="rm")
    for offset in sorted({round(days * i / 4) for i in range(5)}):
        from_day = start.fromordinal(start.toordinal() + offset)
        x = x0 + offset * (x1 - x0) / days if days else (x0 + x1) / 2
        draw.line((x, y1, x, y1 + 5), fill=SUBTLE)
        draw.text((x, y1 + 10), f"{from_day:%b %d '%y}", font=small, fill=SUBTLE, anchor="mt")
    draw.text((x0, y0 - 25), "USD", font=small, fill=SUBTLE)
    draw.text((x1, y1 + 36), "UTC fixing date", font=small, fill=SUBTLE, anchor="rt")

    for label, getter, color, pattern in reversed(SERIES):
        run = []
        previous = None
        for point in points:
            value = getter(point)
            fix = point.close.fix.date()
            if previous is not None and ((fix - previous).days != 1 or value is None):
                _stroke(draw, run, color, pattern)
                run = []
            if value is not None:
                run.append(xy(point, value))
            previous = fix
        _stroke(draw, run, color, pattern)
    for _, attr, color, shape in MARKERS:
        for point in points:
            if getattr(point, attr):
                _marker(draw, *xy(point, point.close.usd), color, shape)

    x = 32
    for label, _, color, pattern in SERIES:
        _stroke(draw, ((x, 482), (x + 23, 482)), color, pattern)
        draw.text((x + 29, 482), label, font=font, fill=INK, anchor="lm")
        x += 46 + int(draw.textlength(label, font=font))
    x = 32
    for label, _, color, shape in MARKERS:
        _marker(draw, x + 6, 511, color, shape)
        draw.text((x + 17, 511), label, font=font, fill=INK, anchor="lm")
        x += 36 + int(draw.textlength(label, font=font))
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()
