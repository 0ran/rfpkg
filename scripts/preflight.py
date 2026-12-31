"""Build-only checks. Never bundle local review rules or print matched text."""
from pathlib import Path
from io import BytesIO
from zipfile import ZipFile
import json
import re
import unicodedata

RULES = Path.home() / ".rfpkg" / "build-exclude.txt"
TEXT = {".py", ".cs", ".xaml", ".manifest", ".md", ".cmd", ".txt"}
# Ignore decimal fractions, but reject hard-coded item numbers and subscription paths.
ITEM = re.compile(r"(?<![\d.])\d{10}(?!\d)|workshop/+content/+\d+/|\bsharedfiles/filedetails/\?id=\d+")
ESCAPE = re.compile(r"\\u([0-9a-fA-F]{4})")


def normalize(text):
    text = ESCAPE.sub(lambda m: chr(int(m[1], 16)), text)
    return unicodedata.normalize("NFKC", text).casefold().replace("\\", "/")


def check_dist(folder):
    if folder.is_symlink() or folder.is_junction():
        raise ValueError("dist must be a local build directory, not a link.")
    if not folder.exists():
        return
    for path in folder.iterdir():
        if path.is_symlink() or not path.is_file() or path.name not in {"RFPKG.exe", "RFPKG.language"}:
            raise ValueError("Unexpected files in dist. Move exports, logs and other files outside dist before building.")
        if path.name == "RFPKG.language" and path.read_bytes() not in (b"zh-CN", b"en"):
            raise ValueError("Unexpected language preference data in dist.")


def exclusions(rules):
    try:
        lines = rules.read_text(encoding="utf-8-sig").splitlines()
    except FileNotFoundError:
        lines = []
    return {normalize(line.strip()) for line in lines if line.strip()}


def check_payload(path, rules=RULES):
    """Check uncompressed members, including the bundled standard library."""
    terms = [s.encode("utf-8") for s in exclusions(rules)]
    if not terms:
        return

    def scan(archive, nested=False):
        with ZipFile(archive) as bundle:
            for entry in bundle.infolist():
                data = bundle.read(entry)
                name = normalize(entry.filename).encode("utf-8")
                if not nested and entry.filename == "python313.zip":
                    scan(BytesIO(data), True)
                    data = b""
                body = data.lower().replace(b"\\", b"/")
                if any(term in name or term in body for term in terms):
                    raise ValueError("Local exclusion matched an engine archive member.")
    scan(path)


def check_executable(path, rules=RULES):
    """Scan the compiled resources as well as the separately checked archive."""
    terms = exclusions(rules)
    if not terms:
        return
    data = path.read_bytes().lower().replace(b"\\", b"/")
    for encoding in ("utf-8", "utf-16-le"):
        if any(s.encode(encoding) in data for s in terms):
            raise ValueError("Local exclusion matched the compiled executable.")


def preflight(root, rules=RULES):
    check_dist(root / "dist")
    terms = exclusions(rules)

    def inspect(text, location):
        value = normalize(text)
        if ITEM.search(value) or any(term in value for term in terms):
            raise ValueError(f"Private reference in {location}. Review locally before packaging.")

    for name in ("src", "templates", "scripts", "tests", "docs"):
        folder = root / name
        if folder.is_symlink() or folder.is_junction():
            raise ValueError(f"Linked source directory: {name}")
        for path in folder.rglob("*"):
            rel = path.relative_to(root)
            if "__pycache__" in rel.parts:
                continue
            inspect(rel.as_posix(), name + " path")
            if path.is_symlink() or path.is_junction():
                raise ValueError(f"Linked build input: {rel}")
            if path.is_dir():
                continue
            if rel.as_posix() in ("docs/images/main.png", "docs/images/main.zh-CN.png"):
                continue
            if rel.as_posix() == "templates/scene/project.json":
                data = json.loads(path.read_bytes())
                if (set(data) != {"file", "general", "title"} or data["file"] != "scene.json"
                        or data["title"] != "RFPKG" or set(data["general"]) != {"properties"}
                        or set(data["general"]["properties"]) != {"schemecolor"}):
                    raise ValueError("Expected the neutral scene template.")
            elif path.suffix.lower() not in TEXT:
                raise ValueError(f"Unexpected build input: {rel}")
            inspect(path.read_text(encoding="utf-8-sig"), rel)
    for path in [*root.glob("README*.md"), root / "requirements.txt"]:
        inspect(path.name, "top-level path")
        inspect(path.read_text(encoding="utf-8-sig"), path.name)
    print("Build preflight passed. Local exclusions:", "enabled" if terms else "not configured")
