'use strict';

const $ = (sel, el = document) => el.querySelector(sel);
const $$ = (sel, el = document) => [...el.querySelectorAll(sel)];

const STEPS = [['prepare', 'Áudio'], ['separate', 'Voz'], ['transcribe', 'Letra'], ['render', 'Vídeo']];
const ICONS = {
  note: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 18V5l12-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/></svg>',
  download: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v12m0 0-5-5m5 5 5-5M4 21h16"/></svg>',
  edit: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>',
  retry: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 0 1 15.5-6.2L21 8M21 3v5h-5M21 12a9 9 0 0 1-15.5 6.2L3 16m0 5v-5h5"/></svg>',
  trash: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 6h18M8 6V4h8v2m-9 0 1 14h8l1-14"/></svg>',
};

const state = { cards: new Map(), timer: null, languages: {}, editing: null };

// ------------------------------------------------------------------ utilidades

function fmtTime(seconds) {
  if (seconds == null || Number.isNaN(seconds)) return '';
  const s = Math.max(0, Math.round(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

async function api(path, options = {}) {
  const res = await fetch(path, options);
  if (!res.ok) {
    let message = `${res.status} ${res.statusText}`;
    try {
      const data = await res.json();
      if (data.detail) message = typeof data.detail === 'string' ? data.detail : 'Pedido inválido.';
    } catch { /* resposta sem JSON */ }
    throw new Error(message);
  }
  return res.status === 204 ? null : res.json();
}

function toast(message, kind = 'info', ms = 4500) {
  const el = document.createElement('div');
  el.className = `toast ${kind}`;
  el.textContent = message;
  $('#toasts').appendChild(el);
  setTimeout(() => el.remove(), ms);
}

// ------------------------------------------------------------------ enviar músicas

const drop = $('#drop');
const fileInput = $('#file');
const singleView = $('#single-view');
const pair = { vocal: null, inst: null, picking: null };
// Nomes típicos de instrumentais, para adivinhar qual é qual quando largam os dois juntos.
const INSTRUMENTAL_NAME = /instrumental|karaoke|sem\s*voz|no[\s_-]*vocals?|without[\s_-]*vocals?|off[\s_-]*vocal|backing|minus[\s_-]*one|playback|\binst\b|\(inst\.?\)/i;

const isPairMode = () => drop.dataset.mode === 'pair';
const onActivate = (el, fn) => {
  el.addEventListener('click', fn);
  el.addEventListener('keydown', (e) => {
    if (e.target !== el || (e.key !== 'Enter' && e.key !== ' ')) return;
    e.preventDefault();
    fn(e);
  });
};

onActivate(singleView, () => fileInput.click());
fileInput.addEventListener('change', () => {
  upload([...fileInput.files]);
  fileInput.value = '';
});

// ---- modo "Música + instrumental"

function setMode(mode) {
  drop.dataset.mode = mode;
  $$('.mode [data-mode]').forEach((b) => b.setAttribute('aria-checked', String(b.dataset.mode === mode)));
  singleView.hidden = mode === 'pair';
  $('#pair-view').hidden = mode !== 'pair';
  localStorage.setItem('karaoke.mode', mode);
}
$$('.mode [data-mode]').forEach((b) => b.addEventListener('click', () => setMode(b.dataset.mode)));

function renderSlots() {
  for (const key of ['vocal', 'inst']) {
    const slot = $(`.slot[data-slot="${key}"]`);
    const file = pair[key];
    slot.classList.toggle('filled', Boolean(file));
    $('.slot-name', slot).textContent = file ? file.name : 'Arrasta ou clica';
    slot.title = file ? file.name : '';
  }
  $('#pair-go').disabled = !(pair.vocal && pair.inst);
}

function assignToPair(files, target = null) {
  files = files.slice(0, 2);
  if (target && files.length === 1) {
    pair[target] = files[0];
  } else if (files.length === 2) {
    const [a, b] = files;
    const aInst = INSTRUMENTAL_NAME.test(a.name);
    const bInst = INSTRUMENTAL_NAME.test(b.name);
    [pair.vocal, pair.inst] = aInst && !bInst ? [b, a] : [a, b];
  } else if (files.length === 1) {
    const [f] = files;
    if (INSTRUMENTAL_NAME.test(f.name)) pair.inst = f;
    else if (!pair.vocal) pair.vocal = f;
    else if (!pair.inst) pair.inst = f;
    else pair.vocal = f;
  }
  renderSlots();
  if (pair.vocal && pair.inst) $('#pair-go').focus();
}

$$('.slot').forEach((slot) => {
  onActivate(slot, () => { pair.picking = slot.dataset.slot; $('#slot-file').click(); });
  slot.addEventListener('dragenter', () => slot.classList.add('over'));
  slot.addEventListener('dragleave', () => slot.classList.remove('over'));
  slot.addEventListener('drop', () => slot.classList.remove('over'));
});
$('#slot-file').addEventListener('change', (e) => {
  if (e.target.files.length) assignToPair([...e.target.files], pair.picking);
  e.target.value = '';
});
$('#swap').addEventListener('click', () => {
  [pair.vocal, pair.inst] = [pair.inst, pair.vocal];
  renderSlots();
});
$('#pair-go').addEventListener('click', async () => {
  if (!pair.vocal || !pair.inst) return;
  const { vocal, inst } = pair;
  pair.vocal = pair.inst = null;
  renderSlots();
  await uploadOne(vocal, inst);
  refreshSoon();
});

const hasFiles = (e) => e.dataTransfer && [...e.dataTransfer.types].includes('Files');
let dragDepth = 0;
window.addEventListener('dragenter', (e) => {
  if (!hasFiles(e)) return;
  dragDepth += 1;
  document.body.classList.add('dragging');
});
window.addEventListener('dragleave', (e) => {
  if (!hasFiles(e)) return;
  dragDepth = Math.max(0, dragDepth - 1);
  if (!dragDepth) document.body.classList.remove('dragging');
});
window.addEventListener('dragover', (e) => { if (hasFiles(e)) e.preventDefault(); });
window.addEventListener('drop', (e) => {
  if (!hasFiles(e)) return;
  e.preventDefault();
  dragDepth = 0;
  document.body.classList.remove('dragging');
  const files = [...e.dataTransfer.files];
  if (isPairMode()) {
    const slot = e.target instanceof Element ? e.target.closest('.slot') : null;
    assignToPair(files, slot ? slot.dataset.slot : null);
  } else {
    upload(files);
  }
});

async function upload(files) {
  for (const file of files) await uploadOne(file);
  refreshSoon();
}

async function uploadOne(file, instrumental = null) {
  const form = new FormData();
  form.append('file', file);
  if (instrumental) form.append('instrumental', instrumental);
  form.append('language', $('#lang').value);
  const placeholder = uploadingCard(file.name);
  try {
    const job = await api('/api/jobs', { method: 'POST', body: form });
    placeholder.remove();
    upsert(job);
    $('#empty').hidden = true;
  } catch (err) {
    placeholder.remove();
    toast(`Não foi possível enviar “${file.name}”: ${err.message}`, 'error', 7000);
  }
}

function uploadingCard(name) {
  const el = document.createElement('article');
  el.className = 'job is-queued';
  el.innerHTML = `<div class="job-head"><div class="job-icon">${ICONS.note}</div>
    <div class="job-meta"><h3 class="job-title"></h3><p class="job-sub">A enviar…</p></div></div>`;
  $('.job-title', el).textContent = name;
  $('#jobs').prepend(el);
  return el;
}

// ------------------------------------------------------------------ cartões

function createCard(job) {
  const el = document.createElement('article');
  el.className = 'job';
  el.dataset.id = job.id;
  el.innerHTML = `
    <div class="job-head">
      <div class="job-icon" aria-hidden="true">${ICONS.note}</div>
      <div class="job-meta"><h3 class="job-title"></h3><p class="job-sub"></p></div>
      <div class="job-actions">
        <a class="btn primary" data-act="download" hidden>${ICONS.download}<span>Descarregar MP4</span></a>
        <button class="btn" type="button" data-act="edit" hidden>${ICONS.edit}<span>Corrigir letra</span></button>
        <button class="btn" type="button" data-act="retry" hidden>${ICONS.retry}<span>Tentar de novo</span></button>
        <button class="btn icon" type="button" data-act="delete" title="Apagar" aria-label="Apagar">${ICONS.trash}</button>
      </div>
    </div>
    <div class="job-progress">
      <ol class="steps">${STEPS.map(([key, label]) => `<li data-step="${key}"><span class="dot"></span>${label}</li>`).join('')}</ol>
      <div class="bar" role="progressbar" aria-valuemin="0" aria-valuemax="100"><div class="fill"></div></div>
      <p class="status-line"><span class="label"></span><span class="pct"></span></p>
      <p class="hint"></p>
    </div>
    <p class="job-warn" hidden></p>
    <div class="job-video" hidden><video controls preload="metadata" playsinline></video></div>
    <p class="job-error" hidden></p>`;
  el.addEventListener('click', (e) => {
    const button = e.target.closest('[data-act]');
    if (!button || button.tagName === 'A') return;
    const job = state.cards.get(el.dataset.id)?.job;
    if (!job) return;
    const act = button.dataset.act;
    if (act === 'edit') openEditor(job);
    else if (act === 'retry') retry(job);
    else if (act === 'delete') remove(job);
  });
  return { el, job, version: null, created: job.created || 0 };
}

function insertCard(card) {
  // Os mais recentes em cima. Os cartões existentes nunca mudam de sítio
  // (mover um <video> no DOM pára a reprodução).
  const list = $('#jobs');
  const after = [...state.cards.values()].filter((c) => c !== card && c.el.isConnected && c.created < card.created)
    .sort((a, b) => b.created - a.created)[0];
  if (after) list.insertBefore(card.el, after.el);
  else list.appendChild(card.el);
}

function upsert(job) {
  let card = state.cards.get(job.id);
  if (!card) {
    card = createCard(job);
    state.cards.set(job.id, card);
    insertCard(card);
  }
  card.job = job;
  updateCard(card, job);
}

function updateCard(card, job) {
  const { el } = card;
  const active = job.state === 'queued' || job.state === 'running';
  el.className = `job is-${job.state}`;

  $('.job-title', el).textContent = job.title || job.filename;
  const bits = [];
  if (job.artist) bits.push(job.artist);
  if (job.duration) bits.push(fmtTime(job.duration));
  if (job.language) bits.push(state.languages[job.language] || job.language.toUpperCase());
  if (job.state === 'done' && job.line_count != null) bits.push(`${job.line_count} linhas`);
  if (job.instrumental_filename) {
    const off = job.sync_offset;
    const shift = off == null || Math.abs(off) < 0.05 ? ''
      : ` (${off > 0 ? '+' : '−'}${Math.abs(off).toFixed(2).replace('.', ',')} s)`;
    bits.push(`instrumental próprio${shift}`);
  }
  if (job.edited) bits.push('letra corrigida');
  $('.job-sub', el).textContent = bits.join(' · ') || job.filename;
  $('.job-sub', el).title = job.instrumental_filename ? `Instrumental: ${job.instrumental_filename}` : '';

  const warn = $('.job-warn', el);
  warn.hidden = !job.sync_warning || job.state === 'error';
  warn.textContent = job.sync_warning || '';

  // Progresso
  $('.job-progress', el).hidden = !active;
  if (active) {
    const pct = Math.round((job.progress || 0) * 100);
    $('.fill', el).style.width = `${job.state === 'running' ? Math.max(pct, 2) : 0}%`;
    $('.bar', el).setAttribute('aria-valuenow', String(pct));
    let label;
    if (job.state === 'queued') label = job.queue_position > 0 ? `Na fila — ${job.queue_position} à frente` : 'Na fila…';
    else label = `${job.step_label || 'A trabalhar'}…`;
    $('.label', el).textContent = label;
    $('.pct', el).textContent = job.state === 'running' ? `${pct}%` : '';
    $('.hint', el).textContent = job.message || '';
    const step = job.step === 'align' ? 'transcribe' : job.step;  // acertar tempos faz parte da "Letra"
    const current = STEPS.findIndex(([key]) => key === step);
    $$('.steps li', el).forEach((li, i) => {
      li.classList.toggle('done', current > i);
      li.classList.toggle('active', current === i);
    });
  }

  // Vídeo
  const ready = job.state === 'done' && Boolean(job.video);
  $('.job-video', el).hidden = !ready;
  if (ready && card.version !== job.video_version) {
    $('video', el).src = `/api/jobs/${encodeURIComponent(job.id)}/video?v=${job.video_version}`;
    card.version = job.video_version;
  }
  const download = $('[data-act="download"]', el);
  download.hidden = !ready;
  if (ready) download.href = `/api/jobs/${encodeURIComponent(job.id)}/download?v=${job.video_version}`;
  $('[data-act="edit"]', el).hidden = job.state !== 'done';
  $('[data-act="retry"]', el).hidden = job.state !== 'error';
  $('[data-act="delete"]', el).disabled = active;

  const error = $('.job-error', el);
  error.hidden = job.state !== 'error';
  error.textContent = job.error ? `Algo correu mal: ${job.error}` : '';
}

async function retry(job) {
  try {
    upsert(await api(`/api/jobs/${encodeURIComponent(job.id)}/retry`, { method: 'POST' }));
    refreshSoon();
  } catch (err) {
    toast(err.message, 'error');
  }
}

async function remove(job) {
  if (!confirm(`Apagar “${job.title}”?\n\nO vídeo e os ficheiros desta música são apagados do computador.`)) return;
  try {
    await api(`/api/jobs/${encodeURIComponent(job.id)}`, { method: 'DELETE' });
    const card = state.cards.get(job.id);
    if (card) { card.el.remove(); state.cards.delete(job.id); }
    $('#empty').hidden = state.cards.size > 0;
  } catch (err) {
    toast(err.message, 'error');
  }
}

// ------------------------------------------------------------------ corrigir letra

async function openEditor(job) {
  let data;
  try {
    data = await api(`/api/jobs/${encodeURIComponent(job.id)}/lyrics`);
  } catch (err) {
    toast(err.message, 'error');
    return;
  }
  state.editing = job.id;
  $('#editor-title').textContent = `Corrigir letra — ${job.title}`;
  const list = $('#lines');
  list.replaceChildren();
  if (!data.lines.length) {
    const li = document.createElement('li');
    li.textContent = 'Não foi detetada letra nesta música.';
    list.appendChild(li);
  }
  data.lines.forEach((line) => {
    const li = document.createElement('li');
    li.innerHTML = '<span class="t"></span><input type="text" spellcheck="true" autocomplete="off">';
    $('.t', li).textContent = fmtTime(line.start);
    const input = $('input', li);
    input.value = line.text;
    input.dataset.original = line.text;
    input.lang = data.language || '';
    input.setAttribute('aria-label', `Linha aos ${fmtTime(line.start)}`);
    input.addEventListener('input', () => input.classList.toggle('changed', input.value !== input.dataset.original));
    input.addEventListener('keydown', (e) => {
      if (e.key !== 'Enter') return;
      e.preventDefault();
      const next = li.nextElementSibling?.querySelector('input');
      if (next) next.focus(); else $('#save').focus();
    });
    list.appendChild(li);
  });
  $('#save').disabled = !data.lines.length;
  $('#editor').showModal();
  $('#lines input')?.focus();
}

$('#save').addEventListener('click', async (e) => {
  e.preventDefault();
  const texts = $$('#lines input').map((input) => input.value);
  const unchanged = $$('#lines input').every((input) => input.value === input.dataset.original);
  if (unchanged) { $('#editor').close(); return; }
  const button = $('#save');
  button.disabled = true;
  try {
    const job = await api(`/api/jobs/${encodeURIComponent(state.editing)}/lyrics`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ lines: texts }),
    });
    $('#editor').close();
    upsert(job);
    toast('Letra guardada. A gerar o vídeo de novo…');
    refreshSoon();
  } catch (err) {
    toast(err.message, 'error');
  } finally {
    button.disabled = false;
  }
});

