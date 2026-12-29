"""Rebuild editable PUED0003 meshes and animation curves from MDL data."""

import numpy as np

from .model import require, bone_matrices


def vector(values):
    return " ".join(format(float(x), ".10g") for x in values)


def matrix(mat):
    return vector(mat.T.ravel())


def islands(count, faces, ids):
    """Assign an island ID to each connected component of the triangle mesh."""
    parents = list(range(count))

    def find(i):
        while i != parents[i]:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i

    for a, b, c in faces:
        root = find(a)
        parents[find(b)] = root
        parents[find(c)] = root
    groups, keys = {}, []
    for index in range(count):
        root = find(index)
        if root not in groups:
            groups[root] = next(ids)
        keys.append(groups[root])
    entries = [dict(clippingmaskblendmode=None, clippingmaskid=0, id=uid, name="")
               for uid in groups.values()]
    return entries, keys


def keyframe(frame, value):
    return dict(back=dict(enabled=True, x=-1, y=0), frame=frame,
                front=dict(enabled=True, x=1, y=0), lockangle=True,
                locklength=True, value=float(value))


def curve(values):
    # Bake on integer frames. Keep both boundaries of a hold, only drop its interior.
    points = []
    for frame, value in enumerate(values):
        if frame and value == values[frame - 1] and (
                frame + 1 == len(values) or value == values[frame + 1]):
            continue
        points.append(keyframe(frame, value))
    return points


def dense_curve(values, axis):
    """Bound memory on legacy clips with hundreds of thousands of samples."""
    tolerance = NOISE[axis]
    if np.ptp(values) <= tolerance:
        return [keyframe(0, values[0])]
    frames = np.arange(len(values))
    keep = {0, len(values)-1}
    pending = [(0, len(values)-1)]
    while pending:
        a, b = pending.pop()
        if b-a < 2:
            continue
        part = slice(a+1, b)
        expected = np.interp(frames[part], (a, b), (values[a], values[b]))
        errors = np.abs(values[part] - expected)
        i = int(errors.argmax())
        if errors[i] > tolerance:
            split = a+1+i
            if len(keep) > 100000:
                raise ValueError("超长动画无法在精度范围内精简")
            keep.add(split)
            pending.extend([(a, split), (split, b)])
    keys = [keyframe(i, values[i]) for i in sorted(keep)]
    for key in keys:
        key["front"]["enabled"] = key["back"]["enabled"] = False
    return keys


def local_samples(model, clip, index):
    samples = clip.tracks[index].astype(float)
    samples[:, :3] -= model.editor[index, :3, 3]
    samples[:, 3:6] -= model.local_angles[index]
    return samples


def handles(length, peak, loop):
    # PUED uses half-segment coordinates. The virtual end of a
    # mirror clip is one frame past the last key.
    if not loop:
        return (length + 1) / (2 * length), 1.0
    return min(1., length / (2 * peak)), min(1., length / (2 * (length - peak)))


def ease(x, front, back):
    """Invert the time axis of a cubic with horizontal end tangents."""
    t = x.copy()
    for _ in range(7):
        s = 1 - t
        delta = t * (1.5*front*s*s + 3*(1-.5*back)*s*t + t*t) - x
        slope = 1.5 * (front*s*s + 2*(2-front-back)*s*t + back*t*t)
        t -= delta / slope
    return t*t*(3 - 2*t)


def profile(clip, peak):
    # MDLA0006 includes a duplicate loop endpoint. Wrapped MDLA0007 omits it.
    loop = clip.mode == "loop"
    back, front = handles(clip.length, peak, loop)
    frames = np.arange(clip.tracks.shape[1], dtype=float)
    values = ease(np.minimum(frames / peak, 1.), 1., back)
    if loop:
        phase = (frames[peak:] - peak) / (len(frames) - peak)
        values[peak:] = 1 - ease(phase, front, 1.)
    return values


# Position in pixels, angles in radians, scale as a factor. Require both a
# small fraction of the motion and a small absolute error on every channel.
NOISE = np.repeat([.0006, .000002, .0000006], 3)
LIMIT = np.repeat([.1, .0004, .00025], 3)


