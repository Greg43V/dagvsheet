import copy
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
import requests

from app import App, SCOPE, WRITE_SCOPE
from arsenal import (ArsenalError, ArsenalLinks, HEADERS as LINK_HEADERS, Journal,
                     LinkSheet, TicketVault, fingerprint, membership_numbers, safe_link)
from website import create_website
from tests.test_dashboard import HEADERS, order


def source():
    return {'sourceRow': 2, 'orderNumber': 'ORDER-1', 'orderId': 'SOURCE-ID', 'home': 'afc',
            'away': 'cfc', 'quantity': 2, 'section': 'Upper', 'eventDate': '',
            'allocationText': 'Supplier', 'seatInfo': ''}


class FakeVault:
    key = 'test-only'

    def __init__(self):
        self.calls = []
        self.fail = False
        self.reverse = False
        self.remote = {'status': 'processing', 'passes': [], 'errors': []}

    def members(self, numbers):
        return [{'member': n, 'digitalPassId': 100 + i, 'holder': 'Test holder',
                 'event': 'Arsenal vs Chelsea', 'seat': 'Block 1 / Row 2 / Seat ' + str(i)}
                for i, n in enumerate(numbers)]

    def call(self, method, path, payload=None):
        self.calls.append((method, path, payload))
        if method == 'POST':
            if self.fail:
                raise ArsenalError('Uncertain network result', 'upstream_unavailable', 502)
            results = [{'identifier': n, 'status': 'queued', 'position': i + 1} for i, n in enumerate(payload['identifiers'])]
            if self.reverse:
                results.reverse()
            return {'job_token': 'job-test-1', 'results': results}
        return copy.deepcopy(self.remote)


class FakeWriter:
    def __init__(self):
        self.writes = []
        self.fail = False

    def write(self, job):
        if self.fail:
            raise ArsenalError('Sheet denied', 'sheet_denied', 502)
        self.writes.append(copy.deepcopy(job))

    def verify_editor(self):
        if self.fail:
            raise ArsenalError('Sheet denied', 'sheet_denied', 502)


class GenerationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'jobs.sqlite3'
        self.vault, self.writer = FakeVault(), FakeWriter()
        self.service = ArsenalLinks('sheet-test', Journal(self.path), self.vault, lambda token: self.writer)
        self.order = source()

    def tearDown(self):
        self.temp.cleanup()

    def preview(self):
        return self.service.preview(self.order, ['123456', '234567'], '2099-01-01')

    def test_background_generation_and_restart_replay_never_spend_twice(self):
        preview = self.preview()
        first = self.service.start(preview, self.order, 'google-editor')
        self.assertEqual(first['state'], 'running')
        call = self.vault.calls[0]
        self.assertEqual(call[2], {'identifiers': ['123456', '234567'], 'wait': False, 'expected_game': 'Chelsea'})
        self.assertEqual(self.writer.writes[0]['state'], 'prepared')
        reopened = ArsenalLinks('sheet-test', Journal(self.path), self.vault, lambda token: self.writer)
        replay = reopened.start(preview, self.order, 'google-editor')
        self.assertEqual(first['id'], replay['id'])
        self.assertEqual(len(self.vault.calls), 1)

    def test_partial_results_follow_positions_not_response_order_and_reuse_existing(self):
        job = self.service.start(self.preview(), self.order, 'editor')
        self.vault.remote = {'status': 'completed', 'credits_charged': 1,
                             'passes': [{'position': 2, 'pass_id': 902, 'seat': 'B2',
                                         'links': {'both': 'https://my-tix.net/pass/test-2'}}],
                             'errors': [{'position': 1, 'status': 'already_exists',
                                         'existing_pass': {'pass_id': 901, 'seat': 'B1',
                                                           'links': {'both': 'https://my-tix.net/pass/test-1'}}}]}
        result = self.service.sync(job['id'], self.order, 'editor')
        self.assertEqual([r['passId'] for r in result['results']], [901, 902])
        self.assertEqual([r['status'] for r in result['results']], ['already_exists', 'generated'])
        self.assertEqual(result['creditsCharged'], 1)
        self.assertTrue(result['sheetSaved'])

    def test_timeout_is_durable_and_not_automatically_retried(self):
        self.vault.fail = True
        with self.assertRaises(ArsenalError):
            self.service.start(self.preview(), self.order, 'editor')
        saved = self.service.journal.for_order('sheet-test', fingerprint(self.order))[0]
        self.assertEqual(saved['state'], 'uncertain')
        self.vault.fail = False
        self.service.start(self.preview(), self.order, 'editor')
        self.service.sync(saved['id'], self.order, 'editor')
        self.assertEqual(len(self.vault.calls), 1)

    def test_failed_google_permission_check_spends_nothing_and_can_resume_prepared(self):
        self.writer.fail = True
        with self.assertRaises(ArsenalError):
            self.service.start(self.preview(), self.order, 'read-only-user')
        self.assertEqual(self.vault.calls, [])
        self.writer.fail = False
        self.assertEqual(self.service.start(self.preview(), self.order, 'editor')['state'], 'running')
        self.assertEqual(len(self.vault.calls), 1)

    def test_changed_source_or_memberships_stop_before_spending(self):
        preview = self.preview()
        changed = dict(self.order, quantity=3)
        with self.assertRaises(ArsenalError):
            self.service.start(preview, changed, 'editor')
        self.vault.members = lambda numbers: []
        result = self.service.start(preview, self.order, 'editor')
        self.assertEqual(result['state'], 'review_required')
        self.assertEqual(self.vault.calls, [])

    def test_same_membership_fixture_cannot_be_assigned_to_another_order(self):
        self.service.start(self.preview(), self.order, 'editor')
        other = dict(self.order, sourceRow=3, orderNumber='OTHER')
        preview = self.service.preview(other, ['123456', '234567'], '2099-01-01')
        with self.assertRaises(ArsenalError):
            self.service.start(preview, other, 'editor')
        self.assertEqual(len(self.vault.calls), 1)

    def test_reordered_initial_results_and_duplicate_positions_are_rejected(self):
        self.vault.reverse = True
        with self.assertRaises(ArsenalError):
            self.service.start(self.preview(), self.order, 'editor')
        saved = self.service.journal.for_order('sheet-test', fingerprint(self.order))[0]
        self.assertEqual(saved['state'], 'uncertain')

    def test_cancelled_job_keeps_successful_ticket_and_flags_unprocessed_one(self):
        job = self.service.start(self.preview(), self.order, 'editor')
        self.vault.remote = {'status': 'failed', 'passes': [
            {'position': 1, 'pass_id': 1, 'links': {'both': 'https://my-tix.net/pass/one'}}], 'errors': []}
        result = self.service.sync(job['id'], self.order, 'editor')
        self.assertEqual(result['results'][0]['status'], 'generated')
        self.assertEqual(result['results'][1]['status'], 'not_made')
        self.assertEqual(result['state'], 'finished')

    def test_unchanged_running_job_does_not_rewrite_spreadsheet(self):
        job = self.service.start(self.preview(), self.order, 'editor')
        count = len(self.writer.writes)
        self.service.sync(job['id'], self.order, 'editor')
        self.assertEqual(len(self.writer.writes), count)

    def test_member_count_duplicates_wrong_club_and_dates(self):
        for values in (['1'], ['1', '1'], ['email@test.com', '2'], [True, '2']):
            with self.assertRaises(ArsenalError):
                membership_numbers(values, 2)
        with self.assertRaises(ArsenalError):
            self.service.preview(dict(self.order, home='thfc'), ['1', '2'], '2099-01-01')
        with self.assertRaises(ArsenalError):
            self.service.preview(self.order, ['1', '2'], '2020-01-01')


class SheetTransport:
    def __init__(self):
        self.rows = [LINK_HEADERS[:]]
        self.exists = True
        self.calls = []
        self.metadata_cells = []

    def request(self, method, url, json=None, **kwargs):
        from urllib.parse import unquote
        self.calls.append((method, unquote(url), json, kwargs))
        decoded = unquote(url)
        response = Mock(status_code=200)
        if 'includeGridData=true' in decoded:
            data = {'sheets': [{'data': [{'rowData': [{'values': self.metadata_cells}]}]}]}
        elif '?fields=' in decoded:
            data = {'sheets': [{'properties': {'title': 'Arsenal links'}}] if self.exists else []}
        elif method == 'GET':
            data = {'values': self.rows[:1] if 'A1:Q1' in decoded else self.rows[1:]}
        elif ':append?' in decoded:
            self.rows.extend(copy.deepcopy(json['values'])); data = {}
        elif '/values:batchUpdate' in decoded:
            import re
            for item in json['data']:
                row = int(re.search(r'!I(\d+)', item['range'])[1]) - 1
                self.rows[row][8:] = copy.deepcopy(item['values'][0])
            data = {}
        else:
            data = {}
        response.json.return_value = copy.deepcopy(data)
        return response


