"""Switchable native playback for a statically recognized, single mesh draw loop."""
import json
from string import Template, digits

from .scenejs import (FUNCTIONS, Program, ancestor, args, callee, children, field, inside,
                      loop_source, member, operator, text, unwrap, walk)

PROPERTIES = """.addCheckbox({name:'rfpkgNative',label:'RFPKG · 原生木偶播放 / Native playback',value:true})
.addCheckbox({name:'rfpkgLive',label:'RFPKG · 实时骨骼与形变 / Live bones and shapes',value:true})
"""
BRIDGE = Template("""
let rfpkgActive = false;
let rfpkgTracks = [], rfpkgLinks = [], rfpkgHidden = [];
const rfpkgShapes = $shapes;
const rfpkgRuns = $runs;
let rfpkgRig, rfpkgEnabled = true;
function rfpkgSample(rig, enabled) {
    // Capture transient controls before the solver or caller restores them.
    rfpkgEnabled = enabled;
    if (!enabled || !scriptProperties.rfpkgLive || !scriptProperties.rfpkgNative) return rig;
    if (rig !== rfpkgRig) {
        rfpkgRig = rig;
        for (const group of rfpkgShapes) {
            group.control = (rig.constraints || []).find(c => c && c.data && c.data.name === group.name &&
                c.data.animation && c.data.animation.name === group.animation);
        }
    }
    for (const group of rfpkgShapes) {
        const pose = group.control && group.control.pose;
        group.frame = pose && typeof pose.time === 'number' ? pose.time * group.fps : 0;
        group.weight = pose ? (typeof pose.mix === 'number' ? pose.mix : 1) : 0;
    }
    return rig;
}
function rfpkgDraw(first) {
    if (first) {
        const layers = $ids.map(id => thisScene.getLayerByID(id));
        // Validate the complete source order before switching any renderer.
        const original = $collection.slice();
        const compatible = !rfpkgRuns.length || (original.length === rfpkgRuns.length &&
            rfpkgRuns.every((run, i) => original[i] && original[i].page === run.page));
        const native = layers.filter((layer, i) => $scripted.indexOf(i) < 0);
        rfpkgTracks = scriptProperties.rfpkgNative && compatible ? native.map(layer =>
            layer && layer.getAnimationLayer && layer.getAnimationLayer($primary)) : [];
        rfpkgActive = layers.every(layer => layer) && native.length > 0 &&
            rfpkgTracks.length === native.length && rfpkgTracks.every(track =>
            track && track.fps > 0 && track.pause && track.setFrame);
        if (rfpkgActive && scriptProperties.rfpkgLive) {
            rfpkgActive = rfpkgShapes.every(group => group.curves.every(curve =>
                layers[curve.part].setBlendShapeWeight));
        }
        rfpkgLinks = [];
        rfpkgHidden = layers.filter((layer, i) => layer && (!rfpkgActive || $scripted.indexOf(i) >= 0));
        if (!rfpkgActive) {
            for (const layer of layers) if (layer) layer.visible = false;
            return false;
        }
        for (const track of rfpkgTracks) track.pause();
        $collection.length = 0;
        for (let i = 0; i < layers.length; i++) {
            const layer = layers[i];
            const runIndex = rfpkgRuns.findIndex(r => r.scripted && r.start <= i && i < r.end);
            if (runIndex === -1) {
                $collection.push({$prop:$wrapper(layer), rfpkgShown:layer.visible});
                continue;
            }
            const run = rfpkgRuns[runIndex];
            if (i === run.start) {
                const part = original[runIndex];
                part.rfpkgClipped = true;
                part.rfpkgShown = layers.slice(run.start, run.end).some(item => item.visible);
                $collection.push(part);
            }
            layer.visible = false;
        }
        if (scriptProperties.rfpkgLive && $skeleton.findBone) {
            for (const name of $bones) {
                const joint = $skeleton.findBone(name);
                if (!joint || !joint.parent) continue;
                const targets = [];
                for (const layer of native) {
                    if (!layer.getBoneIndex || !layer.setLocalBoneTransform) continue;
                    const index = layer.getBoneIndex(name);
                    if (index >= 0) targets.push({layer, index});
                }
                if (targets.length) rfpkgLinks.push({joint, targets});
            }
        }
        for (const group of rfpkgShapes) {
            for (const curve of group.curves) curve.layer = layers[curve.part];
        }
    }
    // A reset or another script can restore the editor's serialized visibility.
    for (const layer of rfpkgHidden) if (layer.visible) layer.visible = false;
    if (!rfpkgActive) return false;
    const rfpkgClock = $entry;
    if (rfpkgClock && rfpkgClock.animation && rfpkgClock.animation.duration > 0) {
        const time = rfpkgClock.trackTime % rfpkgClock.animation.duration;
        for (const track of rfpkgTracks) track.setFrame(time * track.fps);
    }
    if (!scriptProperties.rfpkgLive || !rfpkgEnabled) return !rfpkgRuns.length;
    for (const link of rfpkgLinks) {
        const pose = link.joint.appliedPose, parent = link.joint.parent.appliedPose;
        if (!pose || !parent) continue;
        const det = parent.a*parent.d - parent.b*parent.c;
        if (Math.abs(det) < 1e-6) continue;
        const x = (pose.worldX-parent.worldX)*$unit, y = (pose.worldY-parent.worldY)*$unit;
        const transform = new Mat4([
            (parent.d*pose.a-parent.b*pose.c)/det, (parent.a*pose.c-parent.c*pose.a)/det, 0, 0,
            (parent.d*pose.b-parent.b*pose.d)/det, (parent.a*pose.d-parent.c*pose.b)/det, 0, 0,
            0, 0, 1, 0, (parent.d*x-parent.b*y)/det, (parent.a*y-parent.c*x)/det, 0, 1
        ]);
        for (const target of link.targets) target.layer.setLocalBoneTransform(target.index, transform);
    }
    for (const group of rfpkgShapes) {
        if (!group.control) continue;
        const frame = Math.floor(group.frame), t = group.frame - frame;
        for (const curve of group.curves) {
            const i = frame - curve.start;
            const a = curve.data[i] || 0, b = curve.data[i+1] || 0;
            curve.layer.setBlendShapeWeight(curve.index, group.weight * (a + t * (b - a)));
        }
    }
    return !rfpkgRuns.length;
}
""")


