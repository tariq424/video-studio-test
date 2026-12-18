/* SCENE ON THE ATLAS RUNTIME (owner, 2026-11-30): the beat's own scene, in one of six looks, each look being the reference
 * rig of its atlas style - not an imitation. "The Style Card is a visual grammar (how things look), not a set design."
 *
 *   look       reference style            what it takes from it
 *   glass      atlas/styles/glass-light   dim room with four softboxes for rims, crown glass (transmission, dispersion),
 *                                         a back-lit wall band and dark stone, neutral tone, bloom 0.55
 *   paper      atlas/styles/paper-pop-up  thick uncoated card with fibre bump and cream cut edges, dark oiled wood table,
 *                                         warm key spot (power 1250, soft 1.3), cool back spot, sky light, fov 26
 *   blueprint  blueprint-build            a drafting sheet with grain and folds on a dark wood table, crisp white linework
 *                                         over pale built parts, spot 420 + fill 60, fov 20
 *   clay       soft-clay                  plasticine with sheen and fingerprints, a seamless paper sweep, one big soft key
 *                                         (1400) and occluding sky light, no motion blur, fov 28
 *   neon       neon-sign                  a painted brick wall at night, a wet mirror floor, fog, gas-filled tubes along every
 *                                         edge that bloom (0.75), filmic tone, fov 30
 *   model      white-model                four whites with paper grain, a grey table and foam board, soft sun and sky light,
 *                                         one accent colour, fov 24
 * The objects come from window.STAGE_CONTENT (studio/scene_beats.py validates it). Units: the stage is the old -1..1 world
 * scaled by U, so the reference rigs work at their own sizes.
 */
