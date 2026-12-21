// "Diorama" 3D style, version 2 (owner, 2026-12-21: "why is the rendering of this three js so crude? what happened to shading
// and smoothing?"). diorama-v1 (Diorama.tsx) stays frozen; v2 is its own composition:
// - smooth shading everywhere, bevelled / rounded geometry (no flat facets, no raw boxes)
// - image-based light (a soft studio environment, PMREM), ACES filmic tone mapping, soft shadows, a rim light
// - a soft contact shadow under every prop (fake ambient occlusion, one shared gradient texture)
// - more props that news lines need: a stock chart (up / down), a microchip, a Capitol, a bank, a bridge, a ship, a plane,
//   a refinery, a drone, a coin stack - besides v1's house, factory, tree, car, truck, tower, person, box, windmill, tank
// Original code (no downloaded models or style kits); deterministic: the same spec always renders the same frames.
import React, { useLayoutEffect, useMemo } from "react";
import { useThree } from "@react-three/fiber";
import { AbsoluteFill, interpolate, useCurrentFrame, useVideoConfig, Easing } from "remotion";
import { ThreeCanvas } from "@remotion/three";
import * as THREE from "three";
import { RoomEnvironment } from "three/examples/jsm/environments/RoomEnvironment.js";

export type Dio2Kind = "house" | "factory" | "tree" | "car" | "truck" | "tower" | "person" | "box" | "windmill" | "tank"
  | "chart" | "chip" | "capitol" | "bank" | "bridge" | "ship" | "plane" | "refinery" | "drone" | "coins";
export type Dio2Prop = { kind: Dio2Kind; label?: string; color?: string; trend?: "up" | "down" };
export type Diorama2Spec = { style?: "diorama2"; title?: string; props: Dio2Prop[]; sky?: string; seed?: number; mood?: "day" | "dusk" };

const rnd = (s: number) => { const x = Math.sin(s * 9301 + 49297) * 233280; return x - Math.floor(x); };

// ---------------------------------------------------------------- materials and rounded geometry
const Mat: React.FC<{ c: string; r?: number; m?: number; e?: string; ei?: number }> = ({ c, r = 0.55, m = 0, e, ei = 0 }) =>
  <meshStandardMaterial color={c} roughness={r} metalness={m} emissive={e || "#000000"} emissiveIntensity={ei} />;

const rboxCache = new Map<string, THREE.BufferGeometry>();
function rbox(w: number, h: number, d: number, r = 0.06): THREE.BufferGeometry {
  const k = [w, h, d, r].map((x) => x.toFixed(3)).join(",");
  const hit = rboxCache.get(k); if (hit) return hit;
  r = Math.min(r, w / 2 - 0.002, h / 2 - 0.002, d / 2 - 0.002);
  // the bevel grows the outline by r on every side: the shape is the INNER rectangle, so the result is exactly w x h x d
  const iw = w - 2 * r, ih = h - 2 * r, q = Math.min(r * 0.6, iw / 2 - 0.0005, ih / 2 - 0.0005), x = -iw / 2 + q, y = -ih / 2 + q, jw = iw - 2 * q, jh = ih - 2 * q;
  const s = new THREE.Shape();
  s.moveTo(x, y - q); s.lineTo(x + jw, y - q); s.quadraticCurveTo(x + jw + q, y - q, x + jw + q, y);
  s.lineTo(x + jw + q, y + jh); s.quadraticCurveTo(x + jw + q, y + jh + q, x + jw, y + jh + q);
  s.lineTo(x, y + jh + q); s.quadraticCurveTo(x - q, y + jh + q, x - q, y + jh); s.lineTo(x - q, y); s.quadraticCurveTo(x - q, y - q, x, y - q);
  const g = new THREE.ExtrudeGeometry(s, { depth: Math.max(0.001, d - 2 * r), bevelEnabled: true, bevelSegments: 4, steps: 1, bevelSize: r, bevelThickness: r, curveSegments: 6 });
  g.translate(0, 0, -(d - 2 * r) / 2); g.computeVertexNormals();
  rboxCache.set(k, g); return g;
}
const RBox: React.FC<{ s: [number, number, number]; p?: [number, number, number]; r?: number; c: string; rot?: [number, number, number]; rough?: number; metal?: number; e?: string; ei?: number }> =
  ({ s, p = [0, 0, 0], r = 0.06, c, rot, rough, metal, e, ei }) => (
    <mesh castShadow receiveShadow position={p} rotation={rot} geometry={rbox(s[0], s[1], s[2], r)}><Mat c={c} r={rough} m={metal} e={e} ei={ei} /></mesh>
  );

