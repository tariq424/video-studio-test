// custom_code rung page boot (see player.html). Loads custom/<style>.js, then exposes the render hooks.
(function () {
  const q = new URLSearchParams(location.search);
  const W = Number(q.get('w')) || 1280, H = Number(q.get('h')) || 720;
  const canvas = document.getElementById('c'); canvas.width = W; canvas.height = H;
  const ctx = canvas.getContext('2d');
  window.GPU = 'canvas2d';
  const frame = (t) => {
    ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.globalAlpha = 1; ctx.fillStyle = '#0b0f17'; ctx.fillRect(0, 0, W, H);
    ctx.save();
    try { window.CC.draw(ctx, t, W, H); } finally { ctx.restore(); }
  };
  window.renderFrame = async (t, n, type = 'image/jpeg', qual = 0.95) => { frame(t); return canvas.toDataURL(type, qual); };
  window.renderAudio = async (sr = 48000) => {   // a silent track of the scene's length: the narration is the sound
    const n = Math.round((window.DURATION || 1) * sr), b = new DataView(new ArrayBuffer(44 + n * 2));
    const s = (o, x) => { for (let i = 0; i < x.length; i++) b.setUint8(o + i, x.charCodeAt(i)); };
    s(0, 'RIFF'); b.setUint32(4, 36 + n * 2, true); s(8, 'WAVEfmt '); b.setUint32(16, 16, true); b.setUint16(20, 1, true);
    b.setUint16(22, 1, true); b.setUint32(24, sr, true); b.setUint32(28, sr * 2, true); b.setUint16(32, 2, true);
    b.setUint16(34, 16, true); s(36, 'data'); b.setUint32(40, n * 2, true);
    const u = new Uint8Array(b.buffer); let bin = '';
    for (let i = 0; i < u.length; i += 0x8000) bin += String.fromCharCode.apply(null, u.subarray(i, i + 0x8000));
    return btoa(bin);
  };
  const el = document.createElement('script');
  el.src = encodeURIComponent(q.get('style') || 'none') + '.js';
  el.onload = () => {
    if (!window.CC || typeof window.CC.draw !== 'function') { console.log('CC_ERROR no draw()'); return; }
    window.DURATION = Number(window.CC.duration) || 6; window.FPS = Number(window.CC.fps) || 24;
    try { frame(0); window.READY = true; } catch (e) { console.log('CC_ERROR ' + e); }
  };
  el.onerror = () => console.log('CC_ERROR script did not load');
  document.body.appendChild(el);
})();
