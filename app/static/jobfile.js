(function () {
  // keep the current milestone and tab in view on phones
  [document.querySelector('.milestones .ms.cur'), document.querySelector('.jtabs a.on')].forEach((el) => {
    if (!el) return;
    const box = el.parentElement;
    box.scrollLeft = el.offsetLeft - box.offsetLeft - (box.clientWidth - el.clientWidth) / 2;
  });

  // ---------- uploads with progress
  document.querySelectorAll('form[data-upload]').forEach((form) => {
    const input = form.querySelector('input[type=file]');
    const status = form.querySelector('[data-upload-status]');
    const btn = form.querySelector('[data-upload-btn]');
    input.addEventListener('change', () => {
      const n = input.files.length;
      status.textContent = n ? `${n} file${n === 1 ? '' : 's'} selected` : '';
      if (n) btn.classList.add('pulse');
    });
    form.addEventListener('submit', (e) => {
      if (!input.files.length) { e.preventDefault(); input.click(); return; }
      e.preventDefault();
      const xhr = new XMLHttpRequest();
      xhr.open('POST', form.action);
      xhr.upload.onprogress = (ev) => {
        if (ev.lengthComputable) status.textContent = `Uploading… ${Math.round((ev.loaded / ev.total) * 100)}%`;
      };
      xhr.onload = () => { window.location.href = xhr.responseURL || window.location.href; };
      xhr.onerror = () => { status.textContent = 'Upload failed. Check your connection and try again.'; btn.disabled = false; };
      btn.disabled = true;
      status.textContent = 'Uploading…';
      xhr.send(new FormData(form));
    });
  });

  // ---------- caption/category autosave
  document.querySelectorAll('form[data-autosave]').forEach((form) => {
    let t;
    const save = () => {
      fetch(form.action, { method: 'POST', body: new FormData(form), headers: { 'X-Requested-With': 'fetch' } })
        .then((r) => { form.classList.toggle('saved', r.ok); setTimeout(() => form.classList.remove('saved'), 1200); });
    };
    form.addEventListener('change', save);
    form.addEventListener('input', () => { clearTimeout(t); t = setTimeout(save, 800); });
    form.addEventListener('submit', (e) => { e.preventDefault(); save(); });
  });

  // ---------- photo lightbox
  const links = () => [...document.querySelectorAll('a[data-lightbox]')];
  let box, img, cap, idx = 0, set = [];
  function open(i) {
    if (!box) {
      box = document.createElement('div');
      box.className = 'lightbox';
      box.innerHTML = '<button class="lb-x" aria-label="Close">×</button><button class="lb-prev" aria-label="Previous">‹</button>' +
        '<img alt=""><button class="lb-next" aria-label="Next">›</button><div class="lb-cap"></div>';
      document.body.appendChild(box);
      img = box.querySelector('img'); cap = box.querySelector('.lb-cap');
      box.querySelector('.lb-x').onclick = close;
      box.querySelector('.lb-prev').onclick = (e) => { e.stopPropagation(); show(idx - 1); };
      box.querySelector('.lb-next').onclick = (e) => { e.stopPropagation(); show(idx + 1); };
      box.addEventListener('click', (e) => { if (e.target === box) close(); });
      let x0 = null;
      box.addEventListener('touchstart', (e) => { x0 = e.touches[0].clientX; }, { passive: true });
      box.addEventListener('touchend', (e) => {
        if (x0 === null) return;
        const dx = e.changedTouches[0].clientX - x0;
        if (Math.abs(dx) > 50) show(idx + (dx < 0 ? 1 : -1));
        x0 = null;
      });
      document.addEventListener('keydown', (e) => {
        if (!box.classList.contains('on')) return;
        if (e.key === 'Escape') close();
        if (e.key === 'ArrowLeft') show(idx - 1);
        if (e.key === 'ArrowRight') show(idx + 1);
      });
    }
    box.classList.add('on');
    show(i);
  }
  function show(i) {
    idx = (i + set.length) % set.length;
    img.src = set[idx].href;
    cap.textContent = `${idx + 1} / ${set.length} · ${set[idx].dataset.caption || ''}`;
  }
  function close() { box.classList.remove('on'); img.src = ''; }
  document.addEventListener('click', (e) => {
    const a = e.target.closest('a[data-lightbox]');
    if (!a) return;
    e.preventDefault();
    set = links().filter((l) => l.dataset.lightbox === a.dataset.lightbox);
    open(set.indexOf(a));
  });
})();

// ---------- calls & texts from your own phone, logged on the job
(function () {
  const sheet = document.getElementById('contactSheet');
  if (!sheet) return;
  const csrf = sheet.dataset.csrf;
  let outcome = null;
  const show = (pane) => {
    sheet.querySelectorAll('[data-pane]').forEach((p) => { p.hidden = p.dataset.pane !== pane; });
    sheet.querySelector('[data-save]').hidden = pane !== 'call';
    sheet.dataset.mode = pane;
    sheet.hidden = false;
  };
  const hide = () => { sheet.hidden = true; outcome = null; sheet.querySelectorAll('[data-outcome]').forEach((b) => b.classList.remove('on')); };
  const log = (data) => {
    const fd = new FormData();
    Object.entries(data).forEach(([k, v]) => fd.append(k, v));
    fd.append('_csrf', csrf);
    return fetch(sheet.dataset.logUrl, { method: 'POST', body: fd, headers: { 'X-Requested-With': 'fetch' } });
  };
  sheet.querySelector('[data-close]').onclick = hide;
  sheet.addEventListener('click', (e) => { if (e.target === sheet) hide(); });
  sheet.querySelectorAll('[data-outcome]').forEach((b) => b.addEventListener('click', () => {
    outcome = b.dataset.outcome;
    sheet.querySelectorAll('[data-outcome]').forEach((x) => x.classList.toggle('on', x === b));
  }));
  sheet.querySelector('[data-save]').onclick = async () => {
    await log({ kind: 'call', outcome: outcome || '', notes: sheet.querySelector('[data-notes]').value });
    hide();
    location.reload();
  };

  document.querySelectorAll('[data-contact="call"]').forEach((a) => a.addEventListener('click', () => {
    // the phone app opens; this sheet is waiting when they come back
    sheet.querySelector('[data-notes]').value = '';
    setTimeout(() => show('call'), 300);
  }));

  const sendText = async (phone, body) => {
    await log({ kind: 'text', outcome: 'sent', body });
    const sep = /iPhone|iPad|Mac/.test(navigator.userAgent) ? '&' : '?';
    window.location.href = `sms:${phone}${body ? sep + 'body=' + encodeURIComponent(body) : ''}`;
    hide();
    setTimeout(() => location.reload(), 1500);
  };
  document.querySelectorAll('[data-contact="text"]').forEach((a) => a.addEventListener('click', async (e) => {
    e.preventDefault();
    const phone = a.dataset.phone;
    show('text');
    const list = sheet.querySelector('[data-tpls]');
    const r = await fetch(sheet.dataset.templatesUrl);
    const { templates } = await r.json();
    list.innerHTML = '';
    templates.forEach((t) => {
      const b = document.createElement('button');
      b.type = 'button'; b.className = 'tpl'; b.textContent = t;
      b.onclick = () => sendText(phone, t);
      list.appendChild(b);
    });
    sheet.querySelector('[data-blank]').onclick = () => sendText(phone, '');
  }));
})();
