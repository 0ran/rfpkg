"""Discover recoverable runtime layers using literals only. Never run wallpaper code."""
import itertools
from copy import deepcopy
import json
import math
import re
import struct
import tempfile
from pathlib import Path

import numpy as np

from .model import Model, require
from .pose import batches, clipping_pairs, puppet
from .skinned import mask_files
from .puppet import vector
from .repair import load, safe_name, values

NUMBER = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?"
IDENT = r"[a-zA-Z_$][\w$]*"
BRACKET_CALL = re.compile(r"""\bengine\s*\[\s*(?:'registerAsset'|"registerAsset")\s*\]\s*\(""")
REG = re.compile(r"""\bengine\s*(?:\.\s*registerAsset|\[\s*(?:'registerAsset'|"registerAsset")\s*\])\s*\(\s*(['"])([^'"\r\n]+)\1\s*(?:,\s*(?:true|false)\s*)?\)""")
CALL = re.compile(r"\bthisScene\s*\.\s*createLayer\s*\(")
MARK = "// RFPKG: editor rig"
RECOVERY_ERRORS = (ValueError, TypeError, OverflowError, IndexError, KeyError, AttributeError,
                   StopIteration, OSError, ArithmeticError, RecursionError, struct.error, np.linalg.LinAlgError)
LITERALS = re.compile(r'''//[^\r\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\\r\n])*"|'(?:\\.|[^'\\\r\n])*'|`(?:\\.|[^`\\])*`''')


def code_only(source):
    # Keep source offsets so that paths can be read from the original string.
    return LITERALS.sub(lambda m: " "*len(m[0]), source)


def without_comments(source):
    # Keep quoted paths intact and preserve positions for matching asset handles.
    if "/*" not in source and "//" not in source:
        return source
    return LITERALS.sub(lambda m: " "*len(m[0]) if m[0].startswith("/") else m[0], source)


def has_registration(scene):
    """Look for calls in SceneScript bindings, ignoring comments and quoted text."""
    for source in values(scene, "script"):
        if isinstance(source, str) and "registerAsset" in source:
            code = code_only(source)
            if re.search(r"\bengine\s*\.\s*registerAsset\s*\(", code):
                return True
            # The quoted member name is masked. Verify the receiver is live code.
            if any(code.startswith("engine", m.start()) for m in BRACKET_CALL.finditer(without_comments(source))):
                return True
    return False


def inline_tables(source, code):
    decoder = json.JSONDecoder()
    cursor = 0
    for match in re.finditer(r"(?:\b(?:var|let|const)\s+|,)\s*"+IDENT+r"\s*=\s*(?=[{\[])", code):
        if match.start() < cursor:
            continue
        start = match.end()
        if not re.match(r'[\[{]\s*["{]', source[start:start+60]):
            continue
        try:
            obj, cursor = decoder.raw_decode(source, start)
        except json.JSONDecodeError:
            continue
        yield obj


def recovery_kind(scene):
    """One decision per project. An animated rig takes precedence over plain assets."""
    if not has_registration(scene):
        return None
    for binding in bindings(scene.get("objects", [])):
        source = binding["script"]
        if len(source) > 8000000 or "createModelData" not in source or "registerAsset" not in source:
            continue
        code = code_only(source)
        if not CALL.search(code) or not re.search(r"\bthisScene\s*\.\s*createModelData\s*\(", code):
            continue
        if not any(m[2].startswith("materials/") and code.startswith("engine", m.start())
                   for m in REG.finditer(without_comments(source))):
            continue
        for obj in inline_tables(source, code):
            if (isinstance(obj, dict) and obj.get("bones") and obj.get("slots") and obj.get("skins")
                    and isinstance(obj.get("animations"), dict) and obj["animations"]):
                return "rig"
    return "layers"


def asset_paths(scene):
    """List literal registrations even outside layer bindings. Never evaluate expressions."""
    paths = {}
    for source in values(scene, "script"):
        if not isinstance(source, str) or "registerAsset" not in source or len(source) > 8000000:
            continue
        code = code_only(source)
        for m in REG.finditer(without_comments(source)):
            if code.startswith("engine", m.start()):
                paths.setdefault(m[2], None)
    return list(paths)


