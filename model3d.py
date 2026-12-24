"""
model3d.py - 3D designs: builds them from simple parts, draws a preview, saves .glb and .blend.

A design is {"title": ..., "parts": [...]}, in metres, with z pointing up. The .glb file is
written here. The .blend file is made by Blender, which has to be installed for that.
"""

import json
import math
import os
import re
import struct
import tempfile

import numpy as np
from PIL import Image

import settings
import shell
import system

SHAPES = ("box", "cylinder", "sphere", "torus", "lathe", "extrude")
MOST_PARTS, MOST_TRIANGLES = 250, 300_000


class Part:
    def __init__(self, spec):
        self.name = str(spec.get("name") or "part")[:60]
        self.color = str(spec.get("color") or "#cccccc")
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", self.color):
            raise ValueError(f"{self.name}: the colour has to look like #ff8800")
        self.metal = min(max(_number(spec.get("metal", 0)), 0), 1)
        self.rough = min(max(_number(spec.get("rough", 0.6)), 0), 1)
        shape = spec.get("shape")
        if shape not in SHAPES:
            raise ValueError(f"{self.name}: the shape has to be one of {', '.join(SHAPES)}")
        size = _numbers(spec.get("size", [1, 1, 1]), 3, self.name + ": size")
        if min(size) <= 0 or max(size) > 10_000:
            raise ValueError(f"{self.name}: sizes have to be more than 0 and at most 10000")
        outline = np.array([_number(v) for v in spec.get("outline") or []])
        if shape in ("lathe", "extrude") and (len(outline) < 6 or len(outline) % 2 or len(outline) > 400):
            raise ValueError(f"{self.name}: a {shape} needs an outline of 3 to 200 points: x1, y1, x2, y2, ...")
        sides = int(_number(spec.get("sides") or 0))
        if sides and not 3 <= sides <= 128:
            raise ValueError(f"{self.name}: sides go from 3 to 128")
        points, faces = {
            "box": lambda: _prism(4, 1, square=True),
            "cylinder": lambda: _prism(sides or 40, min(max(_number(spec.get("top", 1)), 0), 10)),
            "sphere": lambda: _sphere(sides or 32),
            "torus": lambda: _torus(size, sides or 40),
            "lathe": lambda: _lathe(outline.reshape(-1, 2), sides or 40),
            "extrude": lambda: _extrude(outline.reshape(-1, 2)),
        }[shape]()
        if shape in ("box", "cylinder", "sphere"):
            points = points * size
        elif shape == "extrude":
            points = points * [1, 1, size[2]]
        a, b, c = points[faces[:, 0]], points[faces[:, 1]], points[faces[:, 2]]
        good = np.linalg.norm(np.cross(b - a, c - a), axis=1) > 1e-14  # drop the empty triangles at tips
        faces = faces[good]
        if not len(faces):
            raise ValueError(f"{self.name}: that shape is empty")
        if np.einsum("ij,ij->", a, np.cross(b, c)) < 0:
            faces = faces[:, ::-1]  # outsides out
        turn = _rotation(_numbers(spec.get("rotation", [0, 0, 0]), 3, self.name + ": rotation"))
        self.points = points @ turn.T + _numbers(spec.get("position", [0, 0, 0]), 3, self.name + ": position")
        self.faces = faces


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or abs(value) > 1e6:
        raise ValueError(f"{value!r} is not a usable number")
    return float(value)


def _numbers(values, count, what):
    if not isinstance(values, (list, tuple)) or len(values) != count:
        raise ValueError(f"{what} needs {count} numbers")
    return np.array([_number(v) for v in values])


def _rotation(degrees):
    x, y, z = np.radians(degrees)
    c, s = math.cos, math.sin
    return (np.array([[c(z), -s(z), 0], [s(z), c(z), 0], [0, 0, 1]])
            @ np.array([[c(y), 0, s(y)], [0, 1, 0], [-s(y), 0, c(y)]])
            @ np.array([[1, 0, 0], [0, c(x), -s(x)], [0, s(x), c(x)]]))