def collect_shapes(shapes, part, clips, rig, primary):
    """Preserve each model's own indices. Never include fitted correction tracks."""
    animations = {c.get("animation") for c in rig.get("constraints", ()) if c.get("type") == "slider"}
    for clip in clips:
        if clip.name == primary or clip.name not in animations:
            continue
        for index, values in clip.morphs.items():
            nz = values.nonzero()[0]
            if not len(nz):
                continue
            start, end = int(nz[0]), int(nz[-1])+1
            curves = shapes.setdefault(clip.name, dict(fps=clip.fps, curves=[]))["curves"]
            curves.append(dict(part=part, index=index, start=start,
                               data=[round(float(x), 6) for x in values[start:end]]))


def live_bindings(source, code, skeleton, primary, rig, shapes, program=None):
    """Select controls by their data links. Ignore comments and unresolved expressions."""
    program = program or Program(source)
    animations = rig.get("animations", {})
    active, selected, prefixes, groups = set(), set(), set(), []
    bones = {b["name"] for b in rig.get("bones", ())}
    for call in program.nodes["call_expression"]:
        params = args(call)
        name = callee(call)
        if not params:
            continue
        if name.endswith(".setAnimation") and len(params) >= 2:
            track = text(program.resolve(params[0]))
            if track.isdecimal() and track.strip("0"):
                clip = program.literal(params[1])
                selected.update(animations.get(clip, {}).get("bones", {}))
        if name.endswith(".find") and program.name(field(call, "function")) == skeleton+".constraints.find":
            predicate = program.resolve(params[0])
            if predicate.type not in ("arrow_function", "function_expression"):
                continue
            keys = children(field(predicate, "parameters")) or [field(predicate, "parameter")]
            receiver = member(keys[0])
            for expr in walk(field(predicate, "body")):
                if expr.type != "binary_expression" or operator(expr) not in ("==", "==="):
                    continue
                left, right = field(expr, "left"), field(expr, "right")
                for a, b in ((left, right), (right, left)):
                    if program.name(a) == receiver+".data.name":
                        active.add(program.literal(b))
        value = program.resolve(params[0])
        if operator(value) == "+":
            prefix = program.literal(field(value, "left"))
            if prefix:
                prefixes.add(prefix)
        elif program.literal(value) in bones:
            selected.add(program.literal(value))
    for constraint in rig.get("constraints", ()):
        if constraint["type"] == "slider":
            name, animation = constraint["name"], constraint.get("animation")
            if name in active or name not in animations[primary].get("slider", {}):
                selected.update(animations.get(animation, {}).get("bones", {}))
            if name in active and animation in shapes:
                groups.append(dict(name=name, animation=animation, **shapes[animation]))
        elif constraint["type"] == "transform":
            selected.update(constraint["bones"])
        elif constraint["type"] == "physics":
            selected.add(constraint["bone"])
    selected.update(name for name in bones if name[-1:].isdigit() and name.rstrip(digits) in prefixes)
    return sorted(selected), groups