// soft contact shadow (one radial gradient, shared)
let _ao: THREE.Texture | null = null;
function aoTex(): THREE.Texture {
  if (_ao) return _ao;
  const cv = document.createElement("canvas"); cv.width = cv.height = 128; const g = cv.getContext("2d")!;
  const gr = g.createRadialGradient(64, 64, 4, 64, 64, 64); gr.addColorStop(0, "rgba(0,0,0,0.55)"); gr.addColorStop(0.55, "rgba(0,0,0,0.22)"); gr.addColorStop(1, "rgba(0,0,0,0)");
  g.fillStyle = gr; g.fillRect(0, 0, 128, 128); _ao = new THREE.CanvasTexture(cv); return _ao;
}
const Contact: React.FC<{ w: number; d?: number }> = ({ w, d }) => (
  <mesh position={[0, 0.012, 0]} rotation={[-Math.PI / 2, 0, 0]} renderOrder={1}>
    <planeGeometry args={[w, d ?? w]} /><meshBasicMaterial map={aoTex()} transparent depthWrite={false} />
  </mesh>
);

// ---------------------------------------------------------------- props
const Tree: React.FC<{ p?: [number, number, number]; s?: number; c?: string; seed?: number }> = ({ p = [0, 0, 0], s = 1, c = "#4aa35a", seed = 1 }) => (
  <group position={p} scale={s}>
    <mesh castShadow position={[0, 0.28, 0]}><cylinderGeometry args={[0.055, 0.085, 0.56, 14]} /><Mat c="#7a5434" r={0.8} /></mesh>
    {[[0, 0.78, 0, 0.36], [0.16, 0.98, 0.06, 0.25], [-0.14, 0.94, -0.05, 0.24], [0.02, 1.16, -0.02, 0.2]].map(([x, y, z, r], i) =>
      <mesh key={i} castShadow position={[x, y, z]}><sphereGeometry args={[r * (0.92 + rnd(seed + i) * 0.16), 28, 20]} /><Mat c={c} r={0.7} /></mesh>)}
  </group>
);
const House: React.FC<{ c?: string }> = ({ c = "#efe0c6" }) => (
  <group>
    <RBox s={[0.95, 0.72, 0.74]} p={[0, 0.36, 0]} c={c} r={0.05} />
    <mesh castShadow position={[0, 0.94, 0]} rotation={[0, 0, 0]}>
      <cylinderGeometry args={[0.0, 0.62, 0.42, 4, 1]} /><Mat c="#c4523a" r={0.6} />
    </mesh>
    <RBox s={[0.2, 0.2, 0.04]} p={[0.22, 0.38, 0.38]} c="#ffe09a" e="#ffb94a" ei={0.5} r={0.02} />
    <RBox s={[0.18, 0.36, 0.04]} p={[-0.22, 0.2, 0.38]} c="#6b4426" r={0.02} />
  </group>
);
const Factory: React.FC<{ c?: string }> = ({ c = "#7c9cc0" }) => (
  <group>
    <RBox s={[1.35, 0.8, 0.85]} p={[0, 0.4, 0]} c={c} r={0.06} />
    {[-0.42, 0, 0.42].map((x, i) => <RBox key={i} s={[0.38, 0.3, 0.82]} p={[x, 0.92, 0]} rot={[0, 0, Math.PI / 5]} c="#516f92" r={0.04} />)}
    <mesh castShadow position={[0.52, 1.2, -0.22]}><cylinderGeometry args={[0.085, 0.11, 1.0, 20]} /><Mat c="#9aa0aa" r={0.45} m={0.3} /></mesh>
    {[0, 1, 2].map((i) => <RBox key={i} s={[0.22, 0.14, 0.03]} p={[-0.4 + i * 0.4, 0.42, 0.44]} c="#cfe6ff" e="#9cc8ff" ei={0.25} r={0.015} />)}
  </group>
);
const Car: React.FC<{ c?: string; long?: boolean }> = ({ c = "#e0432f", long }) => (
  <group>
    <RBox s={[long ? 1.15 : 0.74, 0.24, 0.38]} p={[0, 0.17, 0]} c={c} r={0.08} rough={0.3} metal={0.2} />
    <RBox s={[long ? 0.5 : 0.4, 0.22, 0.34]} p={[long ? -0.27 : -0.04, 0.37, 0]} c={long ? "#f2f2f2" : c} r={0.07} rough={0.3} metal={0.2} />
    {[-1, 1].flatMap((sx) => [-1, 1].map((sz) => <mesh key={`${sx}${sz}`} castShadow position={[sx * (long ? 0.38 : 0.24), 0.08, sz * 0.19]} rotation={[Math.PI / 2, 0, 0]}><cylinderGeometry args={[0.085, 0.085, 0.07, 24]} /><Mat c="#1d1f22" r={0.8} /></mesh>))}
  </group>
);
const Tower: React.FC<{ c?: string }> = ({ c = "#dfe3ea" }) => (
  <group>
    <mesh castShadow position={[0, 0.9, 0]}><cylinderGeometry args={[0.12, 0.24, 1.8, 28]} /><Mat c={c} r={0.4} m={0.2} /></mesh>
    {[0.6, 1.1, 1.5].map((y, i) => <mesh key={i} castShadow position={[0, y, 0]}><torusGeometry args={[0.2 - i * 0.03, 0.025, 10, 32]} /><Mat c="#9aa3b0" m={0.4} r={0.35} /></mesh>)}
    <mesh castShadow position={[0, 1.92, 0]}><sphereGeometry args={[0.17, 32, 24]} /><Mat c="#ff6b4a" e="#ff4a2a" ei={0.6} r={0.3} /></mesh>
  </group>
);
const Person: React.FC<{ c?: string }> = ({ c = "#3a6fd8" }) => (
  <group>
    <mesh castShadow position={[0, 0.22, 0]}><capsuleGeometry args={[0.095, 0.24, 8, 20]} /><Mat c={c} /></mesh>
    <mesh castShadow position={[0, 0.5, 0]}><sphereGeometry args={[0.095, 28, 20]} /><Mat c="#f0c9a0" /></mesh>
  </group>
);
const Box: React.FC<{ c?: string }> = ({ c = "#c99a58" }) => (
  <group>{[[0, 0.15, 0], [0.33, 0.15, 0.05], [0.15, 0.45, 0.02]].map((p, i) => <RBox key={i} s={[0.3, 0.3, 0.3]} p={p as any} c={c} r={0.03} />)}</group>
);
const Windmill: React.FC<{ c?: string; f: number }> = ({ c = "#f4f4f4", f }) => (
  <group>
    <mesh castShadow position={[0, 0.8, 0]}><cylinderGeometry args={[0.045, 0.085, 1.6, 20]} /><Mat c={c} r={0.4} /></mesh>
    <mesh castShadow position={[0, 1.6, 0.06]}><sphereGeometry args={[0.07, 20, 14]} /><Mat c={c} /></mesh>
    <group position={[0, 1.6, 0.1]} rotation={[0, 0, f * 0.05]}>{[0, 1, 2].map((i) => <group key={i} rotation={[0, 0, (i * 2 * Math.PI) / 3]}><RBox s={[0.08, 0.9, 0.02]} p={[0, 0.45, 0]} c={c} r={0.009} /></group>)}</group>
  </group>
);
const Tank: React.FC<{ c?: string }> = ({ c = "#a9bccf" }) => (
  <group>
    <mesh castShadow position={[0, 0.45, 0]}><cylinderGeometry args={[0.38, 0.38, 0.9, 40]} /><Mat c={c} r={0.35} m={0.35} /></mesh>
    <mesh castShadow position={[0, 0.9, 0]}><sphereGeometry args={[0.38, 40, 16, 0, Math.PI * 2, 0, Math.PI / 2]} /><Mat c={c} r={0.35} m={0.35} /></mesh>
  </group>
);
// a stock chart standing on the island: bars that grow (up) or shrink (down), with a trend arrow
const Chart: React.FC<{ trend?: "up" | "down"; f: number }> = ({ trend = "down", f }) => {
  const down = trend === "down", col = down ? "#e0463a" : "#2fb36a";
  const base = down ? [1.0, 0.92, 0.78, 0.62, 0.5] : [0.45, 0.58, 0.7, 0.86, 1.02];
  const grow = interpolate(f, [12, 50], [0.15, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: Easing.out(Easing.cubic) });
  return (
    <group>
      <RBox s={[1.45, 0.06, 0.5]} p={[0, 0.03, 0]} c="#2c3442" r={0.025} />
      {base.map((h, i) => { const hh = Math.max(0.05, h * (down ? 1 : grow)) * (down ? (1 - (1 - grow) * (i / 4) * 0.5) : 1);
        return <RBox key={i} s={[0.2, hh, 0.22]} p={[-0.56 + i * 0.28, 0.06 + hh / 2, 0]} c={i === base.length - 1 ? col : "#7f8ea3"} r={0.035} e={i === base.length - 1 ? col : undefined} ei={0.15} />; })}
      <group position={[0, 1.35, 0.05]} rotation={[0, 0, down ? -0.55 : 0.55]}>
        <RBox s={[1.2, 0.08, 0.08]} c={col} r={0.035} e={col} ei={0.3} />
        <mesh castShadow position={[0.66, 0, 0]} rotation={[0, 0, -Math.PI / 2]}><coneGeometry args={[0.13, 0.26, 28]} /><Mat c={col} e={col} ei={0.3} /></mesh>
      </group>
    </group>
  );
};
const Chip: React.FC<{ c?: string }> = ({ c = "#24303d" }) => (
  <group>
    <RBox s={[0.9, 0.12, 0.9]} p={[0, 0.1, 0]} c={c} r={0.04} rough={0.35} />
    <RBox s={[0.5, 0.03, 0.5]} p={[0, 0.175, 0]} c="#b9c3cf" r={0.012} metal={0.8} rough={0.25} />
    {Array.from({ length: 7 }).flatMap((_, i) => [[-0.52, 0.06, -0.36 + i * 0.12, 0], [0.52, 0.06, -0.36 + i * 0.12, 0], [-0.36 + i * 0.12, 0.06, -0.52, 1], [-0.36 + i * 0.12, 0.06, 0.52, 1]].map(([x, y, z, rot], k) =>
      <RBox key={`${i}-${k}`} s={rot ? [0.06, 0.04, 0.2] : [0.2, 0.04, 0.06]} p={[x, y, z]} c="#e0b84e" metal={0.9} rough={0.28} r={0.012} />))}
  </group>
);
const Columns: React.FC<{ n: number; w: number; h: number; z: number; c: string }> = ({ n, w, h, z, c }) => (
  <>{Array.from({ length: n }).map((_, i) => <mesh key={i} castShadow position={[-w / 2 + (w / (n - 1)) * i, 0.12 + h / 2, z]}><cylinderGeometry args={[0.045, 0.05, h, 20]} /><Mat c={c} r={0.5} /></mesh>)}</>
);
const Capitol: React.FC<{ c?: string }> = ({ c = "#f1efe8" }) => (
  <group>
    <RBox s={[1.5, 0.12, 0.8]} p={[0, 0.06, 0]} c="#d9d4c7" r={0.03} />
    <RBox s={[1.3, 0.45, 0.55]} p={[0, 0.34, -0.05]} c={c} r={0.03} />
    <Columns n={6} w={0.9} h={0.42} z={0.27} c={c} />
    <mesh castShadow position={[0, 0.72, -0.05]}><cylinderGeometry args={[0.26, 0.3, 0.28, 40]} /><Mat c={c} /></mesh>
    <mesh castShadow position={[0, 0.86, -0.05]}><sphereGeometry args={[0.27, 40, 20, 0, Math.PI * 2, 0, Math.PI / 2]} /><Mat c={c} r={0.4} /></mesh>
    <mesh castShadow position={[0, 1.2, -0.05]}><cylinderGeometry args={[0.03, 0.05, 0.16, 16]} /><Mat c={c} /></mesh>
  </group>
);
const Bank: React.FC<{ c?: string }> = ({ c = "#ece8de" }) => (
  <group>
    <RBox s={[1.1, 0.12, 0.7]} p={[0, 0.06, 0]} c="#cfc8b8" r={0.03} />
    <RBox s={[0.95, 0.5, 0.45]} p={[0, 0.37, -0.08]} c={c} r={0.03} />
    <Columns n={4} w={0.7} h={0.48} z={0.2} c={c} />
    <mesh castShadow position={[0, 0.8, 0.02]} rotation={[0, Math.PI / 4, 0]} scale={[1, 0.35, 0.45]}><coneGeometry args={[0.72, 0.5, 4]} /><Mat c={c} /></mesh>
  </group>
);
const Bridge: React.FC<{ c?: string }> = ({ c = "#cfd5de" }) => (
  <group>
    <mesh position={[0, 0.02, 0]} rotation={[-Math.PI / 2, 0, 0]}><planeGeometry args={[0.9, 1.0]} /><meshStandardMaterial color="#3f9ad6" roughness={0.12} metalness={0.15} /></mesh>
    <RBox s={[1.6, 0.08, 0.34]} p={[0, 0.36, 0]} c="#666d79" r={0.03} />
    {[-0.5, 0.5].map((x, i) => <RBox key={i} s={[0.14, 0.34, 0.24]} p={[x, 0.17, 0]} c={c} r={0.03} />)}
    {[-0.17, 0.17].map((z, k) => <group key={k} position={[0, 0.4, z]}>
      <mesh castShadow><torusGeometry args={[0.55, 0.025, 10, 48, Math.PI]} /><Mat c={c} m={0.4} r={0.35} /></mesh>
      {[-0.35, -0.12, 0.12, 0.35].map((x, i) => <mesh key={i} position={[x, Math.sqrt(0.55 * 0.55 - x * x) / 2, 0]}><cylinderGeometry args={[0.008, 0.008, Math.sqrt(0.55 * 0.55 - x * x), 6]} /><Mat c={c} m={0.4} /></mesh>)}
    </group>)}
  </group>
);
const Ship: React.FC<{ c?: string }> = ({ c = "#c0392b" }) => (
  <group>
    <mesh position={[0, 0.02, 0]} rotation={[-Math.PI / 2, 0, 0]}><circleGeometry args={[0.85, 48]} /><meshStandardMaterial color="#4fa8dc" roughness={0.15} metalness={0.1} /></mesh>
    <RBox s={[1.3, 0.22, 0.38]} p={[0, 0.14, 0]} c={c} r={0.08} />
    <RBox s={[1.2, 0.06, 0.34]} p={[0, 0.28, 0]} c="#2d3a4a" r={0.02} />
    {[[-0.35, "#2b7bd1"], [-0.05, "#e0a32f"], [0.22, "#3aa35b"]].map(([x, col], i) => <RBox key={i} s={[0.26, 0.16, 0.3]} p={[x as number, 0.39, 0]} c={col as string} r={0.02} />)}
    <RBox s={[0.16, 0.34, 0.28]} p={[0.52, 0.48, 0]} c="#f2f2f2" r={0.03} />
  </group>
);
const Plane: React.FC<{ c?: string; f: number }> = ({ c = "#f3f5f8", f }) => (
  <group position={[0, 1.2 + Math.sin(f / 18) * 0.05, 0]} rotation={[0, 0, 0.08]}>
    <mesh castShadow rotation={[0, 0, Math.PI / 2]}><capsuleGeometry args={[0.12, 1.0, 10, 24]} /><Mat c={c} r={0.3} m={0.2} /></mesh>
    <RBox s={[0.34, 0.04, 1.3]} p={[0.02, -0.02, 0]} c={c} r={0.018} />
    <RBox s={[0.18, 0.03, 0.5]} p={[-0.55, 0.02, 0]} c={c} r={0.012} />
    <RBox s={[0.2, 0.3, 0.03]} p={[-0.56, 0.16, 0]} c="#2b6fd1" r={0.012} />
  </group>
);
const Refinery: React.FC<{ c?: string; f: number }> = ({ c = "#b9c4d0", f }) => (
  <group>
    {[[-0.35, 0, 0.3], [0.1, -0.2, 0.26]].map(([x, z, r], i) => <group key={i} position={[x, 0, z]}><Tank c={c} /></group>)}
    <mesh castShadow position={[0.5, 0.75, 0.2]}><cylinderGeometry args={[0.07, 0.1, 1.5, 20]} /><Mat c="#8e98a6" m={0.4} r={0.4} /></mesh>
    <mesh position={[0.5, 1.6 + Math.sin(f / 4) * 0.02, 0.2]} scale={[1, 1.2 + Math.sin(f / 3) * 0.15, 1]}><coneGeometry args={[0.09, 0.3, 20]} /><meshStandardMaterial color="#ffb347" emissive="#ff7a1a" emissiveIntensity={1.6} transparent opacity={0.9} /></mesh>
    <mesh castShadow position={[-0.1, 0.45, 0.35]} rotation={[0, 0, Math.PI / 2]}><cylinderGeometry args={[0.035, 0.035, 0.9, 12]} /><Mat c="#7d8794" m={0.5} /></mesh>
  </group>
);
const Drone: React.FC<{ c?: string; f: number }> = ({ c = "#3b4552", f }) => (
  <group position={[0, 1.05 + Math.sin(f / 10) * 0.06, 0]}>
    <RBox s={[0.3, 0.1, 0.3]} c={c} r={0.04} rough={0.35} />
    {[[-1, -1], [-1, 1], [1, -1], [1, 1]].map(([x, z], i) => <group key={i} position={[x * 0.25, 0.04, z * 0.25]}>
      <RBox s={[0.26, 0.03, 0.04]} p={[-x * 0.1, -0.02, -z * 0.1]} rot={[0, Math.atan2(z, x), 0]} c={c} r={0.012} />
      <mesh rotation={[0, f * 0.9 + i, 0]}><cylinderGeometry args={[0.13, 0.13, 0.01, 24]} /><meshStandardMaterial color="#9fb0c4" transparent opacity={0.45} /></mesh>
    </group>)}
  </group>
);
const Coins: React.FC<{ c?: string }> = ({ c = "#e8b93a" }) => (
  <group>{[[0, 6], [0.3, 4], [-0.26, 3]].flatMap(([x, n], k) => Array.from({ length: n }).map((_, i) =>
    <mesh key={`${k}-${i}`} castShadow position={[x, 0.04 + i * 0.075, k === 2 ? 0.2 : k === 1 ? -0.12 : 0]}><cylinderGeometry args={[0.15, 0.15, 0.065, 40]} /><Mat c={c} m={0.85} r={0.28} /></mesh>))}</group>
);

