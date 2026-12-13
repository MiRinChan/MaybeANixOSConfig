import json, shutil, sys
from pathlib import Path

cfg = Path(sys.argv[1])
bak = Path(sys.argv[2])
manifest = json.loads((bak / "manifest.json").read_text(encoding="utf-8"))
for rel, label in manifest.get("entries", {}).items():
    dst = cfg / rel
    if dst.is_symlink():
        continue
    if label is None:
        if dst.exists():
            dst.unlink()
    else:
        src = bak / "files" / label
        if src.is_file():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
