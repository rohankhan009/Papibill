import re
from datetime import datetime

NUM = re.compile(r"\d+(\.\d+)?")
DATE_FMTS = ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y", "%d-%m-%y")


def _date(s):
    for f in DATE_FMTS:
        try:
            d = datetime.strptime(s, f)
            return f"{d.day}/{d.month}/{d.year}"
        except ValueError:
            pass
    return None


def parse_trip(line, frm, to, rates):
    """Line: CHALAN DATE LOCATION WEIGHT [FRT [TOLL]]. Missing FRT/TOLL taken from saved rates.
    Returns (trip, error)."""
    tok = [x.replace(",", "") if re.fullmatch(r"[\d,]+(\.\d+)?", x) else x for x in line.split()]
    if len(tok) < 4 or not tok[0].isdigit():
        return None, "format galat"
    date = _date(tok[1])
    if not date:
        return None, "date galat"
    rest = tok[2:]
    up = [x.upper() for x in rest]
    loc, nums = "", []
    for key in sorted(rates, key=lambda k: -len(k.split())):  # saved location pehle match karo (jaise "SECTOR 5")
        kt = key.split()
        tail = rest[len(kt):]
        if up[:len(kt)] == kt and 1 <= len(tail) <= 3 and all(NUM.fullmatch(x) for x in tail):
            loc, nums = key, [float(x) for x in tail]
            break
    if not loc:
        while len(rest) > 1 and len(nums) < 3 and NUM.fullmatch(rest[-1]):
            nums.insert(0, float(rest.pop()))
        loc = " ".join(rest).upper()
    if not loc or not nums:
        return None, "location/weight nahi mila"
    weight = nums[0]
    if len(nums) == 1:
        r = rates.get(loc)
        if not r:
            return None, f"{loc} ka rate save nahi hai, FRT aur TOLL bhi likho"
        frt, toll = r["frt"], r["toll"]
    else:
        frt, toll = nums[1], nums[2] if len(nums) == 3 else 0.0
    return {"challan": tok[0], "date": date, "from": frm, "to": to, "location": loc,
            "weight": weight, "frt": frt, "toll": toll}, None


def n(x):
    return str(int(x)) if float(x).is_integer() else f"{x:.2f}"


def fmt_trip(i, t):
    return f"{i}. {t['challan']} {t['date']} {t['location']} | WT {n(t['weight'])} | FRT {n(t['frt'])} | TOLL {n(t['toll'])}"


def sort_trips(trips):
    return sorted(trips, key=lambda t: datetime.strptime(t["date"], "%d/%m/%Y"))


def period_of(trips, padded=False):
    s = sort_trips(trips)
    a, b = s[0]["date"], s[-1]["date"]
    if padded:
        a, b = (datetime.strptime(x, "%d/%m/%Y").strftime("%d/%m/%Y") for x in (a, b))
    return f"{a} TO {b}"
