# SPDX-License-Identifier: GPL-3.0-or-later
"""Import geometry and placements from RaiderZ zone files."""
from collections import Counter, defaultdict
from pathlib import Path
import re
import struct
from xml.etree import ElementTree as ET

import bpy
import numpy as np
from bpy.props import BoolProperty, FloatProperty, IntProperty, StringProperty
from bpy_extras.anim_utils import action_get_channelbag_for_slot
from bpy_extras.io_utils import ImportHelper
from mathutils import Matrix, Vector

from .formats import read_clip, read_model, sibling
from .grass import build_grass_meshes
from .materials import MaterialLoader
from .particles import build_effect
from .rs_mesh import build_rs_meshes
from .scene_assets import build_asset, matrix, model_rest_pose
from .speedtree import billboard_data, billboard_mesh, load_tree_fbx, texture_path


def read_scene(path):
    xml = path.read_text(encoding="utf-8-sig")
    xml = re.sub(r"(?m)^[ \t]*<Umbra\b[^<>]*/>[ \t]*$", "", xml)
    scene = ET.fromstring(xml).find("SCENE")
    if scene is None:
        raise ValueError(f"{path.name}: missing SCENE")
    return scene


def values(node, key, default):
    return tuple(map(float, node.findtext(key, "").split())) or default


def placement(common, *, water=False):
    if common is None:
        return Matrix.Identity(4)
    forward = Vector(values(common, "DIRECTION", (0, 1, 0))).normalized()
    up = Vector(values(common, "UP", (0, 0, 1))).normalized()
    if water and not (forward.length or up.length):
        # Barren and Lost Island store world-aligned water meshes with both axes zeroed.
        forward = Vector((0, 1, 0))
        up = Vector((0, 0, 1))
    right = forward.cross(up).normalized()
    if not right.length:
        raise ValueError("invalid DIRECTION/UP")
    scale = values(common, "SCALE", (1, 1, 1))
    basis = (right * scale[0], forward * scale[1], right.cross(forward) * scale[2])
    matrix = Matrix(basis).transposed().to_4x4()
    matrix.translation = values(common, "POSITION", (0, 0, 0))
    return matrix


def terrain_mesh(path, width, height, size_x, size_y):
    data = path.read_bytes()
    expected = 128 + (width + 1) * (height + 1) * 4
    if data[:4] != b"DDS " or len(data) != expected:
        raise ValueError(f"{path.name}: unexpected DDS signature or size")
    header = tuple(struct.unpack_from("<I", data, i)[0] for i in (4, 12, 16, 76, 80, 84))
    if header != (124, height + 1, width + 1, 32, 4, 114):
        raise ValueError(f"{path.name}: unsupported DDS height encoding")
    heights = np.frombuffer(data, dtype="<f4", offset=128)
    if not np.isfinite(heights).all():
        raise ValueError(f"{path.name}: invalid heights")
    x, y = np.meshgrid(np.linspace(0, size_x, width + 1), np.linspace(0, size_y, height + 1))
    # DDS starts at the north edge, confirmed against Riode's field positions.
    height_rows = heights.reshape(height + 1, width + 1)[::-1]
    vertices = np.column_stack((x.ravel(), y.ravel(), height_rows.ravel()))
    stride = width + 1
    a = (np.arange(height)[:, None] * stride + np.arange(width)).ravel()
    faces = np.column_stack((a, a + 1, a + stride + 1, a + stride))
    mesh = bpy.data.meshes.new(path.stem)
    mesh.from_pydata(vertices.tolist(), [], faces.tolist(), shade_flat=False)
    uv = mesh.uv_layers.new(name="Terrain")
    loops = np.empty(len(mesh.loops), dtype=np.int32)
    mesh.loops.foreach_get("vertex_index", loops)
    coords = np.column_stack((vertices[loops, 0] / size_x, vertices[loops, 1] / size_y))
    uv.uv.foreach_set("vector", coords.astype(np.float32).ravel())
    mesh.update()
    return mesh


def mask_image(path, loader):
    data = path.read_bytes()
    if len(data) >= 128 and data[:4] == b"DDS ":
        height, width = struct.unpack_from("<II", data, 12)
        flags, _, bits = struct.unpack_from("<III", data, 80)
        if flags == 2 and bits == 8 and len(data) == 128 + width * height:
            gray = np.frombuffer(data, dtype=np.uint8, offset=128).reshape(height, width)[::-1]
            rgba = np.ones((height, width, 4), dtype=np.float32)
            rgba[:, :, :3] = gray[:, :, None] / 255
            image = bpy.data.images.new(path.name, width, height, alpha=False)
            image.colorspace_settings.name = "Non-Color"
            image.pixels.foreach_set(rgba.ravel())
            image.update()
            image.pack()
            return image, "Color"
    return loader.image(path, True), "Alpha"