def matches(samples, ends, shape):
    predicted = ends[0] + shape[:, None] * (ends[1] - ends[0])
    tolerance = np.minimum(LIMIT, NOISE + .0015 * np.ptp(samples, axis=0))
    return bool(np.all(np.abs(predicted - samples) <= tolerance))


def fit_clip(model, clip, loop):
    """Infer simple two-pose motion from MDL only. Smoothing applies to the whole clip."""
    if ((not loop and clip.mode != "mirror") or clip.length < 24
            or clip.alpha is not None or clip.priority is not None):
        return None
    fitted = {}
    smoothing = None
    for i, track in enumerate(clip.tracks):
        if np.all(track == track[0]):
            continue
        samples = local_samples(model, clip, i)
        span = np.ptp(samples, axis=0)
        axis = int(np.argmax(span / LIMIT))
        if span[axis] <= 20 * NOISE[axis]:
            return None
        signal = samples[:, axis] - samples[0, axis]
        peak = int(np.argmax(np.abs(signal))) if loop else clip.length
        if (loop and min(peak, clip.length - peak) < 10) or abs(signal[peak]) < .99 * span[axis]:
            return None
        shape = profile(clip, peak)
        velocity = np.gradient(shape)
        lag = (shape - signal / signal[peak]) @ velocity / (velocity @ velocity)
        # Two empirically observed settings. Don't extrapolate arbitrary
        # smoothness/stiffness values or apply smoothing to baked channels.
        if abs(lag) < .012:
            smooth = 0.
        elif loop and .03 < lag < .055:
            smooth = .30000001
        else:
            return None
        if fitted and smooth != smoothing:
            return None
        smoothing = smooth
        ends = samples[[0, peak]].copy()
        # Snap neutral poses and near-integer degrees only within the sample
        # error budget. Preserve non-neutral offsets and deliberate small moves.
        neutral = np.array([0.]*6 + [1.]*3)
        margin = np.minimum(LIMIT, NOISE + .00012 * span)
        ends = np.where(abs(ends - neutral) <= margin, neutral, ends)
        angles = ends[:, 3:6]
        whole = np.deg2rad(np.rint(np.rad2deg(angles)))
        angles[:] = np.where(abs(whole - angles) <= margin[3:6], whole, angles)
        if not matches(samples, ends, shape):
            return None
        fitted[i] = (peak, ends)
    return (smoothing, fitted) if fitted else None


def pose_curve(values, peak, back, front, step=False):
    keys = [keyframe(0, values[0]), keyframe(peak, values[1])]
    keys[1]["back"].update(magic=True, x=-back)
    keys[1]["front"].update(magic=True, x=front)
    if step:
        for key in keys:
            key["step"] = True
    return keys


def priority_curve(clip, index, parent):
    # The compiled track contains the cumulative offset along the parent chain.
    # PUED stores just this bone's contribution. Keep fractional motion intact.
    values = clip.priority[index].astype(float)
    if parent >= 0:
        values -= clip.priority[parent]
    nearest = np.rint(values)
    values = np.where(abs(values - nearest) < .0001, nearest, values)
    changes = np.flatnonzero(np.diff(values)) + 1
    keys = [keyframe(int(i), values[i]) for i in np.r_[0, changes]]
    for key in keys:
        key["step"] = True
    return keys


