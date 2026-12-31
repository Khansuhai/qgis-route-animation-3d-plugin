# Route Animation 3D for QGIS

![QGIS 3.34 to 4.x](https://img.shields.io/badge/QGIS-3.34%20to%204.x-589632) ![Licence GPL-2.0-or-later](https://img.shields.io/badge/licence-GPL--2.0--or--later-blue)

Fly a plane, helicopter or drone along any line over 3D terrain, and save it as a video.

![A plane follows the Hunza valley](docs/hunza.jpg)

Works in QGIS 3.34 to 4.x, on Windows, Linux and macOS. The live 3D window needs QGIS 3.36 or newer;
in 3.34 you can play on the map and save 3D videos.

## Install

1. Download the `route_animation_3d` zip from the [releases](https://github.com/Khansuhai/qgis-route-animation-3d-plugin/releases).
2. In QGIS, open **Plugins > Manage and Install Plugins… > Install from ZIP**, choose the file and
   press **Install Plugin**.

The green **Code > Download ZIP** button of GitHub gives the source code, which QGIS cannot install.

## Quick start

1. Press the **Route Animation 3D** button. The panel opens on the right.
2. Pick a line layer, press **Open GPX track…**, or press **Plan flight** and click the map.
3. Press **Play**. Press **3D view** for the terrain.
4. Under **Save video**, choose the kind of file and the shape, and press **Save…**.

A 3D view needs a project measured in metres. If yours is in degrees, the plugin offers to change
it to Web Mercator.

## What it can do

- **Routes**: any line layer, GPX tracks, or a flight plan with take-off, landing and a different
  height for each stretch.
- **Marker**: plane, helicopter, drone, your own `.glb` or `.gltf` model, arrow or point. Aircraft
  lean into turns, and rotors spin.
- **Camera**: chase, bird's eye, left, right, front, orbit, sweep and pilot. It rises by itself when
  a mountain is in the way.
- **Picture**: height profile, place names as you pass, sunlight and shadows by time of day, title.
- **Save as**: MP4, AVI, PNG pictures, or a PowerPoint slide that plays the video. Widescreen,
  vertical for Reels and Shorts, portrait or square. 180p to 4K, at 24, 30 or 60 frames a second.

[How it compares with GeoLibre](docs/geolibre.md), feature by feature.

## Good to know

- **MP4 needs FFmpeg.** It is free, and QGIS plugins may not include it. The easiest way on
  Windows is `winget install ffmpeg`. The plugin finds it, or you choose `ffmpeg.exe` in the panel.
  AVI and PNG need nothing. A PowerPoint slide made without FFmpeg holds an AVI video, which only
  PowerPoint for Windows plays.
- **Saving takes longer than watching.** A 3D video of 37 seconds in 720p took 7 to 13 minutes
  on a laptop. Each picture waits until the terrain is sharp. The panel shows the time left.
- **Shadows are only in the saved video.** QGIS gives plugins no way to turn them on in its window.

## Background maps

| Map | Needs | Videos |
| --- | --- | --- |
| Sentinel-2 satellite, with or without names | nothing | yes, non-commercial, with the credit |
| OpenStreetMap, OpenTopoMap | nothing | yes, with the credit |
| USGS aerial photos (United States) | nothing | yes |
| Esri World Imagery | your ArcGIS key | see your Esri terms |
| Google satellite, with or without names | your Google Map Tiles API key | **no**, Google does not allow it |

You can use any other layer as the background. The credits of the maps above are written on the video.
Your keys are kept in the encrypted password store of QGIS and are not written into projects.

## Safety

- There is no tracking. The plugin contacts only the map, terrain and place name services it lists, and
  they see the area you look at, as with any online map.
- A project from somebody else cannot make it load a model from a web or network address: it asks first.
- Models are read as plain data with limits on size. Nothing in a file is ever run.
- FFmpeg is started directly, without a command shell, and never from the current folder.

Found a problem? Please [open an issue](https://github.com/Khansuhai/qgis-route-animation-3d-plugin/issues). What changed in each version is in the
[changelog](CHANGELOG.md).

## Development

```
pip install pytest numpy ruff
pytest tests
ruff check .
python scripts/package.py     # writes dist/route_animation_3d.zip
```

| Folder | What is in it |
| --- | --- |
| `route_animation_3d` | the plugin, as QGIS installs it, with its `metadata.txt` |
| `tests` | the tests |
| `scripts` | builds the zip |
| `docs` | the comparison with GeoLibre, and pictures |

`route_animation_3d/core` has no QGIS in it, so its tests run anywhere. `tests/qgis_check.py` runs the
whole plugin inside a real QGIS:

```
qgis --code tests/qgis_check.py
```

## Authors

- **Suhail Khan**, main author and contact: ksuhail55555@gmail.com
- **Tooba Iftikhar**: toobaiftikhar383@gmail.com

## Licence and thanks

Copyright (C) 2026 Suhail Khan. GNU General Public License, version 2 or later. See
[LICENSE](LICENSE). You may use, change and share it if you keep the copyright and credits and share
your version under the same licence.

The route engine and the plane, helicopter and drone are ported from the Route Animation tool of
[GeoLibre](https://github.com/opengeos/GeoLibre), Copyright (c) 2026 Qiusheng Wu, MIT License. Its
licence is in [`route_animation_3d/models`](route_animation_3d/models/LICENSE-GeoLibre-MIT.txt). This
plugin is not affiliated with GeoLibre.
