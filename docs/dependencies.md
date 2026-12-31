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

### Preflight

Use the same `dist/RFPKG.exe` for local runs and distribution. Share only the executable, since settings, logs and exports may be saved alongside it. The build checks the engine archive and compiled executable against configured local exclusions before replacing the file. It checks the executable for both UTF-8 and UTF-16LE strings.

Run `python -B -m tests.packaged_scenes -v` to exercise synthetic packages through the desktop conversion API.

Run `python -B scripts/build.py --check` to check the inputs without building. The normal build runs the same check before compilation. Keep only `RFPKG.exe` and its optional language preference in `dist`. Move logs and exported projects elsewhere before building. The check never deletes them.

The check rejects unexpected assets, subscription paths and ten-digit item numbers in project text. To block additional names locally, put one literal phrase per line in `%USERPROFILE%\.rfpkg\build-exclude.txt` (UTF-8). Matching ignores case. This optional file stays outside the checkout and is never bundled. Only the machine with that file applies its extra rules. Review screenshots separately.

With local exclusions enabled, a full build also checks file names and uncompressed UTF-8 byte strings in the engine archive, including native dependencies and the Python standard library. The byte scan ignores ASCII case. A match stops the build before it replaces the executable. Review common words for false positives.

## Runtime and licenses

The Windows interface uses WPF. The portable executable includes CPython and the packages pinned in [requirements.txt](../requirements.txt).

| Package | Purpose |
| --- | --- |
| NumPy | Reconstruct meshes and bone transforms and compare animation curves with source samples. |
| Pillow | Decode textures and write images. |
| lz4 | Decompress texture blocks. |
| tree-sitter, tree-sitter-javascript | Parse script syntax and analyze data flow without running the input. |

The build bundles the CPython and package licenses. View them under **Settings → About & licenses**.

## Developer tools

Run these commands from the repository root with the virtual environment activated.

- `python -m src.engine.repair "path\to\scene.pkg"` exports a project in strict mode. It requires PKGV0024 or PKGV0025 and a sibling `project.json`.
- `python -m scripts.verify_packages "path\to\packages" --jobs 2` checks package directories and rebuilds puppet data in memory. It skips texture export.
- `python -m scripts.verify --help` lists the inputs for comparing a rebuilt project with its reference files and original packages.
