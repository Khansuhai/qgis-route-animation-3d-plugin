# SPDX-FileCopyrightText: 2026 Suhail Khan and Tooba Iftikhar
# SPDX-FileCopyrightText: 2026 Qiusheng Wu (parts from GeoLibre, MIT License)
# SPDX-License-Identifier: GPL-2.0-or-later AND MIT
"""Aircraft and marker meshes: a small glTF 2.0 reader and two generated markers.

A `Model` is a list of parts. A part is a rigid group of triangles that moves as
one; its matrix can change with time, which is how rotors turn. Vertices are in
glTF axes: +Y up and the nose on +Z.
"""

import base64
import json
import math
import struct
from collections import namedtuple

import numpy as np

# Length in metres of the built-in aircraft, which are one unit long (GeoLibre's values).
AIRCRAFT_LENGTH_M = {"drone": 1.0, "helicopter": 12.0, "plane": 8.3}
MIN_PIXELS = 48.0  # shortest length of an aircraft on the screen
BODY = "Body"  # this material takes the marker colour

Material = namedtuple("Material", "name color opacity")
Part = namedtuple("Part", "node triangles")  # triangles: {material index: (n, 3, 3) array}


class ModelError(Exception):
    """The file cannot be shown. The message says why."""


def _quat_matrix(q):
    x, y, z, w = q
    return np.array(
        [
            [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
        ]
    )


def _slerp(a, b, t):
    dot = float(np.dot(a, b))
    if dot < 0:
        b, dot = -b, -dot
    if dot > 0.9995:
        q = a + (b - a) * t
    else:
        angle = math.acos(dot)
        q = (a * math.sin((1 - t) * angle) + b * math.sin(t * angle)) / math.sin(angle)
    return q / np.linalg.norm(q)


def _to_srgb(channel):
    channel = min(1.0, max(0.0, channel))
    s = channel * 12.92 if channel <= 0.0031308 else 1.055 * channel ** (1 / 2.4) - 0.055
    return int(round(s * 255))


class Model:
    """Triangles, materials and node animation of a model."""

    def __init__(self, parts, materials, nodes=None, animation=(), duration=0.0):
        self.parts = parts
        self.materials = materials
        self.nodes = nodes or [{"parent": None, "matrix": np.eye(4)}]
        self.animation = animation  # (node, path, times, values, step)
        self.duration = duration
        corners = [
            (tri.reshape(-1, 3) @ m[:3, :3].T) + m[:3, 3]
            for part, m in zip(parts, self.part_matrices(0.0))
            for tri in part.triangles.values()
        ]
        self.points = np.concatenate(corners) if corners else np.zeros((1, 3))

    @property
    def height(self):
        return float(np.ptp(self.points[:, 1]))

    @property
    def triangle_count(self):
        return sum(len(t) for part in self.parts for t in part.triangles.values())

    def _local(self, index, seconds):
        node = self.nodes[index]
        moves = [a for a in self.animation if a[0] == index]
        if not moves:
            return node["matrix"]
        t, r, s = node["trs"]
        for _, path, times, values, step in moves:
            at = seconds % self.duration if self.duration > 0 else 0.0
            i = int(np.clip(np.searchsorted(times, at, side="right") - 1, 0, len(times) - 1))
            j = min(i + 1, len(times) - 1)
            span = times[j] - times[i]
            f = 0.0 if step or span <= 0 else float(np.clip((at - times[i]) / span, 0, 1))
            if path == "rotation":
                r = _slerp(values[i], values[j], f)
            elif path == "translation":
                t = values[i] + (values[j] - values[i]) * f
            else:
                s = values[i] + (values[j] - values[i]) * f
        return _trs(t, r, s)

    def part_matrices(self, seconds):
        """A 4x4 matrix for each part, `seconds` into the animation."""
        done = {}

        def world(index):
            if index not in done:
                parent = self.nodes[index]["parent"]
                local = self._local(index, seconds)
                done[index] = local if parent is None else world(parent) @ local
            return done[index]

        return [world(part.node) for part in self.parts]

    def lift(self, rotation):
        """How far the turned model reaches below its origin, in model units."""
        return max(0.0, -float((self.points @ rotation[2]).min()))


def _trs(t, r, s):
    m = np.eye(4)
    m[:3, :3] = _quat_matrix(r) * np.asarray(s, float)
    m[:3, 3] = t
    return m


_TYPES = {5120: "i1", 5121: "u1", 5122: "<i2", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
_SIZES = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
MAX_TRIANGLES = 200000
MAX_BYTES = 64 * 1024 * 1024


def load_gltf(data, read_file=None):
    """Read a .glb or .gltf from bytes. `read_file(uri)` returns the bytes of a side file."""
    try:
        return _load_gltf(data, read_file)
    except ModelError:
        raise
    except (
        ArithmeticError, AttributeError, LookupError, MemoryError, RecursionError,
        TypeError, ValueError, struct.error,
    ) as error:  # fmt: skip
        raise ModelError("The model file is damaged or not glTF 2.0.") from error


def _load_gltf(data, read_file):
    if len(data) > MAX_BYTES:
        raise ModelError("The model file is too large.")
    binary = None
    if data[:4] == b"glTF":
        length = struct.unpack("<I", data[12:16])[0]
        doc = json.loads(data[20 : 20 + length].decode("utf-8"))
        if len(data) > 28 + length:
            size = struct.unpack("<I", data[20 + length : 24 + length])[0]
            binary = data[28 + length : 28 + length + size]
    else:
        doc = json.loads(data.decode("utf-8"))
    # Other extensions only change how surfaces look, and those are drawn in plain colours.
    if set(doc.get("extensionsRequired", [])) & {
        "KHR_draco_mesh_compression",
        "EXT_meshopt_compression",
        "KHR_meshopt_compression",
    }:
        raise ModelError("The model is compressed. Save it without compression first.")

    buffers = []
    for buffer in doc.get("buffers", []):
        uri = buffer.get("uri")
        if uri is None:
            buffers.append(binary)
        elif uri.startswith("data:"):
            buffers.append(base64.b64decode(uri.split(",", 1)[1]))
        elif read_file:
            buffers.append(read_file(uri))
        else:
            raise ModelError("The model keeps its data in a second file. Use a .glb file.")

    def read(index):
        accessor = doc["accessors"][index]
        if "sparse" in accessor or "bufferView" not in accessor:
            raise ModelError("The model uses sparse data, which is not supported.")
        view = doc["bufferViews"][accessor["bufferView"]]
        dtype = np.dtype(_TYPES[accessor["componentType"]])
        width = _SIZES[accessor["type"]]
        count = accessor["count"]
        if count > MAX_TRIANGLES * 3:
            raise ModelError("The model has too many points.")
        start = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
        stride = view.get("byteStride") or dtype.itemsize * width
        out = np.ndarray(
            (count, width),
            dtype,
            buffers[view["buffer"]],
            start,
            (stride, dtype.itemsize),
        )
        if accessor.get("normalized") and dtype.kind != "f":
            return out / float(np.iinfo(dtype).max)
        return out.astype(float) if dtype.kind == "f" else out.copy()

    materials = []
    for i, m in enumerate(doc.get("materials", [])):
        pbr = m.get("pbrMetallicRoughness", {})
        r, g, b, a = pbr.get("baseColorFactor", (1, 1, 1, 1))
        color = "#%02x%02x%02x" % (_to_srgb(r), _to_srgb(g), _to_srgb(b))
        materials.append(
            Material(m.get("name", str(i)), color, a if m.get("alphaMode") == "BLEND" else 1.0)
        )
    materials.append(Material("default", "#d0d0d0", 1.0))

    nodes = []
    for n in doc.get("nodes", []):
        trs = (
            np.array(n.get("translation", (0, 0, 0)), float),
            np.array(n.get("rotation", (0, 0, 0, 1)), float),
            np.array(n.get("scale", (1, 1, 1)), float),
        )
        matrix = np.array(n["matrix"], float).reshape(4, 4).T if "matrix" in n else _trs(*trs)
        nodes.append({"parent": None, "matrix": matrix, "trs": trs})
    for i, n in enumerate(doc.get("nodes", [])):
        for child in n.get("children", []):
            nodes[child]["parent"] = i

    animation, duration = [], 0.0
    for clip in doc.get("animations", [])[:1]:
        for channel in clip["channels"]:
            target, sampler = channel["target"], clip["samplers"][channel["sampler"]]
            mode = sampler.get("interpolation", "LINEAR")
            if target.get("path") not in ("rotation", "translation", "scale"):
                continue
            times = read(sampler["input"])[:, 0]
            values = read(sampler["output"])
            if mode == "CUBICSPLINE":
                values = values[1::3]
            animation.append((target["node"], target["path"], times, values, mode == "STEP"))
            duration = max(duration, float(times[-1]))

    parts, total = [], 0
    for i, n in enumerate(doc.get("nodes", [])):
        if "mesh" not in n:
            continue
        triangles = {}
        for primitive in doc["meshes"][n["mesh"]]["primitives"]:
            if primitive.get("mode", 4) != 4:
                continue
            points = read(primitive["attributes"]["POSITION"])
            if "indices" in primitive:
                points = points[read(primitive["indices"])[:, 0]]
            points = points[: len(points) // 3 * 3].reshape(-1, 3, 3)
            total += len(points)
            if total > MAX_TRIANGLES:
                raise ModelError("The model has more than %d triangles." % MAX_TRIANGLES)
            key = primitive.get("material", len(materials) - 1)
            old = triangles.get(key)
            triangles[key] = points if old is None else np.concatenate([old, points])
        if triangles:
            parts.append(Part(i, triangles))
    if not parts:
        raise ModelError("The model has no triangles.")
    model = Model(parts, materials, nodes, animation, duration)
    if not np.isfinite(model.points).all():
        raise ModelError("The model file is damaged.")
    return model


def arrow_model():
    """A chevron one unit long that lies flat and points along +Z."""
    nose, left, right, notch = (0, 0, 0.5), (0.44, 0, -0.5), (-0.44, 0, -0.5), (0, 0, -0.26)
    top, low = (0, 0.16, -0.2), (0, -0.05, -0.2)
    faces = [
        (nose, left, top),
        (nose, top, right),
        (left, notch, top),
        (right, top, notch),
        (nose, low, left),
        (nose, right, low),
        (left, low, notch),
        (right, notch, low),
    ]
    return Model([Part(0, {0: np.array(faces, float)})], [Material(BODY, "#ffffff", 1.0)])


def ball_model(rings=8, sides=14):
    """A ball with a diameter of one unit."""

    def at(i, j):
        a, b = math.pi * i / rings, 2 * math.pi * j / sides
        r = 0.5 * math.sin(a)
        return (r * math.sin(b), 0.5 * math.cos(a), r * math.cos(b))

    faces = []
    for i in range(rings):
        for j in range(sides):
            a, b, c, d = at(i, j), at(i + 1, j), at(i + 1, j + 1), at(i, j + 1)
            if i < rings - 1:
                faces.append((a, b, c))
            if i > 0:
                faces.append((a, c, d))
    return Model([Part(0, {0: np.array(faces, float)})], [Material(BODY, "#ffffff", 1.0)])


def triangles_wkb(triangles):
    """WKB of a MultiPolygonZ with one polygon for each triangle of an (n, 3, 3) array."""
    n = len(triangles)
    record = np.dtype(
        [
            ("order", "u1"),
            ("type", "<u4"),
            ("rings", "<u4"),
            ("count", "<u4"),
            ("points", "<f8", (4, 3)),
        ]
    )
    out = np.empty(n, record)
    out["order"], out["type"], out["rings"], out["count"] = 1, 1003, 1, 4
    out["points"][:, :3] = triangles
    out["points"][:, 3] = triangles[:, 0]
    return struct.pack("<BII", 1, 1006, n) + out.tobytes()
