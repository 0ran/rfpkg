"""Evaluate a composite animation from data only and project it onto native tracks."""
import numpy as np

from .model import require


def _world(rig, parents, offsets, shear):
    world = np.tile(np.eye(3), (*offsets.shape[:2], 1, 1))
    for i, bone in enumerate(rig["bones"]):
        local = world[i]
        angle = np.deg2rad(bone.get("rotation", 0.)) + offsets[i, :, 5]
        x = angle + np.deg2rad(bone.get("shearX", 0.)) + shear[i, 0]
        y = angle + np.deg2rad(bone.get("shearY", 0.)) + shear[i, 1]
        sx = bone.get("scaleX", 1.) * offsets[i, :, 6]
        sy = bone.get("scaleY", 1.) * offsets[i, :, 7]
        local[:, 0, 0], local[:, 1, 0] = np.cos(x)*sx, np.sin(x)*sx
        local[:, 0, 1], local[:, 1, 1] = -np.sin(y)*sy, np.cos(y)*sy
        local[:, :2, 2] = offsets[i, :, :2] + np.array([bone.get("x", 0.), bone.get("y", 0.)])
        if parents[i] < 0:
            continue
        parent = world[parents[i]]
        mode = bone.get("inherit", bone.get("transform", "normal"))
        result = parent @ local
        if mode in ("onlyTranslation", "noRotationOrReflection"):
            result[:, :2, :2] = local[:, :2, :2]
            if mode == "noRotationOrReflection":
                basis = parent[:, :2, :2]
                norm = np.maximum(np.linalg.norm(basis[:, :, 0], axis=1), 1e-9)
                result[:, :2, :2] *= np.stack([norm, np.abs(np.linalg.det(basis))/norm], axis=1)[:, :, None]
        elif mode in ("noScale", "noScaleOrReflection"):
            axis = result[:, :2, 0]
            axis = axis/np.maximum(np.linalg.norm(axis, axis=1, keepdims=True), 1e-9)
            result[:, :2, 0] = axis*sx[:, None]
            result[:, :2, 1] = axis[:, ::-1]*[-1, 1]*sy[:, None]
        world[i] = result

    require(np.isfinite(world).all(), "invalid composite pose")
    return world


def spring_motion(points, fps, constraint):
    """Integrate a translation spring on its own clock, in world coordinates."""
    rate = constraint.get("fps", 60)
    mass = constraint.get("mass", 1.)
    damping = constraint.get("damping", .85)
    strength = constraint.get("strength", 100.)
    inertia = constraint.get("inertia", .5)
    limit = constraint.get("limit", 5000.)
    require(1 <= rate <= 240 and mass > 0 and 0 <= damping <= 1 and limit >= 0,
            "invalid physics parameters")
    step = 1./rate
    decay = damping ** (60*step)
    gain = step*strength/mass
    axes = np.array([constraint.get(axis, 0.) for axis in "xy"])*constraint.get("mix", 1.)
    result = np.zeros_like(points, dtype=float)
    # Advance the frame clock incrementally so substeps occur on the same
    # side of a frame boundary as in a continuously updated skeleton.
    clock = remaining = 0.
    offset, velocity, last_step = np.zeros((3, 2))
    for frame in range(1, len(points)):
        previous = clock
        clock += 1./fps
        elapsed = clock-previous
        remaining += elapsed
        shift = (points[frame-1]-points[frame])*inertia
        offset += np.clip(shift, -limit*elapsed, limit*elapsed)
        if remaining >= step:
            start = offset.copy()
            while remaining >= step:
                velocity -= offset*gain
                offset += velocity*step
                velocity *= decay
                remaining -= step
            last_step = offset-start
        result[frame] = (offset-last_step*(1-remaining/step))*axes
    require(np.isfinite(result).all(), "invalid spring trajectory")
    return result


def evaluate(rig, name, names, parents):
    from .pose import animate, duration
    if name is None or not rig["animations"][name].get("slider"):
        return None
    fps = float(rig.get("skeleton", {}).get("fps", 30))
    require(1 <= fps <= 120, "frame rate")
    length = max(1, round(duration(rig["animations"][name])*fps))
    require(length <= 7200 and len(names)*(length+1) <= 600000, "pose budget")
    times = np.arange(length+1)/fps
    index = {label: i for i, label in enumerate(names)}
    constraints = rig.get("constraints", [])
    transforms = [c for c in constraints if c.get("type") == "transform"]
    require(len(constraints) <= 256 and len(transforms) <= 32 and
            sum(len(c["bones"]) for c in transforms) <= 256, "constraint budget")
    # Apply constraints in declaration order. Later sliders must not influence
    # the target of an earlier transform. Carry corrections in parent space.
    shifts = np.zeros((len(names), len(times), 2))
    for stop, c in enumerate([*constraints, None]):
        if c is not None and c.get("type") != "transform":
            continue
        partial = dict(rig, constraints=constraints[:stop])
        shear = np.zeros((len(names), 2, len(times)))
        offsets, _ = animate(partial, name, times, names, (), (), 1., None, [], {}, True, shear)
        offsets[:, :, :2] += shifts
        world = _world(rig, parents, offsets, shear)
        if c is None:
            # A trailing world-space spring translates its entire subtree.
            # Do not reorder interleaved constraints or bake animated forces.
            if rig["animations"][name].get("physics"):
                return world
            springs = []
            for item in reversed(constraints):
                if item.get("type") != "physics":
                    break
                if ((item.get("x") or item.get("y")) and not
                        any(item.get(k) for k in ("rotate", "shearX", "scaleX", "wind", "gravity"))):
                    springs.append(item)
            require(len(springs)*length*240/fps <= 2000000, "physics budget")
            for item in reversed(springs):
                root = index[item["bone"]]
                delta = spring_motion(world[root, :, :2, 2], fps, item)
                subtree = {root}
                for j, parent in enumerate(parents):
                    if parent in subtree:
                        subtree.add(j)
                world[sorted(subtree), :, :2, 2] += delta
            return world
        if "source" not in c or c.get("local") or c.get("relative"):
            continue
        properties = c.get("properties", {})
        if not properties or not set(properties) <= {"x", "y"}:
            continue
        source = world[index[c["source"]]]
        goal = source[:, :2] @ [c.get("x", 0.), c.get("y", 0.), 1.]
        mix_x = c.get("mixX", 1.)
        mix = [mix_x if "x" in properties else 0., c.get("mixY", mix_x) if "y" in properties else 0.]
        for label in c["bones"]:
            j = index[label]
            delta = (goal-world[j, :, :2, 2])*mix
            if parents[j] >= 0:
                delta = np.linalg.solve(world[parents[j], :, :2, :2], delta[..., None])[..., 0]
            shifts[j] += delta


