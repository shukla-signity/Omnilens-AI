"""Build tiny valid PDFs for tests, so no binary fixture files live in the repo."""


def _escape(line: str) -> str:
    return line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def make_pdf(pages: list[str]) -> bytes:
    """One page per string; newlines in a string become separate text lines.

    Layout: 1 catalog, 2 pages tree, 3 font, then (page, content stream) pairs.
    Text is Latin-1 (the standard Helvetica font), which is enough for tests.
    """
    n = len(pages)
    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: (
            "<< /Type /Pages /Kids ["
            + " ".join(f"{4 + 2 * i} 0 R" for i in range(n))
            + f"] /Count {n} >>"
        ).encode(),
        3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    }
    for i, text in enumerate(pages):
        page_id, content_id = 4 + 2 * i, 5 + 2 * i
        ops = ["BT", "/F1 11 Tf", "14 TL", "50 750 Td"]
        for line in text.split("\n"):
            ops.append(f"({_escape(line)}) Tj T*")
        ops.append("ET")
        stream = "\n".join(ops).encode("latin-1")
        objects[page_id] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Contents {content_id} 0 R /Resources << /Font << /F1 3 0 R >> >> >>"
        ).encode()
        objects[content_id] = b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream"

    out = bytearray(b"%PDF-1.4\n")
    offsets: dict[int, int] = {}
    for num in sorted(objects):
        offsets[num] = len(out)
        out += b"%d 0 obj\n" % num + objects[num] + b"\nendobj\n"
    xref_at = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for num in sorted(objects):
        out += b"%010d 00000 n \n" % offsets[num]
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref_at,
    )
    return bytes(out)


def make_table_pdf() -> bytes:
    """One page: a heading, a sentence, a ruled 4x3 table (Item/Price/Qty) and a closing line.

    The table is drawn with real lines and positioned cells, like a table in a report, so a
    layout model can detect it. Table box on the page: x 72..432, y 640..544 (PDF points).
    """

    def text(x: int, y: int, s: str, size: int = 11) -> str:
        return f"BT /F1 {size} Tf {x} {y} Td ({s}) Tj ET\n"

    c = text(72, 720, "Quarterly Report", 18)
    c += text(
        72, 690, "Revenue grew steadily in the first half. The table below lists unit prices."
    )
    rows = [
        ("Item", "Price", "Qty"),
        ("Widget", "4.50", "120"),
        ("Gadget", "12.00", "35"),
        ("Gizmo", "7.25", "80"),
    ]
    x0, y0, cw, rh = 72, 640, 120, 24
    for r, row in enumerate(rows):
        for k, cell in enumerate(row):
            c += text(x0 + k * cw + 6, y0 - r * rh - 16, cell)
    for r in range(len(rows) + 1):
        c += f"{x0} {y0 - r * rh} m {x0 + 3 * cw} {y0 - r * rh} l S\n"
    for k in range(4):
        c += f"{x0 + k * cw} {y0} m {x0 + k * cw} {y0 - len(rows) * rh} l S\n"
    c += text(72, 480, "Shipping takes five business days within the country.")

    objs = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 5 0 R "
        "/Resources << /Font << /F1 3 0 R >> >> >>",
        f"<< /Length {len(c)} >>\nstream\n{c}\nendstream",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{o}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return out


def make_scanned_pdf(lines: list[str]) -> bytes:
    """A one-page PDF that is only a PICTURE of text, like a scan: no text layer at all.

    Needs Pillow (installed with the docling group), so only the Docling integration test
    uses it. The text is drawn into a bitmap and the bitmap is saved as the PDF page.
    """
    import io

    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (1240, 1754), "white")  # A4 at 150 dpi
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=44)
    for i, line in enumerate(lines):
        draw.text((120, 160 + i * 90), line, fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, format="PDF", resolution=150)
    return buf.getvalue()


def make_figure_pdf() -> bytes:
    """A text page with a real embedded bar chart (a JPEG image object), like a report.

    Page: a paragraph at the top, then a 400x260 pt chart image of revenue by quarter
    (Q1 2.1, Q2 3.0, Q3 4.2, Q4 3.6), then a closing sentence. Needs Pillow (docling group).
    """
    import io

    from PIL import Image, ImageDraw, ImageFont

    w, h = 800, 520
    img = Image.new("RGB", (w, h), "white")
    d = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=26)
    d.text((220, 20), "Revenue by quarter (M USD)", fill="black", font=font)
    d.line([(90, 80), (90, 440), (760, 440)], fill="black", width=3)
    for i, (label, value) in enumerate([("Q1", 2.1), ("Q2", 3.0), ("Q3", 4.2), ("Q4", 3.6)]):
        x = 150 + i * 160
        top = 440 - int(value * 75)
        d.rectangle([x, top, x + 100, 440], fill=(40, 90, 200))
        d.text((x + 28, 450), label, fill="black", font=font)
        d.text((x + 22, top - 34), f"{value}", fill="black", font=font)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92)
    jpeg = buf.getvalue()

    def text(x: int, y: int, s: str) -> str:
        return f"BT /F1 11 Tf {x} {y} Td ({s}) Tj ET\n"

    content = text(72, 740, "Revenue grew in every quarter except the last. See the chart below.")
    content += "q 400 0 0 260 72 440 cm /Im1 Do Q\n"  # place the image: 400x260 pt at (72,440)
    content += text(72, 410, "Costs stayed flat across the year.")
    objs: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [4 0 R] /Count 1 >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 5 0 R /Resources "
        b"<< /Font << /F1 3 0 R >> /XObject << /Im1 6 0 R >> >> >>",
        f"<< /Length {len(content)} >>\nstream\n{content}\nendstream".encode(),
        (
            f"<< /Type /XObject /Subtype /Image /Width {w} /Height {h} /ColorSpace /DeviceRGB "
            f"/BitsPerComponent 8 /Filter /DCTDecode /Length {len(jpeg)} >>\nstream\n"
        ).encode()
        + jpeg
        + b"\nendstream",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    return out
