"""One Flow batch for Video Studio, on Video Studio's own Flow code (studio.flow_web, studio.flow_prompts).

Owner 2026-11-30: whole batches to Google Flow as ONE Agent message, never prompt by prompt. Owner 2026-12-06: "nothing in
this project should be importing from video factory" - the browser, sign-in check, project, send, tiles, download, refusal
check, sanitizer and Veo ledger are all this project's own code.

    python scripts/flow_batch_driver.py <batch.json> <out_dir> [--wait-min 30]

batch.json: {"title", "beats": [{"id", "prompt", "narration", "refs"?, "angle"?}], "context", "project"?, "first_n"?,
             "veo"?: [beat ids, best first], "veo_max", "veo_daily", "jobs_dir"}
out_dir/<id>.jpg for every picture matched (a Veo scene: its poster frame, and <id>.mp4 the clip); out_dir/result.json.
Exit codes: 0 done (maybe partial), 2 blocked (sign-in, busy, layout), 3 FLAGGED (a rate-limit or unusual-activity notice:
the caller switches the Flow batch rung off for good).
"""
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from studio import flow_prompts as fp  # noqa: E402
from studio import flow_web as fw  # noqa: E402

log = fw.log


def _rematch(rows, got, cfg, tries=2):
    """2026-11-30 (Flydubai redo): Flow made 16 pictures without the "S03" titles. A short, strict ask to Video Studio's
    own LLM, retried; a reply that can't be read matches nothing (a picture is never guessed onto a beat)."""
    if not rows or not got:
        return {}
    from studio.llm import LLM
    listing = "\n".join(f"T{i}: {'VIDEO' if t.get('video') else 'IMAGE'} titled \"{t.get('label') or '(untitled)'}\""
                        for i, t in enumerate(got))
    scenes = "\n".join(f"{r['asset']}: {'VIDEO' if r['mode'] == 'video' else 'IMAGE'} - {r['prompt'][:160]}" for r in rows)
    ask = ("Match each generated item (by its title) to the scene it was made for; an IMAGE only to an IMAGE scene, a VIDEO "
           "only to a VIDEO scene. Leave out any you are unsure of.\n"
           f"ITEMS:\n{listing}\n\nSCENES:\n{scenes}\n\n"
           'Reply with ONLY a JSON object: {"<scene id>": "T<number>", ...}')
    for _ in range(tries):
        try:
            with LLM(cfg, log, lambda: False) as llm:
                j = llm.chat_json("You reply with one JSON object only.", ask, max_tokens=1500)
        except Exception as e:
            log(f"  re-matching: {str(e)[:100]}"); continue
        out, used, ids = {}, set(), {r["asset"] for r in rows}
        for asset, tid in (j or {}).items():
            m = re.match(r"T(\d+)$", str(tid).strip())
            if asset in ids and m and int(m.group(1)) < len(got) and int(m.group(1)) not in used:
                used.add(int(m.group(1))); out[asset] = got[int(m.group(1))]
        return out
    return {}


