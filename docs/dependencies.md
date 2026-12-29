# Dependencies and build instructions

[English overview](../README.md) · [简体中文](../README.zh-CN.md)

## Build on Windows x64

Install CPython 3.13 x64 with the standard Windows library and .NET Framework 4.8 with WPF and the Framework C# compiler. From the repository root, run these commands in PowerShell.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -B -X utf8 -m unittest discover -s tests
.\.venv\Scripts\python.exe -B -X utf8 scripts/build.py
.\.venv\Scripts\python.exe -B -X utf8 scripts/smoke.py
```

The executable is written to `dist/RFPKG.exe`. To build without update checks, set `GITHUB_REPOSITORY` to an empty string in [build.py](../scripts/build.py).

## Runtime and licenses

The Windows interface uses WPF. The portable executable includes CPython and the packages pinned in [requirements.txt](../requirements.txt).

| Package | Purpose |
| --- | --- |
| NumPy | Reconstruct meshes and bone transforms and compare animation curves with source samples. |
| Pillow | Decode textures and write images. |
| lz4 | Decompress texture blocks. |

The build bundles the CPython and package licenses. View them under **Settings → About & licenses**.

## Developer tools

Run these commands from the repository root with the virtual environment activated.

- `python -m src.engine.repair "path\to\scene.pkg"` exports a project in strict mode. It requires PKGV0024 or PKGV0025 and a sibling `project.json`.
- `python -m scripts.verify_packages "path\to\packages" --jobs 2` checks package directories and rebuilds puppet data in memory. It skips texture export.
- `python -m scripts.verify --help` lists the inputs for comparing a rebuilt project with its reference files and original packages.
