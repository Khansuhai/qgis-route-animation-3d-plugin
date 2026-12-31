# Route Animation 3D for QGIS

![QGIS 3.34 to 4.x](https://img.shields.io/badge/QGIS-3.34%20to%204.x-589632) ![Licence GPL-2.0-or-later](https://img.shields.io/badge/licence-GPL--2.0--or--later-blue)

Fly a plane, helicopter or drone along any line over 3D terrain, and save it as a video.

![A plane follows the Hunza valley](docs/hunza.jpg)

It works in QGIS 3.34 to 4.x and has been tested on Windows and Linux. The live 3D window needs QGIS
3.36 or newer. In 3.34 you can still play the route on the map and save 3D videos.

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

The route can be any line layer or a GPX track. You can also plan a flight by clicking on the map,
with take-off, landing and a different height for each stretch.

A plane, helicopter or drone flies along it. The aircraft lean into turns and their rotors spin. Your
own `.glb` or `.gltf` model works too, and so does a plain arrow or point.

There are eight cameras: chase, bird's eye, left, right, front, orbit, sweep and pilot. When a
mountain gets in the way, the camera climbs over it.

You can add a title, a height profile, place names that come up as you pass them, and sunlight and
shadows for a time of day.

Videos are saved as MP4 or AVI. You can also save PNG pictures, or a PowerPoint slide that plays the
video. The shape can be widescreen, vertical (for Reels and Shorts), portrait or square, from 180p to
4K at 24, 30 or 60 frames a second.

There is a [feature by feature comparison with GeoLibre](docs/geolibre.md), where the idea comes from.

## Good to know

- MP4 needs FFmpeg, which is free but may not be included in a QGIS plugin. On Windows the easiest
  way to get it is `winget install ffmpeg`. The plugin then finds it, or you choose `ffmpeg.exe` in
  the panel. AVI and PNG need nothing. A PowerPoint slide made without FFmpeg holds an AVI video,
  which only PowerPoint for Windows plays.
- Saving a 3D video takes longer than playing it, because each picture waits until the terrain is
  sharp. The panel shows the time left. A sun that moves during the flight makes it slower when
  shadows are on; without shadows it makes no difference.
- You see shadows only in the saved video. QGIS gives plugins no way to turn them on in its 3D window.

## Background maps

| Map | Needs | Videos |
| --- | --- | --- |
| Sentinel-2 satellite, with or without names | nothing | yes, for non-commercial use, with the credit |
| OpenStreetMap, OpenTopoMap | nothing | yes, with the credit |
| USGS aerial photos (United States) | nothing | yes |
| Esri World Imagery | your ArcGIS key | see your Esri terms |
| Google satellite, with or without names | your Google Map Tiles API key | no, Google does not allow it |

Any other layer can be the background too. The plugin writes the credits of these maps on the video.
Your keys stay in the encrypted password store of QGIS and are never written into a project.

## Privacy and safety

The plugin does no tracking. It contacts only the map, terrain and place name services, and they see
which area you look at, as with any online map.

If someone sends you a project that points to a model on a web or network address, the plugin asks
before it loads the model. Models are read as plain data with limits on their size, and nothing in
them is run. FFmpeg is started directly, without a command shell, and never from the current folder.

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

- Suhail Khan, main author and contact: ksuhail55555@gmail.com
- Tooba Iftikhar: toobaiftikhar383@gmail.com
- Anurag Sharma

## Licence and thanks

Copyright (C) 2026 Suhail Khan and Tooba Iftikhar. The plugin is free software under the GNU General
Public License, version 2 or later, the licence QGIS itself uses. You may use, change and share it.
If you share it, changed or not, keep the copyright and credits and use the same licence. The full
text is in [LICENSE](LICENSE).

The route engine and the plane, helicopter and drone are ported from the Route Animation tool of
[GeoLibre](https://github.com/opengeos/GeoLibre), Copyright (c) 2026 Qiusheng Wu, MIT License. Its
licence is in [`route_animation_3d/models`](route_animation_3d/models/LICENSE-GeoLibre-MIT.txt). This
plugin is not affiliated with GeoLibre.
