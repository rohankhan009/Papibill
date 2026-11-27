# Gaadi Bill Telegram Bot

Local Bill (PERIOD wala, bill043 jaisa) aur Normal Bill (VEHICLE NO / route wala) PDF banata hai.

## Files
- `bot.py` – Telegram bot (main file)
- `invoice_pdf.py` – bill ka PDF design
- `pdf_reader.py` – 4C challan PDF padhne wala code
- `requirements.txt`, `Procfile`, `railway.toml` – Railway ke liye

## Railway pe host kaise karein
1. Ye `telegram_bot` folder GitHub repo me daalo (ya Railway CLI se upload karo).
2. Railway me **New Project → Deploy from GitHub** → ye repo chuno (agar folder repo ke andar hai to Settings → Root Directory = `telegram_bot`).
3. **Variables** tab me daalo:
   - `TELEGRAM_BOT_TOKEN` = BotFather wala token (zaroori)
   - `DATA_DIR` = `/data` (zaroori, taaki supplier aur bill number save rahe)
   - `START_BILL_NO` = `1` (optional; har naye user ka bill number 001 se shuru)
   - `OWNER_USER_ID` = aapka Telegram ID (optional; purana single-user data isi ID ko milega, warna jo pehle message karega usko)
   - `ALLOWED_USER_IDS` = apna Telegram ID (optional; bot me `/myid` bhejo to ID milega). Comma se kai ID de sakte ho. Khaali chhodoge to koi bhi bot use kar sakta hai.
4. Service → **Settings → Volumes → Add Volume**, mount path `/data`. (Iske bina har redeploy pe suppliers aur bill number mit jayenge.)
5. Deploy. Logs me `Bill bot started` dikhe to ho gaya.

Note: Ek token ek hi jagah chalna chahiye. Agar kisi aur jagah bhi bot chal raha hai to "Conflict" error aayega.

## Bot use kaise karein
- `/start` – menu
- **Supplier Add** – naam, address, PAN, mobile, bank, A/C, IFSC (pehli baar zaroor)
- **Supplier Edit** – kisi bhi supplier ka sirf ek field (mobile, bank, A/C, Beneficiary, Sign Naam) badlo; "Sign Photo Bhejo" se asli sign ki photo lagao. Bill banate waqt bot poochega: Digital Sign ya Asli Sign Photo
- **INVOICE - Local (PDF Bhejo)** – challan wali PDF bhejo → bot gaadi no, period (pehli se aakhri date), total padh lega → supplier, bill no, date → PDF
- **INVOICE - Local (Khud Bharo)** – gaadi no, period from/to, amount ek-ek karke
- **INVOICE - Normal (Route wala)** – gaadi no, route, amount (ek se zyada trip bhi add ho sakti hai, max 9)
- **CREATE BILL (Challan wala)** – gaadi no → vendor (ya khaali) → FROM TO (814 9999) → har trip ek line: `CHALAN_NO DATE LOCATION WEIGHT FRT TOLL` (kai line ek saath) → 'Bas, Bill Banao'
- **Gaadi Khata (Roz Trip Jodo)** – gaadi chuno/naya likho → roz trip jodo (khata save rehta hai) → 'Bill Banao (Khata se)' → challan sheet + INVOICE, khata khaali
- **Location Rate** – `BARSAT 6500 900` ek baar; fir trip me sirf `CHALAN DATE BARSAT WEIGHT`
- Trip list me: `del 3`, `edit 3 <line>`, `list`
- **Har user ka data alag** (users/<telegram id>/)
- **Bill Dobara Bhejo** – bill number likho, purana invoice PDF dobara
- **Bill No Set** – agla bill number badlo
- **Customer Badlo** – customer (default OM LOGISTICS) badlo
- **Purane Bill** – last 15 bills
- **Mahine Ka Hisaab** – mahina chuno (jaise 11-2026) → har supplier ke bills ki list + total message me, aur Excel file
- `/delsupplier 2` – supplier hatao, `/cancel` – beech me rokna

## Local pe chalana
```
pip install -r requirements.txt
export TELEGRAM_BOT_TOKEN=xxxx
python bot.py
```
