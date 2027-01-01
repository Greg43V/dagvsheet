"""Manual TicketVault generation. No scheduler, stored OAuth tokens, or link fetching.

API contract: user-supplied Ticket Vault.pdf, pages 38 and 42–45.
The durable journal is written before a generation request. An uncertain POST is
never retried automatically. Google writes use the requesting editor's token.
"""
from contextlib import contextmanager
from datetime import datetime, timezone, date
from hashlib import sha256
from pathlib import Path
from urllib.parse import quote, urlsplit
import json
import os
import re
import secrets
import sqlite3
import threading
import requests


BASE = 'https://my-tix.net/api/v1'
TITLE = 'Arsenal links'
HEADERS = ['Request ID', 'Ticket', 'Source row', 'Order number', 'Order ID', 'Fixture',
           'Match date', 'Membership number', 'Holder', 'Seat', 'Status', 'Pass ID',
           'Ticket link', 'iPhone link', 'Android link', 'Updated at', 'Detail']
OPPONENTS = {'cfc': 'Chelsea', 'mufc': 'Manchester United', 'mcfc': 'Manchester City',
             'thfc': 'Tottenham', 'lfc': 'Liverpool', 'nufc': 'Newcastle United',
             'avfc': 'Aston Villa', 'bhafc': 'Brighton', 'cpfc': 'Crystal Palace',
             'ffc': 'Fulham', 'bfc': 'Brentford', 'nffc': 'Nottingham Forest',
             'lufc': 'Leeds United', 'afcb': 'Bournemouth', 'efc': 'Everton'}


class ArsenalError(Exception):
    def __init__(self, message, code='arsenal_error', status=400):
        super().__init__(message)
        self.code, self.status = code, status


def stamp():
    return datetime.now(timezone.utc).isoformat()


def fingerprint(order):
    fields = ('sourceRow', 'orderNumber', 'orderId', 'home', 'away', 'quantity',
              'eventDate', 'section', 'allocationText', 'seatInfo')
    return sha256(json.dumps({k: order.get(k) for k in fields}, sort_keys=True).encode()).hexdigest()


def membership_numbers(raw, quantity):
    if not isinstance(raw, list) or not 1 <= len(raw) <= 50:
        raise ArsenalError('Enter between 1 and 50 membership numbers.')
    values = [str(v).strip() for v in raw]
    if any(not re.fullmatch(r'[0-9]{1,24}', v) for v in values) or len(set(values)) != len(values):
        raise ArsenalError('Use distinct numeric membership numbers, one per ticket.')
    if quantity is None or quantity != int(quantity) or len(values) != int(quantity):
        raise ArsenalError('The membership count must equal the order ticket quantity (maximum 50).')
    return values


def opponent(order):
    if order.get('home') != 'afc' or not order.get('away') or order['away'] == 'afc':
        raise ArsenalError('Select an Arsenal home order for this action.')
    # Saved aliases can include malformed import text. Never send those to the API.
    name = OPPONENTS.get(order['away'], order['away'])
    if not re.fullmatch(r"[A-Za-zÀ-ž0-9 .&'’-]{2,100}", name):
        raise ArsenalError('The opponent name needs review before generation.')
    return name


def safe_link(value):
    if value is None:
        return ''
    if not isinstance(value, str) or len(value) > 4096:
        raise ArsenalError('TicketVault returned an invalid link. Review the pass in TicketVault.', 'invalid_result', 502)
    try:
        p = urlsplit(value)
        valid = p.scheme == 'https' and bool(p.hostname) and not p.username and not p.password and p.port in (None, 443)
    except ValueError:
        valid = False
    if not valid:
        raise ArsenalError('TicketVault returned an invalid link. Review the pass in TicketVault.', 'invalid_result', 502)
    return value


