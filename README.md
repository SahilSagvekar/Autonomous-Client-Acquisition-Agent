# Autonomous Client Acquisition Agent — v2.2

Single-operator client acquisition workspace for your automation services business. Import contacts, define campaign objectives, research companies, generate personalized sequences, review exact batches using the dashboard or private Telegram chat, and send approved messages with reply monitoring. Dry-run is the default.

## Upgrade from v1 (Windows Docker)

1. Open PowerShell in your current project folder, where `compose.yaml` and your private `.env` are located.
2. Back up the current database while the service is running:

   ```powershell
   docker compose exec acquisition python -c "import sqlite3; a=sqlite3.connect('/app/data/acquisition.sqlite3'); b=sqlite3.connect('/app/data/pre-v2-backup.sqlite3'); a.backup(b); b.close(); a.close()"
   docker compose cp acquisition:/app/data/pre-v2-backup.sqlite3 ./pre-v2-backup.sqlite3
   docker compose stop
   ```

3. Extract the v2 ZIP and copy its contents **into the existing project folder**, replacing code files. Keep your existing `.env`, compose project name and named volume. Do not run `docker compose down -v`. Review new variables in `.env.example`; append only what you need. The database schema is migrated automatically on first open; existing leads remain in the **Legacy / individual review** campaign. Backups contain business contact data; store them privately.
4. Restart with `docker compose up -d --build`. Open http://127.0.0.1:8080. If prompted, username is `admin` and password is your existing ADMIN_PASSWORD.

## Fresh Docker installation

Install and start Docker Desktop. Extract the code, open its directory, copy the sample environment file:

```powershell
Copy-Item .env.example .env
notepad .env
docker compose up -d --build
docker compose logs -f acquisition
```

Set ADMIN_PASSWORD to at least 12 characters before starting, since Docker binds the service inside its container to 0.0.0.0. The host port is loopback-only. Leave LIVE_SEND=false until you've verified the full workflow. The image installs openpyxl for Excel imports.

## Your first custom campaign

1. Select **New campaign**. Enter name, service offer, objective (e.g. book a discovery call), and optional tone/length/CTA instructions. Optionally select the earliest sending date/time.
2. Select the campaign. Click **Import contacts → Download Excel template**. The Leads tab has columns:
   `email, company, domain, name, title, verified, notes`.
   Only email is mandatory. Enter applicable, authorized business contacts; company/domain can be inferred from corporate email addresses. Mark verified=TRUE only after independently confirming the address and your basis to contact it. Otherwise verify individually or select independently checked contacts and use the bulk confirmation action. Consumer email domains, mismatched domains, suppressed addresses and duplicate emails are excluded. Email deduplication is global; already-contacted company domains are not approved again. Exact domains are used, so related subdomains may require operator review.
3. Upload `.xlsx` or UTF-8 `.csv`. No fixed 1,000-contact cap. Each file must be at most 20 MB (100 MB expanded workbook; maximum 64 Excel columns). Split oversized files. Imports report accepted, duplicate/suppressed, invalid and unverified rows. The dashboard paginates 50 contacts at a time.
4. Configure an AI provider key and choose a research mode (below). Brave is optional. A background worker runs continuously, caching company evidence and drafting personalized emails in batches. New campaigns never fall back to generic copy when quota/keys/evidence are missing. Exhausting a daily quota leaves verified contacts queued until the next quota day. Missing evidence or invalid AI output appears in Research review; correct the address/domain in the prospect detail or retry research. Provider failures retry after one hour. Each lead with missing data needs individual confirmation; an email alone cannot establish real contact identity or deliverability.
5. Click **Preview approval batch**. Inspect the exact sequences, including follow-ups. Approve the snapshot only if appropriate. High-fit (70+), evidence-grounded, verified, model-unflagged leads are considered for batch approval. Low-fit, flagged or manually edited drafts require explicit per-sequence review (individually or via the selected-prospect review checklist); missing/invalid AI outputs cannot be approved. A model score and matching evidence quote are not proof every generated claim is correct. Review the drafts and sources.
6. Once configured and live enabled, approved sends occur within the global daily limit and minimum interval. The schedule sets the earliest sending time. Pause/resume applies to campaign research and queued messages; an in-progress provider call/send may finish first. Follow-ups are scheduled 3 days and 4 days after the preceding send if no reply is detected.

## Scheduling and bulk operations (v2.2)

