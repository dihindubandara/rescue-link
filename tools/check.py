"""Verify the ten archived sources and run the desktop suites on Python 3.11+."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def main():
    manifest = (ROOT / "docs/stage-07.sha256").read_text().splitlines()
    if len(manifest) != 10:
        sys.exit("Expected ten archived sources")
    for entry in manifest:
        digest, name = entry.split("  ", 1)
        data = (ROOT / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            sys.exit(f"Checksum mismatch in {name}")
        compile(data, name, "exec")
    print("Verified ten archived sources", flush=True)
    with tempfile.TemporaryDirectory() as scratch:
        env = os.environ.copy()
        env.pop("PYTHONOPTIMIZE", None)
        env["PYTHONPATH"] = os.pathsep.join(str(ROOT / d) for d in ("firmware", "tools"))
        env.update(TMPDIR=scratch, TEMP=scratch, TMP=scratch)
        for suite in ("test_stage07", "test_survey", "test_analyze"):
            subprocess.run([sys.executable, "-B", str(ROOT / "tests" / (suite + ".py"))],
                           cwd=scratch, env=env, check=True)


if __name__ == "__main__":
    main()
