/* Bound to Greg worksheet. No passwords, API keys or OAuth tokens are stored here.
 * One-time setup: run setupArsenalLinks and approve Google's authorization.
 * Tick Generate to approve this row's TicketVault credit costs and replacement
 * of its previous one-time links after both new platform links are ready.
 */
const ARSENAL_SHEET = Object.freeze({
  id: '1OXV7UCfwwcUi7pCNzxA5juUUyTGNOinbdMeHYbQAdro',
  gid: 649772671, tab: 'Arsenal 26/27', generate: 32, status: 33,
  base: 'https://dagvsheet-production.up.railway.app',
  prefix: 'arsenal.row.', editTrigger: 'arsenal.editTrigger', pollTrigger: 'arsenal.pollTrigger'
});

function arsenalSource_(installing) {
  const book = SpreadsheetApp.openById(ARSENAL_SHEET.id);
  const sheet = book.getSheetById(ARSENAL_SHEET.gid);
  if (!sheet || sheet.getName() !== ARSENAL_SHEET.tab) throw new Error('The Arsenal worksheet changed. Stop and check its layout.');
  if (!installing) {
    const headers = sheet.getRange(1, ARSENAL_SHEET.generate, 1, 2).getValues()[0];
    if (headers[0] !== 'Generate' || headers[1] !== 'Link status') throw new Error('The Generate/status columns moved. Stop and repair setup before continuing.');
  }
  return {book: book, sheet: sheet};
}

function arsenalCall_(path, body) {
  const response = UrlFetchApp.fetch(ARSENAL_SHEET.base + '/api/arsenal/sheet/' + path, {
    method: 'post', contentType: 'application/json',
    headers: {Authorization: 'Bearer ' + ScriptApp.getOAuthToken()},
    payload: JSON.stringify(body || {}), muteHttpExceptions: true, followRedirects: false
  });
  let result;
  try { result = JSON.parse(response.getContentText()); }
  catch (_) { throw new Error('The generator response was unconfirmed. Recheck this row; do not submit a second request.'); }
  if (response.getResponseCode() !== 200) {
    const error = new Error(result.error || 'The generator could not complete the request.');
    error.code = result.code;
    throw error;
  }
  return result;
}