def _wait_stall(page, before, expected, minutes, msg, first_wait=5.0, stall=3.0, video=False, said=None):
    """Poll Flow's grid every 20 s until every item is in, or no NEW item has come for `stall` minutes (none at all:
    `first_wait` minutes), or `minutes` in all. Owner 2026-12-03: a batch had 7 of 20 by minute 5 and then nothing."""
    t0, last, changed, steady, approved = time.time(), -1, time.time(), 0, False
    asked, first_from, quota_done = 0, t0, False
    new = []
    while time.time() - t0 < minutes * 60:
        page.wait_for_timeout(20000)
        why = fw.check_session(page, msg)      # raises Flagged on a rate / unusual-activity notice; -> Flow's refusal words
        if why and said is not None and not said.get("refusal"):
            said["refusal"] = why; log(f"  Flow said: \"{why[:300]}\"")
        if video and not approved:
            approved = fw.approve(page)
        new = [t for t in fw.tiles(page) if t["key"] not in before]
        if not new and not quota_done:
            try:   # 2026-12-12: Flow stopped to ask how to spend a short daily allowance - answer it, wait again
                if fw.quota_choice(page): quota_done = True; first_from = time.time()
            except Exception as e:
                log(f"  could not answer Flow's allowance question ({str(e)[:100]})")
        if not new and asked < 2 and time.time() - t0 >= 40 and time.time() - first_from >= 40:
            try:   # 2026-12-11: the agent stopped to ask a question (Veo clip length) and made nothing - answer it, wait again
                if fw.answer_question(page, msg): asked += 1; first_from = time.time()
            except Exception as e:
                log(f"  could not answer Flow's question ({str(e)[:100]})")
        if len(new) != last:
            changed, steady = time.time(), 0
        else:
            steady += 1
        last = len(new)
        log(f"  {time.time() - t0:4.0f} s: {len(new)} of {expected} new item(s)")
        if len(new) >= expected and steady >= 1:
            return new
        if not new and time.time() - first_from >= first_wait * 60:
            return []
        if not new and said and said.get("refusal") and time.time() - t0 >= 120:   # 2026-12-07: a refusal used to cost the full wait
            log("  Flow refused and made nothing; not waiting any longer")
            return []
        if new and (time.time() - changed) / 60 >= stall:
            log(f"  no new item for {stall:g} min - continuing with the {len(new)} Flow made")
            return new
    return new


def _evidence(page, out, msg=""):
    """An empty batch keeps what Flow showed (its Agent chat is gone once the project closes): flow_page.png + flow_page.txt."""
    try:
        page.screenshot(path=str(out / "flow_page.png"))
    except Exception:
        pass
    try:
        txt = "\n\n".join(fr.locator("body").inner_text() for fr in page.frames)
        (out / "flow_page.txt").write_text(txt.replace(msg, "[our message]") if msg else txt, encoding="utf-8")
        log(f"  Flow's page saved: {out / 'flow_page.png'}, {out / 'flow_page.txt'}")
    except Exception:
        pass


