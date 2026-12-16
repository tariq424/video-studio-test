#!/usr/bin/env node
// imagebot_request.mjs - Video Studio's OWN ImageBot client (owner 2026-12-15: each codebase has its own, nothing
// shared, so it is clear which repo has what). Started from the grok-bridge's CLI (commit 2c34f62); it drives Grok Bot
// through ./grok_cdp.mjs in this folder, never through the bridge.
//
//   node imagebot_request.mjs --prompt-file <utf-8 .txt> [--wait 170] [--file <seed picture>] [--out-dir <folder>] [--video]
//   --video: ask for a short MP4 clip (Grok Imagine; the seed picture is its first frame) instead of a still
//   import { run } from './imagebot_request.mjs'; await run({ prompt, wait, seedFile, outDir })
//
// Prints ONE line of JSON: {ok, path, files, reply, sent, reason, seconds, secs}  (sent = the exact prompt ImageBot got)
//   ok    true only when the reply carries a picture and it was saved to this PC
//   path  the first saved picture: F:\ImageBot\studio\<run-id>\image-<row>-<n>.<ext> (G:\ImageBot\studio without F:)
//
// Fully unattended (owner, 2026-12-15): ImageBot is told to ATTACH the picture to its reply instead of copying it to the
// PC (each copy needed an "Allow once" click); saveImages() in grok_cdp.mjs pulls the attachment out of the chat.
// The prompt is read ONLY from a UTF-8 file (or run({prompt})), never from argv: Windows quoting breaks on hyphens,
// quotes, newlines and & | < >.
// Never restarts Grok Bot: when its debug port is not answering it returns ok:false at once (and grok_cdp.mjs
// itself has no restart).
// One request at a time across processes AND apps: F:\ImageBot\.imagebot.lock (Grok Bot is one window; Video Factory
// honours the same file), created exclusively ('wx', PID inside), stale after 10 min.
// Busy -> ok:false at once (one 1.5 s retry at most); a beat never queues.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
export const BASE = process.env.IMAGEBOT_BASE || (fs.existsSync('F:\\') ? 'F:\\ImageBot' : 'G:\\ImageBot');
// Video Studio's pictures go to their own folder; the lock stays at the base: Grok Bot is one app window for every caller
export const ROOT = process.env.IMAGEBOT_DIR || path.join(BASE, 'studio');
export const LOCK = process.env.IMAGEBOT_LOCK || path.join(BASE, '.imagebot.lock');
const PORT = Number(process.env.GROK_CDP_PORT || 9333);
const LOCK_STALE_MS = 10 * 60 * 1000;
export const ATTACH_LINE = 'Attach the image to your reply. Do not copy it to the PC.';
export const ATTACH_CLIP = 'Attach the MP4 to your reply. Do not copy it to the PC.';
const sleep = ms => new Promise(r => setTimeout(r, ms));

/** The prompt as sent: the caller's text, then the attach instruction (once). */
export function withAttach(prompt, video = false) {
  const p = String(prompt || '').trim(), line = video ? ATTACH_CLIP : ATTACH_LINE;
  return p.includes(line) ? p : `${p}\n\n${line}`;
}

export function runId(now = new Date()) {
  const z = n => String(n).padStart(2, '0');
  return `${now.getFullYear()}${z(now.getMonth() + 1)}${z(now.getDate())}_${z(now.getHours())}${z(now.getMinutes())}` +
    `${z(now.getSeconds())}_${process.pid}`;
}

export function alive(pidText) {
  const pid = parseInt(String(pidText || '').trim(), 10);
  if (!pid) return true;   // unreadable: let the age rule decide
  try { process.kill(pid, 0); return true; } catch (e) { return e.code === 'EPERM'; }
}

/** Keep our own lock fresh while a long request (a clip) is waited on, so the 10-min stale rule only frees dead holders. */
function touchOwnLock(lock) {
  try { if (fs.readFileSync(lock, 'utf8').trim() === String(process.pid)) { const t = new Date(); fs.utimesSync(lock, t, t); } } catch {}
}

async function takeLock(lock, deadline) {
  for (;;) {
    try {
      fs.mkdirSync(path.dirname(lock), { recursive: true });
      const fd = fs.openSync(lock, 'wx'); fs.writeSync(fd, String(process.pid)); fs.closeSync(fd);
      return true;
    } catch {
      // stale: untouched for 10 min (a live holder touches it every poll), or its holder process is gone
      try { if (Date.now() - fs.statSync(lock).mtimeMs > LOCK_STALE_MS || !alive(fs.readFileSync(lock, 'utf8'))) { fs.rmSync(lock, { force: true }); continue; } } catch {}
      if (Date.now() >= deadline) return false;
      await sleep(500);
    }
  }
}

/**
 * One picture from ImageBot -> {ok, path, files, reply, reason}. Never throws.
 * opts.grok lets a test pass a mocked bridge; opts.portCheck a mocked "is Grok Bot up".
 */
