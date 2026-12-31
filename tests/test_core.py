# SPDX-FileCopyrightText: 2026 Suhail Khan and Tooba Iftikhar
# SPDX-License-Identifier: GPL-2.0-or-later
"""Maths of the plugin. Needs numpy and pytest, not QGIS."""

import json
import math
import os
import struct
import sys
import zipfile
from xml.etree import ElementTree

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "route_animation_3d"))

from core import (  # noqa: E402
    camera,
    containers,
    flight,
    flightplan,
    geometry,
    models,
    settings,
    sun,
    track,
)

MODELS = os.path.join(HERE, "..", "route_animation_3d", "models")
LINE = [(77.0, 34.0), (77.1, 34.0), (77.1, 34.1)]


def load(kind):
    with open(os.path.join(MODELS, kind + ".glb"), "rb") as f:
        return models.load_gltf(f.read())


def test_point_along_clamps_and_interpolates():
    cum = geometry.cumulative_distances(LINE)
    assert geometry.point_along(LINE, cum, -5)[0] == LINE[0]
    assert geometry.point_along(LINE, cum, cum[-1] + 5)[0] == LINE[-1]
    coord, bearing, height = geometry.point_along(LINE, cum, cum[1] / 2, [0, 100, 200])
    assert coord[0] == pytest.approx(77.05)
    assert bearing == pytest.approx(90, abs=0.1)
    assert height == pytest.approx(50)


def test_round_corners_stays_inside_the_corner_and_keeps_ends():
    coords, heights = geometry.round_corners(LINE, [0, 0, 0], 1000)
    assert coords[0] == LINE[0] and coords[-1] == LINE[-1]
    assert LINE[1] not in coords
    assert min(geometry.haversine(c, LINE[1]) for c in coords) < 1000
    assert len(coords) == len(heights)


def test_plan_keeps_clearance_and_ramps():
    plan = flightplan.normalize_plan({"points": LINE[:2], "mode": "msl", "height": 100})
    path = flightplan.plan_path(plan)
    ground = [500.0] * len(path)
    heights = flightplan.plan_heights(path, ground, plan)
    assert heights[0] == 500 and heights[-1] == 500
    assert max(heights) == pytest.approx(530)


def test_plan_over_the_date_line_goes_the_short_way():
    plan = flightplan.normalize_plan({"points": [(179.5, 0), (-179.5, 0)]})
    path = flightplan.plan_path(plan)
    assert max(abs(b[0] - a[0]) for a, b in zip(path, path[1:])) < 1
    assert path[-1][0] == pytest.approx(180.5)


@pytest.mark.parametrize("value", [None, 3, {"points": []}, {"points": [("a", 1)]}])
def test_bad_plan_is_none(value):
    assert flightplan.normalize_plan(value) is None


def test_views_face_the_aircraft():
    def bearing(view, **kw):
        return camera.view_pose(view, (0, 0), 90, 0, 40, 15, **kw).bearing

    assert bearing("chase") == 90
    assert bearing("chase", rotate=False, map_bearing=10) == 10
    assert bearing("left") == 180 and bearing("right") == 0 and bearing("front") == 270
    assert bearing("orbit", elapsed=5) == 150
    assert bearing("sweep", elapsed=7.5) == pytest.approx(30)
    assert camera.view_pose("birdseye", (0, 0), 90, 0, 40, 15).pitch == 0


def test_pilot_sits_at_the_aircraft():
    pose = camera.pilot_pose((77, 34), 90, 1000, 900)
    forward, _, _ = camera.camera_axes(pose.pitch, pose.bearing)
    distance = camera.zoom_to_distance(pose.zoom, pose.lat)
    assert pose.altitude - forward[2] * distance == pytest.approx(1002, abs=0.01)


def test_ease_ends_on_the_target():
    ease, a = camera.Ease(), camera.Pose(0, 0, 10, 0, 350, 0)
    b = a._replace(bearing=10, zoom=12)
    ease.start(a)
    assert ease.apply(b, 0) == a
    half = ease.apply(b, 0.3)
    assert half.bearing == pytest.approx(0, abs=1e-6) or half.bearing == pytest.approx(360)
    assert ease.apply(b, 0.4) == b and not ease.active


