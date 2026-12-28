# Roofs by Nicholas CRM

The CRM for **Roofs by Nicholas** and **Tall City Exteriors**. It tracks customers, moves jobs through stages (including insurance claim stages), creates branded estimates and invoices as PDFs, emails them, and records check, cash and Zelle payments.

Right now it runs **on your Windows computer**. Your data stays on that computer. Later, the same code can go online with no rewrite (see "Going online later" at the bottom).

---

## 1. Install (one time)

1. **Unzip** the folder somewhere permanent, like `Documents\Roofs by Nicholas CRM`. Don't run it from inside the zip.
2. **Double-click `Start CRM`.**
   - If Windows shows *"Windows protected your PC"*, click **More info**, then **Run anyway**.
   - If Python isn't installed, the script installs it. When it says so, close the window and double-click **Start CRM** again. If the automatic install doesn't work, get Python from <https://www.python.org/downloads/> and check **"Add python.exe to PATH"** on the installer's first screen.
   - The first start takes about a minute while it sets itself up.
   - If Windows Firewall asks, click **Allow** for private networks. This lets your phone reach the CRM over your Wi-Fi.
3. Your browser opens the CRM. **Create your admin account.** Both companies and all job stages are set up for you.

## 2. Finish setup in Settings

**Settings → Roofs by Nicholas** (then do the same for **Tall City Exteriors**):

- **Logos.** Upload the wordmark (left side of the header) and the mascot logo (right side). Until you do, the company name is drawn in script and the caption "We top 'em all" stands in for the mascot.
- **Contact info, colors, estimate defaults, payment instructions.** Check these and adjust them. Tall City Exteriors needs its phone and address filled in.
- **Email.** This lets you send estimates and invoices from the app. Pick how the company's email is hosted.

### Email with Microsoft 365 (Outlook)

Microsoft is turning off plain-password sending for Microsoft 365, so the CRM signs in to your mailbox the modern way. You set this up once.

**A. Register the CRM with Microsoft (5 minutes, needs your Microsoft 365 admin sign-in)**

1. Go to <https://entra.microsoft.com> and sign in with your admin account.
2. Open **App registrations** (under Applications, or search for it at the top) and click **New registration**.
3. Fill it in:
   - **Name:** `Roofs by Nicholas CRM`
   - **Supported account types:** *Accounts in any organizational directory (multitenant)*. This lets one registration work for both companies, even if they're on separate Microsoft 365 accounts.
   - **Redirect URI:** leave it blank.
   - Click **Register**.
4. On the **Overview** page, copy the **Application (client) ID**.
5. Open **Authentication**, find **Allow public client flows**, set it to **Yes**, and **Save**.
6. Open **API permissions** → **Add a permission** → **Microsoft Graph** → **Delegated permissions**. Search for **Mail.Send**, check it, and click **Add permissions**. Then click **Grant admin consent** and confirm.

**B. Connect each company in the CRM**

1. Go to **Settings → Roofs by Nicholas → Email**, choose **Microsoft 365 / Outlook**, paste the client ID, and click **Save**.
2. Click **Connect Microsoft 365**. The CRM shows a short code.
3. Open **microsoft.com/devicelogin** on any device. Enter the code, sign in as **greg@roofsbynicholas.com**, and accept.
4. The CRM switches to *Connected as …*. Use **Send test** to confirm it works.
5. Repeat for **Tall City Exteriors**, signing in as **greg@tallcityexteriors.com**. Use the same client ID.

Sent estimates and invoices appear in that mailbox's **Sent Items**.

### Email with Gmail or Google Workspace

1. Go to your Google Account → **Security** and turn on **2-Step Verification**.
2. Search your Google Account for **App passwords**, create one called "CRM", and copy the 16-letter password.
3. In the CRM, choose **Gmail or other (SMTP)** and enter: server `smtp.gmail.com`, port `587`, username = your full email address, password = that app password. Click **Save**, then **Send test**.

Under **Settings → Job stages** you can rename, reorder, recolor and add stages. The ⚙ stages move on their own:

| When you… | the job moves to |
|---|---|
| email an estimate | Estimate Sent |
| mark an estimate accepted | Approved |
| email or mark an invoice sent | Invoiced |
| record payments that cover every invoice | Paid |

Under **More → Users** you can add crew or office staff and check which company each person works for (Roofs by Nicholas, Tall City Exteriors or both). Staff can see the user list and do everything except change Settings, add or edit users, and delete records.

**Companies** in the top bar opens a page for each company: its logos and contact info, active jobs, estimates out, sales this year, money owed, its pipeline, newest jobs, unpaid invoices and its team.

## 3. What's in it

