# SPDX-License-Identifier: GPL-3.0-or-later
"""Read RaiderZ RS v8 static geometry and its material sidecar."""
from pathlib import Path
from struct import Struct

import bpy
import numpy as np

from .formats import sibling
from .materials import read_material_xml


class RSReader:
    UINT = Struct("<I")

    def __init__(self, path):
        self.data = memoryview(path.read_bytes())
        self.position = 0

    def take(self, size):
        start = self.position
        self.position += size
        if self.position > len(self.data):
            raise ValueError("truncated RS data")
        return self.data[start:self.position]

    def unpack(self, layout):
        return layout.unpack(self.take(layout.size))

    def count(self):
        return self.unpack(self.UINT)[0]

    def name(self):
        return self.take(self.count()).tobytes().decode("utf-8", errors="replace")

    def polygons(self, material, size, max_nodes, depth=0):
        self.take(24)  # Spatial tree bounding box.
        flag = self.take(1)[0]
        if max_nodes <= 0 or depth > 128 or flag not in (0, 1):
            raise ValueError("invalid RS spatial tree")
        nodes = 1
        parts = []
        if flag == 0:
            for _ in range(2):
                child, used = self.polygons(material, size, max_nodes - nodes, depth + 1)
                parts.extend(child)
                nodes += used
        count = self.count()
        records = np.frombuffer(self.take(count * 16), dtype="<u4").reshape(-1, 4)
        if count:
            sizes, offsets = records[:, 2:].astype(np.int64).T
            if np.any(records[:, 0].view("<i4") != material) or np.any(sizes < 3) or np.any(offsets + sizes > size):
                raise ValueError("invalid RS polygon record")
            parts.append(records[:, 2:])
        return parts, nodes

    def cells(self):
        if self.unpack(Struct("<II")) != (0xFACE5678, 8):
            raise ValueError("unsupported RS signature or version (expected RaiderZ RS v8)")
        for _ in range(self.count()):
            self.name()
            self.take(self.count() * 12 + 8)  # Portal positions and linked cells.
        for _ in range(self.count()):
            name = self.name()
            self.take(self.count() * 16)
            for _ in range(self.count()):
                self.take(self.count() * 12)
            for _ in range(self.count()):
                mode, node_count, face_count, vertex_count, triangle_indices = self.unpack(Struct("<5I"))
                vertices = np.frombuffer(self.take(vertex_count * 52), dtype="<f4").reshape(-1, 13)
                if not np.isfinite(vertices[:, :3]).all() or not np.isfinite(vertices[:, 9:]).all():
                    raise ValueError("non-finite RS positions or texture coordinates")
                start = faces = indices = nodes = 0
                sections = []
                for _ in range(self.count()):
                    material, lightmap, size = self.unpack(Struct("<iiI"))
                    if material < -1 or lightmap < -1 or start + size > vertex_count:
                        raise ValueError("invalid RS material section")
                    parts, used = self.polygons(material, size, node_count - nodes)
                    nodes += used
                    polygons = np.concatenate(parts) if parts else np.empty((0, 2), dtype=np.uint32)
                    lengths = polygons[:, 0]
                    order = np.argsort(polygons[:, 1])
                    expected = np.cumsum(lengths[order], dtype=np.int64) - lengths[order]
                    if not np.array_equal(polygons[order, 1], expected) or lengths.sum() != size:
                        raise ValueError("invalid RS polygon offsets")
                    if size:
                        sections.append((material, lightmap, polygons, vertices[start:start + size]))
                    start += size
                    faces += len(polygons)
                    indices += int((lengths - 2).sum()) * 3
                if (nodes, faces, start, indices) != (node_count, face_count, vertex_count, triangle_indices):
                    raise ValueError("RS section totals do not match the group header")
                yield name, mode, sections
        if self.position != len(self.data):
            raise ValueError("unexpected trailing RS data")