def coordinate(value, default):
    if isinstance(value, dict):
        value = value.get("value")
    if not isinstance(value, str):
        return default
    parts = list(map(float, value.split()))
    require(2 <= len(parts) <= 3 and all(math.isfinite(x) for x in parts), "coordinates")
    return parts[:2]


def placement(program, anchor, props, center):
    origin = coordinate(anchor.get("origin"), center.copy())
    origin, pivot, unit, scale = program.placement(origin, props)
    require(0 < unit <= 100 and 0 < scale <= 100 and all(math.isfinite(v) for v in origin+pivot), "placement")
    return origin, np.array(pivot), unit, scale


def texture_info(folder, path):
    material = load(folder / safe_name(path))
    shader = material["passes"][0]
    tag = safe_name(shader["textures"][0])
    tex = folder / ("materials/"+tag+".tex")
    from .textures import header
    with tex.open("rb") as stream:
        _, _, _, w, h, _, _ = header(stream)
    require(0 < w*h <= 67108864, "texture dimensions")
    return tag, (w, h), shader.get("shader", "")


def layer(uid, image, name, origin, size, switch=None):
    # Stopped editor displays the serialized value. During playback the source
    # script retains control, unless its visibility anchor is explicitly hidden.
    body = "return false;"
    if switch is not None:
        body = ("const source = thisScene.getLayerByID('"+str(switch)+"');\n"
                "    return value && (!source || !source.visible);")
    script = "'use strict';\n"+MARK+"\nexport function init(value) {\n    "+body+"\n}\n"
    return dict(id=uid, name=name, image=image, origin=vector([*origin, 0]), angles="0 0 0",
                scale="1 1 1", size=vector(size), parallaxDepth="0 0", disablepropagation=False,
                visible=dict(value=True, script=script))


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def spine(folder, anchor, binding, code, registrations, ids, center, budget):
    tables = list(inline_tables(binding["script"], code))
    rigs = [v for v in tables if isinstance(v, dict) and {"bones", "slots", "skins"} <= v.keys()]
    if not rigs:
        return [], {}, 0, None, (0, 0)
    require(len(rigs) == 1, "ambiguous rigs")
    rig = rigs[0]
    atlases = [v for v in tables if isinstance(v, dict) and v and
               all(isinstance(r, list) and len(r) in (3, 7) for r in v.values()) and
               any(len(r) == 7 for r in v.values())]
    require(len(atlases) == 1, "unrecognized atlas")
    atlas = atlases[0]
    materials = [(path, *texture_info(folder, path)) for _, path in registrations
                 if path.startswith("materials/") and path.endswith(".json")]
    pages = [v for v in tables if isinstance(v, list) and v and
             all(isinstance(p, dict) and "tag" in p for p in v)]
    require(len(pages) <= 1, "ambiguous page list")
    if len(pages) == 1:
        by_name = {row[1]: row for row in materials}
        materials = [by_name[p["tag"]] for p in pages[0]]
    from .scenejs import Program
    program = Program(binding["script"])
    primary, single_loop = program.primary_track(rig.get("animations", {}))
    origin, pivot, unit, scale = placement(program, anchor, binding.get("scriptproperties", {}), center)
    groups, matrices, names, parents, extras = batches(rig, atlas)
    pairs, contours = clipping_pairs(rig, groups, matrices, names)
    mapped = sum(map(len, pairs.values()))
    from .bake import evaluate
    poses = evaluate(rig, primary, names, parents)
    switch = anchor.get("id") if type(anchor.get("id")) is int and program.controller_visible() else None
    layers, files, limited, shapes = [], {}, 0, {}
    prefix = "rfpkg_rig_"+str(next(ids))
    records = []
    for n, (page, group) in enumerate(groups):
        path, tag, size, shader = materials[page]
        if pages:
            info = pages[0][page]
            require((info.get("w", size[0]), info.get("h", size[1])) == size, "atlas dimensions")
        label = Path(tag).name
        stem = prefix+"_"+str(n+1).zfill(2)
        image = "models/"+stem+".json"
        model = "models/"+stem+"_puppet"
        material = path
        # A procedural vertex shader may expect custom colour and normal streams.
        # Keep it on the runtime model and use a skinnable material for editing.
        if shader != "genericimage4":
            material = "materials/"+stem+".json"
            files[material] = encode(dict(passes=[dict(shader="genericimage4", textures=[tag],
                blending="translucent", cullmode="nocull", depthtest="disabled", depthwrite="disabled", combos={})]))
        masks = []
        for base, target in pairs.get(n, []):
            uid = next(ids)
            texture = f"masks/clipping_mask_{uid:08x}"
            masks.append((uid, texture, target, base))
            files.update(mask_files(texture, size, group[base]))
        raw, doc, clips, count, fitted = puppet(rig, group, matrices, names, parents, pivot, unit,
                                        material, "materials/"+tag, size, ids, budget, extras[n], primary, poses, masks)
        limited += count
        if single_loop and switch is not None:
            from .playback import collect_shapes
            collect_shapes(shapes, n, clips, rig, primary)
        files[model+".mdl"], files[model+".json"] = raw, doc
        files[image] = encode(dict(autosize=True, material=material, puppet=model+".mdl"))
        item = layer(next(ids), image, f"Layer {n+1:02} · {label}", origin, size, switch)
        item["scale"] = vector([scale, scale, 1])
        if clips:
            item["animationlayers"] = [
                dict(additive=False, animation=c.uid, blend=1., blendin=False, blendout=False,
                     blendtime=.5, id=next(ids), name=c.name, rate=1., visible=c.name == primary) for c in clips]
        layers.append(item)
        records.append(dict(layer=item["id"], model=model+".mdl", material=path,
                            slots=[s.name for s in group], page=page, fitted=fitted))
    files["models/"+prefix+".source.json"] = encode(dict(
        sourceLayer=anchor.get("id"), layers=records, rig=rig, atlas=atlas, pivot=pivot.tolist(),
        unit=unit, scale=scale, origin=origin, pages=[r[0] for r in materials], reducedWeights=limited))
    bridge = None
    if single_loop and poses is not None and switch is not None and all(r["fitted"] for r in records):
        from .playback import adapt, clipping_runs
        runs = clipping_runs(rig, groups) if mapped < contours else []
        if mapped == contours or runs:
            bridge = adapt(binding["script"], code, layers, primary, rig, unit, shapes, runs,
                           original_default=mapped < contours, program=program)
    return layers, files, limited, bridge, (mapped, contours)