const FOOT: Record<string, number> = { house: 1.2, factory: 1.7, tree: 0.9, car: 1.0, truck: 1.4, tower: 0.7, person: 0.4, box: 0.9, windmill: 0.5,
  tank: 0.9, chart: 1.6, chip: 1.3, capitol: 1.8, bank: 1.4, bridge: 0, ship: 0, plane: 0, refinery: 1.3, drone: 0, coins: 0.8 };
const PIN_Y: Record<string, number> = { tower: 2.25, windmill: 2.2, plane: 1.85, drone: 1.6, refinery: 2.05, chart: 1.95, capitol: 1.6,
  chip: 0.85, coins: 1.05, box: 1.05, car: 0.95, truck: 1.0, person: 1.0, ship: 1.05, bridge: 1.35, tank: 1.45 };

// where a label's stem starts (the top of the prop)
const STEM_FROM: Record<string, number> = { house: 1.1, factory: 1.3, tree: 1.5, car: 0.45, truck: 0.5, tower: 2.0, person: 0.6, box: 0.6, windmill: 1.7,
  tank: 1.25, chart: 1.15, chip: 0.2, capitol: 1.25, bank: 0.95, bridge: 0.95, ship: 0.65, plane: 1.35, refinery: 1.75, drone: 1.15, coins: 0.5 };

