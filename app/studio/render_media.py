"""Validate the exact public-dir videos sent to Remotion; never modify sources."""
import json
import math
import subprocess
from pathlib import Path
from . import media


def inspect_video(path):
    """Return fully decoded duration/fps or raise on unreadable/missing frames.

    Container duration alone is not proof a clip decodes to its advertised end.
    Decode every video frame strictly, with a bounded timeout and no output file.
    """
    path = Path(path)
    if not path.is_file() or path.stat().st_size == 0:
        raise ValueError('missing or empty video')
    probe = subprocess.run([media._bin('ffprobe'), '-v', 'error', '-select_streams', 'v:0',
        '-show_entries', 'stream=width,height,duration,avg_frame_rate,nb_frames',
        '-of', 'json', str(path)], capture_output=True, text=True, timeout=30)
    if probe.returncode or probe.stderr.strip():
        raise ValueError('ffprobe: ' + probe.stderr.strip()[:200])
    streams = json.loads(probe.stdout).get('streams', [])
    if not streams or not streams[0].get('width') or not streams[0].get('height'):
        raise ValueError('no usable video stream')
    stream = streams[0]
    num, den = stream.get('avg_frame_rate', '0/1').split('/')
    fps = float(num) / float(den)
    if not math.isfinite(fps) or fps <= 0:
        raise ValueError('invalid frame rate')
    decoded = subprocess.run([media._bin('ffmpeg'), '-nostdin', '-v', 'error',
        '-xerror', '-err_detect', 'explode', '-i', str(path), '-map', '0:v:0',
        '-an', '-sn', '-dn', '-fps_mode', 'passthrough', '-progress', 'pipe:1',
        '-f', 'null', '-'], capture_output=True, text=True, timeout=180)
    if decoded.returncode or decoded.stderr.strip():
        raise ValueError('decode: ' + decoded.stderr.strip()[:200])
    progress = dict(line.split('=', 1) for line in decoded.stdout.splitlines() if '=' in line)
    frames = int(progress.get('frame', '0').strip())
    duration = float(progress.get('out_time_us', '0')) / 1_000_000
    if frames < 1 or not math.isfinite(duration) or duration <= 0:
        raise ValueError('no decodable frames')
    declared_frames = stream.get('nb_frames', 'N/A')
    if declared_frames != 'N/A' and frames < int(declared_frames):
        raise ValueError(f'missing frames: decoded {frames}, declared {declared_frames}')
    advertised = float(stream.get('duration', duration))
    if advertised - duration > max(0.25, 2 / fps):
        raise ValueError(f'truncated duration: decoded {duration:.3f}s, declared {advertised:.3f}s')
    return {'duration': min(duration, advertised), 'fps': fps, 'frames': frames}


def sanitize_timeline(data, public_dir, log, stop=lambda: False):
    """Fallback bad assets and clamp source seeks, including edited backgrounds.

    Cache only within this pass: repeated assets decode once, repaired files are
    rechecked on the next render. All decisions apply to the staged public files.
    """
    root = Path(public_dir).resolve()
    checked = {}
    try:   # 2026-12-30: clips re-keyed before they are measured, so two builds of one timeline are identical
        from . import asset_gate; asset_gate.prep_clips(data, public_dir, log)
    except Exception as e: log(f"  clip re-key skipped ({str(e)[:120]})")
    try:
        dec = json.loads((root / "video_decoder.json").read_text(encoding="utf-8"))
        # 2026-12-06: an older run's "every clip" switch ({"decoder": "browser"}) is no longer obeyed - it put the whole AI
        # reckoning Short on Chrome's seek-per-frame decoder (jitter). Only the clips that failed keep it (owner 2026-12-04).
        browser_srcs = set(dec.get("browser") or [])
    except (OSError, ValueError, AttributeError):
        browser_srcs = set()
    for beat in data['beats']:
        for index, bg in enumerate(beat.get('bgs', [])):
            if stop():
                raise RuntimeError('cancelled')
            if bg.get('type') != 'video':
                continue
            if bg.get('src') in browser_srcs: bg['decoder'] = 'browser'
            elif bg.get('decoder') == 'browser': bg.pop('decoder')
            try:
                path = (root / bg['src']).resolve()
                if not path.is_relative_to(root):
                    raise ValueError('video escapes public directory')
                if path not in checked:
                    try:
                        checked[path] = inspect_video(path)
                    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
                        checked[path] = str(error)
                info = checked[path]
                if isinstance(info, str):
                    raise ValueError(info)
                rate = float(bg.get('rate', 0.85))
                start = float(bg.get('start', 0))
                if not math.isfinite(rate) or rate <= 0 or not math.isfinite(start) or start < 0:
                    raise ValueError('invalid playback rate/start')
                # Keep at least two source frames away from EOF; Freeze's timeline
                # frame is multiplied by playbackRate before the source is sought.
                safe = (info['duration'] - start - 2 / info['fps']) / rate
                if safe < 1 / 30:
                    raise ValueError('source start is beyond the last safe frame')
                if bg.get('loop') is not None:
                    loop = float(bg['loop'])
                    if not math.isfinite(loop) or loop <= 0:
                        raise ValueError('invalid loop duration')
                    bg['loop'] = min(loop, safe)
                else:
                    freeze = float(bg.get('freezeAt', safe))
                    if not math.isfinite(freeze) or freeze < 0:
                        raise ValueError('invalid freeze time')
                    bg['freezeAt'] = min(freeze, safe)
                log(f"Media preflight: {bg['src']} OK ({info['frames']} decoded frames; safe hold {safe:.3f}s)")
            except (OSError, ValueError, KeyError, TypeError, ZeroDivisionError) as error:
                still = still_of_clip(public_dir, bg['src']) if bg.get('type') == 'video' and bg.get('src') else None
                if still:
                    beat['bgs'][index] = _still_bg(bg, still)
                    log(f"Media preflight: {bg.get('src', '?')} invalid ({error}) -> a still of the clip")
                    continue
                title = beat.get('title') or ' '.join(str(w[0]) for w in beat.get('words', [])[:12]) or beat['id'].replace('_', ' ')
                beat['bgs'][index] = {**{k: bg[k] for k in ('from', 'slot') if k in bg},
                    'type': 'graphic', 'g': {'kind': 'headline', 'text': title[:90],
                    'kicker': 'VIDEO STUDIO', 'sub': ''}}
                log(f"Media preflight: {bg.get('src', '?')} invalid ({error}) -> headline card")
    try:   # owner 2026-12-05: every asset good before assembly, a backup still of every clip made before the bundle
        from . import asset_gate; asset_gate.gate(data, public_dir, log)
    except Exception as e: log(f"  asset gate skipped ({str(e)[:120]})")
    return data


