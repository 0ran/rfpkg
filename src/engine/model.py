"""Read compiled Wallpaper Engine puppet models."""
import json
import struct
from dataclasses import dataclass, field

import numpy as np


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def bone_angles(matrices):
    # ZYX decomposition. Preserve the exact zero Y of planar bones.
    return np.column_stack((np.arctan2(matrices[:, 2, 1], matrices[:, 2, 2]),
                            np.arctan2(-matrices[:, 2, 0], np.hypot(matrices[:, 0, 0], matrices[:, 1, 0])),
                            np.arctan2(matrices[:, 1, 0], matrices[:, 0, 0])))


def bone_matrices(angles):
    x, y, z = angles.T
    cy, sy = np.cos(y), np.sin(y)
    cx, sx, cz, sz = np.cos(x), np.sin(x), np.cos(z), np.sin(z)
    matrices = np.tile(np.eye(4), (len(angles), 1, 1))
    matrices[:, 0, :3] = np.column_stack((cz*cy, cz*sy*sx-sz*cx, cz*sy*cx+sz*sx))
    matrices[:, 1, :3] = np.column_stack((sz*cy, sz*sy*sx+cz*cx, sz*sy*cx-cz*sx))
    matrices[:, 2, :3] = np.column_stack((-sy, cy*sx, cy*cx))
    return matrices


class Reader:
    def __init__(self, data):
        self.data = data
        self.pos = 0

    def take(self, size):
        start = self.pos
        require(0 <= size <= len(self.data) - start, f"数据块越界：{start}, {size}")
        self.pos += size
        return self.data[start:self.pos]

    def unpack(self, fmt):
        return struct.unpack("<" + fmt, self.take(struct.calcsize("<" + fmt)))

    def count(self):
        return self.unpack("I")[0]

    def byte(self):
        return self.take(1)[0]

    def string(self):
        stop = self.data.index(b"\0", self.pos)
        return self.take(stop + 1 - self.pos)[:-1].decode("utf-8")

    def array(self, dtype, width, size=None):
        if size is None:
            size = self.count()
        values = np.frombuffer(self.take(size), dtype=dtype).reshape(-1, width)
        require(np.isfinite(values).all(), "非有限数值")
        return values

    def matrix(self):
        return self.array("<f4", 4, 64).T.astype(float)


# Supported container, skeleton and clip revision combinations.
REVISIONS = {
    "MDLV0013": ("MDLS0001", "MDLA0001"),
    "MDLV0014": ("MDLS0002", "MDLA0002"),
    "MDLV0016": ("MDLS0002", "MDLA0003"),
    "MDLV0017": ("MDLS0002", "MDLA0004"),
    "MDLV0019": ("MDLS0002", "MDLA0005"),
    "MDLV0021": ("MDLS0003", "MDLA0006"),
    "MDLV0023": ("MDLS0004", "MDLA0006"),
    "MDLV0026": ("MDLS0004", "MDLA0007"),
}


