"""Post today's reel (from 09:45 IST) and story (from 18:00 IST) if they are due and not yet posted.

    python ig-auto/run_daily.py            # what the scheduled workflow runs
    python ig-auto/run_daily.py --render-only 2026-12-13-reel   # test render, no posting
    python ig-auto/run_daily.py --test-upload 2026-12-13-reel   # Instagram takes the video, nothing is published
    python ig-auto/run_daily.py --post 2026-12-13-reel          # post this one job now

Jobs: ig-auto/queue/<date>-reel.json and <date>-story.json. Posted jobs move to ig-auto/done/.
Ledger: state/ig-posted.json. Today's own job always goes first. A missed job from an earlier day is
posted only on a day that has no job of its own, so an old failure never blocks or doubles today's post.
"""
import datetime as dt, glob, hashlib, json, os, shutil, subprocess, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ig, render  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
Q, DONE = os.path.join(ROOT, "ig-auto", "queue"), os.path.join(ROOT, "ig-auto", "done")
LEDGER = os.path.join(ROOT, "state", "ig-posted.json")
DUE = {"reel": dt.time(9, 45), "story": dt.time(18, 0)}  # audience peak 10-11 AM, second peak 6 PM (Metricool)


def now_ist():
    return dt.datetime.utcnow() + dt.timedelta(hours=5, minutes=30)


OWNER = "@rkdigitalmarketing06"  # the mention makes GitHub email the owner


def notify(title, body):
    if os.environ.get("GITHUB_ACTIONS"):
        r = subprocess.run(["gh", "issue", "create", "--title", title, "--body", body], capture_output=True, text=True)
        if r.returncode == 0:
            subprocess.run(["gh", "issue", "close", r.stdout.strip().split("/")[-1]], capture_output=True)


def open_alert(name):
    r = subprocess.run(["gh", "issue", "list", "--state", "open", "--search", f'"IG not posted: {name}" in:title',
                        "--json", "number", "-q", ".[0].number"], capture_output=True, text=True)
    return r.stdout.strip()


def alert(name, kind, err):
    """Email the owner once per failed job (open issue + @mention). Later failures add nothing."""
    if not os.environ.get("GITHUB_ACTIONS") or open_alert(name):
        return
    why = ("Instagram blocked the posting app" if "blocked" in str(err).lower() else
           "no pictures could be made" if "pictures" in str(err) else "something went wrong")
    body = (f"{OWNER} ⚠️ Today's Instagram {kind} did not post yet.\n\n**Why:** {why}.\n\n"
            "**What happens now:** the robot tries again later today by itself.\n"
            "**If it is still not on Instagram in 2 hours:** open Claude and say **\"post today's reel\"**.\n\n"
            f"<details><summary>technical detail</summary>\n\n{str(err)[:600]}\n</details>")
    subprocess.run(["gh", "issue", "create", "--title", f"⚠️ IG not posted: {name}", "--body", body], capture_output=True)


def clear_alert(name, link):
    n = open_alert(name) if os.environ.get("GITHUB_ACTIONS") else ""
    if n:
        subprocess.run(["gh", "issue", "close", n, "--comment", f"✅ Posted after a retry: {link}"], capture_output=True)


def make_video(job_path, out):
    """Render, or reuse the video of an earlier try if neither the job nor the renderer has changed."""
    ready = json.load(open(job_path, encoding="utf-8-sig")).get("video")
    if ready:  # a finished reel, e.g. "ig-auto/ready/2027-01-02-reel.mp4": post it as it is
        os.makedirs(out, exist_ok=True)
        return shutil.copy(os.path.join(ROOT, ready), os.path.join(out, "video.mp4"))
    h = hashlib.sha1()
    for p in (job_path, render.__file__):
        h.update(open(p, "rb").read())
    video, stamp = os.path.join(out, "video.mp4"), os.path.join(out, "made-from.txt")
    if os.path.exists(video) and os.path.exists(stamp) and open(stamp).read() == h.hexdigest():
        return video
    video = render.render(job_path, out)
    open(stamp, "w").write(h.hexdigest())
    return video


def main():
    if "--render-only" in sys.argv:
        name = sys.argv[-1]
        make_video(os.path.join(Q, name + ".json"), os.path.join(ROOT, "out", name))
        return
    if "--test-upload" in sys.argv:
        name = sys.argv[-1]
        job = json.load(open(os.path.join(Q, name + ".json"), encoding="utf-8-sig"))
        video = make_video(os.path.join(Q, name + ".json"), os.path.join(ROOT, "out", name))
        print("test upload:", ig.post(video, job["kind"] if "kind" in job else name.split("-")[-1],
                                      job.get("caption", ""), publish=False, thumb=job.get("thumb_ms", 1200)))
        return
    only = sys.argv[-1] if "--post" in sys.argv else ""
    ledger = json.load(open(LEDGER, encoding="utf-8")) if os.path.exists(LEDGER) else {}
    now = now_ist()
    today = now.date().isoformat()
    for kind in ("reel", "story"):
        jobs = sorted(glob.glob(os.path.join(Q, f"*-{kind}.json")))
        jobs = [j for j in jobs if os.path.basename(j)[:-5] not in ledger]
        mine = f"{today}-{kind}"
        if only:
            due = [j for j in jobs if os.path.basename(j)[:-5] == only]
        elif any(os.path.basename(j)[:-5] == mine for j in jobs):
            due = [j for j in jobs if os.path.basename(j)[:-5] == mine and now.time() >= DUE[kind]]
        elif mine in ledger or any(k.endswith(kind) and str(v.get("posted_ist", "")).startswith(today)
                                   for k, v in ledger.items()):
            due = []
        else:
            due = [j for j in jobs if os.path.basename(j)[:10] < today and now.time() >= DUE[kind]]
        if not due:
            print(f"{kind}: nothing due")
            continue
        job_path = due[0]
        name = os.path.basename(job_path)[:-5]
        job = json.load(open(job_path, encoding="utf-8-sig"))
        out = os.path.join(ROOT, "out", name)
        try:
            video = make_video(job_path, out)
            mid, link = ig.post(video, kind, job.get("caption", ""), thumb=job.get("thumb_ms", 1200))
        except (SystemExit, Exception) as e:
            print(f"{name}: FAILED {e}")
            alert(name, kind, e)
            continue
        clear_alert(name, link or mid)
        ledger[name] = {"media_id": mid, "link": link, "posted_ist": now.strftime("%Y-%m-%d %H:%M")}
        json.dump(ledger, open(LEDGER, "w", encoding="utf-8"), indent=1)
        os.makedirs(DONE, exist_ok=True)
        shutil.move(job_path, os.path.join(DONE, os.path.basename(job_path)))
        print(f"{name}: published {link}")
        if kind == "reel":
            notify(f"✅ Reel posted: {job.get('hook', [''])[0]} {job.get('hook', ['', ''])[1]}", link or mid)


if __name__ == "__main__":
    main()
