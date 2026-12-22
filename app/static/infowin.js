// infowin.js - the beat information beside a player lives in its own floating window (owner, 2026-12-21:
// "the information above the scrubber dynamically changes, the scrubber jerks up and down violently").
// The window can be moved anywhere, even to a second monitor; it stays linked to the player page (the same
// elements, the same click handlers), closes when that page closes or its player goes away, and if the owner
// closes it the information docks back on the page in a fixed-height box, so the player never jumps.
// Shared by Video Studio (index.html, beat.html) and the Newsroom player (a copy of this file).
(function () {
  const IW = (window.IW = window.IW || {});
  let w = null, cfg = null, token = Math.random().toString(36).slice(2), wasOpen = false, timer = null;
  const PREF = () => 'iw_pref_' + (cfg && cfg.name || 'info');
  const GEOM = () => 'iw_geom_' + (cfg && cfg.name || 'info');
  IW.win = () => (w && !w.closed && w.__iwToken === token) ? w : null;
  IW.doc = () => { const x = IW.win(); return x ? x.document : null; };
  IW.box = () => { const d = IW.doc(); return d ? d.getElementById('iw_box') : null; };
  IW.isOpen = () => !!IW.box();
  // look an element up on the page first, then in the floating window
  IW.byId = (id) => document.getElementById(id) || (IW.doc() ? IW.doc().getElementById(id) : null);
  IW.qsa = (sel) => { const a = [...document.querySelectorAll(sel)], d = IW.doc(); return d ? a.concat([...d.querySelectorAll(sel)]) : a; };
  IW.wanted = () => { try { return localStorage.getItem(PREF()) !== '0'; } catch (e) { return true; } };
  const setWanted = (on) => { try { localStorage.setItem(PREF(), on ? '1' : '0'); } catch (e) {} };
  IW.setTitle = (t) => { const d = IW.doc(); if (d && t && d.title !== t) d.title = t; };

  function build(x) {
    const d = x.document;
    d.open();
    d.write('<!doctype html><html><head><meta charset="utf-8"><title>Beat info</title></head><body class="iw-body">' +
      '<div id="iw_box"></div><script>setInterval(function(){try{if(!opener||opener.closed)window.close()}catch(e){window.close()}},700)<\/script></body></html>');
    d.close();
    document.querySelectorAll('style,link[rel="stylesheet"]').forEach((n) => d.head.appendChild(n.cloneNode(true)));
    const st = d.createElement('style');
    st.textContent = 'body.iw-body{margin:0;padding:10px 12px;overflow:auto}#iw_box>*{max-height:none!important}';
    d.head.appendChild(st);
    d.documentElement.className = document.documentElement.className.replace(/\bpopup\b/g, '').trim();
    // inline handlers in the moved elements (onclick="scSeek(...)", "openBeat(...)") run the page's own functions
    for (const k of Object.getOwnPropertyNames(window)) {
      try { if (typeof window[k] === 'function' && !(k in x)) x[k] = window[k]; } catch (e) {}
    }
    try { x.$ = IW.byId; } catch (e) {}
    x.__iwToken = token;
    // a minimised or squashed window is never remembered (owner 2026-12-21: the Factory's window came back as a black blob)
    const keep = () => { try { if (!x.closed && x.outerWidth >= 320 && x.outerHeight >= 240 && x.screenX > -10000 && x.screenY > -10000) localStorage.setItem(GEOM(), JSON.stringify([x.screenX, x.screenY, x.outerWidth, x.outerHeight])); } catch (e) {} };
    x.addEventListener('beforeunload', keep);
    // closing the window: hand the elements back to the page first (the editor keeps its state)
    x.addEventListener('pagehide', () => { try { if (cfg && cfg.onBeforeClose) cfg.onBeforeClose(x.document); } catch (e) {} });
    x.setInterval(keep, 2000);
  }

  // open (or re-use) the floating window; returns true when it is open. Needs a click the first time (popup blockers).
  IW.open = (fromClick) => {
    if (!cfg) return false;
    if (IW.win()) { if (fromClick) try { w.focus(); } catch (e) {} return true; }
    let g = null; try { g = JSON.parse(localStorage.getItem(GEOM()) || 'null'); } catch (e) {}
    if (!Array.isArray(g) || g.length < 4 || g[2] < 320 || g[3] < 240 || g[0] < -10000 || g[1] < -10000) g = null;   // bad size: open at the default
    const feat = g ? `left=${g[0]},top=${g[1]},width=${g[2]},height=${g[3]}` : 'width=620,height=780';
    let x = null; try { x = window.open('', cfg.name + '_' + (cfg.scope || ''), feat); } catch (e) {}
    if (!x) return false;
    w = x; build(x); wasOpen = true; setWanted(true);
    if (cfg.onOpen) cfg.onOpen();
    return true;
  };
  IW.close = (remember) => {
    const x = IW.win(); if (remember) setWanted(false);
    if (x) { try { x.close(); } catch (e) {} }
    w = null; if (wasOpen) { wasOpen = false; if (cfg && cfg.onClosed) cfg.onClosed(); }
  };
  IW.toggle = () => { if (IW.isOpen()) IW.close(true); else IW.open(true); };

  // cfg: {name, scope, alive(): is the player still on the page, onOpen(), onBeforeClose(windowDoc), onClosed()}
  IW.init = (c) => {
    cfg = c;
    if (timer) return;
    addEventListener('pagehide', () => { const x = IW.win(); if (x) try { x.close(); } catch (e) {} });
    timer = setInterval(() => {
      const alive = !cfg.alive || cfg.alive();
      if (IW.win() && !alive) { IW.close(false); return; }          // the player went away: so does its window
      if (wasOpen && !IW.win()) {                                   // the owner closed it: dock the info back
        wasOpen = false; w = null; setWanted(false); if (cfg.onClosed) cfg.onClosed();
      }
    }, 700);
    // the window opens on the first click while a player is showing (browsers block windows nobody clicked for)
    document.addEventListener('pointerdown', (e) => {
      if (IW.win() || !IW.wanted() || (cfg.alive && !cfg.alive())) return;
      if (e.target && e.target.closest && e.target.closest('[data-iw-btn]')) return;   // the toggle button decides itself
      IW.open(false);
    }, true);
  };
})();
