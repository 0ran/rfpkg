"""Convert a Spine setup pose from literal rig, UV and atlas data. No script evaluation."""
from math import cos, sin, radians
from dataclasses import dataclass
from typing import Optional

import numpy as np

from .model import require, bone_angles, Clip
from .skinned import native


def transform(bone):
    x = radians(bone.get("rotation", 0) + bone.get("shearX", 0))
    y = radians(bone.get("rotation", 0) + bone.get("shearY", 0))
    sx, sy = bone.get("scaleX", 1), bone.get("scaleY", 1)
    return np.array([[cos(x)*sx, -sin(y)*sy, bone.get("x", 0)],
                     [sin(x)*sx, cos(y)*sy, bone.get("y", 0)],
                     [0, 0, 1]], dtype=float)


def skeleton(bones):
    matrices = {}
    for bone in bones:
        local = transform(bone)
        if "parent" in bone:
            parent = matrices[bone["parent"]]
            world = parent @ local
            inherit = bone.get("inherit", bone.get("transform", "normal"))
            if inherit in ("onlyTranslation", "noRotationOrReflection"):
                world[:2, :2] = local[:2, :2]
            elif inherit in ("noScale", "noScaleOrReflection"):
                basis = parent[:2, :2]
                world[:2, :2] = (basis / np.maximum(np.linalg.norm(basis, axis=0), 1e-9)) @ local[:2, :2]
            elif inherit != "normal":
                raise ValueError("bone inheritance")
            local = world
        require(np.isfinite(local).all() and bone["name"] not in matrices, "bone transform")
        matrices[bone["name"]] = local
    return matrices


@dataclass
class Slot:
    name: str
    attachment: str
    bone: int
    xy: np.ndarray
    uv: np.ndarray
    faces: np.ndarray
    influences: list
    weighted: bool
    local: list
    clip_source: Optional["Slot"] = None


def geometry(slot, data, region, matrices, index):
    page, w, h, u, v, right, bottom = region
    require(type(page) is int and page >= 0 and 0 <= min(u, v, right, bottom) <= max(u, v, right, bottom) <= 1, "atlas UV")
    bone = index[slot["bone"]]
    matrix = matrices[bone]
    weighted = False
    points = []
    if data.get("type", "region") == "region":
        uv = np.array([[0., 0.], [1., 0.], [1., 1.], [0., 1.]])
        size = [data.get("width", w), data.get("height", h)]
        local = (uv-.5)*size*[1, -1]
        world = matrix @ transform(data)
        xy = local @ world[:2, :2].T + world[:2, 2]
        triangles = np.array([[0, 1, 2], [2, 3, 0]])
    else:
        uv = np.asarray(data["uvs"], float).reshape(-1, 2)
        triangles = np.asarray(data["triangles"]).reshape(-1, 3)
        require(3 <= len(uv) <= 50000 and triangles.dtype.kind in "iu" and
                triangles.min() >= 0 and triangles.max() < len(uv), "mesh index")
        values = data["vertices"]
        weighted = len(values) != uv.size
        if weighted:
            xy = np.zeros_like(uv)
            influences = []
            cursor = 0
            for point in xy:
                n = values[cursor]
                cursor += 1
                require(type(n) is int and 0 < n <= 64, "influence count")
                items = []
                for _ in range(n):
                    i, x, y, weight = values[cursor:cursor+4]
                    cursor += 4
                    require(type(i) is int and 0 <= i < len(matrices) and 0 <= weight <= 1, "bone index")
                    point += (matrices[i][:2] @ (x, y, 1)) * weight
                    points.append((x, y))
                    items.append((i, weight))
                influences.append(items)
            require(cursor == len(values), "weight length")
        else:
            xy = np.asarray(values, float).reshape(-1, 2) @ matrix[:2, :2].T + matrix[:2, 2]
    if not weighted:
        influences = [[(bone, 1.)] for _ in xy]
    require(np.max(np.abs(xy)) < 1e7 and np.isfinite(uv).all(), "mesh bounds")
    uv = uv*[right-u, bottom-v]+[u, v]
    # Match the winding of editor-generated XY triangles.
    a, b, c = xy[triangles].transpose(1, 0, 2)
    reverse = np.linalg.det(np.stack((b-a, c-a), axis=1)) < 0
    triangles[reverse] = triangles[reverse, ::-1]
    return Slot(slot["name"], slot["attachment"], bone, xy, uv, triangles, influences, weighted, points)


