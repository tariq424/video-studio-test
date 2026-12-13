// Scene library (owner 2026-12-12: "Stop having the LLM write custom Three.js code from scratch for every beat ... build a library of
// pre-written, parameterized Three.js templates ... the pipeline passes those images as data into the template").
// Pre-written, frozen templates. The ONLY input is data: a list of picture URLs, the length and a seed. Nothing is generated per beat,
// so nothing can be hallucinated: the geometry is fixed, the pictures are the beat's own checked pictures.
//   carousel     - pictures on a turning ring; each one swings to the front in turn, soft reflections below
//   pano_wall    - pictures side by side on the inside of a curved wall; the camera pans along it
//   screen_grid  - a grid of floating screens; the camera starts wide and pushes in on the hero screen
//   seed_fill    - ONE seed picture filling the frame: a slow push with a drift, a light sweep and dust in front (2026-12-13)
//   seed_float   - ONE seed picture on a framed panel over a dark copy of itself; the camera orbits it slowly (2026-12-13)
// The seed templates move the picture as a RIGID plane (owner 2026-12-08: no depth mesh / warp on stills).
// A change to a template's look is a new version (scene_lib.py TEMPLATES), never an edit in place.
import React, { useEffect, useLayoutEffect, useMemo, useState } from "react";
import { useThree } from "@react-three/fiber";
import { AbsoluteFill, cancelRender, continueRender, delayRender, useCurrentFrame, useVideoConfig } from "remotion";
import { ThreeCanvas } from "@remotion/three";
import * as THREE from "three";

export type SceneTemplate = "carousel" | "pano_wall" | "screen_grid" | "seed_fill" | "seed_float";
export type SceneLibProps = { template: SceneTemplate; images: string[]; secs: number; w?: number; h?: number; seed?: number };

const FOV = 35;
const smooth = (a: number, b: number, x: number) => { const t = Math.min(1, Math.max(0, (x - a) / (b - a))); return t * t * (3 - 2 * t); };
const ease = (x: number) => { const t = Math.min(1, Math.max(0, x)); return t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2; };
const halfTan = Math.tan((FOV * Math.PI) / 360);
// camera distance at which a width `w` fills `frac` of the frame
const fitDist = (w: number, h: number, frac: number, aspect: number) => Math.max(w / frac / (2 * halfTan * aspect), h / frac / (2 * halfTan));

// ------------------------------------------------------------------ textures: every picture loaded before the first frame
const useTextures = (srcs: string[]) => {
  const [handle] = useState(() => delayRender("scene_lib textures", { timeoutInMilliseconds: 60000 }));
  const [tex, setTex] = useState<THREE.Texture[] | null>(null);
  useEffect(() => {
    const loader = new THREE.TextureLoader(); loader.setCrossOrigin("anonymous");
    Promise.all(srcs.map((s) => new Promise<THREE.Texture>((ok, bad) => loader.load(s, ok, undefined, () => bad(new Error(`picture not loaded: ${s}`))))))
      .then((ts) => {
        ts.forEach((t) => { t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 8; t.wrapS = t.wrapT = THREE.ClampToEdgeWrapping; t.generateMipmaps = true; t.minFilter = THREE.LinearMipmapLinearFilter; });
        setTex(ts); continueRender(handle);
      })
      .catch((e) => cancelRender(e));
  }, []);  // eslint-disable-line react-hooks/exhaustive-deps
  return tex;
};

// cover-crop a texture onto a panel of aspect `pa` (never stretched); flip for the inside of a cylinder
const cover = (t: THREE.Texture, pa: number, flip = false) => {
  const c = t.clone(); c.needsUpdate = true;
  const img = t.image as { width: number; height: number };
  const ia = img && img.height ? img.width / img.height : pa;
  let rx = 1, ry = 1;
  if (ia > pa) rx = pa / ia; else ry = ia / pa;
  c.repeat.set(flip ? -rx : rx, ry);
  c.offset.set(flip ? (1 - rx) / 2 + rx : (1 - rx) / 2, (1 - ry) / 2);
  return c;
};

