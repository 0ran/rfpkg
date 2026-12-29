"""Read-only batch regression check for puppet parsing and PUED round trips."""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import itertools
import json
import mmap
from pathlib import Path

from src.engine.model import Model
from src.engine.puppet import build, check
from src.engine.repair import catalog_data


def round_trip(model):
    # Texture dimensions only populate the editor header. No texture extraction here.
    ids = itertools.count(max([0, *model.masks, *(c.uid for c in model.clips),
                               *(s[0] for s in model.shapes)]) + 1)
    doc = build(model, "materials/test", 1, 1, ids)
    if model.supplemental:
        channels = json.dumps(model.channel_data(), allow_nan=False)
        if json.loads(channels) != model.channel_data():
            raise ValueError("附加通道回读失败")
    encoded = json.dumps(doc, allow_nan=False, ensure_ascii=False, separators=(",", ":"))
    del doc
    return check(json.loads(encoded), model)


def inspect(pkg):
    results = []
    try:
        with pkg.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
            # Release any temporary memoryviews before closing the mapping,
            # including when the directory itself is invalid.
            try:
                entries = catalog_data(data, strict=False)
            except ValueError as exc:
                return [dict(package=pkg.parent.name, stage="package", error=str(exc))]
            try:
                for name in entries:
                    if not name.lower().endswith("_puppet.mdl"):
                        continue
                    row = dict(package=pkg.parent.name, file=name, stage="parse")
                    try:
                        model = Model(bytes(entries[name]))
                        row.update(stage="rebuild", version=model.version, clips=len(model.clips))
                        if model.supplemental:
                            row["supplemental"] = model.supplemental
                        row.update(keys=round_trip(model), stage="ok")
                    except Exception as exc:
                        row["error"] = f"{type(exc).__name__}: {exc}"
                    results.append(row)
            finally:
                entries.clear()
    except Exception as exc:
        results.append(dict(package=pkg.parent.name, stage="package", error=str(exc)))
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Subscription root or a single PKG")
    parser.add_argument("--jobs", type=int, default=2)
    args = parser.parse_args()
    paths = [args.root] if args.root.is_file() else sorted(p for p in args.root.rglob("*.pkg") if p.is_file())
    if not paths:
        parser.error("no PKG found")
    totals = Counter()
    separate = 0
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        for batch in pool.map(inspect, paths):
            for row in batch:
                totals[row["stage"]] += 1
                separate += int(bool(row.get("supplemental")))
                print(json.dumps(row, ensure_ascii=False), flush=True)
    print(json.dumps(dict(packages=len(paths), results=totals, supplemental=separate)))
    raise SystemExit(int(any(stage != "ok" for stage in totals)))