def terrain_material(owner, prop, loader, size_x, size_y, issues):
    mat = bpy.data.materials.new(owner.stem + " terrain")
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    uv_node = nodes.new("ShaderNodeUVMap")
    uv_node.uv_map = "Terrain"
    uv = uv_node.outputs["UV"]
    shader = nodes.get("Principled BSDF")

    def texture(image, coords, label):
        node = nodes.new("ShaderNodeTexImage")
        node.image = image
        node.label = label
        links.new(coords, node.inputs["Vector"])
        return node

    def blend(previous, current, factor):
        node = nodes.new("ShaderNodeMixRGB")
        for socket, value in ((0, factor), (1, previous), (2, current)):
            if isinstance(value, tuple):
                node.inputs[socket].default_value = value
            else:
                links.new(value, node.inputs[socket])
        return node.outputs["Color"]

    color = None
    neutral = (0.5, 0.5, 1, 1)
    normal = neutral
    normal_loaded = False
    layers = prop.findall("LAYER/LAYERINFO")
    layers.sort(key=lambda layer: int(layer.get("index", 0)))
    for index, layer in enumerate(layers):
        tile = layer.findtext("TILEMAP", "").strip()
        try:
            tile_path = loader.find_texture(owner, tile)
            if not tile_path:
                raise ValueError(f"missing tile {tile}")
            image = loader.image(tile_path, False)
            period_x, period_y, _ = values(layer, "TILEUV/vec3", (500, 500, 1))
            if not period_x or not period_y:
                raise ValueError("zero TILEUV period")
            factor = None
            if index:
                mask = layer.findtext("ALPHAMAP", "").strip()
                mask_path = loader.find_texture(owner, mask)
                if not mask_path:
                    raise ValueError(f"missing mask {mask}")
                mask_data, channel = mask_image(mask_path, loader)
                mask_node = texture(mask_data, uv, mask)
                mask_node.extension = "EXTEND"
                factor = mask_node.outputs[channel]
        except (OSError, RuntimeError, ValueError) as exc:
            issues[f"Terrain layer {index}: {exc}"] += 1
            continue
        mapping = nodes.new("ShaderNodeVectorMath")
        mapping.operation = "MULTIPLY"
        mapping.inputs[1].default_value = (size_x / period_x, size_y / period_y, 1)
        links.new(uv, mapping.inputs[0])
        coords = mapping.outputs["Vector"]
        tile_node = texture(image, coords, tile)
        if factor is not None and layer.find("TILEMAP").get("type") != "specular":
            multiply = nodes.new("ShaderNodeMath")
            multiply.operation = "MULTIPLY"
            links.new(factor, multiply.inputs[0])
            links.new(tile_node.outputs["Alpha"], multiply.inputs[1])
            factor = multiply.outputs[0]
        tile_color = tile_node.outputs["Color"]
        color = blend(color, tile_color, factor) if factor is not None and color is not None else tile_color
        tile_normal = neutral
        normal_name = layer.findtext("NORMALMAP", "").strip()
        if normal_name:
            try:
                path = loader.find_texture(owner, normal_name)
                if not path:
                    raise ValueError(f"missing normal map {normal_name}")
                tile_normal = texture(loader.image(path, True), coords, normal_name).outputs["Color"]
                normal_loaded = True
            except (OSError, RuntimeError, ValueError) as exc:
                issues[f"Terrain layer {index}: {exc}"] += 1
        normal = blend(normal, tile_normal, factor) if factor is not None else tile_normal

    if color is None:
        base = prop.findtext("BASEMAP_NAME", "").strip()
        path = loader.find_texture(owner, base) if base else None
        if path:
            color = texture(loader.image(path, False), uv, base).outputs["Color"]
        else:
            issues["Terrain has no usable layers or baked texture"] += 1
    if color is not None:
        links.new(color, shader.inputs["Base Color"])
    if normal_loaded:
        node = nodes.new("ShaderNodeNormalMap")
        node.uv_map = "Terrain"
        links.new(normal, node.inputs["Color"])
        links.new(node.outputs["Normal"], shader.inputs["Normal"])
    return mat