def clipping_runs(rig, batches):
    """Map static splits back to contiguous source draws, including repeated pages."""
    skins = rig["skins"]
    skin = (next(s["attachments"] for s in skins if s["name"] == "default")
            if isinstance(skins, list) else skins["default"])
    protected = set()
    active = False
    end = None
    for slot in rig["slots"]:
        name = slot["name"]
        item = skin.get(name, {}).get(slot.get("attachment")) or {}
        if item.get("type") == "clipping" and not active:
            active, end = True, item.get("end")
        elif active:
            protected.add(name)
            if name == end:
                active = False
    # Keep the whole atlas page on the same material and coordinate transform.
    pages = {page for page, group in batches if any(s.name in protected for s in group)}
    if not pages:
        return []
    runs = []
    for i, (page, _) in enumerate(batches):
        if not runs or runs[-1]["page"] != page:
            runs.append(dict(page=page, start=i, scripted=page in pages))
        runs[-1]["end"] = i+1
    return runs


def assignment(node):
    owner = node.parent
    if owner.type == "variable_declarator":
        return member(field(owner, "name"))
    if owner.type == "assignment_expression":
        return member(field(owner, "left"))
    return ""


def renderer(p):
    """Prove the creation, update and visibility writes refer to one collection."""
    models = [n for n in p.calls("createModelData") if callee(n) == "thisScene.createModelData"]
    layers = [n for n in p.calls("createLayer") if callee(n) == "thisScene.createLayer"]
    if len(models) != 1 or len(layers) != 1:
        return None
    model, layer = models[0], layers[0]
    dest = assignment(model)
    if dest.count(".") != 1 or layer.parent.type != "arguments":
        return None
    item = dest.split(".")[0]
    wrapper = layer.parent.parent
    target = assignment(wrapper)
    if (not callee(wrapper) or len(args(wrapper)) != 1 or target.count(".") != 1
            or not target.startswith(item+".") or not args(layer)):
        return None
    prop = target.split(".")[1]
    if not any(text(field(pair, "key")).strip("'\"") == "model" and member(field(pair, "value")) == dest
               for pair in children(args(layer)[0])):
        return None
    method = ancestor(model, FUNCTIONS)
    params = children(field(method, "parameters"))
    body = field(method, "body")
    method_name = member(field(method, "name")) or (assignment(method) if method else "")
    if not body or body.type != "statement_block" or not method_name or len(params) != 1:
        return None
    flag = member(params[0])
    branch = ancestor(model, {"if_statement"})
    loop, collection = loop_source(model, item)
    if (not collection or "." in collection or not inside(loop, body) or not inside(branch, loop)
            or not flag or member(unwrap(field(branch, "condition"))) != flag
            or not inside(layer, field(branch, "consequence")) or not inside(model, field(branch, "consequence"))
            or not any(callee(c) == dest+".applyData" and inside(c, field(branch, "alternative"))
                       for c in p.calls("applyData"))):
        return None
    if not any(callee(c) == method_name and args(c) and text(p.resolve(args(c)[0])) == "true"
               for c in p.nodes["call_expression"]):
        return None
    if p.scope(wrapper, callee(wrapper)) != p.root:
        return None
    if any(inside(n, loop) and ancestor(n, FUNCTIONS) == method
           for kind in ("continue_statement", "break_statement", "return_statement")
           for n in p.nodes[kind]):
        return None
    if not any(callee(c) == collection+".push" and p.scope(c, collection) == p.scope(loop, collection)
               for c in p.calls("push")):
        return None
    visible = []
    for store, lhs, _ in p.visibility():
        obj, _, attr = lhs.rpartition(".")
        if attr == prop and obj and p.identity(store, lhs) == p.identity(layer, target):
            visible.append((store, obj))
    if len(visible) != 1:
        return None
    return body, flag, loop, item, collection, prop, callee(wrapper), visible[0]