function setupArsenalLinks() {
  const startedAt = Date.now();
  console.log('Arsenal setup: checking the spreadsheet and Railway connection.');
  const active = SpreadsheetApp.getActiveSpreadsheet();
  if (!active || active.getId() !== ARSENAL_SHEET.id) throw new Error('Install this script through Extensions → Apps Script in Greg worksheet.');
  const source = arsenalSource_(true), sheet = source.sheet, end = sheet.getMaxRows();
  arsenalCall_('check'); // Proves editor access and configured Railway key/storage. No generation.
  console.log('Arsenal setup: checking the existing Generate/status cells.');
  const range = sheet.getRange(1, ARSENAL_SHEET.generate, end, 2);
  const values = range.getValues(), formulas = range.getFormulas();
  const validation = range.getDataValidations();
  const ownStatus = values[0][1] === 'Link status' && values[0][0] === 'Generate' && PropertiesService.getDocumentProperties().getProperty(ARSENAL_SHEET.editTrigger);
  if (!['', 'Generate links', 'Generate'].includes(String(values[0][0]))) throw new Error('Column AF already belongs to another field; it was preserved.');
  for (let i = 0; i < end; i++) {
    if (!ownStatus && (values[i][1] !== '' || formulas[i][1] || validation[i][1])) throw new Error('Column AG contains existing data or validation; it was preserved.');
    if (i === 0) continue;
    if (validation[i][0] && validation[i][0].getCriteriaType() !== SpreadsheetApp.DataValidationCriteria.CHECKBOX) throw new Error('Column AF has unrelated validation; it was preserved.');
    const previous = formulas[i][0];
    const ourLink = previous.indexOf('=IFERROR(IF(REGEXMATCH(TO_TEXT($F') === 0 && previous.indexOf(ARSENAL_SHEET.base + '/arsenal?row=') !== -1;
    if (previous ? !ourLink : !['', false, true].includes(values[i][0])) throw new Error('Column AF contains an unrelated value or formula; it was preserved.');
  }
  const emails = sheet.getRange(2, 6, end - 1, 1).getDisplayValues();
  const controls = emails.map(function(row) {
    const valid = /^[^\s,@]+@[^\s,@]+\.[^\s,@]+$/.test(row[0].trim());
    return {values: [valid ? {userEnteredValue: {boolValue: false}, dataValidation: {condition: {type: 'BOOLEAN'}, strict: true, showCustomUi: true}} : {}]};
  });
  const grid = function(start, stop, left, right) { return {sheetId: ARSENAL_SHEET.gid, startRowIndex: start, endRowIndex: stop, startColumnIndex: left, endColumnIndex: right}; };
  const requests = [
    {updateCells: {range: grid(0, 1, 31, 33), rows: [{values: [
      {userEnteredValue: {stringValue: 'Generate'}, note: 'Tick to generate using this row’s saved login. Cost: 1 credit per newly generated digital membership on the login, plus 1 per new one-time pass. Existing paid passes are free. Old one-time links are retained until both replacement links are ready.'},
      {userEnteredValue: {stringValue: 'Link status'}, note: 'Progress appears here. If a family login needs a member selection, choose a member from this cell’s dropdown. No website is needed.'}
    ]}], fields: 'userEnteredValue,note'}},
    {updateCells: {range: grid(1, end, 31, 32), rows: controls, fields: 'userEnteredValue,dataValidation'}},
    {repeatCell: {range: grid(0, 1, 31, 33), cell: {userEnteredFormat: {backgroundColorStyle: {rgbColor: {red: .94, green: .94, blue: .94}}, horizontalAlignment: 'CENTER', textFormat: {fontFamily: 'Arial', fontSize: 12, bold: true}}}, fields: 'userEnteredFormat(backgroundColorStyle,horizontalAlignment,textFormat)'}},
    {repeatCell: {range: grid(1, end, 31, 32), cell: {userEnteredFormat: {horizontalAlignment: 'CENTER', verticalAlignment: 'MIDDLE', textFormat: {fontFamily: 'Arial', fontSize: 12}}}, fields: 'userEnteredFormat(horizontalAlignment,verticalAlignment,textFormat)'}},
    {repeatCell: {range: grid(1, end, 32, 33), cell: {userEnteredFormat: {wrapStrategy: 'WRAP', textFormat: {fontFamily: 'Arial', fontSize: 11}}}, fields: 'userEnteredFormat(wrapStrategy,textFormat)'}},
    {updateDimensionProperties: {range: {sheetId: ARSENAL_SHEET.gid, dimension: 'COLUMNS', startIndex: 31, endIndex: 32}, properties: {pixelSize: 110, hiddenByUser: false}, fields: 'pixelSize,hiddenByUser'}},
    {updateDimensionProperties: {range: {sheetId: ARSENAL_SHEET.gid, dimension: 'COLUMNS', startIndex: 32, endIndex: 33}, properties: {pixelSize: 300, hiddenByUser: false}, fields: 'pixelSize,hiddenByUser'}}
  ];
  console.log('Arsenal setup: installing checkbox controls.');
  const response = UrlFetchApp.fetch('https://sheets.googleapis.com/v4/spreadsheets/' + ARSENAL_SHEET.id + ':batchUpdate', {
    method: 'post', contentType: 'application/json', headers: {Authorization: 'Bearer ' + ScriptApp.getOAuthToken()},
    payload: JSON.stringify({requests: requests}), muteHttpExceptions: true, followRedirects: false
  });
  if (response.getResponseCode() !== 200) throw new Error('Google could not install the Generate controls. Check edit permission; no account or ticket columns were changed.');
  console.log('Arsenal setup: installing the edit and progress triggers.');
  const handlers = ['arsenalSheetEdited', 'pollArsenalLinks', 'arsenalSheetOpened'];
  ScriptApp.getProjectTriggers().forEach(function(t) { if (handlers.includes(t.getHandlerFunction())) ScriptApp.deleteTrigger(t); });
  const edit = ScriptApp.newTrigger('arsenalSheetEdited').forSpreadsheet(source.book).onEdit().create();
  const poll = ScriptApp.newTrigger('pollArsenalLinks').timeBased().everyMinutes(1).create();
  ScriptApp.newTrigger('arsenalSheetOpened').forSpreadsheet(source.book).onOpen().create();
  const props = PropertiesService.getDocumentProperties();
  props.setProperty(ARSENAL_SHEET.editTrigger, String(edit.getUniqueId()));
  props.setProperty(ARSENAL_SHEET.pollTrigger, String(poll.getUniqueId()));
  arsenalSheetOpened();
  // A modal alert suspends the server execution while the editor is in another
  // tab. A toast reports completion without waiting for a user response.
  source.book.toast('Installed. Tick Generate beside an account.', 'Arsenal links', 8);
  console.log('Arsenal setup complete (' + Math.round((Date.now() - startedAt) / 1000) + ' seconds).');
}

