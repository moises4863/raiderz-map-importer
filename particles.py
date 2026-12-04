# SPDX-License-Identifier: GPL-3.0-or-later
"""Animated Blender previews of RaiderZ's XML particle emitters."""
from math import cos, isfinite, radians, sin, tau
from random import Random
from xml.etree import ElementTree as ET

import bpy
from bpy_extras.anim_utils import action_get_channelbag_for_slot
from mathutils import Matrix, Vector


def scalar(node, key, default=0.0):
    value = node.findtext(key + "/*") or node.findtext(key)
    result = float(value) if value and value.strip() else default
    if not isfinite(result):
        raise ValueError(f"invalid particle value: {key}")
    return result


def vector(node, key, default):
    text = node.findtext(key + "/*") or node.findtext(key)
    result = tuple(map(float, text.split())) if text and text.strip() else default
    if len(result) != len(default) or not all(map(isfinite, result)):
        raise ValueError(f"invalid particle vector: {key}")
    return result


def particle_material(name, texture, loader, owner, fps):
    filename = texture.get("name", "").strip()
    source = loader.find_texture(owner, filename) if filename else None
    if not source and filename:
        source = loader.find_texture(owner, filename.rsplit(".", 1)[0] + ".dds")
    if not source:
        raise ValueError(f"missing particle texture: {filename or '(empty name)'}")
    image = loader.image(source, False)
    atlas = texture.find("UV_ANI")
    columns = int(max(1, scalar(atlas, "DIVIDE_X", 1))) if atlas is not None else 1
    rows = int(max(1, scalar(atlas, "DIVIDE_Y", 1))) if atlas is not None else 1
    if max(columns, rows) > 256:
        raise ValueError("invalid particle atlas grid")
    frames = int(min(columns * rows, max(1, scalar(atlas, "MAX_FRAME", columns * rows)))) if atlas is not None else 1
    delay = max(1 / fps, scalar(atlas, "DELAY", 1 / fps)) if atlas is not None else 1 / fps
    animated = frames > 1
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    material.surface_render_method = "BLENDED"
    nodes, links = material.node_tree.nodes, material.node_tree.links
    shader = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
    shader.inputs["Base Color"].default_value = (0, 0, 0, 1)
    shader.inputs["Specular IOR Level"].default_value = 0
    additive = (texture.find("BLENDMODE_ADD") is not None
                or texture.findtext("DSTBLEND", "").strip().upper() == "ONE")
    shader.inputs["Emission Strength"].default_value = 1 + max(0, scalar(texture, "SELFILLUMINATIONSCALE"))
    sprite = nodes.new("ShaderNodeTexImage")
    sprite.image = image
    sprite.extension = "CLIP"
    if animated:
        uv = nodes.new("ShaderNodeTexCoord")
        uv_scale = nodes.new("ShaderNodeVectorMath")
        uv_scale.operation = "MULTIPLY"
        uv_scale.inputs[1].default_value = (1 / columns, 1 / rows, 1)
        links.new(uv.outputs["UV"], uv_scale.inputs[0])
        offset = nodes.new("ShaderNodeVectorMath")
        offset.operation = "ADD"
        links.new(uv_scale.outputs["Vector"], offset.inputs[0])
        step = f"(floor(max(0,frame-1)/{delay * fps:.9g})%{frames})"
        for index, expression in enumerate((f"({step}%{columns})/{columns}", f"1-(floor({step}/{columns})+1)/{rows}")):
            driver = offset.inputs[1].driver_add("default_value", index).driver
            driver.expression = expression
        links.new(offset.outputs["Vector"], sprite.inputs["Vector"])
    info = nodes.new("ShaderNodeObjectInfo")
    tint = nodes.new("ShaderNodeMixRGB")
    tint.blend_type = "MULTIPLY"
    tint.inputs[0].default_value = 1
    links.new(sprite.outputs["Color"], tint.inputs[1])
    links.new(info.outputs["Color"], tint.inputs[2])
    links.new(tint.outputs["Color"], shader.inputs["Emission Color"])
    alpha = nodes.new("ShaderNodeMath")
    alpha.operation = "MULTIPLY"
    links.new(sprite.outputs["Alpha"], alpha.inputs[0])
    links.new(info.outputs["Alpha"], alpha.inputs[1])
    if additive:
        strength = nodes.new("ShaderNodeMath")
        strength.operation = "MULTIPLY"
        links.new(tint.outputs["Color"], strength.inputs[0])
        links.new(alpha.outputs[0], strength.inputs[1])
        alpha = strength
    links.new(alpha.outputs[0], shader.inputs["Alpha"])
    return material, animated


