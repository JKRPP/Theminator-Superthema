'use strict';
{
  const LANG_LABELS = { GERMAN: 'Deutsch', ENGLISH: 'Englisch' };
  const LONG_TEXT = 140;
  const POOL_KEY = 'superthema.pool';
  const LANG_CODES = { GERMAN: 'de', ENGLISH: 'en' };
  const LANG_ALIASES = { DE: 'GERMAN', DEUTSCH: 'GERMAN', EN: 'ENGLISH', ENGLISCH: 'ENGLISH' };
  // Pseudo-format: topics of every format, each pair from one format
  const BOTH = 'BEIDE';

  const duelEl = document.getElementById('duel');
  const formatSel = document.getElementById('formatSel');
  const langSel = document.getElementById('langSel');
  const tieBtn = document.getElementById('tieBtn');
  const skipBtn = document.getElementById('skipBtn');
  const nextBtn = document.getElementById('nextBtn');
  const tallyEl = document.getElementById('tally');

  const state = { pools: [], matchup: null, choice: null, busy: false, mine: 0, total: 0 };

  const fmt = (n) => n.toLocaleString('de-DE');

  async function api(path, options = {}) {
    const res = await fetch(path, {
      credentials: 'same-origin',
      headers: options.body ? { 'Content-Type': 'application/json' } : {},
      ...options,
    });
    let data = null;
    try { data = await res.json(); } catch { /* empty body */ }
    if (!res.ok) {
      const err = new Error((data && data.detail) || `Fehler ${res.status}`);
      err.status = res.status;
      throw err;
    }
    return data;
  }

  function savePool() {
    try { localStorage.setItem(POOL_KEY, JSON.stringify({ format: formatSel.value, language: langSel.value })); } catch { /* storage unavailable */ }
  }

  function loadSavedPool() {
    try { return JSON.parse(localStorage.getItem(POOL_KEY)) || null; } catch { return null; }
  }

  // A link like ?format=OPD&language=de (or ?format=beide) opens that pool directly
  function linkedPool() {
    const params = new URLSearchParams(window.location.search);
    const up = (v) => (v || '').trim().toUpperCase();
    const language = up(params.get('language') || params.get('lang'));
    return { format: up(params.get('format')), language: LANG_ALIASES[language] || language };
  }

  function updateLink() {
    const url = new URL(window.location.href);
    url.searchParams.delete('lang');
    url.searchParams.set('format', formatSel.value === BOTH ? 'beide' : formatSel.value);
    url.searchParams.set('language', LANG_CODES[langSel.value] || langSel.value.toLowerCase());
    window.history.replaceState(null, '', url);
  }

  function option(value, label) {
    const o = document.createElement('option');
    o.value = value;
    o.textContent = label;
    return o;
  }

  function languagesFor(format) {
    const pools = format === BOTH ? state.pools : state.pools.filter((p) => p.format === format);
    return [...new Set(pools.map((p) => p.language))];
  }

  function fillLanguages(preferred) {
    const langs = languagesFor(formatSel.value);
    langSel.replaceChildren(...langs.map((l) => option(l, LANG_LABELS[l] || l)));
    const match = langs.find((l) => l.toUpperCase() === preferred);
    if (match) langSel.value = match;
  }

  function renderTally(message) {
    tallyEl.textContent = message || `Du hast ${fmt(state.mine)}-mal abgestimmt. Insgesamt ${fmt(state.total)} Stimmen.`;
  }

  function setButtons() {
    const voted = state.choice !== null;
    const ready = state.matchup !== null;
    tieBtn.hidden = voted;
    skipBtn.hidden = voted;
    nextBtn.hidden = !voted;
    tieBtn.disabled = !ready || state.busy;
    skipBtn.disabled = !ready || state.busy;
  }

  function notice(text) {
    const p = document.createElement('p');
    p.className = 'notice';
    p.textContent = text;
    duelEl.className = 'duel';
    duelEl.replaceChildren(p);
  }

  function topicButton(topic, side) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'pick';
    btn.dataset.side = side;
    btn.setAttribute('aria-label', `Für dieses Thema stimmen: ${topic.text}`);
    if (topic.factsheet) {
      const fs = document.createElement('p');
      fs.className = 'fs';
      fs.textContent = topic.factsheet;
      btn.append(fs);
    }
    const tp = document.createElement('p');
    tp.className = 'tp' + (topic.text.length > LONG_TEXT ? ' long' : '');
    tp.textContent = topic.text;
    btn.append(tp);
    btn.addEventListener('click', () => vote(side));
    return btn;
  }

  function renderDuel() {
    const m = state.matchup;
    const vs = document.createElement('span');
    vs.className = 'vs';
    vs.textContent = 'oder';
    const or = document.createElement('div');
    or.className = 'or';
    or.textContent = 'oder';
    duelEl.className = 'duel';
    duelEl.replaceChildren(topicButton(m.a, 'A'), vs, or, topicButton(m.b, 'B'));
  }

  function markChoice() {
    duelEl.classList.add('done');
    duelEl.querySelectorAll('.pick').forEach((el) => {
      el.classList.toggle('on', el.dataset.side === state.choice);
      el.disabled = true;
    });
  }

  async function loadPair() {
    state.matchup = null;
    state.choice = null;
    setButtons();
    updateLink();
    try {
      const data = await api(`/api/pair?format=${encodeURIComponent(formatSel.value)}&language=${encodeURIComponent(langSel.value)}`);
      state.matchup = data;
      state.mine = data.mine;
      state.total = data.total;
      renderDuel();
      renderTally();
    } catch (err) {
      notice(err.message);
    }
    setButtons();
    window.scrollTo(0, 0);
  }

  async function vote(choice) {
    if (!state.matchup || state.choice !== null || state.busy) return;
    state.busy = true;
    state.choice = choice;
    markChoice();
    setButtons();
    try {
      const data = await api('/api/vote', {
        method: 'POST',
        body: JSON.stringify({ matchup_id: state.matchup.matchup_id, result: choice }),
      });
      state.mine = data.mine;
      state.total = data.total;
      renderTally();
    } catch (err) {
      renderTally(`Stimme nicht gespeichert: ${err.message}`);
    }
    state.busy = false;
    setButtons();
  }

  async function skip() {
    if (!state.matchup || state.choice !== null || state.busy) return;
    const id = state.matchup.matchup_id;
    api('/api/skip', { method: 'POST', body: JSON.stringify({ matchup_id: id }) }).catch(() => {});
    loadPair();
  }

  async function init() {
    try {
      const { pools } = await api('/api/pools');
      state.pools = pools;
    } catch (err) {
      notice(`Themen konnten nicht geladen werden: ${err.message}`);
      return;
    }
    if (!state.pools.length) {
      notice('Noch keine Themen vorhanden. Bitte später noch einmal versuchen.');
      return;
    }
    // The link wins over the last pool used on this device
    const linked = linkedPool();
    const saved = loadSavedPool() || {};
    const formats = [...new Set(state.pools.map((p) => p.format))];
    const choices = formats.length > 1 ? [BOTH, ...formats] : formats;
    formatSel.replaceChildren(...choices.map((f) => option(f, f === BOTH ? 'Beide' : f)));
    const format = [linked.format, String(saved.format || '').toUpperCase(), BOTH]
      .map((want) => choices.find((f) => f.toUpperCase() === want))
      .find(Boolean);
    if (format) formatSel.value = format;
    const langs = languagesFor(formatSel.value).map((l) => l.toUpperCase());
    fillLanguages([linked.language, String(saved.language || '').toUpperCase(), 'GERMAN'].find((l) => langs.includes(l)));
    loadPair();
  }

  formatSel.addEventListener('change', () => { fillLanguages(langSel.value); savePool(); loadPair(); });
  langSel.addEventListener('change', () => { savePool(); loadPair(); });
  tieBtn.addEventListener('click', () => vote('TIE'));
  skipBtn.addEventListener('click', skip);
  nextBtn.addEventListener('click', loadPair);

  document.addEventListener('keydown', (e) => {
    if (e.target.tagName === 'SELECT' || e.ctrlKey || e.metaKey || e.altKey) return;
    if (document.querySelector('dialog[open]')) return;
    if (e.key === 'ArrowLeft') vote('A');
    else if (e.key === 'ArrowRight') vote('B');
    else if (e.key === 'ArrowDown') { e.preventDefault(); vote('TIE'); }
    else if ((e.key === ' ' || e.key === 'Enter') && state.choice !== null && e.target === document.body) {
      e.preventDefault();
      loadPair();
    }
  });

  // Impressum
  const dialog = document.getElementById('impressum');
  document.getElementById('impressumBtn').addEventListener('click', async () => {
    try {
      const info = await api('/api/info');
      const address = document.getElementById('impressumAddress');
      address.replaceChildren();
      [info.name, info.street, info.city].filter(Boolean).forEach((line, i) => {
        if (i) address.append(document.createElement('br'));
        address.append(line);
      });
      document.getElementById('impressumEmail').textContent = info.email;
    } catch { /* show the privacy text anyway */ }
    dialog.showModal();
  });
  document.getElementById('impressumClose').addEventListener('click', () => dialog.close());

  init();
}
