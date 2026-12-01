"""Chatterbox Turbo long-form generator with Whisper auto-check (Voice Queue).

Usage:
  generate.py script.txt                 -> whole script in your voice (newest file in voice\\)
  generate.py script.txt --voice X       -> use a specific voice file
  generate.py --test                     -> short test
  generate.py script.txt --fix-chunks 19 --parts-dir <cache folder>   -> redo single chunks

Every chunk is checked by Whisper against the script; chunks with skipped or
repeated words are regenerated (up to MAX_ATTEMPTS). Chunks are saved in
cache\\parts\\ so an interrupted run continues where it stopped.
"""
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
for _k, _v in {
    "HF_HOME": os.path.join(ROOT, "cache", "hf"),
    "TORCH_HOME": os.path.join(ROOT, "cache", "torch"),
    "NUMBA_CACHE_DIR": os.path.join(ROOT, "cache", "numba"),
    "TEMP": os.path.join(ROOT, "tmp"),
    "TMP": os.path.join(ROOT, "tmp"),
    "HF_HUB_DISABLE_TELEMETRY": "1",
    "TOKENIZERS_PARALLELISM": "false",
}.items():
    os.environ.setdefault(_k, _v)

import re
import json
import time
import difflib
import hashlib
import argparse
import datetime
import subprocess

# ---------------- Settings ----------------
MAX_CHUNK_CHARS = 250        # ek tukre mein kitna text
MAX_SENTENCE_CHARS = 200     # is se lamba jumla comma/lafz par toot jata hai
GAP_MID_SENTENCE = 0.08      # toote hue jumle ke beech waqfa (seconds)
GAP_SENTENCE = 0.20          # tukron ke beech khamoshi
GAP_PARAGRAPH = 0.50         # paragraphs / lines ke beech khamoshi
REF_MAX_SECONDS = 20         # voice sample ka kitna hissa use ho
SPEED = 1.0                  # bolne ki speed: 1.0 = normal, 1.1 = 10% tez, 1.2 = 20% tez (pitch same rehti hai)
TEMPERATURE = 0.8            # kam = zyada stable, zyada = zyada expressive

VERIFY = True                # Whisper auto-check on/off
WHISPER_MODEL = "small.en"   # small.en = accurate (hears repeats better), base.en = lighter
TOO_LONG_FACTOR = 1.35       # chunk much longer than its text should take -> probably a repeat -> redo
MAX_ATTEMPTS = 3             # ek tukra kitni dafa dobara ban sakta hai
MAX_WORKERS = 1              # 8 GB GPU par 1 hi theek hai (2 se memory bhar kar sab ruk jata hai)
MIN_MATCH = 0.92             # script ke kitne fisad alfaaz sunai dene chahiyein
MAX_MISSING_RUN = 2          # more than this many words missing in a row -> redo
CHECK_VERSION = 2            # bumped when the auto-check rules change
MAX_EXTRA_RUN = 2            # more than this many extra (repeated) words in a row -> redo

# makes Whisper write down repeats/stutters instead of cleaning them up
VERBATIM_PROMPT = "Umm, so, so I I went to the the store, and and, like, she said, she said no."

FFMPEG_CANDIDATES = [
    os.path.join(ROOT, "ffmpeg.exe"),                                # downloaded by install.bat
    r"E:\auto-video-aligner\node_modules\ffmpeg-static\ffmpeg.exe",   # optional extra location
]
AUDIO_EXTS = (".wav", ".mp3", ".m4a", ".ogg", ".flac", ".aac", ".opus", ".webm")
# ----------------------------------------------------------------

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def atempo_chain(speed):
    """ffmpeg atempo filter (each step must be 0.5-2.0)."""
    steps = []
    while speed > 2.0:
        steps.append(2.0)
        speed /= 2.0
    while speed < 0.5:
        steps.append(0.5)
        speed /= 0.5
    steps.append(speed)
    return ",".join(f"atempo={x:.4f}" for x in steps)


def find_ffmpeg():
    for p in FFMPEG_CANDIDATES:
        if os.path.isfile(p):
            return p
    return None


