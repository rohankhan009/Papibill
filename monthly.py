from collections import defaultdict
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

HEAD_FILL = PatternFill("solid", fgColor="D9DEE8")
THIN = Side(style="thin")
BOX = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def _sorted(bills):
    return sorted(bills, key=lambda b: (datetime.strptime(b["date"], "%d-%m-%Y"), b["bill_no"]))


def group(bills):
    g = defaultdict(list)
    for b in _sorted(bills):
        g[b["supplier"]].append(b)
    return g


def month_text(mm, bills, money):
    out = [f"HISAAB {mm}\n"]
    for sup, items in group(bills).items():
        out.append(f"{sup} ({len(items)} bill)")
        out += [f"  BILL {b['bill_no']} | {b['date']} | {b['type'].upper()} | {b['vehicle']} | {money(b['total'])}" for b in items]
        out.append(f"  TOTAL: {money(sum(b['total'] for b in items))}\n")
    out.append(f"KUL TOTAL ({len(bills)} bill): {money(sum(b['total'] for b in bills))}")
    return "\n".join(out)


def _table(ws, headers, rows, widths):
    ws.append(headers)
    for c in ws[ws.max_row]:
        c.font, c.fill, c.border, c.alignment = Font(bold=True), HEAD_FILL, BOX, Alignment(horizontal="center")
    for r in rows:
        ws.append(r)
        for c in ws[ws.max_row]:
            c.border = BOX
    for i, w in enumerate(widths):
        ws.column_dimensions[chr(65 + i)].width = w


def build_excel(mm, bills, path):
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    ws.append([f"HISAAB {mm}"])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([])
    g = group(bills)
    _table(ws, ["SUPPLIER", "BILLS", "TOTAL AMOUNT"],
           [[s, len(i), sum(b["total"] for b in i)] for s, i in g.items()], [32, 10, 18])
    ws.append(["KUL TOTAL", len(bills), sum(b["total"] for b in bills)])
    for c in ws[ws.max_row]:
        c.font, c.border = Font(bold=True), BOX

    ws2 = wb.create_sheet("Bills")
    rows = []
    for s, items in g.items():
        rows += [[b["bill_no"], b["date"], b["type"].upper(), s, b["vehicle"], b.get("detail", ""), b["total"]] for b in items]
    _table(ws2, ["BILL NO", "DATE", "TYPE", "SUPPLIER", "VEHICLE", "PERIOD / ROUTE", "AMOUNT"], rows,
           [10, 12, 9, 28, 14, 34, 14])
    ws2.append(["", "", "", "", "", "TOTAL", sum(b["total"] for b in bills)])
    for c in ws2[ws2.max_row]:
        c.font = Font(bold=True)
    wb.save(path)
    return path
