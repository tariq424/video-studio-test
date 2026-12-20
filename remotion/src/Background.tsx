import React from "react";
import { AbsoluteFill, Freeze, Img, Loop, Html5Video, OffthreadVideo, interpolate, useCurrentFrame, useVideoConfig } from "remotion";
import { Bg } from "./types";
import { asset } from "./asset";
import { MapBackdrop, HeadlineBackdrop, LayersBackdrop } from "./Backdrops";
import { ReconBackdrop } from "./Recon";
import { IllustrationBackdrop, SilhouetteBackdrop } from "./Illustration";
import { SimBackdrop, SimMapBackdrop } from "./Sim";
import { MotionBackdrop } from "./Motion";
import { TemplateBackdrop } from "./Templates";

// Stills are wide (16:9) in a tall frame, so we SCROLL across them to reveal the whole scene.
// Videos play slightly slowed so a 5 s clip fills ~6 s.
export const Shot: React.FC<{ bg: Bg; dur: number; seed: number }> = (props) => {
  // Rung labels (GENERATED · GEMINI, GENERATED · FLOW, SOURCE · ..., ILLUSTRATIVE, SYNTHETIC...) stay in the timeline data and the job
  // log for debugging; they are never drawn on the video (owner's decision 2026-10-21; YouTube's altered-content flag discloses AI use).
  const inset = (props.bg as any).inset;
  return (
    <AbsoluteFill>
      <ShotInner {...props} />
      {inset?.src ? <Inset inset={inset} dur={props.dur} /> : null}
      {(props.bg as any).onscreen_label ? <OnScreenLabel text={String((props.bg as any).onscreen_label)} /> : null}
      {(props.bg as any).side_credit ? ((props.bg as any).fit === "portal" ? <CreditChip text={(props.bg as any).side_credit} aspect={(props.bg as any).aspect} />
        : <SideCredit text={(props.bg as any).side_credit} />) : null}
    </AbsoluteFill>
  );
};

// Tariq 2026-12-20: the one label that IS drawn - a factual-event reconstruction ("AI RECONSTRUCTION", his FZ1073 verdict:
// "perfect") or an AI picture of a named real person ("AI ILLUSTRATION"): small, top-left, never over the picture's middle.
const OnScreenLabel: React.FC<{ text: string }> = ({ text }) => (
  <div style={{ position: "absolute", top: "4%", left: "3%", padding: "6px 14px", borderRadius: 6, background: "rgba(0,0,0,0.55)",
                color: "#fff", fontFamily: "Inter, Arial, sans-serif", fontWeight: 700, fontSize: 26, letterSpacing: 2 }}>
    {text}
  </div>
);

// Source credit (owner, 2026-11-30): a clip of someone else's video is credited while it plays - small, vertical, along the
// right edge in the upper half (clear of the captions and icons at the bottom), so it never covers the picture.
const SideCredit: React.FC<{ text: string }> = ({ text }) => {
  const { width, height } = useVideoConfig();
  const fs = Math.round(Math.max(16, Math.min(width, height) * 0.02));
  return (
    <div style={{ position: "absolute", right: Math.round(fs * 0.6), top: Math.round(height * 0.08), maxHeight: Math.round(height * 0.5),
      writingMode: "vertical-rl", whiteSpace: "nowrap", overflow: "hidden", fontFamily: "Inter, sans-serif", fontWeight: 600,
      fontSize: fs, letterSpacing: 0.5, color: "rgba(255,255,255,0.72)", textShadow: "0 1px 3px rgba(0,0,0,0.85)" }}>{text}</div>
  );
};

// the portal window's box (the same in the picture and its credit chip)
const portalBox = (width: number, height: number, aspect?: number) => {
  const tall = height > width, asp = Number(aspect) || 16 / 9;
  const maxW = width * (tall ? 0.9 : 0.78), maxH = height * (tall ? 0.6 : 0.78);
  const bw = Math.min(maxW, maxH * asp), bh = bw / asp;
  return { bw, bh, left: (width - bw) / 2, top: (height - bh) / 2 - Math.round(height * 0.03) };
};

