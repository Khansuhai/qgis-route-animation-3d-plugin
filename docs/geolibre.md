# Compared with GeoLibre's Route Animation

Every control of the Route Animation tool in [GeoLibre](https://github.com/opengeos/GeoLibre)
(30 December 2026, commit `395a3ba`) and where it is in this plugin. The route, camera and flight
plan code gives the same numbers as GeoLibre's on 60 random routes.

**Same**: works the same way. **Different**: there, but QGIS needs another way. **Not possible**: QGIS
does not allow it.

| GeoLibre | Here | Notes |
| --- | --- | --- |
| Choose a line layer | Same | Also follows edits, and the selected line if there is one |
| Play, pause, loop, progress slider | Same | |
| Speed 1 to 1000 m/s, set by the aircraft until you change it | Same | |
| Round corners, 0 to 1000 m | Same | |
| Follow the marker, pitch 0 to 85°, zoom 1 to 22 | Same | Pitch needs the 3D view; the map window of QGIS is flat |
| Rotate to heading | Same | On the map and in 3D |
| Views: chase, bird's eye, left, right, front, orbit, sweep, pilot | Same | Sideways and pilot views need the 3D view |
| Soft change from one view to the next | Same | |
| Marker: 3D aircraft, arrow, point, none | Same | |
| Drone, plane, helicopter | Same | The same models |
| Custom `.glb` or `.gltf`, file or link | Different | Links must be https. Colours are shown, textures are not. Compressed models (Draco, Meshopt) are refused with a message |
| Rotors that spin only while playing | Same | |
| Size, nose direction, bank in turns | Same | |
| Trail and its colour | Same | |
| Elevated route from Z values, with scale and offset | Same | |
| On the ground over 3D terrain | Same | |
| Flight plan: click A, B and stops | Same | Backspace also takes back a point |
| Above ground or fixed altitude, height, take-off, landing | Same | |
| Stretches with their own height, transition | Same | |
| Undo last point, finish, clear | Same | |
| Summary, coverage note, 30 m clearance over the ground | Same | |
| Routes over the date line | Same | |
| MP4 video, 180p to 1080p and screen size, 24, 30 or 60 fps | Different | Needs FFmpeg on the computer. AVI needs nothing |
| Progress, stop, estimated length | Same | Also shows the time left |
| Settings saved with the project | Same | |
| A damaged model becomes the drone, with a message | Same | |
| 3D view and flat map in one window | Not possible | QGIS keeps its 3D view in a window of its own |
| 3D on a round globe | Not done | The plugin uses the local 3D scene of QGIS, not its globe |

## Added here

- GPX tracks, with a check whether the heights are a flight or just the ground
- Height profile in the panel and on the video. Click it to jump
- Place names as you pass, from a layer or from OpenStreetMap
- Sunlight by time of day, from the real position of the sun, with shadows in the video
- The camera rises when a mountain is in the way
- Vertical, portrait and square video, and 4K
- PowerPoint slide, AVI and PNG pictures
- Terrain from your own elevation layer, and exaggeration
- Title and map credits on the video
- A thin line that shows the way ahead
