"""Write dist/route_animation_3d.zip, ready for "Install from ZIP" and plugins.qgis.org."""

import pathlib
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
NAME = "route_animation_3d"
SKIP = {".pyc", ".pyo"}

target = ROOT / "dist" / (NAME + ".zip")
target.parent.mkdir(exist_ok=True)
with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
    for path in sorted((ROOT / NAME).rglob("*")):
        if path.is_file() and path.suffix not in SKIP and "__pycache__" not in path.parts:
            archive.write(path, path.relative_to(ROOT).as_posix())
print(target, target.stat().st_size // 1024, "KB")