function arsenalSheetOpened() {
  SpreadsheetApp.getUi().createMenu('Arsenal links').addItem('Recheck selected row', 'recheckArsenalRow').addItem('Install or repair Generate controls', 'setupArsenalLinks').addToUi();
}

function arsenalRowKey_(row) { return ARSENAL_SHEET.prefix + row; }
function arsenalSave_(item) { PropertiesService.getDocumentProperties().setProperty(arsenalRowKey_(item.row), JSON.stringify(item)); }
function arsenalStatus_(row, text) {
  arsenalSource_().sheet.getRange(row, ARSENAL_SHEET.status).clearDataValidations().setValue(text);
}

function arsenalSheetEdited(e) {
  const props = PropertiesService.getDocumentProperties();
  if (!e || String(e.triggerUid) !== props.getProperty(ARSENAL_SHEET.editTrigger) || !e.source || e.source.getId() !== ARSENAL_SHEET.id) return;
  const cell = e.range;
  if (cell.getSheet().getSheetId() !== ARSENAL_SHEET.gid || cell.getNumRows() !== 1 || cell.getNumColumns() !== 1 || cell.getRow() < 2) return;
  if (cell.getColumn() !== ARSENAL_SHEET.generate && cell.getColumn() !== ARSENAL_SHEET.status) return;
  const lock = LockService.getDocumentLock();
  if (!lock.tryLock(10000)) return; // Never generate from an unrecorded edit.
  try {
    const row = cell.getRow(), raw = props.getProperty(arsenalRowKey_(row));
    arsenalSource_();
    let item = raw ? JSON.parse(raw) : null;
    if (cell.getColumn() === ARSENAL_SHEET.generate) {
      if (e.value !== 'TRUE' || !cell.getDataValidation() || cell.getDataValidation().getCriteriaType() !== SpreadsheetApp.DataValidationCriteria.CHECKBOX) return;
      if (!item) item = {row: row, phase: 'queued', createdAt: Date.now(), paused: false};
      else if (item.phase === 'choose_member') { cell.setValue(false); return; } // Use the status dropdown.
      else item.paused = false; // Reconcile a saved attempt, never start it again.
      arsenalSave_(item);
      cell.setValue(false);
      arsenalStatus_(row, item.jobId ? 'Rechecking saved request…' : 'Queued — preparing this account…');
    } else {
      if (!item || item.phase !== 'choose_member') return;
      const choice = (item.choices || []).find(function(c) { return c.label === e.value; });
      if (!choice) return;
      item.selectedMember = choice.member;
      item.phase = 'running'; item.paused = false;
      arsenalSave_(item);
      arsenalStatus_(row, 'Generating the selected member’s links…');
    }
  } finally { lock.releaseLock(); }
  pollArsenalLinks();
}

function recheckArsenalRow() {
  const active = SpreadsheetApp.getActiveSpreadsheet(), cell = active && active.getActiveRange();
  if (!cell || active.getId() !== ARSENAL_SHEET.id || cell.getSheet().getSheetId() !== ARSENAL_SHEET.gid || cell.getRow() < 2) throw new Error('Select an Arsenal account row first.');
  const props = PropertiesService.getDocumentProperties(), raw = props.getProperty(arsenalRowKey_(cell.getRow()));
  if (!raw) { active.toast('Tick Generate on this row to start.'); return; }
  const item = JSON.parse(raw);
  if (item.phase === 'choose_member') { active.toast('Choose the correct member from the Link status dropdown.'); return; }
  item.paused = false; arsenalSave_(item);
  pollArsenalLinks();
}