const Panel: React.FC<{ t: THREE.Texture; w: number; h: number; reflect?: boolean; frame?: string }> = ({ t, w, h, reflect, frame = "#0b0f18" }) => {
  const map = useMemo(() => cover(t, w / h), [t, w, h]);
  return (
    <group>
      <mesh position={[0, 0, -0.03]}><boxGeometry args={[w + 0.08, h + 0.08, 0.04]} /><meshBasicMaterial color={frame} toneMapped={false} /></mesh>
      <mesh><planeGeometry args={[w, h]} /><meshBasicMaterial map={map} toneMapped={false} /></mesh>
      {reflect ? (
        <mesh position={[0, -h - 0.12, 0]} scale={[1, -1, 1]}>
          <planeGeometry args={[w, h]} /><meshBasicMaterial map={map} toneMapped={false} transparent opacity={0.16} side={THREE.DoubleSide} />
        </mesh>
      ) : null}
    </group>
  );
};

// ------------------------------------------------------------------ carousel
const PW = 3.2, PH = 1.8;
const Carousel: React.FC<{ tex: THREE.Texture[]; secs: number; seed: number }> = ({ tex, secs, seed }) => {
  const f = useCurrentFrame(); const { fps, width, height } = useVideoConfig(); const { camera } = useThree();
  const n = tex.length, step = (2 * Math.PI) / n, R = Math.max(3.0, (n * (PW + 0.7)) / (2 * Math.PI));
  const dir = seed % 2 ? 1 : -1, t = f / fps;
  // picture k faces the camera at t_k; between two it waits, then swings (ease) to the next
  const tk = (k: number) => (secs * (k + 0.5)) / n;
  let pos = 0;
  if (t >= tk(n - 1)) pos = n - 1;
  else if (t > tk(0)) { const k = Math.floor((t / secs) * n - 0.5); const u = (t - tk(k)) / (tk(k + 1) - tk(k)); pos = k + smooth(0.4, 1, u); }
  const rot = -dir * pos * step;
  const aspect = width / height, d0 = fitDist(PW, PH, aspect >= 1 ? 0.76 : 0.92, aspect);
  useLayoutEffect(() => {
    const p = t / secs, d = d0 * (1.12 - 0.12 * ease(p));
    camera.position.set(0.35 * Math.sin(p * Math.PI) * dir, 0.32 + 0.18 * p, R + d); camera.lookAt(0, 0.05, R); camera.updateProjectionMatrix();
  }, [f, camera, d0, R, secs, dir, t]);
  return (
    <group rotation={[0, rot, 0]}>
      {tex.map((x, i) => { const a = dir * i * step; return <group key={i} position={[R * Math.sin(a), 0, R * Math.cos(a)]} rotation={[0, a, 0]}><Panel t={x} w={PW} h={PH} reflect /></group>; })}
    </group>
  );
};

// ------------------------------------------------------------------ curved panoramic wall (camera inside, panning along)
const PanoWall: React.FC<{ tex: THREE.Texture[]; secs: number; seed: number }> = ({ tex, secs, seed }) => {
  const f = useCurrentFrame(); const { fps, width, height } = useVideoConfig(); const { camera } = useThree();
  const n = tex.length, R = 6, H = 3.0, W = (H * 16) / 9, gap = 0.12, arc = (W + gap) / R;
  const dir = seed % 2 ? 1 : -1, span = arc * (n - 1);
  const maps = useMemo(() => tex.map((t) => cover(t, W / H, true)), [tex, W, H]);
  const aspect = width / height;
  useLayoutEffect(() => {
    const p = ease(f / fps / secs);
    const yaw = dir * (-span / 2 + span * p);
    const back = aspect >= 1 ? 0.6 - 0.5 * p : 0.2;   // a slow push toward the wall while panning
    camera.position.set(-Math.sin(yaw) * back, 0.1, -Math.cos(yaw) * back);
    camera.lookAt(Math.sin(yaw) * R, 0, Math.cos(yaw) * R); camera.updateProjectionMatrix();
  }, [f, fps, secs, camera, dir, span, aspect]);
  return (
    <group>
      {maps.map((m, i) => {
        const c = dir * (-span / 2 + arc * i);
        return (
          <group key={i}>
            <mesh><cylinderGeometry args={[R, R, H, 48, 1, true, c - W / R / 2, W / R]} /><meshBasicMaterial map={m} side={THREE.BackSide} toneMapped={false} /></mesh>
            <mesh><cylinderGeometry args={[R + 0.02, R + 0.02, H + 0.1, 48, 1, true, c - (W + 0.1) / R / 2, (W + 0.1) / R]} /><meshBasicMaterial color="#0b0f18" side={THREE.BackSide} toneMapped={false} /></mesh>
          </group>
        );
      })}
      <mesh position={[0, -H / 2 - 0.02, 0]} rotation={[-Math.PI / 2, 0, 0]}><circleGeometry args={[R, 64]} /><meshBasicMaterial color="#121a2a" toneMapped={false} /></mesh>
    </group>
  );
};