- **Jobs board and job file.** Each job has a milestone bar (tap to move it) and tabs: Overview, Photos, Documents, Estimates, Orders, Invoices & costs, Insurance (insurance jobs only), Tasks and Activity. Call, text, map, photo and schedule buttons sit at the top.
- **Photos.** Take them right from your phone and sort them into Before, Damage, In progress, After and Other. You can add captions, swipe through them full screen, download them all, or make a branded **photo report PDF** for adjusters.
- **Documents.** Store permits, carrier scopes, measurement reports, contracts and warranties with each job.
- **Calendar.** Schedule inspections, adjuster meetings, estimate reviews, deliveries, installs and final walkthroughs, assigned to a person and/or a crew. There's a month view and an upcoming list.
- **Tasks.** To-dos with due dates and who's responsible. The red number on **Tasks** is what's due or overdue for you.
- **Estimates with e-signature.** Tap **Sign now, in person** and hand over your phone or tablet. The customer signs with a finger, and the signature, name and date go onto the estimate PDF. The job moves to Approved on its own. **Get signing link** makes a link you can text. Customers outside your Wi-Fi can use it once the CRM is online.
- **Material and work orders.** Built from the accepted estimate, without prices. Email them as PDFs to your supplier or crew. Marking a work order *Scheduled* puts the install on the calendar.
- **Job costing.** Record supplier invoices, crew pay, dumpsters and permits on each job to see gross profit and margin.
- **Insurance.** Track RCV, ACV, depreciation and deductible, plus supplements (pending, approved or denied) and what the carrier still owes.
- **Commissions.** Set each salesperson's rate in Settings → Users, as a % of contract or of gross profit. Track pending, approved and paid under More → Commissions.
- **Reports.** Sales and collections by month, results by lead source and by salesperson, money owed to you by age, the pipeline, and profit per job.
- **Owner dashboard.** Leads, appointments, estimates sent, sold, close rate, collected and profit for the week, month or year, compared with the period before.
- **Calls, texts and emails.** Call and Text on a job use your own phone; text templates fill in the customer's name. Log the outcome and it lands in the job's Activity. Email sends from the CRM.
- **Contracts with e-signature.** Insurance agreement, roofing contract, inspection agreement and fence contract, with initials and signature. Texas notices included. *Have an attorney review the wording before you use them.*
- **Camera.** The camera button on a job takes photo after photo and files each one in the album you pick. The live camera needs the online (https) version; on the PC it uses your phone's normal camera instead.
- **Canvassing.** A map of every door knocked, colored by result (not home, come back, appointment…). Tap a house, tap the result. Turn a door into a lead with an inspection appointment. Draw territories and assign reps; see where reps are on the map and who's leading. Give hired door knockers **Canvasser** access (Settings → Users): they only see the map and their own leads. Phones only share location over https, so this is for the online version.
- **Calendar sync.** Each person can put their appointments on their own Outlook or Google calendar (Account → My calendar). Setup is under Settings → Calendar sync.
- **Estimate & contract in one document.** On an estimate, click *Make estimate & contract*: the customer gets one document with the estimate, the contract terms with initials, the company's terms and conditions (Settings → company → Estimate & contract terms and conditions) and the signatures. It follows the estimate until it's signed, then it's frozen exactly as signed.
- **Lump-sum bidding.** Estimates and invoices are priced as one job total. Write the scope of work like a document (headings, bullets, numbered steps, bold), or attach your own PDF or Word scope; a PDF is added to the end of the estimate, a Word file is emailed with it. Line-item pricing is still there if you ever want it (the Lump sum / Line items switch).
- **Online payments.** Connect Stripe under Settings → Online payments and every invoice gets a pay link (card or bank transfer) in its email and PDF. Customers can also pay right after signing a contract. Paid invoices mark themselves paid and the job moves to Paid.
- **Lead sources.** Facebook/Instagram lead ads, Google Ads lead forms and your website's quote form create jobs automatically with a call-them task. Setup is under Settings → Lead sources (works once the CRM is online).

## 4. Everyday use

- **Start:** double-click **Start CRM**. **Stop:** close the black window. The CRM only works while that window is open.
- **From your phone:** the black window shows an address like `http://192.168.1.25:5000`. Open it on a phone connected to the same Wi-Fi. Tip: add it to your home screen. The computer has to be on and awake.
- **Typical flow:** + Customer → Save & create job → + Estimate → add line items in sections (Tear-off, Materials, Labor…) → Save & email → mark Accepted → Turn into invoice → Email → Record payment.

## 5. Backups (important)

- Every time the CRM starts, it copies your data into the `backups` folder, named by date. The last 30 copies are kept.
- Double-click **Back up CRM** any time to make one more copy.
- **Copy the `backups` folder to OneDrive, Google Drive or a USB drive regularly.** If the computer dies, that copy is all you'd have.
- **To restore:** close the CRM, copy a backup file to `instance\crm.db` (replacing the old one), then start the CRM again.

Your records live in `instance\crm.db`. Photos and documents live in `instance\uploads`. The backups above cover `crm.db` only. Because your CRM folder is in OneDrive, photos and documents are also copied to OneDrive automatically. If you ever move the folder out of OneDrive, copy `instance\uploads` somewhere safe from time to time.

## 6. Getting updates from Claude

When you get a new version, copy the new files over the old folder, but **keep your `instance` and `backups` folders**.

---

## Going online later

See **DEPLOY.md** for the step-by-step guide: GitHub, then Render, then GoDaddy, so it runs at crm.roofsbynicholas.com. Your data moves over with **Settings → Backup → Download full backup**, which you upload on the online CRM's first screen.

## For developers

```
pip install -r requirements.txt pytest
python -m pytest            # 34 tests
python run_local.py         # http://localhost:5000
```

- PDF engine: `PDF_ENGINE=browser` (Edge/Chrome) or `weasyprint`. The default is auto.
- Database: `DATABASE_URL` (defaults to SQLite at `instance/crm.db`).
- Money is stored as integer cents.