// Portal credit (owner, 2026-12-04): a chip on the window's top-right corner while someone else's clip plays - the platform's
// mark and the channel ("Clip: <channel> · YouTube"), white on a dark box, like a reposted clip's handle. Captions sit
// bottom-centre, cards top-left and icons bottom-right, so the corner is clear (the first try sat bottom-left, under the captions).
const CreditChip: React.FC<{ text: string; aspect?: number }> = ({ text, aspect }) => {
  const { width, height } = useVideoConfig(); const f = useCurrentFrame();
  const box = portalBox(width, height, aspect);
  const fs = Math.round(Math.max(18, Math.min(width, height) * 0.026));
  const m = /^Clip:\s*(.*?)(?:\s*·\s*(.+))?$/.exec(text) || [];
  const name = (m[1] || text).trim(); const site = (m[2] || "").trim();
  const a = interpolate(f, [0, 8], [0, 1], { extrapolateRight: "clamp" });
  const yt = /youtube/i.test(site);
  return (
    <div style={{ position: "absolute", right: Math.round(width - box.left - box.bw + fs * 0.6), top: Math.round(box.top + fs * 0.6), display: "flex", alignItems: "stretch",
      gap: Math.round(fs * 0.35), opacity: a, fontFamily: "Inter, sans-serif", fontWeight: 600, fontSize: fs }}>
      {site ? <div style={{ display: "flex", alignItems: "center", justifyContent: "center", padding: `0 ${Math.round(fs * 0.45)}px`,
        background: yt ? "#ff0033" : "rgba(10,10,12,0.85)", borderRadius: Math.round(fs * 0.25), color: "#fff" }}>
        {yt ? <div style={{ width: 0, height: 0, borderTop: `${Math.round(fs * 0.36)}px solid transparent`, borderBottom: `${Math.round(fs * 0.36)}px solid transparent`,
          borderLeft: `${Math.round(fs * 0.6)}px solid #fff` }} /> : site}</div> : null}
      <div style={{ padding: `${Math.round(fs * 0.3)}px ${Math.round(fs * 0.6)}px`, border: "2px solid rgba(255,255,255,0.92)", borderRadius: Math.round(fs * 0.2),
        background: "rgba(10,10,12,0.72)", color: "#fff", whiteSpace: "nowrap", maxWidth: width * 0.42, overflow: "hidden", textOverflow: "ellipsis" }}>{name}</div>
    </div>
  );
};

// Speaker inset (owner, 2026-11-07; app/studio/people.py): the real source frame of the person the beat talks about, in a small
// gold-edged box at the top right over a map, graphic or generated shot, with a slow push-in. Graphics draw above it.
// owner, 2026-11-17 (app/studio/reframe.py): the speaker's own clip PLAYING (muted), zoomed on the face (x, y, zoom); a frame with
// no face is no inset at all.
const Inset: React.FC<{ inset: any; dur: number }> = ({ inset, dur }) => {
  const f = useCurrentFrame(); const { fps, width, height } = useVideoConfig(); const t = f / fps;
  const src: string = inset.src;
  const tall = height > width;
  const w = Math.round(width * (tall ? 0.42 : 0.28));
  const a = interpolate(t, [0, 0.35], [0, 1], { extrapolateRight: "clamp" });
  const z0 = inset.zoom ?? 1.0;
  const z = interpolate(t, [0, Math.max(dur, 0.1)], [z0, z0 * 1.06]);
  const at = inset.x != null ? `${(inset.x * 100).toFixed(1)}% ${(inset.y * 100).toFixed(1)}%` : "50% 50%";
  const look: React.CSSProperties = { width: "100%", height: "100%", objectFit: "cover", objectPosition: at, transformOrigin: at, transform: `scale(${z})` };
  if (inset.video) {
    return (
      <div style={{ position: "absolute", top: tall ? 170 : 60, right: tall ? 36 : 60, width: w, height: Math.round((w * 9) / 16), overflow: "hidden",
        borderRadius: 18, border: "4px solid #ffc83d", boxShadow: "0 18px 50px rgba(0,0,0,0.65)", opacity: a, background: "#000",
        transform: `translateY(${(1 - a) * -16}px)` }}>
        <Loop durationInFrames={Math.max(1, Math.round((inset.loop || 8) * fps))} layout="none">
          <OffthreadVideo src={asset(src)} muted style={look} {...({ onError: mediaError(src) } as any)} />
        </Loop>
      </div>
    );
  }
  return (
    <div style={{ position: "absolute", top: tall ? 170 : 60, right: tall ? 36 : 60, width: w, height: Math.round((w * 9) / 16), overflow: "hidden",
      borderRadius: 18, border: "4px solid #ffc83d", boxShadow: "0 18px 50px rgba(0,0,0,0.65)", opacity: a, background: "#000",
      transform: `translateY(${(1 - a) * -16}px)` }}>
      <Img src={asset(src)} style={look} />
    </div>
  );
};