class TicketVault:
    def __init__(self, key, session=None):
        self.key, self.session = key, session or requests.Session()

    def call(self, method, path, payload=None):
        if not self.key:
            raise ArsenalError('Add TICKETVAULT_API_KEY in Railway Variables to enable generation.', 'setup_required', 503)
        try:
            r = self.session.request(method, BASE + path, json=payload,
                                     headers={'X-API-Key': self.key, 'Accept': 'application/json'},
                                     timeout=30, allow_redirects=False)
        except requests.RequestException:
            raise ArsenalError('TicketVault did not respond. Check the saved request before trying generation again.',
                               'upstream_unavailable', 502) from None
        if r.status_code == 429:
            delay = r.headers.get('Retry-After', '60')
            raise ArsenalError('TicketVault rate limit reached. Retry the check after ' +
                               (delay if str(delay).isdigit() else '60') + ' seconds.', 'rate_limited', 429)
        if r.status_code == 402:
            raise ArsenalError('TicketVault has insufficient available credits.', 'insufficient_credits', 402)
        if r.status_code in (401, 403):
            raise ArsenalError('TicketVault access was denied. Check the existing API key and account approval.', 'ticketvault_denied', 502)
        if r.status_code != 200:
            # Do not leak upstream bodies containing credentials, holders or links.
            raise ArsenalError('TicketVault refused the request (HTTP ' + str(r.status_code) + '). Review it in TicketVault.', 'upstream_error', 502)
        try:
            value = r.json()
            if not isinstance(value, dict):
                raise ValueError()
            return value
        except ValueError:
            raise ArsenalError('TicketVault returned an unreadable response.', 'invalid_result', 502) from None

    def members(self, numbers):
        found = {n: [] for n in numbers}
        for offset in range(0, 20000, 100):
            page = self.call('GET', '/passes?club=arsenal&pass_type=season&limit=100&offset=' + str(offset))
            passes = page.get('passes')
            if not isinstance(passes, list):
                raise ArsenalError('TicketVault did not return a pass list.', 'invalid_result', 502)
            for p in passes:
                n = str(p.get('member_number', '')).strip()
                if n in found and p.get('club') == 'arsenal' and p.get('pass_type') in ('season', 'seasons'):
                    found[n].append({'member': n, 'digitalPassId': p.get('id'),
                                     'holder': str(p.get('holder_name') or ''),
                                     'event': str(p.get('current_game') or p.get('event') or ''),
                                     'seat': str(p.get('seat') or '')})
            if len(passes) < 100:
                break
        else:
            raise ArsenalError('The TicketVault pass list is too large to match safely.')
        if any(len(found[n]) != 1 for n in numbers):
            raise ArsenalError('Each membership must identify exactly one active Arsenal digital pass in TicketVault.')
        return [found[n][0] for n in numbers]


class Journal:
    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.RLock()

    @contextmanager
    def db(self):
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        os.close(fd)
        self.path.chmod(0o600)
        db = sqlite3.connect(self.path, timeout=15)
        try:
            db.execute('CREATE TABLE IF NOT EXISTS arsenal_jobs (id TEXT PRIMARY KEY, request_key TEXT UNIQUE NOT NULL, data TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS arsenal_reservations (reservation TEXT PRIMARY KEY, job_id TEXT NOT NULL)')
            with db:
                yield db
        finally:
            db.close()
        self.path.chmod(0o600)

    def get(self, job_id):
        with self.db() as db:
            r = db.execute('SELECT data FROM arsenal_jobs WHERE id=?', (job_id,)).fetchone()
        if not r:
            raise ArsenalError('Saved request not found.', 'not_found', 404)
        return json.loads(r[0])

    def claim(self, job):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            old = db.execute('SELECT data FROM arsenal_jobs WHERE request_key=?', (job['key'],)).fetchone()
            if old:
                return json.loads(old[0]), False
            # One membership/fixture/date cannot be assigned to two separate orders.
            for n in job['numbers']:
                reservation = json.dumps([job['sheet'], n, job['opponent'], job['date']])
                if db.execute('SELECT 1 FROM arsenal_reservations WHERE reservation=?', (reservation,)).fetchone():
                    raise ArsenalError('A membership is already reserved for this fixture by another saved request. Review that request first.')
                db.execute('INSERT INTO arsenal_reservations VALUES (?,?)', (reservation, job['id']))
            db.execute('INSERT INTO arsenal_jobs VALUES (?,?,?)', (job['id'], job['key'], json.dumps(job)))
        return job, True

    def save(self, job):
        with self.db() as db:
            db.execute('UPDATE arsenal_jobs SET data=? WHERE id=?', (json.dumps(job), job['id']))

    def for_order(self, sheet, source):
        with self.db() as db:
            rows = db.execute('SELECT data FROM arsenal_jobs ORDER BY rowid DESC LIMIT 1000').fetchall()
        return [j for r in rows if (j := json.loads(r[0]))['sheet'] == sheet and j['fingerprint'] == source]