// ------------------------------------------------------------------ grid of floating screens (wide, then push in on the hero)
const ScreenGrid: React.FC<{ tex: THREE.Texture[]; secs: number; seed: number }> = ({ tex, secs, seed }) => {
  const f = useCurrentFrame(); const { fps, width, height } = useVideoConfig(); const { camera } = useThree();
  const n = tex.length, cols = n <= 4 ? 2 : 3, rows = Math.ceil(n / cols), g = 0.35;
  const gw = cols * PW + (cols - 1) * g, gh = rows * PH + (rows - 1) * g;
  const at = (i: number): [number, number] => [-gw / 2 + PW / 2 + (i % cols) * (PW + g), gh / 2 - PH / 2 - Math.floor(i / cols) * (PH + g)];
  const hero = Math.min(n - 1, Math.floor((rows - 1) / 2) * cols + Math.floor((cols - 1) / 2) + (seed % 2 && cols === 2 ? 1 : 0));
  const aspect = width / height, t = f / fps, p = ease(t / secs);
  const dWide = fitDist(gw, gh, 0.92, aspect), dClose = fitDist(PW, PH, aspect >= 1 ? 0.8 : 0.95, aspect);
  const [hx, hy] = at(hero), side = seed % 2 ? 1 : -1;
  useLayoutEffect(() => {
    const d = dWide + (dClose - dWide) * p;
    camera.position.set(hx * p + side * 0.8 * Math.sin(p * Math.PI), hy * p + 0.1, d); camera.lookAt(hx * p, hy * p, 0); camera.updateProjectionMatrix();
  }, [f, camera, dWide, dClose, hx, hy, p, side]);
  return (
    <group>
      {tex.map((x, k) => {
        // the beat's main picture (k = 0) sits in the hero slot the camera ends on; the others fill the remaining slots in order
        const i = k === 0 ? hero : (k <= hero ? k - 1 : k);
        const [px, py] = at(i), bob = 0.05 * Math.sin(2 * Math.PI * (t * 0.22 + i * 0.37)), yaw = 0.06 * Math.sin(2 * Math.PI * (t * 0.13 + i * 0.21));
        return <group key={k} position={[px, py + bob, i === hero ? 0.15 : 0]} rotation={[0, yaw, 0]}><Panel t={x} w={PW} h={PH} frame={i === hero ? "#2a3c5a" : "#0b0f18"} /></group>;
      })}
    </group>
  );
};

// ------------------------------------------------------------------ one seed picture (owner 2026-12-13: "Flow could just make seed
// images and used for other renditions"; ".js renditions because they are quicker")
const rng = (seed: number) => { let a = (seed * 9301 + 49297) >>> 0; return () => { a = (Math.imul(a, 1664525) + 1013904223) >>> 0; return a / 4294967296; }; };

const Dust: React.FC<{ t: number; seed: number; n?: number }> = ({ t, seed, n = 160 }) => {
  const geo = useMemo(() => {
    const r = rng(seed + 7), p = new Float32Array(n * 3);
    for (let i = 0; i < n; i++) { p[i * 3] = (r() - 0.5) * 9; p[i * 3 + 1] = (r() - 0.5) * 5; p[i * 3 + 2] = 0.4 + r() * 3.0; }
    const g = new THREE.BufferGeometry(); g.setAttribute("position", new THREE.BufferAttribute(p, 3)); return g;
  }, [seed, n]);
  return (
    <points geometry={geo} position={[0.09 * t, 0.035 * t, 0]}>
      <pointsMaterial size={0.016} color="#fff2dc" transparent opacity={0.32} depthWrite={false} toneMapped={false} />
    </points>
  );
};

const Sweep: React.FC<{ p: number; w: number; h: number }> = ({ p, w, h }) => {
  const map = useMemo(() => {
    const c = document.createElement("canvas"); c.width = 256; c.height = 4;
    const g = c.getContext("2d")!; const gr = g.createLinearGradient(0, 0, 256, 0);
    gr.addColorStop(0, "rgba(255,240,220,0)"); gr.addColorStop(0.5, "rgba(255,240,220,1)"); gr.addColorStop(1, "rgba(255,240,220,0)");
    g.fillStyle = gr; g.fillRect(0, 0, 256, 4); const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; return t;
  }, []);
  const x = -w + 2 * w * smooth(0.15, 0.85, p);
  return <mesh position={[x, 0, 0.02]} rotation={[0, 0, 0.18]}><planeGeometry args={[w * 0.45, h * 1.6]} />
    <meshBasicMaterial map={map} transparent opacity={0.09} blending={THREE.AdditiveBlending} depthWrite={false} toneMapped={false} /></mesh>;
};

