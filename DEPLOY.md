# Putting the CRM online at crm.roofsbynicholas.com

About 30–45 minutes, once. You'll need a credit card for Render. Use any subdomain you like; these steps use **crm**.

## 1. Make a full backup on your PC
Start the CRM on your PC → **Settings** → **Backup** → **Download full backup**.
This one .zip holds everything: customers, jobs, photos, logins and settings. Keep it handy.

From here on, don't add new work on the PC copy, so nothing gets left behind.

## 2. Put the code on GitHub (free)
1. Create a free account at <https://github.com> (skip if you already have one).
2. Click **+** (top right) → **New repository**. Name it `roofs-by-nicholas-crm`, choose **Private**, and click **Create repository**.
3. Get the code into it, either way:
   - **Easiest:** connect GitHub to Claude and Claude uploads it for you.
   - **By hand:** on the new repository page, click **uploading an existing file**. Drag in everything inside your CRM folder **except** the `.venv`, `instance` and `backups` folders, then click **Commit changes**.

## 3. Create the server on Render
1. Go to <https://render.com> → **Get Started** → **Sign up with GitHub**.
2. Add a payment card under **Billing**.
3. Click **New** → **Blueprint**, connect GitHub if asked, and pick `roofs-by-nicholas-crm`.
4. Render reads `render.yaml` and lists a **web service**, a **Postgres database** and a **disk** for photos. It asks for one value:
   - **PUBLIC_URL**: `https://crm.roofsbynicholas.com`
5. Click **Apply**. The first build takes about 5–10 minutes.

Expected cost: about $7/month for the web service, $6/month for the database and about $1.25/month for 5 GB of photo storage.

## 4. Move your data in
1. In Render, open **roofs-by-nicholas-crm** → **Environment** and copy the value of **SETUP_CODE**.
2. Open the service's address at the top of its page (`https://roofs-by-nicholas-crm-xxxx.onrender.com`).
3. Under **Moving from your computer?**, paste the setup code, choose the backup .zip from step 1, and click **Restore my backup**.
4. Log in with your usual email and password. Everything is there, including your Microsoft 365 email connection.

## 5. Point crm.roofsbynicholas.com at it (GoDaddy)
1. In Render, open the service → **Settings** → **Custom Domains** → **Add Custom Domain**. Enter `crm.roofsbynicholas.com` and save.
   Render shows the address to point to, like `roofs-by-nicholas-crm-xxxx.onrender.com`.
2. Sign in at <https://godaddy.com> → **My Products** → next to roofsbynicholas.com, click **DNS** (or **Manage DNS**).
3. Click **Add New Record**:
   - **Type:** CNAME
   - **Name:** `crm`
   - **Value:** the onrender.com address from step 1, without `https://`
   - **TTL:** 1 Hour
   - Click **Save**.
4. Back in Render, click **Verify** next to the domain. It usually turns green within a few minutes, but DNS can take up to an hour.
5. Open <https://crm.roofsbynicholas.com>. The padlock (https) is set up automatically.

Your main website isn't affected. Only the `crm.` address points to Render.

## 6. After it's live
- Add the site to your phone's home screen: open it in Safari or Chrome → Share → **Add to Home Screen**.
- Give your crew their own logins under **Settings → Users**.
- E-signature links in estimate emails now work for customers anywhere.
- Download a full backup now and then (**Settings → Backup**) and keep it in OneDrive.
- **Canvassing:** have reps open the CRM on their phones and allow location when asked.
- **Calendars:** in the Microsoft app registration, add the *Calendars.ReadWrite* permission. For Google, follow Settings → Calendar sync. Each person then connects on Account → My calendar.
- **Ad leads:** follow Settings → Lead sources for Meta, Google Ads and the website form. Use the Test buttons there first.
- **Updates:** new code goes to the GitHub repository, and Render rebuilds and redeploys automatically. Your data and photos stay put.
