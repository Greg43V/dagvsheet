import copy
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock

from app import App
from arsenal import ArsenalError, ArsenalLinks, Journal
from greg_arsenal import GREG_SHEET, GREG_GID, SCHEMA, GregArsenal, GregSheet, identity, from_cells
from website import create_website

PASSWORD = 'test-only-secret,with-comma'


def account(member='123456'):
    return dict(sourceRow=3, email='demo@example.com', member=member, name='Demo holder',
                block='1', row='2', seat='3', fixture='Arsenal vs Chelsea 9 August 2099', iosLink='', androidLink='')


class Sheet:
    def __init__(self):
        self.row = account()
        self.reads, self.writes = [], []
        self.denied = False

    def editor(self):
        if self.denied:
            raise ArsenalError('Denied')

    def accounts(self):
        return [copy.deepcopy(self.row)]

    def verify_destination(self, row):
        pass

    def account(self, row, *, credentials=False):
        self.reads.append(credentials)
        return copy.deepcopy(self.row), PASSWORD if credentials else None

    def write_links(self, job):
        self.writes.append(copy.deepcopy(job))
        self.row.update(iosLink=job['result']['links']['apple'], androidLink=job['result']['links']['google'])
        return True


class Vault:
    key = 'test-only'

    def __init__(self):
        self.calls = []
        self.fail = False
        self.login = {'status': 'completed', 'successful': 1, 'credits_charged': 1}
        self.members = [{'member_number': '123456', 'id': 1, 'pass_type': 'season', 'holder_name': 'Demo'}]
        self.result = {'status': 'completed', 'credits_charged': 1, 'passes': [
            {'position': 1, 'pass_id': 42, 'links': {'both': 'https://my-tix.net/pass/demo',
                                                 'apple': 'https://my-tix.net/ios/demo', 'google': 'https://my-tix.net/android/demo'}}]}

    def call(self, method, path, payload=None):
        self.calls.append((method, path, payload))
        if path == '/passes/generate':
            if self.fail:
                raise ArsenalError('Unconfirmed')
            return {'job_token': 'login-job'}
        if path == '/jobs/login-job/status':
            return copy.deepcopy(self.login)
        if path == '/passes/arsenal/details':
            return {'results': [{'identifier': 'demo@example.com', 'passes': copy.deepcopy(self.members)}]}
        if path == '/passes/arsenal/generate-onetime':
            return {'job_token': 'one-time-job', 'results': [{'identifier': payload['identifiers'][0], 'status': 'queued', 'position': 1}]}
        if path == '/jobs/one-time-job/status':
            return copy.deepcopy(self.result)
        raise AssertionError(path)

    def paid(self):
        return [c for c in self.calls if c[1] in ('/passes/generate', '/passes/arsenal/generate-onetime')]


class GregGenerationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'jobs.db'
        self.vault, self.sheet = Vault(), Sheet()
        self.legacy = ArsenalLinks('unused', Journal(self.path), self.vault)
        self.service = GregArsenal(self.legacy, lambda token: self.sheet)

    def tearDown(self):
        self.temp.cleanup()

    def start(self):
        return self.service.start(self.service.preview(3, 'editor'), 'editor')

    def test_two_stages_write_same_row_and_password_never_persisted(self):
        preview = self.service.preview(3, 'editor')
        self.assertEqual(self.sheet.reads, [False])
        self.assertEqual(self.vault.calls, [])
        self.assertNotIn(PASSWORD, json.dumps(preview))
        first = self.service.start(preview, 'editor')
        self.assertEqual(first['state'], 'importing')
        self.assertEqual(self.vault.calls[0][2], {'club': 'arsenal', 'credentials': ['demo@example.com,' + PASSWORD]})
        done = self.service.sync(first['id'], 'editor')
        self.assertTrue(done['sheetSaved'])
        self.assertEqual(done['state'], 'finished')
        self.assertEqual(self.vault.paid()[1][2], {'identifiers': ['123456'], 'wait': False, 'expected_game': 'Chelsea 9 August 2099'})
        self.assertEqual(self.sheet.writes[0]['account']['sourceRow'], 3)
        self.assertEqual(self.sheet.writes[0]['sheet'], GREG_SHEET)
        self.assertNotIn(PASSWORD, json.dumps(self.service.journal.get(first['id'])))
        self.assertNotIn(PASSWORD, json.dumps(done))
        self.assertNotIn(PASSWORD.encode(), self.path.read_bytes())
        self.service.sync(first['id'], 'editor')
        self.assertEqual(len(self.vault.paid()), 2)

    def test_restart_and_duplicate_click_do_not_repeat_paid_login(self):
        preview = self.service.preview(3, 'editor')
        first = self.service.start(preview, 'editor')
        reopened = GregArsenal(ArsenalLinks('unused', Journal(self.path), self.vault), lambda token: self.sheet)
        self.assertEqual(reopened.start(preview, 'editor')['id'], first['id'])
        self.assertEqual(len(self.vault.paid()), 1)

    def test_permission_and_changed_source_stop_before_spending(self):
        preview = self.service.preview(3, 'editor')
        self.sheet.denied = True
        with self.assertRaises(ArsenalError):
            self.service.start(preview, 'editor')
        self.assertEqual(self.sheet.reads, [False])
        self.sheet.denied = False
        self.sheet.row['seat'] = 'different'
        with self.assertRaises(ArsenalError):
            self.service.start(preview, 'editor')
        self.assertEqual(self.vault.calls, [])

    def test_timeout_is_durable_never_resent(self):
        preview = self.service.preview(3, 'editor')
        self.vault.fail = True
        with self.assertRaises(ArsenalError):
            self.service.start(preview, 'editor')
        again = self.service.start(preview, 'editor')
        self.assertEqual(again['state'], 'uncertain')
        self.service.sync(again['id'], 'editor')
        self.assertEqual(len(self.vault.calls), 1)

    def test_failed_login_never_uses_stale_passes(self):
        first = self.start()
        self.vault.login = {'status': 'completed', 'successful': 0, 'accounts': [{'position': 1, 'success': False}]}
        self.assertEqual(self.service.sync(first['id'], 'editor')['state'], 'failed')
        self.assertEqual(len(self.vault.paid()), 1)
        self.assertFalse(any(c[1] == '/passes/arsenal/details' for c in self.vault.calls))

    def test_shared_login_uses_sheet_member_or_requires_choice(self):
        self.vault.members.append(dict(self.vault.members[0], member_number='654321', id=2))
        self.sheet.row['member'] = ''
        first = self.start()
        choice = self.service.sync(first['id'], 'editor')
        self.assertEqual(choice['state'], 'choose_member')
        self.assertEqual(len(self.vault.paid()), 1)
        with self.assertRaises(ArsenalError):
            self.service.sync(first['id'], 'editor', '999')
        done = self.service.sync(first['id'], 'editor', '654321')
        self.assertTrue(done['sheetSaved'])
        self.assertEqual(self.vault.paid()[1][2]['identifiers'], ['654321'])

    def test_mismatched_supporter_or_new_links_stop_one_time_spending(self):
        self.sheet.row['member'] = '999999'
        first = self.start()
        self.assertEqual(self.service.sync(first['id'], 'editor')['state'], 'failed')
        self.assertEqual(len(self.vault.paid()), 1)

    def test_links_added_during_login_are_preserved_before_next_paid_step(self):
        first = self.start()
        self.sheet.row['iosLink'] = 'https://example.com/existing'
        with self.assertRaises(ArsenalError):
            self.service.sync(first['id'], 'editor')
        self.assertEqual(len(self.vault.paid()), 1)
        self.assertEqual(self.sheet.writes, [])

    def test_sheet_mode_keeps_old_links_until_success_and_rejects_intervening_edit(self):
        self.sheet.row.update(iosLink='https://example.com/old-ios', androidLink='https://example.com/old-android')
        with self.assertRaises(ArsenalError):
            self.service.preview(3, 'editor')
        preview = self.service.preview(3, 'editor', replace_existing=True)
        job = self.service.start(preview, 'editor')
        self.assertEqual(self.sheet.row['iosLink'], 'https://example.com/old-ios')
        self.assertEqual(self.sheet.writes, [])
        self.sheet.row['iosLink'] = 'https://example.com/manual-edit'
        with self.assertRaises(ArsenalError):
            self.service.sync(job['id'], 'editor')
        self.assertEqual(len(self.vault.paid()), 1)

    def test_sheet_mode_generates_replacements_after_successful_import(self):
        self.sheet.row.update(iosLink='https://example.com/old-ios', androidLink='https://example.com/old-android')
        job = self.service.start(self.service.preview(3, 'editor', replace_existing=True), 'editor')
        done = self.service.sync(job['id'], 'editor')
        self.assertTrue(done['sheetSaved'])
        self.assertEqual(self.sheet.row['iosLink'], 'https://my-tix.net/ios/demo')
        saved = self.service.journal.get(job['id'])
        self.assertEqual(saved['previousLinks'], ['https://example.com/old-ios', 'https://example.com/old-android'])
        self.assertNotIn(PASSWORD, json.dumps(saved))


