# PlagCheck Pro (free version) \u2013 Django + Serper API, no payments

Student portal + a completely separate custom admin portal. `django.contrib.admin` is **not installed**.
This version has **no payment logic at all**: uploads are parsed locally and immediately dispatched to a
Celery worker, gated only by a daily per-student quota and a global on/off switch.

## Run it
```bash
cp .env.example .env               # edit values, especially EMAIL_* and DJANGO_SECRET_KEY
docker compose up --build          # Postgres + Redis + web + Celery worker
docker compose exec web python manage.py createsuperuser   # this account can use /admin-portal/
```
Without Docker: `pip install -r requirements.txt`, set `DB_NAME` (or leave empty for SQLite), `python manage.py migrate`,
`python manage.py createsuperuser`, `python manage.py runserver` (`CELERY_EAGER=1` runs scans in-process for local
testing), or for real use `CELERY_EAGER=0` + Redis + `celery -A config worker -l info`.
PDF reports need Pango + a Tamil font: `apt install libpango-1.0-0 libpangoft2-1.0-0 fonts-noto-core`.

## Routes
| Student | | Admin portal (staff only) | |
|---|---|---|---|
| `/signup/` `/login/` | auth, welcome email, `/password-reset/` | `/admin-portal/login/` | separate login, staff/superuser only |
| `/dashboard/` | today's quota used, recent scans | `/admin-portal/dashboard/` | KPIs, activity chart, top active users |
| `/upload/` | file or pasted text | `/admin-portal/documents/` | text preview, download, re-run scan |
| `/submission/<id>/` | live status, highlighted result, PDF | `/admin-portal/students/` | accounts, add user, deactivate, reset email |
| | | `/admin-portal/settings/{quotas,serper,engine}/` | global toggle, quotas, Serper key, defaults |
| | | `/admin-portal/analytics/` `/reports/` | usage charts + 4 downloadable CSV reports |
| | | `/admin-portal/password/` | admin's own password change |

## Use it from other computers on the same network
Run the app on **one** computer only, with `bash run_lan.sh` (Windows: `run_lan.bat`). It prints the address to
open from the other computers, for example `http://192.168.1.20:8000/`. The other computers only need a web
browser. Everyone shares the same users, scans and settings. If a firewall is on, allow port 8000
(Ubuntu: `sudo ufw allow 8000/tcp`). The built-in server is fine for a few users; for many users run
`gunicorn config.wsgi:application -b 0.0.0.0:8000 --workers 3 --timeout 120` with `DJANGO_DEBUG=0` after
`python manage.py collectstatic --noinput`.

## Email setup (signup + password-reset mails)
Log in at `/admin-portal/login/` -> **System Settings** -> **Email**:
1. Type your email address (Gmail works) and your **passcode**. For Gmail this must be an **App Password**
   (Google Account -> Security -> turn on 2-Step Verification -> App passwords -> create one -> copy the 16 letters).
2. Click **[ SEND TEST EMAIL ]**. It shows the exact reason if it fails (wrong passcode, blocked port, ...).
3. Click **Save settings**. No restart is needed. The passcode is stored encrypted.
Use **Remove saved key** under a key/passcode field to delete it from the database.
**Not sure whether your network allows Gmail?** Run `python3 check_network.py` on the computer that runs the app.
It shows the exact result for each Gmail address and what to try next.

**"Network is unreachable" / "Could not connect"**: this computer or host cannot reach the mail server.
The app already tries IPv4 first and automatically tries the other Gmail port (587 <-> 465). If both fail,
a firewall, VPN, ISP or hosting provider is blocking outgoing mail, or there is no internet. Check from the
server with `python3 -c "import socket;socket.create_connection(('smtp.gmail.com',587),8);print('ok')"`.
On shared cPanel hosting use your host's own mail server (SMTP server `mail.yourdomain.com` or `localhost`,
your mailbox address and its password) instead of Gmail. If an email ever fails, the reason is shown as a
warning on the admin dashboard, and signup / password-reset pages keep working.
The bottom of the admin menu shows the running **Build** number (currently 2026-10-09.7); if it is missing or older, you are running old files.
After upgrading run `python manage.py migrate` again.
If nothing is set, mails are only printed in the server log, and the admin dashboard shows a red warning.
After upgrading an existing install, run `python manage.py migrate` once (adds the email fields).

