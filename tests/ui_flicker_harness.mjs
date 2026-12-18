/** Minimal DOM + vsMorph helpers from index.html (offline flicker regression). */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const html = fs.readFileSync(path.join(root, 'app/static/index.html'), 'utf8');
const sliceFns = (start, end) => {
  const i = html.indexOf(start);
  const j = html.indexOf(end, i);
  if (i < 0 || j < 0) throw new Error(`missing ${start}`);
  return html.slice(i, j);
};

const js = [
  `function esc(s){return String(s||'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]))}`,
  sliceFns('function hk(x)', 'function tq(c)'),
  `function jt(x){return x.title||x.id||'t'}`,
  "let sel='job1',stages=[],editing=false;",
  sliceFns('const STAGE_NAME', 'function outputsHtml'),
  `function waitText(){return ''}
function vlen(){return ''}
function statusText(s){return s.status==='running'?'Working: '+s.stage:s.status}
function outputsHtml(s){const p=s.prog||{};return '<div data-testid="job-outputs">Beat '+p.n+' of '+p.of+'</div>'}
function fmt(x){return Math.floor(x/60)+':'+String(x%60).padStart(2,'0')}`,
  sliceFns('function detailMetaKey(s)', 'function afterDetailRender'),
  "let lastDetailMeta='',lastLogSig='',lastJobsSig='',lastWaitSig='',lastArchSig='';",
].join('\n');

