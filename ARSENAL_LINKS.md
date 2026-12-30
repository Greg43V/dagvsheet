# Arsenal links from Greg worksheet

Open `/arsenal` from **Arsenal links from Greg worksheet** on the buying desk.
Choose an existing account row, confirm generation and save its one-time iOS and
Android links in the same row. The **Generate links** column (AF) in Arsenal 26/27
also opens the confirmation for that exact row; Google sign-in preserves the
selection. Opening the link only previews the row and never starts paid generation. No email, password or membership needs to be typed.
The API contract is from the user-supplied Ticket Vault PDF, including credential
modules, job status, Arsenal details and one-time generation.

## Source and destination

The source is **GREG WORKSHEET 26/27**, spreadsheet
`1OXV7UCfwwcUi7pCNzxA5juUUyTGNOinbdMeHYbQAdro`, tab **Arsenal 26/27**
(sheet ID `649772671`). The tab identity and expected headers are checked before
use. The separate `Arsenal links` tab in this workbook is not modified.

- F: login email. G: password, read only after the user confirms generation.
- H/I: supporter ID; a numeric New Supporter ID in I takes precedence over H.
- J: holder name. M/N/O: block, row and seat, displayed for confirmation.
- A: the latest Arsenal vs fixture heading above the account row.
- X: one-time iOS link. Y: one-time Android link. Only these destination values
  are written, as literal RAW values, then verified by reading them back.

AF contains row-relative HYPERLINK formulas only. Their URL includes the current
row number, never credentials. Blank/non-account rows display no action; rows
with X/Y links display **View links**. Formulas are filled through row 6953; copy
the formula into additional rows if the grid is extended. Existing output links
are still protected from replacement.

Payment columns B:D are never read. Passwords never reach the browser or request
journal and are never logged. Existing digital wallet links in V/W, formatting,
orders, allocations and team mappings are untouched. Existing differing X/Y links,
formulas, dropdowns or chips stop the write and are preserved. A source identity
change or moved row stops generation/saving and retains the saved request.

## Production setup

1. Reuse the existing Google OAuth web client and callback URL. Normal buying-desk
   sign-in remains read-only. **Connect Google to save links** requests the
   `https://www.googleapis.com/auth/spreadsheets` scope. Include it in the OAuth
   consent application's data-access configuration if required. In Testing, keep
   the intended users in the test-user list. Their Google user must be an editor
   of Greg worksheet. No new service-account key is required.
2. Use TicketVault Settings' **existing API key**, where available. Set it securely
   in the Railway service's Variables as `TICKETVAULT_API_KEY`. Generating a new
   key invalidates the old one immediately. Do not put the key or passwords in
   chat, repository files, browser code or generation forms.
3. Reuse the persistent `/data` volume. The journal defaults to
   `/data/arsenal-links.sqlite3` with `RAILWAY_VOLUME_MOUNT_PATH=/data`, or beside
   `SNAPSHOT_DB_PATH`. Optionally set `ARSENAL_LINKS_DB_PATH` explicitly. Keep
   backups; never delete the journal to retry an uncertain paid request.
4. Keep one replica and one Gunicorn worker, as in `railway.json`. Four threads are
   supported by the shared process lock and durable SQLite claims. More replicas
   or workers require a distributed operation lock before generation is enabled.
5. Allow Railway outbound HTTPS to `my-tix.net`, `sheets.googleapis.com` and the
   existing Google OAuth destinations. API requests use the fixed
   `https://my-tix.net/api/v1` base with redirects refused. This Cloud task's
   secrets/network configuration does not configure Railway.

Without the API key and journal path, accounts can be viewed but generation stays
disabled. Profit snapshots and buying-desk functions continue independently.

## Use and costs

1. Click **Generate links** in column AF of the account row, or open **Arsenal
   links from Greg worksheet** on the buying desk. Connect Google if prompted.
2. Filter the fixture or search the email, name, supporter ID or row. Rows with
   existing X/Y links are hidden by default; choose **All accounts** to see them.
3. Click **Generate one-time link** on the intended row. Review email, fixture,
   source seat and credit costs, check the confirmation box, then click
   **Generate and save in X/Y**. Fixture headings come from the worksheet; check
   the match date too because TicketVault's automatic check matches the opponent.
4. The server reads this row's current email/password and calls
   `POST /passes/generate` with club `arsenal`. TicketVault imports/updates every
   digital membership attached to that login. Each newly generated digital
   membership costs **1 credit**; previously paid digital passes update free.
   A family login can therefore cost several digital-pass credits.
5. After successful login completion, a free read-only Arsenal details lookup
   finds the account's digital passes. The source supporter ID selects the member.
   A mismatch stops; it is never guessed. If there is no supporter ID and several
   members, choose the correct returned member before one-time generation.
6. The server calls `POST /passes/arsenal/generate-onetime` for that one member,
   `wait: false`, with the expected opponent from the worksheet. A new one-time
   pass costs **1 credit**; an existing pass for the same game/seat is reused free.
7. On completion, iOS and Android results are saved in X/Y and verified. Links are
   displayed without being opened or fetched. Nothing is sent to a customer.

This workflow is manual. It never starts on a schedule, startup or team mapping.
While the dialog is open it checks progress every ten seconds, continuing only
this explicitly confirmed request through the two API stages. Closing the dialog
stops local checks but does not cancel a remote job. Reopen the same row and use
its **Saved requests → Recheck** to continue and save results.

## Recovery

Both generation POSTs have a durable `submitting` state saved before the call.
Duplicate clicks and restarts return the saved request. An uncertain response or
interrupted submission is never resent automatically. Review TicketVault before
any manual reconciliation; do not remove journal records to force a retry.

A failed club login stops before the read-only match and one-time generation.
Correct the source login as needed and review the saved request with an
administrator; failed requests remain reserved rather than silently spending
again. A row identity change, membership mismatch or newly filled X/Y also stops
progress. Saved results remain available if writing fails; recheck that request
after fixing Google permission or destination conflicts instead of generating
again. Unchanged links are not rewritten. TicketVault results are matched by job
position, never by newest pass or response order.

The legacy order-based API and journal remain for recovering prior requests; the
buying-desk action now opens this Greg workflow. It does not create a new results
tab. One-time match passes differ from TicketVault's separate single-use digital
membership link setting. Do not rotate, delete or open pass links to repair a job.

## Verification

Run `.venv/bin/python -m unittest discover -s tests -v` and JavaScript syntax
checks. Tests use synthetic accounts and fake Google/TicketVault transports:
password exclusion, read ranges, two-stage generation, shared-login selection,
no duplicate paid calls, failed-login handling, authorization and X/Y-only writes.
Desktop and mobile browser checks use local fixtures and never fetch real ticket
links. Production OAuth, real TicketVault responses and a paid end-to-end run
still require verification with one selected account after secure setup.