class GregSheetTests(unittest.TestCase):
    def test_source_list_excludes_password_and_payment_values(self):
        sheet = GregSheet('editor')
        sheet.schema = Mock(return_value=20)
        sheet.values = Mock(return_value=[[['Arsenal vs Chelsea 9 August 2099'], ['Demo']], [[], ['demo@example.com']], [[], ['111', '222', 'Demo', '', '', '1', '2', '3']], []])
        rows = sheet.accounts()
        self.assertEqual(rows[0]['member'], '222')
        self.assertEqual(rows[0]['sourceRow'], 3)
        self.assertEqual(rows[0]['seat'], '3')
        self.assertEqual(sheet.values.call_args.args[0], ["'Arsenal 26/27'!A2:A20", "'Arsenal 26/27'!F2:F20", "'Arsenal 26/27'!H2:O20", "'Arsenal 26/27'!X2:Y20"])

    def test_password_is_read_only_on_explicit_credentials_call(self):
        sheet = GregSheet('editor'); sheet.schema = Mock(return_value=20)
        values = [[['Arsenal vs Chelsea']], [['demo@example.com']], [['111', '222', 'Demo']], []]
        sheet.values = Mock(return_value=values)
        safe, password = sheet.account(3)
        self.assertIsNone(password)
        self.assertEqual(len(sheet.values.call_args.args[0]), 4)
        sheet.values.return_value = values + [[[PASSWORD]]]
        safe, password = sheet.account(3, credentials=True)
        self.assertEqual(password, PASSWORD)
        self.assertEqual(sheet.values.call_args.args[0][-1], "'Arsenal 26/27'!G3")
        self.assertNotIn(PASSWORD, json.dumps(safe))

    def test_schema_and_editor_check_target_exact_existing_tab(self):
        sheet = GregSheet('editor')
        headers = [''] * 20
        for i, name in SCHEMA.items(): headers[i - 5] = name
        sheet.values = Mock(return_value=[[headers]])
        sheet.call = Mock(side_effect=[{'sheets': [{'properties': {'sheetId': GREG_GID, 'title': 'Arsenal 26/27', 'gridProperties': {'rowCount': 20, 'columnCount': 41}}}]}, {}])
        sheet.editor()
        req = sheet.call.call_args.args[2]['requests'][0]['findReplace']
        self.assertEqual(req['range']['sheetId'], GREG_GID)
        self.assertEqual(req['range']['startColumnIndex'], 5)
        self.assertEqual(req['find'], req['replacement'])

    def writer(self):
        sheet = GregSheet('editor'); sheet.editor = Mock(); sheet.account = Mock(return_value=(account(), None))
        sheet.call = Mock(return_value={'sheets': [{'data': [{}]}]})
        sheet.values = Mock(return_value=[[['https://my-tix.net/ios/demo', 'https://my-tix.net/android/demo']]])
        job = {'account': account(), 'fingerprint': identity(account()), 'result': {'links': {'apple': 'https://my-tix.net/ios/demo', 'google': 'https://my-tix.net/android/demo'}}}
        return sheet, job

    def test_only_x_y_raw_values_written_and_verified(self):
        sheet, job = self.writer()
        self.assertTrue(sheet.write_links(job))
        writes = [c.args for c in sheet.call.call_args_list if c.args[0] != 'GET']
        self.assertEqual(writes, [('PUT', '/values/%27Arsenal%2026%2F27%27%21X3%3AY3?valueInputOption=RAW', {'values': [['https://my-tix.net/ios/demo', 'https://my-tix.net/android/demo']]})])

    def test_existing_links_source_edits_and_native_cells_stop_writes(self):
        for change in ('link', 'source', 'formula', 'validation', 'chip'):
            with self.subTest(change=change):
                sheet, job = self.writer()
                if change == 'link': sheet.account.return_value[0]['iosLink'] = 'https://example.com/existing'
                elif change == 'source': sheet.account.return_value[0]['email'] = 'other@example.com'
                else:
                    cell = {'formula': {'userEnteredValue': {'formulaValue': '=1'}}, 'validation': {'dataValidation': {'strict': True}}, 'chip': {'chipRuns': [{}]}}[change]
                    sheet.call.return_value = {'sheets': [{'data': [{'rowData': [{'values': [cell]}]}]}]}
                with self.assertRaises(ArsenalError): sheet.write_links(job)
                self.assertFalse(any(c.args[0] == 'PUT' for c in sheet.call.call_args_list))

    def test_explicit_replacement_requires_both_links_and_unchanged_old_values(self):
        sheet, job = self.writer()
        old = ['https://example.com/old-ios', 'https://example.com/old-android']
        sheet.account.return_value[0].update(iosLink=old[0], androidLink=old[1])
        job.update(replaceLinks=True, previousLinks=old)
        self.assertTrue(sheet.write_links(job))
        sheet.call.reset_mock()
        sheet.account.return_value[0]['iosLink'] = 'https://example.com/new-edit'
        with self.assertRaises(ArsenalError): sheet.write_links(job)
        self.assertFalse(any(c.args[0] == 'PUT' for c in sheet.call.call_args_list))
        sheet.account.return_value[0]['iosLink'] = old[0]
        job['result']['links']['google'] = ''
        with self.assertRaises(ArsenalError): sheet.write_links(job)
        self.assertFalse(any(c.args[0] == 'PUT' for c in sheet.call.call_args_list))