## Shared cPanel hosting (easy mode)
This is the simplest path if you don't have root/SSH or Redis — no Postgres, no Celery worker.

1. Copy **`cpanel.env.example`** to **`.env`** and fill in your domain (email is set later in the admin panel).
   Leave `DB_NAME` empty (uses SQLite — no database setup in cPanel needed) and keep `SCAN_BACKEND=cron`.
2. In cPanel, open **Setup Python App**, create an app pointing at this folder, activate its
   virtualenv, and run `pip install -r requirements.txt`.
3. In cPanel **Terminal** (virtualenv activated), run `python manage.py migrate` then
   `python manage.py createsuperuser`.
4. In cPanel **Cron Jobs**, add one job that runs every minute:
   ```
   * * * * * /home/YOURUSER/APPFOLDER/virtualenv/bin/python /home/YOURUSER/APPFOLDER/manage.py process_scan_queue >> /home/YOURUSER/scan_queue.log 2>&1
   ```
   (Setup Python App shows you the exact venv path to use — copy it from there.) This cron job is
   what actually runs the plagiarism scans, since there's no Redis/Celery worker on shared hosting.
   Scans typically start within a minute of upload.
5. Restart the app in Setup Python App and visit your domain.

With `SCAN_BACKEND=cron`, uploads are saved as "Queued" immediately and the cron job scans them —
nothing in the request ever touches Redis or Celery, so there's no connection error to worry about.
If WeasyPrint (used for the PDF report) can't load on your host, the "Download PDF" button shows a
friendly message and the full result is still viewable on the page — it won't crash the site.

## Recent fixes
* **Emoji/arrow glyphs**: templates previously contained literal escape-sequence *text* (e.g. the six characters `\u2192`) instead of the actual UTF-8 character, because they were written into quoted shell heredocs which don't interpret backslash escapes — so icons rendered as garbled text in the browser. All HTML templates now contain the real characters.
* **System Logs**: `/admin-portal/logs/` shows the full audit trail (search box, newest first, capped at 1,000 rows on screen) instead of only being available as a CSV download. The CSV download is still linked from this page and from Reports.
* **Engine Rules removed from the admin nav**: the default exclusion-rule toggles (bibliography/quotes/short-match defaults) are no longer admin-editable from the UI. They keep sensible built-in defaults (bibliography and quotes included, short matches excluded, 10-word minimum) and still drive the upload form's pre-filled toggles.

## UI: one shared stylesheet for both portals
The student portal and the admin portal now render from the exact same CSS file
(`adminportal/static/adminportal/admin.css`) and the same dark-navy sidebar shell, so the two
are visually one product, not two different themes — matching the mockup, where both the
student dashboard and the admin dashboard use the same sidebar/colors. Only the signup/login/
password-reset pages (shown before anyone is authenticated) use a lighter split-panel layout,
which is also how the mockup distinguishes them from the logged-in screens.

Admin → System Settings is a single combined page (global switch, daily quota, document size
limits, and Serper API key management with the test button and remaining-queries display) matching
the mockup's one-page layout, instead of three separate settings pages.

## How scans are gated (no payments)
* **Global switch** (`system_enabled`): when off, every upload is rejected with the configured maintenance
  message; existing reports remain viewable.
* **Daily quota** (`daily_quota_per_user`, default 5): `checker/services/quota.py` counts today's submissions
  for the user; the upload view shows a dedicated "Quota Exceeded" page with the exact reset time (next local midnight)
  instead of creating a submission.
* **Size limits** (`max_words_per_scan`, `max_pages_per_scan`, default 10,000 words / 30 pages): checked after
  local parsing, before the quota check, so an oversized upload never counts against quota.
* Once all checks pass, `checker/services/intake.py` saves the `Submission` (status `queued`) and dispatches
  `checker.tasks.scan_submission` via Celery **immediately** \u2014 there is no unlock step to wait for.