const Pin: React.FC<{ n: number; text: string; pos: [number, number, number] }> = ({ n, text, pos }) => {
  const tex = useMemo(() => {
    const cv = document.createElement("canvas"); cv.width = 720; cv.height = 168; const g = cv.getContext("2d")!;
    g.shadowColor = "rgba(0,0,0,0.35)"; g.shadowBlur = 14; g.shadowOffsetY = 4;
    g.fillStyle = "#ea5a3a"; g.beginPath(); g.roundRect(78, 36, 620, 96, 48); g.fill();
    g.shadowBlur = 0; g.shadowOffsetY = 0;
    g.fillStyle = "#fff"; g.beginPath(); g.arc(80, 84, 62, 0, Math.PI * 2); g.fill();
    g.fillStyle = "#ea5a3a"; g.font = "900 72px Montserrat, sans-serif"; g.textAlign = "center"; g.textBaseline = "middle"; g.fillText(String(n), 80, 88);
    g.fillStyle = "#fff"; g.textAlign = "left"; let z = 56; g.font = `800 ${z}px Montserrat, sans-serif`;
    const T = text.toUpperCase().slice(0, 18); while (z > 28 && g.measureText(T).width > 520) { z -= 4; g.font = `800 ${z}px Montserrat, sans-serif`; }
    g.fillText(T, 165, 86);
    const t = new THREE.CanvasTexture(cv); t.anisotropy = 8; t.colorSpace = THREE.SRGBColorSpace; return t;
  }, [n, text]);
  return <sprite position={pos} scale={[1.6, 0.373, 1]} renderOrder={10}><spriteMaterial map={tex} depthTest={false} toneMapped={false} /></sprite>;
};