def curve(keys, times, field, default=0., component=0, *, intervals=10):
    """Sample Spine's absolute Bezier control points, linear or stepped segments."""
    t = np.array([key.get("time", 0.) for key in keys], float)
    y = np.array([key.get(field, default) for key in keys], float)
    require(0 < len(keys) <= 10000 and np.all(np.diff(t) >= 0), "invalid timeline")
    result = np.interp(times, t, y, left=default)
    for i, key in enumerate(keys[:-1]):
        handles = key.get("curve")
        if not handles:
            continue
        mask = (times >= t[i]) & (times < t[i+1])
        if handles == "stepped":
            result[mask] = y[i]
        elif isinstance(handles, list) and len(handles) >= 4*(component+1) and mask.any():
            x1, y1, x2, y2 = handles[component*4:component*4+4]
            z = np.linspace(0, 1, intervals+1)
            def bezier(a, b, c, d):
                return (1-z)**3*a+3*(1-z)**2*z*b+3*(1-z)*z*z*c+z**3*d
            result[mask] = np.interp(times[mask], bezier(t[i], x1, x2, t[i+1]),
                                     bezier(y[i], y1, y2, y[i+1]))
    return result


def deform(slot, key, matrices, inputs=None):
    # Spine stores a delta for every influence, not just one delta per vertex.
    count = sum(map(len, slot.influences))
    values = np.zeros(count*2)
    start = key.get("offset", 0)
    data = key.get("vertices", [])
    require(0 <= start <= len(values)-len(data), "deform range")
    values[start:start+len(data)] = data
    if inputs is not None:
        inputs.append(values.reshape(-1, 2))
    if not slot.weighted:
        return values.reshape(-1, 2) @ matrices[slot.bone][:2, :2].T
    points = np.zeros_like(slot.xy)
    offsets = iter(values.reshape(-1, 2))
    for p, influences in zip(points, slot.influences):
        for index, weight in influences:
            p += (matrices[index][:2, :2] @ next(offsets))*weight
    return points


def constrain_points(points, outline):
    """Project only outside points onto the nearest edge of a convex aperture."""
    ordered = sorted(set(map(tuple, outline.tolist())))
    def chain(seq):
        result = []
        for p in seq:
            while len(result) > 1:
                a, b = result[-2:]
                if (b[0]-a[0])*(p[1]-a[1]) > (b[1]-a[1])*(p[0]-a[0]):
                    break
                result.pop()
            result.append(p)
        return result[:-1]
    if len(ordered) == 1:
        return np.broadcast_to(ordered[0], points.shape).copy()
    hull = np.array(chain(ordered)+chain(reversed(ordered)))
    edge = np.roll(hull, -1, axis=0)-hull
    offset = points[:, None, :]-hull
    outside = np.any(edge[:, 0]*offset[:, :, 1]-edge[:, 1]*offset[:, :, 0] < -1e-8, axis=1)
    if len(hull) == 2:
        outside[:] = True
    t = np.clip((offset*edge).sum(axis=2)/(edge*edge).sum(axis=1), 0., 1.)
    nearest = hull + t[:, :, None]*edge
    distance = ((nearest-points[:, None, :])**2).sum(axis=2)
    result = points.copy()
    result[outside] = nearest[outside, distance.argmin(axis=1)[outside]]
    return result


