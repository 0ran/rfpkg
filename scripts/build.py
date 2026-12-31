"""Rebuild with Python 3.13 x64 and the Windows .NET Framework WPF compiler."""
from pathlib import Path
from io import BytesIO
import os
from importlib.metadata import distribution
import re
import struct
import subprocess
import sys
import tempfile
import zipfile

if __package__:
    from .preflight import check_executable, check_payload, check_dist, preflight
else:
    from preflight import check_executable, check_payload, check_dist, preflight

ROOT = Path(__file__).resolve().parents[1]
GUI = ROOT / "src/gui"
PY = Path(sys.base_prefix)
FX = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319"
EXE = ROOT / "dist/RFPKG.exe"
# Leave empty to omit the GitHub update client.
GITHUB_REPOSITORY = "0ran/rfpkg"


def engine(out):
    if sys.version_info[:2] != (3, 13) or struct.calcsize("P") != 8:
        raise RuntimeError("Use 64-bit CPython 3.13")
    stdlib = BytesIO()
    with zipfile.ZipFile(stdlib, "w") as lib:
        for src in sorted((PY / "Lib").rglob("*.py")):
            relative = src.relative_to(PY / "Lib")
            if set(relative.parts) & {"site-packages", "test", "tests", "tkinter", "idlelib", "ensurepip",
                                      "venv", "turtledemo", "unittest", "pydoc_data", "lib2to3"}:
                continue
            lib.write(src, relative.as_posix())
    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=5) as z:
        for name in ("python.exe", "python3.dll", "python313.dll", "vcruntime140.dll",
                     "vcruntime140_1.dll", "LICENSE.txt"):
            z.write(PY / name, name)
        z.writestr("python313.zip", stdlib.getvalue())
        z.writestr("python313._pth", "python313.zip\n.\nDLLs\nLib\n")
        for src in (PY / "DLLs").iterdir():
            if src.suffix in {".pyd", ".dll"} and src.stem not in {
                    "_tkinter", "tk86t", "tcl86t", "sqlite3", "_sqlite3", "_ssl", "libssl-3", "_hashlib", "libcrypto-3"}:
                z.write(src, "DLLs/" + src.name)
        for directory in ("numpy", "numpy.libs", "PIL"):
            site = distribution("pillow" if directory == "PIL" else "numpy").locate_file("")
            for src in sorted((site / directory).rglob("*")):
                rel = src.relative_to(site)
                if not src.is_file() or set(rel.parts) & {"tests", "__pycache__", "include", "benchmarks"}:
                    continue
                # Texture decoding needs no FreeType font renderer.
                if directory == "PIL" and src.match("_imagingft*.pyd"):
                    continue
                if src.suffix.lower() in {".py", ".dll", ".pyd", ".txt"}:
                    z.write(src, "Lib/" + rel.as_posix())
        for dep in ("tree-sitter", "tree-sitter-javascript"):
            package = distribution(dep)
            for item in package.files:
                if item.parts[0] == dep.replace("-", "_") and item.suffix in (".py", ".pyd"):
                    z.write(package.locate_file(item), "Lib/" + item.as_posix())
                elif "licenses" in item.parts:
                    z.write(package.locate_file(item), "licenses/" + dep + "/" + item.name)
        for dep in ("numpy", "pillow"):
            dist = distribution(dep)
            licenses = dist.locate_file(f"{dist.name}-{dist.version}.dist-info/licenses")
            if not licenses.is_dir():
                raise FileNotFoundError(licenses)
            for file in licenses.rglob("*"):
                if file.is_file():
                    z.write(file, "licenses/" + dep + "/" + file.relative_to(licenses).as_posix())
        for name in ("textures.py", "repair.py", "model.py", "puppet.py", "worker.py", "dynamic.py",
                     "pose.py", "skinned.py", "bake.py", "playback.py", "scenejs.py"):
            z.write(ROOT / "src/engine" / name, "src/engine/" + name)
        z.write(ROOT / "templates/scene/project.json", "templates/scene/project.json")
        codec = distribution("lz4")
        for item in codec.files:
            if item.parts[0] == "lz4" and item.suffix in (".py", ".pyd") and "frame" not in item.parts:
                z.write(codec.locate_file(item), "Lib/" + item.as_posix())
            elif "licenses" in item.parts:
                z.write(codec.locate_file(item), "licenses/lz4/" + item.name)


def compile_cs(output, sources, switches=()):
    libs = ["System", "System.Core", "System.Xaml", "System.Xml", "System.Web.Extensions", "System.Runtime.Serialization",
            "System.IO.Compression", "System.IO.Compression.FileSystem",
            "WPF/PresentationCore", "WPF/PresentationFramework", "WPF/WindowsBase"]
    subprocess.run([str(FX / "csc.exe"), "/nologo", "/codepage:65001", "/platform:x64",
                    "/optimize+", "/out:" + str(output)] +
                   ["/r:" + str(FX / (lib + ".dll")) for lib in libs] +
                   list(switches) + [str(GUI / s) for s in sources], check=True)


def build(tmp):
    if GITHUB_REPOSITORY and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+", GITHUB_REPOSITORY):
        raise ValueError("Expected a GitHub owner/repository")
    if GITHUB_REPOSITORY.split("/")[-1] in (".", ".."):
        raise ValueError("Invalid repository name")
    icon = tmp / "studio.ico"
    renderer = tmp / "logo.exe"
    compile_cs(renderer, ["Logo.cs"])
    subprocess.run([str(renderer), str(GUI / "Logo.xaml"), str(icon)], check=True)
    payload = tmp / "engine.zip"
    engine(payload)
    check_payload(payload)
    target = tmp / EXE.name
    opts = ["/target:winexe", "/win32icon:" + str(icon), "/win32manifest:" + str(GUI/"app.manifest")]
    if GITHUB_REPOSITORY:
        opts.extend(["/define:GITHUB_RELEASES", "/r:" + str(FX / "System.Net.Http.dll")])
    config = tmp / "Repository.cs"
    config.write_text('internal static partial class ProjectLinks { public const string Repo = "'
                      + GITHUB_REPOSITORY + '"; }', encoding="utf-8")
    for file in (payload, GUI / "Main.xaml", GUI / "Logo.xaml", GUI / "PuppetRig.xaml", icon):
        opts.append(f"/resource:{file},{file.name}")
    compile_cs(target, ["App.cs", "Engine.cs", "FolderPicker.cs", "ProjectLinks.cs", "Language.cs", config], opts)
    check_executable(target)
    check_dist(EXE.parent)
    EXE.parent.mkdir(exist_ok=True)
    os.replace(target, EXE)
    print(EXE, f"{EXE.stat().st_size/1048576:.1f} MiB")


if __name__ == "__main__":
    try:
        preflight(ROOT)
    except (OSError, ValueError) as exc:
        sys.exit(f"Build preflight failed: {exc}")
    if sys.argv[1:] == ["--check"]:
        sys.exit(0)
    if sys.argv[1:]:
        sys.exit("Usage: python scripts/build.py [--check]")
    with tempfile.TemporaryDirectory(dir=ROOT, prefix="rfpkg-stage-") as tmp:
        build(Path(tmp))
