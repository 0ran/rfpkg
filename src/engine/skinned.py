"""Write editable 2D puppet meshes and their companion MDLV0026 models."""
import json
import struct
from io import BytesIO

import numpy as np
from PIL import Image, ImageDraw
from lz4.block import compress

from .model import Model, require
from .puppet import build, check, matrix


def mask_files(texture, size, source):
    """Paint the source island in atlas space. Its skinned alpha defines the boundary."""
    width, height = [max(1, int(x)//2) for x in size]
    require(width*height <= 16777216, "mask size")
    image = Image.new("L", (width, height))
    paint = ImageDraw.Draw(image)
    points = source.uv * [width, height]
    for face in source.faces:
        polygon = [tuple(v) for v in points[face].tolist()]
        paint.polygon(polygon, fill=255)
        paint.line(polygon+[polygon[0]], fill=255, width=3)
    raw = image.tobytes()
    packed = compress(raw, store_size=False)
    tex = (b"TEXV0005\0TEXI0001\0"+struct.pack("<7I", 9, 2, width, height, width, height, 0xff000000)
           + b"TEXB0004\0"+struct.pack("<Ii7I", 1, -1, 0, 1, width, height, 1, len(raw), len(packed))+packed)
    png = BytesIO()
    image.convert("RGB").save(png, "PNG")
    config = dict(clampuvs=True, format="r8", nomip=True, nonpoweroftwo=True)
    stem = "materials/"+texture
    return {stem+".tex": tex, stem+".tex-json": json.dumps(config).encode(), stem+".png": png.getvalue()}


def encode(material, mesh, names, parents, local, clips, shapes, masks=()):
    """Use the same single-material, four-weight layout understood by Model."""
    buf = BytesIO()

    def put(fmt, *items):
        buf.write(struct.pack("<"+fmt, *items))

    def text(value):
        require(isinstance(value, str) and "\0" not in value and len(value.encode()) <= 1024, "model string")
        buf.write(value.encode()+b"\0")

    def array(values, dtype="<f4"):
        data = np.asarray(values, dtype).tobytes()
        put("I", len(data))
        buf.write(data)

    def begin(tag):
        text(tag)
        position = buf.tell()
        put("I", 0)
        return position

    def end(position):
        stop = buf.tell()
        buf.seek(position)
        put("I", stop)
        buf.seek(stop)

    xy, uv, faces, indices, weights, batches = mesh
    require(len(xy) <= 65535 and len(names) <= 256, "puppet size")
    text("MDLV0026")
    put("III", 0x01800009, 1, 1)
    text(material)
    put("I6fI", 4096 if shapes else 0, *([0.]*6), 0x0181000E if shapes else 0x0180000F)
    vertex = np.zeros((len(xy), 21 if shapes else 20), "<f4")
    vertex[:, :2] = xy
    vertex[:, -15:-13] = 1  # normal Z and tangent X
    vertex[:, -11] = 1
    vertex.view("<i4")[:, -10:-6] = indices
    vertex[:, -6:-2] = weights
    vertex[:, -2:] = uv
    if shapes:
        affected = np.logical_or.reduce([np.any(d != 0, axis=1) for _, _, d in shapes])
        vertex[affected, 3] = np.arange(1, affected.sum()+1)
        magnitude = max(float(np.max(np.abs(d))) for _, _, d in shapes)
        require(magnitude > 0 and affected.any(), "empty expression")
    array(vertex)
    array(faces, "<u2")
    # Retain the editor source geometry even when the projected mesh starts
    # in the bind pose. It can diverge from the rendered mesh after editing.
    put("BI", 1, 1)
    array(vertex[:, :3])
    put("B", 1)
    array(batches, "<i4")
    put("I", len(masks))
    for uid, path, target, source in masks:
        put("Q", uid)
        text(path)
        put("5I", 0, 1, target, 1, source)
    put("II", 0, 0)  # MDLV0026 draw extensions
    section = begin("MDLS0004")
    n = len(names)
    put("I", n)
    for name, parent, mat in zip(names, parents, local, strict=True):
        text(name)
        put("Ii", 1, parent)
        array(mat.T)
        text("")
    put("HBIHHB", 0, 0, 0, 0, 0, 1)
    # An oriented hit box per bone, derived from its influenced vertices.
    world = local.copy()
    for i, parent in enumerate(parents):
        if parent >= 0:
            world[i] = world[parent] @ local[i]
        points = xy[np.any((indices == i) & (weights > 0), axis=1)]
        box = np.eye(4)
        extent = np.zeros(2)
        if len(points):
            points = (points-world[i, :2, 3]) @ world[i, :2, :2]
            extent = np.ptp(points, axis=0)*.5
            box[:2, 3] = points.min(axis=0)+extent
        put("3f", *extent, 0)
        buf.write(box.T.astype("<f4").tobytes())
    for factor in (1, 100):
        put("B", 1)
        buf.write((np.arange(n, dtype="<i4")*factor).tobytes())
    end(section)
    section = begin("MDLA0007")
    put("I", len(clips))
    for clip in clips:
        put("Q", clip.uid)
        text(clip.name)
        text(clip.mode)
        put("fIII", clip.fps, clip.length, 0, n)
        for track in clip.tracks:
            put("I", 0)
            array(track)
        put("IBB", 0, 0, bool(clip.morphs))
        if clip.morphs:
            put("IfH", 1, magnitude, len(clip.morphs))
            for index, samples in clip.morphs.items():
                put("H", index)
                array(samples)
        buf.write(bytes(29))
        put('I', 0)  # MDLA0007 per-clip extensions
    put('III', 0, 0, 0)  # MDLA0007 section trailer
    end(section)
    if shapes:
        section = begin("MDMP0001")
        put("HfI", len(shapes), magnitude, int(affected.sum()))
        for uid, name, delta in shapes:
            put("Q", uid)
            text(name)
            selected = delta[affected]
            array(np.rint(np.column_stack((selected, np.zeros(len(selected))))*(32767/magnitude)), "<i2")
            array(np.full(len(selected), 32767), "<i2")
        end(section)
    section = begin("MDLE0002")
    array(local.transpose(0, 2, 1))
    end(section)
    buf.write(b"\0")
    return buf.getvalue()


def native(material, texture, size, mesh, names, parents, local, clips, shapes, ids, masks=()):
    raw = encode(material, mesh, names, parents, local, clips, shapes, masks)
    model = Model(raw)
    require(len(model.masks) == len(masks), "mask count")
    for uid, path, target, source in masks:
        def vertices(batch):
            _, _, start, count = mesh[5][batch]
            return set(mesh[2].ravel()[start:start+count].tolist())
        require(model.masks[uid] == (path, vertices(target), vertices(source)), "mask round trip")
    require(model.names == names and model.parents == parents and
            np.allclose(model.local, local, atol=1e-5) and np.allclose(model.position[:, :2], mesh[0]) and
            np.allclose(model.uv, mesh[1]) and np.array_equal(model.faces, mesh[2]) and
            np.array_equal(model.indices, mesh[3]) and np.allclose(model.weights, mesh[4]), "model round trip")
    for source, saved in zip(clips, model.clips, strict=True):
        require(source.uid == saved.uid and np.array_equal(source.tracks, saved.tracks)
                and source.morphs.keys() == saved.morphs.keys()
                and all(np.array_equal(data, saved.morphs[k]) for k, data in source.morphs.items()), "clip round trip")
    for (uid, name, delta), (key, label, offsets, _) in zip(shapes, model.shapes, strict=True):
        actual = np.vstack((np.zeros((1, 2)), offsets[:, :2]))[model.shape_index]
        require((uid, name) == (key, label) and np.allclose(actual, delta, atol=model.shape_scale/32767.),
                "expression round trip")
    doc = build(model, texture, *size, ids)
    # The mesh was projected in the setup pose. Store that explicit alignment
    # for every bone, including neutral transforms omitted by the MDL reader.
    doc["puppet"]["referencepose"] = [
        dict(id=bone["id"], alpha=1., transform=matrix(transform))
        for bone, transform in zip(doc["puppet"]["bones"], model.relative, strict=True)]
    data = json.dumps(doc, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    del doc
    check(json.loads(data), model)
    return raw, data
