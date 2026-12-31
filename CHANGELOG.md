# Changelog

## 0.2.3

- Fixed: in QGIS 3.44 the first picture of a 3D video was seen from the wrong place.
- The status bar says so when the 3D window finishes loading before it closes.

## 0.2.2

- Fixed: in QGIS 3.42 and later a video with online terrain, sun and shadows had no ground.
- A sun that moves during the flight no longer makes saving slower.
- Evenings are less dark.
- The 3D window finishes loading before it closes, because closing it earlier could crash QGIS 3.38.

## 0.2.1

- Saving a 3D video is several times faster in QGIS 3. The plugin no longer makes QGIS paint the
  background map on the ground again for every picture.
- Fixed: videos became too bright when the sun moves during the flight.
- Fixed: shadows were missing in QGIS 3.34 to 3.40 and grainy in 3.44.
- Removing a layer or closing the project while a video is saved stops the saving cleanly.

## 0.2.0

- Works from QGIS 3.34 on. The live 3D window needs QGIS 3.36; saving 3D videos works in all.
- Fixed: background maps stayed empty in QGIS 3.
- Fixed: heights and ground did not fit together in Web Mercator projects.
- Fixed: crashes while online terrain loads, or when a project opens while the 3D view is open.
- Map credits are shown in full in vertical videos.
- Importing a GPX track keeps a project in metres.
- Finds an FFmpeg that WinGet installed.

## 0.1.1

- Security: map keys go to the encrypted password store of QGIS and no longer into projects.
- Security: a project cannot load a model from a server without asking, and damaged or huge models
  are refused.
- Fixed: a crash of QGIS 4 when the 3D view is rebuilt quickly.

## 0.1.0

- First version.