* Admin's **[ \U0001F504 Re-run Scan ]** button dispatches directly too, and does **not** count against the student's quota.

## Paid mode (Razorpay, Cashfree, PayU + backup UPI)
Paid mode is **off by default**: every scan stays free until an admin switches it on in **Admin -> Payments & Pricing**.
* **Free scans:** a document is free only if it is within ALL of: free pages (default 1), free words (default 300) and the free
  scans per student per day (default 2). Anything else shows a fixed price in rupees BEFORE any search happens. Setting the
  free scans per day to 0 makes every scan paid. The admin can change all of this at any time.
* **Price:** base fee + price per page (defaults 5 + 4/page), minimum 10, maximum 1000, rounded up to a whole rupee. A revision
  that keeps at least 50% of the old text gets 50% off. The price uses only pages, never your search cost, and students never see costs.
* **The lock:** no search runs until payment is verified. `checker/services/gate.py::unlock_scan()` is the only way a scan starts,
  and `run_scan()` itself refuses any document that was never unlocked. A scan starts only when: a gateway confirms the payment,
  an admin approves a backup-UPI proof, the fee is 0 (free scan / admin free), or it is a free retry/re-run of a document that was
  already unlocked. Documents from before paid mode are unlocked by migration 0009.
* **Gateways:** each of Razorpay, Cashfree and PayU can be switched on/off, has its own encrypted keys and a test mode, and shows at
  checkout only when on AND fully configured, in the order you set. If one fails, checkout still shows the others and the backup UPI.
  Nothing the browser says is trusted: a payment counts only through the gateway's signature (Razorpay signature / webhook,
  Cashfree server-side order check / signed webhook, PayU signed hash) with the exact amount. Duplicate messages are harmless;
  a wrong amount is refused; a second payment for the same document is flagged "refund due".
* **Webhook URLs** (shown on the settings page): `<SITE_URL>/webhooks/razorpay/`, `/webhooks/cashfree/`, `/webhooks/payu/`;
  PayU success/failure URL `<SITE_URL>/pay/payu/return/`. Gateways must reach your site, so `SITE_URL` must be a public **HTTPS**
  address (not a LAN address). Use each gateway's test keys while its test mode is on, then enter live keys and switch test mode off.
* **Backup UPI:** QR + "open my UPI app" with the amount filled in; the student sends the 12-digit UTR and a screenshot, an admin
  approves or rejects. Each UTR can be used once. It is slower and manual, so it is a backup, not automatic.
* **Failed scan after payment:** the student can press **Try again (free)** (up to 5 times); nobody is charged twice.
* **Refunds** are recorded by hand (Admin -> Payments -> Mark refunded); you send the money back in the gateway dashboard / UPI.
* **Reports:** Admin -> Revenue (collected, refunded, search cost, profit, by gateway), Payments CSV, receipts for students.
* The gateway code was tested here only against simulated gateway servers that follow each gateway's documented signature rules.
  Test every gateway yourself in its own test mode before going live.

## Speed (long documents)
* The upload page returns at once and the student sees a **progress bar**; the scan runs in the background
  (a thread when no Celery worker is used, otherwise the worker / cron job).
* Up to 20 web searches run at the same time, and pages already explaining a part of the text stop further searches for it.
* **Admin -> System Settings -> Max web searches per document** (default 300) is the speed / credit control: a long document
  is searched at evenly spread places up to this number. Higher finds more copied passages but is slower and uses more
  search credits (1 credit per search). Raise **Max pages per document** / **Max words per document** to accept 100-page files.
* E-mail is sent in a background thread, so a blocked mail server can no longer slow signup or a finished scan.
* Measured here with a simulated search service: an 88-page, 26,000-word document took 0.4 s of processing and about 5 s
  when every search took 0.3 s. Real time depends on how fast the search service and the websites answer.
* Word (.docx), .txt, pasted text and English PDFs are read instantly. Tamil PDFs are read with OCR, about 2.5 s per page on
  one CPU core (several cores are used together), so a 100-page Tamil PDF takes about a minute on a 4-core computer.

