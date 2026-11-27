import re
from datetime import datetime
from pypdf import PdfReader

VEHICLE_RE = re.compile(r"\b([A-Z]{2}\s?\d{1,2}\s?[A-Z]{0,3}\s?\d{4})\b")
ROW_RE = re.compile(r"^\s*(?:\d{1,2}\.?\s+)?(\d{8,})\s+(\d{1,2}/\d{1,2}/\d{4})\s+(.+)$")
NUM = re.compile(r"\d+(\.\d+)?")


def _detail(challan, date, rest):
    tok = rest.split()
    frm, to = (tok[0], tok[1]) if len(tok) > 2 and NUM.fullmatch(tok[0]) and NUM.fullmatch(tok[1]) else ("", "")
    body = tok[2:] if frm else tok
    loc = []
    while body and not NUM.fullmatch(body[0]):
        loc.append(body.pop(0))
    nums = [float(x) for x in body if NUM.fullmatch(x)]
    weight = nums[0] if nums else 0.0
    frt = nums[1] if len(nums) > 1 else (nums[-1] if nums else 0.0)
    toll = nums[2] if len(nums) >= 4 else 0.0
    d = datetime.strptime(date, "%d/%m/%Y")
    return {"challan": challan, "date": f"{d.day}/{d.month}/{d.year}", "from": frm, "to": to,
            "location": " ".join(loc).upper(), "weight": weight, "frt": frt, "toll": toll}


def read_challan_pdf(path):
    """Returns dict(vehicle, period, start, end, total, trips, full_trips) or raises ValueError."""
    text = "\n".join((p.extract_text() or "") for p in PdfReader(path).pages)
    if not text.strip():
        raise ValueError("PDF me text nahi mila (shayad scan/photo wali PDF hai).")
    trips, full, dates = [], [], []
    for line in text.splitlines():
        m = ROW_RE.match(line)
        if not m:
            continue
        nums = re.findall(r"\d+(?:\.\d+)?", m.group(3))
        if not nums:
            continue
        dates.append(datetime.strptime(m.group(2), "%d/%m/%Y"))
        trips.append({"challan": m.group(1), "date": m.group(2), "amount": float(nums[-1])})
        full.append(_detail(m.group(1), m.group(2), m.group(3)))
    if not trips:
        raise ValueError("PDF me challan wali lines nahi mili.")
    vm = VEHICLE_RE.search(text.upper())
    start, end = min(dates).strftime("%d/%m/%Y"), max(dates).strftime("%d/%m/%Y")
    return {
        "vehicle": vm.group(1).replace(" ", "") if vm else "",
        "start": start,
        "end": end,
        "period": f"{start} TO {end}",
        "total": sum(t["amount"] for t in trips),
        "trips": trips,
        "full_trips": full,
    }
