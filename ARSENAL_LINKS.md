# Generate Arsenal links inside the spreadsheet

The preferred workflow uses a **Generate** checkbox beside an account in
**GREG WORKSHEET 26/27 → Arsenal 26/27**. Tick it and the one-time iOS/Android links
appear on that row. No website page is needed during normal use.

One-time installation is in [google-apps-script/README.md](google-apps-script/README.md).
Paste [ArsenalLinks.gs](google-apps-script/ArsenalLinks.gs) into a new bound script
file, run `setupArsenalLinks`, and complete Google's authorization as a spreadsheet
editor. The backend alone cannot install Google's trigger. Until setup succeeds,
the previous AF hyperlinks remain active and still open the website.

## Source and destination

Fixed source: spreadsheet `1OXV7UCfwwcUi7pCNzxA5juUUyTGNOinbdMeHYbQAdro`, tab
**Arsenal 26/27**, sheet ID `649772671`. Headers and tab identity are checked.
The separate `Arsenal links` tab is not modified.

- F: email. G: password, read only after an approved Generate click.
- H/I: supporter ID; a numeric New Supporter ID in I takes precedence over H.
- J: holder name. M/N/O: block, row, seat.
- A: latest Arsenal vs fixture heading above the account row.
- X: **One Time Barcode - IOS link**. Y: **One Time Barcode - Android link**.
- AF: **Generate** checkbox. AG: **Link status**, including a native member
  dropdown only if a family login needs selection.

Payment columns B:D are never read. Existing digital wallet links in V/W, order,
allocation and team-mapping data remain untouched. Passwords stay request-local
on the backend and never enter browser responses, Apps Script or job storage.

The in-sheet Generate click explicitly approves replacing the row's old one-time
links. Old links are retained until both new platform links are returned and the
row identity and previous values still match. Old links are retained in the
protected job journal for reconciliation. Formula, dropdown or chip destinations
stop before paid submission; writes recheck these structures and read back saved
RAW values. A manual edit made during generation stops replacement.

## Railway setup

1. Keep the existing `TICKETVAULT_API_KEY` in secure Railway Variables. Reuse the
   existing key: generating a new key invalidates the old one immediately. Do not
   put it into chat, Sheets, Apps Script or source code.
2. Reuse the persistent `/data` volume. Journal default:
   `/data/arsenal-links.sqlite3` with `RAILWAY_VOLUME_MOUNT_PATH=/data`, or beside
   `SNAPSHOT_DB_PATH`. Optionally set `ARSENAL_LINKS_DB_PATH` explicitly. Keep
   backups and never remove the journal to retry a paid request.
3. Keep one replica and one Gunicorn worker as in `railway.json`. Four threads
   share the operation lock. More replicas/workers need a distributed lock.
4. Allow outbound HTTPS to `my-tix.net`, `sheets.googleapis.com` and the existing
   Google OAuth destinations. TicketVault base is fixed to
   `https://my-tix.net/api/v1`, with redirects refused. Cloud-task secrets/network
   settings do not configure Railway.

The bound script uses Google's own short-lived OAuth token; browser cookies do
not authorize `/api/arsenal/sheet/*`. Every prepare/start/poll proves actual edit
access through Google. No anonymous generation URL, key in a query string or new
shared secret is introduced. Setup's check proves Google editor access, configured
key presence and writable journal storage without reading passwords or generating.
A real TicketVault request is still needed to verify key validity/account approval.

## Generation and costs

1. Tick **Generate** on the account row. Its source fixture/date and seat are the
   intended match. TicketVault's automatic expected-game check matches opponent;
   the worksheet date must be correct too.
2. The backend rechecks source identity and reads its current F/G login. It calls
   `POST /passes/generate` for club `arsenal`, importing/updating every digital
   membership attached to that login. Each new digital membership costs 1 credit;
   previously paid digital passes update free. A family account can cost several
   digital-pass credits.
3. After a successful login, a free `/passes/arsenal/details` lookup matches the
   source supporter ID. Mismatches stop. With no supporter ID and several members,
   select the correct member from the **Link status** dropdown. No ID is guessed
   and no manual membership typing is needed.
4. The backend calls `/passes/arsenal/generate-onetime` for that member, with
   `wait: false` and the expected opponent. A new one-time pass costs 1 credit;
   an existing pass for the same game/seat is reused free.
5. Progress checks continue for this manually requested job. Completed iOS/Android
   links are saved in the same row and verified. No links are opened or fetched
   and nothing is sent to a customer.

Idle checks do not read accounts or call the backend. No generation starts from
startup, a clock, ordinary edits, multi-cell pastes, old duplicate edit triggers,
or team mapping. Only a valid manually checked control creates new queue work.
The minute trigger checks ongoing jobs and can advance an already approved job
through its stages. It processes one account per invocation to fit Google limits.

## Recovery

Both paid POSTs have durable submitting states. Duplicate clicks/restarts return
the saved job. An uncertain script submission is reconciled using the original
source fingerprint; the script never automatically resends start. Backend paid
POSTs also never automatically retry. Errors pause the row until a manual recheck.
Use **Arsenal links → Recheck selected row** after correcting Google access or a
transient check failure. Review TicketVault before any administrator-led reset.

A failed club login stops before one-time generation. Failed requests remain
reserved for review. Fixing a password does not silently create another paid job.
Source moves/identity changes, membership mismatches, changed helper headings or
changed destination values stop progress. Results stay in the protected journal
if a sheet write fails. Job results follow returned positions, never newest-pass
ordering. One-time match passes differ from single-use digital membership links.

## Website compatibility

`/arsenal` and prior APIs remain for recovery. That interface keeps its own credit
confirmation and preserves existing links by default. Before native setup, AF
contains row-relative hyperlinks to this interface; that earlier flow still
requires website confirmation. The sheet-only installed control is a checkbox,
not a hyperlink. Existing Google website OAuth settings remain unchanged; the
bound script uses Google's Apps Script authorization instead.

## Verification

Run `.venv/bin/python -m unittest discover -s tests -q`,
`node tests/test_sheet_script.cjs`, and JavaScript syntax checks. Tests use fake
Google/TicketVault transports and a mocked Apps Script runtime. They cover
password exclusion, actual editor gating, two-stage generation, duplicate paid
requests, uncertain responses, member choice, source changes, replacement
snapshots, complete links and X/Y-only writes. No test spends credits or modifies
a live account. Real Google trigger installation/consent and a paid end-to-end
run remain to be verified after secure setup.
