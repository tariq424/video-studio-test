"""Beat smoke test: a catalog of bugs the owner has already found and we fixed, checked on EVERY beat of every render.

owner 2026-12-05: "maybe have catalog of fixed bug that you smoke test upon each beats render" - a bug that was fixed once
must never come back silently with a "pass" status. Two halves:

  guard(data, pub, log)   before a render (the whole video, and every beat splice): each shot of each beat is checked
                          against the catalog; what can be put right in the timeline is put right there and logged.
  scan(mp4, data, log)    after a render: every beat's frames are measured (flashes, stutter, black holes); the beats
                          that fail are written to <video>.smoke.json and logged, for a splice of only those beats.

Each catalog entry names the owner's report it came from, so the log says WHICH old bug was caught."""
import json, math
from pathlib import Path

FPS = 30
TAIL = 1.15   # Teaser.tsx: every shot plays OVERLAP_S = 1.0 s (framed 1.1 s) under the next one (the double exposure); + margin

# id -> (owner report, what the guard / scan does)
CATALOG = {
    "held-frame": ("2026-12-10 Nvidia explainer: 3-4 s freezes where an animation or clip was shorter than its slot (freezeAt)",
                   "cutting.split: slowed at most 1.15x, else its last frame continues as a still with a camera move; hold <= 0.75 s"),
    "still-as-clip": ("2026-12-11 He Turned Down Short b5 / b8 / b10: an AI still saved as a 6 s clip with no move (the ai_image "
                      "rung's still_clip, 'Remotion moves it'), placed as a full-frame video that assembly only glues: every shot "
                      "cut from it stood still 1.1-1.5 s", "qc_repair.still_clip draws a rigid camera move in the plan "
                      "(tests/test_still_clip_moves.py); scan: held-frame"),
    "camera-hold": ("2026-12-10 Nvidia explainer: 9 freezes of 1-1.8 s on generated stills (the camera move eased to a dead stop)",
                    "camera_moves.drift: the move never stops; the hold move travels"),
    "source-jump": ("2026-12-10 Nvidia explainer 0:30, 1:51, 8:16, 9:48, 10:04, 13:08: our excerpt crossed the source's own edit",
                    "cutting.split(clip_cuts): the piece moves inside one source shot, else is split at the edit with our transition; "
                    "last word on the final timeline: guard -> source_edits (also holds each piece before the next edit, "
                    "2026-12-11 Short b2 flash)"),
    "dark-stretch": ("2026-12-10 $40 Trillion Short: 22.5 s of dark backdrop under the captions (1:12-1:36) and 4.4 s of a blank "
                     "'Wikimedia' picture (0:02) passed every check", "leading gaps filled (legal_gate.fill_empty), blank pictures "
                     "refused (open_fill.blank); every finished file scanned for dark stretches (dark_stretch)"),
    "av-drift": ("2026-12-10 Nvidia rebuild: the video stream was 23 s shorter than the voice, so pictures ran ahead of the narration "
                 "(wrong shot frozen at 0:40)", "concat filter restamps every frame; checked on the finished file (av_drift)"),
    "voice-whine": ("2026-12-10 Nvidia explainer: a distinct whine under the VoiceStudio narrator (4.8 kHz vocoder tone)",
                    "tts.dewhine notches the 2.4 kHz series out of every VoiceStudio narration part"),
    "head-cut": ("2026-12-10 Nvidia 6:00: a close-up of a speaker at a podium showed only his chest (Haar missed the face)",
                 "YuNet face box keeps every head in frame; tall pictures with no face found keep their top (camera_moves)"),
    "silent-hook": ("2026-12-10 Nvidia explainer: 16.7 s of silence at the start (music-only cold open, mixed only after render)",
                    "7 s fast-cut cold open, hook cue from frame 0, whoosh/impact hits; checked on the finished file (silent_hook)"),
    "short-crop": ("2026-12-05 'look at how badly the shorts are clipped': a wide source clip cropped down the middle of the tall "
                   "frame cut its own text and zoomed it ~1.8x", "guard: shown whole over a blurred copy (fit=frame)"),
    "punch-on-whole": ("2026-12-05 'unacceptable zoom and clip, even with pass status': a punch-in (zoom crop) on a clip that is "
                       "meant to be shown whole", "guard: punch removed from fit=frame/portal shots"),
    "slow-motion": ("2026-12-05 'visible judder when using source clips': a clip slowed (rate 0.6-0.98) to fill its slot repeats "
                    "frames", "guard: real speed, last frame held"),
    "overrun": ("2026-12-05 AI-reckoning splice: a clip shorter than its slot plus the 0.4 s it plays under the next shot made "
                "the player seek past its end and the render stalled", "guard: its last frame is held (freezeAt)"),
    "flash": ("2026-12-04 Katt 13:10/13:39 and 4:14/11:16: a shot on screen for a blink at a beat's start or end",
              "scan: a shot under 0.5 s inside a beat"),
    "stutter": ("2026-12-05: 24 fps footage put on the 30 fps timeline by repeating every 4th frame; slowed clips",
                "scan: 10%+ of a moving shot's frames repeat (source_visuals.to30 blends 24/25 fps footage up to 30)"),
    "black-hole": ("2026-11/12: a missing or failed picture renders as black mid-beat", "scan: 0.2 s+ of black inside a beat"),
    "empty-beat": ("2026-12-10 owner, Joe Kent Short 2:15: 'black screen showing source fired' - the legal gate left 0 s of "
                   "evidence and the face rule took out its fills: 18 s with no picture", "guard: legal_gate.fill_empty; scan: a beat with no shot"),
    "same-picture": ("2026-12-10 Nvidia Short b8 / b10: one Grok harbor picture on two beats (the script repeated the shot "
                     "prompt)", "guard: media_plan.dedupe_shots in the plan; scan: one non-source picture file on two beats"),
    "blueprint": ("2026-12-04 Iran, 2026-12-05 AI reckoning: flat blueprint STAGE scenes, no shade, passed as fine",
                  "guarded where scenes are made (scene_beats.LOOKS has no blueprint; tests/test_fix39_source_first.py)"),
    "chart-illustrative": ("2026-12-05 'why did chart fail?': a chart marked illustrative was thrown away whole, even the numbers "
                           "the narration says", "guarded in render.do_charts (charts.salvage keeps the stated numbers)"),
    "card-over-source": ("2026-12-05 AI reckoning Short 0:45 / 2:51: our compare / icon cards sat on the source clip's own "
                         "caption panel once wide clips were shown whole", "guarded here: cards and emoji over a "
                         "framed source clip or still are lifted above it (top=true, Teaser.tsx)"),
    "asset-missing": ("2026-12-05 pipeline step 4 'make sure all assets are good before assembly': a picture missing from the "
                      "render folder killed a render", "asset_gate: copied back from the job, else the beat's previous picture, "
                      "else a headline card"),
    "moov-at-end": ("2026-12-04 AI reckoning Short: two clips with their index at the end failed through the render proxy",
                    "asset_gate: index moved to the front before the bundle"),
    "backup-after-bundle": ("2026-12-04 AI reckoning: the runtime recovery's still was made after the bundle (404) and the "
                            "piece failed again (25 min lost twice)", "asset_gate: a backup still of every clip made before the bundle"),
    "held-clip": ("Gemini judge 2026-12-05 AI reckoning Short 0:14-0:34, 0:46-1:11, 2:05-2:36, 2:52-3:20: a ~6 s source excerpt "
                  "had to cover a 10-32 s beat and froze on its last frame", "guard: a source clip held 2 s+ is re-cut longer from the "
                  "source at the same moment (never into another beat's moment); backup: the held frame with its slow push-in"),
    "recovered-still": ("Gemini judge 2026-12-05 AI reckoning Short b3/b7: a clip that failed in the render proxy was swapped for "
                        "one still for 27-32 s", "guard: the still goes back to its clip when the clip is on disk (asset gate "
                        "fixes the index); backup: the still"),
    "same-pose": ("Gemini judge 2026-12-05 AI reckoning Short 2:40-2:47: one clip cut into 3-4 slots, each restarting at its "
                  "first frame - 'jump cuts back to the exact same pose'", "guard: the slots start at different moments of the "
                  "clip; backup: unchanged"),
    "card-repeat": ("Gemini judge 2026-12-05 AI reckoning Short 0:29, 1:37, 2:05, 2:48: a split beat's cards were copied to "
                    "every piece, so the same stat / quote came back 20-30 s later over different narration",
                    "guard: a card identical to one already shown in the previous beat is dropped; backup: the first showing"),
    "card-early": ("Gemini judge 2026-12-06 AI reckoning Short 1:56 / 2:37: the Titanic quote and the 'Security & resilience' "
                   "card showed a beat early, over narration about something else", "guard: a card whose words match the NEXT "
                   "beat's narration clearly better moves there, at its first matching word; backup: unchanged"),
    "stat-rounds-away": ("Gemini judge 2026-12-05 AI reckoning Short 0:04: a stat of 0.33 with 0 decimals read '~0 of GDP "
                         "growth'", "guard: a fraction below 1 is shown as a percent, else decimals are added until the number "
                         "reads right; backup: unchanged"),
    "source-panel": ("Gemini judge 2026-12-06 AI reckoning Short 1:50 / 2:48: source excerpts re-cut to fill whole beats carried the "
                     "source channel's own burned-in graphics ('THE FALL OF AI-RELATED SHARES', a 1900 farm-workforce fact box) under "
                     "narration about something else", "guard: a source graphic that shares no number or word with the narration "
                     "around it is cut out of the clip, re-cut from the source (source_panels.py); backup: the clip as it was"),
    "browser-decoder": ("2026-12-06 review of the AI reckoning Short: 'visible jitter/shimmer in the hook and many of the source "
                        "clips' - an old run's video_decoder.json {\"decoder\": \"browser\"} still sent EVERY clip through Chrome's "
                        "seek-per-frame decoder (Html5Video), as the 2026-12-04 Iran explainer jittered", "guard: only the clips listed "
                        "as failed in video_decoder.json keep Chrome decoding; the rest use the frame-exact native decoder"),
    "quote-cut-off": ("2026-12-06 owner (Cembalest explainer): source quotes were 'very very brief, seem like a few seconds' and "
                      "cut off 'such that the person could not even complete a sentence'; then 'the sentence did not end with a full stop' "
                      "(caption periods are guesses)", "quotes: 8-25 s of whole sentences; caption text cleaned (spacing, [sighs]); "
                      "a sentence END is a Whisper period followed by a real pause (STOP_GAP), a START follows a heard period; "
                      "refine() sets both edges from Whisper word times on the source audio and ends on the sentence's last "
                      "word plus a breath; ends_quiet() drops any excerpt whose sound is still speech at the cut"),
    "ai-lookalike": ("2026-12-06 AI reckoning explainer: 14 Flow pictures were 'Photorealistic image of Michael Cembalest ... Daron "
                     "Acemoglu ... Alexandr Wang' (the job predates the flow_no_source_people prompt check)", "guard: a Flow picture "
                     "whose prompt named a person of the cast shows a still of the source at its line's moment (lookalike.py); "
                     "backup: the picture stays and the log says so"),
    "badge-cut": ("Gemini judge 2026-12-07 India Short 2:53: the end card's pill read 'DEFENCE LEAKS · CONDENSE' (tag cut at 24 "
                  "characters)", "short.fit_badge drops the trailing ' · PART', then whole words; guard rebuilds a cut badge from "
                  "the plan's tag"),
    "repeat-line": ("Gemini judge 2026-12-07 India Short 2:39: the punch-up line closed b9 and was all of b10 - heard twice in a "
                    "row", "short.dedupe_beats takes a sentence the next beat repeats out of the earlier beat before the voice "
                    "is made; an existing video loses the repeating beat (edit.drop_beat)"),
    "legal-source": ("2026-12-07 owner: 'some of our content is not legally sourced ... avoid other party videos which could put "
                     "the channel in jeopardy' (India explainer: 34 KAY Rated source shots of 6-8 s)", "guard: another creator's "
                     "clip plays at most legal_clip_max (4 s) in the portal window, muted and credited, all of them under "
                     "legal_third_party_share (15%) of the runtime; the rest of its slot gets our own picture of what is said, else a "
                     "headline card (legal_gate.py); licenses.json archives every shot's source"),
    "card-fill": ("2026-12-07 owner, India Short beat 2: 'it just dropped a giant text card on a black screen ... The Card must be "
                  "the absolute last resort' (11 of 21 beats, 23 of 23 explainer fills were cards: the gate's pool had no Short "
                  "pictures)", "guard: legal_gate pools the job's Flow pictures and the render's own pictures; a gap takes the "
                  "beat's own picture, then a matching one, then any picture; an old card fill is replaced (refill_cards); a card "
                  "only when the job has no picture at all"),
    "atlas-still": ("2026-12-07 owner, India explainer review: 'The Flow pictures are sitting there as static wallpapers'",
                    "guard: every generated still (Flow, Grok, AI image, bible, gap fill) becomes an Atlas depth-mesh plate with "
                    "an orbit / crane / overhead move (legal_gate.atlas_stills); a face gets the flat plane; the still stays if "
                    "Atlas can't render"),
    "source-run": ("2026-12-06 owner, AI reckoning Short: 'duplicate rendering' - every beat was ONE source clip for 10-32 s, "
                   "the same two podcast angles for 3 minutes", "guard: a source shot over 9 s in a Short gets cutaways of what is "
                   "said (Asset Bible, else the explainer's pictures) while the source plays on (short_variety.py); backup: the "
                   "source carries on"),
    "repeat-move": ("2026-12-06 owner: 'If a Short has to show the same picture twice, it must use a different camera move "
                    "(orbit, dolly, crane)'", "guard: camera_moves.framed_copy gives a picture shown again a move it has not had, "
                    "travelling moves first; backup: the rotation"),
    "short-over-3min": ("2026-12-06 owner: Cembalest Short 3:24, Weinstein Short 3:17 - the speed-up cap was hit, a warning "
                        "logged, and the Short rendered long (YouTube files it as a regular video, no Related link)",
                        "short.build: over 3:00 -> built again without breathers, then length_cut drops our opinion beats (latest "
                        "first), then a middle fact beat; hook, verdict and call to action stay"),
    "render-timeout": ("2026-12-06 Weinstein job: render pieces timed out (a clip the native compositor rejected mid-render; an "
                       "image that took over 30 s to load), the first explainer render failed 3 times and restarted (~50 min lost)",
                       "native-decoder probe of every clip before the render; a longer load timeout; a recovered piece keeps "
                       "the full piece count"),
    "same-framing": ("2026-12-06 owner: 'how come there are no overhead shots at all ... neither any camera view going around "
                     "people?' - every written shot was the same eye-level framing", "story_facts.shot_prompt: the framing is "
                     "chosen by the line (aerial / overhead / low / close ...) and never repeats the previous beat's; flow_batch "
                     "sends the best people / aerial beats as Veo orbit or rise clips while Video Studio's own daily Veo ledger allows"),
    "flow-refused-word": ("2026-12-06 owner: the factory sanitizes the prompt set before Flow; Video Studio sent its prompts raw, "
                          "and one refusal switches the Flow batch off for every video", "flow_batch_driver: Video Studio's own "
                          "flow_prompts.sanitize on every prompt before the Agent message"),
    "cold-open-stale": ("2026-12-06 review of the AI reckoning explainer: 'the Blueprint look is a failure ... Drafting Interrogatories' - "
                        "slot s3_8 had been re-made in a shaded look, but the cold open kept its own copy of the old flat blueprint "
                        "clip (vid/s3_8.mp4)", "guard: a cold-open shot of a slot whose clip was replaced in the beat editor plays "
                        "the replacement"),
    "chart-negative": ("2026-12-05 AI reckoning s2_1 'The Sell-Off': drawdowns (-12/-40/-70 %) drawn on a 0..1 axis, an empty "
                       "chart that passed", "guarded in charts.render (the bar axis spans min..max through zero)"),
    "card-moved": ("2026-12-16 job 20261216_141425 (Hummingbirds): the end card played as a framed 'spin' clip and the video "
                   "ended mid-spin; title/end card text cut at the frame edge", "legal_gate.static_bg keeps cards still; guard "
                   "puts any framed card clip back on its still picture (fit still); the video fades out over its last second"),
    "card-text-edge": ("2026-12-16 job 20261216_141425: card text cut off at the frame edge on the final frame",
                       "scan: the title and end beats' frames are checked with conveyor.text_at_edge; flagged for the editor"),
    "card-words": ("2026-12-16 job 20261216_141425: the end card read 'Hummingbirds Are / Tiny, Angry, / Physics-Defying' - "
                   "'Machines' cut by a hard 3-line limit", "cards._fit shrinks the font, then allows one more line; the card's "
                   "drawn lines are checked against its title (card_words) and repaired like card-text-edge"),
    "vo-slice": ("2026-12-16 job 20261216_141425 s3: after thinning, equal slots put the torpor picture under the tongue lines "
                 "it was never judged for", "conveyor.thin spans start at each picture's own line (line_starts); "
                 "conveyor.vo_slices checks every thinned picture's slot still says its planned line"),
    "chart-dark": ("2026-12-15 Grok Bot review of job 20261212_222706: 20 of 113 slots were charts on the near-black #0d1117 "
                   "page (87-96 % dark) - the black cards the owner kept seeing", "explainer._lit_chart: a chart is drawn "
                   "see-through over the card backdrop (previous picture blurred, else a lit gradient), never on the dark page"),
}


