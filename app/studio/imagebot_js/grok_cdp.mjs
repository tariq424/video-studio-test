// Video Studio's OWN copy of the Grok Bot driver (owner 2026-12-15: each codebase has its own ImageBot, nothing shared).
// Taken from the grok-bridge (commit 2c34f62) and trimmed: no app launch, restart or kill, no window control.
// Changes to the bridge do not reach Video Studio; change this file instead.
import path from 'node:path';
// Drives the Grok Bot desktop app (Electron) through the Chrome DevTools Protocol.
// The app has no public API, so this talks to its chat UI: types into the
// prompt box, presses Enter, and reads transcript rows back out of the DOM.

const PORT = Number(process.env.GROK_CDP_PORT || 9333);
const CDP = `http://127.0.0.1:${PORT}`;

const sleep = ms => new Promise(r => setTimeout(r, ms));

// ---------- app lifecycle ----------

async function cdpUp() {
  try { const r = await fetch(`${CDP}/json/version`, { signal: AbortSignal.timeout(1500) }); return r.ok; }
  catch { return false; }
}

/** Video Studio never starts, restarts or kills Grok Bot: no debug port -> an error, and the rung climbs. */
export async function ensureApp() {
  if (await cdpUp()) return { restarted: false };
  throw new Error(`Grok Bot is not reachable on its debug port ${PORT}; Video Studio does not restart it.`);
}

// ---------- CDP connection ----------

let ws = null, nextId = 0;
const pending = new Map();

// Grok Bot's review 2026-12-15: the app can show TWO renderer/index.html pages on the debug port; the first is not always
// the chat. Use the one that has the bot list and the prompt box; fall back to the first renderer page, then any page.
const HAS_CHAT = `!!document.querySelector('.sand-agent-item') && !!document.querySelector('.sand-prompt-field')`;

async function probe(p, ms = 2500) {
  return new Promise(res => {
    let s; const done = v => { try { s.close(); } catch {} res(v); };
    const t = setTimeout(() => done(false), ms);
    try { s = new WebSocket(p.webSocketDebuggerUrl); } catch { clearTimeout(t); return res(false); }
    s.onerror = () => { clearTimeout(t); done(false); };
    s.onopen = () => s.send(JSON.stringify({ id: 1, method: 'Runtime.evaluate', params: { expression: HAS_CHAT, returnByValue: true } }));
    s.onmessage = m => { const d = JSON.parse(m.data); if (d.id === 1) { clearTimeout(t); done(!!d.result?.result?.value); } };
  });
}

export async function pickPage(list, check = probe) {
  const renderers = list.filter(p => p.type === 'page' && p.url.includes('/renderer/index.html'));
  if (renderers.length > 1) for (const p of renderers) if (await check(p)) return p;
  return renderers[0] || list.find(p => p.type === 'page') || null;
}

const hooks = new Set();   // CDP event listeners (the clip capture)

async function connect() {
  if (ws && ws.readyState === WebSocket.OPEN) return;
  const list = await (await fetch(`${CDP}/json/list`)).json();
  const page = await pickPage(list);
  if (!page) throw new Error('Grok Bot window not found.');
  ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = () => rej(new Error('CDP connect failed')); });
  ws.onmessage = m => {
    const d = JSON.parse(m.data);
    if (d.method) { for (const h of hooks) { try { h(d); } catch {} } return; }
    const p = pending.get(d.id);
    if (p) { pending.delete(d.id); d.error ? p.rej(new Error(d.error.message)) : p.res(d.result); }
  };
  ws.onclose = () => { ws = null; for (const p of pending.values()) p.rej(new Error('CDP closed')); pending.clear(); };
}

async function call(method, params = {}) {
  await connect();
  return new Promise((res, rej) => {
    const id = ++nextId;
    pending.set(id, { res, rej });
    ws.send(JSON.stringify({ id, method, params }));
  });
}