def clipping_pairs(rig, groups, matrices, names):
    """Only map a base surface and an independently skinned overlay in one draw."""
    skins = rig["skins"]
    skin = (next(s["attachments"] for s in skins if s["name"] == "default")
            if isinstance(skins, list) else skins["default"])
    index = {n: i for i, n in enumerate(names)}
    positions = {s.name: (i, j) for i, (_, g) in enumerate(groups) for j, s in enumerate(g)}
    pairs = {}
    count = 0
    for start, slot in enumerate(rig["slots"]):
        item = skin.get(slot["name"], {}).get(slot.get("attachment")) or {}
        if item.get("type") != "clipping":
            continue
        count += 1
        if count > 32 or item.get("inverse") or not item.get("convex") or not item.get("end"):
            continue
        span = []
        reached = False
        for other in rig["slots"][start+1:]:
            if other["name"] in positions:
                span.append(positions[other["name"]])
            elif other.get("attachment"):
                break
            if other["name"] == item["end"]:
                reached = True
                break
        if not reached or len(span) != 2 or span[0][0] != span[1][0]:
            continue
        (i, j), (_, k) = span
        base, overlay = groups[i][1][j], groups[i][1][k]
        n = item.get("vertexCount", 0)
        if (base.bone != index[slot["bone"]] or base.bone == overlay.bone or not 3 <= n <= 128
                or n*len(base.xy) > 65536 or base.clip_source is not None or len(base.faces) > 8192):
            continue
        # A clipping attachment has weighted positions but no material or UVs.
        poly = geometry(slot, dict(item, type="mesh", uvs=[0.]*(2*n), triangles=[0, 1, 2]),
                        (0, 1, 1, 0., 0., 1., 1.), matrices, index)
        if not np.allclose(constrain_points(overlay.xy.mean(axis=0, keepdims=True), poly.xy),
                           overlay.xy.mean(axis=0), atol=.01):
            continue
        if any(a.get("drawOrder") or a.get("draworder") for a in rig["animations"].values()):
            continue
        # Do not replace an independent deformation of the source surface.
        conflict = False
        for animation in rig["animations"].values():
            channels = animation.get("attachments", animation.get("deform", {})).get("default", {})
            src = channels.get(base.name, {}).get(base.attachment, {})
            if any(key.get("vertices") for key in (src.get("deform", []) if isinstance(src, dict) else src)):
                conflict = True
                break
        if conflict:
            continue
        base.clip_source = poly
        pairs.setdefault(i, []).append((j, k))
    return pairs, count


def mask_deform(slot, key, matrices, inputs):
    """Transfer a moving contour to the mask source without moving its UVs."""
    poly = slot.clip_source
    outline = poly.xy+deform(poly, key, matrices)
    projected = constrain_points(slot.xy, outline)
    # Leave room for bilinear filtering on both sides of a half-resolution
    # mask edge. Limit the inset by actual contraction and surface thickness.
    center = projected.mean(axis=0)
    basis = np.linalg.svd(projected-center, full_matrices=False)[2]
    coordinates = (projected-center) @ basis.T
    extent = np.ptp(coordinates, axis=0)
    rest = np.ptp((slot.xy-center) @ basis.T, axis=0)
    margin = min(4., max(0., float(np.max(rest-extent))*.5))
    scale = 1.-np.minimum(.25, 2*margin/np.maximum(extent, 1e-8))
    delta = center+(coordinates*scale) @ basis-slot.xy
    if inputs is not None:
        local = [np.linalg.solve(matrices[i][:2, :2], delta[j])
                 for j, links in enumerate(slot.influences) for i, _ in links]
        inputs.append(np.array(local))
    return delta


def duration(obj):
    if isinstance(obj, list):
        return max((v.get("time", 0) for v in obj if isinstance(v, dict)), default=0)
    if isinstance(obj, dict):
        return max(map(duration, obj.values()), default=0)
    return 0