def clip_edits(p, body, loop, item):
    """Only skip geometry when the original clip-end/continue path is unambiguous."""
    def before(node):
        return inside(node, body) and node.end_byte < loop.start_byte

    if not (any(before(n) for n in p.calls("clipStart"))
            and any(before(n) and callee(n).split(".")[-1].startswith("clipTriangles")
                    for n in p.nodes["call_expression"])
            and any(text(field(pair, "key")) == "page" for pair in p.nodes["pair"])):
        return None
    skips = []
    for n in p.nodes["if_statement"]:
        if not before(n):
            continue
        condition = unwrap(field(n, "condition"))
        if operator(condition) != "!":
            continue
        var = member(field(condition, "argument"))
        block = children(field(n, "consequence"))
        if (not var or len(block) != 2 or block[-1].type != "continue_statement"
                or not any(inside(c, block[0]) for c in p.calls("clipEnd"))):
            continue
        if any(before(m) and member(m) == var+".part" for m in p.nodes["member_expression"]):
            skips.append((condition.end_byte, " || (rfpkgActive && !"+var+".part.rfpkgClipped)"))
    if len(skips) != 1 or loop.type != "for_in_statement" or field(loop, "body").type != "statement_block":
        return None
    return skips+[(field(loop, "body").start_byte+1, "\n if (rfpkgActive && !"+item+".rfpkgClipped) continue;\n")]


def control_guard(p, call):
    """Identify a shared flag guarding both pose edits and their restoration."""
    scope = ancestor(call, FUNCTIONS)
    if not scope:
        return "true"
    guarded = set()
    for branch in p.nodes["if_statement"]:
        if branch.start_byte < call.end_byte:
            continue
        cond = unwrap(field(branch, "condition"))
        action = field(branch, "consequence")
        if operator(cond) == "!" and action and action.type == "return_statement":
            guarded.add(member(field(cond, "argument")))
    ids = [member(unwrap(field(n, "condition"))) for n in p.nodes["if_statement"]
           if inside(n, scope) and n.end_byte <= call.start_byte]
    for decl in p.nodes["variable_declarator"]:
        name = member(field(decl, "name"))
        if (inside(decl, scope) and decl.end_byte < call.start_byte and name and ids.count(name) >= 2
                and member(field(decl, "value")) in guarded
                and ancestor(decl, {"statement_block"}) == ancestor(call, {"statement_block"})):
            return name
    return "true"