// ------------------------------------------------------------------ atualização

async function refresh() {
  clearTimeout(state.timer);
  try {
    const jobs = await api('/api/jobs');
    $('#offline').hidden = true;
    const seen = new Set(jobs.map((job) => job.id));
    for (const [id, card] of state.cards) {
      if (!seen.has(id)) { card.el.remove(); state.cards.delete(id); }
    }
    jobs.forEach(upsert);
    $('#empty').hidden = jobs.length > 0;
    const active = jobs.some((job) => job.state === 'queued' || job.state === 'running');
    state.timer = setTimeout(refresh, active ? 1000 : 5000);
  } catch {
    $('#offline').hidden = false;
    state.timer = setTimeout(refresh, 3000);
  }
}

function refreshSoon() {
  clearTimeout(state.timer);
  state.timer = setTimeout(refresh, 250);
}

async function init() {
  try {
    const config = await api('/api/config');
    state.languages = config.languages || {};
    if (config.version) {
      const link = document.createElement('a');
      link.href = `https://github.com/${config.repo}`;
      link.target = '_blank';
      link.rel = 'noopener';
      link.textContent = 'GitHub';
      $('#foot').append(`Karaoke Maker ${config.version} · `, link, ' · atualiza-se sozinho ao abrir');
    }
    const select = $('#lang');
    select.replaceChildren(...Object.entries(state.languages).map(([code, name]) => new Option(name, code)));
    const saved = localStorage.getItem('karaoke.lang');
    select.value = saved && saved in state.languages ? saved : 'auto';
    select.addEventListener('change', () => localStorage.setItem('karaoke.lang', select.value));
  } catch { /* fica só o "Automático" */ }
  setMode(localStorage.getItem('karaoke.mode') === 'pair' ? 'pair' : 'single');
  renderSlots();
  refresh();
}

init();
