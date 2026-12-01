"""Voice Queue - local app for E:\\chatterbox.

Opens in the browser (this PC only, no internet needed).
Add scripts to the queue; they are generated one after another with generate.py.
The queue is saved in E:\\chatterbox\\queue\\ and resumes after a restart.
"""
import os
import re
import sys
import json
import time
import uuid
import shutil
import threading
import subprocess
import webbrowser
import urllib.parse
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

ROOT = os.path.dirname(os.path.abspath(__file__))
QDIR = os.path.join(ROOT, "queue")
OUT = os.path.join(ROOT, "output")
VOICE_DIR = os.path.join(ROOT, "voice")
JOBS_FILE = os.path.join(QDIR, "jobs.json")
LOG_FILE = os.path.join(QDIR, "app_log.txt")
PORT = 8765
AUDIO_EXTS = (".wav", ".mp3", ".m4a", ".ogg", ".flac", ".aac", ".opus", ".webm")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

os.makedirs(QDIR, exist_ok=True)
os.makedirs(OUT, exist_ok=True)
os.makedirs(VOICE_DIR, exist_ok=True)

# pythonw has no console: send prints to a log file
if sys.stdout is None or sys.stderr is None:
    _lf = open(LOG_FILE, "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stderr = _lf


def log(msg):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), msg, flush=True)


# ------------------------- job store -------------------------
LOCK = threading.RLock()
STATE = {"jobs": [], "paused": False, "history": []}
DONE_DIR = os.path.join(QDIR, "done")
os.makedirs(DONE_DIR, exist_ok=True)
HISTORY_MAX = 200
CURRENT = {"proc": None, "id": None}


def save():
    with LOCK:
        tmp = JOBS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(STATE, f, ensure_ascii=False, indent=1)
        os.replace(tmp, JOBS_FILE)


def load():
    if os.path.isfile(JOBS_FILE):
        try:
            with open(JOBS_FILE, encoding="utf-8") as f:
                data = json.load(f)
            STATE["jobs"] = data.get("jobs", [])
            STATE["paused"] = data.get("paused", False)
            STATE["history"] = data.get("history", [])
        except Exception as e:
            log(f"jobs.json read error: {e}")
    for j in [j for j in STATE["jobs"] if j["status"] == "done"]:
        STATE["jobs"].remove(j)
        STATE["history"].insert(0, j)
    for j in STATE["jobs"]:
        if j["status"] == "running":   # app band hui thi beech mein -> resume
            j["status"] = "waiting"
            j["note"] = "Will resume (finished chunks are kept)"


def find(job_id):
    for j in STATE["jobs"]:
        if j["id"] == job_id:
            return j
    return None


def find_hist(job_id):
    for j in STATE["history"]:
        if j["id"] == job_id:
            return j
    return None


def script_path(job_id):
    p = os.path.join(QDIR, job_id + ".txt")
    return p if os.path.isfile(p) else os.path.join(DONE_DIR, job_id + ".txt")


def new_job(title, text, voice, speed):
    jid = time.strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:4]
    with open(os.path.join(QDIR, jid + ".txt"), "w", encoding="utf-8") as f:
        f.write(text)
    if voice and voice not in list_voices():
        voice = ""
    job = {"id": jid, "title": title, "status": "waiting",
           "voice": voice, "speed": float(speed or 1.0),
           "words": len(text.split()), "added": time.strftime("%Y-%m-%d %H:%M"),
           "out_stem": f"{safe_name(title)}_{jid[:13]}"}
    STATE["jobs"].append(job)
    return job


def fmt_t(sec):
    sec = int(sec)
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60}:{sec % 60:02d}"


def safe_name(title):
    t = re.sub(r"[^\w\- ]+", "", title, flags=re.UNICODE).strip().replace(" ", "_")
    return (t or "script")[:60]


def list_voices():
    files = []
    for f in os.listdir(VOICE_DIR):
        p = os.path.join(VOICE_DIR, f)
        if os.path.isfile(p) and f.lower().endswith(AUDIO_EXTS):
            files.append((os.path.getmtime(p), f))
    return [f for _, f in sorted(files, reverse=True)]


# ------------------------- runner -------------------------
PROG_RE = re.compile(r"\[(\d+)/(\d+)\].*?left ~([\d:]+)(?:.*?redone: (\d+))?")


def python_exe():
    p = os.path.join(ROOT, "venv", "Scripts", "python.exe")
    return p if os.path.isfile(p) else sys.executable


