# SPDX-License-Identifier: GPL-3.0-or-later
"""Installable RaiderZ ELU and ANI workflow for Blender."""
from pathlib import Path
import logging

import bpy
from bpy.props import BoolProperty, CollectionProperty, StringProperty
from bpy_extras.io_utils import ExportHelper, ImportHelper

from .exporter import export_fbx, find_asset, preserve_context, related_selection
from .formats import read_clip, read_model, resolve_jobs
from .materials import MaterialLoader
from .map_import import RAIDERZMAP_OT_zone
from .scene_assets import build_asset

LOG = logging.getLogger(__name__)


def absolute_path(value):
    return Path(bpy.path.abspath(value)).expanduser().resolve()


def snapshot():
    names = ("collections", "objects", "armatures", "meshes", "actions", "materials", "images")
    return {name: {block.as_pointer() for block in getattr(bpy.data, name)} for name in names}


def discard_new_data(before):
    for name in ("objects", "collections", "armatures", "meshes", "actions", "materials", "images"):
        blocks = getattr(bpy.data, name)
        for block in tuple(blocks):
            if block.as_pointer() not in before[name] and (name in {"objects", "collections"} or not block.users):
                blocks.remove(block, do_unlink=True)



class RaiderZFileBrowser(ImportHelper):

    filename_ext = ""
    filter_glob: StringProperty(default="*.elu;*.ELU;*.ani;*.ANI", options={"HIDDEN"})
    directory: StringProperty(subtype="DIR_PATH", options={"HIDDEN"})
    files: CollectionProperty(type=bpy.types.OperatorFileListElement, options={"HIDDEN"})
    asset_root: StringProperty(
        name="RaiderZ Data Folder", subtype="DIR_PATH",
        description="Optional fallback for textures and animation files outside the selected folder",
    )
    model_override: StringProperty(
        name="ELU for Selected ANI", subtype="FILE_PATH",
        description="Optional ELU to pair with selected ANI files that have a different name",
    )
    load_companion: BoolProperty(name="Load Matching ANI", default=True)
    load_listed: BoolProperty(
        name="Load All Listed Clips", default=False,
        description="Read the accompanying .animation.xml and import each listed clip into its own collection",
    )
    load_textures: BoolProperty(name="Load and Pack Textures", default=True)
    set_timeline: BoolProperty(
        name="Set Timeline to Clip", default=True,
        description="Set 30 FPS and fit the timeline to the imported clips",
    )
    export_now: BoolProperty(name="Export FBX on Import", default=False)
    keep_scene: BoolProperty(
        name="Keep Imported Objects", default=True,
        description="Keep the imported collections in the scene after the FBX files have been created",
    )
    export_dir: StringProperty(
        name="FBX Output Folder", subtype="DIR_PATH",
        description="Defaults to an FBX folder beside the selected files",
    )
    overwrite: BoolProperty(name="Replace Existing FBX Files", default=False)

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode == "OBJECT"

    def draw(self, context):
        layout = self.layout
        box = layout.box()
        box.label(text="Model and Animation")
        for prop in ("load_companion", "load_listed", "model_override", "load_textures", "asset_root"):
            box.prop(self, prop)
        box = layout.box()
        box.label(text="FBX")
        box.prop(self, "export_now")
        if self.export_now:
            box.prop(self, "export_dir")
            box.prop(self, "overwrite")
            box.prop(self, "keep_scene")
        if not self.export_now or self.keep_scene:
            layout.prop(self, "set_timeline")

    def execute(self, context):
        entries = [absolute_path(str(Path(self.directory) / item.name)) for item in self.files]
        if not entries and self.filepath:
            entries = [absolute_path(self.filepath)]
        if not entries:
            self.report({"ERROR"}, "Select at least one ELU or ANI file")
            return {"CANCELLED"}
        root = absolute_path(self.asset_root) if self.asset_root else None
        if root and not root.is_dir():
            self.report({"ERROR"}, "The RaiderZ Data folder does not exist")
            return {"CANCELLED"}
        override = absolute_path(self.model_override) if self.model_override else None
        try:
            jobs, warnings = resolve_jobs(entries, root, self.load_companion, self.load_listed, override)
        except (OSError, ValueError, SyntaxError) as error:
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}

        out = absolute_path(self.export_dir) if self.export_now and self.export_dir else None
        if self.export_now and out is None:
            out = entries[0].parent / "FBX"
        if out:
            try:
                out.mkdir(parents=True, exist_ok=True)
                resolved = {}
                for job in jobs:
                    candidate = out / (job.name + ".fbx")
                    if candidate.name.casefold() in resolved:
                        raise ValueError(f"Two files would produce {candidate.name}. Export them to separate folders.")
                    resolved[candidate.name.casefold()] = candidate
            except (OSError, ValueError) as error:
                self.report({"ERROR"}, str(error))
                return {"CANCELLED"}

        loader = MaterialLoader(root, self.load_textures)
        model_cache = {}
        retained = []
        written = 0
        failures = []
        window = context.window_manager
        window.progress_begin(0, len(jobs))
        try:
            with preserve_context(context):
                for index, job in enumerate(jobs, 1):
                    before = snapshot()
                    destination = out / (job.name + ".fbx") if out else None
                    try:
                        if destination and destination.exists() and not self.overwrite:
                            raise FileExistsError(f"{destination.name} already exists")
                        if job.model and job.model not in model_cache:
                            model_cache[job.model] = read_model(job.model)
                        nodes = model_cache.get(job.model, [])
                        clip = read_clip(job.animation) if job.animation else None
                        collection, rig, notes = build_asset(context, job.name, job.model, nodes, clip, loader)
                        if job.animation:
                            collection["raiderz_ani"] = str(job.animation)
                        if destination:
                            export_fbx(context, destination, list(collection.objects), collection)
                            written += 1
                        warnings.extend(notes)
                        if out and not self.keep_scene:
                            discard_new_data(before)
                        else:
                            retained.append((collection, rig))
                    except Exception as error:
                        discard_new_data(before)
                        LOG.exception("RaiderZ import failed for %s", job.name)
                        failures.append(f"{job.name}: {error}")
                    finally:
                        window.progress_update(index)
        finally:
            window.progress_end()

        if retained:
            for obj in tuple(context.selected_objects):
                obj.select_set(False)
            for collection, _ in retained:
                for obj in collection.objects:
                    obj.select_set(True)
            collection, rig = retained[-1]
            context.view_layer.objects.active = rig or collection.objects[0]
            animated = [group for group, _ in retained if group.get("raiderz_animated")]
            if animated and self.set_timeline:
                scene = context.scene
                scene.frame_start = 0
                scene.frame_end = max(int(group["raiderz_frame_end"]) for group in animated)
                scene.render.fps, scene.render.fps_base = 30, 1.0
                scene.frame_set(0)

        if not retained and not written:
            self.report({"ERROR"}, failures[0] if failures else "No RaiderZ files were imported")
            return {"CANCELLED"}
        for note in dict.fromkeys(warnings):
            LOG.warning("%s", note)
        summary = f"Imported {len(retained)} asset(s)"
        if written:
            summary = f"Exported {written} FBX file(s)" + (f" and kept {len(retained)} asset(s)" if retained else "")
        if failures:
            self.report({"WARNING"}, f"{summary}. {len(failures)} failed. {failures[0]}")
        elif warnings:
            self.report({"WARNING"}, f"{summary}. {next(iter(warnings))}")
        else:
            self.report({"INFO"}, summary)
        return {"FINISHED"}


