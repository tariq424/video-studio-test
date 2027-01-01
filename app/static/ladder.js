/* The visual ladder of one beat (owner, 2026-12-01), shared by the job page and the beat window:
 *   Failed: <rung>, <rung>, ...          red; hover a rung for its reason, click it for the full details
 *   Skipped: <rung>, ...                 grey (switched off, not needed)
 *   ✓ Fired: Beat 2 · Source: Flow batch picture · picture s1_2      green; click for the full details
 * Every picture in the beat gets these lines. A camera-move sub-shot belongs to the picture it was cut from. */
(function () {
  const RUNG = { source: 'Source clip', stock: 'Stock footage', flow_batch: 'Flow batch picture', meta_chain: 'Meta', ai_image: 'AI image',
    chatgpt_chain: 'ChatGPT', unreal: 'Unreal Engine', blender: 'STAGE scene', video: 'AI video', cloud: 'Cloud video', marble: 'Marble 3D world',
    local_i2v_own_frame: 'Own frame, animated', wangp: 'WanGP', static_image: 'Still image', studio3d: '3D studio', physics: 'Physics',
    motion: 'Motion graphics', hyperframes: 'HyperFrames', threejs: 'three.js', illustration: 'Illustration', card: 'Headline card',
    chart: 'Chart', flow: 'Google Flow', koda: 'Koda (late clip)' };
  const nice = (r) => RUNG[r] || String(r || 'picture').replace(/_/g, ' ');
  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
  const short = (s, n = 140) => { s = String(s || '').replace(/\s+/g, ' ').trim(); return s.length > n ? s.slice(0, n - 1) + '…' : s; };
  const css = `
.lad2-slot{margin:4px 0 6px}
.lad2-fail{color:#c0392b}.lad2-skip{color:#8a8f98;font-size:12px}.lad2-ok{color:#1e8449;font-weight:600}
.lad2-l{position:relative;cursor:pointer;color:inherit;text-decoration:underline dotted;text-underline-offset:3px}
.lad2-l:hover::after{content:attr(data-tip);position:absolute;left:0;bottom:calc(100% + 6px);z-index:50;width:max-content;max-width:420px;
  white-space:normal;background:#1f2430;color:#fff;font-weight:400;font-size:12px;line-height:1.35;padding:7px 9px;border-radius:7px;
  box-shadow:0 6px 18px rgba(0,0,0,.25);pointer-events:none}
.lad2-l:hover::before{content:'';position:absolute;left:12px;bottom:calc(100% + 1px);border:5px solid transparent;border-top-color:#1f2430;z-index:50}
.lad2-det{margin:4px 0 0 14px;padding:7px 10px;border-left:3px solid #c9ced6;background:#f6f7f9;font-size:12px;white-space:pre-wrap;color:#2b2f36}
.lad2-det b{font-weight:700}`;
  if (!document.getElementById('lad2-css')) { const st = document.createElement('style'); st.id = 'lad2-css'; st.textContent = css; document.head.appendChild(st); }

  const store = {};   // id -> full details, for clicks
  let nextId = 0;
  const link = (cls, label, tip, full) => {
    const id = 'l' + (nextId++); store[id] = full;
    return `<a class="lad2-l ${cls}" data-tip="${esc(tip)}" onclick="ladDetail(this,'${id}');return false" href="#">${esc(label)}</a>`;
  };
  window.ladDetail = (el, id) => {
    const slot = el.closest('.lad2-slot'); if (!slot) return;
    let box = slot.querySelector('.lad2-det');
    if (!box) { box = document.createElement('div'); box.className = 'lad2-det'; slot.appendChild(box); }
    if (box.dataset.id === id && !box.hidden) { box.hidden = true; return; }
    box.dataset.id = id; box.hidden = false; box.innerHTML = store[id] || '';
  };
  const reason = (why) => { const m = String(why || '').match(/^(failed|skipped|replaced):\s*(.*)$/s); return m ? [m[1], m[2]] : ['failed', String(why || '')]; };

  window.ladderHtml = (b) => {
    if (!b) return '<div class="mut">Scrub to a beat to see its visual ladder.</div>';
    const L = b.ladder || [];
    const beatN = b.n || (String(b.label || '').match(/^Beat (\d+)/) || [])[1] || '';
    if (!L.length) return '<div class="mut">No ladder record for this beat.</div>';
    return L.map((sl) => {
      const fails = [], skips = [], repl = [];
      for (const f of sl.failed || []) {
        const [r, why, full] = f; const [st, txt] = reason(why); const [, fullTxt] = reason(full || why);
        const det = `<b>${esc(nice(r))}</b> — ${st}\n${esc(fullTxt || txt)}`;
        (st === 'skipped' ? skips : st === 'replaced' ? repl : fails).push(link('', nice(r) || 'note', short(txt), det));
      }
      const pic = b.pic || sl.slot || '';
      let fired;
      if (sl.used) {
        // owner 2026-12-05 screenshot: "Source: {'rung': 'source', 'status': 'fired', 'reason': ...}" - a result record came
        // through as text; show its rung and reason instead
        if (typeof sl.used === 'object') sl = { ...sl, rung: sl.rung || sl.used.rung, used: sl.used.reason || sl.used.rung || '' };
        else { const m = String(sl.used).match(/^\{\s*'rung':\s*'([^']*)'.*?'reason':\s*'([^']*)'/s);
               if (m) sl = { ...sl, rung: sl.rung || m[1], used: m[2] }; }
        // owner 2027-01-01: the exact maker, not just the rung ("AI image" -> "AI image (Cloudflare FLUX)")
        const how = (sl.rung ? nice(sl.rung) : String(sl.used).replace(/^[\w_]+:\s*/, '')) + (sl.provider && !String(sl.rung ? nice(sl.rung) : '').toLowerCase().includes(String(sl.provider).toLowerCase()) ? ' (' + sl.provider + ')' : '');
        const tip = short(String(sl.used).replace(/^[\w_]+:\s*/, ''), 200);
        const det = `<b>${esc(sl.rung ? nice(sl.rung) : 'Picture')}</b> — fired\n${esc(sl.used_full || sl.used)}`;
        fired = `<div class="lad2-ok">✓ ${sl.rung ? 'Fired' : 'Used'}: ${beatN ? 'Beat ' + esc(beatN) + ' · ' : ''}Source: ${link('', how, tip, det)}${pic ? ' · picture ' + esc(String(pic).replace(/^#/, '')) : ''}</div>`;
      } else fired = `<div class="lad2-fail"><b>Nothing fired</b>${pic ? ' · picture ' + esc(pic) : ''}</div>`;
      return `<div class="lad2-slot">${fails.length ? `<div class="lad2-fail">✗ Failed: ${fails.join(', ')}</div>` : ''}${skips.length ? `<div class="lad2-skip">– Skipped: ${skips.join(', ')}</div>` : ''}${repl.length ? `<div class="lad2-skip">↺ Replaced: ${repl.join(', ')}</div>` : ''}${fired}</div>`;
    }).join('');
  };
})();