- **Schedule campaign** changes the earliest sending time for all approved messages in the current campaign; clear it to restore individual/default timing.
- Open any non-stopped prospect and use **Email scheduling** to choose the initial email, next pending email, or a particular drafted follow-up. The initial email can be scheduled before its draft exists. Choose the time in your browser's displayed timezone, saved as UTC. Clear an override to restore the original timing. Clearing can make an approved email immediately eligible for delivery.
- Select a date/time rather than an exact delivery guarantee: the worker checks approximately every minute, and campaign pause/start time, approval, the predecessor's actual send, inbox checks, sender limits, and provider availability all still apply. A scheduled group is a queue, not a simultaneous send. Follow-ups without an override retain the normal 3/4-day gaps; an explicit follow-up override replaces its default gap but never sends ahead of the previous accepted email.
- Use row checkboxes, **Select page** or **Select all matching** to select prospects across pages (up to 5,000 at once). Searching, filtering or switching campaign resets selection. Use **Scheduled** to find pending overrides, or **Needs verification** to find unconfirmed contacts.
- Apply scheduling/clearing, verify existing independently checked business addresses, retry research, append shared notes, find/replace literal text in unapproved draft subjects or bodies, reject, suppress, and mark replied/interested/not interested. Only compatible statuses are changed; skipped rows and reasons are displayed. Address corrections and personalized draft rewrites are still individual edits; bulk verification does not validate an address online.
- **Review & approve sequences** previews up to 100 selected prospects at once. Read and check each complete sequence before approving; skipped, duplicate-company, unverified or invalid drafts are excluded. These manual snapshots are separate from Telegram eligible batches and cannot be approved via Telegram. Editing text or schedules invalidates pending approval snapshots. Existing eligible snapshots created before this upgrade must be previewed again.
- Migrate the existing database automatically by rebuilding in the same Compose project/volume. Take a SQLite backup first; retain .env, data volume and campaign records. Do not use `docker compose down -v`.

## Telegram approvals

Create your own bot using Telegram's BotFather, get its token, start a private chat with the bot, and configure its positive numeric private chat/user ID in `.env`:

```dotenv
TELEGRAM_BOT_TOKEN=your_bot_token
TELEGRAM_CHAT_ID=your_private_numeric_chat_id
APPROVAL_BATCH=25
```

To discover the ID, use Telegram Bot API `getUpdates` with the bot's own token from your trusted environment (not a third-party bot or shared website), after sending `/start` and before starting this worker. Do not share the token. Disable any existing webhook for this dedicated bot (the agent uses polling). Restart the app to load the settings. Only the configured private chat and same sender ID are authorized.

- `/campaigns` — campaign IDs and status.
- `/review 2` — preview the next exact approval batch for campaign ID 2, up to three initial-message samples and an explicit approval button.
- Open the dashboard, select the same campaign and click **Preview approval batch** to see all of the same pending snapshot before tapping approve in Telegram. A snapshot expires after 24 hours; edits, approval, or changes to a member invalidate it. No newly drafted prospects are silently included.
- `/pause 2` / `/resume 2` — pause/resume campaign.

The existing optional daily digest remains. Telegram previews contain limited business-contact information; keep the bot and chat private. Approval controls are polled before preparation/delivery, usually within a worker cycle. If a cycle is busy, wait and retry a dashboard mutation. No external message is sent without an explicit approved sequence, proper mail settings and live-send enabled.

## Configure providers and limits

Set these in your private .env. Existing credentials are preserved when upgrading.

```dotenv
BUSINESS_NAME=Your actual business
SENDER_NAME=Sahil
SENDER_EMAIL=
POSTAL_ADDRESS=
RESEARCH_MODE=auto
BRAVE_API_KEY=
OPENAI_API_KEY=
OPENAI_BASE_URL=https://api.openai.com/v1
OPENAI_MODEL=
RESEARCH_LIMIT=20
AI_LIMIT=20
PREPARE_BATCH=5
APPROVAL_BATCH=25
# Estimates only; set to current provider INR prices:
AI_INPUT_INR_PER_MILLION=0
AI_OUTPUT_INR_PER_MILLION=0
BRAVE_INR_PER_REQUEST=0
LIVE_SEND=false
DAILY_SEND_LIMIT=10
MIN_SEND_INTERVAL=120
MAX_FOLLOWUPS=2
```

### Free research modes (no Brave subscription required)

Set `RESEARCH_MODE=auto` and leave `BRAVE_API_KEY=` blank. With no Brave key, the agent fetches a bounded public company HTTPS homepage, extracts available visible text, and uses that as evidence. It honors robots.txt, avoids authentication and anti-bot workarounds, validates and pins public DNS addresses, and refuses internal/private destinations and off-company redirects. It reuses recent same-domain evidence for seven days. If the homepage is inaccessible or has insufficient text and you supplied notes, automatic mode uses those notes instead. No paid search API is called without a Brave key.

- `RESEARCH_MODE=website`: public homepage only, even if a Brave key exists.
- `RESEARCH_MODE=notes`: no website or search calls. Populate the Excel/CSV `notes` column with genuine business context, or edit queued/flagged leads' research notes in the dashboard. Notes are not independently verified; these drafts require explicit individual review, including in the selected-prospect checklist, rather than automatic eligible-batch approval.
- `RESEARCH_MODE=brave`: use Brave Search only; requires its key.
- `RESEARCH_MODE=auto`: uses Brave only if its key is configured (backward compatible); otherwise website research with notes fallback. Set website or notes explicitly to ensure no paid Brave request, even if an old key exists.