def test_bank_leans_into_a_right_turn():
    coords = [(0, 0), (0, 0.1), (0.1, 0.1)]
    cum = geometry.cumulative_distances(coords)
    _, _, roll = camera.attitude(coords, cum, cum[1])
    assert roll == pytest.approx(30)
    right_wing = camera.model_matrix(0, 0, 30) @ np.array([-1.0, 0, 0])
    assert right_wing[2] < 0


def test_model_matrix_points_the_nose_along_the_heading():
    nose = camera.model_matrix(90, 10, 0) @ np.array([0, 0, 1.0])
    assert nose == pytest.approx([math.cos(math.radians(10)), 0, math.sin(math.radians(10))])


@pytest.mark.parametrize("kind,parts", [("drone", 5), ("helicopter", 3), ("plane", 2)])
def test_built_in_models(kind, parts):
    model = load(kind)
    assert len(model.parts) == parts
    assert np.ptp(model.points[:, 2]) == pytest.approx(1, abs=0.05)
    still, later = model.part_matrices(0.0), model.part_matrices(0.1)
    assert np.allclose(still[0], later[0])
    assert not np.allclose(still[1], later[1])
    assert any(m.name == models.BODY for m in model.materials)


def test_damaged_model_says_so():
    with pytest.raises(models.ModelError):
        models.load_gltf(b"glTF" + b"\0" * 40)
    with pytest.raises(models.ModelError):
        models.load_gltf(b"{}")


def test_compressed_model_says_so():
    text = b'{"asset":{"version":"2.0"},"extensionsRequired":["KHR_draco_mesh_compression"]}'
    with pytest.raises(models.ModelError, match="compressed"):
        models.load_gltf(text)


def test_triangles_wkb_size():
    assert len(models.triangles_wkb(np.zeros((7, 3, 3)))) == 9 + 7 * 109


def test_sun():
    _, noon = sun.sun_position(0, 0, 2026, 3, 20, 12)
    assert noon == pytest.approx(90, abs=1.5)
    _, june = sun.sun_position(0, 50, 2026, 6, 21, 12)
    assert june == pytest.approx(63.4, abs=0.5)
    east, _ = sun.sun_position(0, 50, 2026, 3, 20, 7)
    west, _ = sun.sun_position(0, 50, 2026, 3, 20, 17)
    assert 90 < east < 120 and 240 < west < 270
    assert sun.sun_position(77, 34, 2026, 12, 21, 0)[1] < -50