// image-based light: a soft studio environment (built once per page), filmic tone mapping, soft shadows
const Look: React.FC = () => {
  const { gl, scene } = useThree();
  useLayoutEffect(() => {
    gl.toneMapping = THREE.ACESFilmicToneMapping; gl.toneMappingExposure = 1.0; gl.outputColorSpace = THREE.SRGBColorSpace;
    gl.shadowMap.enabled = true; gl.shadowMap.type = THREE.PCFSoftShadowMap;
    const pm = new THREE.PMREMGenerator(gl); const env = pm.fromScene(new RoomEnvironment(), 0.04).texture;
    scene.environment = env; (scene as any).environmentIntensity = 0.45;
    return () => { env.dispose(); pm.dispose(); };
  }, [gl, scene]);
  return null;
};

const Camera: React.FC<{ secs: number }> = ({ secs }) => {
  const f = useCurrentFrame(); const { fps, width, height } = useVideoConfig(); const { camera } = useThree();
  const k = height > width ? 1.8 : 1, up = height > width ? 1.45 : 1;   // portrait: further back and higher so the island fills the tall frame
  useLayoutEffect(() => {
    const p = interpolate(f / fps, [0, secs], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: Easing.inOut(Easing.cubic) });
    const a = -0.5 + p * 0.5, r = 11.5 - p * 1.6, y = 6.0 - p * 1.0;
    camera.position.set(Math.sin(a) * r * k, y * k * up, Math.cos(a) * r * k); camera.lookAt(0, height > width ? 0.25 : 0.65, 0); camera.updateProjectionMatrix();
  }, [f, fps, secs, camera, k, up]);
  return null;
};