class RAIDERZMAP_OT_import(bpy.types.Operator, RaiderZFileBrowser):
    bl_idname = "import_scene.raiderz_map_elu"
    bl_label = "Import RaiderZ"
    bl_description = "Open RaiderZ ELU models and ANI clips"
    bl_options = {"REGISTER", "UNDO"}


class RAIDERZMAP_OT_convert(bpy.types.Operator, RaiderZFileBrowser):
    bl_idname = "export_scene.raiderz_map_convert"
    bl_label = "Convert to FBX"
    bl_description = "Convert selected RaiderZ files to FBX without opening them in the scene"

    def invoke(self, context, event):
        self.export_now = True
        self.keep_scene = False
        return super().invoke(context, event)


class RAIDERZMAP_OT_export(bpy.types.Operator, ExportHelper):
    bl_idname = "export_scene.raiderz_map_fbx"
    bl_label = "Export RaiderZ FBX"
    bl_description = "Export the active RaiderZ collection or the selected Blender objects and their armature"
    filename_ext = ".fbx"

    filter_glob: StringProperty(default="*.fbx", options={"HIDDEN"})
    include_animation: BoolProperty(name="Include Animation", default=True)
    embed_textures: BoolProperty(name="Embed Textures", default=True)
    active_asset: BoolProperty(
        name="Export Active RaiderZ Asset", default=True,
        description="Export the whole imported collection containing the active object. Disable to use the selection.",
    )

    @classmethod
    def poll(cls, context):
        return context.scene is not None and context.mode == "OBJECT"

    def draw(self, context):
        for prop in ("active_asset", "include_animation", "embed_textures"):
            self.layout.prop(self, prop)

    def invoke(self, context, event):
        active = context.view_layer.objects.active
        group = find_asset(active)
        name = group.get("raiderz_name") if group else (active.name if active else "raiderz")
        if not self.filepath:
            self.filepath = bpy.path.clean_name(name) + self.filename_ext
        return super().invoke(context, event)

    def execute(self, context):
        if not self.filepath:
            self.report({"ERROR"}, "Choose an FBX destination")
            return {"CANCELLED"}
        collection = find_asset(context.view_layer.objects.active) if self.active_asset else None
        objects = list(collection.objects) if collection else related_selection(context)
        destination = absolute_path(bpy.path.ensure_ext(self.filepath, self.filename_ext))
        try:
            export_fbx(context, destination, objects, collection, self.include_animation, self.embed_textures)
        except Exception as error:
            LOG.exception("RaiderZ FBX export failed")
            self.report({"ERROR"}, str(error))
            return {"CANCELLED"}
        self.report({"INFO"}, f"Exported {destination.name}")
        return {"FINISHED"}


def menu_import(menu, context):
    menu.layout.operator(RAIDERZMAP_OT_zone.bl_idname, text="RaiderZ Map (.zone.xml)")


def menu_export(menu, context):
    menu.layout.operator(RAIDERZMAP_OT_export.bl_idname, text="RaiderZ Maps Asset (.fbx)")
    convert = menu.layout.operator(RAIDERZMAP_OT_convert.bl_idname, text="Convert RaiderZ Maps Files to FBX (.elu, .ani)")
    convert.export_now = True
    convert.keep_scene = False


CLASSES = (RAIDERZMAP_OT_zone, RAIDERZMAP_OT_import, RAIDERZMAP_OT_convert, RAIDERZMAP_OT_export)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.TOPBAR_MT_file_import.append(menu_import)
    bpy.types.TOPBAR_MT_file_export.append(menu_export)


def unregister():
    bpy.types.TOPBAR_MT_file_export.remove(menu_export)
    bpy.types.TOPBAR_MT_file_import.remove(menu_import)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)