(function () {
  const THREE = window.THREE, KA = window.K;
  // the scene code below was written against the STAGE kit's helpers; these are the same functions on the atlas kit
  const K = Object.assign({}, KA, {
    ease: KA.ease.inOut, easeOut: KA.ease.out, smooth: (u) => KA.smooth(0, 1, u), seg: (t, a, b) => KA.seg(t, a, b),
    back: (u, s = 1.6) => (u <= 0 ? 0 : u >= 1 ? 1 : 1 + (s + 1) * Math.pow(u - 1, 3) + s * Math.pow(u - 1, 2)),
    canvas: (w, h, draw) => KA.canvasTex(w, h, draw),
  });
  const C = window.STAGE_CONTENT || {};
  // owner 2026-12-01: an Asset Bible picture (C.photo) stands in the scene as a lit photo board; loaded before the render
  const PHOTO = C.photo && C.photo.src ? new Image() : null;
  if (PHOTO) { (window.STAGE_PRELOAD = window.STAGE_PRELOAD || []).push(new Promise((ok) => { PHOTO.onload = ok; PHOTO.onerror = ok; })); PHOTO.src = C.photo.src; }
  // ... and an Asset Bible location (C.backdrop) is the plate behind the whole scene
  const BACK = C.backdrop && C.backdrop.src ? new Image() : null;
  if (BACK) { (window.STAGE_PRELOAD = window.STAGE_PRELOAD || []).push(new Promise((ok) => { BACK.onload = ok; BACK.onerror = ok; })); BACK.src = C.backdrop.src; }
  const SANS = '"Inter", "Segoe UI", sans-serif';
  // owner 2026-12-02: Flow pictures as MATERIALS. C.skins = {name: {src, aspect}}: cut-out pictures (alpha) loaded first,
  // wrapped on a bending 3D mesh by the "skin" object (a wing flaps, a body sways), lit by the look's own lights
  const SKINS = {};
  Object.entries(C.skins || {}).forEach(([k, v]) => { if (!v || !v.src) return; const im = new Image(); SKINS[k] = { im, aspect: Number(v.aspect) || 1 };
    (window.STAGE_PRELOAD = window.STAGE_PRELOAD || []).push(new Promise((ok) => { im.onload = ok; im.onerror = ok; })); im.src = v.src; });
  const D = Math.max(3, Math.min(20, Number(C.duration) || 6));   // a sentence of a sequence may run past 12 s
  const W = Number(C.width) || 1920, H = Number(C.height) || 1080, PORTRAIT = H > W;
  const PAL = { amber: '#ffb52e', blue: '#4f9bff', teal: '#22e0b0', red: '#ff5a4f', green: '#6fe06a', violet: '#a87bff', pink: '#ff7ac8',
                gold: '#ffd84a', cyan: '#8af3ff', grey: '#b9c2cc', white: '#f4f1ea', orange: '#ff8a3c', navy: '#1b4e9b', ink: '#22262e' };
  const hex = (c, d) => PAL[c] || (/^#[0-9a-f]{6}$/i.test(String(c || '')) ? c : d);
  const LOOKS = {   // caption colours + the base colour objects get when the scene gives none; the rigs are in build()
    glass: { accent: '#9fe9ff', text: '#ffffff', dark: true, base: 'cyan' },
    paper: { accent: '#b8401c', text: '#2a1c12', dark: false, base: 'white' },
    blueprint: { accent: '#8fd6ff', text: '#eaf6ff', dark: true, base: 'white' },
    clay: { accent: '#a8441f', text: '#3a2d22', dark: false, base: 'orange' },
    neon: { accent: '#ff4fd0', text: '#ffffff', dark: true, base: 'pink' },
    model: { accent: '#c2410c', text: '#22262e', dark: false, base: 'white' },
  };
  const RENDER = {   // each reference style's own render block (samples trimmed for beat-length renders)
    glass: { samples: 40, shutter: 0.5, tone: 'neutral', exposure: 1.0, bloom: 0.55, bloomThreshold: 1.0, vignette: 0.3, grain: 0.012, fov: 30, background: '#0a0b0d', shadows: true },
    paper: { samples: 40, shutter: 0.5, tone: 'neutral', exposure: 0.9, saturation: 1.1, bloom: 0.12, bloomThreshold: 1.1, vignette: 0.42, grain: 0.014, fov: 26, background: '#050403', shadows: true },
    blueprint: { samples: 28, shutter: 0.5, tone: 'neutral', exposure: 1.0, bloom: 0.3, bloomThreshold: 1.05, vignette: 0.34, grain: 0.016, fov: 22, background: '#070a12', shadows: true },
    clay: { samples: 40, shutter: 0, tone: 'neutral', exposure: 1.0, bloom: 0.06, bloomThreshold: 1.1, vignette: 0.26, grain: 0.014, fov: 28, background: '#0d3a3d', shadows: true },
    neon: { samples: 32, shutter: 0.4, tone: 'filmic', exposure: 1.0, bloom: 0.75, bloomThreshold: 1.25, vignette: 0.4, grain: 0.011, ca: 0.0012, fov: 30, background: '#020203', shadows: true },
    model: { samples: 40, shutter: 0.5, tone: 'neutral', exposure: 1.0, bloom: 0.32, bloomThreshold: 1.1, vignette: 0.3, grain: 0.012, contrast: 1.05, fov: 24, background: '#b4b8bd', shadows: true },
  };
  const LOOKNAME = LOOKS[C.look] ? C.look : 'glass';
  const L = LOOKS[LOOKNAME];
  const U = 6;   // one old stage unit in atlas units
  const OBJ = (Array.isArray(C.objects) ? C.objects : []).slice(0, 7);
  const SPREAD = PORTRAIT ? 0.42 : 0.95, DEPTH = 0.38, SCALE = PORTRAIT ? 0.85 : 1;
  const px = (o) => (Array.isArray(o.at) ? K.clamp(Number(o.at[0]) || 0, -1, 1) : 0) * SPREAD;
  const pz = (o) => (Array.isArray(o.at) ? K.clamp(Number(o.at[1]) || 0, -1, 1) : 0) * DEPTH;
  const enterOf = (o, i) => K.clamp(Number.isFinite(Number(o.enter)) ? Number(o.enter) : 0.3 + i * (D - 2) / Math.max(1, OBJ.length), 0, D - 1.2);
  const LOOKNAME_ = LOOKNAME;

  registerStyle({
    id: C.name || 'scene-atlas', name: 'Scene (' + LOOKNAME + ')', duration: D, fonts: ['700 80px "Inter"', '500 40px "Inter"', '800 30px "Inter"'],
    render: RENDER[LOOKNAME],

    build(S) {
      const T = THREE, scene = S.scene, camera = S.camera;
      const world = new T.Group(); world.scale.setScalar(U); scene.add(world);
      const rnd = K.rng(17);
      const v3 = (a) => new T.Vector3(a[0], a[1], a[2]);

      // 2026-12-09 (Taylor McMahon s1_4, "a stone temple floor ... torchlight"): a scene set IN a place carries one "room" object;
      // the look's own table / sweep / wall is taken away (its lights stay) and the room's floor, walls and lights replace it
      const ROOM = OBJ.find((o) => o && o.kind === 'room') || null;
      const bareLook = new Set(scene.children);
      // ================================================================ THE LOOKS: each one is its reference's rig
      let mat, decorate = () => {};
      if (LOOKNAME === 'glass') {                                   // glass-light.js
        KA.env(S, { top: '#1b1f25', horizon: '#3d4249', bottom: '#101114', intensity: 1, panels: [
          { pos: [0, 14, -9], size: [34, 6], color: '#ffffff', power: 22 }, { pos: [0, 12, 14], size: [18, 4], color: '#ffffff', power: 12 },
          { pos: [-15, 5, 7], size: [1.8, 14], color: '#ffffff', power: 22 }, { pos: [15, 6, 8], size: [1.8, 14], color: '#fff1dc', power: 15 }] });
        const wall = new T.Mesh(new T.PlaneGeometry(90, 36), new T.MeshBasicMaterial({ map: KA.canvasTex(1024, 512, (g, w, h) => {
          const gr = g.createLinearGradient(0, 0, 0, h); gr.addColorStop(0, '#020203'); gr.addColorStop(0.5, '#05060a'); gr.addColorStop(0.585, '#2c3340'); gr.addColorStop(0.635, '#fff1dc'); gr.addColorStop(0.675, '#8d98aa'); gr.addColorStop(0.73, '#14171d'); gr.addColorStop(1, '#050608');
          g.fillStyle = gr; g.fillRect(0, 0, w, h);
          for (let k = 0; k < 9; k++) { const x = w * (0.1 + k * 0.1) + (k % 2) * 20; g.fillStyle = k % 3 === 0 ? 'rgba(0,0,0,0.55)' : 'rgba(0,0,0,0.25)'; g.fillRect(x, h * 0.45, 10 + (k % 3) * 8, h * 0.35); }
          const v = g.createRadialGradient(w / 2, h * 0.64, 10, w / 2, h * 0.64, w * 0.6); v.addColorStop(0, 'rgba(0,0,0,0)'); v.addColorStop(1, 'rgba(0,0,0,0.75)'); g.fillStyle = v; g.fillRect(0, 0, w, h); }) }));
        wall.position.set(0, 8.9, -16); scene.add(wall);   // the band sits ~4 units above the table line
        const stone = KA.canvasTex(1024, 1024, (g, w, h) => {
          g.fillStyle = '#0c0d0f'; g.fillRect(0, 0, w, h);
          for (let k = 0; k < 9000; k++) { const v = 12 + rnd() * 18; g.fillStyle = `rgba(${v},${v},${v + 3},${0.25 + rnd() * 0.3})`; g.fillRect(rnd() * w, rnd() * h, 1 + rnd() * 3, 1 + rnd() * 3); }
          for (let k = 0; k < 30; k++) { g.strokeStyle = `rgba(90,92,98,${0.04 + rnd() * 0.06})`; g.lineWidth = 1 + rnd() * 2; g.beginPath(); let x = rnd() * w, y = rnd() * h; g.moveTo(x, y); for (let q = 0; q < 8; q++) { x += (rnd() - 0.5) * 160; y += (rnd() - 0.3) * 120; g.lineTo(x, y); } g.stroke(); }
        }, { repeat: [5, 5] });
        const table = new T.Mesh(new T.PlaneGeometry(90, 32), new T.MeshStandardMaterial({ map: stone, roughness: 0.42, metalness: 0, envMapIntensity: 0.07 }));
        table.rotation.x = -Math.PI / 2; table.position.z = 0; table.receiveShadow = true; scene.add(table);
        KA.spot(S, { pos: [0, 12, -10], target: [0, 1, 1], color: '#fff1dc', power: 900, angle: 0.62, penumbra: 0.8, soft: 1.2, mapSize: 2048 });   // the lamp behind
        KA.spot(S, { pos: [3, 7, 14], target: [0, 1.5, 0], color: '#fff4e6', power: 70, angle: 0.5, penumbra: 1, shadow: false });                  // a little front fill
        const crown = new T.MeshPhysicalMaterial({ color: '#ffffff', roughness: 0.03, metalness: 0, transmission: 1, thickness: 0.35, ior: 1.5, dispersion: 1.0,
          attenuationColor: new T.Color('#9fe3cd'), attenuationDistance: 7, envMapIntensity: 1 });
        mat = (color, role) => role === 'solid'
          ? new T.MeshPhysicalMaterial({ color: '#ffffff', roughness: 0.03, transmission: 1, thickness: 0.35, ior: 1.45, dispersion: 0.6, attenuationColor: new T.Color(hex(color, PAL.amber)), attenuationDistance: 0.25, envMapIntensity: 1 })
          : crown;
      } else if (LOOKNAME === 'paper') {                             // paper-pop-up.js
        const fibre = KA.canvasTex(512, 512, (ctx, w, h) => { const im = ctx.createImageData(w, h); for (let i = 0; i < w * h; i++) { const v = 128 + (rnd() - 0.5) * 50; im.data.set([v, v, v, 255], i * 4); } ctx.putImageData(im, 0, 0); ctx.lineCap = 'round';
          for (let i = 0; i < 5200; i++) { const x = rnd() * w, y = rnd() * h, q = rnd() * 6.3, len = 8 + rnd() * 26; ctx.strokeStyle = `rgba(255,255,255,${0.05 + rnd() * 0.25})`; ctx.lineWidth = 0.8 + rnd(); ctx.beginPath(); ctx.moveTo(x, y); ctx.lineTo(x + Math.cos(q) * len, y + Math.sin(q) * len); ctx.stroke(); } }, { data: true, repeat: [2, 2] });
        const core = new T.MeshStandardMaterial({ color: '#fbf5e6', roughness: 0.95 });   // what a cut edge shows
        const wood = KA.canvasTex(1024, 1024, (ctx, w, h) => { const n = KA.noise(12), im = ctx.createImageData(w, h);
          for (let y = 0; y < h; y++) { const plank = Math.floor(y / 128), tone = 0.82 + 0.3 * KA.hash(plank, 3); for (let x = 0; x < w; x++) { const v = KA.clamp(0.5 + 1.25 * n.fbm(x * 0.0016 + plank * 9, y * 0.035, plank, 4) + 0.12 * n.n2(x * 0.02, y * 0.7)) * tone; im.data.set([72 * v + 18, 44 * v + 10, 24 * v + 5, 255], (y * w + x) * 4); } }
          ctx.putImageData(im, 0, 0); for (let p = 0; p < 8; p++) { ctx.fillStyle = 'rgba(8,4,2,0.75)'; ctx.fillRect(0, p * 128, w, 2); } }, { repeat: [5, 5] });
        const table = new T.Mesh(new T.PlaneGeometry(60, 60), new T.MeshStandardMaterial({ map: wood, bumpMap: wood, bumpScale: 1.2, roughness: 0.58 }));
        table.rotation.x = -Math.PI / 2; table.receiveShadow = true; scene.add(table);
        KA.env(S, { top: '#2a2119', horizon: '#3d3024', bottom: '#6b5740', intensity: 1.0, panels: [{ pos: [9, 11, 7], size: [7, 7], color: '#ffd9a6', power: 3 }, { pos: [-12, 6, -9], size: [6, 8], color: '#8fa8ff', power: 1.1 }] });
        KA.spot(S, { pos: [4.5, 9.5, 11], target: [-0.2, 0.8, 0], color: '#ffe9d0', power: 1250, angle: 0.62, penumbra: 0.85, soft: 1.3, mapSize: 4096 });
        KA.spot(S, { pos: [-8, 5.5, -10], target: [0, 1, 0], color: '#c2d0ff', power: 150, angle: 0.5, penumbra: 1, shadow: false });
        KA.skyLight(S, { color: '#ffe8d2', power: 1.1, size: 9, center: [0, 0, 0] });
        const inks = { white: '#f3e9d6', amber: '#e9a23b', blue: '#3f7cc4', teal: '#2f9c8c', red: '#d9533f', green: '#6aa84f', orange: '#e27a3a', gold: '#e7c04f', grey: '#a8a29a', navy: '#2b4a7a', ink: '#2a2420', pink: '#e58fa8', violet: '#8a6bb8', cyan: '#5fb7c7' };
        mat = (color) => [new T.MeshStandardMaterial({ color: inks[color] || hex(color, inks.white), roughness: 0.93, metalness: 0, bumpMap: fibre, bumpScale: 0.45 }), core];
      } else if (LOOKNAME === 'blueprint') {                         // blueprint-build.js
        const sheet = KA.canvasTex(1024, 1024, (ctx, w, h) => { ctx.fillStyle = '#1d4fa6'; ctx.fillRect(0, 0, w, h);
          for (let i = 0; i < 420; i++) { const x = rnd() * w, y = rnd() * h, r = 6 + rnd() * 40, g = ctx.createRadialGradient(x, y, 0, x, y, r); g.addColorStop(0, rnd() < 0.5 ? 'rgba(255,255,255,0.06)' : 'rgba(0,0,30,0.08)'); g.addColorStop(1, 'rgba(0,0,0,0)'); ctx.fillStyle = g; ctx.fillRect(x - r, y - r, r * 2, r * 2); }
          for (let i = 0; i < 900; i++) { ctx.strokeStyle = `rgba(190,215,255,${0.05 + rnd() * 0.12})`; const x = rnd() * w, y = rnd() * h, a = rnd() * 6.3, l = 4 + rnd() * 18; ctx.beginPath(); ctx.moveTo(x, y); ctx.lineTo(x + Math.cos(a) * l, y + Math.sin(a) * l); ctx.stroke(); }
          ctx.strokeStyle = 'rgba(200,225,255,0.16)'; ctx.lineWidth = 1; for (let i = 0; i <= 32; i++) { ctx.beginPath(); ctx.moveTo(i * w / 32, 0); ctx.lineTo(i * w / 32, h); ctx.moveTo(0, i * h / 32); ctx.lineTo(w, i * h / 32); ctx.stroke(); }
          ctx.strokeStyle = 'rgba(127,166,238,0.45)'; ctx.lineWidth = 3; ctx.beginPath(); ctx.moveTo(w / 2, 0); ctx.lineTo(w / 2, h); ctx.moveTo(0, h / 2); ctx.lineTo(w, h / 2); ctx.stroke(); });   // the folds
        const paperM = new T.Mesh(new T.PlaneGeometry(64, 46), new T.MeshStandardMaterial({ map: sheet, roughness: 0.86, metalness: 0 })); paperM.rotation.x = -Math.PI / 2; paperM.position.set(0, 0.01, -2); paperM.receiveShadow = true; scene.add(paperM);
        const wood = KA.canvasTex(512, 512, (ctx, w, h) => { ctx.fillStyle = '#3a2414'; ctx.fillRect(0, 0, w, h); for (let i = 0; i < 1500; i++) { ctx.fillStyle = `rgba(10,5,2,${0.1 + rnd() * 0.3})`; ctx.fillRect(rnd() * w, rnd() * h, 6 + rnd() * 40, 1); } }, { repeat: [6, 3] });
        const table = new T.Mesh(new T.PlaneGeometry(160, 160), new T.MeshStandardMaterial({ map: wood, roughness: 0.55 })); table.rotation.x = -Math.PI / 2; table.position.y = -0.006; table.receiveShadow = true; scene.add(table);
        KA.env(S, { top: '#9aa6bd', horizon: '#7f8aa3', bottom: '#1c2c4d', intensity: 0.3, panels: [{ pos: [9, 9, -7], size: [9, 9], color: '#fff2df', power: 3.5 }, { pos: [-8, 5, 9], size: [8, 6], color: '#cfe0ff', power: 1.2 }] });
        // the reference lamp: one warm pool across the sheet, falling off to the edges (no object shadows: this is a drawing)
        KA.spot(S, { pos: [11, 19, -10], target: [0, 0, 0], color: '#fff3e2', power: 2000, angle: 0.55, penumbra: 1, soft: 1.2, mapSize: 1024, near: 4, far: 70, shadow: false });
        KA.spot(S, { pos: [-11, 13, 20], target: [0, 0, 0], color: '#dfe9ff', power: 290, angle: 0.6, penumbra: 1, shadow: false });
        // the drawing: a whisper of white fill so overlapping parts read, and crisp white ink on every edge
        const bpFill = new T.MeshBasicMaterial({ color: '#dfeaff', transparent: true, opacity: 0.07, depthWrite: false, side: T.DoubleSide });
        const inkLine = new T.LineBasicMaterial({ color: '#ffffff' }), accentLine = new T.LineBasicMaterial({ color: '#ffd98a' });
        S.bp = { fill: bpFill, ink: inkLine, accent: accentLine };
        mat = () => bpFill;
        decorate = (m, geo, color, role) => { m.castShadow = false; m.receiveShadow = false;
          m.add(new T.LineSegments(new T.EdgesGeometry(geo, 24), role === 'solid' ? accentLine : inkLine)); m.userData.inked = true; };
      } else if (LOOKNAME === 'clay') {                              // soft-clay.js
        KA.env(S, { top: '#f6f2ea', horizon: '#b9d2d0', bottom: '#3f6466', intensity: 0.22, panels: [{ pos: [-9, 12, 10], size: [16, 12], color: '#fff2df', power: 2.4 }] });
        KA.spot(S, { pos: [-7.5, 11, 9.5], target: [0.4, 1.3, -0.6], color: '#fff0dc', power: 1400, angle: 0.52, penumbra: 1, soft: 1.3, near: 6, far: 40, bias: -0.0003 });
        KA.skyLight(S, { color: '#e2f2ff', power: 0.75, size: 9.5, center: [-0.5, 1.5, 0], spread: 0.85 });
        const FB = -4.5, COVE = 3.2, front = 26, height = 26, Lf = front - FB, La = Math.PI / 2 * COVE, LL = Lf + La + height - COVE;   // a seamless paper sweep
        const g0 = new T.PlaneGeometry(90, 1, 1, 120), p0 = g0.attributes.position;
        for (let i = 0; i < p0.count; i++) { const s = (p0.getY(i) + 0.5) * LL, x = p0.getX(i);
          if (s < Lf) p0.setXYZ(i, x, 0, front - s); else if (s < Lf + La) { const a = (s - Lf) / COVE; p0.setXYZ(i, x, COVE - COVE * Math.cos(a), FB - COVE * Math.sin(a)); } else p0.setXYZ(i, x, COVE + s - Lf - La, FB - COVE); }
        g0.computeVertexNormals();
        const tooth = KA.canvasTex(256, 256, (ctx) => { const im = ctx.createImageData(256, 256); for (let i = 0; i < im.data.length; i += 4) { im.data[i] = im.data[i + 1] = im.data[i + 2] = 128 + (rnd() - 0.5) * 120; im.data[i + 3] = 255; } ctx.putImageData(im, 0, 0); }, { data: true, repeat: [20, 20] });
        const sweep = new T.Mesh(g0, new T.MeshStandardMaterial({ color: '#12808a', roughness: 0.93, bumpMap: tooth, bumpScale: 0.35 })); sweep.receiveShadow = true; scene.add(sweep);
        const prints = KA.canvasTex(512, 512, (ctx, w, h) => { ctx.fillStyle = '#808080'; ctx.fillRect(0, 0, w, h);   // fingerprints and tool marks
          for (let f = 0; f < 18; f++) { const cx = rnd() * w, cy = rnd() * h, r0 = 10 + rnd() * 30; for (let k = 0; k < 12; k++) { ctx.strokeStyle = `rgba(${rnd() < 0.5 ? 255 : 0},${rnd() < 0.5 ? 255 : 0},${rnd() < 0.5 ? 255 : 0},0.12)`; ctx.lineWidth = 1.2; ctx.beginPath(); ctx.ellipse(cx, cy, r0 + k * 2.4, (r0 + k * 2.4) * 0.7, rnd(), 0, 6.3); ctx.stroke(); } }
          for (let i = 0; i < 400; i++) { ctx.fillStyle = `rgba(${rnd() < 0.5 ? 255 : 0},0,0,0.25)`; ctx.beginPath(); ctx.arc(rnd() * w, rnd() * h, 1 + rnd() * 2.5, 0, 6.3); ctx.fill(); } }, { data: true, repeat: [2, 2] });
        const box = { white: '#f2ead9', amber: '#f2a93b', blue: '#4f8fd8', teal: '#2fb3a6', red: '#e0533f', green: '#7cc35a', orange: '#f08a3c', gold: '#f2c94c', grey: '#b9b4ab', navy: '#33568f', ink: '#3a3430', pink: '#f29bb8', violet: '#9a7bd1', cyan: '#6fd0dc' };
        mat = (color) => new T.MeshPhysicalMaterial({ color: box[color] || hex(color, box.orange), roughness: 0.6, metalness: 0, sheen: 1, sheenRoughness: 0.6,
          sheenColor: new T.Color(box[color] || hex(color, box.orange)).lerp(new T.Color('#ffffff'), 0.5), bumpMap: prints, bumpScale: 0.6 });
      } else if (LOOKNAME === 'neon') {                              // neon-sign.js
        KA.env(S, { top: '#05070b', horizon: '#0a0d13', bottom: '#020203', intensity: 0.7, panels: [{ pos: [-16, 9, 14], size: [2, 2], color: '#ffd9a8', power: 9 }, { pos: [10, 12, 16], size: [8, 3], color: '#8fa9d6', power: 1.2 }] });
        KA.spot(S, { pos: [-9, 13, 11], target: [0, 3, 0], color: '#93a9cf', power: 400, angle: 0.72, penumbra: 1, soft: 0.5 });
        scene.fog = new T.FogExp2('#020203', 0.012);
        const TW = 2048, TH = 1024, NX = 18, NY = 26, BW = TW / NX, BH = TH / NY, MORTAR = 6, bricks = [];
        for (let j = 0; j < NY; j++) for (let i = 0; i < NX; i++) bricks.push({ x: (i + (j % 2) * 0.5) * BW, y: j * BH, tone: rnd() * 2 - 1, lift: rnd() * 2 - 1 });
        const brickPath = (ctx, inset) => { ctx.beginPath(); ctx.roundRect(MORTAR / 2 + inset, MORTAR / 2 + inset, BW - MORTAR - inset * 2, BH - MORTAR - inset * 2, 4); };
        const each = (ctx, fn) => bricks.forEach((b) => { for (const dx of [0, -TW]) { ctx.save(); ctx.translate(b.x + dx, b.y); fn(b); ctx.restore(); } });
        const wallMap = KA.canvasTex(TW, TH, (ctx) => { ctx.fillStyle = '#35322f'; ctx.fillRect(0, 0, TW, TH); each(ctx, (b) => { ctx.fillStyle = `hsl(${24 + b.tone * 8}, 5%, ${27 + b.tone * 2.6}%)`; brickPath(ctx, 0); ctx.fill(); });
          for (let i = 0; i < 160; i++) { const x = rnd() * TW, y = rnd() * TH, s = 60 + rnd() * 300, g = ctx.createRadialGradient(x, y, 0, x, y, s); g.addColorStop(0, rnd() < 0.6 ? 'rgba(10,9,8,0.16)' : 'rgba(120,112,100,0.07)'); g.addColorStop(1, 'rgba(0,0,0,0)'); ctx.fillStyle = g; ctx.fillRect(x - s, y - s, s * 2, s * 2); } }, { repeat: [3, 3] });
        const wallBump = KA.canvasTex(TW, TH, (ctx) => { ctx.fillStyle = '#3a3a3a'; ctx.fillRect(0, 0, TW, TH); ctx.filter = 'blur(3px)'; each(ctx, (b) => { const v = 150 + b.lift * 34; ctx.fillStyle = `rgb(${v},${v},${v})`; brickPath(ctx, 1); ctx.fill(); }); ctx.filter = 'none'; }, { data: true, repeat: [3, 3] });
        const wallM = new T.Mesh(new T.PlaneGeometry(90, 40), new T.MeshStandardMaterial({ map: wallMap, bumpMap: wallBump, bumpScale: 2.2, roughness: 0.85, metalness: 0 }));
        wallM.position.set(0, 18, -7); wallM.receiveShadow = true; scene.add(wallM);
        const grit = KA.canvasTex(512, 512, (ctx) => { const im = ctx.createImageData(512, 512); for (let i = 0; i < im.data.length; i += 4) { im.data[i] = im.data[i + 1] = im.data[i + 2] = 128 + (rnd() - 0.5) * 90; im.data[i + 3] = 255; } ctx.putImageData(im, 0, 0); }, { data: true, repeat: [12, 12] });
        KA.mirrorFloor(S, { y: 0, color: '#0d0e10', roughness: 0.12, strength: 1, fresnel: true, surfaceRoughness: 0.42, material: { bumpMap: grit, bumpScale: 0.6 } });
        const GAS = { pink: ['#ff2fb0', '#ff9ad8'], red: ['#ff1403', '#ff3a1c'], amber: ['#ff8a00', '#ffc46a'], orange: ['#ff5200', '#ff7a20'], gold: ['#ffbe00', '#ffd83a'], green: ['#0cd030', '#40f060'],
                      teal: ['#00c8a8', '#8dffe4'], cyan: ['#12f0ff', '#a8f8ff'], blue: ['#0b56ff', '#3c84ff'], violet: ['#8220ff', '#a050ff'], white: ['#ffe2b8', '#ffffff'], grey: ['#ffe2b8', '#ffffff'], navy: ['#0b56ff', '#3c84ff'], ink: ['#ffe2b8', '#ffffff'] };
        const acrylic = new T.MeshPhysicalMaterial({ color: '#16181c', roughness: 0.25, clearcoat: 1, clearcoatRoughness: 0.12, metalness: 0.2 });   // the dark sign body the tubes are mounted on
        mat = () => acrylic;
        const tubeGeo = new T.CylinderGeometry(1, 1, 1, 10, 1, true);
        decorate = (m, geo, color, role) => {   // gas tubes along every edge: an over-bright core that blooms, a coloured glass skin
          const gas = GAS[color] || GAS[role === 'solid' ? 'amber' : L.base] || GAS.pink;
          const e = new T.EdgesGeometry(geo, 28).attributes.position, n = Math.min(400, e.count / 2);
          if (!n) return;
          const core = new T.InstancedMesh(tubeGeo, new T.MeshBasicMaterial({ color: new T.Color(gas[1]).multiplyScalar(5.5), toneMapped: false }), n);
          const a = new T.Vector3(), b = new T.Vector3(), mid = new T.Vector3(), dir = new T.Vector3(), up = new T.Vector3(0, 1, 0), q = new T.Quaternion(), M = new T.Matrix4();
          const r = 0.0045;
          for (let i = 0; i < n; i++) { a.fromBufferAttribute(e, i * 2); b.fromBufferAttribute(e, i * 2 + 1); mid.addVectors(a, b).multiplyScalar(0.5); dir.subVectors(b, a); const len = dir.length() || 1e-4; q.setFromUnitVectors(up, dir.normalize()); M.compose(mid, q, new T.Vector3(r, len, r)); core.setMatrixAt(i, M); }
          core.instanceMatrix.needsUpdate = true; m.add(core);
          const glow = new T.PointLight(gas[0], 0.6, 6, 2); glow.position.set(0, 0.1, 0.1); m.add(glow); };
      } else {                                                       // white-model.js
        const grain = KA.canvasTex(256, 256, (ctx, w, h) => { const im = ctx.createImageData(w, h); for (let i = 0; i < w * h; i++) { const v = 128 + (rnd() + rnd() + rnd() - 1.5) * 30; im.data.set([v, v, v, 255], i * 4); } ctx.putImageData(im, 0, 0); }, { data: true, repeat: [3, 3] });
        const white = (color, roughness = 0.92) => new T.MeshStandardMaterial({ color, roughness, bumpMap: grain, bumpScale: 0.4 });
        const M = [white('#f8f6f0'), white('#eef3f8', 0.8), white('#fcfbf8'), white('#eeebe6', 1)];
        KA.env(S, { top: '#ffffff', horizon: '#e6eaef', bottom: '#b8b4ad', intensity: 0.36 });
        KA.sun(S, { pos: [-14.5, 19.6, 18], target: [0.5, 1, 0], color: '#fff7ec', power: 2.4, size: 13, soft: 1.6, mapSize: 4096 });
        KA.skyLight(S, { color: '#e6eeff', power: 1.35, size: 12, center: [0.5, 1, -1], mapSize: 2048 });
        const floor = new T.Mesh(new T.PlaneGeometry(500, 500), new T.MeshStandardMaterial({ color: '#a9adb3', roughness: 1 })); floor.rotation.x = -Math.PI / 2; floor.position.y = -0.3; floor.receiveShadow = true; scene.add(floor);
        const board = new T.Mesh(KA.roundedBox(30, 0.3, 17.4, 0.012, 2), M[1]); board.position.set(0, -0.152, -0.7); board.receiveShadow = true; board.castShadow = true; scene.add(board);
        let k = 0;
        mat = (color, role) => (role === 'solid' ? new T.MeshStandardMaterial({ color: hex(color, '#e2552b'), roughness: 0.55, emissive: hex(color, '#e2552b'), emissiveIntensity: 0.25 }) : M[(k++) % 4]);
      }

      if (ROOM) {
        scene.children.filter((c) => !bareLook.has(c) && c.isMesh).forEach((c) => scene.remove(c));
        if (scene.fog && LOOKNAME !== 'neon') scene.fog = null;
        const dim = ({ torch: 0.32, candle: 0.25, night: 0.3, day: 1 })[ROOM.light] || 0.32;   // a lamp-lit room: the studio lights fall back
        scene.children.filter((c) => !bareLook.has(c) && c.isLight).forEach((c) => { c.intensity *= dim; });
        scene.environmentIntensity = (scene.environmentIntensity == null ? 1 : scene.environmentIntensity) * Math.max(0.35, dim);
        // the props of a place are made of the place (a pillar in a stone temple is stone), not the look's paper / glass / tubes
        const STONE = { marble: '#e6e0d4', wood: '#7a5233', sand: '#c9ae82', dirt: '#7a6550', concrete: '#9a9a96' }[ROOM.floor] || '#9a8f7e';
        const propTex = KA.canvasTex(512, 512, (ctx, w, h) => { const nn = KA.noise(3), im = ctx.createImageData(w, h);
          for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) { const v = 105 + 60 * nn.fbm(x * 0.02, y * 0.02, 0, 4); im.data.set([v, v, v, 255], (y * w + x) * 4); }
          ctx.putImageData(im, 0, 0); }, { data: true, repeat: [2, 2] });
        mat = (color, role) => new T.MeshStandardMaterial({ color: role === 'solid' && color ? hex(color, STONE) : STONE, roughness: ROOM.floor === 'marble' ? 0.35 : 0.85, bumpMap: propTex, bumpScale: 0.5 });
        decorate = () => {};
      }
      const one = (c) => { const x = mat(c); return Array.isArray(x) ? x[0] : x; };
      const mesh = (geo, color, role) => {
        const mm = mat(color, role), m = new T.Mesh(geo, mm);
        if (Array.isArray(mm) && !(geo.groups && geo.groups.length > 1)) m.material = mm[0];   // a face + cut-edge pair only fits extruded card
        m.castShadow = true; m.receiveShadow = true; decorate(m, geo, color, role); return m; };

      const plate = (text, w = 0.34) => {                 // a small name plate, the only words on an object
        const t = String(text || '').toUpperCase().slice(0, 14); if (!t) return null;
        const tex = K.canvas(512, 128, (g, cw, ch) => { g.clearRect(0, 0, cw, ch); let s = 78; g.font = `800 ${s}px ${SANS}`; while (g.measureText(t).width > cw * 0.92 && s > 20) { s -= 4; g.font = `800 ${s}px ${SANS}`; }
          g.textAlign = 'center'; g.textBaseline = 'middle'; g.fillStyle = L.text; g.fillText(t, cw / 2, ch / 2); });
        const m = new T.Mesh(new T.PlaneGeometry(w, w / 4), new T.MeshBasicMaterial({ map: tex, transparent: true, depthWrite: false })); m.rotation.x = -Math.PI / 2; m.userData.plate = true; return m;
      };

      // ---------------------------------------------------------------- GEOMETRY: built from the scene description
      const airliner = (g, color) => {
        // a 737-like jet, nose to +x. Every surface is a flat outline laid in the plane it lives in, so nothing is mirrored
        // after a rotation (2026-11-30: the old wings were rotated, then scaled by -1, and one came out as a slab).
        const Y = 0.2, R = 0.036;
        const body = mesh(new T.CylinderGeometry(R, R, 0.42, 28), color); body.rotation.z = Math.PI / 2; body.position.y = Y; g.add(body);
        const nose = mesh(new T.SphereGeometry(R, 28, 18), color); nose.scale.set(1.9, 1, 1); nose.position.set(0.21, Y, 0); g.add(nose);
        const tailc = mesh(new T.ConeGeometry(R, 0.13, 28), color); tailc.rotation.z = Math.PI / 2; tailc.position.set(-0.275, Y + 0.008, 0); g.add(tailc);
        // a horizontal surface: outline [x, z] (z = out along the span), laid flat at height y, on both sides
        const flat = (pts, y, col, thick = 0.007) => [1, -1].forEach((side) => {
          const sh = new T.Shape(); pts.forEach(([x, z], i) => (i ? sh.lineTo(x, z * side) : sh.moveTo(x, z * side))); sh.closePath();
          const geo = new T.ExtrudeGeometry(sh, { depth: thick, bevelEnabled: false }); geo.rotateX(Math.PI / 2); geo.translate(0, y + thick / 2, 0);
          const m = mesh(geo, col); m.material.side = T.DoubleSide; g.add(m); });
        // main wings: a wide root (0.15) tapering to a narrow tip (0.045), swept ~25 degrees, 5 degrees of dihedral, a winglet
        const wingPts = [[0.085, 0], [-0.065, 0], [-0.135, 0.255], [-0.09, 0.255]];
        [1, -1].forEach((side) => {
          const sh = new T.Shape(); wingPts.forEach(([x, z], k) => (k ? sh.lineTo(x, z) : sh.moveTo(x, z))); sh.closePath();
          const geo = new T.ExtrudeGeometry(sh, { depth: 0.008, bevelEnabled: true, bevelThickness: 0.002, bevelSize: 0.002, bevelSegments: 1 });
          geo.rotateX(Math.PI / 2);                  // the outline's second axis now runs out along +z
          const w = mesh(geo, color); w.material.side = T.DoubleSide;
          const pivot = new T.Group(); pivot.position.set(0, Y - 0.018, side * R * 0.75); pivot.add(w);
          pivot.scale.z = side;                       // the mirror is applied to the pivot, before any rotation
          pivot.rotation.x = -side * 0.087;           // dihedral: the tip rises
          g.add(pivot);
          const wl = mesh(new T.BoxGeometry(0.04, 0.035, 0.004), color); wl.position.set(-0.115, 0.017, 0.255); wl.rotation.z = 0.35; pivot.add(wl);   // winglet
          const e = mesh(new T.CylinderGeometry(0.018, 0.015, 0.08, 24), color); e.rotation.z = Math.PI / 2; e.position.set(0.06, -0.03, 0.09); pivot.add(e);   // engine, ahead of the leading edge
          const py = mesh(new T.BoxGeometry(0.035, 0.02, 0.006), color); py.position.set(0.035, -0.012, 0.09); pivot.add(py);
        });
        flat([[-0.225, R * 0.3], [-0.27, R * 0.3], [-0.31, 0.1], [-0.285, 0.1]], Y + 0.012, color, 0.005);   // tailplanes
        const fin = new T.Shape(); fin.moveTo(-0.2, 0); fin.lineTo(-0.29, 0); fin.lineTo(-0.325, 0.12); fin.lineTo(-0.285, 0.12); fin.closePath();   // vertical fin
        const fg = new T.ExtrudeGeometry(fin, { depth: 0.007, bevelEnabled: false }); fg.translate(0, Y + R * 0.6, -0.0035);
        g.add(mesh(fg, 'orange', 'solid'));
        const pose = new T.Group(); pose.position.y = Y; [...g.children].forEach((c) => { c.position.y -= Y; pose.add(c); });
        pose.rotation.set(0.42, -0.55, 0.06); g.add(pose);   // bank toward the camera, nose three-quarter left
        return 0.36;
      };
      const SHAPES = {
        airliner: (u) => { const part = u[1], a = u[2] * Math.PI * 2;
          if (part < 0.5) { const x = K.lerp(-0.3, 0.27, u[0]), rr = 0.036 * (x > 0.2 ? K.lerp(1, 0.35, (x - 0.2) / 0.07) : x < -0.2 ? K.lerp(1, 0.4, (-0.2 - x) / 0.1) : 1); return [x, 0.2 + Math.sin(a) * rr, Math.cos(a) * rr]; }   // fuselage
          if (part < 0.84) { const side = u[2] < 0.5 ? 1 : -1, sp = u[0]; return [0.03 - sp * 0.12 + (u[2] % 0.5) * 0.12 * (1 - sp * 0.6), 0.19, side * (0.035 + sp * 0.27)]; }                                              // swept wings
          if (part < 0.93) return [-0.2 - u[0] * 0.09, 0.235 + u[0] * 0.1 * (0.4 + u[2] * 0.6), 0];                                                                                                                        // tail fin
          const side = u[2] < 0.5 ? 1 : -1; return [-0.24 - u[0] * 0.04, 0.21, side * (0.03 + u[0] * 0.09)]; },                                                                                                           // tailplanes
        sphere: (u) => { const a = u[0] * Math.PI * 2, b = Math.acos(2 * u[1] - 1); return [Math.sin(b) * Math.cos(a) * 0.17, 0.2 + Math.cos(b) * 0.17, Math.sin(b) * Math.sin(a) * 0.17]; },
        sheet: (u) => [(u[0] - 0.5) * 0.3, 0.05 + u[1] * 0.38, 0],
        ring: (u) => { const a = u[0] * Math.PI * 2; return [Math.cos(a) * 0.18, 0.22 + Math.sin(a) * 0.18, (u[1] - 0.5) * 0.03]; },
      };
      // an Asset Bible picture on a framed board; a location (back) is the backdrop, set back and large
      const picBoard = (g, o, img, back) => {
        if (!img || !img.naturalWidth) return BUILD.box(g, o);
        const asp = img.naturalWidth / img.naturalHeight;
        const w = back ? SPREAD * 2.3 : 0.46, h = w / asp, tex = new T.Texture(img); tex.colorSpace = T.SRGBColorSpace; tex.anisotropy = 8; tex.needsUpdate = true;
        const frame = mesh(new T.BoxGeometry(w + 0.03, h + 0.03, 0.02), 'ink', 'solid'); frame.position.y = h / 2 + (back ? 0 : 0.08); g.add(frame);
        const face = new T.Mesh(new T.PlaneGeometry(w, h), new T.MeshBasicMaterial({ map: tex, toneMapped: false, color: back ? 0x9a9a9a : 0xffffff })); face.position.set(0, frame.position.y, 0.0115); g.add(face);
        if (back) { g.userData.absolute = true; g.userData.backdrop = true; g.userData.bw = w; g.userData.bh = h; }   // placed with the camera below
        else { const leg = mesh(new T.BoxGeometry(0.02, 0.1, 0.02), 'grey', 'solid'); leg.position.y = 0.05; g.add(leg); g.rotation.y = 0.22; }
        return frame.position.y + h / 2;
      };
      const BUILD = {
        photo: (g, o) => picBoard(g, o, PHOTO, C.photo && C.photo.kind === 'location'),
        backdrop: (g, o) => picBoard(g, o, BACK, true),
        airliner: (g, o) => airliner(g, o.color || 'white'),
        fragments: (g, o) => {
          const n = 150, r = K.rng(11 + OBJ.indexOf(o) * 7), into = SHAPES[o.into] ? o.into : 'sphere', parts = [];
          for (let i = 0; i < n; i++) {
            const s = 0.014 + r() * 0.016, sh = mesh(new T.TetrahedronGeometry(s, 0), i % 5 === 0 ? (o.accent || 'amber') : (o.color || L.base), i % 5 === 0 ? 'solid' : undefined);
            const u = [r(), r(), r()], h0 = SHAPES[into](u), a = r() * Math.PI * 2, d = 0.25 + r() * 0.45;
            const bank = into === 'airliner' ? 0.95 : 0, yaw = into === 'airliner' ? -0.35 : 0, yy = h0[1] - 0.2, zz = h0[2];
            const y1 = yy * Math.cos(bank) + zz * Math.sin(bank), z1 = -yy * Math.sin(bank) + zz * Math.cos(bank);
            const home = [h0[0] * Math.cos(yaw) + z1 * Math.sin(yaw), 0.3 + y1, -h0[0] * Math.sin(yaw) + z1 * Math.cos(yaw)];
            parts.push({ m: sh, home, away: [Math.cos(a) * d, 0.03 + r() * 0.5, Math.sin(a) * d * 0.7], spin: [r() * 6, r() * 6, r() * 6], lag: r() * 0.5 }); g.add(sh);
          }
          g.userData.tick = (t, k) => { const dur = Math.max(1.2, Math.min(3.2, D - 1.6));
            parts.forEach((p) => { let u = K.ease(K.seg(t - (g.userData.t0 || 0) - p.lag, 0.2, dur)); if (o.assemble === false) u = 1 - u;
              p.m.position.set(K.lerp(p.away[0], p.home[0], u), K.lerp(p.away[1], p.home[1], u), K.lerp(p.away[2], p.home[2], u));
              p.m.rotation.set(p.spin[0] * (1 - u) + t * 0.2 * (1 - u), p.spin[1] * (1 - u), p.spin[2] * (1 - u)); }); };
          return 0.42;
        },
        path: (g, o) => {
          let pts = (Array.isArray(o.points) ? o.points : []).filter((p) => Array.isArray(p)).slice(0, 8).map((p) => new T.Vector3((Number(p[0]) || 0) * SPREAD, 0.06 + K.clamp(Number(p[2]) || 0, 0, 1) * 0.5, (Number(p[1]) || 0) * DEPTH));
          if (pts.length < 2) pts = [new T.Vector3(-0.5 * SPREAD, 0.45, 0), new T.Vector3(0, 0.3, 0.1), new T.Vector3(0.5 * SPREAD, 0.08, 0)];
          const curve = new T.CatmullRomCurve3(pts), tube = mesh(new T.TubeGeometry(curve, 120, 0.008, 10, false), o.color || 'amber', 'solid'); tube.userData.path = true; g.add(tube);
          const dot = mesh(new T.SphereGeometry(0.026, 20, 14), o.accent || 'red', 'solid'); g.add(dot);
          const total = tube.geometry.index ? tube.geometry.index.count : 0; g.userData.absolute = true;
          g.userData.tick = (t) => { const u = K.ease(K.seg(t - (g.userData.t0 || 0), 0, Math.max(1.5, D - (g.userData.t0 || 0) - 1.2)));
            tube.geometry.setDrawRange(0, Math.floor(total * u / 3) * 3); dot.position.copy(curve.getPoint(Math.min(0.999, u))); };
          return 0.5;
        },
        document: (g, o) => { const tex = K.canvas(384, 512, (c, w, h) => { c.fillStyle = '#fbf8f1'; c.fillRect(0, 0, w, h); c.fillStyle = '#2a2f38'; c.fillRect(34, 40, w * 0.5, 22);
            const r = K.rng(5); for (let i = 0; i < 11; i++) { c.fillStyle = 'rgba(42,47,56,0.55)'; c.fillRect(34, 96 + i * 34, (w - 68) * (0.55 + r() * 0.45), 10); } });
          const m = new T.Mesh(new T.BoxGeometry(0.24, 0.32, 0.008), [one('white'), one('white'), one('white'), one('white'), new T.MeshStandardMaterial({ map: tex, roughness: 0.9 }), one('white')]);
          m.castShadow = true; m.position.y = 0.19; m.rotation.x = -0.25; m.rotation.y = 0.25; g.add(m); return 0.36; },
        screen: (g, o) => { const txt = String(o.text || o.label || '').toUpperCase().slice(0, 8);
          const tex = K.canvas(512, 256, (c, w, h) => { c.fillStyle = '#06090d'; c.fillRect(0, 0, w, h); let s = 170; c.font = `800 ${s}px ${SANS}`; while (c.measureText(txt).width > w * 0.84 && s > 30) { s -= 6; c.font = `800 ${s}px ${SANS}`; }
            c.textAlign = 'center'; c.textBaseline = 'middle'; c.fillStyle = hex(o.color, '#ffb52e'); c.shadowColor = hex(o.color, '#ffb52e'); c.shadowBlur = 24; c.fillText(txt, w / 2, h / 2 + 6); });
          const body = mesh(new T.BoxGeometry(0.4, 0.22, 0.03), 'ink', 'solid'); body.position.y = 0.2; g.add(body);
          const face = new T.Mesh(new T.PlaneGeometry(0.37, 0.19), new T.MeshBasicMaterial({ map: tex })); face.position.set(0, 0.2, 0.016); g.add(face);
          const foot = mesh(new T.BoxGeometry(0.12, 0.09, 0.08), 'grey', 'solid'); foot.position.y = 0.045; g.add(foot); return 0.32; },
        globe: (g, o) => { const s = mesh(new T.SphereGeometry(0.17, 40, 28), o.color || 'blue'); s.position.y = 0.2; g.add(s);
          const lines = new T.Mesh(new T.SphereGeometry(0.172, 16, 10), new T.MeshBasicMaterial({ color: L.accent, wireframe: true, transparent: true, opacity: 0.45 })); lines.position.y = 0.2; g.add(lines);
          g.userData.tick = (t) => { s.rotation.y = lines.rotation.y = t * 0.35; }; return 0.38; },
        pin: (g, o) => { const h = mesh(new T.SphereGeometry(0.06, 24, 16), o.color || 'red', 'solid'); h.position.y = 0.24; g.add(h); const c = mesh(new T.ConeGeometry(0.045, 0.2, 20), o.color || 'red', 'solid'); c.rotation.x = Math.PI; c.position.y = 0.1; g.add(c); return 0.3; },
        tower: (g, o) => { const s = mesh(new T.CylinderGeometry(0.035, 0.05, 0.34, 20), o.color || 'grey'); s.position.y = 0.17; g.add(s); const cab = mesh(new T.CylinderGeometry(0.085, 0.06, 0.08, 8), o.accent || 'cyan'); cab.position.y = 0.38; g.add(cab);
          const roof = mesh(new T.CylinderGeometry(0.03, 0.09, 0.03, 8), 'grey', 'solid'); roof.position.y = 0.435; g.add(roof); return 0.46; },
        building: (g, o) => { const r = K.rng(3 + OBJ.indexOf(o)); [[-0.09, 0.3], [0.03, 0.42], [0.13, 0.22]].forEach(([x, h], i) => { const b = mesh(new T.BoxGeometry(0.1, h, 0.1), i === 1 ? (o.color || L.base) : 'grey'); b.position.set(x, h / 2, (r() - 0.5) * 0.06); g.add(b); }); return 0.44; },
        person: (g, o) => { const b = mesh(new T.CylinderGeometry(0.035, 0.07, 0.24, 20), o.color || L.base); b.position.y = 0.12; g.add(b); const h = mesh(new T.SphereGeometry(0.055, 24, 16), o.color || L.base); h.position.y = 0.31; g.add(h); return 0.37; },
        phone: (g, o) => { const b = mesh(new T.BoxGeometry(0.15, 0.3, 0.018), 'ink', 'solid'); b.position.y = 0.17; b.rotation.x = -0.2; g.add(b); const f = mesh(new T.BoxGeometry(0.13, 0.26, 0.004), o.color || 'cyan', 'solid'); f.position.set(0, 0.172, 0.012); f.rotation.x = -0.2; g.add(f); return 0.34; },
        // owner 2026-12-02: "build actual 3D server racks that light up": a row of three racks, their LEDs blinking
        rack: (g, o) => { const n = 3, leds = [];
          for (let i = 0; i < n; i++) { const x = (i - (n - 1) / 2) * 0.13, b = mesh(new T.BoxGeometry(0.11, 0.42, 0.14), o.color || 'grey'); b.position.set(x, 0.21, 0); g.add(b);
            for (let r = 0; r < 9; r++) { const led = new T.Mesh(new T.BoxGeometry(0.07, 0.008, 0.004), new T.MeshBasicMaterial({ color: new T.Color(r % 3 ? '#38d9ff' : '#7dff8a') }));
              led.position.set(x, 0.05 + r * 0.04, 0.071); led.userData.ph = (i * 9 + r) * 0.37; g.add(led); leds.push(led); } }
          g.userData.tick = (t) => leds.forEach((l) => { l.visible = Math.sin(t * 5 + l.userData.ph * 7) > -0.3; });
          return 0.44; },
        // a Flow picture on a segmented plane that bends in 3D: "flap" beats from its root (left edge) like a wing, "sway"
        // is a curved billboard turning slowly, "turn" a half-turn; alpha-cut, double-sided, shadow from its real outline
        skin: (g, o) => { const sk = SKINS[o.skin]; if (!sk || !sk.im.width) return BUILD.box(g, o);
          const tex = new T.Texture(sk.im); tex.colorSpace = T.SRGBColorSpace; tex.anisotropy = 8; tex.needsUpdate = true;
          const asp = Math.max(0.3, sk.aspect), w = Math.min(0.62, 0.42 * asp), h = w / asp, geo = new T.PlaneGeometry(w, h, 48, 12), base = Float32Array.from(geo.attributes.position.array);
          const mt = new T.MeshStandardMaterial({ map: tex, transparent: true, alphaTest: 0.45, side: T.DoubleSide, roughness: 0.65, metalness: 0,
            emissive: new T.Color('#ffffff'), emissiveMap: tex, emissiveIntensity: LOOKNAME === 'neon' || LOOKNAME === 'glass' ? 0.35 : 0.08 });
          const mode0 = o.motion2; const m = new T.Mesh(geo, mt); m.castShadow = true; m.receiveShadow = false; m.userData.skin = true;
          m.customDepthMaterial = new T.MeshDepthMaterial({ map: tex, alphaTest: 0.45, depthPacking: T.RGBADepthPacking });
          const lift = mode0 === 'float' ? h / 2 - 0.035 : h / 2 + 0.06; m.position.y = lift; g.add(m);   // a ship sits IN the water
          const mode = ['flap', 'beat', 'sway', 'turn', 'float'].includes(o.motion2) ? o.motion2 : 'sway', pos = geo.attributes.position;
          g.userData.tick = (t) => {
            // owner 2026-12-03: "warped paper is banned" - a card that is not a wing stays rigid (no curve, no flex)
            const fl = Math.sin(t * 5.2), bend = mode === 'flap' ? 0.55 * fl : mode === 'beat' ? 0.42 * fl : 0;
            for (let i = 0; i < pos.count; i++) { const x = base[i * 3], y = base[i * 3 + 1], u = (x / w + 0.5);   // 0 at the root, 1 at the tip
              const e = Math.abs(u - 0.5) * 2;   // 'beat': a whole bird, both wings beat about the body in the middle
              const z = mode === 'flap' ? bend * w * u * u : mode === 'beat' ? bend * w * e * e * 0.5 : bend * w * (u - 0.5) * (u - 0.5) * 2;
              pos.setXYZ(i, x, y + (mode === 'flap' ? 0.06 * fl * u * h : mode === 'beat' ? 0.05 * fl * e * h : 0), z); }
            pos.needsUpdate = true; geo.computeVertexNormals();
            m.rotation.y = mode === 'turn' ? K.lerp(-0.9, 0.9, K.ease(K.seg(t, 0, D))) : Math.sin(t * 0.55) * (mode === 'flap' ? 0.25 : 0.32);
            m.rotation.x = mode === 'flap' ? -0.35 : -0.05; m.position.y = lift + (mode === 'flap' || mode === 'beat' ? 0.02 * Math.sin(t * 5.2 + 1) : mode === 'float' ? 0.006 * Math.sin(t * 1.2) : 0.01 * Math.sin(t * 1.3));
            if (mode === 'float') { m.rotation.y = 0.18 * Math.sin(t * 0.3); m.rotation.z = 0.02 * Math.sin(t * 0.9); }
          };
          return h + 0.08; },
        // owner 2026-12-02: "a bird with wings that actually flap independently from the body". One cut-out Flow picture of a
        // bird seen from above / below with its wings spread is split (o.split = [left shoulder, right shoulder] as fractions of
        // the width, found from the outline by stage_rung.cutout) into a body and two wings, each its own mesh with its own slice
        // of the texture. Each wing hangs from a SHOULDER joint at the body's edge and has a WRIST joint halfway out, so the outer
        // half follows with a lag. The joints turn on the clock: a fast downstroke, a slower upstroke, the body rising on each
        // downstroke; "glide" holds the wings in a shallow V and banks round a circle.
        rig: (g, o) => { const sk = SKINS[o.skin]; if (!sk || !sk.im.width) return BUILD.box(g, o);
          const tex = new T.Texture(sk.im); tex.colorSpace = T.SRGBColorSpace; tex.anisotropy = 8; tex.needsUpdate = true;
          const span = 1.25, asp = Math.max(0.6, sk.aspect), len = span / asp, sp = Array.isArray(o.split) ? o.split : [0.4, 0.6];
          const a = K.clamp(Number(sp[0]) || 0.4, 0.15, 0.48), b = K.clamp(Number(sp[1]) || 0.6, 0.52, 0.85);
          const mt = () => new T.MeshStandardMaterial({ map: tex, transparent: true, alphaTest: 0.45, side: T.DoubleSide, roughness: 0.7,
            emissive: new T.Color('#ffffff'), emissiveMap: tex, emissiveIntensity: LOOKNAME === 'neon' ? 0.55 : LOOKNAME === 'glass' ? 0.3 : 0.1 });
          const dm = new T.MeshDepthMaterial({ map: tex, alphaTest: 0.45, depthPacking: T.RGBADepthPacking });
          // a slice u0..u1 of the picture as a plane lying flat (x across, z along the body, head toward -z), its pivot at one edge
          const slice = (u0, u1, edge, segX) => { const w = span * (u1 - u0), geo = new T.PlaneGeometry(w, len, segX, 10), uv = geo.attributes.uv;
            for (let i = 0; i < uv.count; i++) uv.setX(i, u0 + uv.getX(i) * (u1 - u0));
            geo.rotateX(-Math.PI / 2); geo.translate(edge === 'right' ? -w / 2 : edge === 'left' ? w / 2 : 0, 0, 0);
            const m = new T.Mesh(geo, mt()); m.castShadow = true; m.customDepthMaterial = dm; m.userData.skin = true; return { m, w }; };
          const bird = new T.Group(); g.add(bird);
          const bw = span * (b - a), body = slice(a, b, 'mid', 8);
          { const pos = body.m.geometry.attributes.position;   // the body gets volume: its middle bulges up, its edges curve down
            for (let i = 0; i < pos.count; i++) { const x = pos.getX(i) / (bw / 2); pos.setY(i, 0.035 * (1 - x * x)); } body.m.geometry.computeVertexNormals(); }
          bird.add(body.m);
          const wing = (side) => {   // shoulder -> inner wing -> wrist -> outer wing
            const L = side < 0, mid = L ? a * 0.5 : b + (1 - b) * 0.5;
            const inner = slice(L ? mid : b, L ? a : mid, L ? 'right' : 'left', 12), outer = slice(L ? 0 : mid, L ? mid : 1, L ? 'right' : 'left', 12);
            const shoulder = new T.Group(); shoulder.position.x = side * bw / 2; bird.add(shoulder); shoulder.add(inner.m);
            const wrist = new T.Group(); wrist.position.x = side * inner.w; shoulder.add(wrist); wrist.add(outer.m);
            return { shoulder, wrist };
          };
          const left = wing(-1), right = wing(1), mode = o.motion2 === 'glide' ? 'glide' : 'flap';
          const hz = K.clamp(Number(o.hz) || (mode === 'glide' ? 0.25 : 2.2), 0.2, 6), lift = 0.42;
          bird.position.y = lift;
          g.userData.tick = (t) => {
            const ph = t * hz * Math.PI * 2;
            let sh, wr;
            if (mode === 'flap') {   // the downstroke takes ~40% of the beat, the upstroke 60%; the wrist trails the shoulder
              const c = Math.cos(ph), d = Math.sin(ph);
              sh = 0.62 * (c > 0 ? Math.pow(c, 0.8) : -Math.pow(-c, 1.25)) + 0.1;
              wr = 0.45 * Math.cos(ph - 0.9) * (d > 0 ? 1.0 : 0.55);
              bird.position.y = lift - 0.025 * Math.cos(ph + 0.6);
              bird.rotation.x = 0.55 + 0.05 * Math.sin(ph);   // pitched toward the camera: its back and both wings show
            } else {                 // soaring: a shallow V, small corrections, a slow banked circle
              sh = 0.14 + 0.03 * Math.sin(t * 1.3); wr = -0.06 + 0.04 * Math.sin(t * 1.1 + 1);
              bird.position.y = lift + 0.02 * Math.sin(t * 0.7); bird.rotation.x = 0.5;
            }
            left.shoulder.rotation.z = -sh; left.wrist.rotation.z = -wr;
            right.shoulder.rotation.z = sh; right.wrist.rotation.z = wr;
            const turn = mode === 'glide' ? t * 0.35 : Math.sin(t * 0.4) * 0.35;
            bird.rotation.y = turn; bird.rotation.z = (mode === 'glide' ? 0.22 : 0.08) * Math.sin(t * (mode === 'glide' ? 0.35 : 0.5));
          };
          return lift + 0.25; },
        // owner 2026-12-03: the stage under a ship is WATER (a gently moving surface in the look's own palette), and a canal or
        // a lock gets its two concrete walls; both are set pieces placed by the studio, not props the layout moves
        water: (g, o) => { const col = { glass: '#16303c', paper: '#5f97b5', blueprint: '#1d3f8a', clay: '#3fa6ba', neon: '#062a3d', model: '#bcd6df' }[LOOKNAME] || '#4a8fa8';
          const geo = new T.PlaneGeometry(4.2, 2.6, 90, 50); geo.rotateX(-Math.PI / 2); const base = Float32Array.from(geo.attributes.position.array);
          const mt = new T.MeshStandardMaterial({ color: col, roughness: LOOKNAME === 'model' ? 0.35 : 0.12, metalness: 0.1, transparent: true, opacity: 0.93,
            emissive: new T.Color(col), emissiveIntensity: LOOKNAME === 'neon' ? 0.35 : 0.04 });
          const m = new T.Mesh(geo, mt); m.receiveShadow = true; m.position.y = 0.012; m.userData.plate = true; g.add(m);
          g.userData.absolute = true; g.userData.setting = true; const pos = geo.attributes.position;
          g.userData.tick = (t) => { for (let i = 0; i < pos.count; i++) { const x = base[i * 3], z = base[i * 3 + 2];
            pos.setY(i, 0.006 * Math.sin(x * 9 + t * 1.6) + 0.004 * Math.sin(z * 13 - t * 1.1)); } pos.needsUpdate = true; geo.computeVertexNormals(); };
          return 0.02; },
        walls: (g, o) => { const c = LOOKNAME === 'neon' ? '#26323a' : LOOKNAME === 'glass' ? '#3a3f45' : '#b9b4aa';
          [-0.3, 0.34].forEach((z) => { const w = new T.Mesh(new T.BoxGeometry(2.6, 0.13, 0.06), new T.MeshStandardMaterial({ color: c, roughness: 0.85 }));
            w.position.set(0, 0.065, z); w.castShadow = true; w.receiveShadow = true; w.userData.plate = true; g.add(w); });
          g.userData.absolute = true; g.userData.setting = true; return 0.13; },
        // rain: streaks falling over the object's spot, from a low cloud; the look's own tint
        rain: (g, o) => { const n = 140, r = K.rng(5), drops = [], col = LOOKNAME === 'neon' ? '#7fdcff' : LOOKNAME === 'glass' ? '#cfe8ff' : '#6aa5d8';
          const cloud = mesh(new T.SphereGeometry(0.16, 20, 14), o.color || 'grey'); cloud.scale.set(1.8, 0.55, 1); cloud.position.y = 0.62; g.add(cloud);
          const mt = new T.MeshBasicMaterial({ color: col, transparent: true, opacity: 0.75 });
          for (let i = 0; i < n; i++) { const d = new T.Mesh(new T.BoxGeometry(0.004, 0.05, 0.004), mt); d.userData.x = (r() - 0.5) * 0.5; d.userData.z = (r() - 0.5) * 0.3; d.userData.p = r(); g.add(d); drops.push(d); }
          g.userData.tick = (t) => drops.forEach((d) => { const y = 0.58 - (((t * 0.9 + d.userData.p) % 1) * 0.58); d.position.set(d.userData.x, y, d.userData.z); });
          return 0.7; },
        // trees: a stand of low-poly trees (a jungle, a forest, a watershed)
        trees: (g, o) => { const r = K.rng(9);
          for (let i = 0; i < 9; i++) { const x = (r() - 0.5) * 0.55, z = (r() - 0.5) * 0.3, h = 0.16 + r() * 0.14;
            const trunk = mesh(new T.CylinderGeometry(0.008, 0.012, h * 0.4, 6), '#6b4a2b'); trunk.position.set(x, h * 0.2, z); g.add(trunk);
            const crown = mesh(new T.IcosahedronGeometry(h * 0.42, 0), o.color || 'green'); crown.position.set(x, h * 0.55, z); g.add(crown); }
          return 0.32; },
        // a place: floor (material + pattern), walls, columns and its own light - built from the prompt's words, never a prop
        room: (g, o) => {
          const r = K.rng(31), nz = KA.noise(7), word = (v, ok, d) => (ok.includes(String(v || '').toLowerCase()) ? String(v).toLowerCase() : d);
          const FLOOR = { stone: ['#8d8576', '#5e574c'], marble: ['#e7e2d8', '#b9b2a5'], sand: ['#cdb48a', '#a98d63'], wood: ['#7a5233', '#4b3020'],
                          tile: ['#b7a48a', '#7d6c57'], dirt: ['#6e5a45', '#4a3b2c'], concrete: ['#9a9a96', '#6f6f6b'] };
          const fk = word(o.floor, Object.keys(FLOOR), 'stone'), [c0, c1] = FLOOR[fk];
          const pat = word(o.pattern, ['plain', 'tiles', 'inlay', 'circles', 'grid', 'planks', 'mosaic'], fk === 'wood' ? 'planks' : 'tiles');
          const slabs = (n) => KA.canvasTex(1024, 1024, (ctx, w, h) => {     // slabs / planks with grout, worn by noise
            ctx.fillStyle = c1; ctx.fillRect(0, 0, w, h);
            const rows = pat === 'planks' ? 8 : n, cols = pat === 'planks' ? 2 : n, cw = w / cols, ch = h / rows;
            for (let j = 0; j < rows; j++) for (let i = 0; i < cols; i++) {
              const off = pat === 'planks' ? (j % 2) * cw / 2 : 0, tone = 0.86 + r() * 0.22;
              const col = new T.Color(c0).multiplyScalar(tone); ctx.fillStyle = '#' + col.getHexString();
              ctx.fillRect(i * cw + off + 3, j * ch + 3, cw - 6, ch - 6); if (off) ctx.fillRect(off - cw + 3, j * ch + 3, cw - 6, ch - 6); }
            const im = ctx.getImageData(0, 0, w, h);
            for (let y = 0; y < h; y += 1) for (let x = 0; x < w; x += 1) { const k = (y * w + x) * 4, v = 0.82 + 0.36 * nz.fbm(x * 0.012, y * 0.012, 0, 4);
              im.data[k] *= v; im.data[k + 1] *= v; im.data[k + 2] *= v; }
            ctx.putImageData(im, 0, 0); }, { repeat: [3, 3] });
          const floorTex = slabs(pat === 'mosaic' ? 10 : 4);
          const floor = new T.Mesh(new T.PlaneGeometry(9, 9), new T.MeshStandardMaterial({ map: floorTex, bumpMap: floorTex, bumpScale: 0.6, roughness: fk === 'marble' ? 0.35 : 0.88 }));
          floor.rotation.x = -Math.PI / 2; floor.receiveShadow = true; floor.userData.plate = true; g.add(floor);
          if (['inlay', 'circles', 'grid', 'mosaic'].includes(pat)) {      // the inlaid figure in the middle of the floor
            const ink = fk === 'marble' ? '#3b3328' : '#d8c9a8', R0 = 0.95;
            const tex = KA.canvasTex(2048, 2048, (ctx, w, h) => { ctx.clearRect(0, 0, w, h); ctx.translate(w / 2, h / 2); const s0 = w / 2 * 0.98;
              ctx.strokeStyle = ink; ctx.lineCap = 'round';
              const rings = pat === 'grid' ? 0 : 6; for (let k = 1; k <= rings; k++) { ctx.lineWidth = k === rings ? 22 : 10; ctx.beginPath(); ctx.arc(0, 0, s0 * k / rings, 0, Math.PI * 2); ctx.stroke(); }
              const spokes = pat === 'grid' ? 0 : 12; ctx.lineWidth = 9; for (let k = 0; k < spokes; k++) { const a0 = k * Math.PI * 2 / spokes; ctx.beginPath(); ctx.moveTo(Math.cos(a0) * s0 * 0.17, Math.sin(a0) * s0 * 0.17); ctx.lineTo(Math.cos(a0) * s0, Math.sin(a0) * s0); ctx.stroke(); }
              ctx.lineWidth = 8; for (let k = 0; k < 2; k++) { ctx.save(); ctx.rotate(k * Math.PI / 4); ctx.strokeRect(-s0 * 0.7, -s0 * 0.7, s0 * 1.4, s0 * 1.4); ctx.restore(); }   // the intersecting squares
              if (pat === 'grid' || pat === 'mosaic') { ctx.lineWidth = 6; for (let k = -6; k <= 6; k++) { ctx.beginPath(); ctx.moveTo(k * s0 / 6, -s0); ctx.lineTo(k * s0 / 6, s0); ctx.moveTo(-s0, k * s0 / 6); ctx.lineTo(s0, k * s0 / 6); ctx.stroke(); } }
              ctx.globalCompositeOperation = 'destination-in'; ctx.beginPath(); ctx.arc(0, 0, s0, 0, Math.PI * 2); ctx.fill(); });
            const inl = new T.Mesh(new T.CircleGeometry(R0, 96), new T.MeshStandardMaterial({ map: tex, transparent: true, roughness: 0.5, metalness: fk === 'marble' ? 0.0 : 0.35, depthWrite: false }));
            inl.rotation.x = -Math.PI / 2; inl.position.set(0, 0.002, 0.05); inl.userData.plate = true; g.add(inl);
          }
          const wk = word(o.walls, ['stone', 'brick', 'plaster', 'wood', 'none'], fk === 'sand' ? 'none' : 'stone');
          if (wk !== 'none') {
            const WALL = { stone: ['#7d7466', '#4d463c'], brick: ['#8a5a44', '#4a3026'], plaster: ['#d9cfbd', '#a99d88'], wood: ['#6b4a2e', '#3d2a1a'] }[wk];
            const wt = KA.canvasTex(1024, 1024, (ctx, w, h) => { ctx.fillStyle = WALL[1]; ctx.fillRect(0, 0, w, h);
              const rows = wk === 'plaster' ? 1 : wk === 'brick' ? 16 : 7, ch = h / rows;
              for (let j = 0; j < rows; j++) { let x = -(j % 2) * 60 - r() * 40; while (x < w) { const bw = wk === 'brick' ? 120 : 140 + r() * 160;
                ctx.fillStyle = '#' + new T.Color(WALL[0]).multiplyScalar(0.85 + r() * 0.25).getHexString(); ctx.fillRect(x + 4, j * ch + 4, bw - 8, ch - 8); x += bw; } } }, { repeat: [4, 2] });
            const wm = new T.MeshStandardMaterial({ map: wt, bumpMap: wt, bumpScale: 1.2, roughness: 0.92 });
            const back = new T.Mesh(new T.PlaneGeometry(6, 2.2), wm); back.position.set(0, 1.1, -1.7); back.receiveShadow = true; back.userData.plate = true; g.add(back);
            [-1, 1].forEach((sd) => { const sw = new T.Mesh(new T.PlaneGeometry(4, 2.2), wm); sw.rotation.y = -sd * Math.PI / 2; sw.position.set(sd * 2.4, 1.1, 0.3); sw.receiveShadow = true; sw.userData.plate = true; g.add(sw); });
          }
          const ck = word(o.columns, ['none', 'plain', 'fluted', 'twisted', 'square'], wk === 'none' ? 'none' : 'plain');
          const stoneM = new T.MeshStandardMaterial({ color: fk === 'marble' ? '#ece6da' : WALLTONE(wk), roughness: fk === 'marble' ? 0.4 : 0.85, bumpMap: floorTex, bumpScale: 0.3 });
          function WALLTONE(k) { return ({ brick: '#9b8f7d', plaster: '#d6ccb9', wood: '#7a5638' })[k] || '#8f8676'; }
          const colAt = ck === 'none' ? [] : [[-1.15, -1.25], [1.15, -1.25], [-1.15, -0.45], [1.15, -0.45]];
          colAt.forEach(([x, z]) => { const H = 1.5, rad = 0.075;
            let geo = ck === 'square' ? new T.BoxGeometry(rad * 2, H, rad * 2, 1, 48, 1) : new T.CylinderGeometry(rad, rad * 1.08, H, 32, 64);
            const ps = geo.attributes.position;
            for (let i = 0; i < ps.count; i++) { let px_ = ps.getX(i), py = ps.getY(i), pz_ = ps.getZ(i); const ang = Math.atan2(pz_, px_);
              if (ck === 'fluted' || ck === 'twisted') { const k = 1 - 0.07 * Math.max(0, Math.cos(ang * 12)); px_ *= k; pz_ *= k; }
              if (ck === 'twisted') { const tw = (py / H) * Math.PI * 2.5, cs = Math.cos(tw), sn = Math.sin(tw); [px_, pz_] = [px_ * cs - pz_ * sn, px_ * sn + pz_ * cs]; }
              ps.setXYZ(i, px_, py, pz_); }
            geo.computeVertexNormals();
            const shaft = new T.Mesh(geo, stoneM); shaft.position.set(x, H / 2 + 0.06, z); shaft.castShadow = true; shaft.receiveShadow = true; g.add(shaft);
            [0.03, H + 0.09].forEach((y) => { const cap = new T.Mesh(new T.BoxGeometry(rad * 2.8, 0.06, rad * 2.8), stoneM); cap.position.set(x, y, z); cap.castShadow = true; cap.receiveShadow = true; g.add(cap); });
          });
          const lk = word(o.light, ['torch', 'candle', 'day', 'night'], 'torch'), flames = [];
          if (lk === 'torch' || lk === 'candle') {
            const spots = wk !== 'none' ? [[-0.75, 0.78, -1.66], [0.75, 0.78, -1.66], [-2.36, 0.78, -0.2], [2.36, 0.78, -0.2]] : [[-0.9, 0.0, -0.6], [0.9, 0.0, -0.6]];
            spots.forEach(([x, y, z], i) => {
              const holder = new T.Mesh(new T.CylinderGeometry(0.012, 0.018, 0.16, 10), new T.MeshStandardMaterial({ color: '#2b2118', roughness: 0.7, metalness: 0.4 }));
              holder.position.set(x, y + (lk === 'candle' ? 0.04 : 0.08), z); holder.castShadow = true; g.add(holder);
              const fl = new T.Mesh(new T.SphereGeometry(lk === 'candle' ? 0.012 : 0.03, 14, 10), new T.MeshBasicMaterial({ color: new T.Color('#ffb04a').multiplyScalar(6), toneMapped: false }));
              fl.scale.set(1, 1.9, 1); fl.position.set(x, y + (lk === 'candle' ? 0.1 : 0.19), z); g.add(fl);
              const pl = new T.PointLight('#ff9a3c', lk === 'candle' ? 30 : 90, 0, 2); pl.position.set(x * U, (y + 0.22) * U, (z + 0.06) * U); pl.castShadow = i < 2;
              if (pl.castShadow) { pl.shadow.mapSize.setScalar(1024); pl.shadow.bias = -0.002; }
              scene.add(pl); flames.push([fl, pl, pl.intensity, r() * 10]); });
          } else {
            const sun = new T.DirectionalLight(lk === 'night' ? '#8ea6d8' : '#fff1dc', lk === 'night' ? 0.6 : 2.2); sun.position.set(-8, 14, 10); sun.castShadow = true;
            sun.shadow.mapSize.setScalar(2048); const cm = sun.shadow.camera; cm.left = -14; cm.right = 14; cm.top = 14; cm.bottom = -14; scene.add(sun);
          }
          g.userData.tick = (t) => flames.forEach(([fl, pl, base, ph]) => { const f = 0.78 + 0.14 * Math.sin(t * 11 + ph) + 0.08 * Math.sin(t * 23.7 + ph * 2);
            pl.intensity = base * f; fl.scale.set(1, 1.6 + 0.5 * f, 1); });
          g.userData.absolute = true; g.userData.setting = true; g.userData.room = true; return 0.02; },
        box: (g, o) => { const b = mesh(new T.BoxGeometry(0.24, 0.24, 0.24), o.color); b.position.y = 0.12; g.add(b); return 0.26; },
        cylinder: (g, o) => { const b = mesh(new T.CylinderGeometry(0.11, 0.11, 0.3, 40), o.color); b.position.y = 0.15; g.add(b); return 0.32; },
        sphere: (g, o) => { const b = mesh(new T.SphereGeometry(0.15, 40, 28), o.color); b.position.y = 0.16; g.add(b); return 0.32; },
        ring: (g, o) => { const b = mesh(new T.TorusGeometry(0.15, 0.022, 20, 60), o.color, 'solid'); b.position.y = 0.19; g.add(b); g.userData.tick = (t) => { b.rotation.y = t * 0.5; }; return 0.36; },
        bars: (g, o) => { const vals = (Array.isArray(o.values) ? o.values : [1, 2, 3]).slice(0, 6).map((v) => Math.max(0, Number(v) || 0)), mx = Math.max(...vals, 1e-6), n = vals.length, bars = [];
          vals.forEach((v, i) => { const b = mesh(new T.BoxGeometry(0.07, 1, 0.07), i === n - 1 ? (o.accent || 'amber') : o.color, i === n - 1 ? 'solid' : undefined); b.position.x = (i - (n - 1) / 2) * 0.1; g.add(b); bars.push([b, 0.06 + 0.36 * v / mx]); });
          g.userData.tick = (t) => bars.forEach(([b, h], i) => { const u = K.easeOut(K.seg(t - (g.userData.t0 || 0), 0.2 + i * 0.18, 1.0 + i * 0.18)); b.scale.y = Math.max(0.001, h * u); b.position.y = h * u / 2; }); return 0.44; },
        gauge: (g, o) => { const v = K.clamp(Number(o.value) || 0.7), dial = mesh(new T.TorusGeometry(0.16, 0.016, 16, 60, Math.PI), o.color || 'grey', 'solid'); dial.position.y = 0.08; g.add(dial);
          const needle = mesh(new T.BoxGeometry(0.15, 0.012, 0.012), o.accent || 'red', 'solid'); needle.geometry.translate(0.075, 0, 0); needle.position.y = 0.08; g.add(needle);
          g.userData.tick = (t) => { const u = K.back(K.seg(t - (g.userData.t0 || 0), 0.3, 1.6)); needle.rotation.z = Math.PI - Math.PI * v * u; }; return 0.28; },
        clock: (g, o) => { const f = mesh(new T.CylinderGeometry(0.15, 0.15, 0.02, 48), o.color || 'white'); f.rotation.x = Math.PI / 2; f.position.y = 0.18; g.add(f);
          const hand = mesh(new T.BoxGeometry(0.012, 0.12, 0.01), 'ink', 'solid'); hand.geometry.translate(0, 0.06, 0); hand.position.set(0, 0.18, 0.014); g.add(hand);
          const hand2 = mesh(new T.BoxGeometry(0.014, 0.08, 0.01), 'red', 'solid'); hand2.geometry.translate(0, 0.04, 0); hand2.position.set(0, 0.18, 0.016); g.add(hand2);
          g.userData.tick = (t) => { hand.rotation.z = -t * 1.6; hand2.rotation.z = -t * 0.14 - 1; }; return 0.36; },
        arrow: (g, o) => { const s = mesh(new T.BoxGeometry(0.26, 0.04, 0.04), o.color || 'amber', 'solid'); s.position.y = 0.16; g.add(s); const hd = mesh(new T.ConeGeometry(0.06, 0.12, 4), o.color || 'amber', 'solid'); hd.rotation.z = -Math.PI / 2; hd.position.set(0.19, 0.16, 0); g.add(hd);
          g.rotation.y = (Number(o.turn) || 0) * Math.PI / 180; return 0.26; },
        question: (g, o) => { const arc = mesh(new T.TorusGeometry(0.075, 0.024, 16, 40, Math.PI * 1.35), o.color || 'amber', 'solid'); arc.position.y = 0.31; arc.rotation.z = -Math.PI * 0.35; g.add(arc);
          const stem = mesh(new T.BoxGeometry(0.046, 0.09, 0.046), o.color || 'amber', 'solid'); stem.position.y = 0.17; g.add(stem); const dot = mesh(new T.SphereGeometry(0.03, 20, 14), o.color || 'amber', 'solid'); dot.position.y = 0.06; g.add(dot); return 0.42; },
        check: (g, o) => { const a = mesh(new T.BoxGeometry(0.1, 0.04, 0.04), o.color || 'green', 'solid'); a.position.set(-0.06, 0.13, 0); a.rotation.z = -0.8; g.add(a); const b = mesh(new T.BoxGeometry(0.24, 0.04, 0.04), o.color || 'green', 'solid'); b.position.set(0.05, 0.19, 0); b.rotation.z = 0.9; g.add(b); return 0.34; },
        cross: (g, o) => { [0.78, -0.78].forEach((r) => { const a = mesh(new T.BoxGeometry(0.28, 0.045, 0.045), o.color || 'red', 'solid'); a.position.y = 0.18; a.rotation.z = r; g.add(a); }); return 0.34; },
        signal: (g, o) => { const core = mesh(new T.SphereGeometry(0.04, 20, 14), o.color || 'red', 'solid'); core.position.y = 0.2; g.add(core); const rings = [0, 1, 2].map((k) => { const r = new T.Mesh(new T.TorusGeometry(0.1, 0.006, 8, 48), new T.MeshBasicMaterial({ color: hex(o.color, PAL.red), transparent: true })); r.position.y = 0.2; g.add(r); return r; });
          g.userData.tick = (t) => rings.forEach((r, k) => { const ph = (t * 0.7 + k / 3) % 1; r.scale.setScalar(0.4 + ph * 1.8); r.material.opacity = (1 - ph) * 0.8; }); return 0.44; },
        extrude: (g, o) => { const pts = (Array.isArray(o.points) ? o.points : []).filter((p) => Array.isArray(p) && p.length >= 2).slice(0, 24); if (pts.length < 3) return BUILD.box(g, o);
          const xs = pts.map((p) => Number(p[0]) || 0), ys = pts.map((p) => Number(p[1]) || 0), w = Math.max(...xs) - Math.min(...xs) || 1, h = Math.max(...ys) - Math.min(...ys) || 1, k = 0.4 / Math.max(w, h);
          const sh = new T.Shape(); pts.forEach((p, i) => { const x = ((Number(p[0]) || 0) - Math.min(...xs) - w / 2) * k, y = ((Number(p[1]) || 0) - Math.min(...ys)) * k; i ? sh.lineTo(x, y) : sh.moveTo(x, y); }); sh.closePath();
          const m = mesh(new T.ExtrudeGeometry(sh, { depth: K.clamp(Number(o.depth) || 0.04, 0.01, 0.2), bevelEnabled: false }), o.color); m.position.y = 0.02; g.add(m); return h * k + 0.04; },
        lathe: (g, o) => { const pr = (Array.isArray(o.profile) ? o.profile : []).filter((p) => Array.isArray(p) && p.length >= 2).slice(0, 24); if (pr.length < 2) return BUILD.cylinder(g, o);
          const mr = Math.max(...pr.map((p) => Math.abs(Number(p[0]) || 0)), 1e-6), ys = pr.map((p) => Number(p[1]) || 0), h = Math.max(...ys) - Math.min(...ys) || 1, k = 0.4 / Math.max(h, mr * 2);
          const m = mesh(new T.LatheGeometry(pr.map((p) => new T.Vector2(Math.abs(Number(p[0]) || 0) * k, ((Number(p[1]) || 0) - Math.min(...ys)) * k)), 64), o.color); m.material.side = T.DoubleSide; g.add(m); return h * k + 0.02; },
      };


      const items = OBJ.map((o, i) => {
        const g = new T.Group(), kind = BUILD[o.kind] ? o.kind : 'box';
        const top = BUILD[kind](g, o) || 0.3, sc = SCALE * K.clamp(({ s: 0.75, m: 1, l: 1.35 })[o.size] || Number(o.size) || 1, 0.5, 1.6);
        const home = g.userData.absolute ? new T.Vector3(0, 0, 0) : new T.Vector3(px(o), 0, pz(o));
        if (!g.userData.absolute) { g.scale.setScalar(sc); const p = plate(o.label); if (p) { p.position.set(0, 0.004, 0.24 / sc + 0.02); p.scale.setScalar(1 / sc * (PORTRAIT ? 0.8 : 1)); g.add(p); } }
        g.userData.t0 = enterOf(o, i); world.add(g);
        return { g, o, home, sc, top: top * sc, t0: g.userData.t0, motion: ['rise', 'drop', 'fly', 'grow', 'fade'].includes(o.motion) ? o.motion : (kind === 'airliner' ? 'fly' : 'rise') };
      });

      // ---------------------------------------------------------------- LAYOUT (owner 2026-11-30: "background objects must not
      // clip through the main subject"). The biggest object is the subject. Measured at its final pose, any other object whose
      // footprint overlaps it (or overlaps an object already placed) slides sideways until it is clear; a line or route that
      // would pass through the subject is moved back, behind it.
      const box3 = new T.Box3();
      const foot = (it) => {
        if (!it.g.userData.absolute) it.g.position.copy(it.home);
        if (it.g.userData.tick) it.g.userData.tick(D + 5);
        world.updateMatrixWorld(true); box3.setFromObject(it.g, true);
        return { x0: box3.min.x / U, x1: box3.max.x / U, z0: box3.min.z / U, z1: box3.max.z / U, y1: box3.max.y / U };
      };
      const area = (f) => (f.x1 - f.x0) * (f.z1 - f.z0);
      const solid = items.filter((it) => !it.g.userData.absolute);
      if (solid.length) {
        const main = solid.reduce((m, it) => (area(foot(it)) > area(foot(m)) ? it : m), solid[0]);
        const GAP = 0.05, placed = [main];
        solid.filter((it) => it !== main).forEach((it, n) => {
          for (let k = 0; k < 12; k++) {
            const f = foot(it), hit = placed.map((p) => [p, foot(p)]).find(([, q]) => f.x0 < q.x1 + GAP && f.x1 > q.x0 - GAP && f.z0 < q.z1 + GAP && f.z1 > q.z0 - GAP);
            if (!hit) break;
            const [p, q] = hit, dir = Math.sign(it.home.x - p.home.x) || (n % 2 ? -1 : 1);
            it.home.x += dir > 0 ? (q.x1 + GAP - f.x0) : -(f.x1 - (q.x0 - GAP));
          }
          placed.push(it);
        });
        const fm = foot(main);
        // a line or route that crosses the subject moves into the free space beside it (narrowed to fit), never behind it:
        // a glass subject shows what is behind it, and the line then looks as if it ran through the tail
        const xs0 = Math.min(-SPREAD, ...solid.map((s2) => foot(s2).x0)), xs1 = Math.max(SPREAD, ...solid.map((s2) => foot(s2).x1));
        items.filter((it) => it.g.userData.absolute && !it.g.userData.backdrop && !it.g.userData.setting && it.o.kind !== 'path').forEach((it) => {
          const f = foot(it);
          if (!(f.x0 < fm.x1 + GAP && f.x1 > fm.x0 - GAP)) return;
          const left = [xs0, fm.x0 - GAP], right = [fm.x1 + GAP, xs1], side = (right[1] - right[0]) >= (left[1] - left[0]) ? right : left;
          const room = Math.max(0.15, side[1] - side[0]), w = Math.max(1e-3, f.x1 - f.x0), sx = Math.min(1, room / w);
          it.g.scale.x = sx; it.g.position.x = side[0] + (room - w * sx) / 2 - f.x0 * sx;
        });
      }

      // frame whatever is there: the middle and the spread of the objects decide the camera, for both orientations
      if (LOOKNAME === 'blueprint' && S.bp && !ROOM) {
        // everything is drawn: screens, documents and shards lose their printed faces and become white linework; a route is a
        // single ink line; plates (the labels) stay
        world.traverse((o) => {
          if (o.isMesh && o.userData.path) {   // a route is one white ink line (its tube's edge lines removed)
            o.material = new T.MeshBasicMaterial({ color: '#ffffff' }); o.castShadow = false; o.children.filter((c) => c.isLineSegments).forEach((c) => o.remove(c)); return; }
          if (!o.isMesh || o.userData.plate || o.userData.inked || o.userData.skin || o.parent && o.parent.parent && o.parent.parent.userData.skin || o.parent && o.parent.userData.plate) return;
          o.material = S.bp.fill; o.castShadow = false; o.receiveShadow = false;
          o.add(new T.LineSegments(new T.EdgesGeometry(o.geometry, 24), S.bp.ink)); o.userData.inked = true;
        });
        // dimension lines under each object: extension lines, a dimension line with arrowheads, the object's name as the note
        const dim = new T.LineBasicMaterial({ color: '#cfe0ff' }), dimG = new T.Group(); world.add(dimG);
        solid.forEach((it) => { const f = foot(it), y = 0.004, zz = f.z1 + 0.07, pts = [];
          pts.push(f.x0, y, f.z1 + 0.01, f.x0, y, zz + 0.025, f.x1, y, f.z1 + 0.01, f.x1, y, zz + 0.025, f.x0, y, zz, f.x1, y, zz);
          const a = 0.022; pts.push(f.x0, y, zz, f.x0 + a, y, zz - a * 0.45, f.x0, y, zz, f.x0 + a, y, zz + a * 0.45, f.x1, y, zz, f.x1 - a, y, zz - a * 0.45, f.x1, y, zz, f.x1 - a, y, zz + a * 0.45);
          const gg = new T.BufferGeometry(); gg.setAttribute('position', new T.Float32BufferAttribute(pts, 3)); const ln = new T.LineSegments(gg, dim); ln.userData.t0 = it.t0; dimG.add(ln); });
        S.bpDims = dimG;
        // the title block, lower right of the sheet, as on a real drawing
        const tb = KA.canvasTex(1024, 384, (ctx, w, h) => { ctx.strokeStyle = '#ffffff'; ctx.lineWidth = 5; ctx.strokeRect(6, 6, w - 12, h - 12);
          ctx.lineWidth = 2.5; ctx.beginPath(); ctx.moveTo(6, h * 0.58); ctx.lineTo(w - 6, h * 0.58); ctx.moveTo(w * 0.62, h * 0.58); ctx.lineTo(w * 0.62, h - 6); ctx.stroke();
          ctx.fillStyle = '#ffffff'; ctx.textBaseline = 'middle'; ctx.font = '700 70px "Inter", sans-serif';
          let tt = String(C.title || C.kicker || 'Explainer').toUpperCase(); while (ctx.measureText(tt).width > w - 60 && tt.length > 4) tt = tt.slice(0, -1);
          ctx.fillText(tt, 30, h * 0.3); ctx.font = '500 40px "Inter", sans-serif'; ctx.fillText(String(C.kicker || '').toUpperCase().slice(0, 26), 30, h * 0.79);
          ctx.fillText('SHEET 1 OF 1', w * 0.65, h * 0.79); }, {});
        const tbm = new T.Mesh(new T.PlaneGeometry(0.72, 0.27), new T.MeshBasicMaterial({ map: tb, transparent: true, depthWrite: false }));
        tbm.rotation.x = -Math.PI / 2; tbm.userData.plate = true; const xr = Math.max(...solid.map((it) => foot(it).x1), 0.3); tbm.position.set(xr - 0.3, 0.003, DEPTH + 0.36); world.add(tbm);
      }
      const fs = solid.map(foot), cx = fs.length ? (Math.min(...fs.map((f) => f.x0)) + Math.max(...fs.map((f) => f.x1))) / 2 : 0;
      const span = fs.length ? Math.max(...fs.map((f) => f.x1)) - Math.min(...fs.map((f) => f.x0)) : 0.6, topY = Math.max(0.35, ...items.map((it) => it.top));
      const R = RENDER[LOOKNAME], fov = PORTRAIT ? R.fov + 6 : R.fov, lens = Math.tan(15 * Math.PI / 180) / Math.tan(fov * Math.PI / 360);
      const dist0 = ((PORTRAIT ? 1.2 : 0.85) + span * (PORTRAIT ? 1.9 : 1.05)) * lens;
      const CAM = ['dolly', 'orbit', 'crane', 'track'].includes(C.camera) ? C.camera : 'dolly';
      // an Asset Bible location stands behind the whole scene, centred on the framing and big enough to fill the view
      items.filter((it) => it.g.userData.backdrop).forEach((it) => {
        const zb = -DEPTH * 2.6, vw = 2 * (dist0 + Math.abs(zb)) * Math.tan(fov * Math.PI / 360) * (W / H) * 1.2;
        const s = Math.max(1, vw / it.g.userData.bw); it.g.scale.setScalar(s);
        it.g.position.set(cx, Math.min(0, 0.3 - it.g.userData.bh * s / 2), zb);
      });
      // each look's camera habit, from its reference: glass at eye level (the band shines through), paper and clay a little
      // above, blueprint and the white model looking down onto the sheet / board
      const HEIGHT = { glass: [0.42, 0.36], paper: [0.62, 0.5], clay: [0.55, 0.45], neon: [0.48, 0.42], blueprint: [1.0, 0.82], model: [0.85, 0.7] }[LOOKNAME];
      if (ROOM) { HEIGHT[0] = 0.3; HEIGHT[1] = 0.24; }   // inside a place: a low, standing camera, not one looking down at a table
      items.forEach((it) => { if (!it.g.userData.absolute) it.g.position.copy(it.home); });

      const update = (t) => {
        items.forEach((it) => {
          const u = K.easeOut(K.seg(t, it.t0, it.t0 + 0.8)), g = it.g; g.visible = t >= it.t0 - 0.02;
          if (!g.userData.absolute) {
            g.position.copy(it.home);
            if (it.motion === 'rise') g.position.y = K.lerp(-it.top - 0.05, 0, u);
            else if (it.motion === 'drop') g.position.y = K.lerp(1.4, 0, K.back(K.seg(t, it.t0, it.t0 + 0.9), 1.1));
            else if (it.motion === 'fly') { g.position.x = K.lerp(it.home.x - 1.8, it.home.x, u); g.position.y = K.lerp(0.35, 0, u); }
            else if (it.motion === 'grow') g.scale.setScalar(Math.max(0.001, K.back(K.seg(t, it.t0, it.t0 + 0.8))) * it.sc);
          }
          if (g.userData.tick) g.userData.tick(t);
        });
        if (S.bpDims) S.bpDims.children.forEach((ln) => { ln.visible = t >= ln.userData.t0 + 0.6; });
        const u = K.ease(K.seg(t, 0.2, D)), drift = Math.sin(t * 0.3) * 0.03; let ty = Math.min(0.34, topY * 0.58);
        const yy = (PORTRAIT ? 0.12 : 0) + K.lerp(HEIGHT[0], HEIGHT[1], u);
        let x = cx + drift + K.lerp(0, 0.08, u), y = yy, z = K.lerp(dist0, dist0 * 0.8, u);
        if (CAM === 'orbit') { const a = K.lerp(-0.3, 0.3, u); x = cx + Math.sin(a) * dist0 * 0.9; z = Math.cos(a) * dist0 * 0.9; }
        else if (CAM === 'crane') { y = K.lerp(yy + 0.9, yy, u); z = dist0 * 0.9; }
        else if (CAM === 'track') { x = cx + K.lerp(-0.35, 0.35, u); z = dist0 * 0.88; }
        if (ROOM && !solid.length) ty = 0.12;
        if (LOOKNAME === 'blueprint' && !ROOM) {   // looking down onto the sheet, a slow crane in, like reading a drawing on the table
          ty = 0.04; y = K.lerp(dist0 * 1.25, dist0 * 1.05, u); z = K.lerp(dist0 * 0.62, dist0 * 0.5, u) + 0.15; x = cx + drift;
        }
        KA.look(camera, [x * U, y * U, z * U], [cx * U, ty * U, 0.12 * U], fov);
        KA.focus(camera, [cx * U, ty * U, 0], LOOKNAME === 'blueprint' ? 0 : 0.03);
      };
      const overlay = (g, t, w, h) => {                                // a small caption, lower left, on a panel; never a wall of words
      const words = (txt, n) => { txt = String(txt || '').replace(/\s+/g, ' ').trim(); if (txt.length <= n) return txt;
        const cut = txt.slice(0, n + 1).replace(/\s+\S*$/, ''); return (cut || txt.slice(0, n)).replace(/[,;:\-]+$/, '') + '\u2026'; };
      // owner 2026-12-02: the panel sat on the captions and its line repeated the narration they already show: title and
      // kicker only, top left, clear of the caption band (and of faces, which a STAGE scene never has)
      const title = words(C.title, 40), kick = words(String(C.kicker || '').toUpperCase(), 28), line0 = '';
      if (!title && !line0) return;
      const a = C.steady ? 1 : Math.min(K.seg(t, 0.2, 0.7), 1); if (a <= 0) return;   // steady: a later scene of a sequence
      const u = Math.min(w, h) / 1080, x = (PORTRAIT ? 64 : 80) * u, pad = 22 * u, maxW = Math.min(w - x * 2 - pad * 2, (PORTRAIT ? 940 : 1100) * u);
      const font = (wt, sz) => { g.font = `${wt} ${Math.round(sz)}px ${SANS}`; };
      let ts = (PORTRAIT ? 70 : 58) * u; font(700, ts); while (title && g.measureText(title).width > maxW && ts > 26 * u) { ts -= 2; font(700, ts); }
      const ls = (PORTRAIT ? 38 : 31) * u; font(500, ls);
      const rows = []; let cur = '';                       // the line wraps at word boundaries, at most two rows
      for (const wd of line0.split(' ').filter(Boolean)) { const tryL = cur ? cur + ' ' + wd : wd;
        if (g.measureText(tryL).width <= maxW || !cur) cur = tryL; else { rows.push(cur); cur = wd; } }
      if (cur) rows.push(cur);
      if (rows.length > 2) { let r2 = rows[1]; while (r2 && g.measureText(r2 + ' \u2026').width > maxW) r2 = r2.replace(/\s*\S+$/, ''); rows.length = 2; rows[1] = (r2 || rows[1]) + ' \u2026'; }
      const ks = 24 * u, gap = 10 * u;
      const hh = (kick ? ks + gap : 0) + (title ? ts : 0) + rows.length * (ls * 1.3) + (title && rows.length ? gap : 0);
      font(700, ts); let ww = title ? g.measureText(title).width : 0; font(500, ls); rows.forEach((r) => { ww = Math.max(ww, g.measureText(r).width); });
      font(800, ks); ww = Math.max(ww, g.measureText(kick).width);
      const top = (PORTRAIT ? 220 : 70) * u + pad;
      const dark = LOOKNAME === 'glass' || LOOKNAME === 'neon' || LOOKNAME === 'blueprint';
      g.globalAlpha = a;
      g.fillStyle = dark ? 'rgba(4,6,10,0.62)' : 'rgba(250,244,232,0.9)';  // a smoked panel on dark looks, a paper one on light looks
      const px0 = x - pad, py0 = top - pad, pw = ww + pad * 2, ph = hh + pad * 1.7, rr = 14 * u;
      g.beginPath(); g.moveTo(px0 + rr, py0); g.arcTo(px0 + pw, py0, px0 + pw, py0 + ph, rr); g.arcTo(px0 + pw, py0 + ph, px0, py0 + ph, rr);
      g.arcTo(px0, py0 + ph, px0, py0, rr); g.arcTo(px0, py0, px0 + pw, py0, rr); g.closePath(); g.fill();
      const ink = dark ? '#ffffff' : '#1f1812', accent = dark ? L.accent : '#b8401c';
      g.textBaseline = 'top'; let y = top;
      if (kick) { g.fillStyle = accent; font(800, ks); g.fillText(kick, x, y); y += ks + gap; }
      if (title) { g.fillStyle = ink; font(700, ts); g.fillText(title, x, y); y += ts + (rows.length ? gap : 0); }
      g.fillStyle = ink; g.globalAlpha = a * 0.9; font(500, ls); rows.forEach((r) => { g.fillText(r, x, y); y += ls * 1.3; });
      g.globalAlpha = 1;
    };
      return { update, overlay };
    },

    sound(k) {
      OBJ.forEach((o, i) => k.tone(enterOf(o, i) + 0.1, { f: [660, 784, 988, 1175][i % 4] * (LOOKNAME === 'neon' ? 0.5 : 1), dur: 0.6, gain: 0.07, pan: i % 2 ? 0.35 : -0.35, a: 0.01 }));
    },
  });
})();