function islandGeom(): THREE.BufferGeometry { return rbox(6.4, 0.24, 4.4, 0.12); }

const Island: React.FC<{ spec: Diorama2Spec; f: number }> = ({ spec, f }) => {
  const seed = spec.seed ?? 7;
  const slots: [number, number][] = [[-1.7, 0.2], [1.6, 0.3], [0, -1.0], [-0.4, 1.3], [2.1, -1.2], [-2.2, -1.3], [1.0, 1.4], [-0.9, -1.5]];
  const props = (spec.props || []).slice(0, 8);
  const trees = useMemo(() => Array.from({ length: 18 }, (_, i) => {
    const a = rnd(seed + i) * Math.PI * 2, d = 1.1 + rnd(seed + i * 3) * 1.6;
    return { p: [Math.cos(a) * d * 1.25, 0, Math.sin(a) * d] as [number, number, number], s: 0.55 + rnd(seed + i * 5) * 0.55, c: ["#3f9b4a", "#56b05a", "#4aa35a", "#68b862"][Math.floor(rnd(seed + i * 7) * 4)] };
  }).filter((t) => t.p[2] < 0.6 || Math.abs(t.p[0]) > 2.3).filter((t) => slots.slice(0, props.length).every(([x, z]) => Math.hypot(t.p[0] - x, t.p[2] - z) > 1.0)), [seed, props.length]);
  const roadPts = useMemo(() => new THREE.CatmullRomCurve3([new THREE.Vector3(-2.8, 0.02, 1.6), new THREE.Vector3(-0.6, 0.02, 0.4), new THREE.Vector3(0.8, 0.02, 0.9), new THREE.Vector3(2.8, 0.02, -0.4)]), []);
  const road = useMemo(() => {   // a flat ribbon road (v1's flattened tube looked like a pipe)
    const pts = roadPts.getSpacedPoints(80), pos: number[] = [], idx: number[] = [];
    pts.forEach((p, i) => { const t = roadPts.getTangentAt(i / 80); const n = new THREE.Vector3(-t.z, 0, t.x).normalize().multiplyScalar(0.3);
      pos.push(p.x + n.x, 0.015, p.z + n.z, p.x - n.x, 0.015, p.z - n.z); if (i) { const b = i * 2; idx.push(b - 2, b - 1, b, b - 1, b + 1, b); } });
    const g = new THREE.BufferGeometry(); g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3)); g.setIndex(idx); g.computeVertexNormals(); return g;
  }, [roadPts]);
  return (
    <group>
      <mesh receiveShadow position={[0, -0.12, 0]} geometry={islandGeom()}><Mat c="#6dbd4c" r={0.85} /></mesh>
      <mesh position={[0, -0.5, 0]} geometry={rbox(6.3, 0.55, 4.3, 0.1)}><Mat c="#a0703f" r={0.9} /></mesh>
      <mesh position={[0, -0.92, 0]} geometry={rbox(6.05, 0.32, 4.05, 0.1)}><Mat c="#73502f" r={0.95} /></mesh>
      <mesh receiveShadow geometry={road}><meshStandardMaterial color="#565c69" roughness={0.7} side={THREE.DoubleSide} /></mesh>
      <mesh position={[-1.9, 0.012, -1.5]} rotation={[-Math.PI / 2, 0, 0]}><circleGeometry args={[0.55, 48]} /><meshStandardMaterial color="#5fb7e8" roughness={0.12} metalness={0.1} /></mesh>
      {trees.map((t, i) => <group key={i} position={t.p}><Contact w={0.9 * t.s} /><Tree s={t.s} c={t.c} seed={seed + i} /></group>)}
      {props.map((pr, i) => {
        const [x, z] = slots[i]; const c = pr.color;
        const el = pr.kind === "house" ? <House c={c} /> : pr.kind === "factory" ? <Factory c={c} /> : pr.kind === "tree" ? <Tree s={1.3} c={c} seed={seed + i} />
          : pr.kind === "car" ? <Car c={c} /> : pr.kind === "truck" ? <Car c={c || "#e0432f"} long /> : pr.kind === "tower" ? <Tower c={c} />
          : pr.kind === "person" ? <Person c={c} /> : pr.kind === "windmill" ? <Windmill c={c} f={f} /> : pr.kind === "tank" ? <Tank c={c} />
          : pr.kind === "chart" ? <Chart trend={pr.trend} f={f} /> : pr.kind === "chip" ? <Chip c={c} /> : pr.kind === "capitol" ? <Capitol c={c} />
          : pr.kind === "bank" ? <Bank c={c} /> : pr.kind === "bridge" ? <Bridge c={c} /> : pr.kind === "ship" ? <Ship c={c} />
          : pr.kind === "plane" ? <Plane c={c} f={f} /> : pr.kind === "refinery" ? <Refinery c={c} f={f} /> : pr.kind === "drone" ? <Drone c={c} f={f} />
          : pr.kind === "coins" ? <Coins c={c} /> : <Box c={c} />;
        const pop = interpolate(f, [8 + i * 6, 22 + i * 6], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: Easing.out(Easing.back(1.6)) });
        const foot = FOOT[pr.kind] ?? 1.0;
        return (
          <group key={i} position={[x, 0, z]} rotation={[0, rnd(seed + i * 11) * 0.8 - 0.4, 0]} scale={Math.max(0.001, pop)}>
            {foot ? <Contact w={foot} /> : null}
            {el}
            {pr.label ? (() => { const py = (PIN_Y[pr.kind] ?? 1.45) + (i % 2) * 0.22, from = STEM_FROM[pr.kind] ?? 0.3;
              return <>   {/* a thin stem ties each label to its own prop */}
                <mesh position={[0, (from + py - 0.12) / 2, 0]}><cylinderGeometry args={[0.012, 0.012, Math.max(0.05, py - 0.12 - from), 8]} /><meshStandardMaterial color="#ffffff" roughness={0.4} /></mesh>
                <Pin n={i + 1} text={pr.label} pos={[0, py, 0]} /></>; })() : null}
          </group>
        );
      })}
    </group>
  );
};