def _tall(data):
    w, h = data.get("w"), data.get("h")
    return not (w and h) or float(h) > float(w)


def _probe(path):
    """-> (width, height, duration) of a video, or (0, 0, 0)."""
    import subprocess
    from . import media
    try:
        r = subprocess.run([media._bin("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height:format=duration",
                            "-of", "json", str(path)], capture_output=True, text=True, timeout=20)
        j = json.loads(r.stdout or "{}"); s = (j.get("streams") or [{}])[0]
        return float(s.get("width") or 0), float(s.get("height") or 0), float((j.get("format") or {}).get("duration") or 0)
    except Exception:
        return 0.0, 0.0, 0.0


def _source_like(bg):
    return bg.get("rung") == "source" or str(bg.get("tag") or "").startswith("SOURCE")


def framed_windows(bgs, dur):
    """-> [(t0, t1)] while a whole-frame (fit=frame) source clip is on screen in a tall video. Such a clip sits across the card
    band (y 1000-1430 of 1920) and other people's clips burn their captions / text panels into exactly that part."""
    out = []
    for i, bg in enumerate(bgs):
        whole = (bg.get("type") == "video" and bg.get("fit") == "frame") or (bg.get("type") == "image" and bg.get("pos") is None
                                                                               and bg.get("fit") != "cover")   # source stills: framed too
        if whole and not bg.get("user") and _source_like(bg):
            out.append((bg.get("from") or 0, (bgs[i + 1].get("from") if i + 1 < len(bgs) else dur) or 0))
    return out


def _clear_framed(b):
    """Owner 2026-12-05 ("move them above it"): a graphic card / emoji that would play over a whole-frame source clip is lifted
    into the blurred band ABOVE the clip ("top": true; Teaser.tsx draws it there) -> [(what, count)]."""
    wins = framed_windows(b.get("bgs") or [], b.get("dur") or 0)
    if not wins: return []
    hit = lambda a, e: any(w0 < e and a < w1 for w0, w1 in wins)
    gfx = b.get("graphics") or []; out = []; n = 0
    for i, g in enumerate(gfx):
        nxt = gfx[i + 1]["at"] if i + 1 < len(gfx) else (b.get("dur") or 0)
        if (g.get("g") or {}).get("kind") != "cta" and not g.get("top") and hit(g["at"], g["at"] + min(nxt - g["at"], 4.6)):
            g["top"] = True; n += 1
    if n: out.append(("graphic card(s)", n))
    m = 0
    for ic in b.get("icons") or []:
        if not ic.get("top") and hit(ic["at"], ic["at"] + ic.get("dur", 0)): ic["top"] = True; m += 1
    if m: out.append(("emoji", m))
    return out


def _job_of(pub):
    pub = Path(pub).resolve()
    return pub.parent.parent if pub.parent.name in ("build", "short") else pub.parent


def _excerpt_of(job, src):
    """The source_excerpts original of a staged source clip (its name, without an _xNN lengthening suffix)."""
    import re
    stem = re.sub(r"_x\d+(?:b\d+)?$", "", Path(src).stem)
    for d in ("short", "build"):
        f = Path(job) / d / "source_excerpts" / f"{stem}.mp4"
        if f.is_file(): return f
    return None


def _fix_stat(g):
    v, k = g.get("value"), int(g.get("decimals") or 0)
    if not isinstance(v, (int, float)) or not v: return None
    if abs(round(v, k) - v) <= 0.1 * abs(v): return None
    if abs(v) < 1 and not str(g.get("suffix") or "").strip():
        g.update(value=round(v * 100, 1), suffix="%", decimals=0); return f"{v} shown as {round(v * 100)}%"
    while k < 2 and abs(round(v, k) - v) > 0.1 * abs(v): k += 1
    g["decimals"] = k; return f"{v} shown with {k} decimal(s)"


def _cta_badge(data, job, done):
    """End card pill cut mid-word (badge-cut): rebuilt from the Short plan's tag with short.fit_badge."""
    try: tag = json.loads((Path(job) / "short" / "plan.json").read_text(encoding="utf-8")).get("tag")
    except (OSError, ValueError): return
    if not tag: return
    from .short import fit_badge
    want = fit_badge(tag)
    for b in data.get("beats") or []:
        for g in b.get("graphics") or []:
            gg = g.get("g") or {}
            if gg.get("kind") == "cta" and gg.get("badge") and gg["badge"] != want and want.startswith(gg["badge"][:8]):
                done.append((b.get("id"), "badge-cut", f"end card label '{gg['badge']}' -> '{want}'")); gg["badge"] = want


def _cards(data, done):
    prev = set()
    for b in data.get("beats") or []:
        keep, mine = [], set()
        for g in b.get("graphics") or []:
            gg = g.get("g") or {}
            if gg.get("kind") == "stat":
                what = _fix_stat(gg)
                if what: done.append((b.get("id"), "stat-rounds-away", what))
            key = json.dumps(gg, sort_keys=True, default=str)
            if gg.get("kind") != "cta" and key in prev:
                done.append((b.get("id"), "card-repeat", f"{gg.get('kind')} card already shown in the previous beat: dropped")); continue
            keep.append(g); mine.add(key)
        if "graphics" in b: b["graphics"] = keep
        prev = mine


def _words_of(x):
    import re
    if isinstance(x, dict): return [w for k, v in x.items() if k not in ("kind", "icon", "e", "accent") for w in _words_of(v)]
    if isinstance(x, list): return [w for v in x for w in _words_of(v)]
    return [w for w in re.findall(r"[a-z0-9]+", str(x).lower()) if len(w) > 3]


def _card_early(data, done):
    import re
    beats = data.get("beats") or []
    norm = lambda w: re.sub(r"[^a-z0-9]", "", str(w).lower())
    for i, b in enumerate(beats[:-1]):
        nb = beats[i + 1]; keep = []
        mine = {norm(w[0]) for w in b.get("words") or []}
        nxt = [(norm(w[0]), w[1]) for w in nb.get("words") or []]
        for g in b.get("graphics") or []:
            gg = g.get("g") or {}; cw = set(_words_of(gg))
            if gg.get("kind") in ("cta", "hook") or not cw: keep.append(g); continue
            own, there = len(cw & mine), len(cw & {w for w, _ in nxt})
            if there >= 2 and there >= own + 2:
                hits = [j for j, (w, _) in enumerate(nxt) if w in cw]
                j0 = next((j for j in hits if sum(1 for k in hits if j <= k < j + 8) >= 2), hits[0])
                t = nxt[j0][1]
                at = round(min(max(0.3, t - 0.2), max(0.3, float(nb.get("dur") or 0) - 2.5)), 3)
                nb.setdefault("graphics", []).append({**g, "at": at}); nb["graphics"].sort(key=lambda x: x.get("at") or 0)
                done.append((b.get("id"), "card-early", f"{gg.get('kind')} card moved to {nb.get('id')} at {at:.1f}s (its words are spoken there)"))
                done.append((nb.get("id"), "card-early", f"{gg.get('kind')} card from {b.get('id')}"))
                continue
            keep.append(g)
        if "graphics" in b: b["graphics"] = keep


def _restore_stills(b, pub, done):
    import re
    for i, bg in enumerate(b.get("bgs") or []):
        if bg.get("type") != "image" or not bg.get("src"): continue
        m = re.match(r"^(.*)_still\.(?:jpg|png)$", Path(bg["src"]).name)
        if not m: continue
        clip = next((c for c in pub.rglob(m.group(1) + ".mp4") if c.is_file()), None)
        if not clip: continue
        nb = {k: bg[k] for k in ("from", "slot", "tag", "credit", "side_credit") if k in bg}
        nb.update(type="video", src=str(clip.relative_to(pub)).replace("\\", "/"), rate=1.0, fit="frame")
        b["bgs"][i] = nb
        done.append((b.get("id"), "recovered-still", f"{bg['src']} back to its clip {nb['src']}"))


def _cards_still(data, pub, done):
    """A title or end card that was given a camera move (a framed_* clip of a card still) plays its still picture instead."""
    from . import short_variety as sv
    for b in data.get("beats") or []:
        for i, bg in enumerate(b.get("bgs") or []):
            still = str(bg.get("still") or "")
            if bg.get("type") != "video" or not still or not bg.get("moves"): continue
            if not (b.get("id") in ("title", "end") or sv.CARD.search(Path(still).name) or "charts/" in still.replace("\\", "/")):
                continue
            if not (Path(pub) / still).is_file(): continue
            nb = {k: bg[k] for k in ("from", "slot", "credit", "side_credit") if k in bg}
            nb.update(type="image", src=still, fit="still", tag=str(bg.get("tag") or "GENERATED").replace(" · CAMERA", ""))
            b["bgs"][i] = nb
            done.append((b.get("id"), "card-moved", f"{Path(bg['src']).name} ({'/'.join(bg.get('moves') or [])}) back to its still {still}"))


def _frame_png(mp4, t, out):
    import subprocess
    from . import media
    subprocess.run([media._bin("ffmpeg"), "-v", "error", "-nostdin", "-y", "-ss", f"{max(0.0, t):.2f}", "-i", str(mp4),
                    "-frames:v", "1", str(out)], capture_output=True, timeout=60)
    return Path(out).is_file()


def card_shot(b, bg):
    """A title / end / chart card shot (or one made from such a still): 'title', 'end' or None."""
    from . import short_variety as sv
    names = " ".join(Path(str(bg.get(k) or "")).name for k in ("src", "still")).lower()
    if b.get("id") == "end" or "end_card" in names or "end card" in names: return "end"
    if b.get("id") == "title" or "title_card" in names: return "title"
    m = sv.CARD.search(names)
    return ("end" if m and "end" in m.group(0).lower() else "title") if m else None


def card_words(data, pub):
    """Grok 12-16 (141425's end card lost 'Machines'): every word of a card's title is on the card - read from the
    <card>.lines.json its maker writes. -> {beat id: [("card-words", detail)]}."""
    import re
    bad = {}
    norm = lambda t: [w for w in re.findall(r"[a-z0-9]+", str(t).lower())]
    for b in data.get("beats") or []:
        for i, bg in enumerate(b.get("bgs") or []):
            if not card_shot(b, bg): continue
            for rel in (bg.get("still"), bg.get("src")):
                note = Path(pub) / f"{rel}.lines.json" if rel else None
                if not note or not note.is_file(): continue
                try: n = json.loads(note.read_text(encoding="utf-8"))
                except (OSError, ValueError): break
                drawn = set(norm(" ".join(n.get("lines") or [])))
                miss = [w for w in norm(n.get("title")) if w not in drawn]
                if miss: bad.setdefault(b.get("id"), []).append(("card-words", f"shot {i}: card dropped {' '.join(miss)}"))
                break
    return bad


def card_text_edge(mp4, data, log=print):
    """Grok 12-16: a title or end card's text never runs off the frame - checked mid-shot, and the end card also on its last
    frame before the fade. -> {beat id: [("card-text-edge", "shot i: ...")]}."""
    import tempfile
    from . import conveyor
    bad = {}
    try:
        total = max((float(b.get("start") or 0) + float(b.get("dur") or 0) for b in data.get("beats") or []), default=0.0)
        beats = {b.get("id"): b for b in data.get("beats") or []}
        with tempfile.TemporaryDirectory() as d:
            for bid, i, bg, fa, fe in _shots(data):
                which = card_shot(beats.get(bid) or {}, bg)
                if not which: continue
                a, e = fa / FPS, fe / FPS
                ts = [(a + e) / 2] + ([min(e, total) - 1.2] if which == "end" else [])
                for t in ts:
                    f = Path(d) / f"{bid}_{i}_{t:.1f}.png"
                    if _frame_png(mp4, t, f) and conveyor.text_at_edge(f):
                        bad.setdefault(bid, []).append(("card-text-edge", f"shot {i}: {which} card text cut at the frame edge at {t:.1f}s"))
    except Exception as x:
        log(f"  card-text check skipped ({str(x)[:100]})")
    return bad


def _same_pose(b, pub, done):
    bgs = b.get("bgs") or []; i = 0
    while i < len(bgs):
        j = i
        while j + 1 < len(bgs) and bgs[j + 1].get("type") == "video" and bgs[j + 1].get("src") == bgs[i].get("src"): j += 1
        grp = bgs[i:j + 1]
        if bgs[i].get("type") == "video" and len(grp) > 1 and not any(g.get("start") for g in grp):
            _, _, L = _probe(pub / bgs[i]["src"])
            if L:
                ends = [(bgs[k + 1].get("from") if k + 1 < len(bgs) else b.get("dur")) or 0 for k in range(i, j + 1)]
                slots = [e - (g.get("from") or 0) for e, g in zip(ends, grp)]
                room = max(0.0, L - max(slots) - TAIL)
                for n, (g, sl) in enumerate(zip(grp, slots)):
                    st = round(room * n / (len(grp) - 1), 2)
                    left = L - st
                    if left < sl + TAIL: g["freezeAt"] = round(max(0.1, left - 0.12), 2)
                    else: g.pop("freezeAt", None)
                    if st: g["start"] = st
                done.append((b.get("id"), "same-pose", f"{len(grp)} slots of {bgs[i]['src']} start at different moments"))
        i = j + 1


def _held(b, bg, slot, d, pub, job, log, done):
    """A source clip held over 0.75 s on its last frame -> re-cut longer from the source. -> the new duration, or None.
    (2026-12-10 G4: was 2 s; a rung's own render is slowed or continued as a still in cutting.split.)"""
    from .cutting import HOLD_MAX
    rt = float(bg.get("rate") or 1.0); left = d / rt - float(bg.get("start") or 0)
    if left >= slot + TAIL - HOLD_MAX or not _source_like(bg): return None
    ex = _excerpt_of(job, bg["src"])
    if not ex: return None
    from . import source_visuals
    longer = source_visuals.extend_excerpt(job, ex, slot + TAIL + float(bg.get("start") or 0), log)
    if not longer: return None
    import shutil
    dst = (pub / bg["src"]).with_name(longer.name)
    if not dst.exists(): shutil.copy2(longer, dst)
    bg["src"] = str(dst.relative_to(pub)).replace("\\", "/")
    _, _, nd = _probe(dst)
    done.append((b.get("id"), "held-clip", f"source clip {left:.1f}s for a {slot:.1f}s slot: re-cut {nd or 0:.1f}s from the source"))
    return nd


def _native_decoder(data, pub, done):
    """browser-decoder: Chrome decoding (Html5Video) only for clips the native compositor rejected (video_decoder.json "browser")."""
    try: listed = set(json.loads((Path(pub) / "video_decoder.json").read_text(encoding="utf-8")).get("browser") or [])
    except (OSError, ValueError, AttributeError): listed = set()
    for b in data.get("beats") or []:
        n = 0
        for bg in b.get("bgs") or []:
            if bg.get("decoder") == "browser" and bg.get("src") not in listed:
                bg.pop("decoder"); n += 1
        if n: done.append((b.get("id"), "browser-decoder", f"{n} clip(s) back on the frame-exact native decoder"))


def _cold_open_follows_edits(data, done):
    """cold-open-stale: the cold open's copy of slot sX_Y (vid/sX_Y.mp4) plays the slot's beat-editor replacement (media/fb/...)."""
    import re
    beats = {b.get("id"): b for b in data.get("beats") or []}
    co = beats.get("cold_open")
    if not co: return
    for bg in co.get("bgs") or []:
        m = re.fullmatch(r"vid/(s\d+)_(\d+)\.mp4", str(bg.get("src") or ""))
        if not m or m[1] not in beats: continue
        new = [x for x in beats[m[1]].get("bgs") or [] if x.get("slot") == int(m[2]) and x.get("type") == "video"
               and str(x.get("src") or "").startswith("media/fb/")]
        if new and new[0]["src"] != bg["src"]:
            old = bg["src"]; bg["src"] = new[0]["src"]; bg.pop("decoder", None)
            if new[0].get("freezeAt") is not None: bg["freezeAt"] = new[0]["freezeAt"]
            done.append(("cold_open", "cold-open-stale", f"{old} -> {bg['src']} (the slot's re-made clip)"))


def guard(data, pub, log=print):
    """Check every shot of every beat in a Teaser timeline against the catalog and correct it in place.
    -> [(beat id, catalog id, what was done)]."""
    pub = Path(pub); tall = _tall(data); done = []; job = _job_of(pub)
    _cards(data, done)
    _card_early(data, done)
    if job is not None:   # owner 2026-12-04: real people come from the source, never an AI lookalike
        try:
            from . import lookalike
            lookalike.fix(data, pub, job, log, done)
        except Exception as e_:
            log(f"  lookalike check: skipped ({type(e_).__name__}: {str(e_)[:100]})")
        try:   # owner 2026-12-07: other creators' clips only as 2-4 s evidence, <= 15% of the runtime (legal_gate.py)
            from . import legal_gate, config as _c
            legal_gate.enforce(data, pub, job, _c.load(), log, done, probe=lambda s: _probe(pub / s)[2])
        except Exception as e_:
            log(f"  legal gate: skipped ({type(e_).__name__}: {str(e_)[:100]})")
        try:   # owner 2026-12-07: no static wallpapers - every generated still gets an Atlas depth-mesh move (legal_gate.atlas_stills)
            from . import legal_gate, config as _c
            legal_gate.atlas_stills(data, pub, job, _c.load(), log, done)
        except Exception as e_:
            log(f"  Atlas stills: skipped ({type(e_).__name__}: {str(e_)[:100]})")
    _native_decoder(data, pub, done)
    if job is not None: _cta_badge(data, job, done)
    _cold_open_follows_edits(data, done)
    for b in data.get("beats") or []:
        _restore_stills(b, pub, done)
        _same_pose(b, pub, done)
        bgs = b.get("bgs") or []
        for i, bg in enumerate(bgs):
            if bg.get("type") != "video" or not bg.get("src"): continue
            slot = ((bgs[i + 1].get("from") if i + 1 < len(bgs) else b.get("dur")) or 0) - (bg.get("from") or 0)
            w = h = d = None
            def probe():
                nonlocal w, h, d
                if d is None: w, h, d = _probe(pub / bg["src"])
            if _source_like(bg) and not bg.get("user"):
                try:
                    from . import source_panels, config as _c
                    source_panels.check(b, bg, slot, pub, job, _c.load(), log, done, TAIL)
                except Exception as e_:
                    log(f"  source panels {b.get('id')}: skipped ({type(e_).__name__}: {str(e_)[:100]})")
            if tall and _source_like(bg) and not bg.get("fit") and bg.get("pos") is None and not bg.get("seq") and not bg.get("user"):
                probe()
                if not w or w / max(h, 1) > 1.05:
                    bg["fit"] = "frame"; done.append((b.get("id"), "short-crop", "wide source clip shown whole (fit=frame)"))
            if bg.get("fit") in ("frame", "portal") and bg.get("punch"):
                bg.pop("punch", None); done.append((b.get("id"), "punch-on-whole", "zoom crop removed from a whole-frame clip"))
            if not bg.get("loop") and not bg.get("user") and not bg.get("seq"):
                probe()
                nd = _held(b, bg, slot, d, pub, job, log, done) if d else None
                if nd:
                    d = nd; left = nd / float(bg.get("rate") or 1.0) - float(bg.get("start") or 0)
                    if left < slot + TAIL: bg["freezeAt"] = round(max(0.1, left - 0.12), 2)
                    else: bg.pop("freezeAt", None)
            r = bg.get("rate")
            if r is not None and float(r) < 0.98 and not bg.get("user"):
                probe(); bg["rate"] = 1.0
                # a shot keeps playing TAIL s under the next one (Teaser.tsx overlap / dissolve): a clip that ends before then
                # must hold its last frame, or the player seeks past its end and the render stalls (2026-12-05, s2 c0deff...)
                if d and d < slot + TAIL: bg["freezeAt"] = round(max(0.1, d - 0.12), 2)
                else: bg.pop("freezeAt", None)
                done.append((b.get("id"), "slow-motion", f"rate {float(r):.2f} -> real speed"))
            elif bg.get("freezeAt") is None and not bg.get("loop") and not bg.get("user"):
                probe(); rt = float(bg.get("rate") or 1.0)
                if d and d / rt < slot + TAIL:
                    bg["freezeAt"] = round(max(0.1, d / rt - 0.12), 2)
                    done.append((b.get("id"), "overrun", f"clip ends {slot + TAIL - d / rt:.2f}s too early: last frame held"))
        if tall:
            for what, n in _clear_framed(b): done.append((b.get("id"), "card-over-source", f"{what} lifted above the clip ({n}): "
                                                                                       "it sat on a whole-frame source clip's own text"))
    if tall and job is not None:   # owner 2026-12-06: Shorts get the explainer's variety (source-run)
        try:
            from . import short_variety
            short_variety.cutaways(data, pub, job, log, done, probe=lambda s: _probe(pub / s)[2])
        except Exception as e_:
            log(f"  short variety: skipped ({type(e_).__name__}: {str(e_)[:100]})")
        try:   # 2026-12-09 (Taylor McMahon Short: 108 s of JRE in a 171 s Short): a cutaway with a face is taken out by
            # short_variety._uncut, which also took out the legal gate's fills - the source ran whole again. The gate has the
            # last word: any other creator's shot still over the cap is cut back to evidence here.
            from . import legal_gate, config as _c
            again = legal_gate.enforce(data, pub, job, _c.load(), log, done, probe=lambda s: _probe(pub / s)[2])
            if again: log(f"  legal gate (last word): {again:.0f}s of another creator's footage cut back after the cutaways")
        except Exception as e_:
            log(f"  legal gate (last word): skipped ({type(e_).__name__}: {str(e_)[:100]})")
    if job is not None:   # 2026-12-10 Joe Kent Short b9: the gates above can leave a beat with no picture at all (empty-beat)
        try:
            from . import legal_gate, config as _c
            legal_gate.fill_empty(data, pub, job, _c.load(), log, done, probe=lambda s: _probe(pub / s)[2])
        except Exception as e_:
            log(f"  empty beat: skipped ({type(e_).__name__}: {str(e_)[:100]})")
    try:   # 2026-12-11 He Turned Down Short b2: source shots added after the cutter crossed the source's own edits
        source_edits(data, pub, done)
    except Exception as e_:
        log(f"  source edits: skipped ({type(e_).__name__}: {str(e_)[:100]})")
    _cards_still(data, pub, done)   # Grok 12-16 (job 141425 ended on a spinning end card): cards never move
    if job is not None:   # owner 2026-12-07: every shot's source and license archived next to the job
        try:
            from . import legal_gate
            legal_gate.manifest(data, pub, job, "short" if tall else "explainer")
        except Exception as e_:
            log(f"  license manifest: skipped ({type(e_).__name__}: {str(e_)[:100]})")
    for bid, cid, what in done:
        log(f"  smoke guard {bid}: [{cid}] {what}")
    if done: log(f"  smoke guard: {len(done)} old bug(s) caught and corrected before the render")
    return done


def source_edits(data, pub, done, cuts=None):
    """source-jump, last word (2026-12-11 He Turned Down Short b2: "the source's own edit jumps inside this shot" + a 0.03 s flash).
    cutting.split snaps source pieces to the source's own shots, but (a) the excerpts the evidence / open-fill steps add come after
    it, (b) a piece split at an edit starts 0.04 s after it and so ran ~1 frame past the NEXT edit (the flash), and (c) a shot keeps
    playing TAIL s under the next one. On the final timeline: a source shot starting just before an edit moves past it; an edit
    inside the shown part splits the shot there (our seam, not the source's jump); every piece holds its last frame before the
    next edit. cuts(src) -> the clip's own edits (s); default cutting.cuts_maker(pub)."""
    if cuts is None:
        from .cutting import cuts_maker
        cuts = cuts_maker(Path(pub))
    for b in data.get("beats") or []:
        bgs = b.get("bgs") or []; out = []; bid = b.get("id")
        for i, bg in enumerate(bgs):
            if (bg.get("type") != "video" or not bg.get("src") or "SOURCE" not in str(bg.get("tag") or "").upper()
                    or any(bg.get(k) for k in ("user", "seq", "insert", "loop"))):
                out.append(bg); continue
            try: cs = sorted(float(c) for c in (cuts(bg["src"]) or []))
            except Exception: cs = []
            if not cs: out.append(bg); continue
            a = float(bg.get("from") or 0)
            e = float(bgs[i + 1].get("from", b.get("dur"))) if i + 1 < len(bgs) else float(b.get("dur") or 0)
            rt = float(bg.get("rate") or 1.0); s = float(bg.get("start") or 0)
            early = [c for c in cs if s + 0.005 < c <= s + 0.5]
            if early:
                s = round(early[-1] + 0.04, 3); bg = dict(bg, start=s)
                done.append((bid, "source-jump", f"shot {i} starts after the source's edit at {early[-1]:.2f}s"))
            inner = [c for c in cs if s + 0.5 < c < s + (e - a - 0.5) * rt]
            pieces = [bg]
            for c in inner:
                nb = dict(bg, **{"from": round(a + (c - s) / rt, 3), "start": round(c + 0.04, 3), "cut": True}); nb.pop("freezeAt", None)
                pieces.append(nb)
            if inner: done.append((bid, "source-jump", f"shot {i} split at the source's own edit(s) {', '.join(f'{c:.2f}s' for c in inner)}"))
            for k, pc in enumerate(pieces):
                pa = float(pc.get("from") or 0); pe = float(pieces[k + 1]["from"]) if k + 1 < len(pieces) else e
                ps = float(pc.get("start") or 0)
                nxt = [c for c in cs if c > ps + 0.02]
                if nxt and nxt[0] < ps + (pe - pa + TAIL) * rt:
                    fz = round(max(0.1, (nxt[0] - ps) / rt - 0.05), 3)
                    if pc.get("freezeAt") is None or float(pc["freezeAt"]) > fz:
                        pc["freezeAt"] = fz
                        done.append((bid, "source-jump", f"shot {i}: last frame before the source's edit at {nxt[0]:.2f}s held"))
            out.extend(pieces)
        b["bgs"] = out


def _shots(data, total_frames=None):
    """-> [(beat id, shot index, bg, first frame, end frame)] on the 30 fps timeline."""
    out = []
    for b in data.get("beats") or []:
        bgs = b.get("bgs") or []
        for i, bg in enumerate(bgs):
            a = (b.get("start") or 0) + (bg.get("from") or 0)
            e = (b.get("start") or 0) + ((bgs[i + 1].get("from") if i + 1 < len(bgs) else b.get("dur")) or 0)
            fa, fe = int(round(a * FPS)), int(round(e * FPS))
            if total_frames: fe = min(fe, total_frames)
            if fe > fa: out.append((b.get("id"), i, bg, fa, fe))
    return out


def stutter(d):
    """Share of frames that repeat the one before while their neighbours move (a frame barely changes, the frames around it
    do): the cadence of fps=30 on 24 fps footage (every 4th frame, ~0.2) and of slowed clips. Smooth slow motion is not
    counted. Calibrated 2026-12-05 on the AI-reckoning explainer: real-speed clips 0.00-0.06, every stuttering one >= 0.15."""
    n = k = 0
    for i in range(1, len(d) - 1):
        nb = max(d[i - 1], d[i + 1])
        if nb > 0.08:
            n += 1; k += d[i] < 0.25 * nb
    return k / n if n >= 20 else 0.0


HELD_DIFF, HELD_MAX_S = 0.05, 1.0   # a frame-to-frame change this small = standing still; flagged past 1 s (0.75 s + slack)


def measure(diffs, lumas, a, e, bg):
    """Problems in one shot from its per-frame differences and brightness (frames a..e-1). -> [(catalog id, detail)]."""
    probs = []
    d = diffs[a + 1:e]; l = lumas[a:e]
    if len(d) < 6: return probs
    # flash: a hard cut leaves a picture on screen for under 0.5 s (dissolves rise gradually and are not cuts)
    srt = sorted(d); med = srt[len(srt) // 2]
    cuts = [k for k, x in enumerate(d) if x > max(28.0, 8 * med)]
    edges = [0] + [k + 1 for k in cuts] + [len(d) + 1]
    for p, q in zip(edges, edges[1:]):
        if 0 < q - p < int(0.5 * FPS) and not (p == 0 and q - p < 3):
            probs.append(("flash", f"a picture on screen for {(q - p) / FPS:.2f}s at +{p / FPS:.1f}s")); break
    # stutter: a moving video shot whose frames repeat often (skip the held last frame and the 0.4 s seam dissolve)
    if bg.get("type") == "video":
        hold = bg.get("freezeAt")
        end = len(d) if hold is None else min(len(d), int(float(hold) * FPS) - 1)
        m = d[int(1.0 * FPS):end]   # past the 0.9 s double exposure
        reps = stutter(m)
        if len(m) >= FPS and reps >= 0.10:
            probs.append(("stutter", f"{reps:.0%} of frames repeat while the picture moves"))
    # 2026-12-10 G2/G3/G4 (owner: "glitchy transitional jumps ... pauses of more than a second as if the video froze")
    tag = str(bg.get("tag") or "").upper()
    # owner 2027-01-01 postmortem (nickel): a chart laid over its backdrop (_lit_<beat>.jpg) or the title card is still on
    # purpose - its text has to be read - yet every scan flagged it "camera-hold", and the repair swapped charts for pictures
    nm = str(bg.get("src") or "").replace("\\", "/").rsplit("/", 1)[-1].lower()
    chart = bg.get("fit") == "still" and (nm.startswith(("_lit_", "_title_card", "_end_card")) or "chart" in nm)
    if bg.get("type") != "graphic" and "CARD" not in tag and not chart:
        run = best = 0
        for x in d:
            run = run + 1 if x < HELD_DIFF else 0; best = max(best, run)
        if best > int(HELD_MAX_S * FPS):
            probs.append(("held-frame" if bg.get("type") == "video" else "camera-hold", f"the picture stands still for {best / FPS:.1f}s"))
    if "SOURCE" in tag and [k for k in cuts if int(0.5 * FPS) < k < len(d) - int(0.5 * FPS)]:
        probs.append(("source-jump", "the source's own edit jumps inside this shot"))
    # black hole: 0.2 s+ of black inside the shot (not its first or last 3 frames)
    run = best = 0
    for x in l[3:-3]:
        run = run + 1 if x < 8 else 0; best = max(best, run)
    if best >= int(0.2 * FPS): probs.append(("black-hole", f"{best / FPS:.2f}s of black"))
    return probs


def _no_captions(g):
    """The frame without its caption / icon band. 2026-12-11 (job 20261211_021013): burned karaoke captions change a word's
    colour on an otherwise still picture, and the scan read that as stutter (28-60% on camera moves measuring 0-2% without
    captions) and the page turns as flashes. Wide: the bottom 30% (captions + emoji); tall: 62-94% of the height."""
    h, w = g.shape[:2]
    if h > w:
        import numpy as np
        return np.concatenate([g[: int(h * 0.62)], g[int(h * 0.94):]], axis=0)
    return g[: int(h * 0.70)]


def _frames(mp4, start=0, end=None):
    """-> (diffs, lumas): mean absolute difference to the previous frame and mean brightness, per frame (160x90 grey)."""
    import cv2, numpy as np
    cap = cv2.VideoCapture(str(mp4)); diffs, lumas = [], []
    if start: cap.set(cv2.CAP_PROP_POS_FRAMES, start)
    prev = None; n = start
    while end is None or n < end:
        ok, fr = cap.read()
        if not ok: break
        # float: a slow camera move changes each frame by a fraction of a grey level - rounded to whole levels it read as frozen
        g = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY).astype(np.float32)
        g = cv2.resize(_no_captions(g), (160, 90), interpolation=cv2.INTER_AREA)
        diffs.append(0.0 if prev is None else float(np.abs(g - prev).mean()))
        lumas.append(float(g.mean()) if g.max() < 40 else 255.0)   # 'black' = dark AND nothing lit (a dark neon scene is not black)
        # 2026-12-10: "prev = g; n += 1" had slid into the comment above (474f7be, 12-05): every diff was 0, so the flash and
        # stutter checks never fired and a scan with an end frame never stopped counting
        prev = g; n += 1
    cap.release()
    return diffs, lumas


def _detail(mp4, t, w=270):
    """Edge density (per mille) of the frame at t, above the captions and below the top tag; None when unreadable."""
    import subprocess
    import numpy as np
    from . import media
    r = subprocess.run([media._bin("ffmpeg"), "-v", "error", "-nostdin", "-ss", f"{t:.2f}", "-i", str(mp4), "-frames:v", "1",
                        "-vf", f"scale={w}:-2,format=gray", "-f", "rawvideo", "-"], capture_output=True, timeout=60).stdout
    if len(r) < w * 10: return None
    a = np.frombuffer(r, np.uint8)[: (len(r) // w) * w].reshape(-1, w).astype(float)
    h = a.shape[0]; a = a[int(h * 0.06):int(h * 0.62)]
    return float((np.abs(np.diff(a, axis=1)) > 25).mean() * 1000)


def dark_stretch(mp4, log=print, longest=3.0, empty=10.0):
    """The finished file never shows an EMPTY dark frame (no picture: backdrop or a blank image) for more than `longest` s.
    Calibrated 2026-12-10: empty frames score 0-7 edges per mille above the captions, dark charts and stat cards 19-55, so
    animated charts and cards on dark backgrounds pass. -> [(start, end)] of the empty stretches."""
    import re, subprocess
    try:
        from . import media
        o = subprocess.run([media._bin("ffmpeg"), "-v", "info", "-nostdin", "-i", str(mp4), "-an", "-vf",
                            f"scale=240:-2,blackdetect=d={longest}:pic_th=0.90:pix_th=0.10", "-f", "null", "-"],
                           capture_output=True, text=True, timeout=1800).stderr
        cands = [(float(x), float(y)) for x, y in re.findall(r"black_start:([\d.]+) black_end:([\d.]+)", o)]
        bad = []
        for a, e in cands:   # within each dark stretch, the runs of frames with no picture detail
            t, run = a, None
            while t < e:
                d = _detail(mp4, t)
                if d is not None and d < empty: run = run if run is not None else t
                else:
                    if run is not None and t - run >= longest: bad.append((run, t))
                    run = None
                t += 0.5
            if run is not None and e - run >= longest: bad.append((run, e))
    except Exception as x:
        log(f"  dark-stretch check skipped ({str(x)[:100]})"); return []
    log("  smoke: [dark-stretch] " + ", ".join(f"{a:.1f}-{e:.1f}s" for a, e in bad) if bad else "  smoke: no empty dark stretch")
    return bad


def av_drift(mp4, log=print, most=0.5):
    """The finished file's video stream is as long as its audio (within `most` s). -> the gap in s (0.0 when fine/unknown)."""
    try:
        from . import ffassembly, media
        import subprocess
        v = ffassembly.video_secs(mp4)
        o = subprocess.run([media._bin("ffprobe"), "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=duration",
                            "-of", "csv=p=0", str(mp4)], capture_output=True, text=True, timeout=120).stdout.strip().strip(",")
        a = float(o) if o and o != "N/A" else media.dur(mp4)
    except Exception as e:
        log(f"  av-drift check skipped ({str(e)[:100]})"); return 0.0
    gap = abs(a - v) if v else 0.0
    log(f"  smoke: [av-drift] video {v:.1f}s vs audio {a:.1f}s" if gap > most else "  smoke: picture and voice the same length")
    return gap if gap > most else 0.0


def silent_hook(mp4, log=print, secs=30.0, longest=1.5):
    """G5: the finished video's first `secs` never go quiet for more than `longest` s. -> [(start, end)] of the silences."""
    try:
        from . import media
        bad = [(a, e) for a, e in media.silences(mp4, noise="-45dB", d=longest) if a < secs]
    except Exception as e:
        log(f"  silent-hook check skipped ({str(e)[:100]})"); return []
    log("  smoke: [silent-hook] " + ", ".join(f"{a:.1f}-{e:.1f}s" for a, e in bad) if bad else "  smoke: hook has sound throughout")
    return bad


def scan(mp4, data, log=print, only=None, report=True):
    """Measure every shot of every beat (or only beats in `only`) in a rendered video. -> {beat id: [(catalog id, detail)]}."""
    mp4 = Path(mp4)
    shots = [s for s in _shots(data) if not only or s[0] in only]
    if not shots: return {}
    a0 = min(s[3] for s in shots) if only else 0
    e0 = max(s[4] for s in shots) if only else None
    diffs, lumas = _frames(mp4, a0, e0)
    bad = {}
    for b in data.get("beats") or []:   # 2026-12-10 (empty-beat): a beat with no shot has nothing for measure() to look at
        if b.get("id") != "end" and float(b.get("dur") or 0) > 0.3 and not b.get("bgs") and (not only or b.get("id") in only):
            bad.setdefault(b.get("id"), []).append(("empty-beat", f"no picture for {float(b.get('dur') or 0):.1f}s"))
    first_of = {}   # 2026-12-10 (same-picture): one made picture on two beats
    for b in data.get("beats") or []:
        for bg in b.get("bgs") or []:
            src = str(bg.get("src") or "")
            if not src or str(bg.get("tag") or "").upper().startswith(("SOURCE", "YOUR")): continue
            # 2026-12-25 (job 20261225_182203): the cold open previews shots from the body on purpose - a body shot that is also in
            # the cold open is not a repeat (smoke repair swapped 3 real Koda clips for reference stills over it)
            if b.get("id") == "cold_open": continue   # body beats are still compared with each other
            if src in first_of and first_of[src] != b.get("id") and (not only or b.get("id") in only):
                bad.setdefault(b.get("id"), []).append(("same-picture", f"{Path(src).name} is already on {first_of[src]}"))
            first_of.setdefault(src, b.get("id"))
    for bid, i, bg, a, e in shots:
        for cid, detail in measure(diffs, lumas, a - a0, min(e - a0, len(diffs)), bg):
            bad.setdefault(bid, []).append((cid, f"shot {i}: {detail}"))
    for bid, ps in card_text_edge(mp4, data, log).items():   # Grok 12-16 (job 141425): card text off the frame
        if not only or bid in only: bad.setdefault(bid, []).extend(ps)
    try:   # ... and every word of the card's title on it
        pub = mp4.parent.parent / ("short" if _tall(data) else "build") / "public"
        for bid, ps in card_words(data, pub).items():
            if not only or bid in only: bad.setdefault(bid, []).extend(ps)
    except Exception as x:
        log(f"  card-words check skipped ({str(x)[:100]})")
    for bid, ps in bad.items():
        log(f"  smoke scan {bid}: " + "; ".join(f"[{c}] {d}" for c, d in ps))
    log(f"  smoke scan: {len(shots)} shot(s) checked, " + (f"{len(bad)} beat(s) need a splice: {', '.join(bad)}" if bad else "all clean"))
    if report:
        try:
            out = mp4.with_suffix(".smoke.json")
            prev = json.loads(out.read_text(encoding="utf-8")) if (only and out.exists()) else {}
            beats = {k: v for k, v in (prev.get("beats") or {}).items() if not only or k not in only}
            beats.update({k: [{"bug": c, "detail": d, "why": CATALOG.get(c, ("", ""))[0]} for c, d in v] for k, v in bad.items()})
            out.write_text(json.dumps({"video": mp4.name, "beats": beats}, indent=1), encoding="utf-8")
        except OSError:
            pass
    return bad