def components(rig, name, times, setup=False):
    animations = rig["animations"]
    clip = animations[name]
    yield clip, times, np.ones_like(times)
    # Unkeyed additive controls still contribute their setup pose to a composite.
    channels = clip.get("slider", {})
    for slider in rig.get("constraints", []):
        if slider.get("type") != "slider":
            continue
        channel = channels.get(slider["name"], {})
        target = animations.get(slider.get("animation"))
        if not target or target is clip:
            continue
        if not channel and not (setup and slider.get("additive")):
            continue
        # An explicit mix track overrides the setup mix, including a disabled slider.
        mix = (curve(channel["mix"], times, "value", 1.) if channel.get("mix")
               else np.full_like(times, slider.get("mix", 1)))
        if not mix.any():
            continue
        clock = (curve(channel["time"], times, "value", 0.) if channel.get("time")
                 else np.full_like(times, slider.get("time", .5)))
        span = duration(target)
        if slider.get("loop") and span:
            clock = clock % span
        yield target, clock, mix


def animate(rig, name, times, names, matrices, slots, scale, ids, shapes, shape_keys,
            setup=False, shear=None, deformations=None):
    offsets = np.zeros((len(names), len(times), 9), dtype=np.float32)
    offsets[:, :, 6:] = 1
    morphs = {}
    for clip, clock, mix in components(rig, name, times, setup):
        for i, bone in enumerate(names):
            for prop, keys in clip.get("bones", {}).get(bone, {}).items():
                if prop == "rotate":
                    angle = "angle" if any("angle" in k for k in keys) else "value"
                    offsets[i, :, 5] += np.deg2rad(curve(keys, clock, angle))*mix
                elif prop == "shear":
                    # Approximate the sheared basis by its nearest planar rotation.
                    x = curve(keys, clock, "x")
                    y = curve(keys, clock, "y", component=1)
                    if shear is None:
                        offsets[i, :, 5] += np.deg2rad((x+y)/2)*mix
                    else:
                        shear[i] += np.deg2rad([x, y])*mix
                elif prop in ("translate", "scale", "translatex", "translatey", "scalex", "scaley"):
                    scaling = prop.startswith("scale")
                    both = prop in ("translate", "scale")
                    for axis, field in enumerate("xy"):
                        if not both and not prop.endswith(field):
                            continue
                        values = curve(keys, clock, field if both else "value", float(scaling), axis if both else 0)
                        if scaling:
                            offsets[i, :, 6+axis] *= 1+(values-1)*mix
                        else:
                            offsets[i, :, axis] += values*scale*mix
        skin = clip.get("attachments", clip.get("deform", {})).get("default", {})
        first, total = 0, sum(len(s.xy) for s in slots)
        for slot in slots:
            data = skin.get(slot.name, {}).get(slot.attachment, {})
            keys = data.get("deform", []) if isinstance(data, dict) else data
            contour = slot.clip_source
            transfer = contour is not None and not any(frame.get("vertices") for frame in keys)
            if transfer:
                source = skin.get(contour.name, {}).get(contour.attachment, {})
                keys = source.get("deform", []) if isinstance(source, dict) else source
            require(len(keys) <= 512, "deform keys")
            for k, key in enumerate(keys):
                if not key.get("vertices"):
                    continue
                inputs = [] if deformations is not None else None
                delta = (mask_deform(slot, key, matrices, inputs) if transfer else
                         deform(slot, key, matrices, inputs))*scale
                if not np.any(delta):
                    continue
                # Identical timing across slots shares one editable expression.
                basis = [dict(time=v.get("time", 0), value=int(j == k), curve=v.get("curve"))
                         for j, v in enumerate(keys)]
                for j in (k-1, k):
                    if j < 0 or j+1 >= len(keys):
                        continue
                    controls = basis[j]["curve"]
                    if isinstance(controls, list) and len(controls) == 4 and j == k:
                        basis[j]["curve"] = [controls[0], 1-controls[1], controls[2], 1-controls[3]]
                # Intervals with zero weight at both ends stay zero.
                for j, frame in enumerate(basis):
                    if j not in (k-1, k):
                        frame["curve"] = None
                key_id = (id(clip), str(basis))
                if key_id not in shape_keys:
                    require(len(shapes) < 256 and total*(len(shapes)+1) < 750000, "deform budget")
                    shape_keys[key_id] = len(shapes)
                    shapes.append((next(ids), name+" "+str(len(shapes)+1), np.zeros((total, 2))))
                number = shape_keys[key_id]
                shapes[number][2][first:first+len(delta)] = delta
                # Keep the baked pose on the runtime sampler's ten intervals.
                # Standalone shapes are interpolated again at playback time.
                weights = curve(basis, clock, "value", intervals=10 if setup else 64)
                morphs[number] = (weights*mix).clip(0, 1).astype("<f4")
                if deformations is not None:
                    deformations.setdefault(first, []).append((number, inputs[0]))
            first += len(slot.xy)
    return offsets, morphs