const SeedFill: React.FC<{ tex: THREE.Texture[]; secs: number; seed: number }> = ({ tex, secs, seed }) => {
  const f = useCurrentFrame(); const { fps, width, height } = useVideoConfig(); const { camera } = useThree();
  const aspect = width / height, H = 3.0, W = H * aspect;
  const map = useMemo(() => cover(tex[0], W / H), [tex, W, H]);
  const t = f / fps, p = ease(t / secs), dir = seed % 2 ? 1 : -1, d0 = fitDist(W, H, 1.0, aspect) * 0.93;   // 7% overscan: no edge shows
  useLayoutEffect(() => {
    const d = d0 * (1 - 0.1 * p), x = dir * 0.12 * (p - 0.5), y = 0.05 * (0.5 - p);
    camera.position.set(x, y, d); camera.lookAt(x * 0.6, y * 0.6, 0); camera.updateProjectionMatrix();
  }, [f, camera, d0, p, dir]);
  return (
    <group>
      <mesh><planeGeometry args={[W, H]} /><meshBasicMaterial map={map} toneMapped={false} /></mesh>
      <Sweep p={t / secs} w={W} h={H} />
      <Dust t={t} seed={seed} />
    </group>
  );
};

const SeedFloat: React.FC<{ tex: THREE.Texture[]; secs: number; seed: number }> = ({ tex, secs, seed }) => {
  const f = useCurrentFrame(); const { fps, width, height } = useVideoConfig(); const { camera } = useThree();
  const aspect = width / height, W = 3.6, H = W / (16 / 9);
  const back = useMemo(() => cover(tex[0], 16 / 9), [tex]);
  const t = f / fps, p = ease(t / secs), dir = seed % 2 ? 1 : -1;
  const d = fitDist(W, H, aspect >= 1 ? 0.8 : 0.95, aspect);
  useLayoutEffect(() => {
    const yaw = dir * (-0.22 + 0.44 * p), r = d * (1.06 - 0.08 * p);
    camera.position.set(Math.sin(yaw) * r, 0.18 - 0.1 * p, Math.cos(yaw) * r); camera.lookAt(0, 0, 0); camera.updateProjectionMatrix();
  }, [f, camera, d, p, dir]);
  return (
    <group>
      <mesh position={[0, 0, -2.2]}><planeGeometry args={[W * 2.4, H * 2.4]} /><meshBasicMaterial map={back} color="#3a3f4a" toneMapped={false} /></mesh>
      <group position={[0, 0.05 * Math.sin(2 * Math.PI * t * 0.08), 0]}><Panel t={tex[0]} w={W} h={H} reflect frame="#1d2636" /></group>
      <Dust t={t} seed={seed} n={110} />
    </group>
  );
};

const BG: Record<SceneTemplate, string> = {
  carousel: "radial-gradient(ellipse at 50% 40%, #24324d 0%, #0c1120 70%)",
  pano_wall: "linear-gradient(#0d1322, #070a12)",
  screen_grid: "radial-gradient(ellipse at 50% 50%, #1c2a44 0%, #080c16 75%)",
  seed_fill: "#05070c",
  seed_float: "radial-gradient(ellipse at 50% 45%, #1e2638 0%, #06080e 75%)",
};

export const SceneLib: React.FC<SceneLibProps> = ({ template, images, secs, seed = 0 }) => {
  const { width, height } = useVideoConfig();
  const tex = useTextures(images);
  const T = template === "pano_wall" ? PanoWall : template === "screen_grid" ? ScreenGrid : template === "seed_fill" ? SeedFill
    : template === "seed_float" ? SeedFloat : Carousel;
  return (
    <AbsoluteFill style={{ background: BG[template] || BG.carousel }}>
      {tex ? (
        <ThreeCanvas width={width} height={height} gl={{ antialias: true, preserveDrawingBuffer: true, alpha: true }} camera={{ fov: FOV, near: 0.05, far: 200 }}>
          <T tex={tex} secs={Math.max(1, secs)} seed={seed} />
        </ThreeCanvas>
      ) : null}
      <AbsoluteFill style={{ background: "radial-gradient(ellipse at 50% 50%, rgba(0,0,0,0) 60%, rgba(0,0,0,0.45) 100%)" }} />
    </AbsoluteFill>
  );
};