class TNode {
  constructor(type, tag) {
    this.nodeType = type;
    this.tagName = tag ? tag.toUpperCase() : '';
    this.id = '';
    this.className = '';
    this.childNodes = [];
    this.parentNode = null;
    this.attrMap = {};
    this.dataset = {};
    this._text = '';
    this.scrollTop = 0;
    this.scrollHeight = 200;
    this.clientHeight = 80;
    this._html = '';
    if (type === 1) {
      this.style = {};
      this.readyState = 4;
      this.paused = true;
      this.currentTime = 3.5;
    }
  }
  get firstChild() { return this.childNodes[0] || null; }
  get children() { return this.childNodes.filter((c) => c.nodeType === 1); }
  get nextSibling() {
    if (!this.parentNode) return null;
    const i = this.parentNode.childNodes.indexOf(this);
    return this.parentNode.childNodes[i + 1] || null;
  }
  setAttribute(n, v) {
    this.attrMap[n] = v;
    if (n === 'id') this.id = v;
    if (n === 'class') this.className = v;
    if (n.startsWith('data-')) {
      const k = n.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
      this.dataset[k] = v;
    }
  }
  getAttribute(n) { return this.attrMap[n] ?? null; }
  get attributes() {
    const self = this;
    return {
      *[Symbol.iterator]() {
        for (const [name, value] of Object.entries(self.attrMap)) yield { name, value };
      },
    };
  }
  appendChild(c) { c.parentNode = this; this.childNodes.push(c); return c; }
  append(...nodes) { nodes.forEach((n) => this.appendChild(n)); return this; }
  insertBefore(nn, ref) {
    const i = ref ? this.childNodes.indexOf(ref) : 0;
    nn.parentNode = this;
    this.childNodes.splice(i < 0 ? 0 : i, 0, nn);
    return nn;
  }
  removeChild(c) {
    const i = this.childNodes.indexOf(c);
    if (i >= 0) this.childNodes.splice(i, 1);
    c.parentNode = null;
    return c;
  }
  _walk(fn) {
    for (const c of this.childNodes) { const r = fn(c); if (r) return r; if (c._walk) { const d = c._walk(fn); if (d) return d; } }
    return null;
  }
  querySelector(q) {
    const m = q.match(/^([a-z0-9]+)#([a-z0-9_-]+)$/i);
    if (m) {
      const tag = m[1].toUpperCase(), id = m[2];
      return this._walk((n) => (n.tagName === tag && n.id === id ? n : null));
    }
    if (q.startsWith('#')) return this._walk((n) => (n.id === q.slice(1) ? n : null));
    if (q.includes('player-below')) return this._walk((n) => (n.attrMap?.['data-testid'] === 'player-below' ? n : null));
    if (q.includes('job-status')) return this._walk((n) => (n.attrMap?.['data-testid'] === 'job-status' ? n : null));
    if (q === 'h2') return this._walk((n) => (n.tagName === 'H2' ? n : null));
    if (q === '.stages') return this._walk((n) => (n.className === 'stages' ? n : null));
    return null;
  }
  querySelectorAll() { return []; }
  contains() { return false; }
  get textContent() {
    if (this.nodeType === 3) return this._text;
    return this.childNodes.map((c) => c.textContent).join('');
  }
  set textContent(v) {
    if (this.nodeType === 3) { this._text = v; return; }
    this.childNodes = [];
    if (v) this.appendChild(new TNode(3, null)._withText(v));
  }
  _withText(v) { this._text = v; return this; }
  get innerHTML() { return this._html; }
  set innerHTML(v) {
    this._innerWrites = (this._innerWrites || 0) + 1;
    this._html = v;
    this.childNodes = [];
    parseFrag(this, v);
  }
  get hidden() { return !!this.attrMap.hidden; }
  set hidden(v) { if (v) this.setAttribute('hidden', ''); else delete this.attrMap.hidden; }
  cloneNode() {
    const d = new TNode(1, 'div');
    d.innerHTML = this._html;
    return d;
  }
  play() { this.paused = false; return Promise.resolve(); }
}

function parseFrag(parent, markup) {
  const parts = markup.split(/(<[^>]+>)/g).filter(Boolean);
  const stack = [parent];
  for (const part of parts) {
    if (!part.startsWith('<')) {
      const t = new TNode(3);
      t._text = part;
      stack[stack.length - 1].appendChild(t);
      continue;
    }
    if (part.startsWith('</')) { stack.pop(); continue; }
    const self = /\/>$/.test(part) || /^<(br|hr|img|input|meta|link)/i.test(part);
    const name = part.match(/^<\s*([a-z0-9]+)/i)?.[1] || 'div';
    const el = new TNode(1, name);
    for (const [, an, av] of part.matchAll(/\s([a-z0-9:_-]+)="([^"]*)"/gi)) el.setAttribute(an, av);
    stack[stack.length - 1].appendChild(el);
    if (!self) stack.push(el);
  }
}

const doc = {
  _els: {},
  getElementById(id) { return this._els[id]; },
  createElement(tag) { return new TNode(1, tag); },
  createTextNode(t) { const n = new TNode(3); n.textContent = t; return n; },
  createRange() { return { setStart() {}, setEnd() {} }; },
  activeElement: null,
};
globalThis.JOBS_LAST = [{ id: 'job1', title: 'T' }];
for (const id of ['detail', 'sdoc', 'jobs', 'jwaitbody', 'jarchbody', 'jplaybody', 'jplay', 'jplayt']) {
  const el = new TNode(1, 'div');
  el.id = id;
  doc._els[id] = el;
}

globalThis.window = globalThis;
globalThis.document = doc;
globalThis.Node = { ELEMENT_NODE: 1, TEXT_NODE: 3 };
const win = {
  getSelection: () => ({ rangeCount: 0, isCollapsed: true, removeAllRanges() {}, addRange() {} }),
};
const boot = new Function(
  'document',
  'window',
  js +
    "\nconst $=id=>{const direct=document.getElementById(id);if(direct)return direct;for(const r of Object.values(document._els)){const h=r._walk&&r._walk(n=>n.id===id?n:null);if(h)return h}return null};" +
    'return {buildActiveDetailHtml,vsMorph,vsSyncLog,vsUpdateVideo,vsCopyAttrs,hk,$,movePlayerBelow,samePlayerBelow};',
);
const api = boot(doc, win);
const { buildActiveDetailHtml, vsMorph, vsSyncLog, vsUpdateVideo, vsCopyAttrs, $, hk, movePlayerBelow, samePlayerBelow } = api;

function assert(c, m) {
  if (!c) { console.error('FAIL', m); process.exit(1); }
}

function jobState(extra = {}) {
  return Object.assign({
    status: 'running', stage: 'short_render', mode: 'short', minutes: 0, short_secs: 175,
    done: ['transcript', 'script', 'short_script'], short_summary: true, plan_summary: false,
    log: ['line1', 'line2'], prog: { n: 3, of: 11, stage: 'short_render', out: 'short' },
  }, extra);
}

const s0 = jobState();
const h0 = buildActiveDetailHtml(s0, s0.done);
const detail = $('detail');
detail.innerHTML = h0;
detail.dataset.jobId = 'job1';
delete detail.dataset.vsSig;
vsMorph(detail, h0);
const h2 = detail.querySelector('h2');

const innerSpy = { n: 0 };
const desc = Object.getOwnPropertyDescriptor(TNode.prototype, 'innerHTML');
Object.defineProperty(TNode.prototype, 'innerHTML', {
  get: desc.get,
  set(v) { innerSpy.n++; desc.set.call(this, v); },
});

assert(vsMorph(detail, h0) === false, 'unchanged detail');
assert(vsMorph(detail, h0) === false, 'second unchanged poll');
assert(h2 === detail.querySelector('h2'), 'h2 identity');
assert(innerSpy.n === 0, 'no innerHTML writes on unchanged');

const h1b = buildActiveDetailHtml(jobState({ prog: { n: 4, of: 11, stage: 'short_render', out: 'short' } }), s0.done);
assert(vsMorph(detail, h1b) === true, 'progress morph');
assert(h2 === detail.querySelector('h2'), 'h2 after progress');
assert(hk(h0) !== hk(h1b), 'progress changes detail signature');

const pre = detail.querySelector('#log');
pre.dataset.lines = '2';
pre.textContent = 'line1\nline2';
vsSyncLog(pre, ['line1', 'line2', 'line3']);
assert(pre.textContent.includes('line3') && pre.dataset.lines === '3', 'log append');

const vA = new TNode(1, 'video'); vA.setAttribute('src', '/f/x.mp4?v=1'); vA.paused = false;
const vB = new TNode(1, 'video'); vB.setAttribute('src', '/f/x.mp4?v=1');
vsUpdateVideo(vA, vB);
assert(vA.getAttribute('src').includes('x.mp4'), 'video unchanged src');

const jobs = $('jobs');
const jr = `<div class="job st-run" onclick="selectJob('job1')"><b>T</b></div>`;
vsMorph(jobs, jr);
const row = jobs.childNodes[0];
assert(vsMorph(jobs, jr) === false && jobs.childNodes[0] === row, 'jobs list stable');

const jw = $('jwaitbody');
const wb = `<div class="job" onclick="selectJob('w1')"><b>W</b></div>`;
vsMorph(jw, wb);
const wrow = jw.childNodes[0];
assert(vsMorph(jw, wb) === false && jw.childNodes[0] === wrow, 'wait body stable');

const vVid = new TNode(1, 'video');
vVid.setAttribute('src', '/f/x.mp4');
const vTpl = new TNode(1, 'video');
vTpl.setAttribute('src', '/f/x.mp4?v=2');
vTpl.setAttribute('class', 'x');
vsCopyAttrs(vVid, vTpl);
assert(!vVid.attrMap.class, 'vsCopyAttrs skips video');

const sOut = jobState({ short_output: 'output/short_foo.mp4' });
const hOut = buildActiveDetailHtml(sOut, sOut.done);
detail.innerHTML = hOut;
detail.dataset.jobId = 'job1';
delete detail.dataset.vsSig;
vsMorph(detail, hOut);
movePlayerBelow(sOut);
const vidNode = $('jplaybody').querySelector('video#ov');
assert(vidNode, 'player moved below');
assert(samePlayerBelow(sOut), 'samePlayerBelow after move');

const sProg = jobState({
  short_output: 'output/short_foo.mp4',
  prog: { n: 4, of: 11, stage: 'short_render', out: 'short' },
});
const hProg = buildActiveDetailHtml(sProg, sProg.done);
vsMorph(detail, hProg);
movePlayerBelow(sProg);
assert($('jplaybody').querySelector('video#ov') === vidNode, 'same video node after progress');

const jbWrites = { n: 0 };
const jb = $('jplaybody');
const jbDesc = Object.getOwnPropertyDescriptor(TNode.prototype, 'innerHTML');
Object.defineProperty(jb, 'innerHTML', {
  get: jbDesc.get,
  set(v) { jbWrites.n++; jbDesc.set.call(this, v); },
});
vsMorph(detail, buildActiveDetailHtml(sProg, sProg.done));
movePlayerBelow(sProg);
assert(jbWrites.n === 0, 'progress poll does not clear jplaybody');

console.log('ui_flicker_harness: ok');