function pollArsenalLinks(e) {
  const props = PropertiesService.getDocumentProperties();
  if (e && String(e.triggerUid) !== props.getProperty(ARSENAL_SHEET.pollTrigger)) return;
  const lock = LockService.getScriptLock();
  if (!lock.tryLock(100)) return;
  try {
    const all = props.getProperties();
    const items = Object.keys(all).filter(function(k) { return k.indexOf(ARSENAL_SHEET.prefix) === 0; }).map(function(k) { return JSON.parse(all[k]); }).filter(function(item) { return !item.paused && item.phase !== 'choose_member'; }).sort(function(a,b) { return (a.lastCheck || 0) - (b.lastCheck || 0); });
    // At most one account per invocation keeps execution below Google's limits.
    if (!items.length) return;
    arsenalSource_();
    const item = items[0]; item.lastCheck = Date.now(); arsenalSave_(item);
    try { arsenalProcess_(item); }
    catch (error) {
      item.paused = true; arsenalSave_(item);
      arsenalStatus_(item.row, 'Needs recheck: ' + (error.message || 'The response was unconfirmed.') + ' Use Arsenal links → Recheck selected row.');
    }
  } finally { lock.releaseLock(); }
}

function arsenalProcess_(item) {
  if (item.phase === 'queued') {
    const preview = arsenalCall_('prepare', {sourceRow: item.row});
    if (!/^[a-f0-9]{64}$/.test(preview.fingerprint || '')) throw new Error('The row preview was not valid.');
    item.fingerprint = preview.fingerprint; item.phase = 'prepared'; arsenalSave_(item);
  }
  if (item.phase === 'prepared') {
    item.phase = 'submitting'; arsenalSave_(item); // Durable before a paid request.
    const job = arsenalCall_('start', {sourceRow: item.row, fingerprint: item.fingerprint, confirmed: true});
    if (!job.id) throw new Error('The generation response was unconfirmed.');
    item.jobId = job.id; item.phase = 'running'; arsenalSave_(item);
  }
  if (item.phase === 'submitting' && !item.jobId) {
    const found = arsenalCall_('lookup', {sourceRow: item.row, fingerprint: item.fingerprint});
    if (!found.job || !found.job.id) throw new Error('No submitted request could be confirmed. Check TicketVault before any new generation.');
    item.jobId = found.job.id; item.phase = 'running'; arsenalSave_(item);
  }
  if (!item.jobId) return;
  const body = item.selectedMember ? {selectedMember: item.selectedMember, confirmed: true} : {};
  const job = arsenalCall_('jobs/' + encodeURIComponent(item.jobId) + '/sync', body);
  delete item.selectedMember;
  if (job.state === 'finished' && job.sheetSaved) {
    arsenalStatus_(item.row, 'Links ready — saved in the iOS and Android columns.');
    PropertiesService.getDocumentProperties().deleteProperty(arsenalRowKey_(item.row));
  } else if (job.state === 'choose_member') {
    if (!Array.isArray(job.candidates) || !job.candidates.length || job.candidates.length > 40) throw new Error('This family login needs its supporter ID checked before generating.');
    item.phase = 'choose_member'; item.paused = true;
    item.choices = job.candidates.map(function(c) { return {member: c.member, label: c.member + ' — ' + String(c.holder || '').slice(0,80)}; });
    arsenalSave_(item);
    const choices = ['Choose membership…'].concat(item.choices.map(function(c) { return c.label; }));
    const rule = SpreadsheetApp.newDataValidation().requireValueInList(choices, true).setAllowInvalid(false).build();
    arsenalSource_().sheet.getRange(item.row, ARSENAL_SHEET.status).setDataValidation(rule).setValue(choices[0]);
  } else if (['importing', 'matching', 'generating'].includes(job.state)) {
    item.phase = 'running'; item.paused = false; arsenalSave_(item);
    arsenalStatus_(item.row, job.state === 'importing' ? 'Logging in and updating digital passes…' : 'Generating one-time links…');
  } else {
    item.phase = 'review'; item.paused = true; arsenalSave_(item);
    arsenalStatus_(item.row, 'Needs review: ' + (job.message || (job.result && job.result.detail) || 'This request did not return both saved links.') + ' Old links were preserved.');
  }
}