# ------------------------- text splitting -------------------------
def split_long(sentence, limit):
    """Split a too-long sentence on commas/semicolons, then on words."""
    if len(sentence) <= limit:
        return [sentence]
    parts, cur = [], ""
    for piece in re.split(r"(?<=[,;:\u2014])\s+", sentence):
        if len(piece) > limit:
            for w in piece.split():
                if cur and len(cur) + 1 + len(w) > limit:
                    parts.append(cur)
                    cur = w
                else:
                    cur = f"{cur} {w}".strip()
            continue
        if cur and len(cur) + 1 + len(piece) > limit:
            parts.append(cur)
            cur = piece
        else:
            cur = f"{cur} {piece}".strip()
    if cur:
        parts.append(cur)
    return parts


SENT_SPLIT = re.compile(r"(?<=[.!?\u2026][\"')\]\u201d\u2019])\s+|(?<=[.!?\u2026])\s+")


def make_chunks(text, limit=MAX_CHUNK_CHARS):
    """Return list of (chunk_text, gap_seconds_after)."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    paragraphs = [re.sub(r"\s+", " ", p).strip() for p in text.split("\n")]
    paragraphs = [p for p in paragraphs if p]
    out = []
    for para in paragraphs:
        sentences = [s.strip() for s in SENT_SPLIT.split(para) if s.strip()]
        chunks, cur = [], ""
        for sent in sentences:
            parts = split_long(sent, MAX_SENTENCE_CHARS)
            if len(parts) > 1:
                if cur:
                    chunks.append((cur, GAP_SENTENCE))
                    cur = ""
                for j, part in enumerate(parts):
                    chunks.append((part, GAP_SENTENCE if j == len(parts) - 1 else GAP_MID_SENTENCE))
                continue
            if cur and len(cur) + 1 + len(sent) > limit:
                chunks.append((cur, GAP_SENTENCE))
                cur = sent
            else:
                cur = f"{cur} {sent}".strip()
        if cur:
            chunks.append((cur, GAP_SENTENCE))
        if chunks:
            chunks[-1] = (chunks[-1][0], GAP_PARAGRAPH)
        out.extend(chunks)
    return out


def halves(text):
    """Split a chunk into ~two halves at a sentence/comma/word boundary."""
    units = [u for u in SENT_SPLIT.split(text) if u.strip()]
    if len(units) < 2:
        units = [u for u in re.split(r"(?<=[,;:])\s+", text) if u.strip()]
    if len(units) < 2:
        units = text.split()
        if len(units) < 6:
            return [text]
    total = sum(len(u) for u in units)
    best_k, best_diff, acc = 1, None, 0
    for k in range(1, len(units)):
        acc += len(units[k - 1])
        diff = abs(total / 2 - acc)
        if best_diff is None or diff < best_diff:
            best_k, best_diff = k, diff
    return [" ".join(units[:best_k]), " ".join(units[best_k:])]


# ------------------------- verification -------------------------
_ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
_DROP = {"and", "a", "the", "uh", "um"}   # words Whisper adds/drops freely


def num_words(n):
    """123456 -> 'one hundred twenty three thousand four hundred fifty six' (no 'and')."""
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + ("" if n % 10 == 0 else " " + _ONES[n % 10])
    if n < 1000:
        return _ONES[n // 100] + " hundred" + ("" if n % 100 == 0 else " " + num_words(n % 100))
    for size, name in ((10**9, "billion"), (10**6, "million"), (1000, "thousand")):
        if n >= size:
            rest = n % size
            return num_words(n // size) + " " + name + ("" if rest == 0 else " " + num_words(rest))
    return str(n)


def norm_words(text):
    """Normalize so script text and Whisper text compare fairly ($340 == three hundred and forty dollars)."""
    text = text.lower().replace("\u2019", "'").replace("&", " and ")
    text = re.sub(r"[\[\(][^\]\)]*[\]\)]", " ", text)                 # [laugh] tags etc.
    text = re.sub(r"(\d),(\d)", r"\1\2", text)
    text = re.sub(r"\$\s*(\d+)(?:\.(\d+))?", lambda m: f" {m.group(1)} dollars "
                  + (f"{m.group(2)} cents " if m.group(2) and m.group(2) != "00" else ""), text)
    text = text.replace("%", " percent ")
    text = re.sub(r"(\d+)(st|nd|rd|th)\b", r"\1", text)
    text = re.sub(r"\d+", lambda m: " " + (num_words(int(m.group())) if len(m.group()) < 13 else m.group()) + " ", text)
    text = text.replace("-", " ")
    out = []
    for w in re.findall(r"[a-z0-9']+", text):
        w = w.strip("'")
        if w and w not in _DROP:
            out.append(w)
    return out


def score_transcript(ref_text, hyp_text):
    """Return (kept_ratio, longest_missing_run, extra_ratio, missing_words, n_missing,
               longest_extra_run, n_extra, extra_words).

    Missing = words in the script that were not spoken (skips).
    Extra   = words spoken that are not in the script (repeats / hallucination).
    A word heard differently (name spelling) is a substitution and counts as neither.
    """
    ref, hyp = norm_words(ref_text), norm_words(hyp_text)
    if not ref:
        return 1.0, 0, 0.0, [], 0, 0, 0, []
    sm = difflib.SequenceMatcher(a=ref, b=hyp, autojunk=False)
    n_missing, run, missing = 0, 0, []
    n_extra, xrun, extra_words = 0, 0, []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        gone = added = 0
        if tag == "delete":
            gone = i2 - i1
        elif tag == "insert":
            added = j2 - j1
        elif tag == "replace":
            gone = max(0, (i2 - i1) - (j2 - j1))
            added = max(0, (j2 - j1) - (i2 - i1))
        if gone:
            n_missing += gone
            run = max(run, gone)
            missing.extend(ref[i1:i2])
        if added:
            n_extra += added
            xrun = max(xrun, added)
            extra_words.extend(hyp[j1:j2])
    extra = n_extra / len(ref)
    return 1 - n_missing / len(ref), run, extra, missing, n_missing, xrun, n_extra, extra_words


def problem_text(info):
    probs = []
    if info.get("missing") and info.get("ok") is False:
        probs.append("missing: " + " ".join(info["missing"]))
    if info.get("extra") and info.get("ok") is False:
        probs.append("repeated/extra: " + " ".join(info["extra"]))
    if info.get("long"):
        probs.append("too long - possible repeat")
    return " | ".join(probs)


def is_good(score):
    kept, run, extra, _, n_missing, xrun, n_extra, _ = score
    no_skips = run <= MAX_MISSING_RUN and (n_missing <= 1 or kept >= MIN_MATCH)
    no_repeats = xrun <= MAX_EXTRA_RUN and (n_extra <= 2 or extra <= 0.10)
    return no_skips and no_repeats


# ------------------------- helpers -------------------------
def fmt_time(sec):
    sec = int(round(sec))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def pick_voice(arg_voice):
    if arg_voice:
        return arg_voice
    vdir = os.path.join(ROOT, "voice")
    if os.path.isdir(vdir):
        files = sorted(
            (f for f in os.listdir(vdir) if f.lower().endswith(AUDIO_EXTS)),
            key=lambda f: os.path.getmtime(os.path.join(vdir, f)),
            reverse=True,
        )
        if files:
            return os.path.join(vdir, files[0])
    return None


def prepare_reference(voice):
    """Convert/trim the user's sample to mono 24 kHz WAV."""
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        return voice
    out = os.path.join(ROOT, "cache", "voice_ref.wav")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-i", voice, "-t", str(REF_MAX_SECONDS),
                    "-ac", "1", "-ar", "24000", out], check=True, creationflags=NO_WINDOW)
    return out


