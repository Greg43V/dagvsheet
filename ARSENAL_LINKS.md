# Generate Arsenal match links

This is a manual workflow on the existing Railway buying desk, using the Arsenal
one-time API documented in the user-supplied Ticket Vault PDF (pages 38, 42–45).
It never runs on startup, on a schedule, during team mapping, or for other clubs.

## Production setup

1. Keep the existing Google OAuth web client, callback URL and sheet binding.
   No new Google service-account key is needed. Normal sign-in remains read-only.
   The **Connect Google to save links** action requests the additional
   `https://www.googleapis.com/auth/spreadsheets` scope. Include it in the OAuth
   consent application's data-access configuration if required, and keep the
   intended Google users in the app's test-user list while in Testing.
2. In TicketVault Settings, use the account's **existing API key** where available.
   Put it in this Railway service's secure Variables as `TICKETVAULT_API_KEY`.
   Do not generate a replacement merely to configure this feature: a new key
   invalidates the previous one immediately. Never paste the key into chat,
   Google Sheets, repository files, browser code or the request form.
3. Reuse the existing persistent `/data` volume. The request journal defaults to
   `/data/arsenal-links.sqlite3` when `RAILWAY_VOLUME_MOUNT_PATH=/data` is present,
   or beside the configured `SNAPSHOT_DB_PATH`. Optionally set
   `ARSENAL_LINKS_DB_PATH=/data/arsenal-links.sqlite3` explicitly. Keep volume
   backups. Losing the journal loses the local duplicate-request and membership
   reservation history; do not remove it to retry an uncertain paid request.
4. Keep **one replica and one Gunicorn worker** as in `railway.json`. Four threads
   are supported with a process lock and durable SQLite claims. Multiple workers
   or replicas require a distributed operation lock before enabling generation.
5. Allow outbound HTTPS to `my-tix.net`, `sheets.googleapis.com` and the existing
   Google OAuth destinations. The API base URL is fixed to
   `https://my-tix.net/api/v1`; redirects are refused. This Cloud task's network
   settings and secrets do not configure the Railway service.

Until the key and storage path are configured, generation stays disabled. The
dashboard and existing profit snapshots continue to work.

## Use

1. On an **Arsenal home order**, click **Arsenal links**. Change the allocation
   filter to Allocated or All orders when needed. This action supports one to 50
   tickets per order.
2. Grant Google write access when prompted. Your Google user must actually be an
   editor of the source spreadsheet. Before reading account-level TicketVault
   membership details, the server checks Google edit permission with an exact
   no-match request against the dedicated tab's known header. Preview can create
   the empty **Arsenal links** tab; it does not generate passes or spend credits.
3. Enter the allocated numeric membership numbers, one per ticket, and the match
   date. Allocation currently holds supplier names, so it is not parsed or used
   to guess memberships. The count must equal the order quantity. Email logins
   and numeric pass IDs are not accepted in this first version: TicketVault can
   resolve them ambiguously. Memberships must each match one active digital pass.
4. Review the current holder, event and seat. Check the date in TicketVault too:
   the API's `expected_game` check verifies the opponent, not our entered date.
   Missing details are displayed explicitly and must be checked in TicketVault.
5. Confirm the fixture/seats and the maximum credit cost, then click **Generate
   and save links**. The server re-reads the source order and memberships, writes
   durable audit/status rows, and submits `wait: false` with `expected_game`.
   A new pass costs one credit; `already_exists` reuses the existing pass for free.
6. Results are saved one row per ticket in **Arsenal links** in the same workbook.
   Columns record the request ID, ticket position, original source row, order
   number/ID, fixture/date, member, holder, seat, result, pass ID, universal link,
   iPhone link, Android link, update time and a safe status detail. Existing order,
   allocation, delivery and mapping cells are not modified. Links are literal RAW
   values, never spreadsheet formulas, and are never fetched/opened for validation.

Closing the dialog does not cancel a submitted TicketVault job. Reopen the same
order and choose its saved request to **Recheck and save**. While the dialog is
open, checks run every ten seconds until completion or an error. Unchanged results
do not trigger another spreadsheet write. A network error
stops these checks and offers a manual recheck. No background generation or
unattended Sheets writer is installed.

## Failures and recovery

- Requests are journaled before the generation POST. Duplicate clicks or a restart
  return the saved request; an uncertain generation request is never resent.
- A source-order or digital-pass change stops generation. If an order moved or its
  identifying fields changed after submission, automatic sheet updates stop; the
  journal and existing result rows remain for manual review.
- One membership/opponent/date is reserved to one request, preventing accidental
  assignment to two orders. Reservations remain even after failures; inspect the
  saved request and TicketVault before any administrator-led reconciliation.
- A request still `prepared` has not attempted generation. The same confirmed
  preview may resume it after a Google write problem is fixed. `submitting` or
  `uncertain` requires TicketVault review and never triggers another POST.
- TicketVault jobs are matched by their returned positions, not by response order
  or the newest item in Pass Manager. Successful tickets are retained when other
  tickets fail. A missing position after job completion is marked `not_made`.
- Spreadsheet append failures are reconciled by request ID before writing again.
  Edited order/member identity cells, existing differing pass IDs/links, changed
  headers, result formulas, validation and chips stop updates instead of being
  overwritten. Google writes are verified by reading the saved rows back.
- Do not delete, rotate, regenerate or open ticket links to repair this integration
  without a separate explicit instruction. The API's one-time match passes are
  different from the separate single-use digital-membership-link setting.

## Verification

Run `.venv/bin/python -m unittest discover -s tests -v`, plus JavaScript syntax
checks for `dashboard/dashboard.js` and `dashboard/arsenal.js`. Tests use fake
TicketVault and Google transports; they never spend credits or edit the live sheet.
Desktop (1440px) and mobile (390px) browser checks cover membership preview,
credit confirmation, queued/finished results, safe link display and the Google
permission gate. Production OAuth consent, real TicketVault responses, and a
paid end-to-end run still need verification after secure setup. Begin with one
selected membership/order and confirm that member, fixture, seat and link in the
spreadsheet before using a larger batch.
