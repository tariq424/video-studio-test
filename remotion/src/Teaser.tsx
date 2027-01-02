import React from "react";
import { AbsoluteFill, Audio, Sequence, interpolate, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { Shot } from "./Background";
import { GraphicView } from "./Graphics";
import { Captions } from "./Captions";
import { C, BODY } from "./theme";
import { TeaserProps } from "./types";
import { asset } from "./asset";

const Progress: React.FC<{ total: number }> = ({ total }) => {
  const f = useCurrentFrame(); const { fps } = useVideoConfig();
  return <div style={{ position: "absolute", top: 0, left: 0, height: 10, width: `${(100 * f) / (total * fps)}%`, background: C.gold }} />;
};

const Exit: React.FC<{ dur: number; children: React.ReactNode }> = ({ dur, children }) => {
  const f = useCurrentFrame(); const { fps } = useVideoConfig(); const t = f / fps;
  const k = interpolate(t, [dur - 0.45, dur], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  return <AbsoluteFill style={{ opacity: 1 - k, transform: `translateY(${-90 * k}px)` }}>{children}</AbsoluteFill>;
};

// top label; hidden on the end card, where it would overlap the card's badge
const Tag: React.FC<{ tag: string; hideFrom: number }> = ({ tag, hideFrom }) => {
  const f = useCurrentFrame(); const { fps } = useVideoConfig();
  if (!tag || f / fps >= hideFrom) return null;
  return (
    <div style={{ position: "absolute", top: 60, left: 0, right: 0, textAlign: "center" }}>
      <span style={{ fontFamily: BODY, fontWeight: 800, fontSize: 30, color: C.text, background: "rgba(0,0,0,0.45)", border: `1px solid ${C.line}`, borderRadius: 999, padding: "10px 24px", letterSpacing: 1 }}>{tag}</span>
    </div>
  );
};

// emoji beside the caption (a small pop-in), for the caption it belongs to. Grok 12-16 / owner overlays-at-bottom: in 16:9 it sits
// in the bottom band at the right, level with the captions (was height-300: mid-right, over the picture - job 141425 at 6:05)
export const ICON_BAND_16x9 = 170;
const Icon: React.FC<{ e: string; dur: number; top?: boolean }> = ({ e, dur, top }) => {
  const f = useCurrentFrame(); const { fps, width, height } = useVideoConfig(); const t = f / fps; const tall = height > width;
  const k = interpolate(t, [0, 0.18], [0.6, 1], { extrapolateRight: "clamp" }); const o = interpolate(t, [0, 0.12, dur - 0.15, dur], [0, 1, 1, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  return <div style={{ position: "absolute", right: tall ? 36 : 60, top: tall ? (top ? LIFT_ICON_Y : 1290) : height - ICON_BAND_16x9, textAlign: "right", fontSize: tall ? 84 : 80, opacity: o,
    transform: `scale(${k})`, transformOrigin: "right center", fontFamily: "'Segoe UI Emoji','Apple Color Emoji','Noto Color Emoji',sans-serif", filter: "drop-shadow(0 6px 14px rgba(0,0,0,0.6))" }}>{e}</div>;
};

// owner 2026-12-05 ("Move them above it"): over a source clip shown whole (fit=frame, ~y 656-1264 for 16:9) the card band
// (y 1000-1430) sat on the clip's own burned-in captions. Cards / emoji marked top=true move into the blurred band above it.
const LIFT_Y = 830; const LIFT_ICON_Y = 470;
const Lift: React.FC<{ on?: boolean; children: React.ReactNode }> = ({ on, children }) => {
  const { width, height } = useVideoConfig();
  return on && height > width ? <AbsoluteFill style={{ transform: `translateY(-${LIFT_Y}px)` }}>{children}</AbsoluteFill> : <>{children}</>;
};

// shot change = double exposure (see the shots layer below). owner 2026-12-05: "beat to beat is not smooth ... the content is
// unrelated so it does not flow ... better to have double exposed smooth transition" (Short AND explainer, shot to shot too):
// the 0.35 s fade read as a glitch. The new shot fades in over 0.9 s, eased, while the old one keeps PLAYING underneath for
// OVERLAP_S, so both pictures are on screen together through the change.
export const SEAM_DISSOLVE_S = 0.9;
export const OVERLAP_S = 1.0;
// owner 2026-12-10 ("the transition double exposure dissolve rotate etc. all gone ... add variety"): every style still fades the
// new shot in over the old one, which keeps playing underneath (the double exposure stays); the new shot also MOVES in.
export const SEAM_STYLES = ["zoom", "whip", "rotate", "flash", "slide", "dissolve"] as const;
export type SeamStyle = (typeof SEAM_STYLES)[number];
export const seamStyle = (beatIndex: number, shotIndex: number, shotNo: number, varied: boolean): SeamStyle => {
  if (!varied) return "dissolve";
  if (shotIndex === 0) return SEAM_STYLES[(beatIndex - 1 + SEAM_STYLES.length) % (SEAM_STYLES.length - 1)];   // beat change: never plain
  return shotNo % 4 === 3 ? "zoom" : "dissolve";   // within a beat: mostly the dissolve, now and then a zoom-through
};
const SeamIn: React.FC<{ children: React.ReactNode; kind?: SeamStyle; dir?: number }> = ({ children, kind = "dissolve", dir = 1 }) => {
  const f = useCurrentFrame(); const { fps } = useVideoConfig();
  const p = interpolate(f / fps, [0, SEAM_DISSOLVE_S], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });
  const o = p * p * (3 - 2 * p);   // smoothstep: no visible start or end of the fade
  const r = 1 - o;
  const style: React.CSSProperties = { opacity: o };
  if (kind === "zoom") style.transform = `scale(${1 + 0.22 * r})`;
  else if (kind === "rotate") style.transform = `rotate(${dir * 9 * r}deg) scale(${1 + 0.2 * r})`;
  else if (kind === "whip") { style.transform = `translateX(${dir * 38 * r}%)`; style.filter = `blur(${18 * r}px)`; style.opacity = Math.min(1, o * 1.5); }
  else if (kind === "slide") style.transform = `translateY(${dir * 22 * r}%) scale(${1 + 0.06 * r})`;
  else if (kind === "flash") style.filter = `brightness(${1 + 1.8 * r * r})`;
  return <AbsoluteFill style={style}>{children}</AbsoluteFill>;
};

export const Teaser: React.FC<TeaserProps> = ({ audio, total, tag, beats, progress, seams, captions }) => {
  const { fps } = useVideoConfig();
  const fr = (s: number) => Math.max(1, Math.round(s * fps));
  const shots = beats.flatMap((b, bi) => b.bgs.map((bg, i) => ({ bg, start: b.start + bg.from, seed: bi * 3 + i, bi, i,
    dur: (i + 1 < b.bgs.length ? b.bgs[i + 1].from : b.dur) - bg.from })));
  return (
    <AbsoluteFill style={{ background: C.bg }}>
      {/* footage: one continuous layer; each shot keeps playing 0.4 s under the next one, so a shot that isn't painted on its
          first frame never shows the dark page background (that was a 1-frame flash at every beat change) */}
      {/* owner 2026-12-05 ("judder and glitches between beats ... even dissolve is ok"): a beat's first shot dissolves in over
          0.35 s on top of the previous beat's last shot, which is still playing underneath (the 0.4 s overlap above), so there
          is no dip to black and no hard jump. Your own files and deliberate hard cuts still cut. */}
      {shots.map((x, k) => {
        // every shot change dissolves (beat to beat and within a beat, cuts too); only the video's very first shot doesn't
        // owner 2027-01-01 ("it should be smooth transition between snippets"): supplied clips (Koda's stock, your files) dissolve too
        const seam = x.start > 0;
        return (
          <Sequence key={"bg" + k} from={fr(x.start)} durationInFrames={fr(x.dur + OVERLAP_S + ((x.bg as any).framed ? 0.1 : 0))} premountFor={fps}>
            {seam ? <SeamIn kind={seamStyle(x.bi, x.i, k, seams === "varied")} dir={k % 2 ? -1 : 1}><Shot bg={x.bg} dur={x.dur} seed={x.seed} /></SeamIn>
              : <Shot bg={x.bg} dur={x.dur} seed={x.seed} />}
          </Sequence>
        );
      })}
      {beats.map((b, bi) => (
        <Sequence key={b.id} from={fr(b.start)} durationInFrames={fr(b.dur)} name={b.id}>
          {b.graphics.map((g, i) => {
            const nextAt = i + 1 < b.graphics.length ? b.graphics[i + 1].at : b.dur;
            const d = g.g.kind === "cta" ? nextAt - g.at : Math.min(nextAt - g.at, 4.6);   // graphics leave so the scenery shows
            return (
              <Sequence key={"g" + i} from={fr(g.at)} durationInFrames={fr(d)}>
                <Exit dur={d}><Lift on={g.top}><GraphicView g={g.g} /></Lift></Exit>
              </Sequence>
            );
          })}
          {(b.icons || []).map((ic, i) => (
            <Sequence key={"i" + i} from={fr(ic.at)} durationInFrames={fr(ic.dur)}><Icon e={ic.e} dur={ic.dur} top={ic.top} /></Sequence>
          ))}
          {/* 2026-12-10: captions={false} when FFmpeg burns them over the whole video (ffassembly.py) */}
          {captions !== false && b.words.length > 0 && b.graphics[0]?.g.kind !== "cta" && <Captions words={b.words} />}
        </Sequence>
      ))}
      <Tag tag={tag} hideFrom={(beats.find((b) => b.graphics.some((g) => g.g.kind === "cta"))?.start ?? 1e9)} />
      {progress === false ? null : <Progress total={total} />}
      <Audio src={asset(audio)} />
    </AbsoluteFill>
  );
};
