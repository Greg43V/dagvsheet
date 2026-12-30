/* Manual generation only. Never fetch/open returned pass links automatically. */
(() => {
  let order = null, previewId = null, timer = null, busy = false, epoch = 0;
  const dialog = $('arsenal-dialog');
  const stop = () => { clearTimeout(timer); timer = null; };
  const message = text => { $('arsenal-message').textContent = text; };
  const post = (path, data = {}) => api(path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)});
  function disable(value) {
    busy = value;
    $('arsenal-preview').disabled = value;
    $('arsenal-generate').disabled = value || !$('arsenal-confirm').checked || !previewId;
    $('arsenal-history').querySelectorAll('button').forEach(b => b.disabled = value);
  }
  function clearReview() {
    previewId = null; $('arsenal-review').hidden = true;
    $('arsenal-confirm').checked = false; $('arsenal-generate').disabled = true;
    $('arsenal-preview-rows').replaceChildren();
  }
  function requestError(error) {
    message(error.message);
    if (error.code === 'sheet_write_required') $('arsenal-permission').hidden = false;
    if (error.code === 'sign_in_required') { dialog.close(); connection(false); }
  }
  function drawJob(job) {
    $('arsenal-form').hidden = true;
    const box = $('arsenal-results'); box.replaceChildren();
    const state = job.state === 'running' ? 'Generating in TicketVault…' : job.state === 'finished' ? 'Generation finished' : 'Saved request needs review';
    box.append(element('h3', state));
    box.append(element('p', job.sheetSaved ? 'Results verified in Arsenal links.' : 'Results are saved in the request journal. Use Recheck and save to confirm the spreadsheet.'));
    if (job.message) box.append(element('p', job.message));
    if (job.creditsCharged != null) box.append(element('p', `Credits charged: ${job.creditsCharged}`));
    const list = element('ol');
    job.results.forEach((result, i) => {
      const li = element('li', `Ticket ${i + 1}: ${result.status.replaceAll('_', ' ')}`);
      if (result.seat) li.append(element('span', ` · ${result.seat}`));
      if (result.detail) li.append(element('p', result.detail, 'smalltext'));
      if (result.links?.both) {
        const a = element('a', 'Open ticket link'); a.href = result.links.both; a.target = '_blank'; a.rel = 'noopener noreferrer'; li.append(document.createTextNode(' · '), a);
      }
      list.append(li);
    }); box.append(list);
    const link = element('a', 'Open spreadsheet'); link.href = job.sheetUrl; link.target = '_blank'; link.rel = 'noopener noreferrer'; box.append(link);
    const check = element('button', 'Recheck and save', 'textbutton'); check.type = 'button'; check.addEventListener('click', () => sync(job.id)); box.append(check);
    if (job.state === 'running' && dialog.open && connected) timer = setTimeout(() => sync(job.id), 10000);
  }
  async function sync(id) {
    if (busy || !connected || !dialog.open) return;
    stop(); disable(true); const requestEpoch = epoch;
    try {
      const job = await post(`/api/arsenal/jobs/${encodeURIComponent(id)}/sync`);
      if (requestEpoch !== epoch || !connected || !dialog.open) return;
      drawJob(job); message('');
    } catch (error) { if (requestEpoch === epoch) requestError(error); }
    finally { if (requestEpoch === epoch) disable(false); }
  }
  function history(jobs) {
    const box = $('arsenal-history'); box.replaceChildren();
    if (!jobs.length) return;
    box.append(element('h3', 'Saved requests for this order'));
    jobs.forEach(job => {
      const button = element('button', `${job.state.replaceAll('_', ' ')} · Check saved request`, 'textbutton');
      button.type = 'button'; button.addEventListener('click', () => sync(job.id)); box.append(button);
    });
  }
  async function open(selected) {
    stop(); epoch++; order = selected; clearReview(); disable(false);
    $('arsenal-results').replaceChildren(); $('arsenal-history').replaceChildren();
    $('arsenal-members').value = ''; $('arsenal-date').value = '';
    $('arsenal-order').textContent = `${selected.orderNumber || selected.orderId || `Source row ${selected.sourceRow}`} · ${matchLabel(selected)} · ${selected.quantity} ticket(s) · ${selected.section}`;
    $('arsenal-allocation').textContent = `Allocation: ${selected.allocationText || 'Not recorded'} · Seat info: ${selected.seatInfo || 'Not recorded'} · Source match date: ${selected.eventDate || 'Not recorded'}`;
    const caps = window.arsenalCapabilities || {};
    $('arsenal-form').hidden = !caps.arsenalReady || !caps.sheetWrite;
    $('arsenal-permission').hidden = !caps.arsenalReady || !!caps.sheetWrite;
    message(!caps.arsenalReady ? 'Arsenal generation needs to be enabled by the workspace owner.' : !caps.sheetWrite ? 'Connect Google with permission to save generated links. You must be an editor of the source spreadsheet.' : 'Enter the allocated memberships and match date, then review the current passes.');
    dialog.showModal();
    if (caps.arsenalReady && caps.sheetWrite) {
      const requestEpoch = epoch;
      try { const data = await post('/api/arsenal/requests', {sourceRow: selected.sourceRow}); if (requestEpoch === epoch && connected) history(data.requests); }
      catch (error) { if (requestEpoch === epoch) requestError(error); }
    }
  }
  window.arsenalOrderButton = selected => {
    const button = element('button', 'Arsenal links', 'arsenal-order-button'); button.type = 'button';
    button.disabled = !Number.isInteger(selected.quantity) || selected.quantity < 1 || selected.quantity > 50;
    button.addEventListener('click', () => open(selected)); return button;
  };
  window.arsenalConnection = value => {
    if (!value) { stop(); epoch++; order = null; clearReview(); $('arsenal-results').replaceChildren(); $('arsenal-history').replaceChildren(); $('arsenal-members').value = ''; $('arsenal-date').value = ''; ['arsenal-order', 'arsenal-allocation', 'arsenal-fixture', 'arsenal-cost', 'arsenal-message'].forEach(id => $(id).textContent = ''); dialog.close(); }
  };
  $('arsenal-close').addEventListener('click', () => dialog.close());
  dialog.addEventListener('close', () => { stop(); epoch++; disable(false); });
  ['arsenal-date', 'arsenal-members'].forEach(id => $(id).addEventListener('input', clearReview));
  $('arsenal-confirm').addEventListener('change', () => disable(busy));
  $('arsenal-edit').addEventListener('click', () => { if (!busy) { clearReview(); $('arsenal-form').hidden = false; } });
  $('arsenal-form').addEventListener('submit', async event => {
    event.preventDefault(); if (busy || !order || !connected) return;
    clearReview(); disable(true); message('Reading current memberships and seats…'); const requestEpoch = epoch;
    try {
      const data = await post('/api/arsenal/preview', {sourceRow: order.sourceRow, matchDate: $('arsenal-date').value, memberships: $('arsenal-members').value.split(/\r?\n/).map(v => v.trim()).filter(Boolean)});
      if (requestEpoch !== epoch || !connected) return;
      previewId = data.previewId;
      data.members.forEach(m => { const row = element('tr'); [m.member, m.holder || 'Not available', m.event || 'Not available — check in TicketVault', m.seat || 'Not available — check in TicketVault'].forEach((v, i) => { const cell = element('td', v); cell.dataset.label = ['Membership', 'Holder', 'Current game', 'Seat'][i]; row.append(cell); }); $('arsenal-preview-rows').append(row); });
      $('arsenal-fixture').textContent = `Expected opponent: ${data.expectedGame} · Match date: ${data.matchDate}`;
      $('arsenal-cost').textContent = `Up to ${data.maximumCredits} credit(s). Existing passes for the same game and seat are free. One link per ticket will be saved.`;
      history(data.existingRequests); $('arsenal-form').hidden = true; $('arsenal-review').hidden = false; message('Review every ticket before spending credits.');
    } catch (error) { if (requestEpoch === epoch) requestError(error); }
    finally { if (requestEpoch === epoch) disable(false); }
  });
  $('arsenal-generate').addEventListener('click', async () => {
    if (busy || !previewId || !$('arsenal-confirm').checked || !connected) return;
    stop(); disable(true); message('Saving the request, then starting generation…'); const requestEpoch = epoch;
    try {
      const job = await post('/api/arsenal/generate', {previewId, confirmed: true});
      if (requestEpoch !== epoch || !connected) return;
      clearReview(); drawJob(job); message('');
    } catch (error) {
      if (requestEpoch === epoch) { requestError(error); clearReview();
        try { const data = await post('/api/arsenal/requests', {sourceRow: order.sourceRow}); if (requestEpoch === epoch && connected) history(data.requests); } catch (_) { /* Keep the original error. */ }
      }
    } finally { if (requestEpoch === epoch) disable(false); }
  });
})();