Direct website research is best-effort; inaccessible, JS-only, redirect-blocked, or thin pages may require corrected domains or operator notes. There is no browser rendering or deep crawl, no bypass of site restrictions, and no added paid research service. The agent still needs a compatible LLM API for personalized custom campaigns. Research scores and evidence are not guarantees of accuracy; approved drafts still require operator judgment. Existing leads and drafts remain intact; update the mode in .env and restart, then retry flagged research. `RESEARCH_LIMIT` caps new website/Brave research tasks (a website task may make a small number of HTTPS requests); cached evidence and notes mode do not consume this quota. Website/notes operations are recorded at ₹0 search API cost; AI costs remain as configured.

- Brave supplies official-domain search snippets, not a full site crawl. The LLM provider must support the OpenAI-compatible Chat Completions JSON response format. Provider-specific API keys, model availability and actual prices must be checked separately. No API keys are bundled.
- Quotas are daily and global across campaigns, reset at midnight in TIMEZONE (default Asia/Kolkata). Research and AI can be set from 0 to 100,000 per day, subject to your budget and provider's rate/usage restrictions. They count requests attempted, not merely successes. Raise them incrementally when ready. PREPARE_BATCH is 1–20 per cycle; actual speed depends on latency, failures, rate limits and workload. Cached research survives restarts.
- The dashboard displays token counts from responses, recorded research and AI operations, and a **partial estimated INR cost** when rates are configured. Unpriced records are shown separately. The estimate is not a billing statement and does not include tax, SMTP, other services or undisclosed provider charges.
- Daily sends can be configured 1–500 per sender (default 10), with interval 60–3600 seconds; follow-ups also count. Actual throughput is lower when preparation, IMAP, or the worker is slow. These limits are not permission to exceed your provider's or applicable outreach requirements. Start with controlled recipients and a small authorized volume.
- Optional legacy Apollo discovery remains disabled by default. The Legacy campaign uses individually approved generic fallback when research/AI is not configured. Use a new custom campaign for strict evidence-based personalization and batch approvals.

## Email configuration

Set SMTP_HOST / SMTP_PORT / SMTP_SSL / SMTP_USER / SMTP_PASSWORD and IMAP_HOST / IMAP_PORT / IMAP_USER / IMAP_PASSWORD for a dedicated, authorized business mailbox. Configure your domain's SPF, DKIM and DMARC. Ensure IMAP sees responses and bounce notices for the sending identity. Real BUSINESS_NAME, SENDER_EMAIL and POSTAL_ADDRESS are required. Test with an address you control before using LIVE_SEND=true.

Live sending checks the inbox immediately before each send, preventing delivery if IMAP fails. Detected replies/bounces/opt-outs halt the sequence; recognized opt-outs are suppressed. Messages include a reply-to-unsubscribe instruction and postal address. SMTP acceptance is not delivery proof. Interrupted/ambiguous sends are never blindly retried; they require manual review. Do not use an employer's infrastructure without permission, and only use contact data and sending volume permitted by the receiving/provider rules and applicable law. The operator must monitor replies and compliance.

## Host on a personal VPS

Use Docker Compose and a persistent volume. Do not expose the dashboard directly via public HTTP. Strong ADMIN_PASSWORD and loopback binding are included; use SSH tunnel: `ssh -N -L 8080:127.0.0.1:8080 user@your-vps` or configure an authenticated TLS reverse proxy. Keep private credentials and contact data secure. One deployment/worker per mailbox/database. Back up SQLite using the upgrade procedure. Avoid multiple containers sharing the same DB. Rotate tokens and secrets when necessary.

## Python (Linux, macOS or WSL)

```sh
python -m pip install -r requirements.txt
cp .env.example .env
python -m acquisition serve
python -m acquisition import examples/demo.csv
python -m acquisition import contacts.xlsx --campaign 2
python -m acquisition prepare
python -m acquisition status
python -m unittest discover -s tests -v
```

The optional legacy demo uses fictional non-deliverable domains. The mailer blocks reserved demo addresses. The service uses Unix file locking, so native Windows should use Docker or WSL.

## Current scope

This is a single-operator MVP, not a fully autonomous sales closer, verifier, job application agent, or multi-user CRM. No automatic sending without approval and no automatic responses to prospects. Research/AI output, relevance, identity and consent must be reviewed. No scraping private data or guessing email addresses. Tests use mock providers and no real outreach; real API account limits, Docker deployment and mailbox behavior must be tested by the operator. Email provider policies and applicable law can limit or prohibit outreach. There is no guarantee of responses or deliverability.
# Autonomous-Client-Acquisition-Agent