def animation(model, clip, bone_ids, expressions=None):
    loop = None
    if clip.mode == "loop":
        loop = clip.wrapped or bool(np.array_equal(clip.tracks[:, 0], clip.tracks[:, -1]))
    smoothing, fitted = (None, {})
    if not clip.controllers and not clip.morphs and clip.fps <= 1000:
        smoothing, fitted = fit_clip(model, clip, loop) or (None, {})
    bones = []
    for index, uid in enumerate(bone_ids):
        bone = dict(enabled=clip.enabled[index], id=uid)
        args = None
        if index in fitted:
            peak, samples = fitted[index]
            args = (peak, *handles(clip.length, peak, loop))
            bone["alpha"] = pose_curve([1., 1.], *args)
            bone["priorityoffset"] = pose_curve([0., 0.], *args, step=True)
        else:
            samples = local_samples(model, clip, index)
            bone["alpha"] = curve(clip.alpha[index] if clip.alpha is not None else [1.0])
            bone["priorityoffset"] = (priority_curve(clip, index, model.parents[index])
                                      if clip.priority is not None else curve([0]))
        for group, offset in (("origin", 0), ("angles", 3), ("scale", 6)):
            bone[group] = {}
            for n in range(3):
                channel = samples[:, offset+n]
                if clip.fps > 1000:
                    keys = dense_curve(channel, offset+n)
                else:
                    keys = pose_curve(channel, *args) if args else curve(channel)
                bone[group][f"c{n}"] = keys
        bones.append(bone)
    controllers = []
    for i, (enabled, samples) in enumerate(clip.controllers):
        ctrl = model.controllers[i]
        local = samples - ctrl["base"]
        track = dict(id=bone_ids[ctrl["bone"]], type=ctrl["type"], enabled=enabled)
        for group, offset in (("origin", 0), ("angles", 3)):
            track[group] = {f"c{n}": curve(local[:, offset+n]) for n in range(3)}
        controllers.append(track)
    channels = [dict(id=expressions[i]["id"], animation=curve(values))
                for i, values in clip.morphs.items()]
    return dict(appearanceselections=None, blendrules=None, bones=bones, controllers=controllers or None,
                events=clip.events or None, expressionchannels=channels or None, fps=clip.fps,
                id=clip.uid, length=clip.length, mode=clip.mode, name=clip.name,
                smoothing=smoothing, stiffness=1. if fitted else None, texturechannels=None, wraploop=loop)


def build(model, texture, width, height, ids, *, material=None):
    bone_ids = [next(ids) for _ in model.parents]
    bones, poses = [], []
    for i, uid in enumerate(bone_ids):
        parent = model.parents[i]
        bone = dict(angles=vector(model.world_angles[i]), id=uid, name=model.names[i],
                    origin=vector(model.world[i, :3, 3]), parent=None if parent < 0 else parent,
                    priorityoffset=model.priority[i], constraints=model.settings[i])
        bones.append(bone)
        if not np.allclose(model.relative[i], np.eye(4), atol=1e-6):
            poses.append(dict(alpha=1.0, id=uid, transform=matrix(model.relative[i])))
    faces = model.faces.tolist()
    groups, membership = islands(len(model.position), faces, ids)
    masks = []
    for uid, (path, targets, sources) in model.masks.items():
        affected = {membership[i] for i in targets}
        require(not affected.intersection(membership[i] for i in sources), "裁剪蒙版与源网格重合")
        for group in groups:
            if group["id"] in affected:
                require(not group["clippingmaskid"], "同一网格岛关联多个裁剪蒙版")
                group["clippingmaskid"] = uid
        masks.append(dict(id=uid, texture=path, name=path.split("/")[-1],
                          hidemaskgeometry=False, invert=False))
    vertices, weights = [], []
    for i, position in enumerate(model.position):
        pos = vector(position)
        if model.skinning:
            fields = dict(indices=" ".join(str(bone_ids[k]) for k in model.indices[i]),
                          weights=vector(model.weights[i]))
            weights.append(dict(**fields, localpos=pos))
            fields["projected"] = pos
        else:
            fields = dict(indices="0 0 0 0", weights="0 0 0 0")
        vertices.append(dict(**fields, id=i + 1, offset="0 0 0", position=pos,
                             uvs=vector(model.uv[i]), vertexisland=membership[i]))
    puppet = dict(blendshapes=None, bones=bones, clippingmasks=masks or None, contours=[],
                  controllers=None, duplicatedvertices={}, expressions=None, extrusion=False,
                  extrusionscale=1.0, extrusionsmoothing=5, facepriorities=model.face_priorities or [0]*len(faces),
                  faces=faces, holes=True, incompletefaces=[], incompletevertices=[],
                  material=model.material if material is None else material,
                  padding=40, spliceedges=[], subdivision=4,
                  texture=texture, vertexislands=groups, vertexuniqueid=len(vertices),
                  vertices=vertices, weights=weights)
    if model.shapes:
        # The original authoring matrix is not stored. Expose each compiled
        # shape as one independently animated, unit-weight expression.
        puppet["blendshapes"], puppet["expressions"] = [], []
        for uid, name, offsets, alpha in model.shapes:
            deltas = [dict(id=i+1, offset=vector(offsets[k-1]) if k else "0 0 0",
                           alpha=float(alpha[k-1]) if k else 1.)
                      for i, k in enumerate(model.shape_index)]
            puppet["blendshapes"].append(dict(id=uid, name=name, scriptaccess=True,
                                              settings=None, vertices=deltas))
            puppet["expressions"].append(dict(id=next(ids), name=name, defaultlabel=name,
                dimensions=1, xmin=0, xmax=1, ymin=0, ymax=0,
                blendshapematrix=[dict(x=1, y=0, blendshapes={str(uid): 1.})]))
    if not model.skinning:
        puppet["bones"] = None
        del puppet["weights"]
    if model.controllers:
        puppet["controllers"] = [
            dict(id=bone_ids[c["bone"]], name=c["name"], type=c["type"], parent=None,
                 origin=vector(c["base"][:3]), angles=vector(c["base"][3:]))
            for c in model.controllers]
        puppet["iksets"] = model.iksets
    if poses:
        puppet["referencepose"] = poses
    if model.attachments:
        puppet["attachments"] = [
            dict(id=next(ids), name=name, parent=bone_ids[index], transform=matrix(transform))
            for index, name, transform in model.attachments]
    editor = dict(height=height, width=width, referenceheight=height,
                  referencewidth=width, textureorigin=None)
    return dict(animations=[animation(model, clip, bone_ids, puppet["expressions"]) for clip in model.clips],
                editor=editor, materialbasedirectory="", poses=None, puppet=puppet,
                skinning=model.skinning, texturechannels=None, version="PUED0003")


