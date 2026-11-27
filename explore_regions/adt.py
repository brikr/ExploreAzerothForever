"""Root ADT parsing: one AreaTable ID per MCNK chunk."""
from __future__ import annotations

import struct
from dataclasses import dataclass

TILE = 1600.0 / 3.0          # yards per ADT tile
CHUNK = TILE / 16.0          # yards per MCNK chunk
POS_TOLERANCE = 0.01


@dataclass(frozen=True)
class Chunk:
    gx: int        # global chunk column  = tx*16 + indexX  (west -> east)
    gy: int        # global chunk row     = ty*16 + indexY  (north -> south)
    area_id: int

    # World bounds derived from integer indices (no float accumulation).
    @property
    def max_x(self) -> float:
        return 32 * TILE - self.gy * CHUNK

    @property
    def max_y(self) -> float:
        return 32 * TILE - self.gx * CHUNK

    @property
    def min_x(self) -> float:
        return self.max_x - CHUNK

    @property
    def min_y(self) -> float:
        return self.max_y - CHUNK

    @property
    def center(self) -> tuple[float, float]:
        return self.max_x - CHUNK / 2, self.max_y - CHUNK / 2


def tile_of(x: float, y: float) -> tuple[int, int]:
    """World (X, Y) -> (tx, ty) as used in <map>_<tx>_<ty>.adt."""
    import math
    return math.floor(32 - y / TILE), math.floor(32 - x / TILE)


def parse_root_adt(data: bytes, tx: int, ty: int) -> list[Chunk]:
    chunks = []
    off = 0
    n = len(data)
    while off + 8 <= n:
        magic = data[off:off + 4]
        size = struct.unpack_from("<I", data, off + 4)[0]
        body = off + 8
        if magic == b"KNCM":
            ix, iy = struct.unpack_from("<II", data, body + 0x04)
            area = struct.unpack_from("<I", data, body + 0x34)[0]
            px, py, _pz = struct.unpack_from("<fff", data, body + 0x68)
            c = Chunk(tx * 16 + ix, ty * 16 + iy, area)
            if abs(c.max_x - px) > POS_TOLERANCE or abs(c.max_y - py) > POS_TOLERANCE:
                raise ValueError(
                    f"tile {tx}_{ty} chunk ({ix},{iy}): header position ({px:.3f},{py:.3f}) "
                    f"!= computed ({c.max_x:.3f},{c.max_y:.3f})")
            chunks.append(c)
        off = body + size
    if len(chunks) != 256:
        raise ValueError(f"tile {tx}_{ty}: expected 256 MCNK chunks, found {len(chunks)}")
    return chunks
