from reportlab.lib.pagesizes import landscape, letter
from reportlab.pdfgen import canvas

W, H = landscape(letter)
X = [9, 38.7, 151.7, 210.4, 266.7, 340.5, 433.5, 498, 542, 573.2, 611.6, 678.3, 750.7, 780.5]
HEAD = ["S.N.", "CHALAN NO", "DATE", "FROM", "TO", "LOCATION", "WEIGHT", "FRT", "POINT", "TOLL", "TOTAL AMT", "REMARK", ""]
B, T, BT = "Helvetica-Bold", "Times-Bold", 9.5


def Y(y):
    return H - y


def line(c, x1, y1, x2, y2):
    c.line(x1, Y(y1), x2, Y(y2))


def ctext(c, x1, x2, y, s, font=B, size=BT):
    while size > 5 and c.stringWidth(s, font, size) > (x2 - x1) - 4:
        size -= 0.5
    c.setFont(font, size)
    c.drawCentredString((x1 + x2) / 2, Y(y), s)


def num(n):
    return str(int(n)) if float(n).is_integer() else f"{n:.2f}"


def draw_header(c, d):
    c.setLineWidth(0.9)
    r = [17, 36, 57.6, 79.2]
    for y in r:
        line(c, X[0], y, X[-1], y)
    # vertical splits for the 3 header rows
    for x in (X[5], X[6], X[7], X[8], X[9], X[10], X[12]):
        line(c, x, r[0], x, r[1])
    for x in (X[3], X[4], X[5], X[6], X[10], X[12]):
        line(c, x, r[1], x, r[3])
    ctext(c, X[0], X[5], 31, f"VENDOR NAME- {d.get('vendor', '')}".strip())
    ctext(c, X[5], X[6], 31, "VEHICLE TYPE-")
    ctext(c, X[10], X[12], 30.5, "BILL NO." + (f"  {d['bill_no']}" if d.get("bill_no") else ""))
    ctext(c, X[0], X[3], 53, f"PAN NO.- {d.get('pan', '')}".strip())
    ctext(c, X[5], X[6], 53, d["vehicle"])
    ctext(c, X[10], X[12], 48, "BILL DT")
    if d.get("bill_dt"):
        ctext(c, X[10], X[12], 75, d["bill_dt"])
    ctext(c, X[0], X[3], 75, f"PHONE/MOBILE NO- {d.get('phone', '')}".strip())
    ctext(c, X[5], X[6], 75, "BILL PERIOD")
    if d.get("period"):
        ctext(c, X[6], X[10], 75, d["period"])
    for i, h in enumerate(HEAD):
        ctext(c, X[i], X[i + 1], 96.5, h)


def draw_rows(c, trips):
    n = max(15, len(trips) + 2)
    rh = min(21.6, (595 - 100.8) / n)
    top = 100.8
    total = 0
    for i, t in enumerate(trips):
        y = top + rh * i + rh * 0.62
        vals = ["", t["challan"], t["date"], t["from"], t["to"], t["location"],
                num(t["weight"]), num(t["frt"]), "", num(t["toll"]), num(t["frt"]), t.get("remark", ""), ""]
        for k, v in enumerate(vals):
            if v:
                ctext(c, X[k], X[k + 1], y, v, B if k == 9 else T)
        total += t["frt"]
    ctext(c, X[10], X[11], top + rh * len(trips) + rh * 0.62, num(total), T)
    bottom = top + rh * n
    c.setLineWidth(0.9)
    for i in range(n + 1):
        line(c, X[0], top + rh * i, X[-1], top + rh * i)
    for x in X:
        line(c, x, 79.2, x, bottom)
    line(c, X[0], 17, X[0], 79.2)
    line(c, X[-1], 17, X[-1], 79.2)
    return total


def render_challan_bill(d, path):
    c = canvas.Canvas(path, pagesize=(W, H))
    c.setTitle(f"BILL {d['vehicle']}")
    draw_header(c, d)
    total = draw_rows(c, d["trips"])
    c.showPage()
    c.save()
    return total