class GregRouteTests(unittest.TestCase):
    def setUp(self):
        GregGenerationTests.setUp(self)
        self.connection = App('https://desk.example', {'client_id': 'test', 'client_secret': 'test'})
        self.client = create_website(self.connection, arsenal=self.legacy, greg=self.service).test_client()
        sid, self.browser = self.connection.session(None)
        self.browser.update(token='editor', token_expires=time.time() + 500, sheet_write=True)
        self.client.set_cookie('dagvsheet', sid)
        self.headers = {'Origin': 'https://desk.example'}

    def tearDown(self):
        self.temp.cleanup()

    def test_routes_require_origin_editor_confirmation_and_browser_preview(self):
        path = '/api/arsenal/greg/preview'
        self.assertEqual(self.client.post(path, json={'sourceRow': 3}).status_code, 403)
        self.browser['sheet_write'] = False
        self.assertEqual(self.client.post(path, json={'sourceRow': 3}, headers=self.headers).status_code, 403)
        self.browser['sheet_write'] = True
        p = self.client.post(path, json={'sourceRow': 3}, headers=self.headers)
        self.assertEqual(p.status_code, 200)
        self.assertEqual(self.sheet.reads, [False])
        self.assertNotIn(PASSWORD, p.text)
        self.assertNotIn(PASSWORD, json.dumps(self.browser))
        generate = '/api/arsenal/greg/generate'
        self.assertEqual(self.client.post(generate, json={'previewId': p.json['previewId']}, headers=self.headers).status_code, 400)
        body = {'previewId': p.json['previewId'], 'confirmed': True}
        first = self.client.post(generate, json=body, headers=self.headers)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(self.client.post(generate, json=body, headers=self.headers).json['id'], first.json['id'])
        self.browser['greg_previews'].clear()
        self.assertEqual(self.client.post(generate, json=body, headers=self.headers).status_code, 400)
        self.assertEqual(len(self.vault.paid()), 1)
        self.browser['token_expires'] = 0
        self.assertEqual(self.client.get('/api/arsenal/greg/accounts').status_code, 401)

    def test_greg_oauth_returns_to_selected_page(self):
        self.client.get('/connect?arsenal=1&view=greg')
        self.assertEqual(self.browser['after_login'], '/arsenal')
        self.connection.finish = Mock()
        self.assertEqual(self.client.get('/oauth/callback').headers['Location'], '/arsenal')

    def test_sheet_row_survives_google_connection_without_starting_generation(self):
        self.client.get('/connect?arsenal=1&view=greg&row=250')
        self.assertEqual(self.browser['after_login'], '/arsenal?row=250')
        self.connection.finish = Mock()
        self.assertEqual(self.client.get('/oauth/callback').headers['Location'], '/arsenal?row=250')
        for row in ('//elsewhere', '1', '-3', '1000001', '2%26confirmed=true'):
            self.client.get('/connect?arsenal=1&view=greg&row=' + row)
            self.assertEqual(self.browser['after_login'], '/arsenal')
        self.assertEqual(self.vault.calls, [])
        self.assertEqual(self.sheet.reads, [])

    def test_sheet_routes_need_google_bearer_even_with_browser_cookie(self):
        path = '/api/arsenal/sheet/prepare'
        self.assertEqual(self.client.post(path, json={'sourceRow': 3}).status_code, 401)
        headers = {'Authorization': 'Bearer script-google-token', 'Origin': 'https://elsewhere.example'}
        self.assertEqual(self.client.post(path, json={'sourceRow': 3}, headers=headers).status_code, 403)
        headers.pop('Origin')
        self.sheet.denied = True
        self.assertNotEqual(self.client.post(path, json={'sourceRow': 3}, headers=headers).status_code, 200)
        self.assertEqual(self.vault.calls, [])
        self.assertEqual(self.sheet.reads, [])

    def test_sheet_setup_check_is_readonly_and_sets_no_browser_cookie(self):
        response = self.client.post('/api/arsenal/sheet/check', json={}, headers={'Authorization': 'Bearer script-google-token'})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json['ready'])
        self.assertNotIn('Set-Cookie', response.headers)
        self.assertEqual(self.vault.calls, [])
        self.assertEqual(self.sheet.reads, [])

    def test_sheet_click_prepare_submit_lookup_and_poll_never_expose_password(self):
        headers = {'Authorization': 'Bearer script-google-token'}
        self.sheet.row.update(iosLink='https://example.com/old-ios', androidLink='https://example.com/old-android')
        p = self.client.post('/api/arsenal/sheet/prepare', json={'sourceRow': 3}, headers=headers)
        self.assertEqual(p.status_code, 200)
        self.assertEqual(self.vault.calls, [])
        self.assertEqual(self.sheet.reads, [False])
        body = {'sourceRow': 3, 'fingerprint': p.json['fingerprint']}
        self.assertEqual(self.client.post('/api/arsenal/sheet/start', json=body, headers=headers).status_code, 400)
        bad = dict(body, confirmed=True, fingerprint='wrong')
        self.assertEqual(self.client.post('/api/arsenal/sheet/start', json=bad, headers=headers).status_code, 409)
        first = self.client.post('/api/arsenal/sheet/start', json=dict(body, confirmed=True), headers=headers)
        self.assertEqual(first.status_code, 200)
        replay = self.client.post('/api/arsenal/sheet/start', json=dict(body, confirmed=True), headers=headers)
        self.assertEqual(replay.json['id'], first.json['id'])
        lookup = self.client.post('/api/arsenal/sheet/lookup', json=body, headers=headers)
        self.assertEqual(lookup.json['job']['id'], first.json['id'])
        self.assertEqual(len(self.vault.paid()), 1)
        done = self.client.post('/api/arsenal/sheet/jobs/' + first.json['id'] + '/sync', json={}, headers=headers)
        self.assertEqual(done.status_code, 200)
        self.assertTrue(done.json['sheetSaved'])
        for response in (p, first, replay, lookup, done):
            self.assertNotIn(PASSWORD, response.text)
            self.assertNotIn('Set-Cookie', response.headers)
        self.assertNotIn(PASSWORD, json.dumps(self.browser))