def bone_set(batch, parents, extra):
    selection = {s.bone for s in batch}.union(extra)
    selection.update(i for s in batch for links in s.influences for i, _ in links)
    for i in sorted(selection, reverse=True):
        while parents[i] >= 0 and parents[i] not in selection:
            i = parents[i]
            selection.add(i)
    return selection


def split_groups(groups, parents, extras, limit=128):
    """Split only between consecutive slots, counting inherited bones in both parts."""
    result, controls = [], []

    def add(page, slots, extra):
        # Do not drop an indivisible attachment just for exceeding a soft target.
        if len(bone_set(slots, parents, extra)) <= limit or len(slots) == 1:
            result.append((page, slots))
            controls.append(extra)
            return
        # The prefix budget is nondecreasing and the suffix budget nonincreasing.
        # Locate the crossing, then choose the smaller maximum of its neighbours.
        def sizes(k):
            return (len(bone_set(slots[:k], parents, extra)),
                    len(bone_set(slots[k:], parents, ())))
        lo, hi = 1, len(slots)-1
        while lo < hi:
            mid = (lo+hi)//2
            left, right = sizes(mid)
            if left < right:
                lo = mid+1
            else:
                hi = mid
        mid = min(range(max(1, lo-1), lo+1), key=lambda k: max(sizes(k)))
        add(page, slots[:mid], extra)
        add(page, slots[mid:], [])

    for (page, slots), extra in zip(groups, extras, strict=True):
        add(page, slots, extra)
    require(len(result) <= 64, "split batch count")
    return result, controls


