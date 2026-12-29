"""Decode TEXV0004 and TEXV0005 textures, sprite sheets and embedded media."""
from io import BytesIO
import json
import os
import shutil
import struct
import zlib

import numpy as np
from PIL import Image
from lz4.block import decompress, LZ4BlockError

from .model import require

FORMATS = {0: "rgba8888", 4: "dxt5", 6: "dxt3", 7: "dxt1", 8: "rg88", 9: "r8"}
BLOCKS = {4: (3, "DXT5"), 6: (2, "DXT3"), 7: (1, "DXT1")}
MAX_PIXELS = 64 * 1024 * 1024


def numbers(stream, count):
    return struct.unpack("<%dI" % count, stream.read(count * 4))


def header(stream):
    magic = stream.read(9)
    if magic == b"TEXV0004\0":
        fmt, flags, _, _, w, h = numbers(stream, 6)
        return 1, fmt, flags, w, h, 1, -1
    require(magic == b"TEXV0005\0" and stream.read(9) == b"TEXI0001\0", "未适配的 TEX 版本")
    fmt, flags, _, _, w, h, _ = numbers(stream, 7)
    tag = stream.read(9)
    require(tag in (b"TEXB0001\0", b"TEXB0002\0", b"TEXB0003\0", b"TEXB0004\0"), "未适配的 TEX 数据块")
    version = tag[7] - 48
    pages, = numbers(stream, 1)
    kind = struct.unpack("<i", stream.read(4))[0] if version >= 3 else -1
    if version == 4:
        require(numbers(stream, 1)[0] == 0, "尚不支持带条件的纹理变体")
    return version, fmt, flags, w, h, pages, kind


def page(stream, version, end):
    levels, = numbers(stream, 1)
    require(1 <= levels <= 32, "纹理层数异常")
    for index in range(levels):
        w, h = numbers(stream, 2)
        packed, raw = numbers(stream, 2) if version >= 2 else (0, 0)
        size, = numbers(stream, 1)
        require(0 < w*h <= MAX_PIXELS and 0 < size <= end-stream.tell(), "纹理尺寸异常或数据截断")
        if index == 0:
            require(size <= 4*MAX_PIXELS and packed in (0, 1), "纹理编码异常")
            data = stream.read(size)
            if packed:
                require(0 < raw <= 4*MAX_PIXELS, "纹理解压长度异常")
                data = decompress(data, uncompressed_size=raw)
                require(len(data) == raw, "纹理解压长度不匹配")
            first = (w, h, data, levels)
        else:
            stream.seek(size, 1)
    return first