def image_size(folder, path, sizes):
    image = load(folder / safe_name(path))
    _, size, _ = texture_info(folder, image["material"])
    if "puppet" in image:
        mdl = folder / safe_name(image["puppet"])
        require(mdl.is_file() and mdl.with_suffix(".json").is_file(), "missing puppet data")
    # A sprite sheet can contain many frames. Prefer the authored frame size.
    return sizes.get(path, size)


def direct(folder, source, code, registrations, ids, sizes, placements, missing):
    handles = {}
    for match, path in registrations:
        lhs = re.search(r"("+IDENT+r")\s*=\s*$", code[max(0, match.start()-128):match.start()])
        if lhs:
            handles[lhs[1]] = path
    for call in CALL.finditer(code):
        end = code.find(")", call.end(), call.end()+1024)
        if end < 0:
            continue
        start = call.end()
        arg = code[start:end]
        if arg.lstrip().startswith("{"):
            field = re.search(r"\bimage\s*:", arg)
            if not field:
                continue
            start += field.end()
        key = re.match(r"\s*("+IDENT+r")\s*(?=[,}]|$)", code[start:end])
        literal = re.match(r"""\s*(['"])([^'"]+)\1\s*(?=[,}]|$)""", source[start:end])
        path = handles.get(key[1]) if key else None
        if literal and any(p == literal[2] for _, p in registrations):
            path = literal[2]
        if not path or not path.startswith("models/") or not path.endswith(".json"):
            continue
        offset = re.search(r"\borigin\s*:\s*new\s+Vec3\s*\(\s*("+NUMBER+r")\s*,\s*("+NUMBER+r")", arg)
        if not offset:
            # An unknown location is handled by the preview grid.
            continue
        origin = (float(offset[1]), float(offset[2]))
        require(all(math.isfinite(v) for v in origin), "coordinates")
        if (path, origin) in placements or path in missing:
            continue
        require(len(placements) < 128, "layer limit")
        try:
            size = image_size(folder, path, sizes)
        except RECOVERY_ERRORS:
            missing.add(path)
            continue
        placements.add((path, origin))
        yield layer(next(ids), path, "RFPKG · "+Path(path).stem, origin, size)