def still_of_clip(public_dir, src):
    """owner 2026-12-04 (Katt s1_7: a STAGE park clip the compositor could not read became a text card): a frame from the middle
    of the clip as a JPEG under img/, so the slot keeps its picture. -> relative src or None."""
    import subprocess
    root = Path(public_dir); clip = root / src
    out = root / "img" / (Path(src).stem + "_still.jpg"); out.parent.mkdir(parents=True, exist_ok=True)
    if out.is_file() and out.stat().st_size > 2000: return f"img/{out.name}"
    try:
        d = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(clip)],
                                 capture_output=True, text=True, timeout=30).stdout.strip() or 0)
        for t in ([d * 0.5, d * 0.25, 0.0] if d > 0 else [0.0]):
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", str(clip), "-frames:v", "1", "-q:v", "2", str(out)],
                           capture_output=True, timeout=60)
            if out.is_file() and out.stat().st_size > 2000: return f"img/{out.name}"
    except Exception:
        pass
    return None


def _still_bg(bg, still):
    return {**{k: bg[k] for k in ("from", "slot", "tag", "side_credit", "cut") if k in bg}, "type": "image", "src": still, "cam": "push"}


def fallback_failed_video(timeline, public_dir, error, log):
    """Recover a runtime-only compositor failure without deleting a healthy source.

    Only URLs naming a video actually present in this timeline may be replaced.
    Native compositor failures switch videos to browser decoding first. A second
    failure for an already switched asset uses a card, bounding retries.
    """
    import re
    from urllib.parse import unquote
    if not any(x in error for x in ("Could not extract frame", "No frame found", "delayRender()")):
        return False
    match = re.search(r"/public/([^\s?&\"')]+?\.mp4)", unquote(error))
    if not match: return False
    src = match.group(1)
    root = Path(public_dir).resolve()
    if not (root / src).resolve().is_relative_to(root): return False
    path = Path(timeline)
    data = json.loads(path.read_text(encoding="utf-8"))
    targets = [bg for beat in data.get("beats", []) for bg in beat.get("bgs", [])
               if bg.get("type") == "video" and bg.get("src") == src]
    if not targets: return False
    if any(bg.get("decoder") != "browser" for bg in targets):
        # owner 2026-12-04: only THIS clip goes to Chrome decoding (it stutters); switching all 104 clips made the whole
        # Iran explainer jitter because one clip failed on a full disk
        for bg in targets: bg["decoder"] = "browser"
        try: dec = json.loads((root / "video_decoder.json").read_text(encoding="utf-8"))
        except (OSError, ValueError): dec = {}
        dec["browser"] = sorted(set(dec.get("browser") or []) | {src})   # remembered across rebuilds, this clip only
        (root / "video_decoder.json").write_text(json.dumps(dec), encoding="utf-8")
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        log(f"Runtime media recovery: native compositor rejected {src}; that clip ({len(targets)} slot(s)) switches to Chrome decoding; the other clips keep the native decoder")
        return True
    replaced = 0
    for beat in data.get("beats", []):
        for i, bg in enumerate(beat.get("bgs", [])):
            if bg.get("type") != "video" or bg.get("src") != src: continue
            still = still_of_clip(root, src)
            if still:
                beat["bgs"][i] = _still_bg(bg, still)
            else:
                text = beat.get("title") or " ".join(str(w[0]) for w in beat.get("words", [])[:12]) or beat.get("id", "Video")
                beat["bgs"][i] = {**{k:bg[k] for k in ("from", "slot") if k in bg},
                    "type":"graphic", "g":{"kind":"headline", "text":text[:90], "kicker":"VIDEO STUDIO", "sub":""}}
            replaced += 1
    if not replaced: return False
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    log(f"Runtime media recovery: {src} failed in compositor; {replaced} slot(s) -> a still of the clip (a headline card only if no frame could be read); original file retained")
    return True