export const Diorama2: React.FC<{ spec: Diorama2Spec; secs: number }> = ({ spec, secs }) => {
  const f = useCurrentFrame(); const { width, height } = useVideoConfig();
  const bob = Math.sin(f / 30) * 0.035;
  const dusk = spec.mood === "dusk";
  return (
    <AbsoluteFill style={{ background: dusk ? "radial-gradient(ellipse at 50% 30%, #f6c38f 0%, #c97b6a 55%, #6b5a7d 100%)"
      : `radial-gradient(ellipse at 50% 30%, ${spec.sky || "#bfe0f6"} 0%, #8ab8de 55%, #6d9bc7 100%)` }}>
      <ThreeCanvas width={width} height={height} shadows gl={{ antialias: true, preserveDrawingBuffer: true }} camera={{ fov: 32, near: 0.1, far: 100 }}>
        <Look />
        <Camera secs={secs} />
        <hemisphereLight args={[dusk ? "#ffd9b0" : "#fff8ea", "#5d7a96", 0.55]} />
        <directionalLight castShadow position={[5, 9, 4]} intensity={dusk ? 1.6 : 2.1} color={dusk ? "#ffc690" : "#fff3dc"} shadow-mapSize={[2048, 2048]}
          shadow-camera-left={-6} shadow-camera-right={6} shadow-camera-top={6} shadow-camera-bottom={-6} shadow-bias={-0.0004} shadow-normalBias={0.02} shadow-radius={6} />
        <directionalLight position={[-6, 4, -6]} intensity={0.7} color="#bcd6ff" />
        <group position={[0, bob, 0]}><Island spec={spec} f={f} /></group>
      </ThreeCanvas>
      {spec.title ? (
        <div style={{ position: "absolute", left: 70, top: 56, padding: "14px 28px", borderRadius: 16, background: "rgba(14,22,34,0.78)", color: "#fff",
          font: "800 46px Montserrat, sans-serif", letterSpacing: 1, boxShadow: "0 8px 30px rgba(0,0,0,0.25)", opacity: interpolate(f, [0, 15], [0, 1], { extrapolateRight: "clamp" }) }}>{spec.title}</div>
      ) : null}
    </AbsoluteFill>
  );
};
