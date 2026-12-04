# SPDX-License-Identifier: GPL-3.0-or-later
"""Resolve related files and read the versions handled by the upstream parsers."""
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree
import struct

from .vendor import aniparser, eluparser, globalvars, raidflags
from .vendor.datatypes import FAniNode, FEluNode

ELU_LOADERS = {
    0x500B: eluparser.FEluNodeLoaderImpl_v12,
    0x500C: eluparser.FEluNodeLoaderImpl_v13,
    0x500D: eluparser.FEluNodeLoaderImpl_v14,
    0x500E: eluparser.FEluNodeLoaderImpl_v15,
    0x500F: eluparser.FEluNodeLoaderImpl_v16,
    0x5010: eluparser.FEluNodeLoaderImpl_v17,
    0x5011: eluparser.FEluNodeLoaderImpl_v18,
    0x5013: eluparser.FEluNodeLoaderImpl_v20,
}
ANI_LOADERS = {
    0x1005: aniparser.FAniFileLoaderImpl_v6,
    0x1006: aniparser.FAniFileLoaderImpl_v7,
    0x1007: aniparser.FAniFileLoaderImpl_v7,
    0x1008: aniparser.FAniFileLoaderImpl_v9,
    0x1010: aniparser.FAniFileLoaderImpl_v11,
    0x1011: aniparser.FAniFileLoaderImpl_v12,
}


@dataclass(frozen=True)
class Job:
    model: Path | None
    animation: Path | None

    @property
    def name(self):
        if self.animation:
            filename = self.animation.with_suffix("")
            return filename.stem if filename.suffix.casefold() == ".elu" else filename.name
        return self.model.stem


@dataclass
class Clip:
    kind: int
    end: int
    nodes: dict


def read_header(stream, fmt, path):
    size = struct.calcsize(fmt)
    data = stream.read(size)
    if len(data) != size:
        raise ValueError(f"{path.name}: incomplete header")
    fields = struct.unpack(fmt, data)
    if fields[0] != raidflags.EXPORTER_SIG:
        raise ValueError(f"{path.name}: unrecognized RaiderZ signature")
    return fields


def read_model(path):
    with path.open("rb") as stream:
        _, version, _, count = read_header(stream, "<IIii", path)
        loader_type = ELU_LOADERS.get(version)
        if loader_type is None:
            raise ValueError(f"{path.name}: unsupported ELU version {version:#x}")
        if not 0 < count <= (path.stat().st_size - 16) // 8:
            raise ValueError(f"{path.name}: invalid node count ({count})")
        globalvars.CurrentEluFileVersion = version
        loader = loader_type()
        nodes = []
        for _ in range(count):
            node = FEluNode()
            loader.Load(node, stream)
            nodes.append(node)
        if len({node.NodeName for node in nodes}) != len(nodes):
            raise ValueError(f"{path.name}: duplicate ELU node names")
    return nodes


def read_clip(path):
    with path.open("rb") as stream:
        _, version, end, count, kind = read_header(stream, "<IIiii", path)
        loader_type = ANI_LOADERS.get(version)
        if loader_type is None:
            raise ValueError(f"{path.name}: unsupported ANI version {version:#x}")
        if kind not in (1, 2):
            raise ValueError(f"{path.name}: unsupported ANI animation type {kind}")
        if end < 0 or not 0 < count <= (path.stat().st_size - 20) // 4:
            raise ValueError(f"{path.name}: invalid frame range or no animation nodes")
        globalvars.CurrentAniFileVersion = version
        loader = loader_type()
        nodes = {}
        for _ in range(count):
            node = FAniNode()
            if kind == 1:
                loader.LoadVertexAni(node, stream)
            else:
                loader.LoadBoneAni(node, stream)
            loader.LoadVisibilityKey(node, stream)
            if node.Name in nodes:
                raise ValueError(f"{path.name}: duplicate ANI node {node.Name!r}")
            nodes[node.Name] = node
        tail = stream.read(65)
        if len(tail) > 64 or (len(tail) > 28 and any(tail)):
            raise ValueError(f"{path.name}: unsupported data after ANI tracks")
        return Clip(kind, end, nodes)


def sibling(path):
    """Find a companion even on case-sensitive filesystems."""
    if path.is_file():
        return path
    if path.parent.is_dir():
        target = path.name.casefold()
        return next((p for p in path.parent.iterdir() if p.name.casefold() == target and p.is_file()), None)
    return None


def listed_animations(model, asset_root):
    manifest = sibling(model.with_suffix(model.suffix + ".animation.xml"))
    if not manifest:
        return [], []
    names = [tag.get("filename") for tag in ElementTree.parse(manifest).iter("AddAnimation")]
    paths = []
    missing = []
    for name in dict.fromkeys(names):
        if not name:
            continue
        relative = Path(name.replace("\\", "/"))
        candidates = [model.parent / relative, model.parent / relative.name]
        if asset_root:
            candidates.append(asset_root / relative)
        path = next((p for candidate in candidates if (p := sibling(candidate))), None)
        if path:
            paths.append(path.resolve())
        else:
            missing.append(name)
    return paths, missing


def resolve_jobs(paths, asset_root=None, companion=True, listed=False, override=None):
    paths = list(dict.fromkeys(path.resolve() for path in paths))
    invalid = [path for path in paths if path.suffix.casefold() not in {".elu", ".ani"} or not path.is_file()]
    if invalid:
        raise ValueError(f"Select an existing .elu or .ani file: {invalid[0].name}")
    if override and (override.suffix.casefold() != ".elu" or not override.is_file()):
        raise ValueError("The model override must be an existing ELU file")
    models = [p for p in paths if p.suffix.casefold() == ".elu"]
    animations = [p for p in paths if p.suffix.casefold() == ".ani"]
    by_model = {p: [] for p in models}
    jobs = []
    warnings = []

    for ani in animations:
        direct = ani.with_suffix("")
        matching = sibling(direct if direct.suffix.casefold() == ".elu" else ani.with_suffix(".elu"))
        model = override or matching or (models[0] if len(models) == 1 else None)
        if model in by_model:
            by_model[model].append(ani)
        else:
            jobs.append(Job(model, ani))

    for model in models:
        clips = by_model[model]
        if not clips and companion:
            direct = sibling(model.with_suffix(model.suffix + ".ani")) or sibling(model.with_suffix(".ani"))
            if direct:
                clips.append(direct.resolve())
        if listed:
            found, missing = listed_animations(model, asset_root)
            clips.extend(found)
            if missing:
                warnings.append(f"{model.name}: {len(missing)} listed ANI file(s) unavailable, including {missing[0]}")
        if clips:
            jobs.extend(Job(model, ani) for ani in dict.fromkeys(clips))
        else:
            jobs.append(Job(model, None))
    return jobs, warnings

