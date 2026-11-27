import contextvars
import json
import shutil
import logging
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone

from telegram import ReplyKeyboardMarkup, Update
from telegram.ext import (
    Application, CommandHandler, ContextTypes, ConversationHandler, MessageHandler, TypeHandler, filters,
)

from invoice_pdf import prepare_sign, render_invoice
from challan_pdf import render_challan_bill
from pdf_reader import read_challan_pdf
from monthly import build_excel, month_text
from trips import fmt_trip, n as fmt_n, parse_trip, period_of, sort_trips

logging.basicConfig(format="%(asctime)s %(levelname)s %(message)s", level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("billbot")

TOKEN = os.environ["9056534350:AAGAdNXj6WQjkgmHkHKYrSaEQ-STxkVaZKM"]
DATA_DIR = os.environ.get("DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
LEGACY_FILE = os.path.join(DATA_DIR, "data.json")
OWNER = os.environ.get("OWNER_USER_ID", "").strip()
CUR_UID = contextvars.ContextVar("uid", default=0)
ALLOWED = {int(x) for x in os.environ.get("ALLOWED_USER_IDS", "").replace(" ", "").split(",") if x}
START_BILL_NO = int(os.environ.get("START_BILL_NO", "1"))
IST = timezone(timedelta(hours=5, minutes=30))

DEFAULT_CUSTOMER = {
    "name": "OM LOGISTICS SUPPLY CHAIN PVT LTD",
    "gstin": "19AAEC04660K1Z2",
    "address": "DHULAGORI, POLLY PARK, SANKRAIL, HOWRAH, WEST BENGAL, 711302",
}

# Menu buttons
B_LOCAL_PDF, B_LOCAL_MAN, B_NORMAL = "INVOICE - Local (PDF Bhejo)", "INVOICE - Local (Khud Bharo)", "INVOICE - Normal (Route wala)"
B_CREATE, B_RESEND = "CREATE BILL (Challan wala)", "Bill Dobara Bhejo"
B_CB_DONE, B_CB_UNDO, B_BLANK = "Bas, Bill Banao", "Aakhri Line Hatao", "Khaali Chhodo"
B_SUP_ADD, B_SUP_LIST, B_BILLNO = "Supplier Add", "Supplier List", "Bill No Set"
B_CUSTOMER, B_HISTORY, B_CANCEL = "Customer Badlo", "Purane Bill", "Cancel"
B_SUP_EDIT, B_MONTH = "Supplier Edit", "Mahine Ka Hisaab"
B_PHOTO_ADD, B_PHOTO_DEL = "Sign Photo Bhejo", "Sign Photo Hatao"
B_SIGN_TEXT, B_SIGN_PHOTO = "Digital Sign (jaisa abhi hai)", "Asli Sign Photo wala"
B_KH, B_RATES, B_LIST = "Gaadi Khata (Roz Trip Jodo)", "Location Rate", "Puri List"
B_KH_SAVE, B_KH_ADD, B_KH_BILL, B_KH_DEL = "Khata Save Karo", "Trip Jodo", "Bill Banao (Khata se)", "Khata Mitao"
B_KH_CLEAR, B_KH_KEEP = "Haan, Khata Khaali Karo", "Nahi, Rehne Do"
B_INV_YES, B_INV_NO = "Haan, INVOICE bhi banao", "Nahi, sirf challan bill"
B_PDF_INV = "Haan, INVOICE Banao"
B_OK, B_MANUAL, B_MORE, B_DONE = "Haan, Bill Banao", "Nahi, Manual Bharunga", "Aur Trip Add Karo", "Bas, Aage Badho"

MENU = ReplyKeyboardMarkup(
    [[B_LOCAL_PDF], [B_LOCAL_MAN], [B_NORMAL], [B_CREATE], [B_KH, B_RATES], [B_RESEND], [B_SUP_ADD, B_SUP_EDIT, B_SUP_LIST], [B_BILLNO, B_CUSTOMER], [B_HISTORY, B_MONTH]],
    resize_keyboard=True,
)

(L_PDF, L_PDF_OK, L_VEH, L_FROM, L_TO, L_AMT, N_VEH, N_ROUTE, N_AMT, N_MORE,
 ASK_SUP, ASK_NO, ASK_DATE, CONFIRM, S_FIELD, BILLNO_SET, C_FIELD, SE_PICK, SE_FIELD, SE_VALUE, H_MONTH, SE_PHOTO, ASK_SIGN, CB_VEH, CB_VENDOR, CB_FROMTO, CB_TRIPS, RS_NO, CB_INV, K_CLEAR, K_PICK, K_ACTION, R_EDIT) = range(33)

SUP_FIELDS = [
    ("name", "Supplier / gaadi malik ka NAAM likho:"),
    ("address", "Supplier ka ADDRESS likho:"),
    ("pan", "PAN number likho:"),
    ("mobile", "Mobile number likho:"),
    ("bank", "Bank ka naam likho (jaise PUNJAB NATIONAL BANK):"),
    ("account", "A/C number likho:"),
    ("ifsc", "IFSC code likho:"),
    ("beneficiary", "BENEFICIARY NAME likho (account holder ka naam). Supplier ka hi naam ho to '-' likho:"),
    ("signer", "DIGITAL SIGN me kiska NAAM aayega? Supplier ka hi naam ho to '-' likho:"),
]
SUP_LABELS = {"Naam": "name", "Address": "address", "PAN": "pan", "Mobile": "mobile",
              "Bank": "bank", "A/C No": "account", "IFSC": "ifsc", "Beneficiary": "beneficiary", "Sign Naam": "signer"}
CUS_FIELDS = [
    ("name", "Customer ka NAAM likho:"),
    ("gstin", "Customer GSTIN likho:"),
    ("address", "Customer ka ADDRESS likho:"),
]


# ---------- storage (har user ka alag folder) ----------
def udir():
    d = os.path.join(DATA_DIR, "users", str(CUR_UID.get()))
    os.makedirs(d, exist_ok=True)
    return d


def sign_dir():
    return os.path.join(udir(), "signs")


def inv_dir():
    return os.path.join(udir(), "invoices")


def data_file():
    return os.path.join(udir(), "data.json")


def load():
    if not os.path.exists(data_file()):
        return {"suppliers": [], "customer": DEFAULT_CUSTOMER, "next_bill_no": START_BILL_NO, "bills": [],
                "rates": {}, "khata": {}}
    with open(data_file(), encoding="utf-8") as f:
        return json.load(f)


def save(data):
    tmp = data_file() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, data_file())


def migrate_legacy(uid):
    """Purana (single-user) data pehle owner ko, owner set na ho to pehle aane wale user ko."""
    if not os.path.exists(LEGACY_FILE) or (OWNER and str(uid) != OWNER):
        return
    dst = udir()
    if os.path.exists(os.path.join(dst, "data.json")):
        return
    shutil.move(LEGACY_FILE, os.path.join(dst, "data.json"))
    for sub in ("signs", "invoices"):
        if os.path.isdir(os.path.join(DATA_DIR, sub)):
            shutil.move(os.path.join(DATA_DIR, sub), os.path.join(dst, sub))
    log.info("legacy data moved to user %s", uid)


async def set_user(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.effective_user:
        CUR_UID.set(update.effective_user.id)
        migrate_legacy(update.effective_user.id)


# ---------- helpers ----------
def kb(rows):
    return ReplyKeyboardMarkup(rows + [[B_CANCEL]], resize_keyboard=True)


def allowed(update: Update):
    return not ALLOWED or update.effective_user.id in ALLOWED


def parse_amount(s):
    s = s.replace(",", "").replace("/-", "").replace("Rs", "").replace("₹", "").strip()
    return float(s) if re.fullmatch(r"\d+(\.\d+)?", s) else None


def parse_date(s, fmt_out="%d-%m-%Y"):
    for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%d.%m.%Y", "%d-%m-%y", "%d/%m/%y"):
        try:
            return datetime.strptime(s.strip(), fmt).strftime(fmt_out)
        except ValueError:
            pass
    return None


def money(n):
    return f"{int(n)}/-" if float(n).is_integer() else f"{n:.2f}/-"


async def guard(update: Update):
    if allowed(update):
        return True
    await update.message.reply_text(f"Aapko is bot ki permission nahi hai. Aapka ID: {update.effective_user.id}")
    return False


# ---------- basic commands ----------
async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await guard(update):
        return ConversationHandler.END
    ctx.user_data.clear()
    await update.message.reply_text(
        "Namaste! Main gaadi ka bill banane wala bot hoon.\n\n"
        f"- {B_LOCAL_PDF}: challan wali PDF bhejo, main padh ke PERIOD wala bill bana dunga\n"
        f"- {B_LOCAL_MAN}: gaadi no, BILL PERIOD (date se date), amount khud batao\n"
        f"- {B_NORMAL}: trip ka bill (gaadi no, ROUTE jaise DANKUNI TO PETRAPOLE, amount)\n"
        f"- {B_CREATE}: challan wali sheet (CHALAN NO, DATE, LOCATION, WEIGHT, FRT, TOLL) + INVOICE bhi\n"
        f"- {B_KH}: roz ke trip jodte raho, mahine ke end me ek click me bill\n"
        f"- {B_RATES}: location ka FRT/TOLL yaad rakho, fir sirf weight likhna\n"
        f"- {B_RESEND}: bill number likho, purana invoice PDF dobara mil jayega\n\n"
        "Har user ka data alag rehta hai. Pehli baar ho to pehle 'Supplier Add' karo.",
        reply_markup=MENU,
    )
    return ConversationHandler.END


async def cancel(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ctx.user_data.clear()
    await update.message.reply_text("Cancel ho gaya.", reply_markup=MENU)
    return ConversationHandler.END


async def myid(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(f"Aapka Telegram ID: {update.effective_user.id}")


async def supplier_list(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await guard(update):
        return
    sups = load()["suppliers"]
    if not sups:
        await update.message.reply_text("Abhi koi supplier save nahi hai. 'Supplier Add' dabao.", reply_markup=MENU)
        return
    lines = [f"{i + 1}. {s['name']} | PAN {s['pan']} | {s['bank']} A/C {s['account']} | Beneficiary: {s.get('beneficiary') or s['name']} | Sign: {s.get('signer') or s['name']}"
             for i, s in enumerate(sups)]
    await update.message.reply_text(
        "Saved suppliers:\n" + "\n".join(lines) + "\n\nHatane ke liye: /delsupplier <number>", reply_markup=MENU
    )


async def del_supplier(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await guard(update):
        return
    data = load()
    try:
        idx = int(ctx.args[0]) - 1
        if idx < 0:
            raise ValueError
        removed = data["suppliers"].pop(idx)
    except (IndexError, ValueError):
        await update.message.reply_text("Aise likho: /delsupplier 2")
        return
    save(data)
    await update.message.reply_text(f"{removed['name']} hata diya gaya.", reply_markup=MENU)


async def history(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await guard(update):
        return
    bills = load()["bills"][-15:]
    if not bills:
        await update.message.reply_text("Abhi tak koi bill nahi bana.", reply_markup=MENU)
        return
    lines = [f"BILL {b['bill_no']} | {b['date']} | {b['type'].upper()} | {b['supplier']} | {b['vehicle']} | {money(b['total'])}"
             for b in reversed(bills)]
    await update.message.reply_text("Last bills:\n" + "\n".join(lines), reply_markup=MENU)


# ---------- supplier add ----------
async def sup_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await guard(update):
        return ConversationHandler.END
    ctx.user_data.clear()
    ctx.user_data.update(form="sup", step=0, rec={})
    await update.message.reply_text(SUP_FIELDS[0][1], reply_markup=kb([]))
    return S_FIELD


async def cus_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await guard(update):
        return ConversationHandler.END
    cu = load()["customer"]
    ctx.user_data.clear()
    ctx.user_data.update(form="cus", step=0, rec={})
    await update.message.reply_text(
        f"Abhi ka customer:\n{cu['name']}\nGSTIN: {cu['gstin']}\n{cu['address']}\n\n{CUS_FIELDS[0][1]}",
        reply_markup=kb([]),
    )
    return C_FIELD


async def form_field(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ud = ctx.user_data
    fields = SUP_FIELDS if ud["form"] == "sup" else CUS_FIELDS
    key = fields[ud["step"]][0]
    ud["rec"][key] = update.message.text.strip().upper()
    ud["step"] += 1
    if ud["step"] < len(fields):
        await update.message.reply_text(fields[ud["step"]][1])
        return S_FIELD if ud["form"] == "sup" else C_FIELD
    data = load()
    rec = ud["rec"]
    if ud["form"] == "sup":
        for k in ("beneficiary", "signer"):
            if rec.get(k, "-") in ("-", ""):
                rec[k] = rec["name"]
        data["suppliers"].append(rec)
        msg = f"Supplier save ho gaya: {rec['name']}"
    else:
        data["customer"] = rec
        msg = f"Customer update ho gaya: {rec['name']}"
    save(data)
    ud.clear()
    await update.message.reply_text(msg, reply_markup=MENU)
    return ConversationHandler.END


# ---------- monthly summary ----------
async def month_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await guard(update):
        return ConversationHandler.END
    ctx.user_data.clear()
    now = datetime.now(IST)
    prev = (now.replace(day=1) - timedelta(days=1))
    await update.message.reply_text(
        "Kis mahine ka hisaab? Button dabao ya likho (jaise 11-2026):",
        reply_markup=kb([[now.strftime("%m-%Y"), prev.strftime("%m-%Y")]]),
    )
    return H_MONTH


async def month_got(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    m = re.fullmatch(r"\s*(\d{1,2})\s*[-/.]\s*(\d{4})\s*", update.message.text)
    if not m or not 1 <= int(m.group(1)) <= 12:
        await update.message.reply_text("Aise likho: 11-2026")
        return H_MONTH
    mm = f"{int(m.group(1)):02d}-{m.group(2)}"
    bills = [b for b in load()["bills"] if b["date"][3:] == mm]
    if not bills:
        await update.message.reply_text(f"{mm} me koi bill nahi mila.", reply_markup=MENU)
        return ConversationHandler.END
    msg = month_text(mm, bills, money)
    for i in range(0, len(msg), 4000):
        await update.message.reply_text(msg[i:i + 4000])
    with tempfile.TemporaryDirectory() as d:
        path = build_excel(mm, bills, os.path.join(d, f"HISAAB_{mm}.xlsx"))
        with open(path, "rb") as f:
            await update.message.reply_document(f, filename=f"HISAAB_{mm}.xlsx", caption=f"{mm} ka Excel", reply_markup=MENU)
    return ConversationHandler.END


# ---------- supplier edit ----------
async def sup_edit_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await guard(update):
        return ConversationHandler.END
    sups = load()["suppliers"]
    if not sups:
        await update.message.reply_text("Abhi koi supplier save nahi hai.", reply_markup=MENU)
        return ConversationHandler.END
    ctx.user_data.clear()
    rows = [[f"{i + 1}. {s['name']}"] for i, s in enumerate(sups)]
    await update.message.reply_text("Kaunsa supplier edit karna hai?", reply_markup=kb(rows))
    return SE_PICK


def sup_details(s):
    return "\n".join(f"{lab}: {s.get(key) or (s['name'] if key in ('beneficiary', 'signer') else '')}" for lab, key in SUP_LABELS.items())


async def sup_edit_pick(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    sups = load()["suppliers"]
    m = re.match(r"^\s*(\d+)", update.message.text)
    if not m or not (1 <= int(m.group(1)) <= len(sups)):
        await update.message.reply_text("Neeche list me se supplier chuno.")
        return SE_PICK
    ctx.user_data["edit_idx"] = int(m.group(1)) - 1
    return await sup_edit_ask_field(update, ctx, sups[ctx.user_data["edit_idx"]])


async def sup_edit_ask_field(update, ctx, s):
    labels = list(SUP_LABELS)
    rows = [labels[i:i + 3] for i in range(0, len(labels), 3)] + [[B_PHOTO_ADD, B_PHOTO_DEL], ["Ho Gaya"]]
    photo = "HAI" if sign_path(s) else "NAHI HAI"
    await update.message.reply_text(f"{sup_details(s)}\nSign Photo: {photo}\n\nKya badalna hai? Chuno:", reply_markup=kb(rows))
    return SE_FIELD


async def sup_edit_field(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    t = update.message.text.strip()
    if t == "Ho Gaya":
        ctx.user_data.clear()
        await update.message.reply_text("Supplier update ho gaya.", reply_markup=MENU)
        return ConversationHandler.END
    if t == B_PHOTO_ADD:
        await update.message.reply_text(
            "Safed kagaz pe kiye hue asli sign ki saaf PHOTO bhejo (sign ke aas-paas kuch aur na ho).", reply_markup=kb([])
        )
        return SE_PHOTO
    if t == B_PHOTO_DEL:
        data = load()
        sup = data["suppliers"][ctx.user_data["edit_idx"]]
        if sign_path(sup):
            os.remove(sign_path(sup))
        sup.pop("sign_photo", None)
        save(data)
        await update.message.reply_text("Sign photo hata di.")
        return await sup_edit_ask_field(update, ctx, sup)
    if t not in SUP_LABELS:
        await update.message.reply_text("Neeche ke button me se chuno.")
        return SE_FIELD
    ctx.user_data["edit_key"] = SUP_LABELS[t]
    await update.message.reply_text(f"Naya {t} likho:", reply_markup=kb([]))
    return SE_VALUE


def sign_path(sup):
    f = sup.get("sign_photo")
    p = os.path.join(sign_dir(), f) if f else None
    return p if p and os.path.exists(p) else None


async def sup_edit_photo(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    tg_file = msg.photo[-1] if msg.photo else msg.document
    os.makedirs(sign_dir(), exist_ok=True)
    data = load()
    sup = data["suppliers"][ctx.user_data["edit_idx"]]
    old = sign_path(sup)
    fname = f"sign_{int(datetime.now().timestamp() * 1000)}.png"
    with tempfile.TemporaryDirectory() as d:
        raw = os.path.join(d, "raw")
        await (await tg_file.get_file()).download_to_drive(raw)
        try:
            prepare_sign(raw, os.path.join(sign_dir(), fname))
        except Exception as e:
            log.warning("sign photo failed: %s", e)
            await msg.reply_text("Photo samajh nahi aayi. Safed kagaz pe saaf sign ki photo dobara bhejo.")
            return SE_PHOTO
    if old:
        os.remove(old)
    sup["sign_photo"] = fname
    save(data)
    with open(os.path.join(sign_dir(), fname), "rb") as f:
        await msg.reply_document(f, filename="sign.png", caption="Sign save ho gaya. Bill me aisa dikhega.")
    return await sup_edit_ask_field(update, ctx, sup)


async def sup_edit_photo_wait(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.message.text == "Ho Gaya":
        return await sup_edit_ask_field(update, ctx, load()["suppliers"][ctx.user_data["edit_idx"]])
    await update.message.reply_text("Sign ki PHOTO bhejo (ya wapas jaane ke liye 'Ho Gaya').", reply_markup=kb([["Ho Gaya"]]))
    return SE_PHOTO


async def sup_edit_value(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    data = load()
    s = data["suppliers"][ctx.user_data["edit_idx"]]
    key = ctx.user_data["edit_key"]
    s[key] = update.message.text.strip().upper()
    if key in ("beneficiary", "signer") and s[key] == "-":
        s[key] = s["name"]
    save(data)
    await update.message.reply_text("Save ho gaya.")
    return await sup_edit_ask_field(update, ctx, s)


# ---------- bill no set ----------
async def billno_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await guard(update):
        return ConversationHandler.END
    await update.message.reply_text(
        f"Agla bill number abhi {load()['next_bill_no']:03d} hai. Naya starting number likho (jaise 061):",
        reply_markup=kb([]),
    )
    return BILLNO_SET


async def billno_set(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    t = update.message.text.strip()
    if not t.isdigit():
        await update.message.reply_text("Sirf number likho, jaise 061")
        return BILLNO_SET
    data = load()
    data["next_bill_no"] = int(t)
    save(data)
    await update.message.reply_text(f"Theek hai, agla bill number {int(t):03d} hoga.", reply_markup=MENU)
    return ConversationHandler.END


# ---------- local bill: PDF ----------
async def local_pdf_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await guard(update):
        return ConversationHandler.END
    ctx.user_data.clear()
    await update.message.reply_text("Challan wali PDF file bhejo (jo 4C se khulti hai).", reply_markup=kb([]))
    return L_PDF


async def local_pdf_received(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await guard(update):
        return ConversationHandler.END
    doc = update.message.document
    if not doc or not (doc.file_name or "").lower().endswith(".pdf"):
        await update.message.reply_text("Ye PDF nahi lag rahi. PDF file hi bhejo.")
        return L_PDF
    await update.message.reply_text("PDF padh raha hoon...")
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "in.pdf")
        await (await doc.get_file()).download_to_drive(path)
        try:
            info = read_challan_pdf(path)
        except Exception as e:
            log.warning("pdf read failed: %s", e)
            await update.message.reply_text(
                f"PDF padh nahi paaya: {e}\nKoi baat nahi, manual bhar lo. Gaadi number likho:", reply_markup=kb([])
            )
            ctx.user_data.clear()
            ctx.user_data["type"] = "local"
            return L_VEH
    ctx.user_data.clear()
    ctx.user_data.update(type="local", pdf=info)
    trips = "\n".join(f"  {t['date']}  {money(t['amount'])}" for t in info["trips"])
    await update.message.reply_text(
        f"PDF se ye mila:\nGaadi No: {info['vehicle'] or '(nahi mila)'}\nTrips: {len(info['trips'])}\n{trips}\n"
        f"Period: {info['period']}\nTotal: {money(info['total'])}\n\nKya banana hai?",
        reply_markup=kb([[B_PDF_INV], [B_MANUAL]]),
    )
    return L_PDF_OK


async def local_pdf_ok(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    t = update.message.text
    if t == B_MANUAL:
        await update.message.reply_text("Theek hai. Gaadi number likho (jaise WB11F5757):", reply_markup=kb([]))
        return L_VEH
    info = ctx.user_data["pdf"]
    if t != B_PDF_INV:
        await update.message.reply_text("Neeche ka button dabao.")
        return L_PDF_OK
    if not info["vehicle"]:
        ctx.user_data.update(period=info["period"], amount=info["total"])
        await update.message.reply_text("PDF me gaadi number nahi mila. Gaadi number likho:", reply_markup=kb([]))
        ctx.user_data["veh_only"] = True
        return L_VEH
    ctx.user_data["period"] = info["period"]
    ctx.user_data["rows"] = [{"particulars": info["vehicle"], "detail": info["period"], "amount": info["total"]}]
    return await ask_supplier(update, ctx)


# ---------- local bill: manual ----------
async def local_man_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await guard(update):
        return ConversationHandler.END
    ctx.user_data.clear()
    ctx.user_data["type"] = "local"
    await update.message.reply_text("Gaadi number likho (jaise WB11F5757):", reply_markup=kb([]))
    return L_VEH


async def local_veh(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ud = ctx.user_data
    ud["vehicle"] = update.message.text.strip().upper().replace(" ", "")
    if ud.pop("veh_only", False):
        ud["rows"] = [{"particulars": ud["vehicle"], "detail": ud["period"], "amount": ud["amount"]}]
        return await ask_supplier(update, ctx)
    await update.message.reply_text(
        "BILL PERIOD kis DATE se shuru? (jaise 03/08/2026)\nYa poora ek saath likho: 03/08/2026 TO 16/08/2026"
    )
    return L_FROM


DATE_RE = re.compile(r"\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}")


async def local_from(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    found = DATE_RE.findall(update.message.text)
    if len(found) == 2 and all(parse_date(x) for x in found):
        a, b = (parse_date(x, "%d/%m/%Y") for x in found)
        ctx.user_data["period"] = f"{a} TO {b}"
        await update.message.reply_text(f"Period: {a} TO {b}\nTotal AMOUNT kitna hai? (jaise 98500)")
        return L_AMT
    d = parse_date(update.message.text, "%d/%m/%Y")
    if not d:
        await update.message.reply_text("Date aise likho: 03/08/2026")
        return L_FROM
    ctx.user_data["from"] = d
    await update.message.reply_text("Period kis DATE tak? (jaise 16/08/2026)")
    return L_TO


async def local_to(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    d = parse_date(update.message.text, "%d/%m/%Y")
    if not d:
        await update.message.reply_text("Date aise likho: 16/08/2026")
        return L_TO
    ctx.user_data["period"] = f"{ctx.user_data['from']} TO {d}"
    await update.message.reply_text("Total AMOUNT kitna hai? (jaise 98500)")
    return L_AMT


async def local_amt(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    a = parse_amount(update.message.text)
    if a is None:
        await update.message.reply_text("Sirf number likho, jaise 98500")
        return L_AMT
    ud = ctx.user_data
    ud["rows"] = [{"particulars": ud["vehicle"], "detail": ud["period"], "amount": a}]
    return await ask_supplier(update, ctx)


# ---------- normal bill ----------
async def normal_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await guard(update):
        return ConversationHandler.END
    ctx.user_data.clear()
    ctx.user_data.update(type="normal", rows=[])
    await update.message.reply_text("Gaadi number likho (jaise WB11P7782):", reply_markup=kb([]))
    return N_VEH


async def normal_veh(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ctx.user_data["cur_veh"] = update.message.text.strip().upper().replace(" ", "")
    await update.message.reply_text("Route likho (jaise DANKUNI TO PETRAPOLE):")
    return N_ROUTE


async def normal_route(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if DATE_RE.search(update.message.text):
        await update.message.reply_text(
            "Ye DATE lag rahi hai. Normal bill me ROUTE likhna hai (jaise DANKUNI TO PETRAPOLE).\n"
            f"Period wala bill chahiye to Cancel karke '{B_LOCAL_MAN}' ya '{B_LOCAL_PDF}' dabao."
        )
        return N_ROUTE
    ctx.user_data["cur_route"] = update.message.text.strip().upper()
    await update.message.reply_text("AMOUNT kitna hai? (jaise 19000)")
    return N_AMT


async def normal_amt(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    a = parse_amount(update.message.text)
    if a is None:
        await update.message.reply_text("Sirf number likho, jaise 19000")
        return N_AMT
    ud = ctx.user_data
    ud["rows"].append({"particulars": ud["cur_veh"], "detail": ud["cur_route"], "amount": a})
    if len(ud["rows"]) >= 9:
        return await ask_supplier(update, ctx)
    await update.message.reply_text(
        f"Trip {len(ud['rows'])} add ho gaya. Aur trip add karna hai?", reply_markup=kb([[B_MORE, B_DONE]])
    )
    return N_MORE


async def normal_more(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.message.text == B_MORE:
        last = ctx.user_data["rows"][-1]["particulars"]
        await update.message.reply_text(f"Gaadi number likho (pichla: {last}):", reply_markup=kb([[last]]))
        return N_VEH
    return await ask_supplier(update, ctx)


# ---------- common steps ----------
async def ask_supplier(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    sups = load()["suppliers"]
    if not sups:
        ctx.user_data.clear()
        await update.message.reply_text("Pehle 'Supplier Add' karo, fir bill banao.", reply_markup=MENU)
        return ConversationHandler.END
    rows = [[f"{i + 1}. {s['name']}"] for i, s in enumerate(sups)]
    await update.message.reply_text("Kis SUPPLIER ka bill hai? Chuno:", reply_markup=kb(rows))
    return ASK_SUP


async def got_supplier(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    sups = load()["suppliers"]
    m = re.match(r"^\s*(\d+)", update.message.text)
    if not m or not (1 <= int(m.group(1)) <= len(sups)):
        await update.message.reply_text("Neeche list me se supplier chuno.")
        return ASK_SUP
    ctx.user_data["supplier"] = sups[int(m.group(1)) - 1]
    return await ask_billno(update, ctx)


async def ask_billno(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    nxt = load()["next_bill_no"]
    await update.message.reply_text(
        "BILL NUMBER? Auto wala button dabao ya khud number likho:", reply_markup=kb([[f"Auto: {nxt:03d}"]])
    )
    return ASK_NO


async def got_billno(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    t = update.message.text.replace("Auto:", "").strip()
    if not t.isdigit():
        await update.message.reply_text("Sirf number likho (jaise 061) ya Auto button dabao.")
        return ASK_NO
    ctx.user_data["bill_no"] = f"{int(t):03d}"
    today = datetime.now(IST).strftime("%d-%m-%Y")
    await update.message.reply_text(
        "INVOICE DATE? Aaj ki date dabao ya likho (jaise 29-08-2026):", reply_markup=kb([[f"Aaj: {today}"]])
    )
    return ASK_DATE


async def got_date(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    d = parse_date(update.message.text.replace("Aaj:", ""))
    if not d:
        await update.message.reply_text("Date aise likho: 29-08-2026")
        return ASK_DATE
    ud = ctx.user_data
    ud["date"] = d
    ud["sign_mode"] = "text"
    if sign_path(ud["supplier"]):
        await update.message.reply_text("SIGN kaisa lagana hai?", reply_markup=kb([[B_SIGN_TEXT], [B_SIGN_PHOTO]]))
        return ASK_SIGN
    return await show_summary(update, ctx)


async def got_sign(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    t = update.message.text
    if t not in (B_SIGN_TEXT, B_SIGN_PHOTO):
        await update.message.reply_text("Neeche ke button me se chuno.")
        return ASK_SIGN
    ctx.user_data["sign_mode"] = "photo" if t == B_SIGN_PHOTO else "text"
    return await show_summary(update, ctx)


async def show_summary(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ud = ctx.user_data
    d = ud["date"]
    rows = "\n".join(f"  {i + 1}. {r['particulars']} | {r['detail']} | {money(r['amount'])}" for i, r in enumerate(ud["rows"]))
    if ud["type"] == "local":
        rows = f"BILLPERIOD: {ud['period']}\n" + rows
    total = sum(r["amount"] for r in ud["rows"])
    await update.message.reply_text(
        f"Check karo:\nType: {'LOCAL BILL (PERIOD wala)' if ud['type'] == 'local' else 'NORMAL BILL (ROUTE wala)'}\nSupplier: {ud['supplier']['name']}\n"
        f"Bill No: {ud['bill_no']}\nDate: {d}\n{rows}\nPayable: {money(total)}\n"
        f"Sign: {'ASLI SIGN PHOTO' if ud['sign_mode'] == 'photo' else 'DIGITAL SIGN'}\n\nBill bana doon?",
        reply_markup=kb([[B_OK]]),
    )
    return CONFIRM


async def confirm(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if update.message.text != B_OK:
        await update.message.reply_text("'Haan, Bill Banao' dabao ya Cancel karo.")
        return CONFIRM
    ud = ctx.user_data
    data = load()
    bill = {
        "type": ud["type"], "supplier": ud["supplier"], "customer": data["customer"],
        "bill_no": ud["bill_no"], "date": ud["date"], "period": ud.get("period", ""), "rows": ud["rows"],
        "sign_photo": sign_path(ud["supplier"]) if ud.get("sign_mode") == "photo" else None,
    }
    now = datetime.now(IST)
    sign_time = datetime.strptime(ud["date"], "%d-%m-%Y").strftime("%Y.%m.%d") + "  " + now.strftime("%H:%M:%S")
    vehicle = ud["rows"][0]["particulars"]
    fname = f"BILL_{ud['bill_no']}_{vehicle}.pdf"
    os.makedirs(inv_dir(), exist_ok=True)
    path = render_invoice(bill, os.path.join(inv_dir(), fname), sign_time)
    with open(path, "rb") as f:
        await update.message.reply_document(f, filename=fname, caption=f"INVOICE BILL {ud['bill_no']} taiyaar hai.")
    data["next_bill_no"] = max(data["next_bill_no"], int(ud["bill_no"]) + 1)
    data["bills"].append({
        "bill_no": ud["bill_no"], "date": ud["date"], "type": ud["type"], "supplier": ud["supplier"]["name"],
        "vehicle": vehicle, "detail": " / ".join(r["detail"] for r in ud["rows"]), "total": sum(r["amount"] for r in ud["rows"]), "created": now.isoformat(), "file": fname,
    })
    save(data)
    ud.clear()
    await update.message.reply_text(f"Agla bill number {data['next_bill_no']:03d} hoga.", reply_markup=MENU)
    return ConversationHandler.END


# ---------- resend old invoice ----------
async def resend_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await guard(update):
        return ConversationHandler.END
    ctx.user_data.clear()
    last = [b["bill_no"] for b in load()["bills"] if b.get("file")][-4:]
    await update.message.reply_text("Kaunsa BILL NUMBER chahiye? Likho (jaise 061):", reply_markup=kb([last] if last else []))
    return RS_NO


async def resend_got(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    t = update.message.text.strip()
    if not t.isdigit():
        await update.message.reply_text("Sirf number likho, jaise 061")
        return RS_NO
    no = f"{int(t):03d}"
    found = [b for b in load()["bills"] if b["bill_no"] == no and b.get("file")
             and os.path.exists(os.path.join(inv_dir(), b["file"]))]
    if not found:
        old = any(b["bill_no"] == no for b in load()["bills"])
        why = "purana hai, iska PDF save nahi hua tha (ye feature aane se pehle bana tha)" if old else "nahi mila"
        await update.message.reply_text(f"BILL {no} {why}. Doosra number likho ya Cancel dabao.")
        return RS_NO
    for b in {b["file"]: b for b in found}.values():
        with open(os.path.join(inv_dir(), b["file"]), "rb") as f:
            await update.message.reply_document(
                f, filename=b["file"], caption=f"BILL {no} | {b['date']} | {b['supplier']} | {money(b['total'])}"
            )
    await update.message.reply_text("Ye raha aapka bill.", reply_markup=MENU)
    return ConversationHandler.END


# ---------- create bill (challan sheet) + khata ----------
CB_HELP = (
    "Har TRIP ek line me likho:\n"
    "CHALAN_NO  DATE  LOCATION  WEIGHT  FRT  TOLL\n"
    "Jaise: 8142612015790 2/11/2026 BARSAT 4599 6500 900\n\n"
    "Location ka rate ek baar likh diya to agli baar sirf itna kaafi hai:\n"
    "8142612016355 6/11/2026 BARSAT 4546\n\n"
    "Ek message me kai line bhej sakte ho.\n"
    "Line hatao: del 3   |   Line badlo: edit 3 <poori line>   |   Sab dekho: list"
)


def trips_kb(ud):
    done = B_KH_SAVE if ud.get("mode") == "khata" else B_CB_DONE
    return kb([[done], [B_CB_UNDO, B_LIST]])


def trips_list(trips):
    if not trips:
        return "Abhi koi trip nahi hai."
    lines = [fmt_trip(i + 1, t) for i, t in enumerate(trips)]
    return "\n".join(lines) + f"\n\nTotal trips: {len(trips)} | TOTAL AMT: {money(sum(t['frt'] for t in trips))}"


def persist_khata(ud):
    if ud.get("mode") != "khata":
        return
    data = load()
    data.setdefault("khata", {})[ud["vehicle"]] = {"frm": ud["frm"], "to": ud["to"], "trips": ud["trips"]}
    save(data)


def learn_rates(trips):
    data = load()
    rates = data.setdefault("rates", {})
    for t in trips:
        rates[t["location"]] = {"frt": t["frt"], "toll": t["toll"]}
    save(data)


async def cb_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await guard(update):
        return ConversationHandler.END
    ctx.user_data.clear()
    ctx.user_data.update(trips=[], mode="create")
    await update.message.reply_text("CREATE BILL: Gaadi number likho (jaise WB23E3087):", reply_markup=kb([]))
    return CB_VEH


async def cb_veh(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ctx.user_data["vehicle"] = update.message.text.strip().upper().replace(" ", "")
    return await ask_vendor(update, ctx)


async def ask_vendor(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    rows = [[f"{i + 1}. {s['name']}"] for i, s in enumerate(load()["suppliers"])]
    await update.message.reply_text(
        "VENDOR NAME / PAN / PHONE bharna hai? Supplier chuno ya khaali chhodo:", reply_markup=kb([[B_BLANK]] + rows)
    )
    return CB_VENDOR


async def cb_vendor(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    t = update.message.text
    sups = load()["suppliers"]
    m = re.match(r"^\s*(\d+)", t)
    if t != B_BLANK and not (m and 1 <= int(m.group(1)) <= len(sups)):
        await update.message.reply_text("Neeche ke button me se chuno.")
        return CB_VENDOR
    ud = ctx.user_data
    if t != B_BLANK:
        s = sups[int(m.group(1)) - 1]
        ud.update(vendor=s["name"], pan=s["pan"], phone=s["mobile"], supplier=s)
    if ud.get("ready"):
        return await cb_make(update, ctx)
    await update.message.reply_text("FROM aur TO code likho (jaise 814 9999):", reply_markup=kb([["814 9999"]]))
    return CB_FROMTO


async def cb_fromto(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    tok = update.message.text.split()
    if len(tok) != 2:
        await update.message.reply_text("Do cheez likho, jaise: 814 9999")
        return CB_FROMTO
    ud = ctx.user_data
    ud.update(frm=tok[0].upper(), to=tok[1].upper())
    persist_khata(ud)
    await update.message.reply_text(CB_HELP, reply_markup=trips_kb(ud))
    return CB_TRIPS


async def cb_trips(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ud = ctx.user_data
    t = update.message.text.strip()
    low = t.lower()
    if t == B_CB_DONE:
        if not ud["trips"]:
            await update.message.reply_text("Pehle kam se kam ek trip likho.")
            return CB_TRIPS
        if ud.get("mode") == "khata":
            persist_khata(ud)
            ud["ready"] = True
            return await ask_vendor(update, ctx)
        return await cb_make(update, ctx)
    if t == B_KH_SAVE:
        persist_khata(ud)
        ud.clear()
        await update.message.reply_text("Khata save ho gaya. Jab chaho 'Gaadi Khata' se aur trip jodo ya bill banao.",
                                        reply_markup=MENU)
        return ConversationHandler.END
    if t == B_LIST or low == "list":
        await update.message.reply_text(trips_list(ud["trips"]))
        return CB_TRIPS
    m = re.fullmatch(r"(?:del|delete|hatao)\s+(\d+)", low)
    if t == B_CB_UNDO or m:
        idx = len(ud["trips"]) if t == B_CB_UNDO else int(m.group(1))
        if not 1 <= idx <= len(ud["trips"]):
            await update.message.reply_text("Ye line number nahi hai." if ud["trips"] else "Koi trip nahi hai hatane ke liye.")
            return CB_TRIPS
        gone = ud["trips"].pop(idx - 1)
        persist_khata(ud)
        await update.message.reply_text(f"Hata diya: {gone['challan']} {gone['date']} {gone['location']}\n\n{trips_list(ud['trips'])}")
        return CB_TRIPS
    rates = load().get("rates", {})
    m = re.fullmatch(r"edit\s+(\d+)\s+(.+)", t, re.I | re.S)
    if m:
        idx = int(m.group(1))
        trip, err = parse_trip(m.group(2), ud["frm"], ud["to"], rates)
        if not 1 <= idx <= len(ud["trips"]) or not trip:
            await update.message.reply_text(f"Edit nahi hua: {err or 'line number galat'}")
            return CB_TRIPS
        ud["trips"][idx - 1] = trip
        learn_rates([trip])
        persist_khata(ud)
        await update.message.reply_text(f"Line {idx} badal di:\n{fmt_trip(idx, trip)}")
        return CB_TRIPS
    bad, added = [], []
    for line in [x for x in t.splitlines() if x.strip()]:
        trip, err = parse_trip(line, ud["frm"], ud["to"], rates)
        if trip:
            ud["trips"].append(trip)
            added.append(fmt_trip(len(ud["trips"]), trip))
            rates[trip["location"]] = {"frt": trip["frt"], "toll": trip["toll"]}
        else:
            bad.append(f"{line}  ({err})")
    if added:
        learn_rates([x for x in ud["trips"][-len(added):]])
        persist_khata(ud)
    total = sum(x["frt"] for x in ud["trips"])
    msg = ("Add hua (galat ho to 'del <no>' ya 'edit <no> ...'):\n" + "\n".join(added) + "\n\n" if added else "") + \
        f"Total trips: {len(ud['trips'])} | TOTAL AMT: {money(total)}"
    if bad:
        msg += "\n\nYe line nahi judi:\n" + "\n".join(bad) + "\n(order: CHALAN_NO DATE LOCATION WEIGHT FRT TOLL)"
    done = B_KH_SAVE if ud.get("mode") == "khata" else B_CB_DONE
    await update.message.reply_text(msg + f"\n\nAur trip likho ya '{done}' dabao.", reply_markup=trips_kb(ud))
    return CB_TRIPS


async def cb_make(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ud = ctx.user_data
    trips = sort_trips(ud["trips"])
    ud["trips"] = trips
    ud["period"] = period_of(trips)
    fname = f"CHALLAN_BILL_{ud['vehicle']}_{trips[-1]['date'].replace('/', '-')}.pdf"
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, fname)
        total = render_challan_bill(ud, path)
        with open(path, "rb") as f:
            await update.message.reply_document(
                f, filename=fname, caption=f"{ud['vehicle']} | {len(trips)} trip | TOTAL {money(total)}"
            )
    ud["challan_total"] = total
    await update.message.reply_text(
        f"Challan bill ban gaya. Isi ka INVOICE (Local, period {period_of(trips, True)}, {money(total)}) bhi banaun?",
        reply_markup=kb([[B_INV_YES], [B_INV_NO]]),
    )
    return CB_INV


async def cb_inv(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ud = ctx.user_data
    t = update.message.text
    if t not in (B_INV_YES, B_INV_NO):
        await update.message.reply_text("Neeche ke button me se chuno.")
        return CB_INV
    if ud.get("mode") == "khata" and not ud.get("khata_asked"):
        ud["khata_asked"] = True
        ud["want_inv"] = t == B_INV_YES
        await update.message.reply_text(
            f"{ud['vehicle']} ka khata khaali kar doon? (bill ban chuka hai)", reply_markup=kb([[B_KH_CLEAR], [B_KH_KEEP]])
        )
        return K_CLEAR
    return await cb_after(update, ctx, t == B_INV_YES)


async def k_clear(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ud = ctx.user_data
    t = update.message.text
    if t not in (B_KH_CLEAR, B_KH_KEEP):
        await update.message.reply_text("Neeche ke button me se chuno.")
        return K_CLEAR
    if t == B_KH_CLEAR:
        data = load()
        data.get("khata", {}).pop(ud["vehicle"], None)
        save(data)
        await update.message.reply_text("Khata khaali ho gaya.")
    return await cb_after(update, ctx, ud["want_inv"])


async def cb_after(update: Update, ctx: ContextTypes.DEFAULT_TYPE, want_inv):
    ud = ctx.user_data
    if not want_inv:
        ud.clear()
        await update.message.reply_text("Ho gaya.", reply_markup=MENU)
        return ConversationHandler.END
    period = period_of(ud["trips"], True)
    veh, total, sup = ud["vehicle"], ud["challan_total"], ud.get("supplier")
    ud.clear()
    ud.update(type="local", period=period, rows=[{"particulars": veh, "detail": period, "amount": total}])
    if sup:
        ud["supplier"] = sup
        return await ask_billno(update, ctx)
    return await ask_supplier(update, ctx)


# ---------- gaadi khata ----------
async def kh_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await guard(update):
        return ConversationHandler.END
    ctx.user_data.clear()
    kh = load().get("khata", {})
    rows = [[f"{v} ({len(k['trips'])} trip, {money(sum(t['frt'] for t in k['trips']))})"] for v, k in kh.items()]
    await update.message.reply_text(
        "GAADI KHATA: roz ke trip jodte raho, bill jab chaho tab banao.\nGaadi chuno ya naya gaadi number likho:",
        reply_markup=kb(rows),
    )
    return K_PICK


async def kh_pick(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    veh = update.message.text.split("(")[0].strip().upper().replace(" ", "")
    if not veh:
        await update.message.reply_text("Gaadi number likho.")
        return K_PICK
    ud = ctx.user_data
    k = load().get("khata", {}).get(veh)
    ud.update(mode="khata", vehicle=veh, trips=k["trips"] if k else [])
    if not k:
        await update.message.reply_text(f"{veh} ka naya khata. FROM aur TO code likho (jaise 814 9999):",
                                        reply_markup=kb([["814 9999"]]))
        return CB_FROMTO
    ud.update(frm=k["frm"], to=k["to"])
    await update.message.reply_text(f"{veh} KHATA:\n{trips_list(ud['trips'])}\n\nKya karna hai?",
                                    reply_markup=kb([[B_KH_ADD], [B_KH_BILL], [B_KH_DEL]]))
    return K_ACTION


async def kh_action(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ud = ctx.user_data
    t = update.message.text
    if t == B_KH_ADD:
        await update.message.reply_text(CB_HELP, reply_markup=trips_kb(ud))
        return CB_TRIPS
    if t == B_KH_BILL:
        if not ud["trips"]:
            await update.message.reply_text("Khata me koi trip nahi hai.")
            return K_ACTION
        ud["ready"] = True
        return await ask_vendor(update, ctx)
    if t == B_KH_DEL:
        data = load()
        data.get("khata", {}).pop(ud["vehicle"], None)
        save(data)
        ud.clear()
        await update.message.reply_text("Khata mita diya.", reply_markup=MENU)
        return ConversationHandler.END
    await update.message.reply_text("Neeche ke button me se chuno.")
    return K_ACTION


# ---------- location rates ----------
async def rate_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await guard(update):
        return ConversationHandler.END
    ctx.user_data.clear()
    await update.message.reply_text(rate_text(), reply_markup=kb([["Ho Gaya"]]))
    return R_EDIT


def rate_text():
    rates = load().get("rates", {})
    body = "\n".join(f"{loc}: FRT {fmt_n(r['frt'])} | TOLL {fmt_n(r['toll'])}" for loc, r in sorted(rates.items())) or "Abhi koi rate save nahi."
    return (f"LOCATION RATE LIST:\n{body}\n\nNaya/badalna: BARSAT 6500 900\nHatana: del BARSAT\n"
            "(Trip daalte waqt bhi rate apne aap yaad ho jata hai)")


async def rate_edit(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    t = update.message.text.strip()
    if t == "Ho Gaya":
        await update.message.reply_text("Theek hai.", reply_markup=MENU)
        return ConversationHandler.END
    data = load()
    rates = data.setdefault("rates", {})
    m = re.fullmatch(r"(?:del|delete|hatao)\s+(.+)", t, re.I)
    if m:
        rates.pop(m.group(1).strip().upper(), None)
    else:
        tok = t.replace(",", "").split()
        nums = []
        while tok and len(nums) < 2 and re.fullmatch(r"\d+(\.\d+)?", tok[-1]):
            nums.insert(0, float(tok.pop()))
        if not tok or not nums:
            await update.message.reply_text("Aise likho: BARSAT 6500 900")
            return R_EDIT
        rates[" ".join(tok).upper()] = {"frt": nums[0], "toll": nums[1] if len(nums) > 1 else 0.0}
    save(data)
    await update.message.reply_text(rate_text())
    return R_EDIT


async def menu_jump(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ctx.user_data.clear()
    await (supplier_list if update.message.text == B_SUP_LIST else history)(update, ctx)
    return ConversationHandler.END


MENU_ONLY = f"^({re.escape(B_CANCEL)}|{re.escape(B_SUP_LIST)}|{re.escape(B_HISTORY)})$"


def txt(fn):
    return MessageHandler(filters.TEXT & ~filters.COMMAND & ~filters.Regex(MENU_ONLY), fn)


def btn(label, fn):
    return MessageHandler(filters.Regex(f"^{re.escape(label)}$"), fn)


def main():
    app = Application.builder().token(TOKEN).build()
    app.add_handler(TypeHandler(Update, set_user), group=-1)
    conv = ConversationHandler(
        entry_points=[
            btn(B_LOCAL_PDF, local_pdf_start),
            MessageHandler(filters.Document.PDF | filters.Document.FileExtension("pdf"), local_pdf_received),
            btn(B_LOCAL_MAN, local_man_start),
            btn(B_NORMAL, normal_start),
            btn(B_SUP_ADD, sup_start),
            btn(B_SUP_EDIT, sup_edit_start),
            btn(B_MONTH, month_start),
            btn(B_CUSTOMER, cus_start),
            btn(B_BILLNO, billno_start),
            btn(B_CREATE, cb_start),
            btn(B_RESEND, resend_start),
            btn(B_KH, kh_start),
            btn(B_RATES, rate_start),
        ],
        states={
            L_PDF: [MessageHandler(filters.Document.ALL, local_pdf_received)],
            L_PDF_OK: [txt(local_pdf_ok)],
            L_VEH: [txt(local_veh)],
            L_FROM: [txt(local_from)],
            L_TO: [txt(local_to)],
            L_AMT: [txt(local_amt)],
            N_VEH: [txt(normal_veh)],
            N_ROUTE: [txt(normal_route)],
            N_AMT: [txt(normal_amt)],
            N_MORE: [txt(normal_more)],
            ASK_SUP: [txt(got_supplier)],
            ASK_NO: [txt(got_billno)],
            ASK_DATE: [txt(got_date)],
            CONFIRM: [txt(confirm)],
            S_FIELD: [txt(form_field)],
            C_FIELD: [txt(form_field)],
            BILLNO_SET: [txt(billno_set)],
            SE_PICK: [txt(sup_edit_pick)],
            H_MONTH: [txt(month_got)],
            SE_PHOTO: [MessageHandler(filters.PHOTO | filters.Document.IMAGE, sup_edit_photo),
                       MessageHandler((filters.TEXT & ~filters.COMMAND & ~filters.Regex(MENU_ONLY)) | filters.Document.ALL,
                                      sup_edit_photo_wait)],
            ASK_SIGN: [txt(got_sign)],
            CB_VEH: [txt(cb_veh)],
            CB_VENDOR: [txt(cb_vendor)],
            CB_FROMTO: [txt(cb_fromto)],
            CB_TRIPS: [txt(cb_trips)],
            RS_NO: [txt(resend_got)],
            CB_INV: [txt(cb_inv)],
            K_CLEAR: [txt(k_clear)],
            K_PICK: [txt(kh_pick)],
            K_ACTION: [txt(kh_action)],
            R_EDIT: [txt(rate_edit)],
            SE_FIELD: [txt(sup_edit_field)],
            SE_VALUE: [txt(sup_edit_value)],
        },
        fallbacks=[CommandHandler("cancel", cancel), btn(B_CANCEL, cancel), CommandHandler("start", start),
                   btn(B_SUP_LIST, menu_jump), btn(B_HISTORY, menu_jump)],
        allow_reentry=True,
    )
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("myid", myid))
    app.add_handler(CommandHandler("delsupplier", del_supplier))
    app.add_handler(conv)
    app.add_handler(btn(B_SUP_LIST, supplier_list))
    app.add_handler(btn(B_HISTORY, history))
    app.add_handler(btn(B_CANCEL, cancel))
    log.info("Bill bot started")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