def decode(fmt, w, h, data, normal=False):
    if fmt in BLOCKS:
        length = ((w+3)//4)*((h+3)//4)*(8 if fmt == 7 else 16)
        require(len(data) == length, "DXT 数据长度不匹配")
        return Image.frombytes("RGBA", (w, h), data, "bcn", BLOCKS[fmt])
    require(len(data) == w*h*{0:4, 8:2, 9:1}[fmt], "像素数据长度不匹配")
    if fmt != 8:
        return Image.frombytes("RGBA" if fmt == 0 else "L", (w, h), data)
    rg = np.frombuffer(data, np.uint8).reshape(h, w, 2)
    rgb = np.zeros((h, w, 3), dtype=np.uint8)
    rgb[:, :, :2] = rg
    if normal:
        xy = rg.astype(np.float32) / 127.5 - 1.0
        z = np.sqrt(np.maximum(0.0, 1.0 - np.sum(xy*xy, axis=2)))
        rgb[:, :, 2] = np.rint((z+1.0)*127.5).astype(np.uint8)
    return Image.fromarray(rgb)


def rg88(tex):
    with tex.open("rb") as stream:
        version, fmt, _, w, h, _, _ = header(stream)
        tw, th, data, _ = page(stream, version, tex.stat().st_size)
        require(fmt == 8 and 0 < w <= tw and 0 < h <= th, "RG88 尺寸异常")
        return np.frombuffer(data, np.uint8).reshape(th, tw, 2)[:h, :w]


def save_config(tex, settings):
    with tex.with_suffix(".tex-json").open("x", encoding="utf-8") as dest:
        json.dump(settings, dest, ensure_ascii=False, indent=2)
    os.utime(tex)


def recover_video(tex):
    with tex.open("rb") as stream:
        version, fmt, flags, w, h, pages, kind = header(stream)
        if not flags & 32:
            return False
        levels, tw, th, packed, raw, size = numbers(stream, 6)
        start = stream.tell()
        tag = stream.read(8)
        require(version >= 3 and (fmt, pages, kind, levels, packed, raw) == (0, 1, -1, 1, 0, 0)
                and (tw, th) == (w, h) and 0 < w*h <= MAX_PIXELS
                and size == tex.stat().st_size-start and tag[4:] == b"ftyp"
                and 16 <= int.from_bytes(tag[:4], "big") <= size, "视频纹理布局或长度异常")
        video = tex.with_suffix(".mp4")
        require(not video.exists() and not tex.with_suffix(".tex-json").exists(), "已有视频或配置")
        stream.seek(start)
        with video.open("xb") as dest:
            shutil.copyfileobj(stream, dest)
        require(video.stat().st_size == size, "视频导出长度不匹配")
    save_config(tex, dict(bleedtransparentcolors=True, clampuvs=bool(flags & 2), format="rgba8888",
                          nomip=True, nointerpolation=bool(flags & 1), nonpoweroftwo=True))
    return True


def atlas(stream, pages, config):
    """Return frame rectangles and a bounded row-major output layout."""
    tag = stream.read(9)
    require(tag in (b"TEXS0002\0", b"TEXS0003\0"), "未适配的图集帧表")
    count, = numbers(stream, 1)
    require(0 < count <= 65536, "图集帧数异常")
    if tag == b"TEXS0003\0":
        fw, fh = numbers(stream, 2)
    else:
        fw = fh = 0
    frames, delays = [], []
    for i in range(count):
        index, delay, x, y, dx, dy, ex, ey = struct.unpack("<I7f", stream.read(32))
        if i == 0 and tag == b"TEXS0002\0":
            fw, fh = int(dx), int(ey)
        require(index < len(pages) and 0 <= delay <= 3600 and x.is_integer() and y.is_integer()
                and 0 < fw*fh <= MAX_PIXELS, "图集帧尺寸异常")
        rotated = (dx,dy,ex,ey) == (0,-fw,fh,0)
        require(rotated or (dx,dy,ex,ey) == (fw,0,0,fh), "图集不是规则单序列")
        x, y = int(x), int(y)
        rect = (x, y-fw, x+fh, y) if rotated else (x, y, x+fw, y+fh)
        width, height = pages[index][:2]
        require(0 <= rect[0] < rect[2] <= width and 0 <= rect[1] < rect[3] <= height, "图集帧越界")
        frames.append((index, rect, rotated))
        delays.append(delay)
    require(not stream.read(1), "图集帧表包含额外数据")
    cols = min(count, max(1, pages[0][0] // fw))
    # Reflow tall multi-page sheets without changing the frame order.
    if ((count+cols-1)//cols)*fh > 32768:
        cols = next((n for n in range(cols+1, min(count, 32768//fw)+1)
                     if count % n == 0 and count//n*fh <= 32768), cols)
    rows = (count+cols-1)//cols
    require(cols*fw*rows*fh <= 4*MAX_PIXELS and max(cols*fw,rows*fh) <= 32768, "图集尺寸过大")
    config.update(spritesheet=True, spritesheetsequences=[
        dict(duration=round(sum(delays), 7), frames=count, width=fw, height=fh)])
    return frames, cols, fw, fh, len(set(delays)) > 1 or not all(delays)


def write_atlas(target, layout, load_page):
    """Stream PNG strips, keeping only one decoded page in memory."""
    frames, cols, fw, fh, _ = layout
    width, height = cols*fw, ((len(frames)+cols-1)//cols)*fh
    def chunk(tag, data):
        out.write(struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag+data)))
    with target.open("xb") as out:
        out.write(b"\x89PNG\r\n\x1a\n")
        chunk(b"IHDR", struct.pack(">2I5B", width,height,8,6,0,0,0))
        encoder = zlib.compressobj(2)
        active = -1
        for start in range(0, len(frames), cols):
            strip = Image.new("RGBA", (width, fh))
            for column, (index, rect, rotated) in enumerate(frames[start:start+cols]):
                if active != index:
                    if active != -1:
                        sheet.close()
                    sheet = load_page(index)
                    active = index
                frame = sheet.crop(rect)
                if rotated:
                    frame = frame.transpose(Image.Transpose.ROTATE_270)
                strip.paste(frame, (column*fw, 0))
            for y in range(0, fh, 32):
                band = strip.crop((0, y, width, min(fh, y+32))).tobytes()
                pixels = np.frombuffer(band, np.uint8).reshape(-1, width*4)
                data = encoder.compress(np.pad(pixels, ((0,0),(1,0))).tobytes())
                if data:
                    chunk(b"IDAT", data)
        chunk(b"IDAT", encoder.flush())
        chunk(b"IEND", b"")


def read_sheet(stream, version, pages, end, kind, fmt, config, tex, warnings):
    offsets, dimensions = [], []
    for i in range(pages):
        offsets.append(stream.tell())
        levels, = numbers(stream, 1)
        require(1 <= levels <= 32, "图集层数异常")
        for level in range(levels):
            w, h = numbers(stream, 2)
            if version >= 2:
                numbers(stream, 2)
            size, = numbers(stream, 1)
            require(0 < size <= end-stream.tell() and 0 < w*h <= MAX_PIXELS, "图集数据大小异常")
            if not level:
                dimensions.append((w, h))
                if not i and levels == 1:
                    config["nomip"] = True
            stream.seek(size, 1)
    layout = atlas(stream, dimensions, config)
    def load(index):
        stream.seek(offsets[index])
        tw, th, data, _ = page(stream, version, end)
        if kind == -1:
            return decode(fmt, tw, th, data)
        with Image.open(BytesIO(data), formats=("PNG","JPEG")) as im:
            require(im.size == (tw, th), "图集尺寸不匹配")
            return im.convert("RGBA")
    target=tex.with_suffix(".png")
    require(not target.exists(), "目标图片已存在")
    try:
        write_atlas(target, layout, load)
    except FileExistsError:
        raise
    except Exception:
        target.unlink(missing_ok=True)
        raise
    save_config(tex, config)
    if layout[-1] and warnings is not None:
        warnings.append(f"{tex.name}：图集保留总时长，逐帧时长可能不同。")
    return 0


def convert_texture(tex, repair, warnings):
    end = tex.stat().st_size
    with tex.open("rb") as stream:
        version, fmt, flags, w, h, pages, kind = header(stream)
        require(fmt in FORMATS and 0 < w*h <= MAX_PIXELS and 1 <= pages <= 64, "纹理格式或尺寸异常")
        if flags & 32:
            recover_video(tex)
            return 0
        require(pages == 1 or flags & 4, "多页静态纹理")
        config = dict(format=FORMATS[fmt], clampuvs=bool(flags & 2), nonpoweroftwo=True)
        if flags & 1:
            config["nointerpolation"] = True
        if fmt not in (8, 9):
            config["bleedtransparentcolors"] = True
        if flags & 4:
            return read_sheet(stream, version, pages, end, kind, fmt, config, tex, warnings)
        embedded = None
        tw, th, data, levels = page(stream, version, end)
        if levels == 1:
            config["nomip"] = True
        elif 2 <= levels <= 5 and abs(2*levels-(min(w,h).bit_length()-2)) <= 1:
            config["halfmip"] = True
        if kind in (2, 13):
            with Image.open(BytesIO(data), formats=("PNG","JPEG")) as image:
                require(image.size == (tw, th), "内嵌图片尺寸不匹配")
                embedded = (".jpg" if image.format == "JPEG" else ".png", data)
                image.verify()
        else:
            require(kind == -1, "未适配的图像编码")
            image = decode(fmt, tw, th, data, repair and tex.stem.lower().endswith("_normal"))
            require(w <= tw and h <= th, "纹理裁剪范围越界")
            if (tw, th) != (w, h):
                image = image.crop((0, 0, w, h))
    suffix = embedded[0] if embedded else ".png"
    target = tex.with_suffix(suffix)
    require(not target.exists(), "目标图片已存在")
    with target.open("xb") as dest:
        if embedded:
            dest.write(embedded[1])
        else:
            image.save(dest, "PNG", compress_level=2)
    if fmt == 8:
        with Image.open(target) as saved:
            require(np.array_equal(np.asarray(saved)[:, :, :2], np.asarray(image)[:, :, :2]), "RG88 回读失败")
    save_config(tex, config)
    return w*h if fmt == 8 else 0


def repair_textures(folder, warnings=None, repair=True):
    total = images = pixels = 0
    for tex in folder.rglob("*.tex"):
        if tex.with_suffix(".tex-json").exists():
            continue
        try:
            rg = convert_texture(tex, repair, warnings)
            images += int(rg > 0)
            pixels += rg
            total += 1
        except (ValueError, struct.error, SyntaxError, LZ4BlockError, Image.DecompressionBombError, OSError) as exc:
            # Pillow reports malformed image data as OSError without an OS error number.
            if warnings is None or (isinstance(exc, OSError) and exc.errno is not None):
                raise
            warnings.append(f"{tex.name} 未生成配置，已保留原始 TEX。{exc}")
    return total, images, pixels
