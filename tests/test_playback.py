"""Test the renderer switch using only synthetic bindings and stub layers."""
import json
import shutil
import subprocess
import unittest
from types import SimpleNamespace

import numpy as np

from src.engine.dynamic import code_only
from src.engine.playback import adapt, clipping_runs, collect_shapes, live_bindings


SOURCE = """
export var scriptProperties = createScriptProperties().finish();
let clock, rig, chunks = [];
function setup() {
    rig = new runtime.Skeleton();
    clock = player.setAnimation(0, list[i], true);
    chunks.push({});
    render(true);
}
function render(start) {
    for (const item of chunks) {
        if (start) {
            item.model = thisScene.createModelData({});
            item.layer = wrap(thisScene.createLayer({model:item.model}));
        } else {
            item.model.applyData({});
        }
    }
}
function show() {
    for (const item of chunks) item.layer.visible = anchor.visible !== false;
}
"""


def adapt_test(source):
    layers = [dict(id=i, animationlayers=[dict(name="loop", visible=True)]) for i in (4, 5)]
    return adapt(source, code_only(source), layers, "loop", {}, 1)


class PlaybackTests(unittest.TestCase):
    def test_clipping_range_and_repeated_page(self):
        rig = dict(skins={"default": {"start": {"mask": {"type": "clipping", "end": "end"}}}},
                   slots=[dict(name=n, attachment="mask") for n in ["a", "start", "b", "end", "c", "d"]])
        batches = [(page, [SimpleNamespace(name=name)]) for page, name in
                   [(0, "a"), (1, "b"), (1, "end"), (2, "c"), (1, "d")]]
        runs = clipping_runs(rig, batches)
        self.assertEqual([(r["start"], r["end"], r["scripted"]) for r in runs],
                         [(0, 1, False), (1, 3, True), (3, 4, False), (4, 5, True)])
        rig["slots"][1].pop("attachment")
        self.assertEqual(clipping_runs(rig, batches), [])

    @unittest.skipUnless(shutil.which("node"), "Optional JS runtime")
    def test_clipped_draw_order_and_fallback(self):
        src = SOURCE.replace("chunks.push({});", """
    for (const page of order) {
        const part = {page:page};
        chunks.push(part);
        slots.push({part});
    }""").replace("function render(start) {", """
function render(start) {
    for (const slot of slots) {
        const item = slot;
        clip.clipStart(slot);
        if (!item) { clip.clipEnd(slot); continue; }
        clip.clipTriangles(item.part);
        clip.clipEnd(slot);
    }""")
        runs = [dict(page=i, start=start, end=end, scripted=i==1)
                for i, start, end in [(0, 0, 1), (1, 1, 3), (2, 3, 4)]]
        layers = [dict(id=i, animationlayers=[dict(name="loop", visible=True)]) for i in range(4)]
        js = adapt(src, code_only(src), layers, "loop", {}, 1, runs=runs)
        self.assertIsNotNone(js)
        ambiguous = src.replace("clip.clipStart", "clip.begin")
        self.assertIsNone(adapt(ambiguous, code_only(ambiguous), layers, "loop", {}, 1, runs=runs))
        mock = """
import assert from 'node:assert/strict';
const createScriptProperties = () => ({
    addCheckbox({name,value}) { this[name]=value; return this; }, finish() { return this; }
});
const runtime={Skeleton:class {}}, list=['loop'], i=0, wrap=x=>x, anchor={visible:true};
const player={setAnimation:()=>({animation:{duration:2},trackTime:1})};
const order=mode==='reordered'?[1,0,2]:[0,1,2];
const draws=[], slots=[], frames=[];
let closed=0, created=0, updates=0;
const clip={clipStart(){},clipEnd(){closed++},clipTriangles(p){draws.push(p.page)}};
const layers=[0,1,2,3].map(id=>({id,visible:true,getAnimationLayer:()=>({
    fps:24,pause(){},setFrame(){frames.push(id)}
})}));
const thisScene={getLayerByID:id=>layers[id],
    createModelData:()=>({applyData(){updates++}}), createLayer:()=>({id:10+created++})};
"""
        check = """
if(mode==='off') scriptProperties.rfpkgNative=false;
if(mode==='missing') layers[3].getAnimationLayer=()=>null;
setup(); show();
// Simulate the editor restoring a hidden layer on the following frame.
layers[1].visible=true;
for(let j=0;j<4;j++)render(false);
const mixed=mode==='mixed';
assert.equal(closed,15);
assert.equal(created,mixed?1:3);
assert.equal(updates,4*created);
assert.deepEqual(draws,Array(5).fill(mixed?[1]:order).flat());
assert.deepEqual(frames,mixed?Array(5).fill([0,3]).flat():[]);
assert.deepEqual(chunks.map(p=>p.layer.id),mixed?[0,10,3]:[10,11,12]);
assert.deepEqual(layers.map(l=>l.visible),[mixed,false,false,mixed]);
anchor.visible=false; show();
assert.ok(chunks.every(p=>!p.layer.visible));
"""
        for mode in ("mixed", "off", "reordered", "missing"):
            with self.subTest(mode=mode):
                subprocess.run(["node", "--input-type=module"], input="const mode="+json.dumps(mode)+";\n"+mock+js+check,
                               encoding="utf8", check=True, timeout=10)

    def test_live_selection(self):
        src = """
player.setAnimation(2,'jump',false);
// player.setAnimation(3,'idle',true);
attach('link'+i);
"""
        rig = dict(bones=[dict(name=n) for n in ["link1", "link2", "other"]],
                   animations=dict(jump=dict(bones={"tip": {}}), idle=dict(bones={"other": {}})))
        self.assertEqual(live_bindings(src, code_only(src), "s", "idle", rig, {}),
                         (["link1", "link2", "tip"], []))

    @unittest.skipUnless(shutil.which("node"), "Optional JS runtime")
    def test_transient_sliders(self):
        rig = dict(constraints=[dict(type="slider", name=n, animation=k)
                                for n, k in [("a", "red"), ("b", "blue"), ("c", "loop")]],
                   animations=dict(loop={}, red={}, blue={}))
        layers = [dict(id=i, animationlayers=[dict(name="loop", visible=True)]) for i in (4, 5)]
        shapes = {}
        for part, name in enumerate(("red", "blue", "loop")):
            clip = SimpleNamespace(name=name, fps=20+part*10, morphs={1: np.array([0., 1., .5, 0.])})
            collect_shapes(shapes, part, [clip], rig, "loop")
        self.assertEqual(set(shapes), {"red", "blue"})
        src = SOURCE.replace("render(true);", """
    const a=rig.constraints.find(c=>c.data.name==='a');
    const b=rig.constraints.find(c=>c.data.name==="b");
    rig.updateWorldTransform();
    a.pose.time=0; b.pose.mix=0;
    render(true);""")
        self.assertIsNone(adapt(src+ "\nrig.updateWorldTransform();", code_only(src+"\nrig.updateWorldTransform();"),
                                layers, "loop", rig, 1, shapes))
        js = adapt(src, code_only(src), layers, "loop", rig, 1, shapes)
        mock = """
import assert from 'node:assert/strict';
const createScriptProperties = () => ({
    addCheckbox({name,value}) { this[name]=value; return this; }, finish() { return this; }
});
const values=[], list=['loop'], i=0, wrap=x=>x;
const player={setAnimation:()=>({animation:{duration:2},trackTime:.5})};
const runtime={Skeleton:class {
    constructor() {
        this.constraints=['a','b'].map((name,i)=>({
            data:{name,animation:{name:['red','blue'][i]}},pose:{time:i ? .05 : .025,mix:i ? .4 : 1}
        }));
    }
    updateWorldTransform(){}
}};
const thisScene={getLayerByID:id=>({
    getAnimationLayer:()=>({fps:10,pause(){},setFrame(){}}),
    setBlendShapeWeight(index,weight){values.push([id,index,+weight.toFixed(6)])}
})};
"""
        check = """
setup();
assert.deepEqual(values,[['4',1,.5],['5',1,.3]]);
values.length=0;
rfpkgSample(rig,true); render(false);
assert.deepEqual(values,[['4',1,0],['5',1,0]]);
values.length=0;
rfpkgSample(rig,false); render(false);
assert.deepEqual(values,[]);
scriptProperties.rfpkgLive=false;
rfpkgSample(rig,true); render(false);
assert.deepEqual(values,[]);
"""
        subprocess.run(["node", "--input-type=module"], input=mock+js+check, encoding="utf8",
                       check=True, timeout=10)
        indirect = src.replace("const a=rig.constraints.find(c=>c.data.name==='a');", """
    const key='a', controls=rig.constraints;
    const a=controls.find(row => key === row.data.name);""")
        js = adapt(indirect, code_only(indirect), layers, "loop", rig, 1, shapes)
        subprocess.run(["node", "--input-type=module"], input=mock+js+check, encoding="utf8",
                       check=True, timeout=10)

    def test_recognition(self):
        self.assertIn("rfpkgDraw(start)", adapt_test(SOURCE))
        for text in [SOURCE.replace("render(true)", "render(false)"),
                     SOURCE.replace("wrap(", "("),
                     SOURCE + "thisScene.createLayer({});",
                     SOURCE.replace(".finish()", ".addText({name:'rfpkgLive'}).finish()")]:
            self.assertIsNone(adapt_test(text))

    def test_local_track_is_not_accessible_to_generated_playback(self):
        local = SOURCE.replace("clock = player", "const clock = player")
        self.assertIsNone(adapt_test(local), "a local track cannot be read from a global callback")

    @unittest.skipUnless(shutil.which("node"), "Optional JS runtime")
    def test_playback_and_missing_track(self):
        mock = """
import assert from 'node:assert/strict';
const createScriptProperties = () => ({
    addCheckbox({name,value}) { this[name]=value; return this; }, finish() { return this; }
});
const runtime={Skeleton:class {}}, list=['loop'], i=0, wrap=x=>x, anchor={visible:true};
const player={setAnimation:()=>({animation:{duration:2},trackTime:2.5})};
const tracks=[0,1].map(()=>({fps:24,pause(){this.paused=true},setFrame(f){this.frame=f}}));
const layers=tracks.map((track,index)=>({visible:!index,getAnimationLayer:n=>n==='loop'?track:null}));
let created=0;
const thisScene={getLayerByID:id=>layers[Number(id)-4],
    createModelData:()=>({applyData(){}}), createLayer:()=>{created++;return {}}};
"""
        for case in ("native", "disabled", "missing", "removed"):
            test = """
if (mode==='disabled') scriptProperties.rfpkgNative=false;
if (mode==='missing') layers[1].getAnimationLayer=()=>null;
if (mode==='removed') layers.pop();
setup(); render(false); show();
if (mode==='native') {
    assert.equal(created,0);
    assert.ok(tracks.every(t=>t.paused && t.frame===12));
    assert.deepEqual(layers.map(l=>l.visible),[true,false]);
    anchor.visible=false; show();
} else {
    assert.equal(created,1);
    assert.ok(tracks.every(t=>!t.paused));
    assert.equal(chunks[0].layer.visible,true);
}
assert.ok(layers.every(l=>!l.visible));
"""
            with self.subTest(case=case):
                code = mock + adapt_test(SOURCE) + "const mode=" + json.dumps(case) + ";\n" + test
                subprocess.run(["node", "--input-type=module"], input=code, encoding="utf8",
                               check=True, timeout=10)

        # Minified declarations, an indexed loop, alternate member names and UTF-8 offsets.
        alternate = SOURCE.replace("function render(start)", "function paint(begin)").replace(
            "if (start)", "if (begin)").replace("render(true)", "paint(true)").replace(
            "for (const item of chunks) {", "for(let ix=0;ix<chunks.length;ix++){const item=chunks[ix];")
        alternate = alternate.replace("item.model", "item.surface").replace("item.layer", "item.view")
        alternate = alternate.replace("thisScene.createLayer(", "thisScene . createLayer (")
        alternate = "const title='样例';" + " ".join(alternate.split())
        js = adapt_test(alternate)
        self.assertIsNotNone(js)
        for mode in ("native", "disabled", "missing"):
            verify = test.replace("render(false)", "paint(false)").replace("chunks[0].layer", "chunks[0].view")
            code = mock + js + "const mode=" + json.dumps(mode) + ";\n" + verify
            subprocess.run(["node", "--input-type=module"], input=code, encoding="utf8", check=True, timeout=10)