def sprite_mesh(name, material, texture, horizontal, animated):
    left, top, right, bottom = (0, 0, 1, 1) if animated else vector(texture, "TEXUV", (0, 0, 1, 1))
    u, v = vector(texture, "TEXUVPIVOT", (0.5, 0.5))
    quad = ((-u, v - 1), (1 - u, v - 1), (1 - u, v), (-u, v))
    if horizontal:
        vertices = [(x, y, 0) for x, y in quad]
    else:
        vertices = [(x, 0, y) for x, y in quad] + [(0, x, y) for x, y in quad]
    faces = [(0, 1, 2, 3)] if horizontal else [(0, 1, 2, 3), (4, 5, 6, 7)]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    uv = mesh.uv_layers.new()
    coords = ((left, 1 - bottom), (right, 1 - bottom), (right, 1 - top), (left, 1 - top))
    for loop, coordinate in zip(uv.uv, coords * len(faces)):
        loop.vector = coordinate
    mesh.materials.append(material)
    return mesh


def bake_emitter(node, parent, transform, collection, loader, owner, fps, rng, limit):
    prop = node.find("PROPERTY")
    if prop is None:
        raise ValueError("particle emitter has no properties")
    texture = prop.find("TEXTURE")
    keys = prop.findall("PARTICLE/PARTICLEVARIABLE") or prop.findall(".//PARTICLEVARIABLE")
    emission_keys = prop.findall("EMITTERVAR/EMITTERVARIABLE")
    if texture is None or not keys or not emission_keys:
        raise ValueError("particle emitter has no sprite, emission or life curve")
    emission = emission_keys[0]
    kind = prop.get("type", "").upper()
    if kind not in {"SPHERE", "RING", "BOX", "CONE", "POINT", "CYLINDER"}:
        raise ValueError(f"unsupported particle emitter type: {kind}")
    label = prop.get("name") or "RaiderZ emitter"
    start = float(prop.get("starttime", "0"))
    life = max(1 / fps, scalar(prop, "ATTRIBUTE/LIFE", 1))
    minimum = max(1 / fps, scalar(prop, "ATTRIBUTE/MINLIFE", life))
    maximum = max(minimum, scalar(prop, "ATTRIBUTE/MAXLIFE", minimum))
    looping = scalar(prop, "ATTRIBUTE/LOOPING", 1) != 0
    requested = int(max(scalar(key, "AMOUNT", 1) for key in emission_keys))
    amount = min(limit, max(0, requested))
    if not amount:
        return 0, requested
    raw_spread = vector(emission, "RANGE", (0, 0, 0))
    launch_min = scalar(emission, "MINVELOCITY")
    launch_max = scalar(emission, "MAXVELOCITY", launch_min)
    angle_limit = radians(abs(scalar(emission, "ANGLE")))
    spawn = (parent @ Vector(vector(emission, "POSITION", (0, 0, 0)))
             if emission.find("POSITION") is not None else transform.translation)
    mode = prop.findtext("ATTRIBUTE/BILLBOARDTYPE", "").strip().upper()
    horizontal = mode in {"GROUND", "HORIZONTAL", "Z_AXIS"}
    samples = {}
    for key in keys:
        moment = min(1, max(0, scalar(key, "EVENTTIME")))
        color = tuple(min(1, max(0, scalar(key, "COLOR" + c, 1))) for c in ("RED", "GREEN", "BLUE", "ALPHA"))
        size = (max(0.01, abs(scalar(key, "SCALEX", 50))), max(0.01, abs(scalar(key, "SCALEY", 50))))
        samples[moment] = (color, size, Vector(vector(key, "VELOCITY", (0, 0, 0))), scalar(key, "GRATE"))
    points = sorted(samples.items())
    if points[0][0] > 0:
        points.insert(0, (0.0, points[0][1]))
    if points[-1][0] < 1:
        points.append((1.0, points[-1][1]))
    material, animated = particle_material(label, texture, loader, owner, fps)
    mesh = sprite_mesh(label, material, texture, horizontal, animated)
    for index in range(amount):
        duration = rng.uniform(minimum, maximum)
        phase = duration * index / amount
        frame_start = 1 + (start + phase - (duration if looping else 0)) * fps
        position = spawn.copy()
        jitter = Vector(rng.uniform(-abs(x), abs(x)) * 0.5 for x in raw_spread)
        if kind == "RING":
            angle = rng.uniform(0, tau)
            jitter.x, jitter.y = cos(angle) * raw_spread[0] * 0.5, sin(angle) * raw_spread[1] * 0.5
        position += transform.to_3x3() @ jitter
        tilt, azimuth = rng.uniform(0, angle_limit), rng.uniform(0, tau)
        launch = Vector((sin(tilt) * cos(azimuth), cos(tilt), sin(tilt) * sin(azimuth)))
        launch *= rng.uniform(launch_min, launch_max)
        obj = bpy.data.objects.new(label, mesh)
        collection.objects.link(obj)
        obj.visible_shadow = False
        _, rotation, source_scale = transform.decompose()
        obj.rotation_euler = rotation.to_euler()
        previous = 0.0
        velocity = points[0][1][2]
        gravity_velocity = 0.0
        for moment, (color, size, speed, gravity) in points:
            elapsed = (moment - previous) * duration
            position += transform.to_3x3() @ (((velocity + speed) * 0.5 + launch) * elapsed)
            position.z += gravity_velocity * elapsed - gravity * elapsed * elapsed * 0.5
            gravity_velocity -= gravity * elapsed
            previous, velocity = moment, speed
            obj.location = position
            obj.scale = (size[0] * source_scale.x,
                         (size[1] if horizontal else size[0]) * source_scale.y,
                         size[1] * source_scale.z)
            obj.color = color
            frame = frame_start + moment * duration * fps
            for field in ("location", "scale", "color"):
                obj.keyframe_insert(data_path=field, frame=frame)
        animation = obj.animation_data
        curves = action_get_channelbag_for_slot(animation.action, animation.action_slot).fcurves
        for curve in curves:
            for key in curve.keyframe_points:
                key.interpolation = "LINEAR"
            if looping:
                curve.modifiers.new("CYCLES")
            elif curve.data_path == "color" and curve.array_index == 3:
                curve.keyframe_points.insert(frame_start - 0.01, 0, options={"FAST"})
                curve.keyframe_points.insert(frame_start + duration * fps + 0.01, 0, options={"FAST"})
                curve.update()
    return amount, requested