class SheetTests(unittest.TestCase):
    def job(self):
        return {'id': 'request-1', 'order': source(), 'date': '2099-01-01',
                'members': [{'member': '1', 'holder': '=TEST', 'seat': 'B1'}, {'member': '2', 'holder': 'Second', 'seat': 'B2'}],
                'results': [{'status': 'generated', 'passId': 101, 'links': {'both': 'https://my-tix.net/pass/1'}}, {'status': 'wrong_game'}]}

    @patch('arsenal.stamp', return_value='2099-01-01T00:00:00+00:00')
    def test_append_then_update_is_raw_scoped_and_recovers_uncertain_append(self, _):
        transport = SheetTransport()
        writer = LinkSheet('sheet-test', 'secret-token', transport)
        job = self.job()
        writer.write(job)
        writer.write(job)
        self.assertEqual(len(transport.rows), 3)
        self.assertEqual(sum(':append?' in c[1] for c in transport.calls), 1)
        for method, url, payload, kwargs in transport.calls:
            self.assertFalse(kwargs['allow_redirects'])
            self.assertEqual(kwargs['headers']['Authorization'], 'Bearer secret-token')
            if method != 'GET':
                self.assertTrue('Arsenal links' in url or url.endswith('/values:batchUpdate'))
                self.assertIn('RAW', url if ':append?' in url else payload['valueInputOption'])

    def test_changed_headers_or_order_identifiers_are_not_overwritten(self):
        transport = SheetTransport(); writer = LinkSheet('sheet-test', 'token', transport)
        writer.write(self.job())
        transport.rows[1][3] = 'OTHER-ORDER'
        with self.assertRaises(ArsenalError):
            writer.write(self.job())
        transport.rows[0][0] = 'Changed header'
        with self.assertRaises(ArsenalError):
            writer.write(self.job())

    def test_generated_links_cannot_be_scripts_or_credentials_urls(self):
        for url in ('javascript:alert(1)', 'http://my-tix.net/pass/a', 'https://user:pass@my-tix.net/a', 'https://my-tix.net:bad/a'):
            with self.assertRaises(ArsenalError):
                safe_link(url)

    def test_existing_links_formulas_validation_and_chips_are_preserved(self):
        for cell in ({'userEnteredValue': {'formulaValue': '=A1'}},
                     {'dataValidation': {'condition': {'type': 'BOOLEAN'}}},
                     {'chipRuns': [{'startIndex': 0}]}):
            transport = SheetTransport(); writer = LinkSheet('sheet-test', 'token', transport)
            writer.write(self.job()); transport.metadata_cells = [cell]
            count = len([c for c in transport.calls if c[0] != 'GET'])
            with self.assertRaises(ArsenalError):
                writer.write(self.job())
            self.assertEqual(len([c for c in transport.calls if c[0] != 'GET']), count)
        transport = SheetTransport(); writer = LinkSheet('sheet-test', 'token', transport)
        writer.write(self.job()); transport.rows[1][12] = 'https://my-tix.net/pass/manually-edited'
        with self.assertRaises(ArsenalError):
            writer.write(self.job())
        self.assertEqual(transport.rows[1][12], 'https://my-tix.net/pass/manually-edited')

    def test_new_tab_initialises_only_its_own_header_and_dimensions(self):
        writer = LinkSheet('sheet-test', 'token')
        writer.call = Mock(side_effect=[{'sheets': []}, {'replies': [{'addSheet': {'properties': {'sheetId': 555}}}]}, {}, {}, {}, {}])
        writer.ensure()
        calls = writer.call.call_args_list
        self.assertEqual(calls[1].args[2]['requests'][0]['addSheet']['properties']['title'], 'Arsenal links')
        self.assertEqual(calls[-1].args[2], {'values': [LINK_HEADERS]})
        for req in calls[2].args[2]['requests']:
            self.assertEqual(next(iter(req.values()))['range']['sheetId'], 555)

    def test_editor_proof_is_scoped_to_known_nonmatching_header(self):
        writer = LinkSheet('sheet-test', 'token'); writer.ensure = Mock()
        writer.call = Mock(side_effect=[{'sheets': [{'properties': {'title': 'Arsenal links', 'sheetId': 555}}]}, {}])
        writer.verify_editor()
        req = writer.call.call_args.args[2]['requests'][0]['findReplace']
        self.assertEqual(req['range'], {'sheetId': 555, 'startRowIndex': 0, 'endRowIndex': 1, 'startColumnIndex': 0, 'endColumnIndex': 1})
        self.assertEqual(req['find'], req['replacement'])
        self.assertFalse(req['includeFormulas'])