class LinkSheet:
    """Only writes the dedicated tab. RAW values preserve links as literal text."""
    def __init__(self, sheet, token, session=None):
        self.base = 'https://sheets.googleapis.com/v4/spreadsheets/' + quote(sheet, safe='')
        self.token, self.session = token, session or requests.Session()

    def call(self, method, path, payload=None):
        try:
            r = self.session.request(method, self.base + path, json=payload,
                                     headers={'Authorization': 'Bearer ' + self.token},
                                     timeout=25, allow_redirects=False)
        except requests.RequestException:
            raise ArsenalError('Could not confirm the spreadsheet write. Recheck this saved request; do not generate again.', 'sheet_unavailable', 502) from None
        if r.status_code != 200:
            # Error bodies can contain private cell values. Classify Google's
            # standard reason codes, but never return its raw message or body.
            try:
                body = r.json()
                error = body.get('error', {}) if isinstance(body, dict) else {}
                error = error if isinstance(error, dict) else {}
                entries = [*(error.get('details') or []), *(error.get('errors') or [])]
                reasons = {e['reason'] for e in entries if isinstance(e, dict) and isinstance(e.get('reason'), str)}
            except (ValueError, TypeError):
                reasons = set()
            if reasons & {'SERVICE_DISABLED', 'accessNotConfigured'}:
                # A managed/default Apps Script project may hide its number in
                # the editor. Google's consumer ID identifies the actual block.
                # Only numeric project IDs are exposed, never arbitrary metadata.
                projects = set()
                for entry in entries:
                    metadata = entry.get('metadata') if isinstance(entry, dict) else None
                    if not isinstance(metadata, dict) or metadata.get('service') not in (None, 'sheets.googleapis.com'):
                        continue
                    consumer = metadata.get('consumer')
                    match = re.fullmatch(r'projects/([0-9]{1,24})', consumer) if isinstance(consumer, str) else None
                    if match:
                        projects.add(match[1])
                message = error.get('message')
                if not projects and isinstance(message, str):
                    match = re.search(r'has not been used in project ([0-9]{1,24})\b', message)
                    if match:
                        projects.add(match[1])
                if len(projects) == 1:
                    project = next(iter(projects))
                    raise ArsenalError('Google reports Sheets API disabled for API consumer project ' + project + '. Exact API settings: https://console.cloud.google.com/apis/library/sheets.googleapis.com?project=' + project + ' . If Apps Script shows Default and Sheets is already listed under Services, share this project number before changing projects.', 'sheet_api_disabled', 502)
                raise ArsenalError('Google Sheets API is not enabled for the Apps Script Google Cloud project. In Apps Script, click + beside Services, select Google Sheets API, click Add, then run setupArsenalLinks again. For a custom Cloud project, enable the API in that same project.', 'sheet_api_disabled', 502)
            if reasons & {'ACCESS_TOKEN_SCOPE_INSUFFICIENT', 'insufficientPermissions'}:
                raise ArsenalError('Google authorization is missing the spreadsheets permission. Grant https://www.googleapis.com/auth/spreadsheets in Apps Script authorization, then run setupArsenalLinks again.', 'sheet_scope_required', 403)
            if r.status_code == 401:
                raise ArsenalError('Google did not accept this authorization token. Reauthorize the Google connection and retry the saved request.', 'sheet_auth_required', 401)
            if r.status_code == 404:
                raise ArsenalError('This Google account cannot find the target spreadsheet. Check the spreadsheet account and sharing permissions.', 'sheet_not_found', 404)
            if r.status_code == 403:
                raise ArsenalError('Google Sheets refused this request (HTTP 403). Check that the authorizing account is an editor and can edit the header and destination cells; a protected range or Workspace policy can also block it.', 'sheet_denied', 403)
            raise ArsenalError('Google Sheets refused the request (HTTP ' + str(r.status_code) + '). No automatic retry was sent; recheck the saved request.', 'sheet_denied', 502)
        return r.json()

    def ensure(self):
        data = self.call('GET', '?fields=sheets(properties(sheetId,title))')
        tabs = [s for s in data.get('sheets', []) if s['properties']['title'] == TITLE]
        if not tabs:
            created = self.call('POST', ':batchUpdate', {'requests': [{'addSheet': {'properties': {'title': TITLE, 'gridProperties': {'rowCount': 1000, 'columnCount': len(HEADERS), 'frozenRowCount': 1}}}}]})
            gid = created['replies'][0]['addSheet']['properties']['sheetId']
            self.call('POST', ':batchUpdate', {'requests': [
                {'repeatCell': {'range': {'sheetId': gid, 'startRowIndex': 0, 'endRowIndex': 1, 'startColumnIndex': 0, 'endColumnIndex': len(HEADERS)},
                                'cell': {'userEnteredFormat': {'textFormat': {'bold': True}, 'wrapStrategy': 'WRAP'}}, 'fields': 'userEnteredFormat(textFormat.bold,wrapStrategy)'}},
                {'updateDimensionProperties': {'range': {'sheetId': gid, 'dimension': 'COLUMNS', 'startIndex': 0, 'endIndex': len(HEADERS)}, 'properties': {'pixelSize': 160}, 'fields': 'pixelSize'}},
                {'updateDimensionProperties': {'range': {'sheetId': gid, 'dimension': 'COLUMNS', 'startIndex': 12, 'endIndex': 15}, 'properties': {'pixelSize': 300}, 'fields': 'pixelSize'}}]})
        header = self.call('GET', '/values/' + quote("'Arsenal links'!A1:Q1", safe='')).get('values', [])
        if not header:
            # Never initialise over an existing populated tab with a missing header.
            content = self.call('GET', '/values/' + quote("'Arsenal links'!A1:Q", safe='')).get('values', [])
            if content:
                raise ArsenalError('The Arsenal links tab has data but no matching header. Nothing was overwritten.')
            self.call('PUT', '/values/' + quote("'Arsenal links'!A1:Q1", safe='') + '?valueInputOption=RAW', {'values': [HEADERS]})
        elif header[0] != HEADERS:
            raise ArsenalError('The Arsenal links tab headings have changed. Nothing was overwritten.')

    def verify_editor(self):
        self.ensure()
        metadata = self.call('GET', '?fields=sheets(properties(sheetId,title))')
        sheet = next(s['properties'] for s in metadata['sheets'] if s['properties']['title'] == TITLE)
        # The known A1 header is "Request ID". This exact no-match write checks
        # edit permission before exposing account-level TicketVault pass data.
        self.call('POST', ':batchUpdate', {'requests': [{'findReplace': {
            'find': '__dagvsheet_editor_check__', 'replacement': '__dagvsheet_editor_check__',
            'range': {'sheetId': sheet['sheetId'], 'startRowIndex': 0, 'endRowIndex': 1,
                      'startColumnIndex': 0, 'endColumnIndex': 1},
            'matchCase': True, 'matchEntireCell': True, 'searchByRegex': False, 'includeFormulas': False}}]})

    def rows(self, job):
        order, out = job['order'], []
        for i, member in enumerate(job['members']):
            result = job['results'][i]
            links = result.get('links', {})
            out.append([job['id'], i + 1, order['sourceRow'], order.get('orderNumber', ''), order.get('orderId', ''),
                        order['home'] + ' v ' + order['away'], job['date'], member['member'], member['holder'],
                        result.get('seat') or member['seat'], result['status'], result.get('passId', ''),
                        links.get('both', ''), links.get('apple', ''), links.get('google', ''), stamp(), result.get('detail', '')])
        return out

    def write(self, job):
        self.ensure()
        current = self.call('GET', '/values/' + quote("'Arsenal links'!A2:Q", safe='')).get('values', [])
        owned = [(i + 2, r) for i, r in enumerate(current) if r and r[0] == job['id']]
        wanted = self.rows(job)
        if not owned:
            self.call('POST', '/values/' + quote("'Arsenal links'!A:Q", safe='') + ':append?valueInputOption=RAW&insertDataOption=INSERT_ROWS', {'values': wanted})
        else:
            if len(owned) != len(wanted) or any(str(r[1] if len(r) > 1 else '') != str(i + 1) for i, (_, r) in enumerate(owned)):
                raise ArsenalError('The saved request rows were changed. Review Arsenal links before continuing.')
            immutable = (0, 1, 2, 3, 4, 5, 6, 7)
            for i, (_, row) in enumerate(owned):
                if any(str(row[c] if len(row) > c else '') != str(wanted[i][c]) for c in immutable):
                    raise ArsenalError('The saved order or membership cells were edited. Nothing was overwritten.')
                if any(len(row) > c and row[c] and str(row[c]) != str(wanted[i][c]) for c in (11, 12, 13, 14)):
                    raise ArsenalError('Existing pass IDs or links differ from this saved request. Nothing was overwritten.')
            spans = ["'Arsenal links'!I" + str(row) + ':Q' + str(row) for row, _ in owned]
            query = '&'.join('ranges=' + quote(span, safe='') for span in spans)
            native = self.call('GET', '?' + query + '&includeGridData=true&fields=sheets(data(rowData(values(userEnteredValue,dataValidation,chipRuns))))')
            if not native.get('sheets') or not any(s.get('data') for s in native['sheets']):
                raise ArsenalError('Could not verify result-cell metadata. Nothing was overwritten.', 'sheet_verification', 502)
            for sheet in native.get('sheets', []):
                for grid in sheet.get('data', []):
                    for row in grid.get('rowData', []):
                        for cell in row.get('values', []):
                            if cell.get('dataValidation') or cell.get('chipRuns') or 'formulaValue' in cell.get('userEnteredValue', {}):
                                raise ArsenalError('Arsenal links contains a formula, dropdown or chip in a result cell. Nothing was overwritten.')
            self.call('POST', '/values:batchUpdate', {'valueInputOption': 'RAW', 'data': [
                {'range': "'Arsenal links'!I" + str(row) + ':Q' + str(row), 'values': [wanted[i][8:]]}
                for i, (row, _) in enumerate(owned)]})
        # Reconcile an uncertain append by request ID on the next manual check.
        final = self.call('GET', '/values/' + quote("'Arsenal links'!A2:Q", safe='')).get('values', [])
        found = [r for r in final if r and r[0] == job['id']]
        def padded(row):
            return [str(v) for v in row] + [''] * (len(HEADERS) - len(row))
        if [padded(r) for r in found] != [padded(r) for r in wanted]:
            raise ArsenalError('Spreadsheet verification failed. Recheck the saved request before generating again.', 'sheet_verification', 502)