def file_sig(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        h.update(f.read())
    return h.hexdigest()[:12]


# ------------------------- parallel workers -------------------------
def _quiet_imports():
    try:
        import truststore
        truststore.inject_into_ssl()
    except Exception:
        pass
    import warnings
    warnings.filterwarnings("ignore")
    import logging
    logging.getLogger("chatterbox").setLevel(logging.ERROR)
    logging.getLogger("transformers").setLevel(logging.ERROR)


WARMUP_TEXT = ("I want to be clear about something before I get into the rest of this: she was not just "
               "a roommate. She was someone I considered one of my closest friends, and we had known each "
               "other for four long years before any of this ever happened.")


def worker_main(wid, ref, device, temperature, task_q, result_q, mem_cap=0):
    """One Chatterbox copy on the GPU. Takes tasks, returns audio."""
    import traceback
    if sys.stdout is None or sys.stderr is None:
        sys.stdout = sys.stderr = open(os.devnull, "w")
    try:
        _quiet_imports()
        import numpy as np
        import torch
        if device == "cuda" and mem_cap:
            # hard limit: better to fail than to spill into slow shared (system) memory
            total = torch.cuda.get_device_properties(0).total_memory
            torch.cuda.set_per_process_memory_fraction(min(0.95, mem_cap / total))
        from chatterbox.tts_turbo import ChatterboxTurboTTS
        model = ChatterboxTurboTTS.from_pretrained(device=device)
        if ref:
            model.prepare_conditionals(ref)
        sr = model.sr
        # warm-up so the memory number below is realistic
        model.generate(WARMUP_TEXT, temperature=temperature)   # longest-chunk size -> real peak memory
        mem = torch.cuda.max_memory_reserved() if device == "cuda" else 0
        result_q.put(("ready", wid, mem))
    except Exception:
        result_q.put(("dead", wid, traceback.format_exc()))
        return

    def synth(t, seed):
        torch.manual_seed(seed)
        if device == "cuda":
            torch.cuda.manual_seed_all(seed)
        wav = model.generate(t, temperature=temperature)
        return wav.squeeze(0).detach().cpu().numpy().astype(np.float32)

    while True:
        task = task_q.get()
        if task is None:
            break
        idx, attempt, text, seed, split = task
        try:
            if split:
                gap = np.zeros(int(sr * GAP_MID_SENTENCE), np.float32)
                segs = []
                for k, p in enumerate(halves(text)):
                    segs += [synth(p, seed + k), gap]
                audio = np.concatenate(segs[:-1])
            else:
                audio = synth(text, seed)
            result_q.put(("done", wid, idx, attempt, audio))
        except Exception:
            result_q.put(("fail", wid, idx, attempt, traceback.format_exc()))
            if device == "cuda":
                break   # probably out of GPU memory: this worker stops, task goes back in the queue
    result_q.put(("exit", wid))


# ------------------------- main -------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("textfile", nargs="?", default=os.path.join(ROOT, "script.txt"))
    ap.add_argument("--voice", default=None)
    ap.add_argument("--test", action="store_true")
    ap.add_argument("--no-verify", action="store_true")
    ap.add_argument("--workers", type=int, default=MAX_WORKERS)
    ap.add_argument("--fresh", action="store_true", help="purane tukre ignore kar ke sab naya banao")
    ap.add_argument("--speed", type=float, default=None, help="bolne ki speed, maslan 1.15")
    ap.add_argument("--out-stem", default=None, help="output file ka naam (bina extension)")
    ap.add_argument("--fix-chunks", default=None, help="comma list of chunk numbers to regenerate, e.g. 19,20")
    ap.add_argument("--parts-dir", default=None, help="chunk cache folder of an earlier run (for --fix-chunks)")
    args = ap.parse_args()
    verify = VERIFY and not args.no_verify

    if args.test:
        text = ("Chatterbox Turbo is installed and working. "
                "This short test checks that every single word is spoken clearly.")
        out_stem = "test"
    else:
        if not os.path.isfile(args.textfile):
            sys.exit(f"ERROR: text file not found: {args.textfile}")
        with open(args.textfile, "r", encoding="utf-8-sig") as f:
            text = f.read()
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M")
        out_stem = f"{os.path.splitext(os.path.basename(args.textfile))[0]}_{stamp}"
    if args.out_stem:
        out_stem = args.out_stem
    speed = args.speed if args.speed else SPEED
    voice = pick_voice(args.voice)

    chunks = make_chunks(text)
    if not chunks:
        sys.exit("ERROR: the script is empty.")
    total_chars = sum(len(c) for c, _ in chunks)
    voice_label = voice or "default (voice folder is empty)"
    print(f"Text: {total_chars:,} characters, {len(chunks)} chunks")
    print(f"Voice: {voice_label}")
    print(f"Auto-check: {'ON (' + WHISPER_MODEL + ')' if verify else 'OFF'}")

    _quiet_imports()
    import multiprocessing as mp
    import queue as queue_mod
    import numpy as np
    import scipy.io.wavfile
    import torch
    import librosa

    device = "cuda" if torch.cuda.is_available() else "cpu"
    if device == "cuda":
        print(f"GPU: {torch.cuda.get_device_name(0)}")
    else:
        print("WARNING: no GPU found, running on CPU (very slow). Run install.bat again.")

    if voice:
        ref = prepare_reference(voice)
        voice_sig = file_sig(ref)
    else:
        ref, voice_sig = None, "default"

    # CHECK_VERSION in the key: when the auto-check improves, old cached chunks are not reused
    job_key = voice_sig + f"|{TEMPERATURE}|{CHECK_VERSION}|" + "\x00".join(c for c, _ in chunks)
    job = hashlib.sha1(job_key.encode("utf-8")).hexdigest()[:12]
    parts_dir = args.parts_dir or os.path.join(ROOT, "cache", "parts", job)
    os.makedirs(parts_dir, exist_ok=True)
    part_path = lambda i: os.path.join(parts_dir, f"{i:05d}.npy")
    meta_path = lambda i: os.path.join(parts_dir, f"{i:05d}.json")

    if args.fix_chunks:
        fix = sorted({int(x) for x in re.findall(r"\d+", args.fix_chunks) if 1 <= int(x) <= len(chunks)})
        missing_parts = [i for i in range(1, len(chunks) + 1) if not os.path.isfile(part_path(i))]
        todo = sorted(set(fix) | set(missing_parts))
        print(f"Fix: regenerating chunk(s) {', '.join(map(str, fix))}")
    elif args.fresh:
        todo = list(range(1, len(chunks) + 1))
        print("Fresh: all chunks will be generated again.")
    else:
        todo = [i for i in range(1, len(chunks) + 1) if not os.path.isfile(part_path(i))]
    if len(todo) < len(chunks):
        print(f"Resume: {len(chunks) - len(todo)} chunks already done.")

    t0 = time.time()
    if todo:
        wmodel = None
        whisper_name = None

        def load_whisper():
            """Loaded after the voice model, so we can see how much GPU memory is left."""
            nonlocal wmodel, whisper_name
            import whisper
            whisper_name = WHISPER_MODEL
            if device == "cuda" and WHISPER_MODEL.startswith("small"):
                free = free_gpu()
                if free and free < int(2.2 * 2**30):
                    whisper_name = WHISPER_MODEL.replace("small", "base")
            print(f"Loading Whisper ({whisper_name})...")
            wmodel = whisper.load_model(whisper_name, device=device,
                                        download_root=os.path.join(ROOT, "cache", "whisper"))

        def transcribe(a):
            a16 = librosa.resample(a, orig_sr=24000, target_sr=16000).astype(np.float32)
            r = wmodel.transcribe(a16, language="en", fp16=(device == "cuda"),
                                  temperature=0.0, condition_on_previous_text=False,
                                  without_timestamps=True, initial_prompt=VERBATIM_PROMPT)
            return r.get("text", "")

        ctx = mp.get_context("spawn")
        task_q, result_q = ctx.Queue(), ctx.Queue()
        procs = {}

        def spawn(mem_cap=0):
            wid = len(procs) + 1
            p = ctx.Process(target=worker_main, daemon=True,
                            args=(wid, ref, device, TEMPERATURE, task_q, result_q, mem_cap))
            p.start()
            procs[wid] = p
            return wid

        def seed_for(i, attempt):
            return 1000 * i + attempt

        for i in todo:
            task_q.put((i, 1, chunks[i - 1][0], seed_for(i, 1), False))

        max_workers = max(1, args.workers if device == "cuda" else 1)
        print("Loading voice model...")
        spawn()
        alive, loading = set(), {1}
        state = {i: {"attempt": 1, "best": None} for i in todo}
        remaining = set(todo)
        retries, fail_requeues = 0, {}
        per_worker_peak = 0
        rates = []   # seconds per character of good chunks (this voice)

        def too_long(dur, text_i):
            rate = sorted(rates)[len(rates) // 2] if len(rates) >= 6 else 0.066
            return dur > rate * len(text_i) * TOO_LONG_FACTOR + 0.8
        done_chars, gen_start = 0, None

        def free_gpu():
            try:
                free, _ = torch.cuda.mem_get_info()
                return free
            except Exception:
                return 0

        def accept(i, audio, sc, tries, long_=False):
            nonlocal done_chars
            np.save(part_path(i), audio)
            info = {"text": chunks[i - 1][0], "tries": tries}
            if sc:
                info.update(match=round(sc[0], 3), missing=sc[3][:20], extra=sc[7][:20],
                            long=bool(long_), ok=is_good(sc) and not long_)
            with open(meta_path(i), "w", encoding="utf-8") as f:
                json.dump(info, f, ensure_ascii=False)
            remaining.discard(i)
            done_chars += len(chunks[i - 1][0])

        def show():
            el = time.time() - (gen_start or time.time())
            left = sum(len(chunks[i - 1][0]) for i in remaining)
            eta = el / done_chars * left if done_chars else 0
            print(f"\r[{len(chunks) - len(remaining)}/{len(chunks)}] workers {len(alive)} | "
                  f"elapsed {fmt_time(time.time() - t0)} | left ~{fmt_time(eta)} | "
                  f"redone: {retries}   ", end="", flush=True)

        try:
            while remaining:
                try:
                    msg = result_q.get(timeout=5)
                except queue_mod.Empty:
                    if not alive and not loading:
                        raise RuntimeError("No worker process is alive.")
                    for wid, p in list(procs.items()):
                        if not p.is_alive() and (wid in alive or wid in loading):
                            alive.discard(wid)
                            loading.discard(wid)
                    continue
                kind, wid = msg[0], msg[1]

                if kind == "ready":
                    loading.discard(wid)
                    alive.add(wid)
                    if gen_start is None:
                        if verify and wmodel is None:
                            load_whisper()
                        gen_start = time.time()
                        print(f"Ready in {time.time() - t0:.1f}s\n")
                    per_worker = max(per_worker_peak, msg[2])
                    per_worker_peak = per_worker
                    # new worker needs: its peak memory + ~0.6 GB CUDA context, and 0.5 GB left for Windows
                    cap = free_gpu() - int(1.1 * 2**30)
                    if (device == "cuda" and len(procs) < max_workers and len(remaining) > len(procs) * 2
                            and cap > per_worker * 1.15):
                        loading.add(spawn(cap))

                elif kind == "dead":
                    loading.discard(wid)
                    if not alive and not loading:
                        raise RuntimeError("Model failed to load:\n" + msg[2])

                elif kind == "exit":
                    alive.discard(wid)
                    if not alive and not loading and remaining:
                        if len(procs) < 8:
                            loading.add(spawn())   # restart one worker
                        else:
                            raise RuntimeError("Worker processes keep crashing.")

                elif kind == "fail":
                    _, _, i, attempt, tb = msg
                    fail_requeues[i] = fail_requeues.get(i, 0) + 1
                    if fail_requeues[i] > 3:
                        raise RuntimeError(f"Chunk {i} keeps failing:\n{tb}")
                    task_q.put((i, attempt, chunks[i - 1][0], seed_for(i, attempt) + 7 * fail_requeues[i],
                                attempt == MAX_ATTEMPTS and attempt > 1))

                elif kind == "done":
                    _, _, i, attempt, audio = msg
                    if i not in remaining:
                        continue
                    st = state[i]
                    if not verify:
                        accept(i, audio, None, attempt)
                    else:
                        text_i = chunks[i - 1][0]
                        sc = score_transcript(text_i, transcribe(audio))
                        dur = len(audio) / 24000
                        long_ = too_long(dur, text_i)
                        ok_now = is_good(sc) and not long_
                        bad = lambda x, lg: (not (is_good(x) and not lg), lg, x[4] + x[6], x[1] + x[5])
                        if st["best"] is None or bad(sc, long_) < bad(st["best"][1], st["best"][2]):
                            st["best"] = (audio, sc, long_)
                        if ok_now:
                            rates.append(dur / max(len(text_i), 1))
                        if ok_now or attempt >= MAX_ATTEMPTS:
                            accept(i, st["best"][0], st["best"][1], attempt, st["best"][2])
                        else:
                            retries += 1
                            nxt = attempt + 1
                            st["attempt"] = nxt
                            split = nxt == MAX_ATTEMPTS and len(halves(chunks[i - 1][0])) > 1
                            task_q.put((i, nxt, chunks[i - 1][0], seed_for(i, nxt), split))
                show()
        finally:
            for _ in procs:
                task_q.put(None)
            for p in procs.values():
                p.join(timeout=10)
                if p.is_alive():
                    p.terminate()
        print()

    # ---------------- assemble ----------------
    pieces, problems, audio_sec, retries_total = [], [], 0.0, 0
    timeline = []
    sr = 24000
    for i, (chunk, gap) in enumerate(chunks, 1):
        a = np.load(part_path(i))
        info = {}
        if os.path.isfile(meta_path(i)):
            with open(meta_path(i), encoding="utf-8") as f:
                info = json.load(f)
        retries_total += max(0, info.get("tries", 1) - 1)
        if info.get("ok") is False:
            problems.append((i, audio_sec, info))
        dur = len(a) / sr
        timeline.append({"i": i, "start": audio_sec, "end": audio_sec + dur, "text": chunk,
                         "ok": info.get("ok", True), "problem": problem_text(info)})
        pieces += [a, np.zeros(int(sr * gap), dtype=np.float32)]
        audio_sec += dur + gap

    audio = np.concatenate(pieces)
    peak = float(np.max(np.abs(audio))) or 1.0
    if peak > 0.99:
        audio = audio / peak * 0.99
    out_dir = os.path.join(ROOT, "output")
    os.makedirs(out_dir, exist_ok=True)
    wav_path = os.path.join(out_dir, out_stem + ".wav")
    ffmpeg = find_ffmpeg()
    if abs(speed - 1.0) > 1e-3 and ffmpeg:
        raw = os.path.join(ROOT, "tmp", "_raw_before_speed.wav")   # overwritten every run
        os.makedirs(os.path.dirname(raw), exist_ok=True)
        scipy.io.wavfile.write(raw, sr, (audio * 32767).astype(np.int16))
        subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-i", raw,
                        "-filter:a", atempo_chain(speed), wav_path],
                       check=True, creationflags=NO_WINDOW)
        out_len = len(audio) / sr / speed
        print(f"\nSpeed {speed}x applied.")
    else:
        if abs(speed - 1.0) > 1e-3:
            print("\nNOTE: ffmpeg not found, speed setting was not applied.")
        scipy.io.wavfile.write(wav_path, sr, (audio * 32767).astype(np.int16))
        out_len = len(audio) / sr
    print(f"WAV: {wav_path}  ({fmt_time(out_len)})")

    if ffmpeg and not args.test:
        mp3_path = os.path.join(out_dir, out_stem + ".mp3")
        subprocess.run([ffmpeg, "-y", "-loglevel", "error", "-i", wav_path,
                        "-codec:a", "libmp3lame", "-b:a", "192k", mp3_path],
                       check=True, creationflags=NO_WINDOW)
        print(f"MP3: {mp3_path}")

    if problems:
        rep = os.path.join(out_dir, out_stem + "_CHECK.txt")
        with open(rep, "w", encoding="utf-8") as f:
            f.write(f"After {MAX_ATTEMPTS} attempts these spots may still have missing or repeated words - please listen and check:\n\n")
            for i, at, info in problems:
                f.write(f"[{fmt_time(at / speed)}] chunk {i} - {problem_text(info) or 'check'}\n"
                        f"   {info.get('text')}\n\n")
        print(f"\n{len(problems)} spots to check -> {rep}")
    elif verify:
        print("\nAuto-check: every chunk matched the script.")

    # timeline for the app: where every chunk is in the FINAL file (after speed change)
    if not args.test:
        sp = speed if (abs(speed - 1.0) > 1e-3 and ffmpeg) else 1.0
        tl_path = os.path.join(out_dir, out_stem + "_timeline.json")
        with open(tl_path, "w", encoding="utf-8") as f:
            json.dump({"parts_dir": parts_dir, "speed": sp,
                       "chunks": [dict(c, start=round(c["start"] / sp, 2), end=round(c["end"] / sp, 2))
                                  for c in timeline]}, f, ensure_ascii=False)
        print(f"Timeline: {tl_path}")

    took = time.time() - t0
    print(f"Total time: {fmt_time(took)} | Speed: {audio_sec / max(took, 1e-6):.1f}x realtime"
          f" | redone: {retries_total}")
    print(f"(Chunk cache: {parts_dir} - safe to delete manually when done)")


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()
    try:
        main()
    except SystemExit:
        raise
    except BaseException:
        import traceback
        log = os.path.join(ROOT, "output", "error_log.txt")
        os.makedirs(os.path.dirname(log), exist_ok=True)
        with open(log, "w", encoding="utf-8") as f:
            f.write(datetime.datetime.now().isoformat() + "\n")
            try:
                import torch
                f.write(f"torch {torch.__version__} cuda={torch.cuda.is_available()}\n")
            except Exception:
                pass
            traceback.print_exc(file=f)
        traceback.print_exc()
        print(f"\nFull error saved to: {log}")
        sys.exit(1)