def build_effect(path, loader, fps, placement, *, build_actor=None, build_light=None, limit=24):
    root = ET.parse(path).getroot()
    top = root.find("SCENE")
    if top is None:
        raise ValueError("particle XML has no scene")
    collection = bpy.data.collections.new(path.name.split(".")[0] + " particles")
    collection["raiderz_effect_source"] = str(path)
    notes = []
    rng = Random(path.name.casefold())
    count = 0
    actors = 0

    def walk(scene, parent):
        nonlocal count, actors
        for node in scene:
            try:
                transform = parent @ placement(node.find("COMMON"))
                if node.tag == "REMITTER":
                    amount, requested = bake_emitter(node, parent, transform, collection, loader, path, fps, rng, limit)
                    count += amount
                    if amount < requested:
                        notes.append(f"sprite limit reached ({amount}/{requested})")
                elif node.tag == "EFFECTACTOR" and build_actor is not None:
                    build_actor(path, node, transform, collection)
                    actors += 1
                elif node.tag == "LIGHT" and build_light is not None:
                    build_light(node, transform, collection)
                    actors += 1
                elif node.tag != "EFFECT":
                    notes.append(f"unsupported effect component: {node.tag}")
            except (OSError, RuntimeError, ValueError) as error:
                notes.append(str(error))
                transform = parent
            children = node.find("SCENE")
            if children is not None:
                walk(children, transform)

    walk(top, Matrix.Identity(4))
    if not count and not actors:
        for obj in tuple(collection.objects):
            bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.collections.remove(collection)
        raise ValueError("; ".join(dict.fromkeys(notes)) or "no supported particle emitters")
    return collection, count, tuple(dict.fromkeys(notes))