export async function run({ prompt, wait = 170, seedFile = null, outDir = null, grok = null, portCheck = null,
                            lock = LOCK, quietMs = 30000, pollMs = 3000, video = false } = {}) {
  const t0 = Date.now();
  wait = Math.max(20, Number(wait) || 170);
  if (!String(prompt || '').trim()) return { ok: false, reason: 'empty prompt' };
  const up = portCheck ? await portCheck() : await fetch(`http://127.0.0.1:${PORT}/json/version`,
    { signal: AbortSignal.timeout(2000) }).then(r => r.ok, () => false);
  if (!up) return { ok: false, reason: `Grok Bot is not reachable on its debug port ${PORT}; not restarting it` };
  if (!(await takeLock(lock, t0 + 1500))) return { ok: false, reason: 'busy: another ImageBot request is running' };
  try {
    grok = grok || await import(pathToFileURL(path.join(HERE, 'grok_cdp.mjs')).href);
    const dir = outDir || path.join(ROOT, runId());
    const text = res => (res?.messages || []).filter(m => m.kind === 'bot').map(m => m.text).join('\n').trim();
    const sent = withAttach(prompt, video);
    const files = seedFile && fs.existsSync(seedFile) ? [seedFile] : undefined;
    const r = await grok.exclusive(() => grok.sendMessage(sent, { bot: 'ImageBot', waitSeconds: wait, files }));
    const deadline = t0 + wait * 1000;
    let reply = text(r), last = reply, quietSince = Date.now();
    // The bridge calls a bot "done" whenever it pauses (e.g. after "Making it now." while Grok Imagine works), so keep
    // looking for the picture until it is there or the time is up; stop early only when ImageBot is idle and quiet.
    for (;;) {
      // video: the clip (Grok Imagine "make video"); a still alone is not the answer, keep waiting for the clip
      const imgs = await (video ? grok.replyVideos : grok.replyImages)({ bot: 'ImageBot' }).catch(() => []);
      if (imgs.length) {
        const saved = await (video ? grok.saveVideos : grok.saveImages)(dir, { bot: 'ImageBot' }).catch(e => ({ error: e }));
        if (Array.isArray(saved) && saved.length) {
          const fresh = text(await grok.waitForReply(r.afterIndex, 1500).catch(() => null)) || reply;
          return { ok: true, path: saved[0].file, files: saved, reply: fresh.slice(0, 2000), sent };
        }
      }
      if (Date.now() >= deadline) break;
      touchOwnLock(lock);
      await sleep(pollMs);
      reply = text(await grok.waitForReply(r.afterIndex, 1500).catch(() => null)) || reply;
      let st = {};
      try { st = await grok.fullStatus(); } catch {}
      if (reply !== last || st.working || st.pending_approval) { last = reply; quietSince = Date.now(); }
      else if (Date.now() - quietSince > quietMs) break;
    }
    return { ok: false, reply: reply.slice(0, 2000), sent,
             reason: Date.now() >= deadline ? `no ${video ? 'clip' : 'picture'} within ${wait} s`
               : reply ? `the reply has no ${video ? 'clip' : 'picture'}` : 'empty reply' };
  } catch (e) {
    return { ok: false, reason: `bridge: ${String(e?.message || e).slice(0, 300)}` };
  } finally {
    dropOwnLock(lock);
  }
}

/** Remove the lock only when this process holds it (never another app's). */
function dropOwnLock(lock = LOCK) {
  try { if (fs.readFileSync(lock, 'utf8').trim() === String(process.pid)) fs.rmSync(lock, { force: true }); } catch {}
}

function arg(name, dflt = null) {
  const i = process.argv.indexOf(`--${name}`);
  return i > 0 && i + 1 < process.argv.length ? process.argv[i + 1] : dflt;
}

/** The CLI: argv -> run() -> one JSON line. Exported so a project's wrapper can be the same program. */
export async function cli() {
  const t0 = Date.now();
  const print = obj => {
    const s = Math.round((Date.now() - t0) / 100) / 10;
    // written synchronously: exiting with the bridge's socket open can trip a libuv assertion after this line
    fs.writeSync(1, JSON.stringify({ ok: false, path: '', reply: '', reason: '', ...obj, seconds: s, secs: s }) + '\n');
    process.exit(0);
  };
  const wait = Math.max(20, Number(arg('wait', 170)) || 170);
  setTimeout(() => { dropOwnLock(); print({ reason: `timeout after ${wait + 10} s` }); },
             (wait + 10) * 1000).unref();
  const pf = arg('prompt-file');
  if (!pf || !fs.existsSync(pf)) return print({ reason: 'no --prompt-file' });
  const prompt = fs.readFileSync(pf, 'utf8').replace(/^\uFEFF/, '');
  print(await run({ prompt, wait, seedFile: arg('file'), outDir: arg('out-dir'), video: process.argv.includes('--video') }));
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  cli().catch(e => { fs.writeSync(1, JSON.stringify({ ok: false, reason: `crashed: ${String(e?.message || e).slice(0, 300)}` }) + '\n'); process.exit(1); });
}
