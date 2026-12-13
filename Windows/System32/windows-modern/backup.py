import json, shutil, sys
from pathlib import Path

cfg = Path(sys.argv[1])
bak = Path(sys.argv[2])
files_dir = bak / "files"
files_dir.mkdir(parents=True, exist_ok=True)
names = [
    "kdeglobals", "plasmarc", "kwinrc", "kcminputrc", "kscreenlockerrc",
    "ksplashrc", "plasmanotifyrc", "plasma-org.kde.plasma.desktop-appletsrc",
    "spectaclerc", "Kvantum/kvantum.kvconfig", "kcmicons", "kglobalshortcutsrc",
]
entries = {}
for idx, rel in enumerate(names):
    src = cfg / rel
    if src.is_symlink():
        continue
    if src.is_file():
        dst = files_dir / str(idx)
        shutil.copy2(src, dst)
        entries[rel] = str(idx)
    else:
        entries[rel] = None
(bak / "manifest.json").write_text(json.dumps({"entries": entries}, indent=2) + "\n", encoding="utf-8")