class ArsenalLinks:
    def __init__(self, sheet, journal=None, vault=None, sheet_factory=None):
        self.sheet, self.journal = sheet, journal
        self.vault = vault or TicketVault(os.getenv('TICKETVAULT_API_KEY', ''))
        self.sheet_factory = sheet_factory or (lambda token: LinkSheet(sheet, token))

    def ready(self):
        return bool(self.journal and self.vault.key)

    def preview(self, order, raw, match_date):
        if not self.ready():
            raise ArsenalError('Arsenal links needs TICKETVAULT_API_KEY and persistent storage in Railway. See the setup notes.', 'setup_required', 503)
        opponent_name = opponent(order)
        numbers = membership_numbers(raw, order['quantity'])
        try:
            day = date.fromisoformat(match_date)
            if day < datetime.now(timezone.utc).date():
                raise ValueError()
        except (TypeError, ValueError):
            raise ArsenalError('Enter the upcoming match date as YYYY-MM-DD.') from None
        return {'sheet': self.sheet, 'order': order, 'fingerprint': fingerprint(order), 'numbers': numbers,
                'opponent': opponent_name, 'date': day.isoformat(), 'members': self.vault.members(numbers)}

    def public(self, job):
        return {'id': job['id'], 'state': job['state'], 'results': job['results'],
                'sheetSaved': job.get('sheetSaved', False), 'creditsCharged': job.get('creditsCharged'),
                'message': job.get('message', ''), 'sheetUrl': 'https://docs.google.com/spreadsheets/d/' + self.sheet + '/edit'}

    def start(self, preview, order, token):
        if preview['fingerprint'] != fingerprint(order) or preview['sheet'] != self.sheet:
            raise ArsenalError('The order changed. Review it again before generating.', 'source_changed', 409)
        with self.journal.lock:
            # Check repeats before re-reading memberships: never duplicate a paid POST.
            key = sha256(json.dumps([self.sheet, preview['fingerprint'], sorted(preview['numbers']), preview['date']]).encode()).hexdigest()
            job = {**preview, 'key': key, 'id': secrets.token_urlsafe(18), 'state': 'prepared',
                   'results': [{'status': 'prepared'} for _ in preview['numbers']], 'createdAt': stamp()}
            job, fresh = self.journal.claim(job)
            if not fresh and job['state'] != 'prepared':
                return self.public(job)
            current = self.vault.members(job['numbers'])
            if current != job['members']:
                job.update(state='review_required', sheetSaved=False, message='The digital passes changed after preview. Review in TicketVault; generation was not sent.',
                           results=[{'status': 'review_required'} for _ in job['numbers']])
                self.journal.save(job)
                return self.public(job)
            writer = self.sheet_factory(token)
            # Prove this Google user can edit, and create the audit rows BEFORE spending credits.
            writer.write(job)
            job.update(state='submitting', sheetSaved=True)
            self.journal.save(job)
            try:
                response = self.vault.call('POST', '/passes/arsenal/generate-onetime',
                                           {'identifiers': job['numbers'], 'wait': False, 'expected_game': job['opponent']})
                self.ingest_start(job, response)
            except ArsenalError:
                job.update(state='uncertain', sheetSaved=False,
                           results=[{'status': 'unconfirmed', 'detail': 'Check TicketVault before any new generation.'} for _ in job['numbers']],
                           message='Generation could not be confirmed. Check TicketVault before any new generation; this request will not be resent.')
                self.journal.save(job)
                raise
            job['sheetSaved'] = False
            self.journal.save(job)
            writer.write(job)
            job['sheetSaved'] = True
            self.journal.save(job)
            return self.public(job)

    def outcome(self, result):
        state = result.get('status')
        if state in ('generated', 'already_exists'):
            p = result.get('existing_pass') if state == 'already_exists' else result
            if not isinstance(p, dict) or type(p.get('pass_id')) is not int or p['pass_id'] < 1:
                return {'status': 'review_required', 'detail': 'Pass details missing; inspect TicketVault.'}
            links = p.get('links') or {}
            result = {'status': state, 'passId': p['pass_id'], 'seat': str(p.get('seat') or ''),
                      'links': {k: safe_link(links.get(k)) for k in ('both', 'apple', 'google')}}
            if not result['links']['both']:
                result.update(status='review_required', detail='No universal ticket link was returned. Review this pass in TicketVault.')
            return result
        if state == 'queued':
            return {'status': 'queued', 'position': result.get('position')}
        if state == 'already_queued':
            return {'status': 'already_queued', 'detail': 'Another TicketVault job already holds this pass. Check it in TicketVault.'}
        return {'status': str(state or 'review_required')[:60], 'detail': 'Not generated. Review this membership in TicketVault.'}

    def ingest_start(self, job, response):
        results = response.get('results')
        if not isinstance(results, list) or len(results) != len(job['numbers']):
            raise ArsenalError('TicketVault returned unexpected results.', 'invalid_result', 502)
        for n, result in zip(job['numbers'], results):
            if str(result.get('identifier', '')).strip() != n:
                raise ArsenalError('TicketVault results did not match the requested memberships.', 'invalid_result', 502)
        positions = [r.get('position') for r in results if r.get('status') == 'queued']
        if any(type(p) is not int or p < 1 for p in positions) or len(positions) != len(set(positions)):
            raise ArsenalError('TicketVault returned invalid result positions.', 'invalid_result', 502)
        job['results'] = [self.outcome(r) for r in results]
        remote = response.get('job_token')
        if remote is not None and (not isinstance(remote, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,120}', remote)):
            raise ArsenalError('TicketVault returned an invalid job token.', 'invalid_result', 502)
        job['remoteJob'] = remote
        if any(r['status'] == 'queued' for r in job['results']) and not remote:
            raise ArsenalError('TicketVault did not return the queued job.', 'invalid_result', 502)
        job['state'] = 'running' if remote else 'finished'
        job['creditsCharged'] = response.get('credits_charged')

    def sync(self, job_id, order, token):
        with self.journal.lock:
            job = self.journal.get(job_id)
            if job['sheet'] != self.sheet or fingerprint(order) != job['fingerprint']:
                raise ArsenalError('The source order changed. Saved links are retained; review them before writing.', 'source_changed', 409)
            if job['state'] == 'running':
                previous = json.dumps([job['state'], job['results'], job.get('creditsCharged')], sort_keys=True)
                remote = self.vault.call('GET', '/jobs/' + quote(job['remoteJob'], safe='') + '/status')
                self.ingest_poll(job, remote)
                if previous == json.dumps([job['state'], job['results'], job.get('creditsCharged')], sort_keys=True) and job.get('sheetSaved'):
                    return self.public(job)
                job['sheetSaved'] = False
                self.journal.save(job)
            if job['state'] in ('submitting', 'uncertain', 'review_required', 'prepared'):
                job['message'] = job.get('message') or 'Generation is unconfirmed or was not sent. Review in TicketVault; no automatic generation retry.'
                if job['state'] == 'submitting':
                    job['results'] = [{'status': 'unconfirmed', 'detail': 'Check TicketVault before any new generation.'} for _ in job['numbers']]
                job['sheetSaved'] = False
                self.journal.save(job)
                self.sheet_factory(token).write(job)
                job['sheetSaved'] = True
                self.journal.save(job)
                return self.public(job)
            self.sheet_factory(token).write(job)
            job['sheetSaved'] = True
            self.journal.save(job)
            return self.public(job)

    def ingest_poll(self, job, remote):
        state = remote.get('status')
        if state not in ('pending', 'queued', 'processing', 'running', 'completed', 'failed'):
            raise ArsenalError('TicketVault returned an unknown job state.', 'invalid_result', 502)
        complete = state in ('completed', 'failed')
        entries = {}
        for p in remote.get('passes', []):
            pos = p.get('position')
            if pos in entries:
                raise ArsenalError('TicketVault repeated a result position.', 'invalid_result', 502)
            entries[pos] = {**p, 'status': 'generated'}
        for e in remote.get('errors', []):
            pos = e.get('position')
            if pos in entries:
                raise ArsenalError('TicketVault repeated a result position.', 'invalid_result', 502)
            entries[pos] = e
        for i, old in enumerate(job['results']):
            if old['status'] != 'queued':
                continue
            pos = old.get('position')
            if not isinstance(pos, int) or pos < 1:
                raise ArsenalError('TicketVault omitted a result position.', 'invalid_result', 502)
            if pos in entries:
                job['results'][i] = self.outcome(entries[pos])
            elif complete:
                job['results'][i] = {'status': 'not_made', 'detail': 'The job ended before returning this pass. Review TicketVault.'}
        if complete:
            job['state'] = 'finished'
            job['creditsCharged'] = remote.get('credits_charged')


def configured_links(sheet):
    path = os.getenv('ARSENAL_LINKS_DB_PATH')
    if not path and os.getenv('RAILWAY_VOLUME_MOUNT_PATH'):
        path = str(Path(os.environ['RAILWAY_VOLUME_MOUNT_PATH']) / 'arsenal-links.sqlite3')
    if not path and os.getenv('SNAPSHOT_DB_PATH'):
        path = str(Path(os.environ['SNAPSHOT_DB_PATH']).with_name('arsenal-links.sqlite3'))
    return ArsenalLinks(sheet, Journal(path) if path else None)
