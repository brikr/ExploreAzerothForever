"""Turn chunk grids into per-area regions, stats and ASCII maps."""
from __future__ import annotations

import string
from dataclasses import dataclass

from .adt import CHUNK, TILE, Chunk


@dataclass(frozen=True)
class ZoneBounds:
    uimap_id: int
    min_x: float
    min_y: float
    max_x: float
    max_y: float

    def to_map(self, x: float, y: float) -> tuple[float, float]:
        mx = (self.max_y - y) / (self.max_y - self.min_y) * 100
        my = (self.max_x - x) / (self.max_x - self.min_x) * 100
        return mx, my

    def tiles(self) -> list[tuple[int, int]]:
        import math
        eps = 1e-6  # a bound exactly on a tile edge should not pull in the next tile
        tx0 = math.floor(32 - self.max_y / TILE + eps)
        tx1 = math.floor(32 - self.min_y / TILE - eps)
        ty0 = math.floor(32 - self.max_x / TILE + eps)
        ty1 = math.floor(32 - self.min_x / TILE - eps)
        return [(tx, ty) for tx in range(tx0, tx1 + 1) for ty in range(ty0, ty1 + 1)]


def r2(v: float) -> float:
    return round(v, 2)


def region_stats(chunks: list[Chunk], zb: ZoneBounds) -> dict:
    """Bounding boxes, centroid and best spot for a set of chunks."""
    min_x = min(c.min_x for c in chunks)
    max_x = max(c.max_x for c in chunks)
    min_y = min(c.min_y for c in chunks)
    max_y = max(c.max_y for c in chunks)
    cx = sum(c.center[0] for c in chunks) / len(chunks)
    cy = sum(c.center[1] for c in chunks) / len(chunks)
    best = min(chunks, key=lambda c: ((c.center[0] - cx) ** 2 + (c.center[1] - cy) ** 2, c.gy, c.gx))
    bx, by = best.center
    # map-% bbox: west edge comes from max Y, north edge from max X.
    mx0, my0 = zb.to_map(max_x, max_y)
    mx1, my1 = zb.to_map(min_x, min_y)
    cmx, cmy = zb.to_map(cx, cy)
    bmx, bmy = zb.to_map(bx, by)
    return {
        "chunk_count": len(chunks),
        "world_bbox": {"min_x": r2(min_x), "max_x": r2(max_x), "min_y": r2(min_y), "max_y": r2(max_y)},
        "map_bbox": {"min_x": r2(mx0), "max_x": r2(mx1), "min_y": r2(my0), "max_y": r2(my1)},
        "centroid_world": {"x": r2(cx), "y": r2(cy)},
        "centroid_map": {"x": r2(cmx), "y": r2(cmy)},
        "best_spot": {"gx": best.gx, "gy": best.gy, "x": r2(bx), "y": r2(by),
                      "map_x": r2(bmx), "map_y": r2(bmy)},
    }


def band_edges(chunks: list[Chunk], zb: ZoneBounds) -> list[dict]:
    """For each chunk row (north->south) the west/east map-% edges of each run."""
    rows: dict[int, list[int]] = {}
    for c in chunks:
        rows.setdefault(c.gy, []).append(c.gx)
    out = []
    for gy in sorted(rows):
        gxs = sorted(rows[gy])
        runs, start = [], gxs[0]
        for a, b in zip(gxs, gxs[1:] + [None]):
            if b != a + 1:
                runs.append((start, a))
                start = b
        top_x = 32 * TILE - gy * CHUNK
        _, my_top = zb.to_map(top_x, 0)
        _, my_bot = zb.to_map(top_x - CHUNK, 0)
        segs = []
        for g0, g1 in runs:
            west_y = 32 * TILE - g0 * CHUNK
            east_y = 32 * TILE - (g1 + 1) * CHUNK
            segs.append({"west": r2(zb.to_map(0, west_y)[0]), "east": r2(zb.to_map(0, east_y)[0])})
        out.append({"gy": gy, "map_y_top": r2(my_top), "map_y_bottom": r2(my_bot), "segments": segs})
    return out


SYMBOLS = string.ascii_uppercase + string.ascii_lowercase + string.digits + "@$%&*+=?!<>~^"


def letter_map(area_ids: list[int]) -> dict[int, str]:
    ids = sorted(a for a in set(area_ids) if a != 0)
    sym = {a: SYMBOLS[i] if i < len(SYMBOLS) else "?" for i, a in enumerate(ids)}
    sym[0] = "."
    return sym


def ascii_grid(grid: dict[tuple[int, int], int], gx0: int, gx1: int, gy0: int, gy1: int,
               sym: dict[int, str], highlight: int | None = None) -> list[str]:
    """North up (small gy first), west on the left (small gx first)."""
    lines = []
    for gy in range(gy0, gy1 + 1):
        row = []
        for gx in range(gx0, gx1 + 1):
            a = grid.get((gx, gy))
            if a is None:
                row.append(" ")           # no tile
            elif highlight is not None and a == highlight:
                row.append("#")
            else:
                row.append(sym.get(a, "?"))
        lines.append("".join(row))
    return lines