def kill_tree(proc):
    try:
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                       capture_output=True, creationflags=NO_WINDOW)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def load_spots(timeline_file):
    """Flagged chunks from a <stem>_timeline.json (times already match the final file)."""
    try:
        with open(os.path.join(OUT, timeline_file), encoding="utf-8") as f:
            tl = json.load(f)
    except Exception:
        return None, []
    spots = [{"i": c["i"], "start": c["start"], "end": c["end"], "text": c["text"],
              "problem": c.get("problem") or "check"} for c in tl["chunks"] if not c.get("ok", True)]
    return tl, spots


def run_job(job):
    is_fix = job.get("type") == "fix"
    text_file = script_path(job["parent"] if is_fix else job["id"])
    cmd = [python_exe(), "-u", os.path.join(ROOT, "generate.py"), text_file,
           "--out-stem", job["out_stem"], "--speed", str(job.get("speed", 1.0))]
    if job.get("voice"):
        cmd += ["--voice", os.path.join(VOICE_DIR, job["voice"])]
    if is_fix:
        cmd += ["--fix-chunks", ",".join(map(str, job["fix_chunks"])), "--parts-dir", job["parts_dir"]]
    env = dict(os.environ)
    for k, v in {"HF_HOME": os.path.join(ROOT, "cache", "hf"),
                 "TORCH_HOME": os.path.join(ROOT, "cache", "torch"),
                 "NUMBA_CACHE_DIR": os.path.join(ROOT, "cache", "numba"),
                 "TEMP": os.path.join(ROOT, "tmp"), "TMP": os.path.join(ROOT, "tmp"),
                 "PYTHONIOENCODING": "utf-8", "HF_HUB_DISABLE_TELEMETRY": "1"}.items():
        env[k] = v
    log(f"start {job['id']} {job['title']}")
    tail = []
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=ROOT,
                            env=env, creationflags=NO_WINDOW, text=True,
                            encoding="utf-8", errors="replace", bufsize=1)
    with LOCK:
        CURRENT["proc"], CURRENT["id"] = proc, job["id"]
    # universal newlines: the "\r" progress updates arrive as separate lines
    for line in proc.stdout:
        line = line.strip()
        if not line:
            continue
        tail = (tail + [line])[-40:]
        with LOCK:
            m = PROG_RE.search(line)
            if m:
                job["done"], job["total"] = int(m.group(1)), int(m.group(2))
                job["eta"] = m.group(3)
                if m.group(4):
                    job["retries"] = int(m.group(4))
                job["phase"] = "Generating"
            elif line.startswith("Text:"):
                job["phase"] = line
            elif line.startswith("Loading") or line.startswith("Ready"):
                job["phase"] = line
            elif line.startswith("MP3:"):
                job["mp3"] = os.path.basename(line[4:].strip())
            elif line.startswith("WAV:"):
                job["wav"] = os.path.basename(line[4:].split("  (")[0].strip())
                m2 = re.search(r"\(([\d:]+)\)", line)
                if m2:
                    job["length"] = m2.group(1)
            elif "spots to check" in line:
                job["check"] = os.path.basename(line.split("->")[-1].strip())
                job["check_count"] = line.split()[0]
            elif line.startswith("Total time"):
                job["summary"] = line
            elif line.startswith("Timeline:"):
                job["timeline"] = os.path.basename(line[9:].strip())
    code = proc.wait()
    with LOCK:
        CURRENT["proc"], CURRENT["id"] = None, None
        if job.get("status") == "removed":
            return
        if job.get("status") == "stopping":
            job["status"] = "waiting"
            job["note"] = "Stopped - will resume from where it left off"
        elif code == 0 and (job.get("mp3") or job.get("wav")) and is_fix:
            parent = find_hist(job["parent"])
            if job in STATE["jobs"]:
                STATE["jobs"].remove(job)
            if parent:
                for k in ("mp3", "wav", "length", "timeline", "summary"):
                    if job.get(k):
                        parent[k] = job[k]
                parent["check"] = job.get("check")
                parent["check_count"] = job.get("check_count")
                _, parent["spots"] = load_spots(parent.get("timeline", ""))
                parent["rev"] = parent.get("rev", 0) + 1
                parent["fixed"] = sorted(set(parent.get("fixed", [])) | set(job["fix_chunks"]))
                parent["finished"] = time.strftime("%Y-%m-%d %H:%M") + " (fixed)"
        elif code == 0 and (job.get("mp3") or job.get("wav")):
            job["status"] = "done"
            if job.get("timeline"):
                _, job["spots"] = load_spots(job["timeline"])
            job["finished"] = time.strftime("%Y-%m-%d %H:%M")
            job["eta"] = "0:00"
            # mukammal -> queue se nikal kar "Tayyar audio" list mein
            if job in STATE["jobs"]:
                STATE["jobs"].remove(job)
            STATE["history"].insert(0, job)
            del STATE["history"][HISTORY_MAX:]
            src = os.path.join(QDIR, job["id"] + ".txt")
            if os.path.isfile(src):
                shutil.move(src, os.path.join(DONE_DIR, job["id"] + ".txt"))
        else:
            job["status"] = "error"
            job["error"] = "\n".join(tail[-15:])
        save()
    log(f"end {job['id']} code={code}")


