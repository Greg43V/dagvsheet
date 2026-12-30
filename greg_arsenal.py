"""Generate from existing Greg worksheet logins; passwords stay request-local.

Only F/G are used for the login. Only X/Y are written. Card and payment columns
are never read. The job journal contains row identity and results, never passwords.
"""
from hashlib import sha256
from urllib.parse import quote
import json
import re
import secrets

from arsenal import ArsenalError, LinkSheet, stamp

GREG_SHEET = '1OXV7UCfwwcUi7pCNzxA5juUUyTGNOinbdMeHYbQAdro'
GREG_GID = 649772671
GREG_TAB = 'Arsenal 26/27'
SCHEMA = {5: 'Email', 6: 'Password', 7: 'Supporter ID', 8: 'New Supporter ID',
          9: 'Name', 12: 'Block', 13: 'Row', 14: 'Seat',
          23: 'One Time Barcode - IOS link', 24: 'One Time Barcode - Android link'}


def identity(account):
    fields = ('sourceRow', 'email', 'member', 'name', 'block', 'row', 'seat', 'fixture')
    return sha256(json.dumps({k: account.get(k) for k in fields}, sort_keys=True).encode()).hexdigest()


def row_links(account):
    return [account['iosLink'], account['androidLink']]


def replacement_allowed(job, account):
    return job.get('replaceLinks') is True and row_links(account) == job.get('previousLinks')


def fixture_heading(value):
    return bool(re.match(r'^Arsenal\s+(?:v(?:s\.?)?|versus)\s+\S', str(value).strip(), re.I))


def from_cells(row, email, middle, links, fixture):
    def cell(index):
        return str(middle[index - 7]).strip() if len(middle) > index - 7 else ''
    old, new = cell(7), cell(8)
    member = new if re.fullmatch(r'\d{1,24}', new) else old if re.fullmatch(r'\d{1,24}', old) else ''
    return {'sourceRow': row, 'email': str(email).strip(), 'member': member, 'name': cell(9),
            'block': cell(12), 'row': cell(13), 'seat': cell(14), 'fixture': fixture,
            'iosLink': str(links[0]) if links else '', 'androidLink': str(links[1]) if len(links) > 1 else ''}


