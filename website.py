"""Railway website, with an explicit editor-only Arsenal generation workflow."""
import os
import secrets
import sqlite3
import time
from flask import Flask, g, jsonify, redirect, request, send_from_directory

from app import App, ConnectionError, ROOT, google_json
from orders import read_orders
from profit import configured_snapshots, read_profit
from arsenal import ArsenalError, configured_links, fingerprint
from greg_arsenal import GregArsenal, identity


def create_website(connection=None, snapshots=None, arsenal=None, greg=None):
    origin = os.getenv('APP_BASE_URL')
    if not origin and os.getenv('RAILWAY_PUBLIC_DOMAIN'):
        origin = 'https://' + os.environ['RAILWAY_PUBLIC_DOMAIN']
    origin_configured = connection is not None or bool(origin)
    # Allow Railway's first deployment and health check before a domain exists.
    # Never infer OAuth redirects from an untrusted incoming Host header.
    connection = connection or App(origin or 'http://127.0.0.1:8000')
    site = Flask(__name__, static_folder=None)
    site.config['MAX_CONTENT_LENGTH'] = 16384
    arsenal = arsenal or configured_links(connection.sheet_id)
    greg = greg or GregArsenal(arsenal)
    snapshots = snapshots or configured_snapshots(connection.sheet_id, site.logger)
    snapshots.start()

    @site.before_request
    def identify_browser():
        if request.path != '/healthz' and not request.path.startswith('/api/arsenal/sheet/'):
            g.sid, g.browser = connection.session(request.headers.get('Cookie'))

    @site.after_request
    def private_response(response):
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        if hasattr(g, 'sid'):
            response.set_cookie('dagvsheet', g.sid, max_age=28800, httponly=True,
                                secure=connection.base_url.startswith('https:'), samesite='Lax')
        return response

    @site.get('/healthz')
    def health():
        return jsonify(status='ok')

    @site.get('/')
    def home():
        return send_from_directory(ROOT / 'dashboard', 'index.html')

    @site.get('/arsenal')
    def greg_page():
        return send_from_directory(ROOT / 'dashboard', 'greg-arsenal.html')

    @site.get('/arsenal-sheet-setup.gs')
    def sheet_script():
        return send_from_directory(ROOT / 'google-apps-script', 'ArsenalLinks.gs', mimetype='text/plain')

    @site.get('/dashboard.css')
    @site.get('/dashboard.js')
    @site.get('/arsenal.js')
    @site.get('/greg-arsenal.js')
    def assets():
        return send_from_directory(ROOT / 'dashboard', request.path[1:])

    @site.get('/api/status')
    def status():
        return jsonify(connected=bool(g.browser.get('token')) and g.browser.get('token_expires', 0) > time.time(),
                       arsenalReady=arsenal.ready(), gregReady=greg.ready(), sheetWrite=bool(g.browser.get('sheet_write')),
                       error=g.browser.pop('error', None))

    @site.get('/connect')
    def connect():
        if not origin_configured:
            g.browser['error'] = 'Generate a Railway domain or set APP_BASE_URL before connecting Google.'
            return redirect('/', code=303)
        try:
            g.browser['after_login'] = '/arsenal' if request.args.get('view') == 'greg' else '/'
            row = request.args.get('row', '')
            if g.browser['after_login'] == '/arsenal' and row.isascii() and row.isdecimal() and len(row) <= 7 and 2 <= int(row) <= 1000000:
                g.browser['after_login'] += '?row=' + str(int(row))
            return redirect(connection.authorize(g.browser, write=request.args.get('arsenal') == '1'), code=303)
        except ConnectionError as error:
            g.browser['error'] = str(error)
            return redirect('/', code=303)

    @site.get('/oauth/callback')
    def callback():
        try:
            connection.finish(g.browser, request.args.to_dict(flat=False))
        except ConnectionError as error:
            g.browser['error'] = str(error)
        return redirect(g.browser.pop('after_login', '/'), code=303)

    @site.get('/api/orders')
    def orders():
        if not g.browser.get('token') or g.browser.get('token_expires', 0) <= time.time():
            g.browser.pop('token', None)
            return jsonify(error='Sign in with Google to view your orders.', code='sign_in_required'), 401
        token = g.browser['token']
        return jsonify(read_orders(lambda url: google_json(url, token=token), spreadsheet_id=connection.sheet_id))

    @site.get('/api/profit')
    def profit():
        if not g.browser.get('token') or g.browser.get('token_expires', 0) <= time.time():
            g.browser.pop('token', None)
            return jsonify(error='Sign in with Google to view Live Profit.', code='sign_in_required'), 401
        # Check this browser's access to the actual source before returning history.
        figure = read_profit(lambda url: google_json(url, token=g.browser['token']),
                             spreadsheet_id=connection.sheet_id)
        try:
            schedule = snapshots.summary()
        except (OSError, sqlite3.Error):
            schedule = {'state': 'storage_error', 'timezone': 'Africa/Johannesburg', 'history': []}
        return jsonify(figure=figure, snapshots=schedule)

    @site.post('/disconnect')
    def disconnect():
        if request.headers.get('Origin') != connection.base_url:
            return jsonify(error='Request origin denied.'), 403
        g.browser.clear()
        g.browser['expires'] = time.time() + 28800
        return jsonify(disconnected=True)

    def arsenal_access(*, write=False):
        if request.headers.get('Origin') != connection.base_url:
            raise ArsenalError('Request origin denied.', 'origin_denied', 403)
        if not g.browser.get('token') or g.browser.get('token_expires', 0) <= time.time():
            raise ArsenalError('Sign in with Google to continue.', 'sign_in_required', 401)
        if write and not g.browser.get('sheet_write'):
            raise ArsenalError('Connect Google with permission to save Arsenal links.', 'sheet_write_required', 403)
        if not arsenal.ready():
            raise ArsenalError('Arsenal links needs TICKETVAULT_API_KEY and persistent storage in Railway.', 'setup_required', 503)

    def current_order(row):
        if type(row) is not int or row < 2:
            raise ArsenalError('Choose a current source order.')
        # Re-read through this browser's Google grant on every action, including polls.
        payload = read_orders(lambda url: google_json(url, token=g.browser['token']), spreadsheet_id=connection.sheet_id)
        matches = [o for o in payload['orders'] if o['sourceRow'] == row]
        if len(matches) != 1:
            raise ArsenalError('The source order is no longer at that row. Refresh orders.', 'source_changed', 409)
        return matches[0]

    def json_body():
        value = request.get_json(silent=True)
        if not isinstance(value, dict):
            raise ArsenalError('Send a JSON request.')
        return value

    @site.post('/api/arsenal/preview')
    def arsenal_preview():
        arsenal_access(write=True)
        data = json_body()
        order = current_order(data.get('sourceRow'))
        arsenal.sheet_factory(g.browser['token']).verify_editor()
        preview = arsenal.preview(order, data.get('memberships'), data.get('matchDate'))
        preview['createdAt'] = time.time()
        preview_id = secrets.token_urlsafe(24)
        pending = g.browser.setdefault('arsenal_previews', {})
        for key in list(pending):
            if time.time() - pending[key]['createdAt'] > 600:
                del pending[key]
        if len(pending) >= 10:
            raise ArsenalError('Too many open previews. Close an old preview or wait ten minutes.')
        pending[preview_id] = preview
        saved = arsenal.journal.for_order(connection.sheet_id, fingerprint(order))
        return jsonify(previewId=preview_id, members=preview['members'], expectedGame=preview['opponent'],
                       matchDate=preview['date'], maximumCredits=len(preview['numbers']),
                       existingRequests=[arsenal.public(j) for j in saved])

    @site.post('/api/arsenal/generate')
    def arsenal_generate():
        arsenal_access(write=True)
        data = json_body()
        preview_id = data.get('previewId')
        if not isinstance(preview_id, str) or data.get('confirmed') is not True:
            raise ArsenalError('Review and confirm the fixture, seats, memberships and credit cost first.')
        preview = g.browser.get('arsenal_previews', {}).get(preview_id)
        if not preview or time.time() - preview['createdAt'] > 600:
            raise ArsenalError('The preview expired. Review this order again.')
        order = current_order(preview['order']['sourceRow'])
        result = arsenal.start(preview, order, g.browser['token'])
        return jsonify(result)

    @site.post('/api/arsenal/jobs/<job_id>/sync')
    def arsenal_sync(job_id):
        arsenal_access(write=True)
        job = arsenal.journal.get(job_id)
        if job['sheet'] != connection.sheet_id:
            raise ArsenalError('Saved request not found.', 'not_found', 404)
        order = current_order(job['order']['sourceRow'])
        return jsonify(arsenal.sync(job_id, order, g.browser['token']))

    @site.post('/api/arsenal/requests')
    def arsenal_requests():
        arsenal_access(write=True)
        order = current_order(json_body().get('sourceRow'))
        return jsonify(requests=[arsenal.public(j) for j in arsenal.journal.for_order(connection.sheet_id, fingerprint(order))])

    @site.errorhandler(ArsenalError)
    def arsenal_error(error):
        return jsonify(error=str(error), code=error.code), error.status

    def greg_access(*, write=False, configured=True):
        if write and request.headers.get('Origin') != connection.base_url:
            raise ArsenalError('Request origin denied.', 'origin_denied', 403)
        if not g.browser.get('token') or g.browser.get('token_expires', 0) <= time.time():
            raise ArsenalError('Sign in with Google to open Greg accounts.', 'sign_in_required', 401)
        if write and not g.browser.get('sheet_write'):
            raise ArsenalError('Connect Google with permission to save the generated links.', 'sheet_write_required', 403)
        if configured and not greg.ready():
            raise ArsenalError('Arsenal generation needs the TicketVault key and persistent storage configured in Railway.', 'setup_required', 503)

    @site.get('/api/arsenal/greg/accounts')
    def greg_accounts():
        greg_access(configured=False)
        return jsonify(accounts=greg.sheet_factory(g.browser['token']).accounts())

    @site.post('/api/arsenal/greg/preview')
    def greg_preview():
        greg_access(write=True)
        preview = greg.preview(json_body().get('sourceRow'), g.browser['token'])
        preview['createdAt'] = time.time()
        key = secrets.token_urlsafe(24)
        pending = g.browser.setdefault('greg_previews', {})
        for old in list(pending):
            if time.time() - pending[old]['createdAt'] > 600:
                del pending[old]
        if len(pending) >= 10:
            del pending[min(pending, key=lambda p: pending[p]['createdAt'])]
        pending[key] = preview
        return jsonify(previewId=key, account=preview['account'],
                       requests=[greg.public(j) for j in greg.jobs(preview['account'])])

    @site.post('/api/arsenal/greg/generate')
    def greg_generate():
        greg_access(write=True)
        data = json_body()
        key = data.get('previewId')
        if not isinstance(key, str) or data.get('confirmed') is not True:
            raise ArsenalError('Confirm the selected account, fixture and TicketVault credit costs first.')
        preview = g.browser.get('greg_previews', {}).get(key)
        if not preview or time.time() - preview['createdAt'] > 600:
            raise ArsenalError('The preview expired. Select the row again.')
        return jsonify(greg.start(preview, g.browser['token']))

    @site.post('/api/arsenal/greg/jobs/<job_id>/sync')
    def greg_sync(job_id):
        greg_access(write=True)
        data = json_body()
        selected = data.get('selectedMember')
        if selected is not None and (not isinstance(selected, str) or data.get('confirmed') is not True):
            raise ArsenalError('Confirm the selected family membership before generation.')
        return jsonify(greg.sync(job_id, g.browser['token'], selected))

    @site.post('/api/arsenal/greg/requests')
    def greg_requests():
        greg_access(write=True)
        sheet = greg.sheet_factory(g.browser['token'])
        sheet.editor()
        account, _ = sheet.account(json_body().get('sourceRow'))
        return jsonify(requests=[greg.public(j) for j in greg.jobs(account)])

    def sheet_token():
        # Apps Script sends its own Google OAuth token. Browser cookies never
        # authorize these routes, and a cross-origin browser cannot supply it.
        if request.headers.get('Origin') not in (None, connection.base_url):
            raise ArsenalError('Request origin denied.', 'origin_denied', 403)
        auth = request.headers.get('Authorization', '')
        token = auth[7:] if auth.startswith('Bearer ') else ''
        if not token or len(token) > 8192 or any(c.isspace() for c in token):
            raise ArsenalError('A Google Apps Script authorization is required.', 'sign_in_required', 401)
        if not greg.ready():
            raise ArsenalError('Set the existing TICKETVAULT_API_KEY and persistent journal in Railway before installing the sheet control.', 'setup_required', 503)
        return token

    @site.post('/api/arsenal/sheet/check')
    def sheet_check():
        token = sheet_token()
        greg.sheet_factory(token).editor()
        with greg.journal.db() as db:
            db.execute('SELECT 1').fetchone()
        return jsonify(ready=True)

    @site.post('/api/arsenal/sheet/prepare')
    def sheet_prepare():
        token = sheet_token()
        preview = greg.preview(json_body().get('sourceRow'), token, replace_existing=True)
        return jsonify(fingerprint=preview['fingerprint'])

    @site.post('/api/arsenal/sheet/start')
    def sheet_start():
        token = sheet_token()
        data = json_body()
        if data.get('confirmed') is not True:
            raise ArsenalError('Tick Generate in the spreadsheet to approve generation and replacement of this row’s old links.')
        preview = greg.preview(data.get('sourceRow'), token, replace_existing=True)
        if data.get('fingerprint') != preview['fingerprint']:
            raise ArsenalError('The account row changed after the click. Tick Generate again after reviewing it.', 'source_changed', 409)
        return jsonify(greg.start(preview, token))

    @site.post('/api/arsenal/sheet/lookup')
    def sheet_lookup():
        token = sheet_token()
        data = json_body()
        sheet = greg.sheet_factory(token)
        sheet.editor()
        account, _ = sheet.account(data.get('sourceRow'))
        if data.get('fingerprint') != identity(account):
            raise ArsenalError('This account row moved or changed. Review the saved request before generating again.', 'source_changed', 409)
        jobs = greg.jobs(account)
        return jsonify(job=greg.public(jobs[0]) if jobs else None)

    @site.post('/api/arsenal/sheet/jobs/<job_id>/sync')
    def sheet_sync(job_id):
        token = sheet_token()
        data = json_body()
        selected = data.get('selectedMember')
        if selected is not None and (not isinstance(selected, str) or data.get('confirmed') is not True):
            raise ArsenalError('Choose a returned membership in the spreadsheet before generation.')
        return jsonify(greg.sync(job_id, token, selected))

    @site.errorhandler(ConnectionError)
    def google_error(error):
        return jsonify(error=str(error)), 400

    @site.errorhandler(500)
    def unexpected_error(_):
        return jsonify(error='The website could not complete this request. Please try again.'), 500

    return site


# Gunicorn invokes the factory, so importing this module in tests needs no secrets.
