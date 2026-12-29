"""Read and validate PKG archives, then rebuild editable resources in a new directory."""
import argparse
from collections import defaultdict
import filecmp
import itertools
import json
import os
from pathlib import Path, PureWindowsPath
import re
import shutil
import struct
import sys
import tempfile

from .model import Model, Reader, require
from .puppet import build, check
from .textures import repair_textures

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = ROOT / "templates/scene" / "project.json"


def load(path):
    return json.loads(path.read_bytes())


def safe_name(value):
    part = PureWindowsPath(value)
    require(not part.drive and not part.root and part.parts and ".." not in part.parts and
            not any(ch in value for ch in ':*?"<>|\0') and
            all(not x.endswith((" ", ".")) and not os.path.isreserved(x)
                for x in part.parts), f"非法资源路径：{value}")
    return part.as_posix()


def catalog(pkg, strict=True):
    return catalog_data(pkg.read_bytes(), strict)


def catalog_data(raw, strict):
    reader = Reader(raw)

    def string():
        size = reader.count()
        require(0 < size <= 255, "无效的 PKG 字符串长度")
        return reader.take(size).decode("utf-8")

    magic = string()
    require(re.fullmatch(r"PKGV[0-9]{4}", magic), "无法识别 PKG 文件头")
    if strict:
        require(magic in ("PKGV0024", "PKGV0025"), "严格模式仅支持 PKGV0024 和 PKGV0025")
    entries, names = [], {}
    count = reader.count()
    require(0 < count <= 100000, "异常的包目录大小")
    for _ in range(count):
        name = safe_name(string())
        require(names.setdefault(name.casefold(), name) == name, f"资源路径大小写冲突：{name}")
        entries.append((name, reader.count(), reader.count()))
    if strict:
        require("scene.json" in names and "project.json" not in names, "需要标准 scene.pkg 和包外 project.json")
    base = reader.pos
    pos = 0
    result = {}
    for name, offset, size in sorted(entries, key=lambda entry: entry[1]):
        require(offset == pos and base + offset + size <= len(raw), "包数据区不连续或越界")
        data = memoryview(raw)[base+offset:base+offset+size]
        if name in result:
            require(result[name] == data, f"同名资源内容冲突：{name}")
        else:
            result[name] = data
        pos += size
    require(base + pos == len(raw), "包数据区长度不匹配")
    return result


def unpack(pkg, folder, strict=True):
    entries = catalog(pkg, strict)
    require(folder.is_dir() and not any(folder.iterdir()), "需要空的暂存目录")
    print(f"[1/4] RFPKG 解包并逐字节核对 {len(entries)} 项", flush=True)
    for name, data in entries.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as stream:
            stream.write(data)
        with path.open("rb") as stream:
            for pos in range(0, len(data), 1048576):
                require(stream.read(1048576) == data[pos:pos+1048576], f"原始文件核对失败：{name}")
            require(not stream.read(1), f"文件长度不匹配：{name}")
    return len(entries)


def copy_assets(pkg, folder, warnings=None):
    """Merge the package's sibling assets tree without replacing any archived files."""
    source = pkg.with_name("assets")
    if not source.exists():
        return 0
    require(not folder.resolve().is_relative_to(source.resolve()),
            "保存位置不能在源 assets 文件夹内，请更换目录。")

    def skip(message):
        if warnings is None:
            raise ValueError(message)
        warnings.append(message)
        return 0

    def copy_item(src, dst):
        name = src.relative_to(pkg.parent).as_posix()
        if src.is_symlink() or src.is_junction() or dst.is_symlink() or dst.is_junction():
            return skip(f"已跳过链接：{name}")
        if src.is_dir():
            if dst.exists() and not dst.is_dir():
                return skip(f"目录与包内文件同名，已保留包内文件：{name}")
            dst.mkdir(exist_ok=True)
            return sum(copy_item(child, dst / child.name) for child in src.iterdir())
        if not src.is_file() or src == source:
            return skip(f"无法识别外置资源：{name}")
        if dst.exists():
            if dst.is_file() and filecmp.cmp(src, dst, shallow=False):
                return 0
            return skip(f"外置资源与包内资源不同，已保留包内资源：{name}")
        with src.open("rb") as reader, dst.open("xb") as writer:
            shutil.copyfileobj(reader, writer)
        require(filecmp.cmp(src, dst, shallow=False), f"外置资源复制校验失败：{name}")
        return 1

    copied = copy_item(source, folder / "assets")
    print(f"已复制并校验 assets 目录中的 {copied} 个外置文件", flush=True)
    return copied