class ZoneBuilder:
    def __init__(self, context, zone, root, scale, textures, markers, grass=True,
                 effects=True, tree_folder=None, sprite_limit=24):
        self.context = context
        self.unit_scale = scale
        self.scale = Matrix.Scale(scale, 4)
        self.loader = MaterialLoader(root, textures)
        self.markers = markers
        self.import_grass = grass
        self.import_effects = effects
        self.sprite_limit = sprite_limit
        self.effects = {}
        self.effect_errors = {}
        self.tree_folder = tree_folder
        self.resources = defaultdict(list)
        for folder, _, filenames in root.walk():
            for name in filenames:
                self.resources[name.casefold()].append(folder / name)
        self.collection = bpy.data.collections.new(zone.name.removesuffix(".zone.xml"))
        context.scene.collection.children.link(self.collection)
        self.collection["raiderz_zone"] = str(zone)
        self.groups = {}
        self.scenes = {}
        self.models = {}
        self.model_anchors = {}
        self.actor_animations = {}
        self.rs_models = {}
        self.issues = Counter()
        self.water_materials = {}
        self.trees = {}
        self.tree_meshes = {}
        self.tree_errors = {}
        self.tree_materials = {}

    def resolve(self, owner, name):
        path = Path(name.replace("\\", "/"))
        if not path.is_absolute():
            for candidate in (owner.parent / path, self.loader.asset_root / path, owner.parent / path.name):
                if candidate.is_file():
                    return candidate.resolve()
        candidates = self.resources[path.name.casefold()]
        if len(candidates) == 1:
            return candidates[0]
        if candidates and len(path.parts) > 1:
            suffix = tuple(part.casefold() for part in path.parts if part not in (".", ".."))
            matches = [p for p in candidates if tuple(part.casefold() for part in p.parts[-len(suffix):]) == suffix]
            if len(matches) == 1:
                return matches[0]
        reason = "ambiguous reference" if candidates else "missing reference"
        raise ValueError(f"{reason}: {name}")

    def add(self, name, data, transform, group, source):
        if group not in self.groups:
            self.groups[group] = bpy.data.collections.new(group)
            self.collection.children.link(self.groups[group])
        obj = bpy.data.objects.new(name, data)
        self.groups[group].objects.link(obj)
        obj.matrix_world = self.scale @ transform
        obj["raiderz_source"] = str(source)
        return obj

    def model(self, path, name, transform, group):
        water = group == "Water"
        key = (path, water)
        if key not in self.models:
            raw_nodes = read_model(path)
            self.model_anchors[path] = {name.casefold(): value for name, value in model_rest_pose(raw_nodes).items()}
            prototype, _, notes = build_asset(
                self.context, path.stem, path, raw_nodes, None, self.loader, static=True, water=water
            )
            parts = list(prototype.objects)
            self.models[key] = [(obj.name, obj.data, obj.matrix_world.copy()) for obj in parts]
            for obj in parts:
                bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.collections.remove(prototype)
            self.issues.update(notes)
        parts = self.models[key]
        return [
            self.add(name if len(parts) == 1 else f"{name} / {label}", mesh, transform @ local, group, path)
            for label, mesh, local in parts
        ]

    def animated_actor(self, path, name, transform):
        if path not in self.actor_animations:
            self.actor_animations[path] = None
            clip_path = sibling(path.with_suffix(".elu.ani")) or sibling(path.with_suffix(".ani"))
            if clip_path is None:
                self.issues[f"Actor animation unavailable: {path.name}"] += 1
            else:
                initial_collections = set(self.context.scene.collection.children)
                try:
                    raw_nodes = read_model(path)
                    self.model_anchors[path] = {
                        key.casefold(): value for key, value in model_rest_pose(raw_nodes).items()
                    }
                    prototype, _, notes = build_asset(
                        self.context, path.stem, path, raw_nodes, read_clip(clip_path), self.loader,
                        map_geometry=True,
                    )
                    self.retime_actions(prototype, start=0, loop=True)
                    self.context.scene.collection.children.unlink(prototype)
                    self.actor_animations[path] = (prototype, clip_path)
                    self.issues.update(notes)
                except (OSError, RuntimeError, ValueError) as error:
                    for collection in set(self.context.scene.collection.children) - initial_collections:
                        for obj in tuple(collection.objects):
                            bpy.data.objects.remove(obj, do_unlink=True)
                        bpy.data.collections.remove(collection)
                    self.issues[f"Actor animation {clip_path.name}: {error}"] += 1
        animated = self.actor_animations[path]
        if animated is None:
            return False
        prototype, clip_path = animated
        obj = self.add(name, None, transform, "Animated models", path)
        obj.instance_type = "COLLECTION"
        obj.instance_collection = prototype
        obj["raiderz_animation"] = str(clip_path)
        return True

    def static_geometry(self, path, name, transform):
        if path not in self.rs_models:
            warnings = []
            self.rs_models[path] = build_rs_meshes(path, self.loader, warnings)
            self.issues.update(warnings)
        for label, mode, mesh in self.rs_models[path]:
            obj = self.add(f"{name} / {label}", mesh, transform, "RS geometry", path)
            obj["raiderz_rs_group"] = mode

    def water(self, objects, prop):
        color = values(prop, "WATERCOLOR", (0.32, 0.54, 0.63))
        material = self.water_materials.get(color)
        if material is None:
            material = bpy.data.materials.new("RaiderZ Water")
            material.use_nodes = True
            shader = material.node_tree.nodes.get("Principled BSDF")
            shader.inputs["Base Color"].default_value = (*color[:3], 1)
            shader.inputs["Roughness"].default_value = 0.18
            shader.inputs["Transmission Weight"].default_value = 0.8
            shader.inputs["IOR"].default_value = 1.333
            self.water_materials[color] = material
        for obj in objects:
            if not obj.material_slots:
                obj.data.materials.append(None)
            for slot in obj.material_slots:
                slot.link = "OBJECT"
                slot.material = material
            obj["raiderz_definition"] = ET.tostring(prop, encoding="unicode")

    def sky(self, zone, brightness):
        env_path = zone.with_name(zone.name.removesuffix(".zone.xml") + ".zone.env.xml")
        if not env_path.is_file():
            return
        root = ET.parse(env_path).getroot()
        environment = root.find("./ENV[@name='default']")
        if environment is None:
            environment = root.find("./ENV")
        if environment is None:
            return
        presets = [preset for preset in environment.findall("ENVSET") if preset.find("SKYMESH") is not None]
        if not presets:
            return
        # Login3's character-creation reference has the cloudy backdrop.
        login = zone.name.casefold() == "login3.zone.xml"
        preferred_time = "night" if login else "daytime"
        preset = next(
            (p for p in presets if p.get("time") == preferred_time and p.get("weather") == "sunny"),
            presets[0],
        )
        for layer in preset.findall("SKYMESH"):
            source = layer.findtext("FILENAME", "").strip()
            if not source:
                continue
            try:
                path = self.resolve(env_path, source)
                objects = self.model(path, path.stem, Matrix.Identity(4), "Sky")
                tint = values(layer, "COLOR/vec4", (1, 1, 1, 1))
                if login:
                    # Grade the cloudy texture toward the character-creation reference.
                    tint = tuple(a * b for a, b in zip(tint, (0.10, 0.13, 0.21, 1)))
                for obj in objects:
                    obj["raiderz_sky_layer"] = ET.tostring(layer, encoding="unicode")
                    obj.visible_shadow = False
                    for slot in obj.material_slots:
                        if slot.material is None:
                            continue
                        material = slot.material.copy()
                        slot.link = "OBJECT"
                        slot.material = material
                        nodes, links = material.node_tree.nodes, material.node_tree.links
                        shader = nodes.get("Principled BSDF")
                        base = shader.inputs["Base Color"]
                        emission = shader.inputs["Emission Color"]
                        if base.is_linked:
                            mix = nodes.new("ShaderNodeMixRGB")
                            mix.blend_type = "MULTIPLY"
                            mix.inputs[0].default_value = 1
                            mix.inputs[2].default_value = (*tint[:3], 1)
                            links.new(base.links[0].from_socket, mix.inputs[1])
                            links.new(mix.outputs["Color"], emission)
                        else:
                            emission.default_value = (*[a * b for a, b in zip(base.default_value, tint[:3])], 1)
                        for link in list(base.links):
                            links.remove(link)
                        base.default_value = (0, 0, 0, 1)
                        specular = shader.inputs["Specular IOR Level"]
                        for link in list(specular.links):
                            links.remove(link)
                        specular.default_value = 0
                        shader.inputs["Emission Strength"].default_value = brightness
                        alpha = shader.inputs["Alpha"]
                        if tint[3] < 1:
                            if alpha.is_linked:
                                multiply = nodes.new("ShaderNodeMath")
                                multiply.operation = "MULTIPLY"
                                multiply.inputs[1].default_value = tint[3]
                                links.new(alpha.links[0].from_socket, multiply.inputs[0])
                                links.new(multiply.outputs[0], alpha)
                            else:
                                alpha.default_value *= tint[3]
            except (OSError, ValueError, RuntimeError, ET.ParseError) as exc:
                self.issues[f"Sky {source}: {exc}"] += 1
        if "Sky" in self.groups:
            self.groups["Sky"]["raiderz_preset"] = f"{preset.get('time', '')} / {preset.get('weather', '')}"
            self.issues["Sky uses a static environment preset"] += 1

    def login_camera(self, zone):
        if zone.name.casefold() != "login3.zone.xml":
            return
        # Position and direction from character_create.lua, EnterCharCreate.
        position = Vector((0, -300, 120))
        direction = Vector((0, 1, -0.1))
        transform = direction.to_track_quat("-Z", "Y").to_matrix().to_4x4()
        transform.translation = position
        camera = bpy.data.cameras.new("Login3 Character Creation")
        camera.lens = 35
        camera.clip_end = max(1000, 90000 * self.unit_scale)
        obj = self.add(camera.name, camera, transform, "Cameras", zone)
        obj.scale = (1, 1, 1)
        obj["raiderz_camera_source"] = "Data/Interface/character/character_create.lua"
        if self.context.scene.camera is None:
            self.context.scene.camera = obj
        self.issues["Login3 camera uses the client position and direction; lens approximated"] += 1

    def marker(self, node, name, source, transform, group="Pending resources"):
        if self.markers:
            obj = self.add(name, None, transform, group, source)
            obj.empty_display_size = 75
            obj["raiderz_type"] = node.tag
            obj["raiderz_definition"] = ET.tostring(node, encoding="unicode")

    def tree(self, owner, source, name, transform):
        path = self.resolve(owner, source)
        folders = (self.tree_folder, path.parent / "FBX", path.parent)
        fbx = next((directory / (path.stem + ".fbx") for directory in folders
                    if directory and (directory / (path.stem + ".fbx")).is_file()), None)
        if fbx and path not in self.tree_errors:
            if path not in self.tree_meshes:
                try:
                    meshes, missing = load_tree_fbx(self.context, path, fbx, self.loader, self.tree_materials)
                    self.tree_meshes[path] = meshes
                    for texture in missing:
                        self.issues[f"SpeedTree {path.name}: missing texture {texture}"] += 1
                except (OSError, ValueError, RuntimeError) as error:
                    self.tree_errors[path] = str(error)
                    self.issues[f"SpeedTree {path.name}: {error}"] += 1
            if path in self.tree_meshes:
                for mesh, local in self.tree_meshes[path]:
                    obj = self.add(name, mesh, transform @ local, "SpeedTree 3D", path)
                    obj["raiderz_representation"] = "SpeedTree runtime mesh"
                return
        if not self.loader.load_textures:
            return
        if path not in self.trees:
            atlas_name, height, views = billboard_data(path)
            atlas = texture_path(self.loader, path, atlas_name)
            if atlas is None:
                raise ValueError(f"missing SpeedTree atlas: {atlas_name}")
            self.trees[path] = billboard_mesh(path, atlas, height, views, self.loader, self.tree_materials)
        obj = self.add(name, self.trees[path], transform, "SpeedTree billboards", path)
        obj["raiderz_representation"] = "Crossed billboard"
        self.issues["SpeedTree rendered with original billboard atlas"] += 1

    def effect(self, owner, source, name, transform, node):
        filename = source if source.casefold().endswith(".xml") else source + ".effect.scene.xml"
        path = self.resolve(owner, filename)
        if path in self.effect_errors:
            raise ValueError(self.effect_errors[path])
        if path not in self.effects:
            render = self.context.scene.render
            try:
                self.effects[path] = build_effect(
                    path, self.loader, render.fps / render.fps_base, placement,
                    build_actor=self.effect_actor, build_light=self.effect_light, limit=self.sprite_limit,
                )
            except (OSError, ET.ParseError, ValueError, RuntimeError) as error:
                self.effect_errors[path] = str(error)
                raise
        collection, count, notes = self.effects[path]
        obj = self.add(name, None, transform, "Particle effects", path)
        obj.instance_type = "COLLECTION"
        obj.instance_collection = collection
        obj["raiderz_particle_sprites"] = count
        obj["raiderz_definition"] = ET.tostring(node, encoding="unicode")
        for note in notes:
            self.issues[f"Effect {source}: {note}"] += 1

    def effect_light(self, node, transform, collection):
        common = node.find("COMMON")
        name = common.get("name", "Particle light") if common is not None else "Particle light"
        light = self.light_data(node, name)
        obj = bpy.data.objects.new(name, light)
        collection.objects.link(obj)
        obj.matrix_world = transform

    def effect_actor(self, owner, node, transform, collection):
        source = node.findtext("PROPERTY/FILENAME", "").strip()
        if not source:
            raise ValueError("effect actor has no model filename")
        path = self.resolve(owner, source)
        model = read_model(path)
        if not any(part.PolygonTable for part in model):
            for part in model:
                locator = bpy.data.objects.new(part.NodeName, None)
                collection.objects.link(locator)
                locator.matrix_world = transform @ matrix(part.LocalMatrix)
                locator["raiderz_source"] = str(path)
            return
        clip_path = sibling(path.with_suffix(path.suffix + ".ani")) if node.find("PROPERTY/ANI") is not None else None
        clip = None
        if clip_path:
            try:
                clip = read_clip(clip_path)
            except (OSError, ValueError) as error:
                self.issues[f"Effect actor {source}: {error}"] += 1
        prototype, _, notes = build_asset(
            self.context, path.stem, path, model, clip, self.loader, static=clip is None
        )
        self.issues.update(notes)
        self.context.scene.collection.children.unlink(prototype)
        collection.children.link(prototype)
        pivot = bpy.data.objects.new(path.stem + " placement", None)
        prototype.objects.link(pivot)
        pivot.matrix_world = transform
        start = float(node.findtext("PROPERTY/STARTTIME", "0") or 0)
        loop = node.find("PROPERTY/LOOP") is not None
        for obj in tuple(prototype.objects):
            if obj != pivot and obj.parent is None:
                obj.parent = pivot
        self.retime_actions(prototype, start=start, loop=loop)

    def retime_actions(self, prototype, *, start, loop):
        fps = self.context.scene.render.fps / self.context.scene.render.fps_base
        for obj in prototype.objects:
            if obj.data is None:
                continue
            for block in (obj, getattr(obj.data, "shape_keys", None)):
                anim = getattr(block, "animation_data", None)
                if anim is None or anim.action is None:
                    continue
                bag = action_get_channelbag_for_slot(anim.action, anim.action_slot)
                if bag is None:
                    continue
                for curve in bag.fcurves:
                    for key in curve.keyframe_points:
                        for coordinate in (key.co, key.handle_left, key.handle_right):
                            coordinate.x = coordinate.x * fps / 30 + start * fps
                    curve.update()
                    if loop and len(curve.keyframe_points) > 1:
                        curve.modifiers.new("CYCLES")

    def light_data(self, node, name):
        kind = {"DIRLIGHT": "SUN", "LIGHT": "POINT", "SPOTLIGHT": "SPOT"}[node.tag]
        prop = node.find("PROPERTY")
        color = values(prop, "COLOR", values(prop, "DIFFUSE", (1, 1, 1)))
        power = float(prop.findtext("INTENSITY") or prop.findtext("POWER") or 1)
        distance = float(prop.findtext("ATTENUATIONEND") or 0) * self.unit_scale
        light = bpy.data.lights.new(name, kind)
        light.color = tuple(min(1, max(0, v)) for v in color[:3])
        light.energy = max(0, power) * (1 if kind == "SUN" else 100)
        if kind != "SUN" and distance > 0:
            light.use_custom_distance = True
            light.cutoff_distance = distance
        return light

    def light(self, node, name, transform, owner):
        light = self.light_data(node, name)
        # Blender lights point down local -Z. RaiderZ uses local +Y.
        basis = Matrix.Rotation(np.pi / 2, 4, "X")
        obj = self.add(name, light, transform @ basis, "Lights", owner)
        obj["raiderz_definition"] = ET.tostring(node, encoding="unicode")
        self.issues["Light photometry approximated"] += 1

    def terrain(self, owner, prop, transform):
        width, height = (int(prop.findtext(f"MAP_{n}/int", "0")) for n in ("WIDTH", "HEIGHT"))
        size_x, size_y, _ = values(prop, "MAP_SIZE/vec3", (0, 0, 0))
        if min(width, height, size_x, size_y) <= 0:
            raise ValueError("invalid terrain dimensions")
        source = self.resolve(owner, prop.findtext("MAP_NAME", "").strip())
        mesh = terrain_mesh(source, width, height, size_x, size_y)
        obj = self.add("Terrain", mesh, transform, "Terrain", source)
        obj["raiderz_definition"] = ET.tostring(prop, encoding="unicode")
        if self.loader.load_textures:
            mesh.materials.append(terrain_material(owner, prop, self.loader, size_x, size_y, self.issues))
        grass = prop.findtext("GRASS", "").strip()
        if grass and self.import_grass:
            warnings = []
            try:
                path = self.resolve(owner, grass)
                for blades, count in build_grass_meshes(path, self.loader, warnings):
                    grass_obj = self.add(blades.name, blades, transform, "Grass", path)
                    grass_obj["raiderz_grass_placements"] = count
                    self.issues["SpeedGrass placements rendered as static crossed cards"] += count
            except (OSError, ValueError, RuntimeError) as exc:
                self.issues[f"SpeedGrass {grass}: {exc}"] += 1
            self.issues.update(warnings)

    def scene(self, owner, parent, ancestors):
        if owner in ancestors:
            raise ValueError(f"recursive scene reference: {owner.name}")
        if owner not in self.scenes:
            self.scenes[owner] = read_scene(owner)
        self.nodes(self.scenes[owner], owner, parent, ancestors + (owner,))

    def nodes(self, nodes, owner, parent, ancestors, anchors=None):
        for node in nodes:
            transform = parent
            child_anchors = None
            common = node.find("COMMON")
            name = common.get("name", node.tag) if common is not None else node.tag
            source = (node.findtext("PROPERTY/FILENAME") or node.findtext("PROPERTY/MESHFILE") or "").strip()
            try:
                origin = parent
                target = node.findtext("CONTROLLERS/ACTORNODECONSTRAINTCONTROLLER/TARGET", "").strip()
                if target:
                    anchor = anchors.get(target.casefold()) if anchors is not None else None
                    if anchor is None:
                        self.issues[f"{owner.name}: actor attachment target unavailable: {target}"] += 1
                    else:
                        origin = anchor
                env_light = node.tag == "DIRLIGHT" and node.find("PROPERTY/ENV") is not None
                if env_light:
                    # This placeholder takes its direction from the game's environment.
                    transform = parent.copy()
                    if common is not None:
                        transform.translation = parent @ Vector(values(common, "POSITION", (0, 0, 0)))
                else:
                    transform = origin @ placement(common, water=node.tag == "WATERPLANE")
                if env_light:
                    self.marker(node, name, owner, transform, "Environment metadata")
                    self.issues["Environment-driven directional light retained as metadata"] += 1
                elif node.tag == "RTERRAIN":
                    self.terrain(owner, node.find("PROPERTY"), transform)
                elif node.tag in {"AMBIENTLIGHT", "OCCLUDER", "SUBLIGHT"}:
                    self.marker(node, name, owner, transform, "Environment metadata")
                    self.issues[f"{node.tag} volume retained as metadata"] += 1
                elif node.tag == "EFFECTINSTANCE" and source and self.loader.load_textures and self.import_effects:
                    self.effect(owner, source, name, transform, node)
                elif node.tag == "EFFECTINSTANCE" and not self.import_effects:
                    pass
                elif node.tag == "TREE" and source.casefold().endswith(".spt") and (self.loader.load_textures or self.tree_folder):
                    self.tree(owner, source, name, transform)
                elif node.tag in {"DIRLIGHT", "LIGHT", "SPOTLIGHT"} and node.find("PROPERTY") is not None:
                    self.light(node, name, transform, owner)
                elif node.tag == "STATICMESH" and source.casefold().endswith(".rs"):
                    self.static_geometry(self.resolve(owner, source), name, transform)
                elif source.casefold().endswith(".elu"):
                    water = node.tag == "WATERPLANE"
                    path = self.resolve(owner, source)
                    animated = (node.tag == "ACTOR" and node.find("PROPERTY/ANI") is not None
                                and self.animated_actor(path, name, transform))
                    if not animated:
                        objects = self.model(path, name, transform, "Water" if water else "Models")
                        if water:
                            self.water(objects, node.find("PROPERTY"))
                            self.issues["Water shader approximated"] += 1
                elif node.tag == "SCENEINSTANCE" and source.casefold().endswith(".xml"):
                    self.scene(self.resolve(owner, source), transform, ancestors)
                else:
                    self.marker(node, name, source, transform)
                    self.issues[f"{node.tag} pending" + (f": {source}" if source else "")] += 1
            except (OSError, ValueError, RuntimeError, ET.ParseError) as exc:
                self.issues[f"{owner.name} / {name}: {exc}"] += 1
                self.marker(node, name, source, transform)
            children = node.find("SCENE")
            if children is not None:
                if node.tag == "ACTOR" and source.casefold().endswith(".elu"):
                    try:
                        path = self.resolve(owner, source)
                        model_anchors = self.model_anchors.get(path, {})
                        child_anchors = {key: transform @ matrix for key, matrix in model_anchors.items()}
                    except ValueError:
                        pass  # The model failure is already present in the import report.
                self.nodes(children, owner, transform, ancestors, child_anchors if child_anchors is not None else anchors)