def previews(folder, paths, used, center, ids, limit, sizes):
    """Give unplaced 2D images an editor-only layout, without moving existing objects."""
    images = []
    for path in paths:
        if len(images) >= limit:
            break
        if path in used or not path.startswith("models/") or not path.endswith(".json"):
            continue
        try:
            images.append((path, image_size(folder, path, sizes)))
        except (ValueError, KeyError, IndexError, TypeError, OSError, struct.error):
            continue
    if not images:
        return
    cols = math.ceil(math.sqrt(len(images)))
    rows = math.ceil(len(images)/cols)
    dx, dy = (2*center[0]/cols, 2*center[1]/rows) if min(center) > 0 else (128, 128)
    for n, (path, size) in enumerate(images):
        row, col = divmod(n, cols)
        origin = [center[0]+(col-(cols-1)/2)*dx, center[1]+((rows-1)/2-row)*dy]
        item = layer(next(ids), path, "RFPKG · Preview · "+Path(path).stem, origin, size)
        scale = min(1., .85*dx/size[0], .85*dy/size[1])
        item["scale"] = vector([scale, scale, 1])
        yield item


def bindings(value):
    if isinstance(value, dict):
        if isinstance(value.get("script"), str):
            yield value
        for child in value.values():
            yield from bindings(child)
    elif isinstance(value, list):
        for child in value:
            yield from bindings(child)


def available_ids(folder, scene):
    # Existing PUED files may already contain newly allocated editor IDs.
    # Delay the scan until a candidate actually needs to allocate one.
    highest = max((i for i in values(scene, "id") if type(i) is int), default=0)
    for path in (folder/"models").rglob("*_puppet.json"):
        highest = max(highest, max((i for i in values(load(path), "id") if type(i) is int), default=0))
    yield from itertools.count(highest+1)


def check_export(folder, scene, generated):
    """Read the staged scene and all new links before replacing the original."""
    ids = [o["id"] for o in scene["objects"] if isinstance(o, dict) and "id" in o]
    require(len(set(ids)) == len(ids), "duplicate layer identifier")
    for item in scene["objects"]:
        if not isinstance(item, dict) or item.get("image") not in generated:
            continue
        spec = load(folder / item["image"])
        texture_info(folder, spec["material"])
        model_path = folder / safe_name(spec["puppet"])
        model = Model(model_path.read_bytes())
        for texture, _, _ in model.masks.values():
            from .textures import header, page
            mask = folder/"materials"/safe_name(texture+".tex")
            with mask.open("rb") as stream:
                version, fmt, _, w, h, pages, _ = header(stream)
                tw, th, pixels, _ = page(stream, version, mask.stat().st_size)
            require(fmt == 9 and pages == 1 and (w, h) == (tw, th) and len(pixels) == w*h
                    and any(pixels) and mask.with_suffix(".png").is_file()
                    and load(mask.with_suffix(".tex-json"))["format"] == "r8", "mask resources")
        require(model_path.with_suffix(".json").is_file() and model.material == spec["material"],
                "missing puppet or material")
        require([(a["animation"], a["name"]) for a in item.get("animationlayers", [])] ==
                [(clip.uid, clip.name) for clip in model.clips], "animation bindings")