def read_masks(r, faces, version, priorities):
    """Map each mask's target and source draw batches back to mesh vertices."""
    require(r.byte() == 1, "未知的裁剪蒙版绘制段")
    batches = np.frombuffer(r.take(r.count()), "<u4").reshape(-1, 4)
    flat = faces.ravel()
    cursor = 0
    for _, priority, start, size in batches.tolist():
        # A bone with no assigned faces can still have an empty draw batch.
        require(cursor == start and size % 3 == 0,
                "裁剪蒙版绘制范围异常")
        priorities.extend([priority if priority < 2**31 else priority-2**32] * (size//3))
        cursor += size
    require(cursor == len(flat), "蒙版绘制范围与网格不一致")

    def vertex_set():
        count = r.count()
        require(0 < count <= len(batches), "裁剪蒙版绘制数量异常")
        result = set()
        for _ in range(count):
            index = r.count()
            require(index < len(batches), "裁剪蒙版绘制索引越界")
            _, _, start, size = batches[index].tolist()
            result.update(flat[start:start+size].tolist())
        require(result, "裁剪蒙版只引用了空绘制批次")
        return result

    masks = {}
    count = 0 if version == "MDLV0021" else r.count()
    for _ in range(count):
        uid, texture, flags = r.unpack("Q")[0], r.string(), r.count()
        require(uid and flags == 0 and texture.startswith("masks/clipping_mask_"),
                "裁剪蒙版含未适配的选项")
        targets, sources = vertex_set(), vertex_set()
        if uid not in masks:
            masks[uid] = (texture, set(), sources)
        name, vertices, reference = masks[uid]
        require(name == texture and sources == reference, "裁剪蒙版引用不一致")
        vertices.update(targets)
    # Paint coverage may include the target batch itself.
    # Only the first batch list assigns the mask to islands in PUED.
    for _, targets, sources in masks.values():
        sources.difference_update(targets)
        require(sources, "裁剪蒙版没有独立的来源网格")
    if version == "MDLV0026":
        require(r.take(8) == bytes(8), "绘制段含未知扩展")
    return masks


@dataclass
class Clip:
    uid: int
    name: str
    mode: str
    fps: float
    length: int
    tracks: np.ndarray
    enabled: list[bool]
    alpha: object
    events: list
    wrapped: bool
    priority: object = None
    controllers: tuple = ()
    morphs: dict = field(default_factory=dict)
    morph_scale: float = 0.
    blends: tuple = ()
    textures: tuple = ()


def scalar_tracks(r, n, samples, label):
    tracks = []
    for index in range(n):
        require(r.count() == 0, f"第 {index+1} 根骨骼的{label}标记异常")
        values = r.array("<f4", 1).ravel()
        require(len(values) == samples, f"第 {index+1} 根骨骼的{label}帧数不一致")
        tracks.append(values)
    return np.stack(tracks)


def read_clip(r, count, version, controller_count=0, terminal=None, links=0, channelmap=False):
    uid = r.unpack("Q")[0]
    name, mode = r.string(), r.string()
    fps, length, flags, n = r.unpack("fIII")
    require(n == count and flags in (0, 4), f"不支持的轨道：{name}，标记 {flags}，骨骼 {n}/{count}")
    require(0 < fps and np.isfinite(fps), f"动画 {uid} 帧率 {fps:g} 无效")
    require(mode in {"loop", "mirror", "single"} and length > 0, f"不支持的播放模式：{mode}")
    samples = length + (0 if flags == 4 else 1)
    tracks, enabled = [], []
    for index in range(n):
        offset = r.pos
        marker = r.count()
        # MDLA0006 uses marker 1 for disabled bones. Their samples
        # still occupy the full track and must remain editable if re-enabled.
        require(marker == 0 or (version <= "MDLA0006" and marker == 1),
                f"{version} 动画 {name} (ID {uid}) 第 {index+1} 根骨骼"
                f"偏移 {offset} 处有未知轨道标记 {marker}")
        enabled.append(marker == 0)
        values = r.array("<f4", 9)
        require(len(values) == samples, f"动画 {uid} 第 {index+1} 根骨骼采样数 {len(values)}，预期 {samples}")
        tracks.append(values)
    controllers = []
    for _ in range(controller_count):
        marker = r.count()
        values = r.array("<f4", 9)
        require(marker in (0, 1) and len(values) == samples and
                np.allclose(values[:, 6:], 1, atol=1e-6, rtol=0), "IK 控制器轨道异常")
        controllers.append((marker == 0, values[:, :6]))
    def weights(size):
        result = []
        for _ in range(size):
            marker = r.count()
            values = r.array("<f4", 1).ravel()
            require(marker in (0, 1) and len(values) == samples, "混合轨标记或采样数异常")
            result.append((marker == 0, values))
        return tuple(result)

    blends = weights(links)
    channels = r.count()
    require(channels == int(channelmap), "附加纹理轨与网格数量不一致")
    textures = weights(channels)
    alpha = priority = None
    if version >= "MDLA0003" and r.byte():
        alpha = scalar_tracks(r, n, samples, "透明度")
    morphs, scale = {}, 0.
    if version >= "MDLA0004":
        marker = r.byte()
        require(marker in (0, 1), "未知形变动画标记")
        if marker:
            batches, scale, size = r.unpack("IfH")
            require(batches == 1 and size and np.isfinite(scale), "未知形变动画布局")
            for _ in range(size):
                index = r.unpack("H")[0]
                values = r.array("<f4", 1).ravel()
                require(index not in morphs and len(values) == samples, "形变轨道重复或采样数异常")
                morphs[index] = values
        if version >= "MDLA0005":
            require(not any(r.take(24)), f"动画 {uid} 含未适配的附加通道")
    if version >= "MDLA0006":
        marker = r.byte()
        require(marker in (0, 1), f"动画 {uid} 的绘制优先级标记异常：{marker}")
        if marker:
            priority = scalar_tracks(r, n, samples, "绘制优先级")
    events = []
    # Some MDLA0006 exports share the last zero of an empty event count
    # with EOF. Only accept an all-zero terminal count, never a short event.
    if (version == "MDLA0006" and terminal == len(r.data)-1 == r.pos+3
            and alpha is not None and r.data[r.pos:] == bytes(4)):
        r.take(3)
        event_count = 0
    else:
        event_count = r.count() if version >= "MDLA0003" else 0
    for _ in range(event_count):
        r.take(4)  # time in seconds, frame number is also present in the JSON payload
        event = json.loads(r.string())
        require(isinstance(event, dict) and "frame" in event, "动画事件缺少帧号")
        events.append(event)
    if version == "MDLA0007":
        require(r.count() == 0, "动画含额外扩展")
    return Clip(uid, name, mode, fps, length, np.stack(tracks), enabled, alpha, events,
                flags == 4, priority, tuple(controllers), morphs, scale, blends, textures)


class Model:
    @property
    def supplemental(self):
        """Compiled channels whose full PUED authoring schema is not known."""
        return [label for active, label in ((self.channelmap is not None, "纹理切换"),
                                            (self.links, "骨骼混合")) if active]

    def channel_data(self):
        # Separate from PUED. Include bone indices, not regenerated editor IDs.
        def tracks(values):
            return [dict(enabled=active, samples=v.tolist()) for active, v in values]
        return dict(channelmap=self.channelmap,
                    bone_links=[dict(bone=a, target=b) for a, b in self.links],
                    clips=[dict(id=c.uid, fps=c.fps, length=c.length, wrapped=c.wrapped,
                                blends=tracks(c.blends), textures=tracks(c.textures)) for c in self.clips])

    def __init__(self, data):
        r = Reader(data)
        self.version = r.string()
        require(self.version in REVISIONS, f"未适配的 MDL 版本 {self.version}")
        skeleton, animation = REVISIONS[self.version]
        layout, materials, meshes = r.unpack("III")
        require(materials == 1 and (meshes == 1 or
                (meshes == 2 and self.version in ("MDLV0016", "MDLV0019") and layout == 0x01800009)),
                f"未知材质和网格组合 {materials} / {meshes}")
        self.channelmap = None
        require(layout in (9, 0x01800009), f"未适配的木偶格式 0x{layout:08X}")
        self.attachments, self.clips, self.controllers, self.iksets = [], [], [], []
        self.shapes, self.links, self.face_priorities = [], [], []
        self.skinning = layout != 9
        self.material = r.string()
        self.mesh_flags = r.count()
        if self.version >= "MDLV0017":
            r.take(24)  # bounds
        if self.version >= "MDLV0016":
            layout = r.count()
        if not self.skinning:
            require(layout in (9, 15) and not self.mesh_flags, "未知静态木偶格式")
            v = r.array("<f4", 5 if layout == 9 else 12)
            self.position, self.uv = v[:, :3], v[:, -2:]
            self.faces = r.array("<u2", 3)
            require(len(self.faces) and self.faces.max() < len(v), "静态三角形引用越界")
            tail = r.take(len(data)-r.pos)
            require((len(tail) == (7 if self.version >= "MDLV0023" else 1) or
                     (self.version == "MDLV0013" and len(data) % 1048576 == 0 and 0 < len(tail) <= 1048576))
                    and not any(tail), "静态网格含未适配的扩展")
            self.n, self.parents, self.names, self.masks = 0, [], [], {}
            self.local_angles = np.empty((0, 3))
            return
        morph = layout == 0x0181000E and bool(self.mesh_flags & 0x1000)
        require((morph or layout in (0x01800009, 0x0180000F))
                and not self.mesh_flags & ~(0x100C if morph else 0xC),
                f"{self.version} 未支持的顶点格式 0x{layout:08X}，网格标记 0x{self.mesh_flags:X}")
        # Position, optional normal and signed tangent, then four bone indices,
        # four weights and UV. Draw options do not change this stride.
        width = 21 if morph else 13 if layout == 0x01800009 else 20
        raw = r.take(r.count())
        require(raw and len(raw) % (4 * width) == 0, "顶点缓冲区长度与布局不符")
        vertex = np.frombuffer(raw, "<f4").reshape(-1, width)
        self.indices = vertex.view("<i4")[:, -10:-6]
        self.weights, self.uv = vertex[:, -6:-2], vertex[:, -2:]
        self.faces = r.array("<u2", 3)
        require(len(self.faces) and self.faces.max() < len(vertex), "三角形引用越界")
        # Preserve the exact stored weights, including non-normalized paint.
        require(np.isfinite(vertex).all() and np.all((self.weights >= 0) & (self.weights <= 1))
                and np.allclose(self.weights.sum(axis=1), 1, atol=.02 if morph else .0001, rtol=0),
                "无效蒙皮权重")
        self.position = vertex[:, :3]
        if meshes == 2:
            material = r.string()
            require(material.endswith("_channelmap.json") and r.unpack("II") == (2, 1),
                    "未知附加网格材质")
            if self.version == "MDLV0019":
                r.take(24)
            require(r.count() == 0x800021, "未知纹理通道网格格式")
            uv = r.array("<f4", 11)
            faces = r.array("<u2", 3)
            require(len(faces) and faces.max() < len(uv), "纹理通道网格索引越界")
            self.channelmap = dict(material=material, vertices=uv.tolist(), faces=faces.tolist())
        if self.version >= "MDLV0021" and r.byte():
            require(r.count() == 1, "含多个源几何段")
            self.position = r.array("<f4", 3)
            require(len(self.position) == len(vertex), "源坐标长度不一致")
        # A nonzero mask count also occurs with mesh flags 0.
        self.masks = read_masks(r, self.faces, self.version, self.face_priorities) if self.version >= "MDLV0021" else {}
        require(data.startswith(skeleton.encode() + b"\0", r.pos),
                f"{self.version} 偏移 {r.pos} 处未找到 {skeleton}，网格可能含扩展")
        self.editor = None
        while r.pos < len(data) - 1:
            # Some revision 13 files are zero-padded to the next MiB.
            if (self.version == "MDLV0013" and len(data) % 1048576 == 0
                    and len(data) - r.pos <= 1048576 and data[r.pos] == 0):
                require(not data[r.pos:].strip(b"\0"), "旧版模型填充区含非零数据")
                r.pos = len(data) - 1
                break
            tag, end = r.string(), r.count()
            require(r.pos < end <= len(data), f"无效的 {tag} 区间")
            if tag == skeleton:
                self.read_bones(r, tag)
            elif tag == "MDAT0001":
                for _ in range(r.unpack("H")[0]):
                    parent = r.unpack("H")[0]
                    require(parent < self.n, "挂点父级越界")
                    self.attachments.append((parent, r.string(), r.matrix()))
            elif tag == animation:
                count = r.count()
                for i in range(count):
                    self.clips.append(read_clip(r, self.n, tag, len(self.controllers),
                                                end if i == count-1 else None, len(self.links),
                                                self.channelmap is not None))
                if tag == "MDLA0007":
                    require(r.take(12) == bytes(12), "MDLA0007 含未支持的尾部数据")
            elif tag == "MDMP0001":
                require(morph and not self.shapes, "形变段与网格布局不匹配")
                self.read_shapes(r, vertex[:, 3])
                if self.channelmap and self.version == "MDLV0019":
                    require(r.take(2) == bytes(2), "未知附加网格形变")
            elif tag == "MDLE0002":
                require(r.count() == self.n * 64, "编辑姿势尺寸错误")
                self.editor = np.stack([r.matrix() for _ in range(self.n)])
            else:
                raise ValueError(f"未适配的数据段 {tag}，保留原始模型")
            require(r.pos == end, f"{tag} 终点不匹配：{r.pos} / {end}")
        require(r.take(1) == b"\0", "文件尾异常")
        require(morph == bool(self.shapes), "形变顶点缺少形变数据")
        for clip in self.clips:
            if clip.morphs:
                require(max(clip.morphs) < len(self.shapes) and clip.morph_scale == self.shape_scale,
                        "形变动画与形变表不匹配")
        if self.editor is None:
            self.editor = self.local.copy()
        self.local_angles = bone_angles(self.editor)
        rigid = bone_matrices(self.local_angles)
        rigid[:, :3, 3] = self.editor[:, :3, 3]
        require(np.allclose(self.editor, rigid, atol=1e-5, rtol=0),
                "编辑姿势含缩放或剪切，暂不支持")
        # Do not accumulate float32 scale drift along long parent chains.
        self.world = rigid.copy()
        for i, p in enumerate(self.parents):
            if p >= 0:
                self.world[i] = self.world[p] @ rigid[i]
        self.world_angles = bone_angles(self.world)
        # A target follows the editor end bone, before the reference pose.
        # Pole controllers use their own matrix. Keep animation offsets relative
        # to this editor space, not to the posed target in the compiled skeleton.
        for ctrl in self.controllers:
            if ctrl["type"] == 0:
                ctrl["matrix"] = self.world[ctrl["bone"]].copy()
            mat = ctrl.pop("matrix")
            angles = bone_angles(mat[None])[0]
            require(np.allclose(bone_matrices(angles[None])[0, :3, :3], mat[:3, :3],
                                atol=1e-5, rtol=0), "IK 控制器姿势异常")
            ctrl["base"] = np.r_[mat[:3, 3], angles]
        self.relative = np.linalg.inv(rigid) @ self.local
        require(len({c.uid for c in self.clips}) == len(self.clips), "重复动画 ID")

    def read_shapes(self, r, indices):
        count, scale, size = r.unpack("HfI")
        require(count and np.isfinite(scale) and scale > 0 and 0 < size <= len(indices)
                and np.all(indices >= 0) and
                np.array_equal(np.sort(indices[indices > 0]), np.arange(1, size+1)),
                "形变顶点索引不连续或重复")
        self.shape_index = indices.astype(int)
        self.shape_scale = scale
        seen = set()
        for _ in range(count):
            uid, name = r.unpack("Q")[0], r.string()
            delta = r.array("<i2", 3)
            alpha = r.array("<i2", 1).ravel()
            require(uid not in seen and len(delta) == len(alpha) == size and np.all(alpha >= 0),
                    "形变顶点数据异常")
            seen.add(uid)
            self.shapes.append((uid, name, delta.astype(float)*(scale/32767.), alpha/32767.))

    def read_bones(self, r, version):
        self.n = r.count()
        require(0 < self.n <= 4096 and self.indices.min() >= 0 and
                self.indices.max() < self.n, "骨骼索引越界")
        self.names, self.parents, self.settings, matrices = [], [], [], []
        for index in range(self.n):
            self.names.append(r.string())
            _, parent, size = r.unpack("IiI")
            require(-1 <= parent < index and size == 64, "不支持的骨架层级")
            self.parents.append(parent)
            matrices.append(r.matrix())
            extra = r.string()
            settings = json.loads(extra) if extra else {}
            # tp is a generated tip vector. Some original records contain "-nan(ind)".
            settings.pop("tp", None)
            self.settings.append(settings if "ik" in settings else {})
        self.local = np.stack(matrices)
        if version == "MDLS0001":
            self.priority = [0] * self.n
            return
        seen = set()
        for _ in range(r.unpack("H")[0]):
            name = r.string()
            bone, kind = r.unpack("II")
            require(bone < self.n and kind in (0, 1) and (bone, kind) not in seen,
                    "IK 控制器引用异常")
            seen.add((bone, kind))
            self.controllers.append(dict(name=name, bone=bone, type=kind, matrix=r.matrix()))
        pose = r.byte()
        require(pose == 0 or (pose == 1 and version == "MDLS0002"), "未知骨骼姿势标记")
        if pose:
            self.editor = np.stack([r.matrix() for _ in range(self.n)])
            for ctrl in self.controllers:
                ctrl["matrix"] = r.matrix()
        for _ in range(r.count()):
            child, slot, parent = r.unpack("III")
            require(child < self.n and parent < self.n and child != parent and slot == len(self.links),
                    "骨骼混合关联异常")
            if version == "MDLS0004":
                require(r.count() == 0, "未知骨骼关联标记")
            self.links.append((child, parent))
        self.read_ik(r)
        require(r.byte() == 1, "缺少骨骼包围盒")
        r.take(self.n * 76)  # hit boxes
        require(r.byte() == 1, "缺少绘制顺序")
        order = r.array("<i4", 1, self.n * 4).ravel()
        require(sorted(order) == list(range(self.n)), "绘制顺序异常")
        if version == "MDLS0002":
            # Only the permutation survives. Space ranks evenly to keep the order.
            depth = np.argsort(order) * 100
        else:
            require(r.byte() == 1, "缺少绘制优先级")
            depth = r.array("<i4", 1, self.n * 4).ravel()
        depth = depth - np.arange(self.n) * 100
        self.priority = [int(depth[i] - (depth[p] if p >= 0 else 0))
                         for i, p in enumerate(self.parents)]

    def read_ik(self, r):
        def short():
            return r.unpack("H")[0]

        count = short()
        require(count == (self.n if self.controllers else 0), "IK 骨骼数量异常")
        r.array("<f4", 1, count * 4)  # derived lengths and child directions
        for parent in range(count):
            for _ in range(short()):
                child = r.count()
                require(child < count and self.parents[child] == parent, "IK 子骨骼不匹配")
                r.array("<f4", 3, 12)
        targets = set()
        for _ in range(short()):
            root, size = r.unpack("II")
            require(root < count and 0 < size <= len(self.controllers), "IK 根节点异常")
            group = dict(bone=root, subbases=[])
            for _ in range(size):
                index = r.count()
                require(index < len(self.controllers) and self.controllers[index]["type"] == 0,
                        "IK 目标索引越界")
                targets.add(self.controllers[index]["bone"])
            for _ in range(short()):
                base = dict(bone=r.count(), chains=[])
                require(base["bone"] < count, "IK 基点越界")
                for _ in range(short()):
                    end, flags, length, limit = r.unpack("IIff")
                    joints = [r.count() for _ in range(short())]
                    require(end in targets and np.isfinite(length) and length >= 0 and
                            np.isfinite(limit) and flags in (1, 3, 5) and
                            len(joints) >= 2 and joints[0] == base["bone"] and joints[-1] == end and
                            all(j < count and self.parents[j] == p for p, j in zip(joints, joints[1:])),
                            "IK 关节链与骨架不一致")
                    base["chains"].append(dict(endbone=end, joints=joints))
                group["subbases"].append(base)
            self.iksets.append(group)
        require(targets == {c["bone"] for c in self.controllers if c["type"] == 0},
                "IK 目标缺失")