// A clip that fails to load is reported on the console with a fixed marker; the Python render loop copies these lines
// into the job log, so a clip that doesn't play shows its real error instead of silently looking like a graphic.
export const mediaError = (src: string) => (e: any) => {
  const el = e?.currentTarget ?? e?.target; const me = el?.error;
  console.error(`[VS-MEDIA-ERROR] ${src}: ${me ? `MediaError code ${me.code} ${me.message || ""}` : (e?.message || String(e))}`);
};

// a video background, optionally fitted to its slot (beat editing): rate = playback speed (default 0.85), start = seconds
// into the source, freezeAt = hold the frame shown at that many seconds, loop = repeat every that many seconds
const Vid: React.FC<{ bg: any; style: React.CSSProperties }> = ({ bg, style }) => {
  const f = useCurrentFrame(); const { fps } = useVideoConfig();
  const VideoComponent = bg.decoder === "browser" ? Html5Video : OffthreadVideo;
  const v = <VideoComponent src={asset(bg.src)} muted playbackRate={bg.rate ?? 0.85} trimBefore={bg.start ? Math.round(bg.start * fps) : undefined} style={style}
    {...({ onError: mediaError(bg.src) } as any)} />;
  if (bg.loop) return <Loop durationInFrames={Math.max(1, Math.round(bg.loop * fps))} layout="none">{v}</Loop>;
  if (bg.freezeAt != null) {
    const n = Math.max(0, Math.round(bg.freezeAt * fps) - 1);
    // owner 2026-12-04: a held last frame never sits dead still. 2026-12-10 (owner: "pauses of more than a second ... as if
    // the video froze"): 1.2%/s still read as frozen - now 3.5%/s (at most 18%) with a sideways drift
    if (f > n) { const t = (f - n) / fps; const k = 1 + Math.min(0.18, t * 0.035); const dx = Math.min(4, t * 0.8);
      return <div style={{ width: "100%", height: "100%", overflow: "hidden" }}><div style={{ width: "100%", height: "100%", transform: `scale(${k}) translateX(${dx}%)` }}><Freeze frame={n}>{v}</Freeze></div></div>; }
  }
  return v;
};