class GregSheet(LinkSheet):
    def __init__(self, token, session=None):
        super().__init__(GREG_SHEET, token, session)

    def schema(self):
        meta = self.call('GET', '?fields=sheets(properties(sheetId,title,gridProperties(rowCount,columnCount)))')
        tabs = [s['properties'] for s in meta.get('sheets', []) if s['properties']['sheetId'] == GREG_GID]
        if len(tabs) != 1 or tabs[0]['title'] != GREG_TAB or tabs[0]['gridProperties']['columnCount'] < 25:
            raise ArsenalError('The Greg Arsenal worksheet moved or changed. No cells were changed.')
        header = self.values(["'Arsenal 26/27'!F1:Y1"])[0]
        cells = header[0] if header else []
        if any(len(cells) <= i - 5 or str(cells[i - 5]).strip().casefold() != label.casefold() for i, label in SCHEMA.items()):
            raise ArsenalError('The Greg Arsenal email/password or output headings changed. No cells were changed.')
        return tabs[0]['gridProperties']['rowCount']

    def values(self, ranges):
        query = '&'.join('ranges=' + quote(r, safe='') for r in ranges)
        payload = self.call('GET', '/values:batchGet?' + query + '&valueRenderOption=UNFORMATTED_VALUE')
        result = payload.get('valueRanges')
        if not isinstance(result, list) or len(result) != len(ranges):
            raise ArsenalError('Could not read the requested Greg worksheet cells.', 'sheet_unavailable', 502)
        return [r.get('values', []) for r in result]

    def editor(self):
        self.schema()
        self.call('POST', ':batchUpdate', {'requests': [{'findReplace': {
            'find': '__dagvsheet_editor_check__', 'replacement': '__dagvsheet_editor_check__',
            'range': {'sheetId': GREG_GID, 'startRowIndex': 0, 'endRowIndex': 1, 'startColumnIndex': 5, 'endColumnIndex': 6},
            'matchCase': True, 'matchEntireCell': True, 'searchByRegex': False, 'includeFormulas': False}}]})

    def accounts(self):
        end = self.schema()
        headings, emails, middle, links = self.values([
            "'Arsenal 26/27'!A2:A" + str(end), "'Arsenal 26/27'!F2:F" + str(end),
            "'Arsenal 26/27'!H2:O" + str(end), "'Arsenal 26/27'!X2:Y" + str(end)])
        result, fixture = [], ''
        for i in range(max(len(headings), len(emails), len(middle))):
            label = headings[i][0] if i < len(headings) and headings[i] else ''
            if fixture_heading(label):
                fixture = str(label).strip()
            email = str(emails[i][0]).strip() if i < len(emails) and emails[i] else ''
            if '@' not in email or '\n' in email:
                continue
            result.append(from_cells(i + 2, email, middle[i] if i < len(middle) else [],
                                     links[i] if i < len(links) else [], fixture))
        return result

    def account(self, row, *, credentials=False):
        end = self.schema()
        if type(row) is not int or not 2 <= row <= end:
            raise ArsenalError('Choose a current Greg Arsenal account row.')
        spans = ["'Arsenal 26/27'!A2:A" + str(row), "'Arsenal 26/27'!F" + str(row),
                 "'Arsenal 26/27'!H" + str(row) + ':O' + str(row),
                 "'Arsenal 26/27'!X" + str(row) + ':Y' + str(row)]
        if credentials:
            spans.append("'Arsenal 26/27'!G" + str(row))
        data = self.values(spans)
        fixture = ''
        for r in data[0]:
            if r and fixture_heading(r[0]):
                fixture = str(r[0]).strip()
        email = str(data[1][0][0]).strip() if data[1] and data[1][0] else ''
        if not re.fullmatch(r'[^\s,@]+@[^\s,@]+\.[^\s,@]+', email):
            raise ArsenalError('This row does not have a valid login email in column F.')
        account = from_cells(row, email, data[2][0] if data[2] else [], data[3][0] if data[3] else [], fixture)
        password = str(data[4][0][0]) if credentials and data[4] and data[4][0] else None
        if credentials and (not password or any(c in password for c in ('\n', '\r', '\x00'))):
            raise ArsenalError('This row needs a valid single-line password in column G.')
        return account, password

    def verify_destination(self, row):
        span = "'Arsenal 26/27'!X" + str(row) + ':Y' + str(row)
        native = self.call('GET', '?ranges=' + quote(span, safe='') + '&includeGridData=true&fields=sheets(data(rowData(values(userEnteredValue,dataValidation,chipRuns))))')
        if not native.get('sheets'):
            raise ArsenalError('Could not verify the destination cells. No links were written.')
        for sheet in native['sheets']:
            for grid in sheet.get('data', []):
                for r in grid.get('rowData', []):
                    for cell in r.get('values', []):
                        if cell.get('dataValidation') or cell.get('chipRuns') or 'formulaValue' in cell.get('userEnteredValue', {}):
                            raise ArsenalError('X/Y contain a formula, dropdown or chip. Those cells were preserved.')

    def write_links(self, job):
        self.editor()
        row = job['account']['sourceRow']
        current, _ = self.account(row)
        if identity(current) != job['fingerprint']:
            raise ArsenalError('This Greg row changed or moved. Saved results are retained; no links were written.', 'source_changed', 409)
        result = job.get('result') or {}
        links = result.get('links') or {}
        wanted = [links.get('apple', ''), links.get('google', '')]
        if not any(wanted):
            return False
        existing = row_links(current)
        if job.get('replaceLinks') and not all(wanted):
            raise ArsenalError('TicketVault did not return both iOS and Android links. Previous links were preserved.', 'incomplete_links', 409)
        if any(old and old != new for old, new in zip(existing, wanted)) and not replacement_allowed(job, current):
            raise ArsenalError('X/Y already contain different links. They were preserved; review the saved result.', 'existing_links', 409)
        span = "'Arsenal 26/27'!X" + str(row) + ':Y' + str(row)
        self.verify_destination(row)
        if existing != wanted:
            self.call('PUT', '/values/' + quote(span, safe='') + '?valueInputOption=RAW', {'values': [wanted]})
        saved = self.values([span])[0]
        actual = (saved[0] if saved else []) + ['', '']
        if [str(v) for v in actual[:2]] != wanted:
            raise ArsenalError('Could not verify X/Y. Recheck this saved request before generating again.', 'sheet_verification', 502)
        return True


