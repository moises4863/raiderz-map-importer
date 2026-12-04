# SPDX-License-Identifier: GPL-3.0-or-later
"""Legacy SpeedTree billboard meshes for RaiderZ map placements."""

import math
import re
import struct
from collections import defaultdict
from random import Random

import bpy
from mathutils import Matrix, Vector


TEXTURE_NAME = re.compile(rb"([A-Za-z0-9_. -]+\.(?:dds|tga|png|bmp))", re.I)


def tree_textures(path):
    data = path.read_bytes()
    names = [match[0].decode("ascii") for match in TEXTURE_NAME.finditer(data)]
    branch = names[0] if names else None
    composite = next((n for n in reversed(names) if re.search(r"_diffuse\.(?:tga\.)?(?:dds|tga|png|bmp)$", n, re.I)), None)
    return branch, composite


def texture_path(loader, owner, name):
    if not name:
        return None
    stem = name.rsplit(".", 1)[0]
    return loader.find_texture(owner, name) or loader.find_texture(owner, stem + ".dds")


def orient_leaf_cards(mesh, slots, seed):
    # The legacy converter bakes camera-facing cards against one fixed camera.
    # Turn each independent quad in place so the baked crown reads from every side.
    by_vertex = defaultdict(list)
    pending = {}
    for polygon in mesh.polygons:
        if polygon.material_index in slots and len(polygon.vertices) in (3, 4):
            pending[polygon.index] = polygon
            for index in polygon.vertices:
                by_vertex[index].append(polygon.index)
    if not pending:
        return
    normals = [normal.vector.copy() for normal in mesh.corner_normals]
    rng = Random(seed)
    while pending:
        _, first = pending.popitem()
        faces = [first]
        vertices = set(first.vertices)
        for face in faces:
            for index in face.vertices:
                for adjacent in by_vertex[index]:
                    other = pending.pop(adjacent, None)
                    if other is not None:
                        faces.append(other)
                        vertices.update(other.vertices)
        if len(vertices) != 4 or len(faces) > 2:
            continue
        center = sum((mesh.vertices[index].co for index in vertices), Vector()) / 4
        turn = Matrix.Rotation(rng.uniform(0, math.tau), 3, "Z")
        for index in vertices:
            vertex = mesh.vertices[index]
            vertex.co = center + turn @ (vertex.co - center)
        for face in faces:
            for index in face.loop_indices:
                normals[index] = turn @ normals[index]
    mesh.update()
    mesh.normals_split_custom_set(normals)