const ShotInner: React.FC<{ bg: Bg; dur: number; seed: number }> = ({ bg, dur, seed }) => {
  const f = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const tall = height > width;
  const t = f / fps;
  const p = Math.min(1, t / Math.max(dur, 0.1));
  const ease = p < 0.5 ? 2 * p * p : 1 - Math.pow(-2 * p + 2, 2) / 2;
  // first shot of a beat cuts in hard (a fade there dips to black between beats); later shots crossfade over the previous one
  // your files and the shot cuts within a beat (app/studio/cutting.py, owner 2026-11-29): hard cuts
  // the shot change itself is the double exposure in Teaser.tsx (SeamIn, 0.9 s, owner 2026-12-05); no second fade here
  const fadeIn = 1;
  // your own file (fit-and-render): shown as it is - no push-in, pan or zoom unless you asked for motion (still === false)
  const hold = !!(bg as any).user && (bg as any).still !== false;
  const zz = (a: number, b: number) => (hold ? 1 : interpolate(p, [0, 1], [a, b]));
  const shade = "linear-gradient(180deg, rgba(5,8,14,0.45) 0%, rgba(5,8,14,0) 18%, rgba(5,8,14,0) 62%, rgba(5,8,14,0.7) 100%)";
  if (bg.type === "graphic") {
    const k = bg.g.kind;
    if (k === "source_excerpt") {
      const g = bg.g;
      const child = { type: "graphic", from: 0, g: g.graphic } as Bg;
      if (g.graphic?.kind === "source_excerpt") return null;
      // The excerpt is visible ONCE for at most three seconds, then only our graphic continues.
      if (t >= Math.min(3, g.seconds)) return <ShotInner bg={child} dur={dur} seed={seed} />;
      return <AbsoluteFill style={{ background: "#091421" }}>
        <div style={{ position: "absolute", right: 0, top: tall ? "26%" : "18%", width: "52%", height: tall ? "43%" : "64%", overflow: "hidden" }}>
          <div style={{ width, height, transform: `scale(${tall ? 0.43 : 0.52})`, transformOrigin: "top left" }}>
            <ShotInner bg={child} dur={dur} seed={seed} />
          </div>
        </div>
        <div style={{ position: "absolute", left: "3%", top: "30%", width: "44%", height: "35%", background: "black", border: "3px solid #ffc83d" }}>
          {g.media === "clip" ? <Html5Video src={asset(g.src)} muted style={{ width: "100%", height: "100%", objectFit: "contain" }} onError={mediaError(g.src) as any} />
            : <Img src={asset(g.src)} style={{ width: "100%", height: "100%", objectFit: "contain" }} />}
        </div>
      </AbsoluteFill>;
    }
    if (k === "motion") return <MotionBackdrop g={bg.g} dur={dur} />;
    if (k === "map") return <MapBackdrop g={bg.g} dur={dur} />;
    if (k === "recon") return <ReconBackdrop g={bg.g} dur={dur} />;
    if (k === "illustration") return <IllustrationBackdrop g={bg.g} dur={dur} />;
    if (k === "silhouette") return <SilhouetteBackdrop g={bg.g} dur={dur} />;
    if (k === "sim") return <SimBackdrop g={bg.g} dur={dur} />;
    if (k === "simmap") return <SimMapBackdrop g={bg.g} dur={dur} />;
    if (k === "tpl") return <TemplateBackdrop g={bg.g} dur={dur} />;
    return <HeadlineBackdrop g={bg.g as any} dur={dur} />;
  }
  if ((bg as any).framed) {
    // framed camera move (app/studio/camera_moves.py): the still was pre-rendered to an MP4 with a big, sharp, rigid move; play it
    // untouched (rate 1, no CSS zoom). It dissolves in over 0.47 s when the shot before it is framed too, else cuts.
    const xf = 1;   // dissolves are Teaser.tsx's double exposure (2026-12-05)
    return (
      <AbsoluteFill style={{ opacity: xf, overflow: "hidden", background: "#000" }}>
        <Vid bg={{ ...bg, rate: 1 }} style={{ width: "100%", height: "100%", objectFit: "cover" }} />
      </AbsoluteFill>
    );
  }
  if (bg.type === "layers") return <LayersBackdrop layers={bg.layers} dur={dur} seed={seed} />;
  if (bg.type === "video" && (bg as any).seq?.length) {
    // two subjects apart (app/studio/reframe.py, owner 2026-11-17): the whole frame first, then a hard cut to each subject in
    // turn, centred - the clip keeps playing through the cuts
    const seq = (bg as any).seq; const n = seq.length;
    const i = Math.min(n - 1, Math.floor(t / (Math.max(dur, 0.1) / n)));
    const { seq: _drop, fit: _f, pos: _p, ...rest } = bg as any;
    return <ShotInner bg={{ ...rest, ...seq[i] } as Bg} dur={dur} seed={seed} />;
  }
  // a punch-in angle of a landscape clip (cutting.py): fill the frame closer instead of showing it whole
  if ((bg as any).punch && bg.type === "video" && bg.fit === "frame") return <ShotInner bg={{ ...(bg as any), fit: undefined } as Bg} dur={dur} seed={seed} />;
  if (bg.type === "video" && bg.fit === "frame") {
    // landscape clip shown whole, over a blurred enlarged copy of itself (fixed scale: a creeping zoom on video shimmers)
    const z = 1.0;
    return (
      <AbsoluteFill style={{ opacity: fadeIn, overflow: "hidden", background: "#000" }}>
        <Vid bg={bg} style={{ width: "100%", height: "100%", objectFit: "cover", filter: "blur(38px) brightness(0.55)", transform: "scale(1.15)" }} />
        <AbsoluteFill style={{ alignItems: "center", justifyContent: "center" }}>
          <div style={{ width: width, height: (width * 9) / 16, overflow: "hidden", boxShadow: "0 30px 80px rgba(0,0,0,0.6)", transform: `translateY(40px) scale(${z})` }}>
            <Vid bg={bg} style={{ width: "100%", height: "100%", objectFit: "contain" }} />
          </div>
        </AbsoluteFill>
      </AbsoluteFill>
    );
  }
  if ((bg as any).fit === "portal" && (bg.type === "video" || bg.type === "image")) {
    // owner 2026-12-04: someone else's clip plays in its own framed window over a blurred, enlarged copy of itself (portrait or
    // landscape: the window takes the clip's own shape, never stretched), held still - no zoom, no punch-in
    const { bw, bh } = portalBox(width, height, (bg as any).aspect);
    const s0 = interpolate(t, [0, 0.4], [0.965, 1], { extrapolateRight: "clamp" });
    const media = (style: React.CSSProperties) => bg.type === "video" ? <Vid bg={bg} style={style} /> : <Img src={asset(bg.src)} style={style} />;
    return (
      <AbsoluteFill style={{ opacity: fadeIn, overflow: "hidden", background: "#000" }}>
        {media({ width: "100%", height: "100%", objectFit: "cover", filter: "blur(42px) brightness(0.5) saturate(1.1)", transform: "scale(1.18)" })}
        <AbsoluteFill style={{ alignItems: "center", justifyContent: "center" }}>
          <div style={{ width: bw, height: bh, overflow: "hidden", borderRadius: Math.round(Math.min(width, height) * 0.018),
            border: "3px solid rgba(255,255,255,0.85)", boxShadow: "0 30px 90px rgba(0,0,0,0.7)", background: "#000",
            transform: `translateY(${-Math.round(height * 0.03)}px) scale(${s0})` }}>
            {media({ width: "100%", height: "100%", objectFit: "contain" })}
          </div>
        </AbsoluteFill>
      </AbsoluteFill>
    );
  }
  if (bg.type === "video") {
    // punch (cutting.py): a second "angle" on the same clip - a closer crop on another part of the frame, drifting slowly
    const pu = (bg as any).punch;
    // owner 2026-11-30: "why is the clip vibrating": a 4% zoom over the shot moves the picture under half a pixel a frame,
    // and each extracted video frame snaps to whole pixels - the clip shimmers. A clip already moves: it plays at a fixed scale.
    const z = pu ? pu.s : 1.0;
    // pos (app/studio/camera_moves.py reframe): where the crop sits across a wide clip in a tall frame - on the faces, not the middle
    const pos = (bg as any).pos;
    const origin = pu ? `${(pu.x * 100).toFixed(1)}% ${(pu.y * 100).toFixed(1)}%` : pos != null ? `${(pos * 100).toFixed(1)}% 50%` : undefined;
    return (
      <AbsoluteFill style={{ opacity: fadeIn, overflow: "hidden" }}>
        <Vid bg={bg} style={{ width: "100%", height: "100%", objectFit: "cover", objectPosition: pos != null ? `${(pos * 100).toFixed(1)}% 50%` : undefined,
          transformOrigin: origin, transform: `scale(${z})` }} />
        <AbsoluteFill style={{ background: shade }} />
      </AbsoluteFill>
    );
  }
  if (bg.type === "image" && bg.fit === "still") {
    // a slide (chart / card) that must stay readable: cover, a slow 3% push-in, no scrolling
    const z = zz(1.0, 1.03);
    return (
      <AbsoluteFill style={{ opacity: fadeIn, overflow: "hidden", background: "#0b0f17" }}>
        <Img src={asset(bg.src)} style={{ width: "100%", height: "100%", objectFit: "cover", transform: `scale(${z})` }} />
      </AbsoluteFill>
    );
  }
  if (bg.type === "image" && bg.fit === "frame") {
    // a real photo shown whole (sharp), over a blurred enlarged copy of itself, with a slow push-in; credit line at the bottom
    const z = zz(1.0, 1.07);
    return (
      <AbsoluteFill style={{ opacity: fadeIn, overflow: "hidden", background: "#000" }}>
        <Img src={asset(bg.src)} style={{ width: "100%", height: "100%", objectFit: "cover", filter: "blur(38px) brightness(0.5)", transform: "scale(1.15)" }} />
        <AbsoluteFill style={{ alignItems: "center", justifyContent: "center" }}>
          <Img src={asset(bg.src)} style={{ width: width, maxHeight: height * 0.62, objectFit: "contain", boxShadow: "0 30px 80px rgba(0,0,0,0.6)",
            transform: `translateY(20px) scale(${z})` }} />
        </AbsoluteFill>
        {bg.credit ? <div style={{ position: "absolute", left: 40, right: 40, top: height * 0.5 + width * 0.36 + 40, textAlign: "center",
          fontFamily: "Inter, sans-serif", fontWeight: 600, fontSize: 22, color: "rgba(255,255,255,0.7)" }}>{bg.credit}</div> : null}
      </AbsoluteFill>
    );
  }
  const stillMove = false;                      // no drift / zoom on a plain still (real moves are Atlas shots)
  const imgW = (height * 1920) / 1088;          // rendered width of a 16:9 still at full frame height
  const range = (imgW - width) * 0.85;           // how far we can scroll
  const leftToRight = seed % 2 === 0;
  const x = leftToRight ? interpolate(ease, [0, 1], [-(imgW - width) / 2 - range / 2, -(imgW - width) / 2 + range / 2])
                        : interpolate(ease, [0, 1], [-(imgW - width) / 2 + range / 2, -(imgW - width) / 2 - range / 2]);
  const z = interpolate(p, [0, 1], [1.02, 1.08]);
  return (
    <AbsoluteFill style={{ opacity: fadeIn, overflow: "hidden" }}>
      {/* owner 2026-12-03: "static images are fine, warped paper is banned". The old pan set the width for a 16:9 picture, so
          a square Cloudflare picture was stretched 1.78x sideways; a still now fills the frame at its own aspect, still */}
      {/* owner 2026-12-03: "a square image on a blurred cinematic image is fine, stretch is not": the picture is shown WHOLE
          (contain) over a blurred, enlarged copy of itself; a 16:9 picture simply fills the frame */}
      <Img src={asset(bg.src)} style={{ position: "absolute", top: 0, left: 0, width: "100%", height: "100%", objectFit: "cover",
        filter: "blur(38px) brightness(0.55)", transform: "scale(1.15)" }} />
      <Img src={asset(bg.src)} style={{ position: "absolute", top: 0, left: 0, width: "100%", height: "100%", objectFit: "contain",
        ...(stillMove ? { transform: `translateX(${x * (width / imgW)}px) scale(${z})`, transformOrigin: "center center" } : {}) }} />
      <AbsoluteFill style={{ background: shade }} />
    </AbsoluteFill>
  );
};