class GregArsenal:
    def __init__(self, legacy, sheet_factory=None):
        self.vault, self.journal = legacy.vault, legacy.journal
        self.parser = legacy
        self.sheet_factory = sheet_factory or (lambda token: GregSheet(token))

    def ready(self):
        return bool(self.journal and self.vault.key)

    def preview(self, row, token, *, replace_existing=False):
        sheet = self.sheet_factory(token)
        sheet.editor()
        account, _ = sheet.account(row)
        if not account['fixture']:
            raise ArsenalError('This row has no Arsenal fixture heading above it. Check the worksheet before generation.')
        if not replace_existing and (account['iosLink'] or account['androidLink']):
            raise ArsenalError('This row already has one-time links in X/Y. Existing links will not be replaced.', 'existing_links', 409)
        if replace_existing:
            sheet.verify_destination(row)
        # Strip the club prefix; TicketVault handles opponent names plus extra date words.
        expected = re.sub(r'^Arsenal\s+(?:v(?:s\.?)?|versus)\s+', '', account['fixture'], flags=re.I).strip()
        return {'flow': 'greg-login', 'sheet': GREG_SHEET, 'account': account,
                'fingerprint': identity(account), 'opponent': expected, 'date': account['fixture'],
                'replaceLinks': replace_existing, 'previousLinks': row_links(account),
                'numbers': [account['email'].casefold() + ':' + (account['member'] or 'single-member-login')]}

    def jobs(self, account):
        return [j for j in self.journal.for_order(GREG_SHEET, identity(account)) if j.get('flow') == 'greg-login']

    def public(self, job):
        account = job['account']
        return {'id': job['id'], 'state': job['state'], 'sourceRow': account['sourceRow'],
                'fixture': account['fixture'], 'sheetSaved': job.get('sheetSaved', False),
                'message': job.get('message', ''), 'result': job.get('result'),
                'digitalCredits': job.get('digitalCredits'), 'oneTimeCredits': job.get('oneTimeCredits'),
                'candidates': job.get('candidates', []) if job['state'] == 'choose_member' else [],
                'sourceUrl': 'https://docs.google.com/spreadsheets/d/' + GREG_SHEET + '/edit#gid=' + str(GREG_GID) + '&range=F' + str(account['sourceRow']) + ':Y' + str(account['sourceRow'])}

    def start(self, preview, token):
        with self.journal.lock:
            sheet = self.sheet_factory(token)
            sheet.editor()
            account, password = sheet.account(preview['account']['sourceRow'], credentials=True)
            if identity(account) != preview['fingerprint']:
                raise ArsenalError('This account row changed. Review it again.', 'source_changed', 409)
            if row_links(account) != preview.get('previousLinks', ['', '']):
                raise ArsenalError('The row’s links changed. Review it again before generation.', 'existing_links', 409)
            key = sha256(('greg-login:' + preview['fingerprint']).encode()).hexdigest()
            job, fresh = self.journal.claim({**preview, 'key': key, 'id': secrets.token_urlsafe(18),
                                             'state': 'prepared', 'createdAt': stamp(), 'sheetSaved': False})
            if not fresh and job['state'] != 'prepared':
                return self.public(job)
            if (account['iosLink'] or account['androidLink']) and not replacement_allowed(job, account):
                raise ArsenalError('One-time links already exist in X/Y; they were preserved.', 'existing_links', 409)
            job['state'] = 'login_submitting'
            self.journal.save(job)
            try:
                # This variable is request-local; never put it in job/preview/result.
                credential = account['email'] + ',' + password
                response = self.vault.call('POST', '/passes/generate', {'club': 'arsenal', 'credentials': [credential]})
                job['remoteLogin'] = self.job_token(response)
            except ArsenalError:
                job.update(state='uncertain', message='Login generation could not be confirmed. Check TicketVault; this paid request will not be resent automatically.')
                self.journal.save(job)
                raise
            finally:
                password = None
                credential = None
            job['state'] = 'importing'
            self.journal.save(job)
            return self.public(job)

    @staticmethod
    def job_token(payload):
        token = payload.get('job_token')
        if not isinstance(token, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,120}', token):
            raise ArsenalError('TicketVault did not return a valid job token.', 'invalid_result', 502)
        return token

    def candidates(self, job):
        data = self.vault.call('POST', '/passes/arsenal/details', {'identifiers': [job['account']['email']], 'pass_type': 'season'})
        results = data.get('results')
        if not isinstance(results, list) or len(results) != 1 or str(results[0].get('identifier', '')).strip().casefold() != job['account']['email'].casefold():
            raise ArsenalError('TicketVault did not return this login’s pass details.', 'invalid_result', 502)
        members = []
        for p in results[0].get('passes', []):
            number = str(p.get('member_number') or '').strip()
            if p.get('pass_type') in ('season', 'seasons') and re.fullmatch(r'\d{1,24}', number):
                members.append({'member': number, 'passId': p.get('id'),
                                'holder': str(p.get('holder_name') or ''),
                                'event': str(p.get('current_game') or p.get('event') or '')})
        if not members or len({m['member'] for m in members}) != len(members):
            raise ArsenalError('No unique active membership could be matched to this login. Review TicketVault.')
        return members

    def submit_one_time(self, job, selected):
        job.update(state='onetime_submitting', selected=selected)
        self.journal.save(job)
        try:
            response = self.vault.call('POST', '/passes/arsenal/generate-onetime',
                                       {'identifiers': [selected['member']], 'wait': False, 'expected_game': job['opponent']})
            # Reuse the tested one-time response/position parser on one selected member.
            child = {'numbers': [selected['member']]}
            self.parser.ingest_start(child, response)
            job['child'] = child
            job['state'] = 'generating' if child['state'] == 'running' else 'finished'
            job['result'] = child['results'][0]
            job['oneTimeCredits'] = child.get('creditsCharged')
        except ArsenalError:
            job.update(state='uncertain', message='One-time generation could not be confirmed. Check TicketVault; this paid request will not be resent automatically.')
            self.journal.save(job)
            raise
        self.journal.save(job)

    def sync(self, job_id, token, selected_member=None):
        with self.journal.lock:
            job = self.journal.get(job_id)
            if job.get('flow') != 'greg-login' or job.get('sheet') != GREG_SHEET:
                raise ArsenalError('Saved Greg request not found.', 'not_found', 404)
            sheet = self.sheet_factory(token)
            sheet.editor()
            account, _ = sheet.account(job['account']['sourceRow'])
            if identity(account) != job['fingerprint']:
                raise ArsenalError('The Greg row changed or moved. Saved results were retained.', 'source_changed', 409)
            if job['state'] in ('importing', 'matching', 'choose_member') and (account['iosLink'] or account['androidLink']) and not replacement_allowed(job, account):
                raise ArsenalError('One-time links appeared in X/Y after this request started. They were preserved; review TicketVault before continuing.', 'existing_links', 409)
            if job['state'] in ('login_submitting', 'onetime_submitting', 'uncertain'):
                job['message'] = job.get('message') or 'A generation response is unconfirmed. Check TicketVault; no automatic retry.'
                return self.public(job)
            if job['state'] == 'importing':
                remote = self.vault.call('GET', '/jobs/' + quote(job['remoteLogin'], safe='') + '/status')
                if remote.get('status') not in ('pending', 'queued', 'processing', 'running', 'completed', 'failed'):
                    raise ArsenalError('Unknown TicketVault login job state.', 'invalid_result', 502)
                if remote['status'] not in ('completed', 'failed'):
                    return self.public(job)
                job['digitalCredits'] = remote.get('credits_charged')
                accounts = remote.get('accounts', [])
                login_ok = any(a.get('success') is True and a.get('position', 1) == 1 for a in accounts)
                if remote['status'] == 'failed' or not (login_ok or (type(remote.get('successful')) is int and remote['successful'] > 0)):
                    job.update(state='failed', message='TicketVault could not complete this login. Check the password/account in Greg; no one-time generation was requested.')
                    self.journal.save(job)
                    return self.public(job)
                job['state'] = 'matching'
                self.journal.save(job)
            if job['state'] == 'matching':
                choices = self.candidates(job)
                number = job['account']['member']
                selected = [c for c in choices if c['member'] == number] if number else choices
                if number and len(selected) != 1:
                    job.update(state='failed', message='The worksheet supporter ID did not match this login. No one-time pass was requested.')
                    self.journal.save(job)
                    return self.public(job)
                if len(selected) != 1:
                    job.update(state='choose_member', candidates=choices, message='This login holds several memberships and the row has no supporter ID. Select the correct one; no membership was guessed.')
                    self.journal.save(job)
                    return self.public(job)
                self.submit_one_time(job, selected[0])
            elif job['state'] == 'choose_member' and selected_member is not None:
                selected = [c for c in job['candidates'] if c['member'] == selected_member]
                if len(selected) != 1:
                    raise ArsenalError('Choose one of the memberships returned for this login.')
                self.submit_one_time(job, selected[0])
            if job['state'] == 'generating':
                child = job['child']
                remote = self.vault.call('GET', '/jobs/' + quote(child['remoteJob'], safe='') + '/status')
                self.parser.ingest_poll(child, remote)
                job['result'] = child['results'][0]
                job['oneTimeCredits'] = child.get('creditsCharged')
                if child['state'] == 'finished':
                    job['state'] = 'finished'
                self.journal.save(job)
            if job['state'] == 'finished' and job.get('result', {}).get('links'):
                job['sheetSaved'] = sheet.write_links(job)
                self.journal.save(job)
            return self.public(job)