def check_poses(model, clip, obj, index, bone):
    """Read back every emitted key, including the implicit return to frame zero."""
    label = f"动画 {clip.uid} 第 {index+1} 根骨骼"
    channels = [bone[group][f"c{n}"] for group in ("origin", "angles", "scale") for n in range(3)]
    require(len(channels[0]) == 2, label + " 姿势数量不一致")
    peak = channels[0][1]["frame"]
    loop = clip.mode == "loop"
    require((loop and obj["wraploop"] and 0 < peak < clip.length) or
            (clip.mode == "mirror" and peak == clip.length), label + " 姿势位置异常")
    back, front = handles(clip.length, peak, loop)
    for keys in channels + [bone["alpha"], bone["priorityoffset"]]:
        require([k["frame"] for k in keys] == [0, peak] and
                keys == pose_curve([k["value"] for k in keys], peak, back, front,
                                   step=keys is bone["priorityoffset"]), label + " 曲线手柄不一致")
    require(all(k["value"] == 1 for k in bone["alpha"]) and
            all(k["value"] == 0 for k in bone["priorityoffset"]), label + " 附加通道异常")
    ends = np.array([[k["value"] for k in keys] for keys in channels]).T
    require(matches(local_samples(model, clip, index), ends, profile(clip, peak)),
            label + " 两点曲线与原始采样偏差过大")


