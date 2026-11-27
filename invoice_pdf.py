from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas
from reportlab.lib.colors import Color, black
from reportlab.lib.utils import ImageReader
from PIL import Image, ImageChops, ImageFilter, ImageOps

W, H = letter
SHADE = Color(0.85, 0.87, 0.91)
L, R = 23, 587
COL = [23, 172.3, 299, 484, 587]
TABLE_ROWS = [331.9, 349.4, 366.7, 382.1, 397.2, 412.3, 427.7, 442.8, 457.9, 473.3, 488.4]
BOLD, REG = "Helvetica-Bold", "Helvetica"


def Y(y):
    return H - y


def hline(c, x1, x2, y, w=1.6):
    c.setLineWidth(w)
    c.line(x1, Y(y), x2, Y(y))


def vline(c, x, y1, y2, w=1.6):
    c.setLineWidth(w)
    c.line(x, Y(y1), x, Y(y2))


def shade(c, x1, y1, x2, y2):
    c.setFillColor(SHADE)
    c.rect(x1, Y(y2), x2 - x1, y2 - y1, stroke=0, fill=1)
    c.setFillColor(black)


def text(c, x, y, s, font=REG, size=10):
    c.setFont(font, size)
    c.drawString(x, Y(y), s)


def ctext(c, x1, x2, y, s, font=REG, size=10):
    c.setFont(font, size)
    c.drawCentredString((x1 + x2) / 2, Y(y), s)


def fit(c, s, font, size, maxw):
    while size > 5 and c.stringWidth(s, font, size) > maxw:
        size -= 0.5
    return size


def label_value(c, x, y, label, value, lsize=10, vsize=10, vfont=BOLD):
    text(c, x, y, label, BOLD, lsize)
    vx = x + c.stringWidth(label, BOLD, lsize) + 4
    text(c, vx, y, value, vfont, fit(c, value, vfont, vsize, R - vx - 6))


def amt(n):
    return f"{int(n)}/-" if float(n).is_integer() else f"{n:.2f}/-"


def draw_header(c, b):
    s, cu = b["supplier"], b["customer"]
    shade(c, L, 98.8, R, 133.4)
    shade(c, L, 243.5, R, 258.7)
    ctext(c, L, R, 113, "INVOICE", BOLD, 15)
    c.setLineWidth(0.8)
    w = c.stringWidth("INVOICE", BOLD, 15)
    c.line((L + R - w) / 2, Y(115), (L + R + w) / 2, Y(115))
    ctext(c, L, R, 129, "(CONSIGNMENT NOTE )", BOLD, 11)
    w = c.stringWidth("(CONSIGNMENT NOTE )", BOLD, 11)
    c.line((L + R - w) / 2, Y(131), (L + R + w) / 2, Y(131))
    label_value(c, 29, 159, "NAME OF SUPPLIER :-", s["name"], 14, 15)
    label_value(c, 26, 189, "ADDRESS OF SUPPLIER :-", s["address"], 9.5, 10)
    label_value(c, 26, 224, "PAN OF SUPPLIER :-", s["pan"], 10, 11)
    label_value(c, 26, 239, "MOB. OF SUPPLIER :-", s["mobile"], 9.5, 10)
    for y in (98.8, 133.4, 171, 197.9, 213, 228.2, 243.5, 258.7):
        hline(c, L, R, y)
    # customer block
    label_value(c, 26, 270, "CUSTOMER NAME :-", cu["name"], 10, 10)
    label_value(c, 26, 284, "CUSTOMER GSTIN :-", cu["gstin"], 10, 12, REG)
    text(c, 26, 298, "ADDRESS :-", BOLD, 10.5)
    ax = 26 + c.stringWidth("ADDRESS :-", BOLD, 10.5) + 3
    text(c, ax, 298, cu["address"], REG, fit(c, cu["address"], REG, 7, 350.8 - ax - 3))
    hline(c, L, 350.8, 302.2, 1)
    hline(c, L, R, 316.6, 1)
    vline(c, 350.8, 258.7, 316.6)
    hline(c, 350.8, R, 287.8, 1)
    hline(c, 350.8, R, 302.2, 1)
    text(c, 355, 278, "INVOICE NO : - BILL", BOLD, 10.5)
    text(c, 488, 277, b["bill_no"], BOLD, 11)
    text(c, 355, 299, "INVOICE DATE:", BOLD, 10.5)
    text(c, 488, 299, b["date"], BOLD, 11)
    if b["type"] == "local":
        bp = f"BILLPERIOD:-    {b['period']}"
        text(c, 355, 313, bp, REG, fit(c, bp, REG, 9.5, R - 360))


