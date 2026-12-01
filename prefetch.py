"""Download every model Voice Queue needs, so the first real run doesn't have to.

Exit codes: 0 = ok, 3 = Hugging Face login needed, 1 = other error.
"""
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
os.environ.setdefault("HF_HOME", os.path.join(ROOT, "cache", "hf"))
os.environ.setdefault("TORCH_HOME", os.path.join(ROOT, "cache", "torch"))
os.environ.setdefault("NUMBA_CACHE_DIR", os.path.join(ROOT, "cache", "numba"))
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

try:  # corporate / antivirus TLS inspection -> use the Windows certificate store
    import truststore
    truststore.inject_into_ssl()
except Exception:
    pass


def main():
    import warnings
    warnings.filterwarnings("ignore")

    print("  - Chatterbox Turbo voice model (~4 GB, first time only)...", flush=True)
    try:
        from chatterbox.tts_turbo import ChatterboxTurboTTS
        ChatterboxTurboTTS.from_pretrained(device="cpu")
    except Exception as e:
        msg = f"{type(e).__name__}: {e}"
        if any(k in msg for k in ("401", "403", "Gated", "gated", "Unauthorized", "token", "LocalTokenNotFound")):
            print("    Hugging Face says a login is needed for this model.")
            return 3
        print("    ERROR:", msg)
        return 1

    import whisper
    for name in ("small.en", "base.en"):
        print(f"  - Whisper {name} (auto-check)...", flush=True)
        whisper.load_model(name, device="cpu", download_root=os.path.join(ROOT, "cache", "whisper"))

    print("  All models downloaded.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