# ---- Shapes: (points, triangles), one unit big and centred -----------------
def _rings(rings):
    """Skin over a stack of rings with the same number of points, closed with a lid at both ends."""
    n, count = len(rings[0]), len(rings)
    points = np.vstack([*rings, rings[0].mean(0)[None], rings[-1].mean(0)[None]])
    faces = []
    for r in range(count - 1):
        for i in range(n):
            a, b = r * n + i, r * n + (i + 1) % n
            faces += [(a, b, b + n), (a, b + n, a + n)]
    bottom, top = count * n, count * n + 1
    for i in range(n):
        faces += [(bottom, (i + 1) % n, i), (top, (count - 1) * n + i, (count - 1) * n + (i + 1) % n)]
    return points, np.array(faces)


def _circle(n, start=0.0):
    a = np.arange(n) * math.tau / n + start
    return np.stack([np.cos(a), np.sin(a)], 1)


def _prism(n, top, square=False):
    ring = np.array([[-.5, -.5], [.5, -.5], [.5, .5], [-.5, .5]]) if square else _circle(n, math.pi / n if n < 7 else 0) / 2
    return _rings([np.column_stack([ring * k, np.full(n, z)]) for k, z in ((1, -.5), (top, .5))])


def _sphere(n):
    ring, rows = _circle(n), max(4, n // 2)
    return _rings([np.column_stack([ring * math.sin(math.pi * r / rows) / 2, np.full(n, -math.cos(math.pi * r / rows) / 2)])
                   for r in range(rows + 1)])


def _torus(size, n):
    tube = size[2] / 2
    if tube * 2 >= min(size[0], size[1]) / 1.0001:
        raise ValueError("A torus has to be wider than it is thick")
    around, small = _circle(n), max(8, n // 2)
    section, points, faces = _circle(small), [], []
    for cx, cy in around:
        for r, z in section:
            points.append((cx * (size[0] / 2 - tube + r * tube), cy * (size[1] / 2 - tube + r * tube), z * tube))
    for i in range(n):
        for j in range(small):
            a, b = i * small + j, i * small + (j + 1) % small
            c, d = ((i + 1) % n) * small + j, ((i + 1) % n) * small + (j + 1) % small
            faces += [(a, c, d), (a, d, b)]
    return np.array(points), np.array(faces)


def _lathe(outline, n):
    """Turned around the z axis: a vase, a wheel, a chess piece. The outline is radius, height, ..."""
    if outline[:, 0].min() < 0:
        raise ValueError("A radius cannot be below 0")
    ring = _circle(n)
    return _rings([np.column_stack([ring * r, np.full(n, z)]) for r, z in outline])


def _extrude(outline):
    """A flat outline given a thickness, for signs, walls, letters and gears."""
    if np.allclose(outline[0], outline[-1]):
        outline = outline[:-1]
    x, y = outline[:, 0], outline[:, 1]
    if (x * np.roll(y, -1) - np.roll(x, -1) * y).sum() < 0:
        outline = outline[::-1]
    n, flat = len(outline), _triangles(outline)
    points = np.vstack([np.column_stack([outline, np.full(n, z)]) for z in (-.5, .5)])
    faces = [(c, b, a) for a, b, c in flat] + [(a + n, b + n, c + n) for a, b, c in flat]
    for i in range(n):
        j = (i + 1) % n
        faces += [(i, j, j + n), (i, j + n, i + n)]
    return points, np.array(faces)


def _triangles(outline):
    """Cut a flat outline (anticlockwise, not crossing itself) into triangles, ear by ear."""
    def cross(a, b, c):
        return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    # Does any side cut through another one?
    p, q = outline, np.roll(outline, -1, 0)
    side = lambda a, b, c: np.sign((b[..., 0] - a[..., 0]) * (c[..., 1] - a[..., 1]) - (b[..., 1] - a[..., 1]) * (c[..., 0] - a[..., 0]))
    a, b, c, d = p[:, None], q[:, None], p[None], q[None]
    if ((side(a, b, c) * side(a, b, d) < 0) & (side(c, d, a) * side(c, d, b) < 0)).any():
        raise ValueError("The outline crosses itself")
    left, found = list(range(len(outline))), []
    while len(left) > 3:
        for k in range(len(left)):
            i, j, m = left[k - 1], left[k], left[(k + 1) % len(left)]
            a, b, c = outline[i], outline[j], outline[m]
            turn = cross(a, b, c)
            if abs(turn) < 1e-12:  # on a straight line: nothing to cut
                left.pop(k)
                break
            if turn > 0 and not any(
                    cross(a, b, p) >= 0 and cross(b, c, p) >= 0 and cross(c, a, p) >= 0
                    for p in (outline[q] for q in left if q not in (i, j, m))
                    if not any(np.allclose(p, corner) for corner in (a, b, c))):
                found.append((i, j, m))
                left.pop(k)
                break
        else:
            raise ValueError("The outline crosses itself")
    return found + [tuple(left)]


# ---- The design ------------------------------------------------------------
class Design:
    def __init__(self, title, specs):
        self.title = " ".join(str(title).split())[:60] or "Design"
        if not 1 <= len(specs) <= MOST_PARTS:
            raise ValueError(f"A design has 1 to {MOST_PARTS} parts")
        self.specs, self.parts = specs, [Part(s) for s in specs]
        if sum(len(p.faces) for p in self.parts) > MOST_TRIANGLES:
            raise ValueError("That is too detailed. Use fewer parts or fewer sides")
        every = np.vstack([p.points for p in self.parts])
        self.low, self.high = every.min(0), every.max(0)
        if (self.high - self.low).max() <= 0:
            raise ValueError("The design has no size")

    @property
    def size(self):
        """'1.2 x 0.6 x 0.75 m'"""
        return " x ".join(f"{v:.3g}" for v in self.high - self.low) + " m"

    def text(self):
        return json.dumps({"title": self.title, "parts": self.specs}, separators=(",", ":"))

    # -- preview --
    def view(self, turn, w, h, background="#14151c", steps=False):
        """A shaded picture from `turn` degrees around. With `steps`, a list that adds the parts one by one."""
        k = 2  # drawn larger, then shrunk, for smooth edges
        width, height = w * k, h * k
        base = np.array([int(background[i:i + 2], 16) for i in (1, 3, 5)], dtype=np.float32)
        color = np.empty((height, width, 3), np.float32)
        color[:] = base
        depth = np.full((height, width), -np.inf, np.float32)
        a, tilt = math.radians(turn), math.radians(24)
        right = np.array([math.cos(a), math.sin(a), 0])
        away = np.array([-math.sin(a) * math.cos(tilt), math.cos(a) * math.cos(tilt), -math.sin(tilt)])
        up = np.cross(right, away)
        center = (self.low + self.high) / 2
        reach = np.linalg.norm(self.high - self.low) / 2
        flat = np.linalg.norm((self.high - self.low)[:2]) / 2
        tall = (self.high - self.low)[2] / 2 * math.cos(tilt) + flat * math.sin(tilt)
        zoom = min(width * .44 / max(flat, 1e-9), height * .44 / max(tall, 1e-9))
        far = 5 * reach  # a little perspective
        light = -right * .45 + up * .75 - away * .55
        light /= np.linalg.norm(light)
        shots, every = [], max(1, math.ceil(len(self.parts) / 12))
        for number, part in enumerate(self.parts, 1):
            p = part.points - center
            near = -(p @ away)
            grow = zoom * far / (far - near)
            sx, sy = width / 2 + (p @ right) * grow, height / 2 - (p @ up) * grow
            t = part.points[part.faces]
            normal = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
            normal /= np.linalg.norm(normal, axis=1)[:, None]
            bright = .38 + .62 * np.clip(normal @ light, 0, 1)
            paint = np.array([int(part.color[i:i + 2], 16) for i in (1, 3, 5)], dtype=np.float32)
            shade = np.clip(paint * bright[:, None] + 26 * np.clip(normal @ light, 0, 1)[:, None] ** 6, 0, 255)
            for (i, j, m), tone in zip(part.faces, shade):
                x0, x1, x2, y0, y1, y2 = sx[i], sx[j], sx[m], sy[i], sy[j], sy[m]
                area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
                if area >= -1e-9:  # seen from behind (y goes down on a screen)
                    continue
                left, end = max(0, int(min(x0, x1, x2))), min(width, int(max(x0, x1, x2)) + 2)
                top, bottom = max(0, int(min(y0, y1, y2))), min(height, int(max(y0, y1, y2)) + 2)
                if left >= end or top >= bottom:
                    continue
                gx, gy = np.arange(left, end) + .5, (np.arange(top, bottom) + .5)[:, None]
                u = ((x2 - x1) * (gy - y1) - (gx - x1) * (y2 - y1)) / area
                v = ((x0 - x2) * (gy - y2) - (gx - x2) * (y0 - y2)) / area
                q = 1 - u - v
                z = u * near[i] + v * near[j] + q * near[m]
                here = (u >= 0) & (v >= 0) & (q >= 0) & (z > depth[top:bottom, left:end])
                depth[top:bottom, left:end][here] = z[here]
                color[top:bottom, left:end][here] = tone
            if steps and (number % every == 0 or number == len(self.parts)):
                shots.append(self._picture(color, w, h))
        return shots if steps else self._picture(color, w, h)

    @staticmethod
    def _picture(color, w, h):
        return Image.fromarray(color.astype(np.uint8)).resize((w, h), Image.BOX)

    # -- files --
    def glb(self):
        """The design as the bytes of a .glb file (glTF 2.0)."""
        blob, views, accessors, meshes, materials, nodes = bytearray(), [], [], [], [], []

        def add(values, kind, target, limits=False):
            while len(blob) % 4:
                blob.append(0)
            data = values.tobytes()
            views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(data), "target": target})
            entry = {"bufferView": len(views) - 1, "componentType": 5126 if values.dtype == np.float32 else 5125,
                     "count": len(values), "type": kind}
            if limits:
                entry.update(min=values.min(0).tolist(), max=values.max(0).tolist())
            accessors.append(entry)
            blob.extend(data)
            return len(accessors) - 1
        ground = np.array([(self.low[0] + self.high[0]) / 2, (self.low[1] + self.high[1]) / 2, self.low[2]])
        for part in self.parts:
            points, normals, faces = _smooth(part.points - ground, part.faces)
            to_gltf = lambda v: np.stack([v[:, 0], v[:, 2], -v[:, 1]], 1).astype("<f4")  # there, y points up
            rgb = [int(part.color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            linear = [c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in rgb]
            materials.append({"name": part.name, "pbrMetallicRoughness": {
                "baseColorFactor": [*linear, 1], "metallicFactor": part.metal, "roughnessFactor": part.rough}})
            meshes.append({"name": part.name, "primitives": [{
                "attributes": {"POSITION": add(to_gltf(points), "VEC3", 34962, True),
                               "NORMAL": add(to_gltf(normals), "VEC3", 34962)},
                "indices": add(faces.reshape(-1).astype("<u4"), "SCALAR", 34963), "material": len(materials) - 1}]})
            nodes.append({"name": part.name, "mesh": len(meshes) - 1})
        nodes.append({"name": self.title, "children": list(range(len(nodes)))})
        while len(blob) % 4:
            blob.append(0)
        head = json.dumps({"asset": {"version": "2.0", "generator": "Ghost"}, "scene": 0,
                           "scenes": [{"nodes": [len(nodes) - 1]}], "nodes": nodes, "meshes": meshes,
                           "materials": materials, "accessors": accessors, "bufferViews": views,
                           "buffers": [{"byteLength": len(blob)}]}, separators=(",", ":")).encode()
        head += b" " * (-len(head) % 4)
        return (struct.pack("<4sII", b"glTF", 2, 28 + len(head) + len(blob))
                + struct.pack("<I4s", len(head), b"JSON") + head + struct.pack("<I4s", len(blob), b"BIN\0") + blob)

    def export(self, folder, formats, check):
        """Save under a new name; never over another file. Returns the paths."""
        formats = [f for f in ("glb", "blend") if f in formats]
        if not formats:
            raise ValueError("Choose glb, blend or both")
        blender = (settings.get("blender") or system.blender()) if "blend" in formats else None
        if "blend" in formats and not blender:
            if formats == ["blend"]:
                raise ValueError("A .blend file needs Blender (free, blender.org), and it is not on this computer")
            formats = ["glb"]
        os.makedirs(folder, exist_ok=True)
        plain = re.sub(r"[^\w .-]", "", self.title).strip(" .") or "Design"
        name, n = plain, 1
        while any(os.path.lexists(os.path.join(folder, f"{name}.{f}")) for f in ("glb", "blend")):
            n += 1
            name = f"{plain} {n}"
        paths = {f: os.path.join(folder, f"{name}.{f}") for f in formats}
        with tempfile.TemporaryDirectory() as scratch:
            source = os.path.join(scratch, "design.glb")
            with open(source, "wb") as f:
                f.write(self.glb())
            if "blend" in formats:
                script = os.path.join(scratch, "convert.py")
                with open(script, "w", encoding="utf-8") as f:
                    f.write(CONVERT)
                said = shell.program([blender, "--background", "--factory-startup", "--python-exit-code", "1",
                                      "--python", script, "--", source, paths["blend"]], 180, check)
                if not os.path.isfile(paths["blend"]):
                    raise OSError("Blender could not make the file: " + said[-300:])
        if "glb" in formats:
            with open(paths["glb"], "xb") as f:
                f.write(self.glb())
        return list(paths.values())


CONVERT = """
import sys, bpy
source, target = sys.argv[sys.argv.index("--") + 1:]
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=source)
bpy.context.scene.unit_settings.system = "METRIC"
bpy.ops.wm.save_as_mainfile(filepath=target, compress=True)
"""


def _smooth(points, faces, crease=35):
    """Split the points so that round parts look round and edges stay sharp. Returns points, normals, faces."""
    corners = points[faces]
    flat = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    unit = flat / np.linalg.norm(flat, axis=1)[:, None]
    # Points in the same place count as one, such as the ring of points at the pole of a ball.
    _, same = np.unique(np.round(points, 9), axis=0, return_inverse=True)
    touching = {}
    for f, face in enumerate(same.reshape(-1)[faces]):
        for p in face:
            touching.setdefault(int(p), []).append(f)
    limit, normals = math.cos(math.radians(crease)), np.empty((len(faces), 3, 3))
    for f, face in enumerate(same.reshape(-1)[faces]):
        for c, p in enumerate(face):
            near = np.array(touching[int(p)])
            total = flat[near[unit[near] @ unit[f] >= limit]].sum(0)
            normals[f, c] = total / np.linalg.norm(total)
    table = np.round(np.concatenate([corners.reshape(-1, 3), normals.reshape(-1, 3)], 1), 7)
    kept, where = np.unique(table, axis=0, return_inverse=True)
    normal = kept[:, 3:] / np.linalg.norm(kept[:, 3:], axis=1)[:, None]
    return kept[:, :3], normal, where.reshape(-1, 3)