def draw_table(c, b):
    third = "PERIOD" if b["type"] == "local" else "VEHICLE NO"
    shade(c, L, TABLE_ROWS[0], R, TABLE_ROWS[1])
    for i, h in enumerate(["S.NO", "PARTICULARS", third, "AMOUNT"]):
        ctext(c, COL[i], COL[i + 1], 345, h, BOLD, 12)
    for y in TABLE_ROWS:
        hline(c, L, R, y)
    for x in COL:
        vline(c, x, TABLE_ROWS[0], TABLE_ROWS[-1])
    for i, row in enumerate(b["rows"][:9]):
        y = TABLE_ROWS[i + 1] + 13
        ctext(c, COL[0], COL[1], y, str(i + 1), BOLD, 11)
        ctext(c, COL[1], COL[2], y, row["particulars"], "Times-Roman", 10.5)
        ctext(c, COL[2], COL[3], y, row["detail"], REG, fit(c, row["detail"], REG, 11.5, COL[3] - COL[2] - 6))
        ctext(c, COL[3], COL[4], y, amt(row["amount"]), REG, 12)
    hline(c, L, R, 503.5)
    vline(c, 484, 488.4, 503.5)
    text(c, 484 - 4 - c.stringWidth("Payable Amount :-", BOLD, 9.5), 499, "Payable Amount :-", BOLD, 9.5)
    total = sum(r["amount"] for r in b["rows"])
    text(c, 498, 499.5, amt(total), "Times-Bold", 10.5)
    shade(c, L, 518.9, R, 534)
    hline(c, L, R, 518.9)
    hline(c, L, R, 534)
    ctext(c, L, R, 529.5, "REMARKS :- GST @ 5% UNDER RCM TO BE PAID BY SERVICE RECIPIENT", BOLD, 9.5)


def draw_footer(c, b, sign_time):
    s = b["supplier"]
    shade(c, L, 667.7, R, 683.1)
    for y in (549.1, 564.5, 633.2, 650.4, 667.7, 683.1):
        hline(c, L, R, y)
    vline(c, 172.3, 549.1, 683.1)
    vline(c, 350, 549.1, 683.1)
    vline(c, 247.9, 667.7, 683.1)
    vline(c, 299, 667.7, 683.1)
    for y, lab in ((560, "Bank Detail :"), (580, "Beneficiary Name  :"), (645, "A/C No :"), (662, "IFSC Code :")):
        text(c, 26, y, lab, BOLD, 9.5)
    text(c, 175, 559, s["bank"], BOLD, 10)
    text(c, 175, 579, s.get("beneficiary") or s["name"], BOLD, 10)
    text(c, 175, 644, s["account"], BOLD, 10)
    text(c, 175, 662, s["ifsc"], BOLD, 10)
    if b.get("sign_photo"):
        draw_sign_photo(c, b["sign_photo"])
    else:
        draw_text_sign(c, s, sign_time)
    text(c, 354, 645, "Authorized Sign.", BOLD, 11.5)
    for x in (L, R):
        vline(c, x, 98.8, 683.1)


def draw_sign_photo(c, path):
    img = ImageReader(path)
    iw, ih = img.getSize()
    bw, bh = 220, 58
    k = min(bw / iw, bh / ih)
    w, h = iw * k, ih * k
    c.drawImage(img, 354 + (bw - w) / 2, Y(568 + (bh + h) / 2), w, h, mask="auto")


def prepare_sign(src, dst):
    im = ImageOps.exif_transpose(Image.open(src)).convert("RGB")
    im.thumbnail((1400, 1400))
    g = im.convert("L")
    bg = g.filter(ImageFilter.GaussianBlur(max(15, min(g.size) // 15)))
    flat = ImageChops.invert(ImageChops.subtract(bg, g))  # shadow/uneven light removed
    alpha = flat.point(lambda v: 0 if v > 215 else min(255, (215 - v) * 5))
    bbox = alpha.getbbox()
    if not bbox:
        raise ValueError("sign nahi mila")
    hist = alpha.crop(bbox).histogram()
    if sum(hist[1:]) / max(1, sum(hist)) > 0.35:
        raise ValueError("photo saaf nahi")
    ink = Image.new("RGBA", im.size, (20, 30, 90, 0))
    ink.putalpha(alpha)
    ink.crop(bbox).save(dst)


def draw_text_sign(c, s, sign_time):
    draw_sign_logo(c, 418, 566)
    signer = s.get("signer") or s["name"]
    text(c, 354, 576, f"Digitally signed by {signer}", REG, fit(c, f"Digitally signed by {signer}", REG, 8.5, R - 358))
    nsize = fit(c, signer, REG, 16, 190)
    text(c, 364, 600, signer, REG, nsize)
    text(c, 366 + c.stringWidth(signer, REG, nsize), 601, "Date:", REG, 7)
    text(c, 364, 612, sign_time, REG, 7.5)


def draw_sign_logo(c, x, y):
    # light red "signed" swirl mark drawn behind the signature
    c.saveState()
    c.setStrokeColor(Color(0.86, 0.2, 0.22, alpha=0.45))
    c.setLineWidth(1.1)
    c.setLineCap(1)
    p = c.beginPath()
    p.moveTo(x + 2, Y(y + 58))
    p.curveTo(x + 10, Y(y + 40), x + 18, Y(y + 18), x + 22, Y(y + 2))
    p.curveTo(x + 25, Y(y - 6), x + 30, Y(y - 2), x + 27, Y(y + 10))
    p.curveTo(x + 24, Y(y + 24), x + 30, Y(y + 36), x + 44, Y(y + 46))
    p.curveTo(x + 52, Y(y + 52), x + 50, Y(y + 56), x + 40, Y(y + 52))
    p.curveTo(x + 26, Y(y + 46), x + 12, Y(y + 42), x + 4, Y(y + 44))
    p.curveTo(x - 2, Y(y + 46), x + 2, Y(y + 50), x + 8, Y(y + 48))
    c.drawPath(p, stroke=1, fill=0)
    c.restoreState()


def render_invoice(b, path, sign_time):
    c = canvas.Canvas(path, pagesize=letter)
    c.setTitle(f"BILL {b['bill_no']}")
    draw_header(c, b)
    draw_table(c, b)
    draw_footer(c, b, sign_time)
    c.showPage()
    c.save()
    return path