def adapt(source, code, layers, primary, rig, unit, shapes=None, runs=(), *, original_default=False, program=None):
    """Rewrite only a proven renderer, using UTF-8 syntax-node boundaries."""
    if not primary or "rfpkg" in code.lower() or not layers:
        return None
    if any([a["name"] for a in layer.get("animationlayers", ()) if a.get("visible")] != [primary]
           for layer in layers):
        return None
    try:
        p = program or Program(source)
    except ValueError:
        return None
    plan = renderer(p)
    if not plan or any(p.literal(n) in ("rfpkgLive", "rfpkgNative") for n in p.nodes["string"]):
        return None
    body, flag, loop, item, collection, prop, wrapper, (store, owner) = plan
    finish = []
    for n in p.calls("finish"):
        decl = ancestor(n, {"variable_declarator"})
        if (decl and member(field(decl, "name")) == "scriptProperties" and ancestor(decl, {"export_statement"})
                and any(callee(c) == "createScriptProperties" for c in walk(n) if c.type == "call_expression")):
            finish.append(field(field(n, "function"), "object").end_byte)
    entries = [n for n in p.calls("setAnimation") if args(n) and text(p.resolve(args(n)[0])) == "0"]
    skeletons = [n for n in p.nodes["new_expression"] if callee(n).endswith(".Skeleton")]
    if len(finish) != 1 or len(entries) != 1 or len(skeletons) != 1:
        return None
    entry, skeleton = assignment(entries[0]), assignment(skeletons[0])
    # The playback helper lives at module scope. Never capture a shadowing local.
    bindings = [(entry, entries[0]), (skeleton, skeletons[0]), (collection, loop)]
    if any(not name or p.scope(site, name) != p.root for name, site in bindings):
        return None
    reserved = {"first", "layers", "layer", "targets", "track", "name", "joint", "index",
                "original", "native", "compatible", "run", "runIndex", "part", "i"}
    if any(n.split(".")[0] in reserved for n in (entry, skeleton, collection, wrapper)):
        return None
    selected, groups = live_bindings(source, code, skeleton, primary, rig, shapes or {}, p)
    controls = PROPERTIES.replace("value:true", "value:false", 1) if original_default else PROPERTIES
    rhs = field(store, "right")
    edits = [(finish[0], controls), (body.start_byte+1, "\n if (rfpkgDraw("+flag+")) return;\n"),
             (rhs.start_byte, "(!rfpkgActive || "+owner+".rfpkgShown) && ("), (rhs.end_byte, ")")]
    scripted = [i for run in runs if run["scripted"] for i in range(run["start"], run["end"])]
    if runs:
        extra = clip_edits(p, body, loop, item)
        if not extra or len(scripted) == len(layers):
            return None
        edits.extend(extra)
        groups = [dict(g, curves=[c for c in g["curves"] if c["part"] not in scripted]) for g in groups]
        groups = [g for g in groups if g["curves"]]
    if groups:
        calls = [n for n in p.calls("updateWorldTransform") if callee(n) == skeleton+".updateWorldTransform"]
        if len(calls) != 1 or len({g["animation"] for g in groups}) != len(groups):
            return None
        receiver = field(field(calls[0], "function"), "object")
        edits.extend([(receiver.start_byte, "rfpkgSample("),
                      (receiver.end_byte, ", "+control_guard(p, calls[0])+")")])
    bridge = BRIDGE.substitute(ids=json.dumps([str(o["id"]) for o in layers]), primary=json.dumps(primary),
                               runs=json.dumps(runs), scripted=json.dumps(scripted), prop=json.dumps(prop),
                               collection=collection, wrapper=wrapper, bones=json.dumps(selected),
                               shapes=json.dumps(groups, separators=(",", ":"), allow_nan=False),
                               skeleton=skeleton, entry=entry, unit=json.dumps(unit))
    return p.apply(edits+[(len(p.raw), "\n"+bridge)])
