"""纯合成字形，测试路径顺序、坐标压缩和损坏的字体。"""
import hashlib
import base64
from pathlib import Path
from struct import pack
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.video.glyphs import glyph_hashes
from src.video.quiz_text import _index, font_map


def suffix(path):
    return hashlib.md5(path, usedforsecurity=False).hexdigest()[-8:]


def cmap4(ids=()):
    size = 32 + len(ids) * 2
    header = pack(">HHHHI8H", 0, 1, 3, 1, 12, 4, size, 0, 4, 4, 1, 0, 0x4E00 + max(0, len(ids)-1))
    segments = pack(">HHHHhHHH", 0xFFFF, 0, 0x4E00, 0xFFFF, -1 if ids else 1-0x4E00, 1, 4 if ids else 0, 0)
    return header + segments + pack(f">{len(ids)}H", *ids)


def cmap12(*groups):
    header = pack(">HHHHIHHIII", 0, 1, 3, 10, 12, 12, 0, 16 + 12 * len(groups), 0, len(groups))
    return header + b"".join(pack(">III", *group) for group in groups)


def font(glyph, cmap=None, long=False):
    glyph += b"\0" * (len(glyph) % 2)
    tables = {
        b"head": bytes(50) + pack(">HH", int(long), 0),
        b"loca": pack(">III", 0, 0, len(glyph)) if long else pack(">HHH", 0, 0, len(glyph)//2),
        b"maxp": pack(">IH", 0x10000, 2),
        b"cmap": cmap if cmap is not None else cmap4(),
        b"glyf": glyph,
    }
    header = pack(">IH6x", 0x10000, len(tables))
    data = b""
    for tag, value in tables.items():
        header += pack(">4s4xII", tag, 12 + 16 * len(tables) + len(data), len(value))
        data += value
    return header + data


BOX = pack(">5hHH", 1, 0, 0, 12, 14, 3, 0) + bytes([0x31, 0x33, 0x35, 0x23, 12, 12, 14])
BOX_HASH = suffix(b'{"cmds":["M","L","L","L","L","Z"],"crds":[0,14,0,0,12,0,12,14,0,14]}')


class GlyphTests(unittest.TestCase):
    def test_bundled_index_and_unknown_outline(self):
        codes = _index()
        self.assertEqual(codes["90dcc075"], 40869)
        self.assertEqual(sum(isinstance(v, int) for v in codes.values()), 20902)
        self.assertEqual(font_map(base64.b64encode(font(BOX)).decode()), {"一": "\ufffd"})

    def test_short_deltas_last_point_first_and_both_loca_formats(self):
        for long in (False, True):
            self.assertEqual(glyph_hashes(font(BOX, long=long)), {"一": BOX_HASH})

    def test_cmap_index_array_delta_alias_and_zero(self):
        self.assertEqual(glyph_hashes(font(BOX, cmap4([2, 0, 2]))),
                         {"一": BOX_HASH, "丂": BOX_HASH})

    def test_format_12_skips_non_cjk_and_notdef(self):
        cmap = cmap12((65, 65, 1), (0x4E00, 0x4E00, 0), (0x20000, 0x20000, 1))
        self.assertEqual(glyph_hashes(font(BOX, cmap)), {chr(0x20000): BOX_HASH})

    def test_signed_coordinates_control_midpoints_repeated_flags_and_instructions(self):
        # 两个轮廓。坐标在轮廓之间继续累加，负数中点向下取整。
        glyph = (pack(">5hHHH", 2, -9, -5, 18, 6, 1, 3, 2) + b"\xff\xff" +
                 bytes([8, 1, 1, 0]) + pack(">8h", -9, 7, 10, 10, -5, 11, -6, 2))
        expected = suffix(b'{"cmds":["M","Q","Q","Z","M","Q","Z"],'
                          b'"crds":[-6,0,-9,-5,-6,0,-2,6,-6,0,8,0,18,2,8,0]}')
        self.assertEqual(glyph_hashes(font(glyph)), {"一": expected})

    def test_unsupported_empty_composite_and_malformed_tables(self):
        for value in (b"", b"OTTO", b"ttcf", font(b""), font(pack(">h", -1)),
                      font(BOX, cmap4([7])), font(BOX, cmap12((0, 0xFFFFFFFF, 1))),
                      font(BOX, cmap12((0x4E00, 0x4E00, 1), (0x4E00, 0x4E00, 1))),
                      font(BOX[:14] + bytes([9, 255])), font(BOX[:10] + b"\xff\xff\0\0"),
                      font(BOX[:14]), font(BOX) + bytes(8 * 1024 * 1024)):
            self.assertEqual(glyph_hashes(value), {})
        sample = font(BOX)
        for pos in range(len(sample)):
            self.assertEqual(glyph_hashes(sample[:pos]), {})


if __name__ == "__main__":
    unittest.main()