async function evaluate(expr) {
  const r = await call('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
  if (r.exceptionDetails) throw new Error('Page script failed: ' + (r.exceptionDetails.exception?.description || r.exceptionDetails.text));
  return r.result.value;
}

async function key(k, code, vk, modifiers = 0, text) {
  await call('Input.dispatchKeyEvent', { type: 'keyDown', key: k, code, windowsVirtualKeyCode: vk, modifiers, ...(text ? { text } : {}) });
  await call('Input.dispatchKeyEvent', { type: 'keyUp', key: k, code, windowsVirtualKeyCode: vk, modifiers });
}

// Serialize all UI actions so two Claude tool calls never type over each other.
let chain = Promise.resolve();
export function exclusive(fn) {
  const run = chain.then(async () => { await ensureApp(); return fn(); });
  chain = run.catch(() => {});
  return run;
}


// ---------- page-side helpers (run inside the Grok Bot window) ----------

const PAGE_HELPERS = String.raw`
  const G = {
    scroller() { return document.querySelector('.sand-virtual-transcript'); },
    scrollBottom() { const v = G.scroller(); if (v) v.scrollTop = v.scrollHeight; },
    codeBlocks(r) {
      return [...r.querySelectorAll('pre')].map(pre => {
        const code = pre.querySelector('code') || pre;
        const m = ((code.className || '') + ' ' + (pre.className || '')).match(/language-([\w+#.-]+)/);
        // filename hint: last non-empty line of text right before the block
        let hint = '', el = pre;
        while (el && !hint) {
          let p = el.previousElementSibling;
          while (p && !p.innerText?.trim()) p = p.previousElementSibling;
          if (p) { const lines = p.innerText.trim().split('\n'); hint = lines[lines.length - 1]; break; }
          el = el.parentElement;
          if (el && el.classList.contains('sand-message-prose')) break;
        }
        return { lang: m ? m[1] : '', code: code.textContent, hint: hint.slice(0, 200) };
      });
    },
    rows(withCode) {
      return [...document.querySelectorAll('.sand-transcript-row')].map(r => {
        const key = r.dataset.rowKey || '';
        // date dividers ("Today 6:26 PM") have keys ending in :timestamp
        const kind = r.dataset.role === 'user' ? 'user' : (key.startsWith('event-') || key.endsWith(':timestamp')) ? 'event' : 'bot';
        const prose = [...r.querySelectorAll('.sand-message-prose')].map(p => p.innerText.trim()).filter(Boolean);
        const time = (r.querySelector('.sand-row-timestamp')?.innerText || '').trim();
        let text = prose.join('\n\n');
        if (!text) {
          const lines = r.innerText.split('\n').map(s => s.trim()).filter(Boolean);
          if (kind !== 'event' && lines.length > 1) lines.shift(); // author name
          if (time && lines[lines.length - 1] === time) lines.pop();
          text = lines.join('\n');
        }
        const row = { index: Number(r.dataset.index), id: key, kind, text, time };
        if (withCode) row.code = G.codeBlocks(r);
        return row;
      }).sort((a, b) => a.index - b.index);
    },
    status() {
      const live = [...document.querySelectorAll('.sand-announce-polite,.sand-announce-assertive')].map(e => e.innerText.trim()).filter(Boolean).join(' / ');
      const bot = document.querySelector('.sand-chat-header__name')?.innerText.trim() || document.querySelector('.sand-agent-item[aria-current="page"]')?.getAttribute('aria-label') || '';
      return { bot, live, working: /\bis working\b/i.test(live) };
    },
    bots() {
      return [...document.querySelectorAll('.sand-agent-item')].map(a => ({
        id: a.dataset.agentId, name: (a.getAttribute('aria-label') || '').replace(/, Main Bot$/, ''),
        main: /, Main Bot$/.test(a.getAttribute('aria-label') || ''), active: a.getAttribute('aria-current') === 'page',
      }));
    },
    // Approval / permission prompts waiting on the user (never clicked by the bridge).
    approvals() {
      const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
      const btnRe = /^(approve|allow|always allow|allow once|deny|reject|decline|don.t allow|block)\b/i;
      const label = b => (b.getAttribute('aria-label') || b.innerText || '').trim();
      const cards = new Set(document.querySelectorAll('.sand-auto-review-approval-wrap,.sand-permission-request-wrap,[role=dialog],[role=alertdialog]'));
      [...document.querySelectorAll('.sand-transcript-row')].slice(-6).forEach(r => cards.add(r));
      const out = [];
      for (const c of cards) {
        const btns = [...c.querySelectorAll('button')].filter(b => vis(b) && !b.disabled && btnRe.test(label(b)));
        if (btns.length) out.push({ text: c.innerText.trim().slice(0, 1500), buttons: btns.map(label) });
      }
      return out;
    },
    // Activity tracker: lives in the page, so it survives bridge restarts. Updated every second.
    track() {
      const V = 2;  // bump when the tracker logic changes; replaces an older one still running in the page
      const old = window.__gbTrack;
      if (old && old.v === V) return old;
      if (old && old.timer) clearInterval(old.timer);
      const T = window.__gbTrack = { v: V, installedAt: Date.now(), bots: {}, lastBot: null, pauseUntil: old?.pauseUntil };
      T.timer = setInterval(() => {
        try {
          const st = G.status(); if (!st.bot) return;
          const now = Date.now();
          const b = T.bots[st.bot] || (T.bots[st.bot] = { observedSince: now, lastOutputAt: null, workingSince: null, maxIndex: -1, lastLen: -1 });
          if (st.working && !b.workingSince) b.workingSince = now;
          if (!st.working) b.workingSince = null;
          if (T.pauseUntil > now) return;  // the bridge is scrolling through history
          if (document.hidden) G.scrollBottom();  // keep newest rows rendered while the window is hidden
          // Watch only the newest message: a new row, or the last row's text growing, is output.
          const rs = G.rows(false); const last = rs[rs.length - 1];
          if (!last || last.index < b.maxIndex) return;  // not scrolled to the bottom
          // Compare by id (indexes shift when older history loads) and text length (streaming).
          const fresh = T.lastBot === st.bot && b.lastId != null && (last.id !== b.lastId || last.text.length !== b.lastLen);
          if (fresh && last.kind !== 'user') b.lastOutputAt = now;
          b.maxIndex = last.index; b.lastId = last.id; b.lastLen = last.text.length; T.lastBot = st.bot;
        } catch (e) {}
      }, 1000);
      return T;
    },
    activity() {
      const T = G.track(), st = G.status(), b = T.bots[st.bot] || {}, now = Date.now();
      const iso = t => t ? new Date(t).toISOString() : null;
      return {
        tracked_since: iso(b.observedSince || T.installedAt),
        last_bot_output_at: iso(b.lastOutputAt),
        silent_for_seconds: b.lastOutputAt ? Math.round((now - b.lastOutputAt) / 1000) : null,
        working_for_seconds: st.working && b.workingSince ? Math.round((now - b.workingSince) / 1000) : (st.working ? 0 : null),
      };
    },
  };
  G.track();
`;
const page = body => evaluate(`(async () => { ${PAGE_HELPERS} ${body} })()`);

// ---------- public operations ----------

export async function status() {
  return page(`return { ...G.status(), bots: G.bots() };`);
}

/** status() plus stall-detection fields and any approval prompt that is waiting on the user. */
export async function fullStatus() {
  return page(`const a = G.approvals(); return { ...G.status(), ...G.activity(), pending_approval: a.length ? a : null };`);
}

export async function listBots() {
  return page(`return G.bots();`);
}

export async function selectBot(nameOrId) {
  if (!nameOrId) return null;
  const res = await page(`
    const q = ${JSON.stringify(String(nameOrId).toLowerCase())};
    const items = [...document.querySelectorAll('.sand-agent-item')];
    const el = items.find(a => a.dataset.agentId === q) ||
               items.find(a => (a.getAttribute('aria-label')||'').toLowerCase().replace(/, main bot$/, '') === q) ||
               items.find(a => (a.getAttribute('aria-label')||'').toLowerCase().includes(q));
    if (!el) return { ok: false, bots: G.bots() };
    if (el.getAttribute('aria-current') !== 'page') el.click();
    return { ok: true, name: (el.getAttribute('aria-label')||'').replace(/, Main Bot$/, '') };
  `);
  if (!res.ok) throw new Error(`No bot matching "${nameOrId}". Bots: ${res.bots.map(b => b.name).join(', ')}`);
  await sleep(800);
  return res.name;
}

/**
 * Collect transcript rows, scrolling up through the virtualized list when needed.
 * since: return rows with index > since. sinceId: rows after the row with that id.
 * count: last N rows. withCode: include code blocks.
 */
export async function collectRows({ since = null, sinceId = null, count = null, withCode = false, maxSteps = 60 } = {}) {
  const map = new Map();
  // The transcript is virtualized (~12 rows rendered in a 640px window). Temporarily make the page
  // very tall so each scroll step renders many more rows, then restore it.
  const tall = maxSteps > 0 && (since != null || sinceId != null || (count ?? 0) > 10);
  if (tall) {
    const w = await page(`return window.innerWidth;`);
    await call('Emulation.setDeviceMetricsOverride', { width: w, height: 8000, deviceScaleFactor: 0, mobile: false });
    await sleep(300);
  }
  try {
  const grab = async (pre = '') => {
    const rs = await page(`G.track().pauseUntil = Date.now() + 4000; ${pre}; await new Promise(r => setTimeout(r, 200)); return G.rows(${withCode ? 'true' : 'false'});`);
    for (const r of rs) map.set(r.index, r);
  };
  await grab('G.scrollBottom()');
  for (let i = 0; i < maxSteps; i++) {
    const min = Math.min(...map.keys());
    const ids = [...map.values()].map(r => r.id);
    const enough = sinceId != null ? ids.includes(sinceId)
      : since != null ? min <= since + 1
      : count != null ? map.size >= count : true;
    if (enough || !(min > 0)) break;
    const moved = await page(`const v = G.scroller(); if (!v) return false; const b = v.scrollTop; v.scrollTop = Math.max(0, b - v.clientHeight * 0.8); return v.scrollTop !== b;`);
    if (!moved) {
      // At the top: older history loads lazily. Give it a moment, then nudge and retry.
      const sizeBefore = map.size;
      for (let w = 0; w < 6 && map.size === sizeBefore; w++) {
        await grab(`const v = G.scroller(); if (v) { v.scrollTop = 1; v.scrollTop = 0; } await new Promise(r => setTimeout(r, 400))`);
      }
      if (map.size === sizeBefore) break;  // nothing older to load
      continue;
    }
    await grab();
  }
  } finally {
    if (tall) await call('Emulation.clearDeviceMetricsOverride').catch(() => {});
  }
  await sleep(150);
  await page(`G.scrollBottom(); return true;`);
  let rows = [...map.values()].sort((a, b) => a.index - b.index);
  if (sinceId != null) {
    const at = rows.findIndex(r => r.id === sinceId);
    if (at === -1) throw new Error(`Message id "${sinceId}" not found in the loaded history.`);
    rows = rows.slice(at + 1);
  } else if (since != null) rows = rows.filter(r => r.index > since);
  if (count != null && since == null && sinceId == null) rows = rows.slice(-count);
  return rows;
}

/** Unchanged default behaviour; opts.since / opts.sinceId / large counts scroll back through history. */
export async function readMessages(count = 10, opts = {}) {
  const n = Number(count) || 10;
  if (opts.since == null && opts.sinceId == null && n <= 10)
    return page(`G.scrollBottom(); await new Promise(r => setTimeout(r, 300)); return { ...G.status(), messages: G.rows().slice(-${n}) };`);
  const messages = await collectRows({ since: opts.since ?? null, sinceId: opts.sinceId ?? null, count: opts.since == null && opts.sinceId == null ? n : null });
  return { ...(await page(`return G.status();`)), messages };
}

/** Wait until the bot stops working; return rows after `afterIndex`. */
export async function waitForReply(afterIndex, timeoutMs) {
  const start = Date.now();
  let sawActivity = false, lastSig = '', stableSince = Date.now();
  while (true) {
    const s = await page(`G.scrollBottom(); return { ...G.status(), rows: G.rows().filter(r => r.index > ${afterIndex}) };`);
    const botRows = s.rows.filter(r => r.kind !== 'user');
    if (s.working || botRows.length) sawActivity = true;
    const sig = JSON.stringify(s.rows.map(r => r.text));
    if (sig !== lastSig) { lastSig = sig; stableSince = Date.now(); }
    // Done: announcement says it replied (not working), there is a reply, and text stopped changing for 1.5s.
    if (sawActivity && !s.working && botRows.length && Date.now() - stableSince > 1500)
      return { done: true, bot: s.bot, messages: s.rows };
    if (Date.now() - start > timeoutMs)
      return { done: false, bot: s.bot, messages: s.rows };
    await sleep(700);
  }
}

/** Attach files to the composer (absolute paths). Resolves once every file shows as an attachment chip. */
export async function attachFiles(files) {
  const fs = await import('node:fs');
  for (const f of files) {
    if (!path.isAbsolute(f)) throw new Error(`File path must be absolute: ${f}`);
    if (!fs.existsSync(f) || !fs.statSync(f).isFile()) throw new Error(`File not found: ${f}`);
  }
  const before = await page(`return document.querySelectorAll('.sand-prompt-attachment').length;`);
  const doc = await call('DOM.getDocument', { depth: 0 });
  const { nodeId } = await call('DOM.querySelector', { nodeId: doc.root.nodeId, selector: '.sand-prompt-file-input' });
  if (!nodeId) throw new Error('Grok Bot attachment input not found.');
  await call('DOM.setFileInputFiles', { nodeId, files });
  for (let i = 0; i < 120; i++) {
    const s = await page(`const f = document.querySelector('.sand-prompt-form');
      return { n: f.querySelectorAll('.sand-prompt-attachment').length, busy: f.querySelectorAll('[role=progressbar],[aria-busy=true]').length,
               err: [...f.querySelectorAll('[role=alert]')].map(e => e.innerText.trim()).filter(Boolean).join(' / ') };`);
    if (s.err) throw new Error(`Grok Bot rejected the attachment: ${s.err}`);
    if (s.n >= before + files.length && !s.busy) return s.n;
    await sleep(500);
  }
  throw new Error('Timed out waiting for attachments to finish uploading.');
}

export async function sendMessage(text, { bot, waitSeconds = 120, files } = {}) {
  if (bot) await selectBot(bot);
  const before = await page(`G.scrollBottom(); const r = G.rows(); return { last: r.length ? r[r.length-1].index : -1, ...G.status() };`);
  if (files?.length) await attachFiles(files);
  await page(`const f = document.querySelector('.sand-prompt-field'); f.focus(); return true;`);
  // Select-all + delete any half-typed draft, then type line by line (Shift+Enter = newline).
  await key('a', 'KeyA', 65, 2);
  await key('Backspace', 'Backspace', 8);
  const lines = String(text).split(/\r?\n/);
  for (let i = 0; i < lines.length; i++) {
    if (i) await key('Enter', 'Enter', 13, 8);
    if (lines[i]) await call('Input.insertText', { text: lines[i] });
  }
  await sleep(250);
  await key('Enter', 'Enter', 13, 0, '\r');
  // Confirm it was sent; fall back to clicking the send button.
  await sleep(700);
  const sent = await page(`return !document.querySelector('.sand-prompt-field').innerText.trim() && !document.querySelector('.sand-prompt-attachment');`);
  if (!sent) {
    await page(`const b = [...document.querySelectorAll('.sand-prompt-form button')].find(b => b.getAttribute('aria-label') === 'Send message'); b && b.click(); return !!b;`);
    await sleep(700);
  }
  if (!waitSeconds) return { done: false, bot: before.bot, messages: [], afterIndex: before.last };
  const r = await waitForReply(before.last, waitSeconds * 1000);
  return { ...r, afterIndex: before.last };
}

/**
 * Block until the bot is idle, shows an approval prompt, or has produced no new output for
 * silentSeconds while working. Polls without holding the UI lock between checks.
 */
export async function waitForIdle({ bot, silentSeconds = 600, timeoutSeconds = 600, pollMs = 3000 } = {}) {
  const end = Date.now() + timeoutSeconds * 1000;
  let s;
  while (true) {
    s = await exclusive(async () => { if (bot) await selectBot(bot); return fullStatus(); });
    if (s.pending_approval) return { reason: 'approval', status: s };
    if (!s.working) return { reason: 'idle', status: s };
    const silent = s.silent_for_seconds ?? s.working_for_seconds;
    if (silent != null && silent >= silentSeconds) return { reason: 'silent', status: s };
    if (Date.now() >= end) return { reason: 'timeout', status: s };
    await sleep(Math.min(pollMs, Math.max(0, end - Date.now())));
  }
}

const EXT = { javascript: 'js', js: 'js', typescript: 'ts', ts: 'ts', tsx: 'tsx', jsx: 'jsx', python: 'py', py: 'py', bash: 'sh', sh: 'sh', shell: 'sh',
  powershell: 'ps1', ps1: 'ps1', json: 'json', html: 'html', css: 'css', markdown: 'md', md: 'md', yaml: 'yml', yml: 'yml', rust: 'rs', go: 'go',
  java: 'java', c: 'c', cpp: 'cpp', 'c++': 'cpp', csharp: 'cs', cs: 'cs', sql: 'sql', toml: 'toml', xml: 'xml', diff: 'diff', ruby: 'rb', php: 'php' };

/**
 * Write the code blocks (and full text) of the latest bot reply — every bot row after the last
 * user message — into destDir. Filenames come from a filename mentioned just before a block
 * when there is one, else block-NN.<ext>. Returns what was written.
 */
export async function saveReply(destDir, { bot, keepPaths = true, beforeIndex = null } = {}) {
  const fs = await import('node:fs');
  if (!path.isAbsolute(destDir)) throw new Error(`dest_dir must be absolute: ${destDir}`);
  if (bot) await selectBot(bot);
  // Scroll back until we see the last user message, so the whole reply is loaded.
  let rows = [], lastUser = -1;
  for (let want = 30; want <= 480; want *= 2) {
    rows = await collectRows({ count: want, withCode: true });
    if (beforeIndex != null) rows = rows.filter(r => r.index <= beforeIndex);  // treat an older point as "latest"
    lastUser = rows.map(r => r.kind).lastIndexOf('user');
    if (lastUser !== -1 || rows.length < want) break;
  }
  let reply = rows.slice(lastUser + 1).filter(r => r.kind === 'bot');
  let note = 'reply to your last message';
  if (!reply.length) {
    // No answer to the last message yet: fall back to the most recent bot reply.
    const lastBot = rows.map(r => r.kind).lastIndexOf('bot');
    if (lastBot === -1) throw new Error('No bot reply found in the loaded history.');
    const prevUser = rows.slice(0, lastBot).map(r => r.kind).lastIndexOf('user');
    reply = rows.slice(prevUser + 1, lastBot + 1).filter(r => r.kind === 'bot');
    note = 'your last message has no reply yet; saved the most recent bot reply before it';
  }
  fs.mkdirSync(destDir, { recursive: true });
  const used = new Set(), files = [];
  let n = 0;
  for (const r of reply) for (const b of r.code || []) {
    n++;
    const m = b.hint.match(/[\w.\-\/\\]*[\w\-]\.[A-Za-z0-9]{1,10}\b/g);
    let name = m ? m[m.length - 1].replace(/\\/g, '/').replace(/^\.\//, '') : '';
    // Keep a relative folder path ("FILE: src/a.c" -> src/a.c) unless asked not to; never allow escaping destDir.
    if (!keepPaths || name.split('/').includes('..') || /^([a-z]:|\/)/i.test(name)) name = path.basename(name);
    if (!name || used.has(name.toLowerCase())) name = `block-${String(n).padStart(2, '0')}.${EXT[b.lang.toLowerCase()] || b.lang.toLowerCase() || 'txt'}`;
    used.add(name.toLowerCase());
    const dest = path.join(destDir, ...name.split('/'));
    if (!path.resolve(dest).startsWith(path.resolve(destDir) + path.sep)) throw new Error(`Refusing to write outside dest_dir: ${name}`);
    fs.mkdirSync(path.dirname(dest), { recursive: true });
    fs.writeFileSync(dest, b.code);
    files.push({ file: dest, lang: b.lang, bytes: Buffer.byteLength(b.code), hint: b.hint });
  }
  const full = reply.map(r => r.text).join('\n\n');
  fs.writeFileSync(path.join(destDir, 'reply.md'), full);
  return { bot: (await page(`return G.status();`)).bot, note, reply_file: path.join(destDir, 'reply.md'), reply_chars: full.length, files, first_index: reply[0].index, last_index: reply[reply.length - 1].index };
}

// ---------- pictures in a reply ----------

/** The bot rows of the latest reply (after the last user message), as saveReply finds them -> their indexes. */
async function latestReplyIndexes(beforeIndex = null) {
  let rows = [], lastUser = -1;
  for (let want = 30; want <= 480; want *= 2) {
    rows = await collectRows({ count: want });
    if (beforeIndex != null) rows = rows.filter(r => r.index <= beforeIndex);
    lastUser = rows.map(r => r.kind).lastIndexOf('user');
    if (lastUser !== -1 || rows.length < want) break;
  }
  return rows.slice(lastUser + 1).filter(r => r.kind === 'bot').map(r => r.index);
}

/** Page-side: the pictures in reply rows `idx` - only images inside the reply body, at least 256 px wide (no avatars,
 *  no icons). Grok Bot shows a made picture as an attachment preview (img.sand-attachment__image, src sand-media://). */
const REPLY_IMAGES = idx => `G.scrollBottom(); await new Promise(r => setTimeout(r, 300));
  return ${JSON.stringify(idx)}.flatMap(i => {
    const row = document.querySelector('.sand-transcript-row[data-index="' + i + '"]');
    if (!row) return [];
    return [...row.querySelectorAll('img')]
      .filter(im => !im.closest('[class*="avatar"], [class*="icon"], .sand-row-author') && im.naturalWidth >= 256)
      .map((im, k) => ({ row: i, k, src: im.src, width: im.naturalWidth, height: im.naturalHeight, alt: im.alt || '' }));
  });`;

// owner 2026-12-15 (ImageBot makes clips too, per Grok Bot): the clips of a reply - <video> elements (src, currentSrc or
// <source>) and links to an .mp4 - each with the row it sits in.
export const REPLY_VIDEOS = idx => `G.scrollBottom(); await new Promise(r => setTimeout(r, 300));
  return ${JSON.stringify(idx)}.flatMap(i => {
    const row = document.querySelector('.sand-transcript-row[data-index="' + i + '"]');
    if (!row) return [];
    const vids = [...row.querySelectorAll('video')].map(v => v.currentSrc || v.src || v.querySelector('source')?.src || '')
      .filter(Boolean);
    const links = [...row.querySelectorAll('a[href]')].map(a => a.href).filter(h => /\\.mp4(\\?|#|$)/i.test(h) && !/drive\\.google/i.test(h));   // doubled: this text is a template string
    return [...new Set([...vids, ...links])].map((src, k) => ({ row: i, k, src }));
  });`;

/** The clips in the latest reply (metadata only). */
export async function replyVideos({ bot, beforeIndex = null } = {}) {
  if (bot) await selectBot(bot);
  const idx = await latestReplyIndexes(beforeIndex);
  return idx.length ? page(REPLY_VIDEOS(idx)) : [];
}

/** An MP4 / MOV / WebM file by its first bytes. */
export function videoExt(buf) {
  if (buf.length > 12 && buf.toString('ascii', 4, 8) === 'ftyp') return buf.toString('ascii', 8, 10) === 'qt' ? 'mov' : 'mp4';
  if (buf.length > 4 && buf[0] === 0x1a && buf[1] === 0x45 && buf[2] === 0xdf && buf[3] === 0xa3) return 'webm';
  return null;
}

/** Save the clips of the latest bot reply into destDir -> [{file, bytes}]. In-page fetch first, then the loaded resource
 *  over CDP (Grok Bot's sand-media:// refuses fetch). Clips under 20 kB or not a video file are skipped. */
export async function saveVideos(destDir, { bot, beforeIndex = null } = {}) {
  const fs = await import('node:fs');
  if (!path.isAbsolute(destDir)) throw new Error(`dest_dir must be absolute: ${destDir}`);
  const vids = await replyVideos({ bot, beforeIndex });
  const out = [];
  for (const v of vids) {
    let buf = null;
    const b64 = await page(`try {
        const r = await fetch(${JSON.stringify(v.src)}); if (!r.ok) return null;
        const b = new Uint8Array(await r.arrayBuffer()); let s = '';
        for (let i = 0; i < b.length; i += 32768) s += String.fromCharCode.apply(null, b.subarray(i, i + 32768));
        window.__clip = btoa(s); return window.__clip.length;
      } catch (e) { return null; }`);
    if (b64) {   // read back in 1 MB slices: one multi-MB CDP reply can be lost (Factory's STAGE hang, 2026-12-15)
      let s = '';
      for (let i = 0; i < b64; i += 1 << 20) s += await page(`return window.__clip.slice(${i}, ${i + (1 << 20)});`);
      await page('delete window.__clip; return true;');
      if (s.length === b64) buf = Buffer.from(s, 'base64');
    }
    if (!buf) {
      try {
        await call('Page.enable');
        const frameId = (await call('Page.getFrameTree')).frameTree.frame.id;
        const r = await call('Page.getResourceContent', { frameId, url: v.src });
        if (r?.content) buf = Buffer.from(r.content, r.base64Encoded ? 'base64' : 'binary');
      } catch {}
    }
    if (!buf) buf = await clipFromNetwork(v.src);
    if (!buf || buf.length < 20000) continue;
    const ext = videoExt(buf);
    if (!ext) continue;
    fs.mkdirSync(destDir, { recursive: true });
    let file = path.join(destDir, `clip-${v.row}-${v.k + 1}.${ext}`);
    for (let n = 2; fs.existsSync(file); n++) file = path.join(destDir, `clip-${v.row}-${v.k + 1}-${n}.${ext}`);
    fs.writeFileSync(file, buf);
    out.push({ file, bytes: buf.length });
  }
  return out;
}

/** 2026-12-16 real test: sand-media:// refuses fetch and a <video> is no page resource, so neither route above saves a clip.
 *  Load the clip in a hidden <video> while the Network domain watches, then read the response body. A 206 counts only when
 *  it holds the whole file (Content-Range total = body length). -> Buffer or null. */
export async function clipFromNetwork(src, waitMs = 15000) {
  const seen = new Map();
  const hook = d => {
    if (d.method === 'Network.responseReceived' && d.params.response.url === src) seen.set(d.params.requestId, d.params.response);
    if (d.method === 'Network.loadingFinished' && seen.has(d.params.requestId)) seen.get(d.params.requestId).finished = true;
  };
  hooks.add(hook);
  try {
    await call('Network.enable', { maxResourceBufferSize: 200e6, maxTotalBufferSize: 400e6 });
    await page(`const v = document.createElement('video'); v.preload = 'auto'; v.muted = true; v.style.display = 'none';
      v.src = ${JSON.stringify(src)}; document.body.appendChild(v); v.load(); window.__clipVid = v; return true;`);
    for (let t = 0; t < waitMs / 250 && ![...seen.values()].some(r => r.finished); t++) await new Promise(r => setTimeout(r, 250));
    for (const [rid, resp] of seen) {
      if (!resp.finished) continue;
      const b = await call('Network.getResponseBody', { requestId: rid }).catch(() => null);
      if (!b?.body) continue;
      const buf = Buffer.from(b.body, b.base64Encoded ? 'base64' : 'utf8');
      const h = Object.fromEntries(Object.entries(resp.headers || {}).map(([k, v]) => [k.toLowerCase(), String(v)]));
      const total = (h['content-range'] || '').split('/')[1];
      if (resp.status === 206 && total && total !== '*' && Number(total) !== buf.length) continue;   // only part of the file
      if (videoExt(buf)) return buf;
    }
    return null;
  } catch { return null; }
  finally {
    hooks.delete(hook);
    await page('window.__clipVid && window.__clipVid.remove(); delete window.__clipVid; return true;').catch(() => {});
    await call('Network.disable').catch(() => {});
  }
}

/** Metadata of the pictures in the latest reply, without saving anything (cheap; for polling). */
export async function replyImages({ bot, beforeIndex = null } = {}) {
  if (bot) await selectBot(bot);
  const idx = await latestReplyIndexes(beforeIndex);
  return idx.length ? page(REPLY_IMAGES(idx)) : [];
}

const MAGIC = [[[0xff, 0xd8, 0xff], 'jpg'], [[0x89, 0x50, 0x4e, 0x47], 'png'], [[0x47, 0x49, 0x46], 'gif']];
export function imageExt(buf) {
  for (const [sig, ext] of MAGIC) if (sig.every((b, i) => buf[i] === b)) return ext;
  if (buf.length > 12 && buf.toString('ascii', 0, 4) === 'RIFF' && buf.toString('ascii', 8, 12) === 'WEBP') return 'webp';
  return null;
}

/** The bytes of one reply picture. In the page first (fetch(img.src) -> arrayBuffer -> base64: blob:, data:, file:,
 *  http). Grok Bot's own sand-media:// scheme refuses fetch and taints a canvas, so then open the picture full screen
 *  (the viewer loads the ORIGINAL, e.g. 1280x720, where the preview is 900 px wide) and read that loaded resource over
 *  CDP (Page.getResourceContent); the preview's own resource is the last resort. */
async function imageBytes(img) {
  const b64 = await page(`try {
      const r = await fetch(${JSON.stringify(img.src)}); if (!r.ok) return null;
      const b = new Uint8Array(await r.arrayBuffer()); let s = '';
      for (let i = 0; i < b.length; i += 32768) s += String.fromCharCode.apply(null, b.subarray(i, i + 32768));
      return btoa(s);
    } catch (e) { return null; }`);
  if (b64) return { buf: Buffer.from(b64, 'base64'), width: img.width, height: img.height };
  await call('Page.enable');
  const frameId = (await call('Page.getFrameTree')).frameTree.frame.id;
  const resource = async url => {
    try {
      const r = await call('Page.getResourceContent', { frameId, url });
      return r?.content ? Buffer.from(r.content, r.base64Encoded ? 'base64' : 'binary') : null;
    } catch { return null; }
  };
  const viewer = await page(`
    const row = document.querySelector('.sand-transcript-row[data-index="${img.row}"]');
    const im = row && [...row.querySelectorAll('img')].find(x => x.src === ${JSON.stringify(img.src)});
    const btn = im && im.closest('button');
    if (!btn) return null;
    btn.click();
    for (let t = 0; t < 40; t++) {
      const v = document.querySelector('img.sand-media-viewer__image');
      if (v && v.complete && v.naturalWidth) return { src: v.src, width: v.naturalWidth, height: v.naturalHeight };
      await new Promise(r => setTimeout(r, 150));
    }
    return null;`);
  let got = null;
  try {
    if (viewer) {
      const buf = await resource(viewer.src);
      if (buf) got = { buf, width: viewer.width, height: viewer.height };
    }
  } finally {
    if (viewer) await page(`
      document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
      for (let t = 0; t < 10 && document.querySelector('img.sand-media-viewer__image'); t++) await new Promise(r => setTimeout(r, 150));
      const v = document.querySelector('img.sand-media-viewer__image');
      const box = v && (v.closest('[role=dialog]') || document);
      const close = box && [...box.querySelectorAll('button')].find(b => /close/i.test(b.getAttribute('aria-label') || ''));
      if (close) close.click();
      return true;`).catch(() => {});
  }
  if (got) return got;
  const buf = await resource(img.src);
  return buf ? { buf, width: img.width, height: img.height } : null;
}

/**
 * Save the pictures of the latest bot reply (every bot row after the last user message) into destDir, each under a
 * unique name -> [{file, bytes, width, height}]. Only pictures inside the reply body, at least 256 px wide.
 */
export async function saveImages(destDir, { bot, beforeIndex = null } = {}) {
  const fs = await import('node:fs');
  if (!path.isAbsolute(destDir)) throw new Error(`dest_dir must be absolute: ${destDir}`);
  const imgs = await replyImages({ bot, beforeIndex });
  const out = [];
  for (const img of imgs) {
    const got = await imageBytes(img);
    if (!got || got.buf.length < 1000) continue;
    const ext = imageExt(got.buf) || 'bin';
    fs.mkdirSync(destDir, { recursive: true });
    let file = path.join(destDir, `image-${img.row}-${img.k + 1}.${ext}`);
    for (let n = 2; fs.existsSync(file); n++) file = path.join(destDir, `image-${img.row}-${img.k + 1}-${n}.${ext}`);
    fs.writeFileSync(file, got.buf);
    out.push({ file, bytes: got.buf.length, width: got.width, height: got.height });
  }
  return out;
}