def lightmapped_material(path, material, lightmap, loader):
    image = loader.image(path, False)
    result = material.copy()
    result.name = f"{material.name} / {Path(lightmap).stem}"
    nodes = result.node_tree.nodes
    links = result.node_tree.links
    shader = next(node for node in nodes if node.type == "BSDF_PRINCIPLED")
    base = shader.inputs["Base Color"]
    uv = nodes.new("ShaderNodeUVMap")
    uv.uv_map = "Lightmap"
    texture = nodes.new("ShaderNodeTexImage")
    texture.label = "RaiderZ baked lightmap"
    texture.image = image
    texture.extension = "EXTEND"
    links.new(uv.outputs["UV"], texture.inputs["Vector"])
    mix = nodes.new("ShaderNodeMixRGB")
    mix.blend_type = "MULTIPLY"
    mix.inputs[0].default_value = 1
    if base.is_linked:
        links.new(base.links[0].from_socket, mix.inputs[1])
    else:
        mix.inputs[1].default_value = tuple(base.default_value)
    links.new(texture.outputs["Color"], mix.inputs[2])
    links.new(mix.outputs["Color"], base)
    return result


def build_rs_meshes(path, loader, warnings):
    cells = list(RSReader(path).cells())
    sidecar = sibling(path.with_suffix(".rs.xml"))
    lightmaps = []
    materials = []
    if sidecar:
        root = read_material_xml(sidecar)
        lightmaps = [node.get("name", "") for node in root.findall("LIGHTMAPS/LIGHTMAP")]
        materials = loader.load(path, warnings, root=root)
    else:
        warnings.append(f"RS material sidecar unavailable: {path.name}")

    meshes = []
    variants = {}
    for name, mode, sections in cells:
        if not sections:
            continue
        vertices, polygons, slots, slot_lookup = [], [], [], {}
        face_materials = []
        offset = 0
        for material_id, lightmap_id, faces, data in sections:
            key = (material_id, lightmap_id)
            if key not in slot_lookup:
                material = materials[material_id] if 0 <= material_id < len(materials) else None
                if material and loader.load_textures and lightmap_id >= 0:
                    if key not in variants:
                        image = lightmaps[lightmap_id] if lightmap_id < len(lightmaps) else ""
                        image_path = loader.find_texture(path, image) if image else None
                        if image_path:
                            try:
                                material = lightmapped_material(image_path, material, image, loader)
                            except (OSError, ValueError, RuntimeError) as exc:
                                warnings.append(f"RS lightmap {image}: {exc}")
                        else:
                            warnings.append(f"RS lightmap unavailable: {image or lightmap_id}")
                        variants[key] = material
                    material = variants[key]
                slot_lookup[key] = len(slots)
                slots.append(material)
            vertices.append(data)
            polygons.extend(range(offset + int(start), offset + int(start) + int(size)) for size, start in faces)
            face_materials.extend([slot_lookup[key]] * len(faces))
            offset += len(data)
        data = np.concatenate(vertices)
        label = f"{name} / RS {mode}"
        mesh = bpy.data.meshes.new(label)
        mesh.from_pydata(data[:, :3].tolist(), [], polygons, shade_flat=False)
        for material in slots:
            mesh.materials.append(material)
        mesh.polygons.foreach_set("material_index", np.asarray(face_materials, dtype=np.int32))
        corners = np.empty(len(mesh.loops), dtype=np.int32)
        mesh.loops.foreach_get("vertex_index", corners)
        for uv_name, start in (("UVMap", 9), ("Lightmap", 11)):
            uv = mesh.uv_layers.new(name=uv_name, do_init=False)
            coordinates = data[corners, start:start + 2].copy()
            coordinates[:, 1] = 1 - coordinates[:, 1]
            uv.uv.foreach_set("vector", coordinates.ravel())
        normals = data[:, 3:6].copy()
        invalid = ~np.isfinite(normals).all(axis=1)
        if invalid.any():
            normals[invalid] = 0  # A zero vector asks Blender to use its calculated normal.
            warnings.append(f"RS {name}: used calculated normals for {invalid.sum()} invalid source normals")
        mesh.normals_split_custom_set_from_vertices(normals.tolist())
        mesh.update()
        meshes.append((label, mode, mesh))
    if not meshes:
        raise ValueError("RS file contains no static geometry")
    return meshes