def project(clip, poses, mapping, parents, bind, origin, unit):
    """Fit TRS relative to the represented parent, avoiding accumulated shear."""
    source = poses[list(mapping)].copy()
    source[:, :, :2, 2] = (source[:, :, :2, 2]-origin)*unit
    native = source.copy()
    for j, p in enumerate(parents):
        local = np.linalg.solve(native[p], source[j]) if p >= 0 else source[j]
        a, b = local[:, 0, 0], local[:, 0, 1]
        c, d = local[:, 1, 0], local[:, 1, 1]
        angle = np.unwrap(np.arctan2(c-b, a+d))
        track = clip.tracks[j]
        angle += np.rint((track[0, 5]-angle[0])/(2*np.pi))*2*np.pi
        track[:, :2] = local[:, :2, 2]
        track[:, 5] = angle
        track[:, 6] = np.cos(angle)*a+np.sin(angle)*c
        track[:, 7] = np.cos(angle)*d-np.sin(angle)*b
        node = native[j]
        node[:, :2, 2] = track[:, :2]
        node[:, 0, 0] = np.cos(angle)*track[:, 6]
        node[:, 1, 0] = np.sin(angle)*track[:, 6]
        node[:, 0, 1] = -np.sin(angle)*track[:, 7]
        node[:, 1, 1] = np.cos(angle)*track[:, 7]
        if p >= 0:
            native[j] = native[p] @ node
    rest = np.tile(np.eye(3), (len(mapping), 1, 1))
    rest[:, :2, :2] = bind[:, :2, :2]
    rest[:, :2, 2] = bind[:, :2, 3]
    return (native @ np.linalg.inv(rest)[:, None])[:, :, :2]


def correct(clip, poses, native, slots, matrices, mesh, origin, unit, shapes, ids, deformations):
    """Fit bounded corrective blend shapes for shear and discarded influences."""
    xy, _, _, indices, weights, _ = mesh
    frames = poses.shape[1]
    if frames*len(xy) > 1200000:
        return False
    expected = np.empty((frames, len(xy), 2))
    start = 0
    for slot in slots:
        end = start + len(slot.xy)
        keys = deformations.get(start, [])
        if slot.weighted:
            points = enumerate(slot.local)
            for j, links in enumerate(slot.influences, start):
                expected[:, j] = 0
                for i, weight in links:
                    v, point = next(points)
                    expected[:, j] += (poses[i, :, :2] @ [*point, 1.])*weight
                    for key, delta in keys:
                        if delta[v].any():
                            expected[:, j] += ((poses[i, :, :2, :2] @ delta[v]) *
                                               (clip.morphs[key]*weight)[:, None])
        else:
            i = slot.bone
            rest = np.column_stack((slot.xy, np.ones(len(slot.xy))))
            local = np.linalg.solve(matrices[i], rest.T)
            expected[:, start:end] = (poses[i, :, :2] @ local).transpose(0, 2, 1)
            for key, delta in keys:
                expected[:, start:end] += (delta @ poses[i, :, :2, :2].swapaxes(1, 2) *
                                            clip.morphs[key][:, None, None])
        start = end
    expected = (expected-origin)*unit
    skin = np.zeros((frames, len(xy), 2, 3))
    for k in range(4):
        skin += native[indices[:, k]].swapaxes(0, 1)*weights[None, :, k, None, None]
    delta = np.linalg.solve(skin[:, :, :, :2], (expected-skin[:, :, :, 2])[..., None])[..., 0]-xy
    for key, samples in clip.morphs.items():
        delta -= samples[:, None, None]*shapes[key][2]
    require(np.isfinite(delta).all(), "non-finite correction")
    block = delta.reshape(frames, -1)
    for step in range(12):
        i, j = np.unravel_index(np.abs(block).argmax(), block.shape)
        if abs(block[i, j]) < .16:
            return True
        coeff = block[:, j]/block[i, j]
        basis = block[i].copy()
        for sign in (1, -1):
            seq = np.maximum(sign*coeff, 0)
            peak = seq.max()
            if peak*np.max(abs(basis)) < .015:
                continue
            if len(shapes) >= 256 or len(xy)*(len(shapes)+1) > 750000:
                return False
            clip.morphs[len(shapes)] = (seq/peak).astype("<f4")
            shapes.append((next(ids), f"Fit {step+1} {sign:+d}", (basis*sign*peak).reshape(-1, 2)))
        block -= coeff[:, None]*basis
    return bool(np.max(np.abs(block)) < .16)