def main():
    args = sys.argv[1:]
    batch, out = Path(args[0]), Path(args[1])
    wait_min = float(args[args.index("--wait-min") + 1]) if "--wait-min" in args else 30.0
    out.mkdir(parents=True, exist_ok=True)
    res = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "saved": [], "veo": [], "project": None, "error": None}
    save = lambda: (out / "result.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
    from studio import config
    cfg = config.load()

    data = json.loads(batch.read_text(encoding="utf-8"))
    beats = data["beats"]
    first = int(data.get("first_n") or 1)   # after the reference pictures already in a reopened project (S01, S02 ...)
    for b in beats:   # owner 2026-12-06: one refused word must not cost the whole batch (a refusal switches it off)
        clean = fp.sanitize(b["prompt"])
        if clean != b["prompt"]:
            log(f"  {b['id']}: prompt sanitized for Flow")
        b["prompt"] = clean
    veo = fp.veo_rows(beats, data, log)
    rows = [{"n": i, "mode": "video" if b["id"] in veo else "still",
             "prompt": b["prompt"] + (" " + veo[b["id"]] if b["id"] in veo else ""),
             "narration": b.get("narration") or "", "refs": b.get("refs") or []} for i, b in enumerate(beats, first)]
    todo = [{"asset": b["id"], "n": r["n"], "mode": r["mode"], "prompt": r["prompt"]} for b, r in zip(beats, rows)]
    code, pw, ctx, lock = 0, None, None, fw.Lock(cfg)
    try:
        lock.acquire("Video Studio flow batch")
        pw, ctx, page = fw.open_browser(cfg, onscreen=False)
        res["project"] = fw.open_project(page, data["project"]) if data.get("project") else None
        if res["project"]:
            log(f"Flow project (reopened, with the Asset Bible pictures): {res['project']}")
            for r in rows:   # owner 2026-12-02: the bible's own picture is the ingredient, so it is the same man
                for ref in r["refs"]:
                    r["prompt"] += (f" Use the reference image titled \"{ref['label']}\" in this project ({ref['name']}) "
                                    f"as an ingredient so it looks exactly the same.")
        else:
            if data.get("project"):
                log("Flow: the Asset Bible project did not open; a new project without its pictures")
            res["project"] = fw.new_project(page)
            log(f"Flow project: {res['project']}")
        ctx_line = str(data.get("context") or "").strip()   # the story facts, once for the whole message
        msg = fw.SCENE_PREAMBLE + ("\n" + fp.VIDEO_NOTE if veo else "") \
            + (f"\nEvery scene stays true to these story facts: {ctx_line}" if ctx_line else "") \
            + "\n\n" + fw.scene_lines(rows) \
            + (f"\n\nIMPORTANT: start every item's title with its scene label, exactly S{first:02d}, S{first + 1:02d} ... "
               f"(for example \"S{first:02d} server hall\"). The label is the item's TITLE only: never write it, or any "
               "other text or number, inside the picture. Untitled or renamed items cannot be used.")
        before = {x["key"] for x in fw.tiles(page)}
        log(f"Flow message: {len(rows)} scene(s) in one Agent message")
        fw.send(page, msg)
        first_wait, stall = float(data.get("first_wait_min") or 5), float(data.get("stall_min") or 3)
        said = {}
        got = _wait_stall(page, before, len(rows), wait_min, msg, first_wait, stall, video=bool(veo), said=said)
        if said.get("refusal"):
            res["refusal"] = said["refusal"]
        if not got:
            res["error"] = (f"Flow refused: {said['refusal'][:240]}" if said.get("refusal")
                            else f"no picture in the first {first_wait:g} min")
            if not said.get("refusal"):
                log(f"Flow: nothing in the first {first_wait:g} min; not waiting the rest of the {wait_min:g} min")
            _evidence(page, out, msg)
        log(f"Flow: {len(got)} of {len(rows)} item(s) made")
        res["labels"] = [t.get("label", "") for t in got]
        matched = fw.match(todo, got)
        if len(matched) < min(len(got), len(todo)):
            used = {m["key"] for m in matched.values()}
            matched.update(_rematch([r for r in todo if r["asset"] not in matched], [t for t in got if t["key"] not in used], cfg))
            log(f"Flow: {len(matched)} item(s) matched to their scenes")
        for r in todo:
            tile = matched.get(r["asset"])
            if not tile:
                continue
            img = fw.download(tile["key"], ctx, page, "image")   # a Veo tile's image is its poster frame
            if r["mode"] == "video":
                src = fw.video_src(page, tile["key"])
                clip = fw.download(src, ctx, page, "video") if src else None
                if clip:
                    (out / f"{r['asset']}.mp4").write_bytes(clip); res["veo"].append(r["asset"])
                else:
                    log(f"  {r['asset']}: the Veo clip did not download; its poster frame stands in")
            if img:
                (out / f"{r['asset']}.jpg").write_bytes(img)
                res["saved"].append(r["asset"])
        if res["veo"]:
            fp.veo_add(data.get("jobs_dir"), len(res["veo"]))
        log(f"Flow: saved {len(res['saved'])} picture(s), {len(res['veo'])} Veo clip(s)")
        # 2026-12-01: a picture no title placed is kept as extra_NN.jpg; Video Studio places it by what it shows
        used = {m["key"] for m in matched.values()}
        res["extras"] = []
        for k, t in enumerate(x for x in got if x["key"] not in used and not x.get("video")):
            img = fw.download(t["key"], ctx, page, "image")
            if img:
                (out / f"extra_{k:02d}.jpg").write_bytes(img)
                res["extras"].append({"file": f"extra_{k:02d}.jpg", "label": t.get("label", "")})
        if res["extras"]:
            log(f"Flow: {len(res['extras'])} picture(s) kept for placing by content")
    except fw.Flagged as e:
        res["error"] = f"FLAGGED: {e}"; code = 3
    except fw.Blocker as e:
        res["error"] = f"blocked: {e}"; code = 2
    except Exception as e:
        res["error"] = f"{type(e).__name__}: {e}"; code = 2
    finally:
        res["ended"] = time.strftime("%Y-%m-%d %H:%M:%S")
        save()
        fw.close_browser(pw, ctx)
        lock.release()
    print("FLOW_BATCH_DONE", json.dumps({"saved": len(res["saved"]), "veo": len(res["veo"]), "error": res["error"]}), flush=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
