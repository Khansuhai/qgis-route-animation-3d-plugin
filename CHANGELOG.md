# Changelog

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