def test_ground_track_clears_a_ridge():
    coords, heights = track.ground_points(LINE[:2], [0, 0], 0)
    ground = [0.0] * len(coords)
    ground[len(ground) // 2] = 400.0
    flown = track.ground_track(coords, ground, 100)
    assert all(h >= g + 50 for h, g in zip(flown.heights, ground))
    assert track.ground_track(coords, ground, 0).level


def test_settings_survive_rubbish():
    good = settings.normalize({"speed": "x", "view": 3, "loop": 1, "zoom": [], "nose": 999})
    assert good["speed"] == 60 and good["view"] == "chase" and good["loop"] is True
    assert good["nose"] == 180
    assert settings.normalize(None) == settings.normalize({})


@pytest.mark.parametrize(
    "resolution,shape,size",
    [
        ("1080p", "wide", (1920, 1080)),
        ("1080p", "vertical", (1080, 1920)),
        ("480p", "wide", (854, 480)),
        ("1080p", "square", (1080, 1080)),
        ("1080p", "portrait", (1080, 1350)),
        ("screen", "wide", (802, 600)),
    ],
)
def test_video_size(resolution, shape, size):
    assert settings.video_size(resolution, shape, (801, 600)) == size


def make_flight(**changes):
    line = track.ground_track(LINE, [100.0] * len(LINE), 200)
    return flight.Flight(line, settings.normalize({"speed": 100.0, **changes}))


def test_flight_stops_at_the_end_or_loops():
    once = make_flight(loop=False, progress=0.999)
    assert not once.advance(60)
    assert once.progress == 1
    again = make_flight(loop=True, progress=0.999)
    assert again.advance(60)
    assert 0 < again.progress < 1


def test_new_view_eases_from_the_old_one():
    f = make_flight(view="chase", progress=0.3)
    old = f.state(0.02).pose
    f.update(settings.normalize({**f.settings, "view": "front"}))
    first = f.state(0.001).pose
    turned = abs((first.bearing - old.bearing + 180) % 360 - 180)
    assert turned < 5
    for _ in range(40):
        last = f.state(0.02).pose
    turned = abs((last.bearing - old.bearing + 180) % 360 - 180)
    assert turned == pytest.approx(180, abs=1)


def test_camera_rises_over_a_mountain():
    pose = camera.Pose(77.0, 34.0, 14.0, 75.0, 0.0, 1000.0)
    assert camera.clear_pitch(pose, lambda *_: 0.0) == 75.0
    # A wall behind the aircraft, where the camera would be.
    high = camera.clear_pitch(pose, lambda lng, lat: 2500.0 if lat < 33.995 else 0.0)
    assert high < 60
    assert camera.clear_pitch(pose, lambda *_: None) == 75.0  # unknown ground


def test_sun_moves_through_the_flight():
    f = make_flight(sun=True, sun_start=6.0, sun_end=12.0)
    f.progress = 0.0
    low = f.sun(LINE[0])[1]
    f.progress = 1.0
    assert f.sun(LINE[0])[1] > low + 30


def test_avi_holds_every_picture(tmp_path):
    path = tmp_path / "a.avi"
    writer = containers.AviWriter(str(path), 64, 36, 24)
    pictures = [b"\xff\xd8" + bytes([i]) * (10 + i) + b"\xff\xd9" for i in range(5)]
    for picture in pictures:
        writer.write(picture)
    writer.close()
    data = path.read_bytes()
    assert data[:4] == b"RIFF" and data[8:12] == b"AVI "
    assert struct.unpack("<I", data[4:8])[0] == len(data) - 8
    assert all(picture in data for picture in pictures)
    assert data.count(b"00dc") == 2 * len(pictures)  # the pictures and the index


def test_pptx_parts_all_exist(tmp_path):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"video")
    path = tmp_path / "s.pptx"
    containers.write_pptx(str(path), str(video), b"jpeg", 1920, 1080, "A & B <title>")
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        slide = archive.read("ppt/slides/slide1.xml").decode()
        links = archive.read("ppt/slides/_rels/slide1.xml.rels").decode()
    assert "ppt/media/video1.mp4" in names and "[Content_Types].xml" in names
    assert "A &amp; B" in slide and "<title>" not in slide
    assert "../media/video1.mp4" in links


@pytest.mark.parametrize(
    "document",
    [
        [],
        {"nodes": ["x"]},
        {"nodes": [{"children": [1], "mesh": 0}, {"children": [0]}], "meshes": []},
        {"accessors": [{"bufferView": 0, "componentType": 5126, "type": "VEC3", "count": 10**9}],
         "bufferViews": [{"buffer": 0}], "buffers": [{"uri": "data:,AAAA"}],
         "nodes": [{"mesh": 0}], "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}]},
    ],
)  # fmt: skip
def test_hostile_models_are_refused(document):
    with pytest.raises(models.ModelError):
        models.load_gltf(json.dumps(document).encode())


def test_slide_title_cannot_break_the_file(tmp_path):
    video = tmp_path / "v.avi"
    video.write_bytes(b"x")
    containers.write_pptx(str(tmp_path / "a.pptx"), str(video), b"x", 16, 9, '\x01"><&\x0b')
    with zipfile.ZipFile(tmp_path / "a.pptx") as slide:
        ElementTree.fromstring(slide.read("ppt/slides/slide1.xml"))