class RAIDERZMAP_OT_zone(bpy.types.Operator, ImportHelper):
    bl_idname = "import_scene.raiderz_map"
    bl_label = "Import RaiderZ Map"
    bl_options = {"UNDO"}
    filename_ext = ""
    filter_glob: StringProperty(default="*.zone.xml", options={"HIDDEN"})
    data_folder: StringProperty(name="RaiderZ Data Folder", subtype="DIR_PATH")
    unit_scale: FloatProperty(name="Unit Scale", default=0.01, min=0.000001)
    textures: BoolProperty(name="Load Textures", default=True)
    sky: BoolProperty(name="Import Sky", default=True)
    grass: BoolProperty(name="Import Grass", default=True, description="Create static cards from SpeedGrass placement data")
    effects: BoolProperty(name="Import Particle Effects", default=True, description="Animate supported particle emitters using their original textures")
    sprite_limit: IntProperty(name="Sprites per Emitter", default=24, min=1, max=256,
                              description="Maximum number of animated sprites per emitter, increase for denser effects")
    tree_folder: StringProperty(name="SpeedTree FBX Folder", subtype="DIR_PATH", description="Folder with meshes converted from the matching .spt files by Spt2Fbx")
    sky_brightness: FloatProperty(name="Sky Brightness", default=2.0, min=0.0, soft_max=5.0)
    markers: BoolProperty(name="Mark Pending Resources", default=True)

    def draw(self, context):
        for prop in ("data_folder", "unit_scale", "textures", "sky", "grass", "effects", "tree_folder", "markers"):
            self.layout.prop(self, prop)
        if self.sky and self.textures:
            self.layout.prop(self, "sky_brightness")
        if self.effects and self.textures:
            self.layout.prop(self, "sprite_limit")

    def execute(self, context):
        zone = Path(bpy.path.abspath(self.filepath)).resolve()
        folder = Path(bpy.path.abspath(self.data_folder)).resolve() if self.data_folder else None
        if folder is None:
            folder = next((p for p in zone.parents if p.name.casefold() == "data"), None)
        if folder is None or not folder.is_dir():
            self.report({"ERROR"}, "Select the extracted RaiderZ Data folder")
            return {"CANCELLED"}
        try:
            scene = read_scene(zone)
            trees = Path(bpy.path.abspath(self.tree_folder)).resolve() if self.tree_folder else None
            if trees and not trees.is_dir():
                raise ValueError(f"SpeedTree FBX folder does not exist: {trees}")
            builder = ZoneBuilder(context, zone, folder, self.unit_scale, self.textures,
                                  self.markers, self.grass, self.effects, trees, self.sprite_limit)
            builder.scenes[zone] = scene
            builder.scene(zone, Matrix.Identity(4), ())
            builder.login_camera(zone)
            if self.sky and self.textures:
                try:
                    builder.sky(zone, self.sky_brightness)
                except (OSError, ET.ParseError) as exc:
                    builder.issues[f"Sky environment: {exc}"] += 1
        except (OSError, ValueError, ET.ParseError) as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        counts = {name: len(group.objects) for name, group in builder.groups.items()}
        log = bpy.data.texts.new(f"{builder.collection.name} import report")
        issues = [f"{count} x {message}" for message, count in sorted(builder.issues.items())]
        log.write("\n".join([str(zone), str(counts), "", *issues]))
        builder.collection["raiderz_import_report"] = log.name
        self.report({"INFO"}, f"{sum(counts.values())} objects and markers; see {log.name}")
        return {"FINISHED"}
