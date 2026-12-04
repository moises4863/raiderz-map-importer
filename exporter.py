# SPDX-License-Identifier: GPL-3.0-or-later
"""Export one asset with Blender's FBX exporter and preserve RaiderZ visibility data."""
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4
import json

import bpy
import numpy as np


def find_asset(obj):
    return next((collection for collection in obj.users_collection if collection.get("raiderz_asset")), None) if obj else None


def related_selection(context):
    objects = set(context.selected_objects)
    for obj in tuple(objects):
        if obj.parent and obj.parent.type == "ARMATURE":
            objects.add(obj.parent)
        for modifier in obj.modifiers:
            if modifier.type == "ARMATURE" and modifier.object:
                objects.add(modifier.object)
    for obj in context.view_layer.objects:
        if obj.type == "MESH" and any(
            modifier.type == "ARMATURE" and modifier.object in objects for modifier in obj.modifiers
        ):
            objects.add(obj)
    return [obj for obj in context.view_layer.objects if obj in objects]


def animated_range(objects, collection, scene):
    actions = {}
    for obj in objects:
        owners = [obj]
        if obj.type == "MESH" and obj.data.shape_keys:
            owners.append(obj.data.shape_keys)
        for owner in owners:
            anim = owner.animation_data
            if not anim:
                continue
            if anim.action:
                actions[anim.action] = tuple(anim.action.frame_range)
            for track in anim.nla_tracks:
                if not track.mute:
                    for strip in track.strips:
                        actions[strip] = (strip.frame_start, strip.frame_end)
    if actions:
        return int(np.floor(min(r[0] for r in actions.values()))), int(np.ceil(max(r[1] for r in actions.values())))
    if collection is not None and collection.get("raiderz_animated"):
        return 0, int(collection.get("raiderz_frame_end", 0))
    return scene.frame_start, scene.frame_end


@contextmanager
def preserve_context(context):
    scene = context.scene
    state = (scene.frame_start, scene.frame_end, scene.frame_current, scene.frame_subframe,
             scene.render.fps, scene.render.fps_base)
    active = context.view_layer.objects.active
    selected = tuple(context.selected_objects)
    try:
        yield
    finally:
        scene.frame_start, scene.frame_end, frame, subframe, scene.render.fps, scene.render.fps_base = state
        scene.frame_set(frame, subframe=subframe)
        for obj in tuple(context.selected_objects):
            obj.select_set(False)
        for obj in selected:
            if context.view_layer.objects.get(obj.name) == obj:
                obj.select_set(True)
        if active is None or context.view_layer.objects.get(active.name) == active:
            context.view_layer.objects.active = active


@contextmanager
def preserve_visibility(objects):
    visibility = {}
    for obj in objects:
        if obj.get("raiderz_visibility"):
            visibility[(False, obj.name)] = json.loads(obj["raiderz_visibility"])
        if obj.type == "ARMATURE":
            for bone in obj.pose.bones:
                if bone.get("raiderz_visibility"):
                    visibility[(True, bone.name)] = json.loads(bone["raiderz_visibility"])
    if not visibility:
        yield
        return
    from io_scene_fbx import export_fbx_bin as fbx

    original = fbx.fbx_animations_do

    def bake(scene_data, ref_id, first, last, start_zero, objects=None, force_keep=False):
        result = original(scene_data, ref_id, first, last, start_zero, objects, force_keep)
        if result is None:
            return result
        stack, animations, _, _, _, _ = result
        rate = scene_data.scene.render.fps / scene_data.scene.render.fps_base
        for obj in scene_data.objects:
            data = visibility.get((obj.is_bone, obj.name))
            if data is None:
                continue
            samples = dict(data["keys"])
            samples.setdefault(int(first * 160), data["base"])
            samples.setdefault(int(last * 160), samples[max(samples)])
            ticks = sorted(samples)
            keys = np.array([round((t / 160 - (first if start_zero else 0)) / rate * fbx.FBX_KTIME)
                             for t in ticks], dtype=np.int64)
            values = np.array([samples[t] for t in ticks], dtype=np.float32)
            node_key = f"{obj.key}|{stack}|Visibility"
            curves = {"d|Visibility": (node_key + "|value", float(values[0]), (keys, values), True)}
            animations.setdefault(obj.key, ("visibility", {}))[1]["Visibility"] = (node_key, curves, "Visibility")
        return result

    fbx.fbx_animations_do = bake
    try:
        yield
    finally:
        fbx.fbx_animations_do = original


def export_fbx(context, destination, objects, collection=None, include_animation=True, embed_textures=True):
    destination = Path(destination)
    if not objects:
        raise ValueError("Select a RaiderZ asset or Blender objects to export")
    if not hasattr(bpy.ops.export_scene, "fbx"):
        raise RuntimeError("Enable Blender's FBX exporter in Preferences")
    if any(not obj.visible_get(view_layer=context.view_layer) or obj.hide_select for obj in objects):
        raise ValueError("Unhide the objects and allow selection before exporting")
    pending = destination.with_name(f".{destination.stem}.{uuid4().hex}.fbx")
    try:
        with preserve_context(context):
            for obj in context.selected_objects:
                obj.select_set(False)
            for obj in objects:
                obj.select_set(True)
            context.view_layer.objects.active = objects[0]
            scene = context.scene
            if collection is not None and collection.get("raiderz_animated"):
                scene.render.fps, scene.render.fps_base = 30, 1.0
            first, last = animated_range(objects, collection, scene)
            scene.frame_start, scene.frame_end = first, last
            scene.frame_set(first)
            bake = include_animation and (collection is None or collection.get("raiderz_animated")
                                          or any(obj.animation_data for obj in objects))
            with preserve_visibility(objects):
                result = bpy.ops.export_scene.fbx(
                    filepath=str(pending), use_selection=True, check_existing=False,
                    object_types={"ARMATURE", "MESH", "EMPTY", "CAMERA"},
                    add_leaf_bones=False, apply_scale_options="FBX_SCALE_UNITS",
                    bake_anim=bake, bake_anim_use_nla_strips=False,
                    bake_anim_use_all_actions=False, bake_anim_force_startend_keying=True,
                    bake_anim_simplify_factor=0.0, path_mode="COPY" if embed_textures else "AUTO",
                    embed_textures=embed_textures, use_custom_props=True,
                )
            if result != {"FINISHED"} or not pending.is_file():
                raise RuntimeError("Blender did not complete the FBX export")
        pending.replace(destination)
    finally:
        pending.unlink(missing_ok=True)

