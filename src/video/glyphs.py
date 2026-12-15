"""离线读取 TrueType 子集字体的汉字轮廓。只做字形匹配，不加载字体或执行指令。"""
from __future__ import annotations

import hashlib
import json
from struct import error as StructError, unpack_from


def _slice(data, offset, length):
    if offset < 0 or length < 0 or offset + length > len(data):
        raise ValueError("字体表越界")
    return data[offset:offset + length]


def _u16(data, pos):
    return unpack_from(">H", data, pos)[0]


def _cjk(code):
    return (0x3400 <= code <= 0x4DBF or 0x4E00 <= code <= 0x9FFF or
            0xF900 <= code <= 0xFAFF or 0x20000 <= code <= 0x2FA1F or 0x30000 <= code <= 0x3347F)


def _mapping(cmap):
    """选取一个 Unicode 编码表。限制分段重叠，避免重复展开相同码位。"""
    count = _u16(cmap, 2)
    if count > 128:
        raise ValueError("编码表过多")
    tables = {}
    for i in range(count):
        platform, encoding, offset = unpack_from(">HHI", cmap, 4 + 8 * i)
        if _u16(cmap, offset) in (4, 12):
            tables[platform, encoding] = offset
    offset = next((tables[k] for k in ((3, 10), (0, 4), (3, 1), (0, 3), (0, 1), (3, 0))
                   if k in tables), None)
    if offset is None:
        return
    previous = -1
    if _u16(cmap, offset) == 12:
        length, _, groups = unpack_from(">III", cmap, offset + 4)
        data = _slice(cmap, offset, length)
        if groups > 65536:
            raise ValueError("编码范围过多")
        for i in range(groups):
            start, end, gid = unpack_from(">III", data, 16 + 12 * i)
            if not previous < start <= end <= 0x10FFFF:
                raise ValueError("编码范围异常")
            previous = end
            for code in range(start, min(end, 0x3347F) + 1):
                if _cjk(code):
                    yield code, gid + code - start
        return

    data = _slice(cmap, offset, _u16(cmap, offset + 2))
    size = _u16(data, 6)  # segCountX2
    if size % 2 or 16 + 4 * size > len(data):
        raise ValueError("编码分段长度异常")
    for i in range(0, size, 2):
        end = _u16(data, 14 + i)
        start = _u16(data, 16 + size + i)
        delta = _u16(data, 16 + 2 * size + i)
        field = 16 + 3 * size + i
        jump = _u16(data, field)
        if not previous < start <= end or jump % 2:
            raise ValueError("编码分段异常")
        previous = end
        for code in range(start, end + 1):
            if not _cjk(code):
                continue
            if not jump:
                yield code, (code + delta) & 0xFFFF
            else:
                gid = _u16(data, field + jump + 2 * (code - start))
                if gid:
                    yield code, (gid + delta) & 0xFFFF


def _coordinates(data, offset, flags, short, same):
    values = []
    value = 0
    for flag in flags:
        if flag & short:
            value += data[offset] if flag & same else -data[offset]
            offset += 1
        elif not flag & same:
            value += unpack_from(">h", data, offset)[0]
            offset += 2
        values.append(value)
    return values, offset


def _outline(data, ends):
    pos = 10 + 2 * len(ends)
    pos += 2 + _u16(data, pos)  # 跳过字形微调指令
    flags = []
    while len(flags) <= ends[-1]:
        flag = data[pos]
        pos += 1
        total = 1
        if flag & 8:
            total += data[pos]
            pos += 1
        if len(flags) + total > ends[-1] + 1:
            raise ValueError("重复点标记越界")
        flags.extend([flag] * total)
    xs, pos = _coordinates(data, pos, flags, 2, 16)
    ys, _ = _coordinates(data, pos, flags, 4, 32)
    points = list(zip(xs, ys))

    # 与 Typr.U.glyphToPath 的起点、连续控制点取整和 JSON 字段顺序保持一致。
    # https://github.com/photopea/Typr.js/blob/master/src/Typr.U.js
    commands, coords = [], []
    start = 0
    for end in ends:
        if start > end:
            raise ValueError("轮廓点顺序异常")
        commands.append("M")
        if flags[end] & 1:
            coords.extend(points[end])
        elif flags[start] & 1:
            coords.extend(points[start])
        else:
            coords.extend(((xs[end] + xs[start]) // 2, (ys[end] + ys[start]) // 2))
        prev = end
        for i in range(start, end + 1):
            if not flags[i] & 1:
                commands.append("Q")
                coords.extend(points[i])
                nxt = start if i == end else i + 1
                if flags[nxt] & 1:
                    coords.extend(points[nxt])
                else:
                    coords.extend(((xs[i] + xs[nxt]) // 2, (ys[i] + ys[nxt]) // 2))
            elif flags[prev] & 1:
                commands.append("L")
                coords.extend(points[i])
            prev = i
        commands.append("Z")
        start = end + 1
    payload = json.dumps({"cmds": commands, "crds": coords}, separators=(",", ":")).encode("ascii")
    return hashlib.md5(payload, usedforsecurity=False).hexdigest()[-8:]


def glyph_hashes(font: bytes) -> dict[str, str]:
    """返回字符到轮廓摘要的映射。损坏的字体不产生猜测结果。"""
    if not isinstance(font, bytes) or len(font) > 8 * 1024 * 1024 or font[:4] not in (b"\0\1\0\0", b"true"):
        return {}
    try:
        data = memoryview(font)
        count = _u16(data, 4)
        if count > 128:
            return {}
        tables = {}
        for i in range(count):
            tag, offset, length = unpack_from(">4s4xII", data, 12 + 16 * i)
            if tag in tables:
                return {}
            tables[tag] = _slice(data, offset, length)
        glyphs = _u16(tables[b"maxp"], 4)
        fmt = _u16(tables[b"head"], 50)
        if fmt not in (0, 1):
            return {}
        offsets = unpack_from(f">{glyphs + 1}{'I' if fmt else 'H'}", tables[b"loca"])
        scale = 1 if fmt else 2
        outlines = tables[b"glyf"]
        if offsets[-1] * scale > len(outlines) or any(a > b for a, b in zip(offsets, offsets[1:])):
            return {}
        cache = {}
        result = {}
        budget = 1_000_000
        for code, gid in _mapping(tables[b"cmap"]):
            if not gid:
                continue
            if gid >= glyphs or len(result) >= 32768:
                return {}
            if gid not in cache:
                block = outlines[offsets[gid] * scale:offsets[gid+1] * scale]
                contours = unpack_from(">h", block)[0] if block else 0
                if not 0 < contours <= 512:
                    return {}
                ends = unpack_from(f">{contours}H", block, 10)
                budget -= ends[-1] + 1
                if ends[-1] >= 8192 or budget < 0:
                    return {}
                cache[gid] = _outline(block, ends)
            result[chr(code)] = cache[gid]
        return result
    except (StructError, IndexError, KeyError, ValueError):
        return {}
