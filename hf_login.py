"""Save a Hugging Face token inside this folder (cache\\hf) so the models can download."""
import os
import sys
import getpass

ROOT = os.path.dirname(os.path.abspath(__file__))
os.environ.setdefault("HF_HOME", os.path.join(ROOT, "cache", "hf"))

try:
    import truststore
    truststore.inject_into_ssl()
except Exception:
    pass

from huggingface_hub import login, whoami

print("""
Hugging Face login (free):
  1) Create an account (or log in):  https://huggingface.co/join
  2) Open https://huggingface.co/ResembleAI/chatterbox-turbo  and accept the terms if it asks
  3) Go to https://huggingface.co/settings/tokens -> "Create new token" -> type "Read" -> copy it
""")
token = getpass.getpass("Paste the token here and press Enter (it stays hidden): ").strip()
if not token:
    sys.exit("No token entered.")
login(token=token, add_to_git_credential=False)
try:
    print(f"Logged in as: {whoami()['name']}")
except Exception as e:
    print(f"Token saved (could not verify it: {e})")