def recover(path, scene, warnings, debug=False, *, rig=True, paths=None, info=None):
    """Stage only complete rigs and keep the original rendering path available."""
    if any(isinstance(v, str) and MARK in v for v in values(scene, "script")):
        return 0
    folder = path.parent
    if not isinstance(scene, dict) or not isinstance(scene.get("objects"), list):
        return 0
    size = (scene.get("general") or {}).get("orthogonalprojection") or {}
    if not isinstance(size, dict):
        size = {}
    center = [size.get("width", 0)/2, size.get("height", 0)/2]
    ids = available_ids(folder, scene)
    objects, files, total, budget = [], {}, 0, [2500000]
    summaries = []
    used = set()
    placements = set()
    sizes = {}
    for anchor in scene["objects"]:
        if isinstance(anchor, dict) and isinstance(anchor.get("image"), str):
            try:
                dims = coordinate(anchor.get("size"), None)
                if dims and min(dims) > 0 and max(dims) <= 65536:
                    sizes.setdefault(anchor["image"], dims)
            except ValueError:
                pass
    for anchor in deepcopy(scene["objects"]):
        objects.append(anchor)
        if not isinstance(anchor, dict):
            continue
        for binding in bindings(anchor):
            source = binding["script"]
            if "registerAsset" not in source or "createLayer" not in source:
                continue
            regs = None
            try:
                require(len(source) <= 8000000, "script size")
                code = code_only(source)
                regs = [(m, m[2]) for m in REG.finditer(without_comments(source)) if code.startswith("engine", m.start())]
                if not regs or not CALL.search(code):
                    continue
                regs = [(m, p) for m, p in regs if p.startswith(("models/", "materials/"))]
                require(len(regs) <= 512, "asset count")
                added, resources, limited, bridge, masks = [], {}, 0, None, (0, 0)
                if rig and "createModelData" in code and '"bones"' in source and '"skins"' in source:
                    added, resources, limited, bridge, masks = spine(
                        folder, anchor, binding, code, regs, ids, center, budget)
                require(not any((folder / key).exists() or key in files for key in resources), "resource conflict")
                require(total+len(added) <= 128, "layer limit")
                if resources:
                    summary = f"{anchor.get('name', '')} · 可编辑木偶 {len(added)}，简化权重的顶点 {limited}。"
                    if bridge:
                        binding["script"] = bridge + "\n" + MARK + "\n"
                        for item in added:
                            item["visible"] = True
                        mapped, contours = masks
                        if contours:
                            status = ("已启用原生木偶播放。可在控制脚本中关闭原生播放，对比裁剪效果。"
                                      if mapped == contours else "默认保留原脚本播放。")
                            summaries.append(summary+f"剪贴蒙版 {mapped}/{contours}。"+status)
                            if mapped < contours:
                                warnings.append("部分动态裁剪无法转为原生剪贴蒙版，相关图集仍由原脚本绘制。")
                        else:
                            summaries.append(summary+"已启用原生木偶播放。材质、裁剪和交互可能不同，可在控制脚本中关闭原生播放。")
                    else:
                        warnings.append(summary+"未启用原生木偶播放，已保留原脚本。编辑轨道为近似转换。")
                files.update(resources)
                used.update(o["image"] for o in added)
                total += len(added)
                objects.extend(added)
            except RECOVERY_ERRORS as exc:
                warnings.append(f"{anchor.get('name', '')} · 无法安全转换动态图层，已保留原脚本。")
                if debug:
                    print("Dynamic layer:", type(exc).__name__, str(exc)[:160])
                if not regs or len(regs) > 512:
                    continue
            try:
                # Image placements are independent of the rig, even in the same script.
                staged = placements.copy()
                missing = set()
                images = list(direct(folder, source, code, regs, ids, sizes, staged, missing))
                require(total+len(images) <= 128, "layer limit")
                placements = staged
                used.update(o["image"] for o in images)
                total += len(images)
                objects.extend(images)
            except RECOVERY_ERRORS as exc:
                if debug:
                    print("Dynamic image:", type(exc).__name__, str(exc)[:160])
            else:
                if not missing:
                    continue
            warnings.append(f"{anchor.get('name', '')} · 无法安全还原部分图片位置。")
    if paths is None:
        paths = asset_paths(scene)
    extra = list(previews(folder, paths, used, center, ids, 128-total, sizes))
    objects.extend(extra)
    total += len(extra)
    if total:
        data = json.dumps(dict(scene, objects=objects), ensure_ascii=False, indent=2, allow_nan=False)
        require(json.loads(data)["objects"] == objects, "scene round trip")
        # The worker owns this staging folder. Commit the scene last, and
        # roll back only files created by this invocation on a write failure.
        created = []
        try:
            for name, content in files.items():
                dest = folder/name
                dest.parent.mkdir(parents=True, exist_ok=True)
                with dest.open("xb") as stream:
                    created.append(dest)
                    stream.write(content)
            with tempfile.NamedTemporaryFile(dir=folder, delete=False) as stream:
                temp = Path(stream.name)
                created.append(temp)
                stream.write((data+"\n").encode("utf-8"))
            check_export(folder, load(temp), files)
            temp.replace(path)
        except Exception:
            for new_file in reversed(created):
                new_file.unlink(missing_ok=True)
            raise
        if info is not None:
            info.extend(summaries)
    return total