def puppet(rig, batch, matrices, names, parents, origin, unit, material, texture, size, ids, budget,
           extra=(), primary=None, poses=None, masks=()):
    selection = bone_set(batch, parents, extra)
    mapping = {old: new for new, old in enumerate(sorted(selection))}
    labels = [names[i] for i in mapping]
    parent = [mapping.get(parents[i], -1) for i in mapping]
    require(len(mapping) <= 256, "bone count")
    world = np.tile(np.eye(4), (len(mapping), 1, 1))
    for i, j in mapping.items():
        m = matrices[i]
        a = np.arctan2(m[1, 0], m[0, 0])
        world[j, :2, :2] = [[cos(a), -sin(a)], [sin(a), cos(a)]]
        world[j, :2, 3] = (m[:2, 2]-origin)*unit
    local = np.array([np.linalg.inv(world[p]) @ world[i] if p >= 0 else world[i]
                      for i, p in enumerate(parent)])
    xy = (np.concatenate([s.xy for s in batch])-origin)*unit
    uv = np.concatenate([s.uv for s in batch])
    indices = np.zeros((len(xy), 4), dtype=int)
    weights = np.zeros((len(xy), 4))
    faces, batches, start, point = [], [], 0, 0
    limited = 0
    for slot in batch:
        faces.append(slot.faces+point)
        batches.append((mapping[slot.bone], 0, start, slot.faces.size))
        start += slot.faces.size
        for links in slot.influences:
            limited += len(links) > 4
            for j, (i, weight) in enumerate(sorted(links, key=lambda item: -item[1])[:4]):
                indices[point, j], weights[point, j] = mapping[i], weight
            point += 1
    sums = weights.sum(axis=1)
    require(np.all(sums > 0), "empty bone weights")
    mesh = xy, uv, np.concatenate(faces), indices, weights/sums[:, None], batches
    shapes, clips, shape_keys = [], [], {}
    fps = float(rig.get("skeleton", {}).get("fps", 30))
    require(1 <= fps <= 120, "frame rate")
    base = np.column_stack((local[:, :3, 3], bone_angles(local))).astype("<f4")
    deformations = {}
    for name, source in rig.get("animations", {}).items():
        length = max(1, round(duration(source)*fps))
        budget[0] -= (length+1)*len(labels)
        require(length <= 7200 and budget[0] >= 0, "animation budget")
        bake = name == primary and poses is not None
        tracks, morphs = animate(rig, name, np.arange(length+1)/fps, labels, matrices,
                                 batch, unit, ids, shapes, shape_keys, setup=bake,
                                 deformations=deformations if bake else None)
        # Cancel inherited rotation for bones whose axes are fixed in world space.
        rotations = []
        for j, old in enumerate(mapping):
            bone = rig["bones"][old]
            angle = tracks[j, :, 5]
            if parent[j] >= 0:
                inherited = rotations[parent[j]]
                if bone.get("inherit", bone.get("transform")) in ("onlyTranslation", "noRotationOrReflection"):
                    angle -= inherited
                rotations.append(inherited + angle)
            else:
                rotations.append(angle.copy())
        if not bake and not morphs and not np.any(tracks[:, :, :6]) and np.all(tracks[:, :, 6:] == 1):
            continue
        tracks[:, :, :6] += base[:, None, :]
        clips.append(Clip(next(ids), name, "loop", fps, length, tracks, [True]*len(labels),
                          None, [], False, morphs=morphs))
    fitted = False
    if poses is not None:
        from .bake import project, correct
        clip = next(c for c in clips if c.name == primary)
        skin = project(clip, poses, mapping, parent, world, origin, unit)
        fitted = correct(clip, poses, skin, batch, matrices, mesh, origin, unit, shapes, ids, deformations)
    raw, doc = native(material, texture, size, mesh, labels, parent, local, clips, shapes, ids, masks)
    return raw, doc, clips, limited, fitted


def batches(rig, atlas):
    require(0 < len(rig["bones"]) <= 4096 and 0 < len(rig["slots"]) <= 4096 and
            len(rig.get("animations", {})) <= 128, "rig size")
    matrices = skeleton(rig["bones"])
    names = list(matrices)
    matrices = list(matrices.values())
    index = {key: n for n, key in enumerate(names)}
    parents = [index.get(b.get("parent"), -1) for b in rig["bones"]]
    skins = rig["skins"]
    skin = (next(s["attachments"] for s in skins if s["name"] == "default")
            if isinstance(skins, list) else skins["default"])
    groups = []
    count = 0
    for slot in rig["slots"]:
        key = slot.get("attachment")
        data = skin.get(slot["name"], {}).get(key)
        if not data or data.get("type", "region") not in ("mesh", "region"):
            continue
        region = atlas.get(data.get("path", data.get("name", key)))
        require(region is not None or "sequence" in data, "missing atlas entry")
        if not region or region[0] < 0:
            continue
        item = geometry(slot, data, region, matrices, index)
        count += len(item.xy)+len(item.faces)
        require(count <= 100000, "geometry budget")
        if not groups or groups[-1][0] != region[0]:
            groups.append((region[0], []))
        groups[-1][1].append(item)
    require(0 < len(groups) <= 64, "material batches")
    # Keep unweighted control and tip bones with the closest ancestor's first draw group.
    owner = {}
    for number, (_, group) in enumerate(groups):
        for slot in group:
            for i in [slot.bone] + [k for links in slot.influences for k, _ in links]:
                while i >= 0 and i not in owner:
                    owner[i] = number
                    i = parents[i]
    extras = [[] for _ in groups]
    for i, parent in enumerate(parents):
        if i not in owner:
            owner[i] = owner.get(parent, 0)
            extras[owner[i]].append(i)
    groups, extras = split_groups(groups, parents, extras)
    groups, extras = split_groups(groups, parents, extras, 80)
    return groups, matrices, names, parents, extras