def runner():
    while True:
        job = None
        with LOCK:
            if not STATE["paused"]:
                for j in STATE["jobs"]:
                    if j["status"] == "waiting":
                        job = j
                        job["status"] = "running"
                        job["started"] = time.strftime("%H:%M")
                        for k in ("error", "note"):
                            job.pop(k, None)
                        save()
                        break
        if job:
            try:
                run_job(job)
            except Exception as e:
                with LOCK:
                    job["status"] = "error"
                    job["error"] = repr(e)
                    save()
        else:
            time.sleep(1.5)


# ------------------------- HTTP -------------------------
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n).decode("utf-8") or "{}")

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path in ("/", "/index.html"):
            with open(os.path.join(ROOT, "app.html"), "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        elif u.path == "/api/state":
            with LOCK:
                jobs = [{k: v for k, v in j.items()} for j in STATE["jobs"] if j["status"] != "removed"]
                self._json({"jobs": jobs, "paused": STATE["paused"], "voices": list_voices(),
                            "history": STATE["history"]})
        elif u.path.startswith("/file/"):
            name = os.path.basename(urllib.parse.unquote(u.path[6:]))
            path = os.path.join(OUT, name)
            if not os.path.isfile(path):
                return self._json({"error": "not found"}, 404)
            self._send_file(path)
        else:
            self._json({"error": "not found"}, 404)

    def _send_file(self, path):
        size = os.path.getsize(path)
        ctype = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".txt": "text/plain; charset=utf-8"}.get(
            os.path.splitext(path)[1].lower(), "application/octet-stream")
        start, end = 0, size - 1
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes="):
            a, _, b = rng[6:].partition("-")
            start = int(a) if a else 0
            end = int(b) if b else size - 1
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.end_headers()
        with open(path, "rb") as f:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                chunk = f.read(min(1 << 16, left))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (ConnectionResetError, BrokenPipeError):
                    break
                left -= len(chunk)

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        try:
            data = self._body()
        except Exception:
            return self._json({"error": "bad json"}, 400)
        with LOCK:
            if u.path == "/api/add":
                text = (data.get("text") or "").strip()
                if not text:
                    return self._json({"error": "Script is empty"}, 400)
                title = (data.get("title") or "").strip() or " ".join(text.split()[:6])
                job = new_job(title, text, data.get("voice") or "", data.get("speed"))
                save()
                return self._json({"ok": True, "id": job["id"]})

            if u.path == "/api/pause":
                STATE["paused"] = bool(data.get("paused"))
                save()
                return self._json({"ok": True})

            hist = find_hist(data.get("id", ""))
            if hist:
                if u.path == "/api/requeue":
                    p = script_path(hist["id"])
                    if not os.path.isfile(p):
                        return self._json({"error": "script file not found"}, 404)
                    text = open(p, encoding="utf-8").read()
                    new_job(hist["title"], text, data.get("voice", hist.get("voice", "")),
                            data.get("speed", hist.get("speed", 1.0)))
                    save()
                    return self._json({"ok": True})
                if u.path == "/api/fix":
                    tl, _ = load_spots(hist.get("timeline", ""))
                    if not tl:
                        return self._json({"error": "This audio was made before 'Fix' existed. Use 'Generate again' once."}, 400)
                    chunks = [int(c) for c in (data.get("chunks") or [])]
                    at = (data.get("at") or "").strip()
                    if at:
                        try:
                            parts = [float(x) for x in at.split(":")]
                            t = 0.0
                            for x in parts:
                                t = t * 60 + x
                        except ValueError:
                            return self._json({"error": "Time should look like 2:47"}, 400)
                        best = min(tl["chunks"], key=lambda c: 0 if c["start"] <= t <= c["end"]
                                   else min(abs(t - c["start"]), abs(t - c["end"])))
                        chunks = [best["i"]]
                        # a repeat can sit right at a chunk boundary -> also redo the neighbour
                        if t - best["start"] < 1.0 and best["i"] > 1:
                            chunks.append(best["i"] - 1)
                        elif best["end"] - t < 1.0 and best["i"] < len(tl["chunks"]):
                            chunks.append(best["i"] + 1)
                    if not chunks:
                        return self._json({"error": "No chunk selected"}, 400)
                    for j in STATE["jobs"]:   # already queued?
                        if j.get("type") == "fix" and j.get("parent") == hist["id"] and j["status"] == "waiting":
                            j["fix_chunks"] = sorted(set(j["fix_chunks"]) | set(chunks))
                            j["title"] = f"Fix {len(j['fix_chunks'])} spot(s) - {hist['title']}"
                            save()
                            return self._json({"ok": True, "chunks": j["fix_chunks"]})
                    by_i = {c["i"]: c for c in tl["chunks"]}
                    when = ", ".join(fmt_t(by_i[c]["start"]) for c in sorted(chunks) if c in by_i)
                    fid = time.strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:4]
                    fix = {"id": fid, "type": "fix", "parent": hist["id"], "status": "waiting",
                           "title": f"Fix {when or 'spot'} - {hist['title']}", "voice": hist.get("voice", ""),
                           "speed": hist.get("speed", 1.0), "out_stem": hist["out_stem"],
                           "fix_chunks": sorted(set(chunks)), "parts_dir": tl["parts_dir"],
                           "words": sum(len(by_i[c]["text"].split()) for c in chunks if c in by_i),
                           "added": time.strftime("%Y-%m-%d %H:%M")}
                    # fixes go first (right after the one that is running)
                    pos = next((k for k, j in enumerate(STATE["jobs"]) if j["status"] == "waiting"), len(STATE["jobs"]))
                    STATE["jobs"].insert(pos, fix)
                    save()
                    return self._json({"ok": True, "chunks": fix["fix_chunks"]})
                if u.path == "/api/forget":
                    STATE["history"].remove(hist)   # sirf list se; audio file output\ mein rehti hai
                    save()
                    return self._json({"ok": True})
                if u.path not in ("/api/open", "/api/script"):
                    return self._json({"error": "not available for finished audio"}, 400)
            job = find(data.get("id", "")) or hist
            if not job:
                return self._json({"error": "job not found"}, 404)

            if u.path == "/api/remove":
                if job["status"] == "running" and CURRENT["proc"]:
                    job["status"] = "removed"
                    kill_tree(CURRENT["proc"])
                STATE["jobs"].remove(job)
                save()
                return self._json({"ok": True})

            if u.path == "/api/stop":
                if job["status"] == "running" and CURRENT["proc"]:
                    job["status"] = "stopping"
                    STATE["paused"] = True
                    kill_tree(CURRENT["proc"])
                    save()
                return self._json({"ok": True})

            if u.path == "/api/retry":
                if job["status"] in ("error", "done"):
                    for k in ("error", "mp3", "wav", "check", "check_count", "summary", "length",
                              "done", "total", "eta", "retries"):
                        job.pop(k, None)
                    job["status"] = "waiting"
                    save()
                return self._json({"ok": True})

            if u.path == "/api/move":
                jobs = STATE["jobs"]
                i = jobs.index(job)
                k = i + (-1 if data.get("dir") == "up" else 1)
                if 0 <= k < len(jobs) and jobs[k]["status"] == "waiting" and job["status"] == "waiting":
                    jobs[i], jobs[k] = jobs[k], jobs[i]
                    save()
                return self._json({"ok": True})

            if u.path == "/api/open":
                target = job.get(data.get("what") or "mp3") or ""
                path = os.path.join(OUT, target) if target else OUT
                try:
                    if os.path.isfile(path):
                        subprocess.Popen(["explorer", "/select,", path], creationflags=NO_WINDOW)
                    else:
                        os.startfile(OUT)
                except Exception as e:
                    return self._json({"error": repr(e)}, 500)
                return self._json({"ok": True})

            if u.path == "/api/script":
                p = script_path(job["id"])
                txt = open(p, encoding="utf-8").read() if os.path.isfile(p) else ""
                return self._json({"text": txt, "title": job["title"]})

        return self._json({"error": "unknown"}, 404)


def main():
    url = f"http://127.0.0.1:{PORT}/"
    try:
        server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        # already running -> just open the page
        webbrowser.open(url)
        return
    load()
    save()
    threading.Thread(target=runner, daemon=True).start()
    log(f"Voice Queue running at {url}")
    if "--no-browser" not in sys.argv:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    finally:
        if CURRENT["proc"]:
            kill_tree(CURRENT["proc"])


if __name__ == "__main__":
    main()