class ClientTests(unittest.TestCase):
    def test_google_errors_distinguish_api_scope_account_and_permissions_without_private_bodies(self):
        cases = [
            (403, {'details': [{'reason': 'SERVICE_DISABLED'}]}, 'sheet_api_disabled', 'Services'),
            (403, {'errors': [{'reason': 'accessNotConfigured'}]}, 'sheet_api_disabled', 'Services'),
            (403, {'details': [{'reason': 'ACCESS_TOKEN_SCOPE_INSUFFICIENT'}]}, 'sheet_scope_required', 'spreadsheets'),
            (403, {'errors': [{'reason': 'insufficientPermissions'}]}, 'sheet_scope_required', 'spreadsheets'),
            (401, {}, 'sheet_auth_required', 'Reauthorize'),
            (404, {}, 'sheet_not_found', 'sharing'),
            (403, {}, 'sheet_denied', 'protected range'),
            (400, {}, 'sheet_denied', 'HTTP 400'),
        ]
        for status, error, code, hint in cases:
            with self.subTest(status=status, code=code):
                transport = Mock()
                transport.request.return_value = Mock(status_code=status)
                transport.request.return_value.json.return_value = {'error': dict(error, message='private-password-or-cell-value')}
                with self.assertRaises(ArsenalError) as caught:
                    LinkSheet('sheet-test', 'private-google-token', transport).call('GET', '?fields=sheets(properties)')
                self.assertEqual(caught.exception.code, code)
                self.assertIn(hint, str(caught.exception))
                self.assertNotIn('private-', str(caught.exception))

    def test_google_html_failure_keeps_a_safe_status_message(self):
        transport = Mock()
        transport.request.return_value = Mock(status_code=503)
        transport.request.return_value.json.side_effect = ValueError('private-body')
        with self.assertRaises(ArsenalError) as caught:
            LinkSheet('sheet-test', 'token', transport).call('GET', '')
        self.assertIn('HTTP 503', str(caught.exception))
        self.assertNotIn('private-body', str(caught.exception))

    def test_disabled_api_reports_only_validated_consumer_project(self):
        cases = [
            ({'details': [{'reason': 'SERVICE_DISABLED', 'metadata': {'service': 'sheets.googleapis.com', 'consumer': 'projects/123456789012', 'private_key': 'private-secret'}}], 'message': 'private-body'}, '123456789012'),
            ({'errors': [{'reason': 'accessNotConfigured'}], 'message': 'Google Sheets API has not been used in project 123456789012 before. private-body'}, '123456789012'),
            ({'details': [{'reason': 'SERVICE_DISABLED', 'metadata': {'consumer': 'projects/private-secret', 'activationUrl': 'https://untrusted.example/private-secret'}}], 'message': 'private-body'}, None),
        ]
        for error, project in cases:
            with self.subTest(project=project):
                transport = Mock()
                transport.request.return_value = Mock(status_code=403)
                transport.request.return_value.json.return_value = {'error': error}
                with self.assertRaises(ArsenalError) as caught:
                    LinkSheet('sheet-test', 'token', transport).call('GET', '')
                text = str(caught.exception)
                self.assertEqual(caught.exception.code, 'sheet_api_disabled')
                self.assertNotIn('private-', text)
                self.assertNotIn('untrusted.example', text)
                if project:
                    self.assertIn('https://console.cloud.google.com/apis/library/sheets.googleapis.com?project=' + project, text)
                else:
                    self.assertNotIn('?project=', text)

    def test_client_never_follows_redirects_or_echoes_upstream_secrets(self):
        transport = Mock(); transport.request.return_value = Mock(status_code=302, text='secret-key-and-body')
        with self.assertRaises(ArsenalError) as caught:
            TicketVault('private-key', transport).call('GET', '/passes')
        self.assertNotIn('secret', str(caught.exception))
        self.assertFalse(transport.request.call_args.kwargs['allow_redirects'])
        self.assertTrue(transport.request.call_args.args[1].startswith('https://my-tix.net/api/v1/'))


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.connection = App('https://desk.example', {'client_id': 'test', 'client_secret': 'test'})
        self.service = ArsenalLinks(self.connection.sheet_id, Journal(Path(self.temp.name) / 'jobs.db'), FakeVault(), lambda token: FakeWriter())
        self.client = create_website(self.connection, arsenal=self.service).test_client()
        sid, self.browser = self.connection.session(None)
        self.browser.update(token='google-token', token_expires=time.time() + 500, sheet_write=True)
        self.client.set_cookie('dagvsheet', sid)
        self.headers = {'Origin': 'https://desk.example'}

    def tearDown(self):
        self.temp.cleanup()

    @patch('website.read_orders')
    def test_manual_preview_confirm_and_replay(self, read):
        read.return_value = {'orders': [source()]}
        data = self.client.post('/api/arsenal/preview', json={'sourceRow': 2, 'memberships': ['1', '2'], 'matchDate': '2099-01-01'}, headers=self.headers)
        self.assertEqual(data.status_code, 200)
        self.assertEqual(self.service.vault.calls, [])
        body = {'previewId': data.json['previewId'], 'confirmed': True}
        first = self.client.post('/api/arsenal/generate', json=body, headers=self.headers)
        self.assertEqual(first.status_code, 200)
        second = self.client.post('/api/arsenal/generate', json=body, headers=self.headers)
        self.assertEqual(first.json['id'], second.json['id'])
        self.assertEqual(len(self.service.vault.calls), 1)

    @patch('website.read_orders')
    def test_no_calls_for_csrf_readonly_expired_source_change_and_unconfirmed(self, read):
        read.return_value = {'orders': [source()]}
        body = {'sourceRow': 2, 'memberships': ['1', '2'], 'matchDate': '2099-01-01'}
        self.assertEqual(self.client.post('/api/arsenal/preview', json=body).status_code, 403)
        self.browser['sheet_write'] = False
        self.assertEqual(self.client.post('/api/arsenal/preview', json=body, headers=self.headers).status_code, 403)
        self.browser['sheet_write'] = True
        preview = self.client.post('/api/arsenal/preview', json=body, headers=self.headers).json
        self.assertEqual(self.client.post('/api/arsenal/generate', json={'previewId': preview['previewId']}, headers=self.headers).status_code, 400)
        read.return_value = {'orders': [dict(source(), away='mcfc')]}
        response = self.client.post('/api/arsenal/generate', json={'previewId': preview['previewId'], 'confirmed': True}, headers=self.headers)
        self.assertEqual(response.status_code, 409)
        self.browser['token_expires'] = 0
        self.assertEqual(self.client.post('/api/arsenal/requests', json={'sourceRow': 2}, headers=self.headers).status_code, 401)
        self.assertEqual(self.service.vault.calls, [])

    def test_normal_connection_stays_readonly_and_arsenal_connection_requests_write(self):
        self.assertIn('spreadsheets.readonly', self.client.get('/connect').headers['Location'])
        write_url = self.client.get('/connect?arsenal=1').headers['Location']
        self.assertIn('spreadsheets', write_url)
        self.assertNotIn('spreadsheets.readonly', write_url)

    @patch('app.google_json')
    def test_oauth_records_editor_scope_and_rejects_readonly_substitution(self, exchange):
        from urllib.parse import parse_qs, urlsplit
        self.connection.authorize(self.browser, write=True)
        state = self.browser['oauth']['state']
        exchange.return_value = {'access_token': 'test-write-token', 'scope': WRITE_SCOPE, 'expires_in': 3600}
        self.connection.finish(self.browser, {'state': [state], 'code': ['code']})
        self.assertTrue(self.browser['sheet_write'])
        self.connection.authorize(self.browser, write=True)
        state = self.browser['oauth']['state']
        exchange.return_value = {'access_token': 'test-read-token', 'scope': SCOPE, 'expires_in': 3600}
        from app import ConnectionError
        with self.assertRaises(ConnectionError):
            self.connection.finish(self.browser, {'state': [state], 'code': ['code']})

    @patch('website.read_orders')
    def test_noneditor_cannot_read_ticketvault_memberships(self, read):
        read.return_value = {'orders': [source()]}
        writer = FakeWriter(); writer.fail = True
        self.service.sheet_factory = lambda token: writer
        self.service.vault.members = Mock()
        response = self.client.post('/api/arsenal/preview', json={'sourceRow': 2, 'memberships': ['1', '2'], 'matchDate': '2099-01-01'}, headers=self.headers)
        self.assertEqual(response.status_code, 502)
        self.service.vault.members.assert_not_called()


if __name__ == '__main__':
    unittest.main()
