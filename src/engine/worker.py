"""Process one package in an isolated staging directory for the desktop app."""
import json
import os
from pathlib import Path
import sys
import tempfile
import traceback

from .model import require
from .textures import repair_textures
from .repair import (binding_note, copy_assets, default_output, load, project, property_bindings,
                    recover_models, scene_entry, unpack, validate_resources)

DEBUG = os.environ.get("RFPKG_DEBUG") == "1"


def event(stage, message, result="", details="", source_info=""):
    packet = dict(stage=stage, message=message, result=str(result), details=details, sourceInfo=source_info)
    print("@pkg " + json.dumps(packet, ensure_ascii=True), flush=True)


def check_bindings(scene, original, exported):
    source = original.get("general", {}).get("properties")
    copied = exported["general"]["properties"]
    if "properties" not in original.get("general", {}):
        require(next(property_bindings(scene), None) is None, "未找到原始属性表，无法核对场景绑定。")
        return ""
    require(isinstance(source, dict), "原 project.json 中的属性表无效。")
    require(source == copied, "导出的属性表与原 project.json 不一致。")
    return binding_note(scene, source, print if DEBUG else None)


def convert(pkg, parent, repair):
    pkg = pkg.resolve(strict=True)
    require(pkg.is_file() and pkg.suffix.lower() == ".pkg", "请选择 .pkg 文件")
    parent.mkdir(exist_ok=True, parents=True)
    parent = parent.resolve(strict=True)
    warnings = []
    source_info = ""
    metadata = pkg.with_name("project.json")
    info = {}
    if metadata.is_file():
        try:
            info = load(metadata)
            require(isinstance(info, dict), "project.json 内容无效")
        except (UnicodeError, ValueError):
            info = {}
    has_metadata = bool(info) and str(info.get("type", "scene")).lower() == "scene" and isinstance(info.get("general", {}), dict)
    if not has_metadata:
        info = {}
    if pkg.stem.lower() != "scene" and str(info.get("file", "")).casefold() != pkg.with_suffix(".json").name.casefold():
        info = dict(info, title=pkg.stem)
    output = default_output(pkg, info, parent)
    with tempfile.TemporaryDirectory(prefix=".pkg-", dir=parent) as tmp:
        staging = Path(tmp).resolve()
        folder = staging / "scene"
        folder.mkdir()
        event(1, "正在解包并校验文件")
        count = unpack(pkg, folder, strict=False)
        if DEBUG:
            print(f"已逐字节校验 {count} 项，输入大小 {pkg.stat().st_size} 字节，工程元数据 {has_metadata}")
        event(2, "正在处理纹理")
        total, fixed, pixels = repair_textures(folder, warnings, repair)
        if DEBUG:
            print(f"已解析 {total} 个 TEX，恢复 {fixed} 张 RG88 共 {pixels} 像素")
        total_models, models = 0, {}
        scene_path = folder / scene_entry(folder, pkg, info)
        if scene_path.is_file() and not (folder / "project.json").exists():
            if not has_metadata:
                warnings.append("未找到有效的场景 project.json，已用本地模板创建工程。原壁纸的自定义属性可能缺失。")
            config = project(folder, info, output.name, scene_path.name)
            if repair:
                event(3, "正在重建木偶和动画")
                scene = load(scene_path)
                total_models = sum(1 for _ in (folder / "models").rglob("*_puppet.mdl"))
                models = recover_models(folder, scene, warnings)
                if DEBUG:
                    for path, model in models.items():
                        rotated = [i+1 for i, angles in enumerate(model.local_angles) if max(abs(angles)) > 1e-6]
                        print(f"{path.name}  {model.version}  网格标记 0x{model.mesh_flags:X}  初始旋转骨骼序号 {rotated}  裁剪蒙版 {len(model.masks)}")
                        if model.controllers or model.shapes:
                            print(f"  IK 控制器 {len(model.controllers)}  IK 组 {len(model.iksets)}  形变 {len(model.shapes)}")
                        for clip in model.clips:
                            off = [i+1 for i, enabled in enumerate(clip.enabled) if not enabled]
                            print(f"  动画 {clip.uid} {clip.name!r}  {clip.fps:g} fps  每轨 {clip.tracks.shape[1]} 个采样  禁用轨道序号 {off}")
                            if clip.priority is not None:
                                print(f"  绘制优先级逐帧核验通过  {clip.priority.size} 个采样")
                            if clip.controllers:
                                print(f"  IK 控制器逐帧核验通过  {sum(len(v) for _, v in clip.controllers)} 个姿势采样")
                            if clip.fps > 1000:
                                print("  高帧率变换轨已按误差上限精简并回读，保留原帧率和长度")
                event(4, "正在检查工程引用")
                if has_metadata:
                    try:
                        source_info = check_bindings(scene, info, config)
                    except (ValueError, KeyError, IndexError, TypeError) as exc:
                        warnings.append(f"请检查工程属性：{exc}")
                skipped = set()
                try:
                    validate_resources(folder, scene, models, skipped=skipped)
                    if DEBUG:
                        if skipped:
                            print(f"其余引用校验通过，未核验以下木偶的动画和挂点：{sorted(skipped)}")
                        else:
                            print("木偶、动画和遮罩引用校验通过" if warnings or source_info else "工程引用校验通过")
                except (ValueError, KeyError, IndexError, TypeError) as exc:
                    warnings.append(f"请检查工程引用：{exc}")
        elif repair:
            warnings.append("包内不是标准单场景结构，未重建木偶。")
        assets = copy_assets(pkg, folder, warnings)
        require(folder.resolve().parent == staging and staging.parent == parent and
                output.parent == parent and not output.exists(), "输出路径已被占用，请重试")
        folder.rename(output)
    parts = [f"{count} 个文件"]
    if assets:
        parts.append(f"另复制 {assets} 个外置资源")
    if total:
        parts.append(f"转换 {total} 张纹理")
    if total_models:
        parts.append(f"重建 {len(models)}/{total_models} 个木偶")
        separate = sum(bool(m.supplemental) for m in models.values())
        if separate:
            parts.append(f"其中 {separate} 个木偶有通道另存")
        parts.append(f"{sum(len(m.clips) for m in models.values())} 段动画")
    event(5, "  ·  ".join(parts), output, "\n".join(warnings), source_info)


if __name__ == "__main__":
    try:
        convert(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3] == "1")
    except Exception as exc:
        if DEBUG:
            traceback.print_exc()
        if isinstance(exc, PermissionError):
            message = "无法读写文件，请检查权限或更换输出目录"
        elif isinstance(exc, FileNotFoundError):
            message = "找不到文件，请重新选择"
        elif isinstance(exc, (ValueError, OSError)):
            message = str(exc).partition("\n")[0][:96] or "无法解析文件"
        else:
            message = "处理失败，请尝试取消勾选修复选项"
        event(-1, message, details=f"{type(exc).__name__}：{exc}")
        sys.exit(1)
