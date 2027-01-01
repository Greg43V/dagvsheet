# One-time Google Sheets installation

Use this in **GREG WORKSHEET 26/27 → Arsenal 26/27**. This is a bound Google Apps
Script, not a web app deployment. No new key, API secret or website sign-in is
needed in the script.

1. Open the spreadsheet. Choose **Extensions → Apps Script**.
2. If the project already has code, leave it in place. Click **+ → Script**, name
   the new file `ArsenalLinks`, and paste the full contents of
   [ArsenalLinks.gs](ArsenalLinks.gs). Save.
3. In the Apps Script editor, click **+** beside **Services**, select **Google
   Sheets API** (v4), then **Add**. This enables REST API access for the script's
   default Google Cloud project. With a custom Cloud project, enable Google Sheets
   API in that same project's Cloud Console as well.
4. Select **setupArsenalLinks** in the function selector and click **Run**.
   Choose the Google account that edits Greg worksheet and complete Google's
   authorization. Do not bypass an organization policy or blocked app warning;
   a Workspace administrator must allow the necessary permissions if blocked.
5. Return to **Arsenal 26/27**. There is now a **Generate** checkbox in AF for each
   account and **Link status** in AG. Tick Generate on one intended account.

The checkbox is the approval to use that row's login, incur TicketVault's normal
credit costs and replace that row's old one-time links after both new links are
ready. The password remains on the backend. A new digital membership on the
login costs 1 credit and a new one-time pass costs 1 credit; family logins can
have several digital memberships. Already-paid digital passes update free, and
existing one-time passes for the same game/seat are reused free.

Progress appears in Link status. Finished links appear under **One Time Barcode
- IOS link** and **One Time Barcode - Android link** on that same row. Old links
remain until successful replacement. If a login has several members without a
supporter ID in the source row, choose the correct member in Link status's
native dropdown. The choice confirms the one-time generation for that member.

An **Arsenal links → Recheck selected row** menu reconciles a failed or interrupted
check. It never blindly resubmits a paid request. Click the account row first.
If source identity changed, or an existing formula/dropdown/chip occupies the
output cells, the job stops for review.

## What setup does

It checks Railway's existing API key/journal configuration and Google editor
permission before modifying controls. It replaces only the previous website
shortcuts in AF, creates AG status, and preserves all existing ticket/account
columns. It refuses unrelated content or validation in those helper columns.
Re-run setup to add controls after extending the grid; existing queued jobs and
status values are retained.

Google asks for spreadsheet access, permission to make HTTPS requests to the
existing DagvSheet backend, and permission to install this script's triggers.
Apps Script supplies a short-lived Google OAuth token to the fixed Railway
service. No OAuth token, club password or TicketVault API key is stored in the
script or its document properties. Properties hold only queue state, source
fingerprints, request IDs and member choices.

Setup installs an edit trigger, an open/menu trigger and a progress-check trigger.
The clock checks only jobs created by a deliberate checkbox click. It does
nothing when the queue is empty and never starts new rows or team mappings on a
schedule. One account is processed per invocation to stay within Google's
execution limits; queued work continues on the minute check. Jobs stop on errors
until a manual recheck. No customer message, ticket delivery or ticket-link
opening is performed.

Installation and Google's authorization cannot be completed by a Sheets-cell
editing connector. A spreadsheet editor must run setup once, or authorize it
through an available authenticated browser session. Until then the old AF
shortcuts remain; the in-sheet trigger is not active. Do not label the feature
installed solely because the Railway endpoints are deployed.

Setup finishes with a nonblocking spreadsheet notification and an **Arsenal setup
complete** execution-log entry. It does not wait for a popup to be dismissed.
Older script copies used a blocking `SpreadsheetApp.getUi().alert(...)` at the end,
which can leave the editor waiting until Google's six-minute timeout. Replace
that final alert line with these two lines inside `setupArsenalLinks`, save and
run setup again:

```javascript
source.book.toast('Installed. Tick Generate beside an account.', 'Arsenal links', 8);
console.log('Arsenal setup complete.');
```

Alternatively copy the current full script for progress logs at every setup stage.
Setup itself does not start paid generation.

## Verification without credits

Run `node tests/test_sheet_script.cjs` from the repository root. It uses a mocked
Apps Script runtime, Google transports and the Railway API. It covers setup,
checkbox routing, family selection, progress, interrupted submissions and safe
reconciliation. The Python suite covers backend Google access and replacement
writes. A real installed trigger and real paid account still require a selected
live test after Google authorization.

## Setup errors

The backend reports Google's standard error reason without returning private
Google response bodies. `sheet_api_disabled` means enable Google Sheets API for
the Apps Script project's API consumer, as in step 3. `sheet_scope_required`
means reauthorize full `https://www.googleapis.com/auth/spreadsheets` permission;
with an explicit manifest, include that scope. `sheet_auth_required` means the
Google token was not accepted. `sheet_not_found` means the account cannot access
the target workbook. A plain HTTP 403 needs the authorizing editor account,
protected header/output ranges or Workspace policy checked. These failures do
not prove a TicketVault key is invalid. Setup does not generate paid passes.

When available, the disabled-API error includes Google's numeric API consumer
project ID and a fixed Google Console link for that exact project. This is useful
when Apps Script shows `Default` and `Sheets` is already listed. The identifier is
safe to share for diagnosis. Do not create/switch Cloud projects or replace keys
just to clear this error; first identify the consumer Google actually named.