def check(doc, model):
    """Re-evaluate the written curves at every source sample and check references."""
    p = doc['puppet']
    require(doc["skinning"] == model.skinning, "蒙皮标记错误")
    bone_ids = [b['id'] for b in p['bones'] or []]
    require(len(set(bone_ids)) == model.n, "骨骼 ID 不唯一")
    require([t["id"] for t in doc["animations"]] == [c.uid for c in model.clips],
            "动画 ID 不一致")
    require(np.array_equal(p['faces'], model.faces), "网格面不一致")
    require(p["facepriorities"] == (model.face_priorities or [0]*len(model.faces)), "面优先级不一致")
    groups = {g["id"] for g in p["vertexislands"]}
    if model.masks:
        links = {g["id"]:g["clippingmaskid"] for g in p["vertexislands"]}
        bindings = [links[v["vertexisland"]] for v in p["vertices"]]
        textures = {t["id"]: t["texture"] for t in p["clippingmasks"]}
        for uid, (path, targets, sources) in model.masks.items():
            require(textures[uid] == path and all(bindings[v] != uid for v in sources)
                    and {i for i, mask in enumerate(bindings) if mask == uid} == targets,
                    f"裁剪蒙版 {uid} 的纹理或网格范围不一致")
    for v in p['vertices']:
        require(v['vertexisland'] in groups, "顶点未关联到几何岛")
    for key, target in (("position", model.position), ("uvs", model.uv)):
        result = np.array([np.fromstring(v[key], sep=' ') for v in p['vertices']])
        require(np.allclose(result, target, atol=1e-7, rtol=1e-8), key + " 不一致")
    if not model.skinning:
        require(not p.get("weights") and not doc["animations"] and
                all(v["weights"] == "0 0 0 0" for v in p["vertices"]), "静态木偶含蒙皮或动画")
        return 0
    require(np.array_equal(np.asarray([list(map(int, v['indices'].split())) for v in p['vertices']]),
                           np.asarray(bone_ids)[model.indices]), "蒙皮引用不一致")
    result = np.array([np.fromstring(v["weights"], sep=' ') for v in p['vertices']])
    require(np.allclose(result, model.weights, atol=1e-7, rtol=1e-8), "权重不一致")
    poses = {v['id']: np.fromstring(v['transform'], sep=' ').reshape(4, 4).T
             for v in p.get("referencepose", [])}
    angles = np.array([np.fromstring(t["angles"], sep=' ') for t in p['bones']])
    world = bone_matrices(angles)
    world[:, :3, 3] = [np.fromstring(t["origin"], sep=' ') for t in p['bones']]
    for i, bone in enumerate(p['bones']):
        parent = bone['parent']
        require(model.parents[i] == (-1 if parent is None else parent), "父级不一致")
        local = world[i] if parent is None else np.linalg.inv(world[parent]) @ world[i]
        require(np.allclose(local, model.editor[i], atol=.0005, rtol=0), "初始骨骼姿势不一致")
        require(np.allclose(local @ poses.get(bone['id'], np.eye(4)), model.local[i],
                            atol=.0005, rtol=0), "参考姿势不一致")
    shapes, expressions = p["blendshapes"] or [], p["expressions"] or []
    require(len(shapes) == len(expressions) == len(model.shapes), "形变数量不一致")
    require(len(set(bone_ids + [e["id"] for e in expressions] + [s["id"] for s in shapes])) ==
            len(bone_ids)+2*len(shapes), "形变或表情 ID 冲突")
    for i, (uid, name, offsets, alpha) in enumerate(model.shapes):
        shape = shapes[i]
        require(shape["id"] == uid and shape["name"] == name and
                expressions[i]["blendshapematrix"] == [dict(x=1, y=0, blendshapes={str(uid): 1.})],
                "形变关联不一致")
        vertices = shape["vertices"]
        require([v["id"] for v in vertices] == [v["id"] for v in p["vertices"]], "形变顶点引用不一致")
        result = np.array([np.fromstring(v["offset"], sep=" ") for v in vertices])
        values = [v["alpha"] for v in vertices]
        require(np.allclose(result, np.vstack((np.zeros(3), offsets))[model.shape_index],
                            atol=1e-7, rtol=1e-8) and
                np.array_equal(values, np.r_[1., alpha][model.shape_index]), "形变顶点数据不一致")
    require(p.get("iksets", []) == model.iksets, "IK 骨骼链不一致")
    controls = p["controllers"] or []
    require(len(controls) == len(model.controllers), "IK 控制器数量不一致")
    bases = []
    for item, ctrl in zip(controls, model.controllers):
        base = np.fromstring(item["origin"]+" "+item["angles"], sep=" ")
        require(item["id"] == bone_ids[ctrl["bone"]] and item["type"] == ctrl["type"]
                and np.allclose(base, ctrl["base"], atol=1e-6, rtol=1e-9), "IK 控制器姿势不一致")
        bases.append(base)
    for obj, clip in zip(doc["animations"], model.clips):
        require([t["id"] for t in obj["bones"]] == bone_ids, "轨道骨骼引用不一致")
        require(all(t["enabled"] is active for t, active in zip(obj["bones"], clip.enabled, strict=True)),
                f"动画 {clip.uid} 的骨骼轨道启用状态不一致")
        frames = np.arange(clip.tracks.shape[1])
        require(obj["fps"] == clip.fps and obj["length"] == clip.length and
                obj["events"] == (clip.events or None), "动画时长、帧率或事件不一致")
        channels = obj["expressionchannels"] or []
        require([x["id"] for x in channels] == [expressions[i]["id"] for i in clip.morphs],
                "表情轨道引用不一致")
        for channel, samples in zip(channels, clip.morphs.values()):
            keys = channel["animation"]
            actual = np.interp(frames, [k["frame"] for k in keys], [k["value"] for k in keys])
            require(np.array_equal(samples, actual), f"动画 {clip.uid} 表情采样偏差")
        tracks = obj["controllers"] or []
        require(len(tracks) == len(clip.controllers) == len(controls), "IK 动画轨道数量不一致")
        for i, (enabled, samples) in enumerate(clip.controllers):
            track = tracks[i]
            require(track["enabled"] == enabled and all(track[k] == controls[i][k] for k in ("id", "type")),
                    "IK 动画控制器引用不一致")
            for axis in range(6):
                keys = track["origin" if axis < 3 else "angles"][f"c{axis%3}"]
                values = np.interp(frames, [k["frame"] for k in keys], [k["value"] for k in keys])
                require(np.allclose(values+bases[i][axis], samples[:, axis], atol=1e-5, rtol=1e-9),
                        f"动画 {clip.uid} IK 控制器 {i+1} 采样偏差")
        if clip.priority is not None:
            accumulated = np.empty(clip.priority.shape, dtype=float)
            for i, bone in enumerate(obj["bones"]):
                keys = bone["priorityoffset"]
                times = [k["frame"] for k in keys]
                require(times and times[0] == 0 and times[-1] < len(frames)
                        and all(k.get("step") for k in keys) and np.all(np.diff(times) > 0),
                        f"动画 {clip.uid} 绘制优先级关键帧异常")
                indices = np.searchsorted(times, frames, side="right") - 1
                accumulated[i] = np.array([k["value"] for k in keys])[indices]
                if model.parents[i] >= 0:
                    accumulated[i] += accumulated[model.parents[i]]
            require(np.allclose(accumulated, clip.priority, atol=.0001, rtol=0),
                    f"动画 {clip.uid} 绘制优先级采样偏差")
        for i, t in enumerate(obj["bones"]):
            if clip.alpha is not None:
                keys = t["alpha"]
                actual = np.interp(frames, [k["frame"] for k in keys], [k["value"] for k in keys])
                require(np.array_equal(actual, clip.alpha[i]), f"动画 {clip.uid} 透明度采样偏差")
            if obj.get("smoothing") is not None and len(t["origin"]["c0"]) > 1:
                check_poses(model, clip, obj, i, t)
                continue
            for group, offset in (("origin", 0), ("angles", 3), ("scale", 6)):
                for n in range(3):
                    keys = t[group][f"c{n}"]
                    actual = np.interp(frames, [k["frame"] for k in keys], [k["value"] for k in keys])
                    if group == "origin":
                        actual += model.editor[i, n, 3]
                    if group == "angles":
                        actual += model.local_angles[i, n]
                    tol = NOISE[offset+n] if clip.fps > 1000 else 1e-7
                    require(np.allclose(actual, clip.tracks[i, :, offset+n], atol=tol, rtol=0),
                            f"动画 {clip.uid} 轨道 {i} 采样偏差")
    return sum(len(curve_) for clip in doc['animations'] for bone in clip['bones']
               for group in ('angles', 'scale', 'origin') for curve_ in bone[group].values())
