"""Freeze the measured v1 code before v2 changes; never overwrite evidence."""
import hashlib
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DEST = ROOT / "hls_work/date2027/method_v2/baseline"

if __name__ == "__main__":
    if DEST.exists():
        raise SystemExit(f"Refusing to overwrite {DEST}")
    DEST.mkdir(parents=True)
    shutil.copytree(ROOT / "streamguard", DEST / "streamguard",
                    ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("main.tex", "main.pdf", "FINAL_CHECKS.json", "numerical_results.json",
                 "structural_results.json", "final_checks.py"):
        source = ROOT / "paper/date2027" / name
        if source.exists():
            shutil.copy2(source, DEST / name)
    hashes = {str(p.relative_to(DEST)): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in sorted(DEST.rglob("*")) if p.is_file()}
    (DEST / "manifest.json").write_text(json.dumps(hashes, indent=2) + "\n")
    print(f"Frozen {len(hashes)} files in {DEST}")
