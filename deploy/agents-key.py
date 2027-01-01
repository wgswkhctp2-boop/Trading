"""Asks for the AI service's key and saves it on this server only. Run with: sudo agents-key

The key is not shown while typing, not printed and not put in the shell history. It is saved
only after the service accepts it. The model is chosen from the service's own list.
"""

import getpass
import json
import os
import shutil
import sys
import urllib.error
import urllib.request
from pathlib import Path

ADDRESS = "https://api.fluence.cloud/v1"
WANTED = "opus"


def models(base: str, key: str) -> list[str]:
    request = urllib.request.Request(
        f"{base}/models", headers={"Authorization": f"Bearer {key}", "User-Agent": "agents/1.0"}
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return sorted(m["id"] for m in json.load(response)["data"])


def save(path: Path, values: dict[str, str]) -> None:
    """Only root can change the file; only the agents' user can read it."""
    new = path.with_name(".env.new")
    new.unlink(missing_ok=True)
    descriptor = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as f:
        f.writelines(f"{k}={v}\n" for k, v in values.items())
    shutil.chown(new, "root", "research")
    new.chmod(0o640)
    new.replace(path)


def choose(names: list[str]) -> str:
    likely = [n for n in names if WANTED in n.lower()] or names
    print("\nModels:")
    for i, name in enumerate(likely, 1):
        print(f"  {i}. {name}")
    while True:
        answer = input("Number of the model for both agents: ").strip()
        if answer.isdigit() and 1 <= int(answer) <= len(likely):
            return likely[int(answer) - 1]


def main() -> None:
    path = Path(sys.argv[1])
    if path.exists() and input("A key is already saved. Replace it? yes/no: ").strip() != "yes":
        return
    base = input(f"API address, Enter = {ADDRESS}: ").strip().rstrip("/") or ADDRESS
    if not base.startswith("https://"):
        sys.exit("The address must start with https://")
    key = getpass.getpass("Paste the key (nothing will appear), then Enter: ").strip()
    if not key or any(c.isspace() or not c.isprintable() for c in key):
        sys.exit("That is not a key. Nothing was saved.")
    try:
        names = models(base, key)
    except urllib.error.HTTPError as e:
        sys.exit(f"The service answered {e.code}. Check the key and address. Nothing was saved.")
    except (OSError, ValueError, KeyError, TypeError) as e:
        sys.exit(f"No usable answer from {base} ({type(e).__name__}). Nothing was saved.")
    if not names:
        sys.exit("The service lists no models for this key. Nothing was saved.")
    model = choose(names)
    save(
        path,
        {"LLM_API_KEY": key, "LLM_BASE_URL": base, "BUILDER_MODEL": model, "REVIEWER_MODEL": model},
    )
    print(f"Saved. Both agents use {model}.")


if __name__ == "__main__":
    main()