def load_tree_fbx(context, path, fbx, loader, materials):
    previous_objects = set(bpy.data.objects)
    previous_materials = set(bpy.data.materials)
    selected = list(context.selected_objects)
    active = context.view_layer.objects.active
    output = []
    try:
        result = bpy.ops.import_scene.fbx(filepath=str(fbx), use_anim=False, use_image_search=False)
        if result != {"FINISHED"}:
            raise ValueError(f"could not import converted SpeedTree {fbx.name}")
        branch, composite = tree_textures(path)
        used_textures = set()
        for obj in set(bpy.data.objects) - previous_objects:
            if obj.type != "MESH" or not obj.data.polygons:
                continue
            mesh = obj.data
            assigned = {polygon.material_index for polygon in mesh.polygons}
            leaves = {index for index, mat in enumerate(mesh.materials)
                      if mat and mat.name.split(".", 1)[0] == "LeafMAT"}
            orient_leaf_cards(mesh, leaves, path.name.casefold())
            for index, original in enumerate(mesh.materials):
                foliage = original is not None and not original.name.casefold().startswith("branchmat")
                name = composite if foliage else branch
                if loader.load_textures and index in assigned:
                    used_textures.add(name)
                if not loader.load_textures or index not in assigned:
                    mesh.materials[index] = None
                    continue
                source = texture_path(loader, path, name)
                key = (source, foliage)
                if key not in materials:
                    material = bpy.data.materials.new(name or "SpeedTree")
                    material.use_nodes = True
                    shader = next(n for n in material.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
                    shader.inputs["Base Color"].default_value = (0.23, 0.31, 0.13, 1) if foliage else (0.22, 0.15, 0.08, 1)
                    shader.inputs["Roughness"].default_value = 0.86
                    if source:
                        nodes, links = material.node_tree.nodes, material.node_tree.links
                        image = nodes.new("ShaderNodeTexImage")
                        image.image = loader.image(source, False)
                        links.new(image.outputs["Color"], shader.inputs["Base Color"])
                        if foliage:
                            links.new(image.outputs["Alpha"], shader.inputs["Alpha"])
                    materials[key] = material
                mesh.materials[index] = materials[key]
            # Spt2Fbx writes centimeters. ZoneBuilder already applies the game-unit scale.
            location, rotation, scale = obj.matrix_world.decompose()
            local = Matrix.LocRotScale(location * 100, rotation, scale * 100)
            output.append((mesh, local))
        if not output:
            raise ValueError(f"converted SpeedTree has no mesh: {fbx.name}")
        missing = [name or "(unnamed texture)" for name in used_textures if not texture_path(loader, path, name)]
        return output, missing
    finally:
        for obj in set(bpy.data.objects) - previous_objects:
            bpy.data.objects.remove(obj, do_unlink=True)
        for material in set(bpy.data.materials) - previous_materials:
            if not material.users:
                bpy.data.materials.remove(material)
        for obj in selected:
            obj.select_set(True)
        context.view_layer.objects.active = active


def billboard_data(path):
    data = path.read_bytes()
    if not data.startswith(struct.pack("<II", 1000, 12) + b"__IdvSpt_02_"):
        raise ValueError(f"{path.name}: unsupported SpeedTree header")
    atlas_match = re.search(rb"([A-Za-z0-9_. -]+_Diffuse_Billboards\.(?:tga|dds|png))", data, re.I)
    if atlas_match is None:
        raise ValueError(f"{path.name}: no diffuse billboard atlas")

    # The vertical-view table is framed by tags 10003 and 10004.
    quads = None
    for match in re.finditer(re.escape(struct.pack("<I", 10003)), data):
        start = match.end()
        if start + 4 > len(data):
            continue
        count = struct.unpack_from("<I", data, start)[0]
        start += 4
        end = start + count * 32
        if not 2 <= count <= 32 or data[end:end + 4] != struct.pack("<I", 10004):
            continue
        views = list(struct.iter_unpack("<8f", data[start:end]))
        if all(
            all(0 <= v <= 1 for v in view)
            and len(set(view[::2])) == len(set(view[1::2])) == 2
            and len(set(zip(view[::2], view[1::2]))) == 4
            for view in views
        ):
            quads = views
            break
    if quads is None:
        raise ValueError(f"{path.name}: invalid vertical billboard UV table")

    # Read the legacy size value from the main tree parameters.
    size_tag = data.find(struct.pack("<I", 2006), 20, 512)
    if size_tag < 0:
        raise ValueError(f"{path.name}: missing billboard size")
    height = struct.unpack_from("<f", data, size_tag + 4)[0]
    if not math.isfinite(height) or not 0 < height < 10000:
        raise ValueError(f"{path.name}: invalid billboard size")
    return atlas_match[1].decode("ascii"), height, quads


def billboard_mesh(path, atlas, height, views, loader, materials):
    image = loader.image(atlas, False)
    atlas_width, atlas_height = image.size
    material = materials.get(atlas)
    if material is None:
        material = bpy.data.materials.new(atlas.stem)
        material.use_nodes = True
        nodes = material.node_tree.nodes
        links = material.node_tree.links
        shader = nodes.get("Principled BSDF")
        tex = nodes.new("ShaderNodeTexImage")
        tex.image = image
        tex.extension = "CLIP"
        links.new(tex.outputs["Color"], shader.inputs["Base Color"])
        links.new(tex.outputs["Alpha"], shader.inputs["Alpha"])
        shader.inputs["Roughness"].default_value = 0.85
        materials[atlas] = material

    vertices, uv = [], []
    for axis, view in enumerate(views[:2]):
        left, right = sorted(set(view[::2]))
        bottom, top = sorted(set(view[1::2]))
        half_width = height * (right - left) * atlas_width / ((top - bottom) * atlas_height) / 2
        side = (-half_width, half_width)
        vertices.extend((x, 0, z) if axis == 0 else (0, x, z) for z in (0, height) for x in side)
        # Inset half a texel to avoid sampling the neighboring species/views.
        left += 0.5 / atlas_width
        right -= 0.5 / atlas_width
        bottom += 0.5 / atlas_height
        top -= 0.5 / atlas_height
        uv.extend(((left, bottom), (right, bottom), (right, top), (left, top)))
    mesh = bpy.data.meshes.new(path.stem)
    mesh.from_pydata(vertices, [], [(0, 1, 3, 2), (4, 5, 7, 6)])
    layer = mesh.uv_layers.new(name="Billboard")
    for corner, coord in zip(layer.uv, uv):
        corner.vector = coord
    mesh.materials.append(material)
    mesh.update()
    return mesh
