# SPDX-FileCopyrightText: 2026 Suhail Khan and Tooba Iftikhar
# SPDX-License-Identifier: GPL-2.0-or-later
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
        name = path.relative_to(ROOT)
        hidden = any(part.startswith((".", "__pycache__")) for part in name.parts)
        if path.is_file() and path.suffix not in SKIP and not hidden:
            archive.write(path, name.as_posix())
print(target, target.stat().st_size // 1024, "KB")