def values(obj, key):
    if isinstance(obj, dict):
        for name, v in obj.items():
            if name == key:
                yield v
            yield from values(v, key)
    if isinstance(obj, list):
        for v in obj:
            yield from values(v, key)


def scene_entry(folder, pkg, original):
    # Only use a sibling of the expected name, never a path supplied by metadata.
    expected = pkg.with_suffix(".json").name
    entry = original.get("file")
    if (isinstance(entry, str) and entry.casefold() == expected.casefold()
            and expected.casefold() != "project.json" and (folder / expected).is_file()):
        return expected
    return "scene.json"


def project(folder, original, title, entry="scene.json"):
    template = load(TEMPLATE)
    require(template["file"] == "scene.json" and not ({"workshopid", "workshopurl"} & template.keys()),
            "工程模板须为未关联创意工坊的场景工程")
    require(original.get("type", "scene").lower() == "scene", "仅支持场景壁纸")
    template["title"] = title
    template["file"] = entry
    if "type" in original:
        template["type"] = original["type"]
    general = template["general"]
    for k in ("properties", "localization", "supportsaudioprocessing"):
        if k in original.get("general", {}):
            general[k] = original["general"][k]
    path = folder / "project.json"
    path.write_text(json.dumps(template, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")
    return load(path)


def puppet_material(file, model, folder, scene):
    material = safe_name(model.material)
    if (folder / material).is_file():
        return material

    # An imported image can own the material after the puppet's workshop
    # namespace changes. Only trust image definitions that link to this MDL.
    puppet = file.relative_to(folder).as_posix().casefold()
    candidates = {}
    for layer in scene["objects"]:
        image = layer.get("image")
        if not isinstance(image, str):
            continue
        path = folder / safe_name(image)
        if not path.is_file():
            continue
        definition = load(path)
        link = definition.get("puppet")
        if isinstance(link, str) and safe_name(link).casefold() == puppet:
            name = safe_name(definition["material"])
            candidates.setdefault(name.casefold(), name)
    require(len(candidates) <= 1, f"MDL 材质缺失：{material}；场景模型引用了多个材质："
            f"{'、'.join(sorted(candidates.values()))}")
    resolved = next(iter(candidates.values()), material)
    require((folder / resolved).is_file(), f"木偶材质缺失：{resolved}")
    print(f"  {file.name} | 按场景模型引用定位材质：{material} → {resolved}", flush=True)
    return resolved


def recover_model(file, model, folder, ids, scene):
    for mask, _, _ in model.masks.values():
        for suffix in (".tex", ".tex-json", ".png"):
            require((folder / "materials" / safe_name(mask + suffix)).is_file(),
                    f"裁剪蒙版文件缺失：{mask}{suffix}")
    material_path = puppet_material(file, model, folder, scene)
    material = load(folder / material_path)
    name = safe_name(material["passes"][0]["textures"][0])
    texture = "materials/" + name
    tex_path = folder / (texture + ".tex")
    require(tex_path.is_file(), f"木偶贴图缺失：{texture}.tex")
    with tex_path.open("rb") as stream:
        w, h = struct.unpack_from("<II", stream.read(42), 26)
    data = build(model, texture, w, h, ids, material=material_path)
    compact = [(a["id"], sum(len(b["angles"]["c2"]) == 2 for b in a["bones"]))
               for a in data["animations"] if a["smoothing"] is not None]
    dest = file.with_suffix(".json")
    encoded = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    del data
    key_count = check(json.loads(encoded), model)
    if model.supplemental:
        extra = file.with_suffix(".recovery.json")
        with extra.open("x", encoding="utf-8") as stream:
            json.dump(model.channel_data(), stream, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        require(load(extra) == model.channel_data(), "附加通道采样回读失败")
    with dest.open("x", encoding="utf-8") as stream:
        stream.write(encoded)
    os.utime(file)
    print(f"  {dest.name} | {model.n} 骨骼 | {len(model.position)} 顶点 | "
          f"{len(model.clips)} 动画 | {key_count} 变换关键帧", flush=True)
    for uid, count in compact:
        print(f"  动画 {uid}  已从采样拟合 {count} 根骨骼的两点曲线")


def recover_models(folder, scene, warnings=None):
    models = {}
    for file in sorted((folder / "models").rglob("*_puppet.mdl")):
        try:
            require(not file.with_suffix(".json").exists(), "包里已有编辑源文件，未覆盖")
            models[file] = Model(file.read_bytes())
        except (ValueError, IndexError, struct.error) as exc:
            if warnings is None:
                raise
            warnings.append(f"{file.name}：{exc}")
    highest = max([0] + [i for i in values(scene, "id") if type(i) is int] +
                  [c.uid for m in models.values() for c in m.clips] +
                  [uid for m in models.values() for uid in m.masks] +
                  [s[0] for m in models.values() for s in m.shapes])
    ids = itertools.count(highest + 1)
    for file, model in list(models.items()):
        try:
            recover_model(file, model, folder, ids, scene)
            if model.supplemental:
                note = (f"{file.name}：{'、'.join(model.supplemental)}数据已另存到 "
                        f"{file.with_suffix('.recovery.json').name}，编辑器重新编译时不会自动应用这些通道。")
                if warnings is None:
                    raise ValueError(note)
                warnings.append(note)
        except (ValueError, KeyError, IndexError, TypeError, FileNotFoundError, struct.error) as exc:
            if warnings is None:
                raise
            warnings.append(f"{file.name}：{exc}")
            del models[file]
    return models


def binding_sites(node, path=(), script_properties=False):
    if isinstance(node, dict):
        for k, v in node.items():
            # A script property can itself be named "user". Its value is a
            # binding object and its inner "user" is the actual property key.
            if k == "user" and not script_properties:
                if v is None:
                    continue  # Legacy particle overrides can contain an empty binding.
                name = v if isinstance(v, str) else v.get("name") if isinstance(v, dict) else None
                require(isinstance(name, str), f"无法识别属性绑定 {str(v)[:100]}")
                yield name, path
            else:
                yield from binding_sites(v, path + (k,), k == "scriptproperties" and not script_properties)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from binding_sites(v, path + (i,))


def property_bindings(node, script_properties=False):
    for name, _ in binding_sites(node, script_properties=script_properties):
        yield name


def binding_note(scene, properties, debug=None):
    """Describe missing controls without changing any bindings or their saved values."""
    require(isinstance(properties, dict), "project.json 中的属性表无效")
    missing = defaultdict(list)
    for key, path in binding_sites(scene):
        if key not in properties:
            missing[key].append(path)
    if not missing:
        return ""
    total = sum(map(len, missing.values()))
    lines = [f"原 project.json 缺少 {len(missing)} 个属性定义，涉及 {total} 处绑定。",
             "已保留原有绑定和值。此处仅记录源文件中的差异，无法据此判断运行效果。", ""]
    limit = 10
    for index, (key, paths) in enumerate(sorted(missing.items())):
        targets = {}
        for path in paths:
            owner = "场景"
            if len(path) >= 2 and path[0] == "objects" and isinstance(path[1], int):
                layer = scene["objects"][path[1]]
                owner = layer.get("name") or f"图层 {layer.get('id', path[1])}"
            setting = str(path[-1]) if path else "user"
            if len(path) >= 3 and path[-2] == "scriptproperties":
                setting = f"{path[-3]}.{setting}"
            targets[f"{owner} / {setting}"] = None
            if debug:
                location = "".join(f"[{k}]" if isinstance(k, int) else "." + k for k in path)
                debug(f"缺少属性定义  {key}  {owner}  scene{location}.user")
        if index < limit:
            suffix = " 等" if len(targets) > 1 else ""
            lines.append(f"{key}（{len(paths)} 处）  {next(iter(targets))}{suffix}")
    if len(missing) > limit:
        lines.append("其余属性可在开启 Debug 日志后查看。")
    return "\n".join(lines)


def validate(folder, scene, config, models):
    issue = binding_note(scene, config["general"]["properties"])
    if issue:
        raise ValueError(issue)
    validate_resources(folder, scene, models)


def effect_manifest(path):
    raw = path.read_bytes()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        # Some shipped effects use a comma before a closing bracket. Ignore
        # that comma for validation only and leave the archived file intact.
        source = raw.decode("utf-8-sig")

        def without_trailing_comma(match):
            token = match[0]
            if token == ",":
                i = match.start() - 1
                while i >= 0 and source[i] in " \t\r\n":
                    i -= 1
                if i >= 0 and source[i] not in "[{,:":
                    return ""
            return token

        cleaned = re.sub(r'"(?:[^"\\]|\\.)*"|,(?=[ \t\r\n]*[}\]])',
                         without_trailing_comma, source)
        return json.loads(cleaned)


def validate_resources(folder, scene, models, *, skipped=None):
    for path in folder.rglob("*.json"):
        relative = path.relative_to(folder)
        try:
            if relative.parts[0] == "effects" and path.name == "effect.json":
                effect_manifest(path)
            else:
                load(path)
        except ValueError as exc:
            raise ValueError(f"{relative.as_posix()}：{exc}") from exc
    by_layer = {}
    for layer in scene["objects"]:
        image = layer.get("image")
        if not isinstance(image, str):
            continue
        path = folder / safe_name(image)
        if not path.is_file():
            continue  # engine-provided asset
        puppet = load(path).get("puppet")
        if puppet:
            model_path = folder / safe_name(puppet)
            if skipped is not None and model_path not in models and model_path.is_file():
                skipped.add(puppet)
                continue
            require(model_path in models, f"未找到木偶模型：{puppet}")
            model = models[model_path]
            actual = {c.uid for c in model.clips}
            for item in layer.get("animationlayers", []):
                require(item["animation"] in actual, f"未解析动画 {item['animation']}")
            by_layer[layer["id"]] = model
    for layer in scene["objects"]:
        if layer.get("parent") in by_layer and layer.get("attachment"):
            m = by_layer[layer["parent"]]
            require(layer["attachment"] in {a[1] for a in m.attachments} | set(m.names),
                    f"无法匹配挂点：{layer['attachment']}")
    for textures in values(scene, "textures"):
        for name in textures or []:
            if isinstance(name, str) and name.startswith("masks/"):
                base = folder / "materials" / safe_name(name)
                for ext in (".png", ".tex", ".tex-json"):
                    require(Path(str(base) + ext).is_file(), f"遮罩缺失：{name}{ext}")


def default_output(pkg, original, destination=None):
    # Keep repeated conversions out of the directory containing tools and inputs.
    if destination is None:
        destination = ROOT / "output"
        destination.mkdir(exist_ok=True)
        require(destination.resolve().parent == ROOT, "转换结果目录指向了其他位置")
    label = str(original.get("title") or pkg.stem)
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", f"{pkg.parent.name} - {label}")
    base = " ".join(name.split()).encode("utf-8")[:105].decode("utf-8", "ignore").rstrip(". ")
    require(bool(base) and not os.path.isreserved(base), "无法生成有效的工程名称")
    output = destination / base
    for number in itertools.count(2):
        if not output.exists() and not output.is_symlink():
            return output
        output = destination / f"{base} ({number})"


def run(pkg, output=None):
    pkg = pkg.resolve(strict=True)
    require(pkg.is_file() and pkg.suffix.lower() == ".pkg", "请提供 scene.pkg")
    original = load(pkg.with_name("project.json"))
    output = output.absolute() if output is not None else default_output(pkg, original)
    require(not output.exists() and not output.is_symlink(), f"输出已存在，未覆盖：{output}")
    require(output.parent.is_dir(), "输出父目录不存在")
    print(f"正在转换  {pkg}\n输出文件夹  {output}", flush=True)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix="rfpkg-stage-") as temp:
        stage = Path(temp).resolve()
        folder = stage / "scene"
        folder.mkdir()
        unpack(pkg, folder)
        config = project(folder, original, output.name)
        scene = load(folder / config["file"])
        total, images, pixels = repair_textures(folder)
        print(f"[2/4] 解析 {total} 份纹理配置，回读 {images} 张 RG88 共 {pixels:,} 个像素", flush=True)
        print("[3/4] 生成木偶编辑数据并核验采样", flush=True)
        models = recover_models(folder, scene)
        validate(folder, scene, config, models)
        copy_assets(pkg, folder)
        require(folder.resolve().parent == stage and stage.parent == output.parent.resolve(),
                "临时工程路径异常")
        require(not output.exists(), "输出已存在")
        folder.rename(output)
    print(f"[4/4] 转换完成  {output.name}\n\n工程入口  {output / 'project.json'}", flush=True)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="RFPKG 静态场景修复（始终生成新工程）")
    parser.add_argument("pkg", type=Path)
    parser.add_argument("-o", "--output", type=Path)
    parser.add_argument("--show", action="store_true", help="转换成功后打开结果文件夹")
    args = parser.parse_args()
    try:
        out = run(args.pkg, args.output)
    except Exception as exc:
        sys.exit(f"生成中止，原工程不变。{type(exc).__name__}：{exc}")
    if args.show:
        try:
            os.startfile(str(out))
        except OSError:
            print(f"请手动打开  {out}")
