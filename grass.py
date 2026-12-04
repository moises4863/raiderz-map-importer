# SPDX-License-Identifier: GPL-3.0-or-later
"""Import SpeedGrass placements as static crossed cards."""
from pathlib import Path
from struct import unpack_from

import bpy
import numpy as np

from .formats import sibling


PLACEMENT = np.dtype([
    ("position", "<f4", 3),
    ("size", "<f4"),
    ("species", "<u4"),
    ("colors", "<u4", 2),
    ("up", "<f4", 3),
])


def read_grass(path):
    data = path.read_bytes()
    if len(data) < 284 or data[:8] != b"GRS \x06\x00\x00\x00":
        raise ValueError("unsupported SpeedGrass signature or version (expected GRS v6)")
    count = unpack_from("<I", data, 280)[0]
    end = 284 + 276 * count
    if end + 4 > len(data):
        raise ValueError("truncated SpeedGrass species table")
    textures = {}
    for offset in range(284, end, 276):
        species = unpack_from("<I", data, offset)[0]
        raw_name = data[offset + 4:offset + 264].split(b"\0", 1)[0]
        textures[species] = raw_name.decode("utf-8", errors="replace")
    total = unpack_from("<I", data, end)[0]
    if len(data) != end + 4 + total * PLACEMENT.itemsize:
        raise ValueError("SpeedGrass placement count does not match file size")
    records = np.frombuffer(data, dtype=PLACEMENT, offset=end + 4)
    if set(np.unique(records["species"])) - textures.keys():
        raise ValueError("SpeedGrass placement references an unknown species")
    if any(not np.isfinite(records[field]).all() for field in ("position", "size", "up")):
        raise ValueError("non-finite SpeedGrass placement")
    return textures, records


def grass_material(path, texture_name, loader, warnings):
    label = Path(texture_name).stem
    material = bpy.data.materials.new(label)
    if not loader.load_textures:
        return material, 1.0
    source = sibling(loader.asset_root / "Texture" / "SpeedGrass" / texture_name)
    if not source:
        source = loader.find_texture(path, texture_name)
    if not source:
        warnings.append(f"SpeedGrass texture unavailable: {texture_name}")
        return material, 1.0
    try:
        image = loader.image(source, False)
        width, height = image.size
        if not width or not height:
            raise ValueError("empty texture")
    except (OSError, RuntimeError, ValueError) as exc:
        warnings.append(f"SpeedGrass texture {texture_name}: {exc}")
        return material, 1.0
    material.use_nodes = True
    nodes, links = material.node_tree.nodes, material.node_tree.links
    shader = next(node for node in nodes if node.type == "BSDF_PRINCIPLED")
    texture = nodes.new("ShaderNodeTexImage")
    texture.image = image
    texture.extension = "CLIP"
    links.new(texture.outputs["Color"], shader.inputs["Base Color"])
    links.new(texture.outputs["Alpha"], shader.inputs["Alpha"])
    shader.inputs["Specular IOR Level"].default_value = 0.0
    return material, height / width


def build_grass_meshes(path, loader, warnings):
    textures, records = read_grass(path)
    for species in np.unique(records["species"]):
        batch = records[records["species"] == species]
        material, aspect = grass_material(path, textures[species], loader, warnings)
        count = len(batch)
        half_width = np.abs(batch["size"])[:, None] * 0.5
        origin = batch["position"]
        up = batch["up"].copy()
        norm = np.linalg.norm(up, axis=1)
        up[norm < 1e-6] = (0, 0, 1)
        up /= np.linalg.norm(up, axis=1)[:, None]
        tangent = np.cross(up, (0, 1, 0)).astype(np.float32)
        vertical = np.linalg.norm(tangent, axis=1) < 1e-6
        tangent[vertical] = np.cross(up[vertical], (1, 0, 0))
        tangent /= np.linalg.norm(tangent, axis=1)[:, None]
        across = np.cross(up, tangent)
        tip = origin + up * half_width * (2 * aspect)
        vertices = np.empty((count, 8, 3), dtype=np.float32)
        for start, axis in ((0, tangent), (4, across)):
            wing = axis * half_width
            vertices[:, start:start + 4] = np.stack(
                (origin - wing, origin + wing, tip + wing, tip - wing), axis=1
            )
        indices = np.arange(count * 8, dtype=np.int32)
        mesh = bpy.data.meshes.new(f"Grass / {Path(textures[species]).stem}")
        mesh.vertices.add(len(indices))
        mesh.vertices.foreach_set("co", vertices.ravel())
        mesh.loops.add(len(indices))
        mesh.loops.foreach_set("vertex_index", indices)
        mesh.polygons.add(count * 2)
        mesh.polygons.foreach_set("loop_start", indices[::4].copy())
        mesh.polygons.foreach_set("loop_total", np.full(count * 2, 4, dtype=np.int32))
        mesh.update(calc_edges=True)
        uv = mesh.uv_layers.new(name="UVMap", do_init=False)
        coordinates = np.tile(np.array(((0, 0), (1, 0), (1, 1), (0, 1)) * 2, dtype=np.float32), (count, 1, 1))
        mirrored = batch["size"] < 0
        coordinates[mirrored, :, 0] = 1 - coordinates[mirrored, :, 0]
        uv.uv.foreach_set("vector", coordinates.ravel())
        mesh.materials.append(material)
        yield mesh, count