## Short texts and lists
Text of 3 words or more is searched (shorter is refused). Consecutive short lines, such as a poem or a list
(Aathichudi), are grouped into one search so they are not skipped, and list numbers like "1." are ignored when comparing.

## Admin: delete a user
**User Management -> the student -> Delete user** removes the account, all of its documents, their uploaded files and the
scan history. Search-cost records are kept for the reports. Admin accounts cannot be deleted from this page.

## How the similarity score is found
Each sentence is searched, the pages that look relevant are **downloaded**, and the student's whole text is compared
word by word with the whole text of each page (citation marks like [1], punctuation and case are ignored). So text
copied from a page scores close to 100%, not just the ~15 words a search snippet shows. Sentences already covered by a
downloaded page are not searched again, which saves search credits. At most 25 pages are downloaded per scan. Pages that
hide their text behind a login (Facebook, Instagram, YouTube, Play Store ...) or cannot be downloaded fall back to the
search snippet. Words are counted once, for the page that explains the most of them.

## PDF files with Tamil text
A PDF stores Tamil letter by letter, so every text reader loses or reorders letters. The app therefore reads Tamil,
garbled and scanned PDFs as images with OCR when it is installed:
* Ubuntu / Debian: `sudo apt install -y tesseract-ocr tesseract-ocr-tam tesseract-ocr-eng`, then `pip install -r requirements.txt`
  and restart. (The Docker image already includes it.) OCR takes about 2 seconds per page.
* Without OCR, English PDFs work normally and a clearly garbled Tamil PDF is refused with a message asking for the
  Word (.docx) / text (.txt) version or pasted text. Shared hosting (cPanel) cannot install OCR.
* Word (.docx), .txt files and pasted text contain real Tamil text and are the most accurate.

## If e-mail cannot be sent (blocked network)
Signup and password-reset mails need an outgoing mail connection that some networks block. Admin -> User Management ->
the student -> **Set temporary password** gives the student a new password on screen (shown once) with no e-mail.

## Documents wait for the API key, then start by themselves
If no Serper API key is saved (or the saved key is rejected / out of credits), uploaded documents are **not** failed.
They stay "Queued" and the student just sees that. As soon as an admin saves a working key in **System Settings**,
every waiting document starts automatically, so nobody has to click **Re-run Scan**. Local use / Celery eager mode
starts them in a background thread; with a Celery worker they are dispatched to it; in cron mode the
`process_scan_queue` cron job picks them up within a minute. Other failures (for example a network error while
searching) still show as failed so an admin can re-run them. The admin dashboard shows how many are waiting.
The word "Serper" and all cost / dollar values appear only in the admin portal, never on student pages.

## Dollar rate
**System Settings -> Serper API Management**: "Detect the USD -> INR rate automatically" is on by default. The rate is
looked up from free public sources (no account needed) at most once every 12 hours, when the settings page, the
analytics page or a scan needs it. **Refresh rate now** forces a lookup. If the lookup fails (no internet) the last saved
rate is kept. Turn detection off to type a rate by hand.

## Scan rules (DrillBit / Turnitin style)
Students only upload a file or paste text; they never see scan options. The rules are the same for every scan and are
set in one place, the three constants near the top of `checker/views.py`: `INCLUDE_BIBLIOGRAPHY`, `INCLUDE_QUOTES`
and `MIN_MATCH_WORDS` (defaults: references and quotes are checked, a copied passage shorter than 10 words is ignored).
The rules used are stored on each submission and shown on the admin Document page.

## Notes
* API keys are encrypted at rest (Fernet, derived from `DJANGO_SECRET_KEY`).
* Serper cost/exchange-rate fields exist only for the admin's own Analytics/Reports pages \u2014 students never see them.
  it isn't a full-text corpus comparison. Scanned/image PDFs need OCR first; hidden-text detection covers DOCX only.
* Not built from the mockup: System Health/Backups/Storage/Security-Settings pages. An audit log is recorded
  (System Log Report + latest entries on the dashboard) in their place.
