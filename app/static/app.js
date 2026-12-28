(function () {
  const csrf = document.querySelector('meta[name=csrf]')?.content;

  // Confirm before destructive submits: <form data-confirm="...">
  document.addEventListener('submit', (e) => {
    const msg = e.target.dataset.confirm;
    if (msg && !window.confirm(msg)) e.preventDefault();
  });

  // Clickable table rows: <tr class="click" data-href="...">
  document.addEventListener('click', (e) => {
    const tr = e.target.closest('tr[data-href]');
    if (tr && !e.target.closest('a,button,input,select,form')) location.href = tr.dataset.href;
  });

  // ---------- Line items editor
  const money = (c) => (c < 0 ? '-' : '') + '$' + (Math.abs(c) / 100).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const num = (v) => { const n = parseFloat(String(v || '').replace(/[$,%\s]/g, '')); return isNaN(n) ? 0 : n; };

  const editor = document.querySelector('[data-items]');
  if (editor) {
    const body = editor.querySelector('tbody');
    const tpl = document.getElementById('item-row');
    const recalc = () => {
      let sub = 0;
      body.querySelectorAll('tr').forEach((tr) => {
        const q = num(tr.querySelector('[name=item_qty]').value);
        const p = Math.round(num(tr.querySelector('[name=item_price]').value) * 100);
        const t = Math.round(q * p);
        const hasDesc = tr.querySelector('[name=item_desc]').value.trim();
        tr.querySelector('.c-tot').textContent = hasDesc || t ? money(t) : '';
        if (hasDesc) sub += t;
      });
      const lumpOn = document.querySelector('[name=pricing][value=lump]')?.checked;
      if (lumpOn) sub = Math.round(num(document.querySelector('[name=lump_sum]')?.value) * 100);
      const rate = num(document.querySelector('[name=tax_rate]')?.value);
      const disc = Math.round(num(document.querySelector('[name=discount]')?.value) * 100);
      const tax = Math.round(sub * rate / 100);
      const set = (sel, v) => { const el = document.querySelector(sel); if (el) el.textContent = money(v); };
      set('#t-sub', sub); set('#t-tax', tax); set('#t-total', sub + tax - disc);
      document.querySelectorAll('#price [data-minor]').forEach((r) => { r.hidden = !(tax || disc); });
    };
    const addRow = (section) => {
      const row = tpl.content.firstElementChild.cloneNode(true);
      if (section) row.querySelector('[name=item_section]').value = section;
      body.appendChild(row);
      row.querySelector('[name=item_desc]').focus();
      recalc();
    };
    document.querySelectorAll('[data-add-row]').forEach((b) => b.addEventListener('click', () => {
      const last = [...body.querySelectorAll('[name=item_section]')].pop();
      addRow(last ? last.value : '');
    }));
    document.querySelectorAll('[data-add-section]').forEach((b) => b.addEventListener('click', () => {
      const name = window.prompt('Section name (e.g. Tear-off, Materials, Labor, Gates):');
      if (name) addRow(name.trim());
    }));
    body.addEventListener('click', (e) => {
      if (e.target.closest('.x')) { e.target.closest('tr').remove(); recalc(); }
    });
    document.addEventListener('input', (e) => { if (e.target.closest('[data-items], .totals, #price')) recalc(); });
    // lump sum <-> line items
    document.querySelectorAll('[name=pricing]').forEach((r) => r.addEventListener('change', () => {
      const lump = document.querySelector('[name=pricing][value=lump]').checked;
      document.querySelectorAll('#price .seg label').forEach((l) => l.classList.toggle('on', l.querySelector('input').checked));
      document.querySelector('[data-lump]').hidden = !lump;
      document.querySelector('[data-itemized]').hidden = lump;
      const ls = document.querySelector('[name=lump_sum]');
      if (lump && ls && !num(ls.value)) {  // carry the line-item total over
        let sub = 0;
        body.querySelectorAll('tr').forEach((tr) => {
          if (tr.querySelector('[name=item_desc]').value.trim()) sub += Math.round(num(tr.querySelector('[name=item_qty]').value) * Math.round(num(tr.querySelector('[name=item_price]').value) * 100));
        });
        if (sub) ls.value = (sub / 100).toFixed(2);
      }
      recalc();
    }));
    if (!body.querySelector('tr')) {
      body.appendChild(tpl.content.firstElementChild.cloneNode(true));
    }
    recalc();
    // grow textareas
    body.addEventListener('input', (e) => {
      if (e.target.tagName === 'TEXTAREA') { e.target.style.height = 'auto'; e.target.style.height = e.target.scrollHeight + 'px'; }
    });
    // warn about leaving with unsaved changes
    let dirty = false;
    editor.closest('form').addEventListener('input', () => { dirty = true; });
    editor.closest('form').addEventListener('submit', () => { dirty = false; });
    window.addEventListener('beforeunload', (e) => { if (dirty) { e.preventDefault(); e.returnValue = ''; } });
  }

  // ---------- Pipeline board drag & drop (desktop)
  const board = document.querySelector('.board[data-move-url]');
  if (board) {
    let dragId = null;
    board.addEventListener('dragstart', (e) => {
      const card = e.target.closest('.jcard');
      if (!card) return;
      dragId = card.dataset.id;
      e.dataTransfer.effectAllowed = 'move';
    });
    board.querySelectorAll('.col').forEach((col) => {
      col.addEventListener('dragover', (e) => { e.preventDefault(); col.classList.add('over'); });
      col.addEventListener('dragleave', () => col.classList.remove('over'));
      col.addEventListener('drop', async (e) => {
        e.preventDefault();
        col.classList.remove('over');
        if (!dragId) return;
        const card = board.querySelector(`.jcard[data-id="${dragId}"]`);
        if (!card || card.parentElement === col) return;
        col.querySelector('.cards').prepend(card);
        card.style.setProperty('--c', col.dataset.color);
        const fd = new FormData();
        fd.append('stage_id', col.dataset.stage);
        fd.append('_csrf', csrf);
        const res = await fetch(board.dataset.moveUrl.replace('/0/', `/${dragId}/`),
          { method: 'POST', body: fd, headers: { 'X-Requested-With': 'fetch' } });
        if (!res.ok) { alert('Could not move the job. Refresh and try again.'); return; }
        board.querySelectorAll('.col').forEach((c) => {
          c.querySelector('.cnt').textContent = c.querySelectorAll('.jcard').length;
        });
        dragId = null;
      });
    });
  }
})();
