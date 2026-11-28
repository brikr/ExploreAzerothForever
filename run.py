"""Dump exploration-credit chunk regions for every subzone required by
"Explore Azeroth" in WoW Forever.

Usage:
    python run.py                       # latest wowf build
    python run.py --build 1.60.1.71139  # specific build
    python run.py --zone "Eastern Plaguelands"   # limit to one zone
    python run.py --check-only          # just reproduce the known Infectis Scar answer

Data is cached in data/<build>/, results go to output/<build>/.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

from explore_regions.adt import Chunk, parse_root_adt
from explore_regions.regions import ZoneBounds, ascii_grid, band_edges, letter_map, region_stats
from explore_regions.requirements import (CONTINENTS, AchievementNotFound, Tables, resolve)
from explore_regions.wago import Wago, latest_build

HERE = Path(__file__).resolve().parent
TABLES = ["Map", "AreaTable", "UiMap", "UiMapAssignment", "WorldMapOverlay",
          "Achievement", "CriteriaTree", "Criteria"]

# Known answer from the earlier investigation (build 1.60.1.71139).
KNOWN = {
    "zone_id": 139, "area_id": 2623, "continent": 0,
    "chunk_count": 80, "tiles": {(39, 27), (39, 28), (40, 27), (40, 28)},
    "world_bbox": {"min_x": 1866.67, "max_x": 2200.0, "min_y": -4433.33, "max_y": -4066.67},
    "centroid_world": (2053.3, -4236.3), "centroid_map": (46.0, 57.2),
    "map_bbox": (42.1, 50.6, 52.0, 63.7),
    "zone_tiles": {(tx, ty) for tx in range(36, 45) for ty in range(25, 31)},
}


class World:
    """Per-continent chunk grid, filled lazily tile by tile."""

    def __init__(self, wago: Wago, tables: Tables):
        self.wago = wago
        self.t = tables
        self.grid: dict[int, dict[tuple[int, int], int]] = defaultdict(dict)
        self.loaded: dict[int, set] = defaultdict(set)
        self.missing: dict[int, set] = defaultdict(set)
        self._index: dict[int, dict] = {}

    def index(self, cont: int) -> dict[tuple[int, int], int]:
        if cont not in self._index:
            self._index[cont] = self.wago.root_adt_index(self.t.map_directory(cont))
        return self._index[cont]

    def load_tile(self, cont: int, tx: int, ty: int) -> bool:
        if (tx, ty) in self.loaded[cont] or (tx, ty) in self.missing[cont]:
            return (tx, ty) in self.loaded[cont]
        fdid = self.index(cont).get((tx, ty))
        if fdid is None:
            self.missing[cont].add((tx, ty))
            return False
        data = self.wago.adt(self.t.map_directory(cont), tx, ty, fdid)
        for c in parse_root_adt(data, tx, ty):
            self.grid[cont][(c.gx, c.gy)] = c.area_id
        self.loaded[cont].add((tx, ty))
        return True

    def chunks_of(self, cont: int, area_id: int) -> list[Chunk]:
        return [Chunk(gx, gy, a) for (gx, gy), a in self.grid[cont].items() if a == area_id]

    def expand_for(self, cont: int, area_id: int, max_rounds: int = 4) -> set:
        """Load neighbouring tiles while the area touches an unloaded tile."""
        added = set()
        for _ in range(max_rounds):
            todo = set()
            for c in self.chunks_of(cont, area_id):
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx, ny = c.gx + dx, c.gy + dy
                    if (nx, ny) not in self.grid[cont]:
                        t = (nx // 16, ny // 16)
                        if t not in self.loaded[cont] and t not in self.missing[cont]:
                            todo.add(t)
            if not todo:
                break
            for t in sorted(todo):
                if self.load_tile(cont, *t):
                    added.add(t)
        return added


def zone_bounds(t: Tables, cont: int, zone_id: int) -> ZoneBounds:
    return ZoneBounds(*t.zone_bounds(cont, zone_id))


def self_check(world: World, t: Tables) -> None:
    k = KNOWN
    zb = zone_bounds(t, k["continent"], k["zone_id"])
    tiles = set(zb.tiles())
    assert tiles == k["zone_tiles"], f"EPL tile range {sorted(tiles)} != expected 36..44 x 25..30"
    for tile in sorted(tiles):
        world.load_tile(k["continent"], *tile)
    chunks = world.chunks_of(k["continent"], k["area_id"])
    s = region_stats(chunks, zb)
    got_tiles = {(c.gx // 16, c.gy // 16) for c in chunks}
    problems = []
    if s["chunk_count"] != k["chunk_count"]:
        problems.append(f"chunk count {s['chunk_count']} != {k['chunk_count']}")
    if got_tiles != k["tiles"]:
        problems.append(f"tiles {sorted(got_tiles)} != {sorted(k['tiles'])}")
    for key, v in k["world_bbox"].items():
        if abs(s["world_bbox"][key] - v) > 0.01:
            problems.append(f"world {key} {s['world_bbox'][key]} != {v}")
    cw = s["centroid_world"]; cm = s["centroid_map"]; mb = s["map_bbox"]
    if abs(cw["x"] - k["centroid_world"][0]) > 0.06 or abs(cw["y"] - k["centroid_world"][1]) > 0.06:
        problems.append(f"centroid world {cw} != {k['centroid_world']}")
    if abs(cm["x"] - k["centroid_map"][0]) > 0.06 or abs(cm["y"] - k["centroid_map"][1]) > 0.06:
        problems.append(f"centroid map {cm} != {k['centroid_map']}")
    for got, exp in zip((mb["min_x"], mb["max_x"], mb["min_y"], mb["max_y"]), k["map_bbox"]):
        if abs(got - exp) > 0.06:
            problems.append(f"map bbox {mb} != {k['map_bbox']}")
            break
    if problems:
        raise SystemExit("SELF-CHECK FAILED (The Infectis Scar):\n  " + "\n  ".join(problems))
    print(f"Self-check OK: The Infectis Scar = {s['chunk_count']} chunks, "
          f"centroid map {cm['x']:.1f}, {cm['y']:.1f}, bbox x {mb['min_x']:.1f}-{mb['max_x']:.1f} "
          f"y {mb['min_y']:.1f}-{mb['max_y']:.1f}, best spot {s['best_spot']}")


def safe_name(s: str) -> str:
    return "".join(ch if ch.isalnum() else "_" for ch in s).strip("_")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--build", help="wowf build version (default: latest)")
    ap.add_argument("--product", default="wowf")
    ap.add_argument("--achievement", default="Explore Azeroth")
    ap.add_argument("--zone", action="append", help="only process zones with this name (repeatable)")
    ap.add_argument("--check-only", action="store_true")
    ap.add_argument("--skip-check", action="store_true", help="skip the Infectis Scar self-check")
    args = ap.parse_args(argv)

    build = args.build or latest_build(args.product)
    print(f"Build {build}")
    wago = Wago(build, HERE / "data")
    paths = {}
    for name in TABLES:
        try:
            paths[name] = wago.db2_csv(name)
        except RuntimeError as exc:
            print(f"  WARNING: {exc}")
            paths[name] = None
    t = Tables(paths)
    for c in CONTINENTS:
        print(f"  ContinentID {c} -> map directory '{t.map_directory(c)}' ({t.map[c]['MapName_lang']})")

    world = World(wago, t)
    if not args.skip_check:
        self_check(world, t)
    if args.check_only:
        return 0

    try:
        res = resolve(t, args.achievement)
    except AchievementNotFound as exc:
        print(f"Achievement {exc.title!r} not found in this build. Candidates:")
        for i, title in exc.candidates:
            print(f"  {i}: {title}")
        print("Re-run with --achievement \"<title>\" once you have picked one.")
        return 2
    notes = list(res.notes)
    if res.source != "achievement":
        print("NOTE: fell back to AreaBit-based subzone list.")

    reqs = res.requirements
    if args.zone:
        wanted = {z.lower() for z in args.zone}
        reqs = [r for r in reqs if r.zone_name.lower() in wanted]
        if not reqs:
            print(f"No requirements for zones {args.zone}")
            return 1

    # -- load terrain ---------------------------------------------------------
    zones = {}
    for r in reqs:
        zones.setdefault((r.continent_id, r.zone_id), r.zone_name)
    zb_of = {}
    for (cont, zid), zname in sorted(zones.items(), key=lambda kv: (kv[0][0], kv[1])):
        try:
            zb = zone_bounds(t, cont, zid)
        except LookupError as exc:
            notes.append(f"zone {zid} '{zname}': {exc}; skipped")
            continue
        zb_of[(cont, zid)] = zb
        tiles = zb.tiles()
        print(f"{CONTINENTS[cont]} / {zname} (UiMap {zb.uimap_id}): {len(tiles)} tiles")
        for tile in tiles:
            world.load_tile(cont, *tile)

    # -- regions ----------------------------------------------------------------
    rows, json_areas, needs_wmo = [], [], []
    done_areas = set()
    for r in reqs:
        zb = zb_of.get((r.continent_id, r.zone_id))
        if zb is None:
            continue
        for a in r.area_ids:
            key = (r.continent_id, a)
            if key in done_areas:
                continue
            done_areas.add(key)
            extra = world.expand_for(r.continent_id, a)
            if extra:
                notes.append(f"area {a} '{t.area_name(a)}' extends beyond {r.zone_name}'s UiMap tiles; "
                             f"also loaded {sorted(extra)}")
            chunks = world.chunks_of(r.continent_id, a)
            base = {
                "continent": CONTINENTS[r.continent_id], "zone": r.zone_name, "zone_id": r.zone_id,
                "subzone": t.area_name(a), "area_id": a, "criterion": r.criterion_name,
                "achievement_id": r.achievement_id,
                "criteria_id": r.criteria_id, "overlay_id": r.overlay_id,
                "area_bit": int(t.area[a]["AreaBit"]) if a in t.area else None,
                "exploration_level": int(t.area[a]["ExplorationLevel"]) if a in t.area else None,
            }
            if not chunks:
                needs_wmo.append(base)
                rows.append({**base, "chunk_count": 0})
                json_areas.append({**base, "chunk_count": 0, "needs_wmo": True, "chunks": []})
                continue
            s = region_stats(chunks, zb)
            outside = sum(1 for c in chunks if not (zb.min_x <= c.center[0] <= zb.max_x
                                                    and zb.min_y <= c.center[1] <= zb.max_y))
            if outside:
                notes.append(f"area {a} '{t.area_name(a)}': {outside}/{len(chunks)} chunks lie outside "
                             f"{r.zone_name}'s UiMap bounds (map % outside 0-100)")
            rows.append({**base, **s})
            json_areas.append({
                **base, **s, "needs_wmo": False,
                "band_edges": band_edges(chunks, zb),
                "chunks": [{"gx": c.gx, "gy": c.gy, "tile": f"{c.gx // 16}_{c.gy // 16}",
                            "min_x": round(c.min_x, 3), "max_x": round(c.max_x, 3),
                            "min_y": round(c.min_y, 3), "max_y": round(c.max_y, 3)}
                           for c in sorted(chunks, key=lambda c: (c.gy, c.gx))],
            })

    # -- sanity: area IDs found on terrain --------------------------------------
    for cont, grid in world.grid.items():
        seen = defaultdict(int)
        for a in grid.values():
            seen[a] += 1
        for a, n in sorted(seen.items()):
            if a == 0:
                continue
            ar = t.area.get(a)
            if ar is None:
                notes.append(f"{CONTINENTS[cont]}: {n} chunks carry area {a}, which is not in AreaTable")
            elif int(ar["ContinentID"]) != cont:
                notes.append(f"{CONTINENTS[cont]}: {n} chunks carry area {a} '{ar['AreaName_lang']}' "
                             f"whose ContinentID is {ar['ContinentID']}")
        required = {a for (c, a) in done_areas if c == cont}
        for a, n in sorted(seen.items()):
            ar = t.area.get(a)
            if ar and int(ar["ParentAreaID"]) in required:
                notes.append(f"{CONTINENTS[cont]}: area {a} '{ar['AreaName_lang']}' ({n} chunks) is a child "
                             f"of required subzone {ar['ParentAreaID']} '{t.area_name(int(ar['ParentAreaID']))}'"
                             f" - its chunks are NOT counted in the parent's region")
        if world.missing[cont]:
            notes.append(f"{CONTINENTS[cont]}: {len(world.missing[cont])} tiles inside zone bounds have no "
                         f"root ADT (ocean/void): {sorted(world.missing[cont])}")
    for (cont, zid), zname in zones.items():
        if (cont, zid) in zb_of:
            n = sum(1 for a in world.grid[cont].values() if a == zid)
            if n:
                notes.append(f"{zname}: {n} chunks carry the bare zone ID {zid} (no subzone credit there)")

    write_outputs(HERE / "output" / build, build, res.source, t, world, zb_of, zones,
                  rows, json_areas, needs_wmo, notes, markdown=not args.zone)
    return 0


CSV_COLS = ["continent", "zone", "subzone", "area_id", "chunk_count",
            "world_min_x", "world_max_x", "world_min_y", "world_max_y",
            "map_min_x", "map_max_x", "map_min_y", "map_max_y",
            "centroid_x", "centroid_y", "centroid_map_x", "centroid_map_y",
            "best_x", "best_y", "best_map_x", "best_map_y",
            "zone_id", "area_bit", "exploration_level", "criterion", "criteria_id", "overlay_id"]


def flat(row: dict) -> dict:
    out = {k: row.get(k) for k in ("continent", "zone", "subzone", "area_id", "chunk_count", "zone_id",
                                   "area_bit", "exploration_level", "criterion", "criteria_id", "overlay_id")}
    if row.get("chunk_count"):
        w, m = row["world_bbox"], row["map_bbox"]
        cw, cm, b = row["centroid_world"], row["centroid_map"], row["best_spot"]
        out.update(world_min_x=w["min_x"], world_max_x=w["max_x"], world_min_y=w["min_y"], world_max_y=w["max_y"],
                   map_min_x=m["min_x"], map_max_x=m["max_x"], map_min_y=m["min_y"], map_max_y=m["max_y"],
                   centroid_x=cw["x"], centroid_y=cw["y"], centroid_map_x=cm["x"], centroid_map_y=cm["y"],
                   best_x=b["x"], best_y=b["y"], best_map_x=b["map_x"], best_map_y=b["map_y"])
    return out


def write_outputs(out: Path, build, source, t, world, zb_of, zones, rows, json_areas, needs_wmo, notes,
                  markdown=True):
    out.mkdir(parents=True, exist_ok=True)
    (out / "grids").mkdir(exist_ok=True)

    with open(out / "explore_regions.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CSV_COLS)
        w.writeheader()
        for r in rows:
            w.writerow(flat(r))
    with open(out / "needs_wmo.csv", "w", newline="", encoding="utf-8") as f:
        cols = ["continent", "zone", "subzone", "area_id", "area_bit", "criterion", "criteria_id", "overlay_id"]
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(needs_wmo)
    meta = {"build": build, "source": source,
            "coords": "world X = north, Y = west; map % uses the parent zone's UiMapAssignment bounds",
            "zones": {f"{c}:{z}": {"name": zones[(c, z)], "uimap": zb.uimap_id,
                                   "bounds": {"min_x": zb.min_x, "min_y": zb.min_y,
                                              "max_x": zb.max_x, "max_y": zb.max_y}}
                      for (c, z), zb in zb_of.items()},
            "notes": notes}
    with open(out / "explore_regions.json", "w", encoding="utf-8") as f:
        json.dump({"meta": meta, "areas": json_areas}, f, indent=1)

    # ASCII grids, one file per zone.
    by_zone = defaultdict(list)
    for a in json_areas:
        by_zone[(a["continent"], a["zone_id"])].append(a)
    cont_id = {v: k for k, v in CONTINENTS.items()}
    for (cname, zid), areas in by_zone.items():
        cont = cont_id[cname]
        zb = zb_of[(cont, zid)]
        grid = world.grid[cont]
        tiles = zb.tiles()
        gx0 = min(tx for tx, _ in tiles) * 16; gx1 = max(tx for tx, _ in tiles) * 16 + 15
        gy0 = min(ty for _, ty in tiles) * 16; gy1 = max(ty for _, ty in tiles) * 16 + 15
        present = [a for (gx, gy), a in grid.items() if gx0 <= gx <= gx1 and gy0 <= gy <= gy1]
        for a in areas:  # include areas that spilled outside the zone rectangle
            present.append(a["area_id"])
        sym = letter_map(present)
        legend = [f"  {sym[a]}  {a:>6}  {t.area_name(a)}" for a in sorted(sym) if a]
        lines = [f"{zones[(cont, zid)]} ({cname}), build {build}",
                 "North is up, west is left. One character = one 33.33-yd chunk.",
                 "'.' = area 0, ' ' = no tile, '#' = highlighted subzone.", "",
                 "Legend:", *legend, "", "== Whole zone (UiMap tile range) =="]
        lines += ascii_grid(grid, gx0, gx1, gy0, gy1, sym)
        for a in sorted(areas, key=lambda a: a["subzone"]):
            lines += ["", f"== {a['subzone']} (area {a['area_id']}, {a['chunk_count']} chunks) =="]
            if not a["chunks"]:
                lines.append("  (no terrain chunks - needs WMO handling)")
                continue
            xs = [c["gx"] for c in a["chunks"]]; ys = [c["gy"] for c in a["chunks"]]
            b = a["best_spot"]
            lines.append(f"best spot: map {b['map_x']:.1f}, {b['map_y']:.1f}  world ({b['x']}, {b['y']})"
                         f"  centroid map {a['centroid_map']['x']:.1f}, {a['centroid_map']['y']:.1f}")
            crop = ascii_grid(grid, min(xs) - 3, max(xs) + 3, min(ys) - 3, max(ys) + 3, sym,
                              highlight=a["area_id"])
            bx, by = b["gx"] - (min(xs) - 3), b["gy"] - (min(ys) - 3)
            crop[by] = crop[by][:bx] + "X" + crop[by][bx + 1:]
            lines += crop + ["('X' = best spot)"]
        (out / "grids" / f"{safe_name(cname)}__{safe_name(zones[(cont, zid)])}.txt").write_text(
            "\n".join(lines) + "\n", encoding="utf-8")

    # The guide covers every zone, so a partial (--zone) run must not overwrite it.
    if markdown:
        write_markdown(out / "explore_azeroth.md", source, zb_of, json_areas)
        write_bbcode(out / "explore_azeroth.bbcode.txt", source, zb_of, json_areas)

    # Human-readable summary.
    with_chunks = [r for r in rows if r.get("chunk_count")]
    summary = [f"Build {build}  (source: {source})",
               f"Subzones processed: {len(rows)}  with chunk regions: {len(with_chunks)}  "
               f"needs WMO handling: {len(needs_wmo)}", "",
               "Needs WMO handling:"]
    summary += [f"  {r['continent']} / {r['zone']} / {r['subzone']} (area {r['area_id']})" for r in needs_wmo] or ["  none"]
    summary += ["", "Notes:"] + [f"  - {n}" for n in notes]
    (out / "summary.txt").write_text("\n".join(summary) + "\n", encoding="utf-8")
    print("\n".join(summary))
    print(f"\nWrote {out}")


def md_cell(s) -> str:
    return str(s).replace("|", "\\|")


def md_anchor(heading: str) -> str:
    """GitHub-style heading anchor: lowercase, drop punctuation, spaces to hyphens."""
    return "".join(ch for ch in heading.lower() if ch.isalnum() or ch in " -_").replace(" ", "-")


def pick_area(rows: list[dict]) -> dict:
    """One area per criterion for the guide: prefer areas with terrain chunks, then the area
    named like the criterion, then the largest region (easiest to hit)."""
    return min(rows, key=lambda r: (not r.get("chunk_count"),
                                    r["subzone"] != r["criterion"],
                                    -(r.get("chunk_count") or 0), r["area_id"]))


def guide_spot(area: dict, zb: ZoneBounds) -> tuple[float, float] | None:
    """Map % to send a player to. The best spot unless it falls off the zone map (TomTom and
    the /run encoding need 0-100), else the on-map chunk nearest the region's centroid."""
    b = area["best_spot"]
    if 0 <= b["map_x"] < 99.95 and 0 <= b["map_y"] < 99.95:
        return b["map_x"], b["map_y"]
    cx, cy = area["centroid_world"]["x"], area["centroid_world"]["y"]
    best = None
    for c in area["chunks"]:
        x, y = (c["min_x"] + c["max_x"]) / 2, (c["min_y"] + c["max_y"]) / 2
        mx, my = zb.to_map(x, y)
        if 0 <= mx < 99.95 and 0 <= my < 99.95:
            d = (x - cx) ** 2 + (y - cy) ** 2
            if best is None or d < best[0]:
                best = (d, mx, my)
    return (round(best[1], 2), round(best[2], 2)) if best else None


RUN_LIMIT = 255  # max length of a chat line or macro


def run_commands(ach: int, uimap: int, spots: list[tuple[int, tuple[float, float] | None]]) -> list[str]:
    """/run lines that add a TomTom waypoint for every criterion of `ach` not yet completed.

    `spots` pairs each criterion's Criteria ID with its map %. The in-game criterion index
    order follows neither the DB2 nor the IDs, so criteria are looked up by ID instead. Each
    line covers a run of IDs: it packs six-digit spots (x and y in tenths of a percent) in ID
    order and counts the ID up from the run's start. IDs with no spot (gaps, WMO areas) are
    packed as '------' and skipped. The waypoint takes the game's own criterion name.
    """
    def tenths(v: float) -> int:  # same rounding as the table's {:.1f}
        return min(999, int(f"{v:.1f}".replace(".", "")))

    todo = sorted((cid, "%03d%03d" % (tenths(xy[0]), tenths(xy[1]))) for cid, xy in spots if xy)

    def cmd(part: list[tuple[int, str]]) -> str:
        slot = dict(part)
        ids = range(part[0][0], part[-1][0] + 1)
        data = "".join(slot.get(i, "------") for i in ids)
        get = f"n,_,c=GetAchievementCriteriaInfoByID({ach},i)"
        add = f"TomTom:AddWaypoint({uimap},x/1e3,y/1e3,{{title=n}})"
        # Only look up IDs that have a spot: a gap may not be a criterion of this achievement.
        body = (f'if x>"/"then {get}if not c then {add}end end' if len(slot) < len(ids)
                else f"{get}if not c then {add}end")
        return f'/run i={part[0][0] - 1} for x,y in("{data}"):gmatch"(...)(...)"do i=i+1 {body} end'

    # Split the ID-sorted spots into as few lines as fit (IDs can have big gaps), preferring
    # the split whose longest line is shortest. best[j] = (lines, longest) for todo[:j].
    n = len(todo)
    best = [(0, 0, None)] + [None] * n
    for j in range(1, n + 1):
        for i in range(j):
            if best[i] is None:
                continue
            length = len(cmd(todo[i:j]))
            if length > RUN_LIMIT:
                continue
            cand = (best[i][0] + 1, max(best[i][1], length), i)
            if best[j] is None or cand[:2] < best[j][:2]:
                best[j] = cand
    if best[n] is None:
        raise ValueError(f"a criterion of achievement {ach} does not fit in a {RUN_LIMIT}-char /run line")
    out, j = [], n
    while j:
        i = best[j][2]
        out.append(cmd(todo[i:j]))
        j = i
    return out[::-1]


def guide_zones(zb_of, areas):
    """The route guide's content, shared by the Markdown and BBCode writers: per continent,
    per zone, the (criterion, map %) rows sorted by name and the /run lines that waypoint
    only the criteria the player still lacks. Map % is None for areas without terrain."""
    cont_id = {v: k for k, v in CONTINENTS.items()}
    by_cont = defaultdict(lambda: defaultdict(list))
    for a in areas:
        by_cont[a["continent"]][(a["zone"], a["zone_id"])].append(a)
    out = []
    for cname in sorted(by_cont, key=lambda c: cont_id[c]):
        zones = []
        for (zname, zid), zareas in sorted(by_cont[cname].items()):
            zb = zb_of[(cont_id[cname], zid)]
            by_crit = defaultdict(list)
            for a in zareas:
                by_crit[a["criteria_id"]].append(a)
            picks = [pick_area(rs) for rs in by_crit.values()]
            spots = [guide_spot(p, zb) if p["chunk_count"] else None for p in picks]
            rows = [(p["criterion"], xy) for p, xy in
                    sorted(zip(picks, spots), key=lambda ps: (ps[0]["criterion"].lower(), ps[0]["area_id"]))]
            achs = {p["achievement_id"] for p in picks}
            runs = []
            if len(achs) == 1 and None not in achs and any(spots):
                runs = run_commands(achs.pop(), zb.uimap_id,
                                    [(p["criteria_id"], xy) for p, xy in zip(picks, spots)])
            zones.append((zname, zb.uimap_id, rows, runs))
        out.append((cname, zones))
    return out


def write_markdown(path: Path, source, zb_of, areas):
    """Route guide: H1 per continent, H2 per zone, a table with one row (and /way) per
    criterion, and /run lines that waypoint only the criteria the player still lacks."""
    guide = guide_zones(zb_of, areas)
    lines = []
    if source != "achievement":
        lines += [f"> **Note:** the requirement list came from `{source}`, not the achievement data.", ""]
    lines += ["## Contents", ""]
    for cname, zones in guide:
        lines.append(f"- [{cname}](#{md_anchor(cname)})")
        lines += [f"  - [{z[0]}](#{md_anchor(z[0])})" for z in zones]
    lines.append("")
    for cname, zones in guide:
        lines += [f"# {cname}", ""]
        for zname, uimap, rows, runs in zones:
            lines += [f"## {zname}", "", "| Area | Coordinates | TomTom |", "|---|---|---|"]
            for name, xy in rows:
                if xy:
                    coords = f"{xy[0]:.1f}, {xy[1]:.1f}"
                    way = f"`/way #{uimap} {xy[0]:.1f} {xy[1]:.1f} {md_cell(name)}`"
                else:
                    coords, way = "*WMO*", ""
                lines.append(f"| {md_cell(name)} | {coords} | {way} |")
            lines.append("")
            for c in runs:
                lines += ["```", c, "```", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def bb(s) -> str:
    """Keep text from being read as Wowhead markup."""
    return str(s).replace("[", "(").replace("]", ")")


def write_bbcode(path: Path, source, zb_of, areas):
    """The Markdown guide in Wowhead guide markup: [h2] per continent, [h3] per zone (the
    guide editor builds its own table of contents from headings), then the same table and
    /run lines. /way stays bare: Wowhead turns it into a copyable component."""
    lines = []
    if source != "achievement":
        lines += [f"[b]Note:[/b] the requirement list came from {bb(source)}, not the achievement data.", ""]
    for cname, zones in guide_zones(zb_of, areas):
        lines += [f"[h2]{bb(cname)}[/h2]", ""]
        for zname, uimap, rows, runs in zones:
            lines += [f"[h3]{bb(zname)}[/h3]", "[table border=1 cellpadding=4]",
                      "[tr][td][b]Area[/b][/td][td][b]Coordinates[/b][/td][td][b]TomTom[/b][/td][/tr]"]
            for name, xy in rows:
                if xy:
                    coords = f"{xy[0]:.1f}, {xy[1]:.1f}"
                    way = f"/way #{uimap} {xy[0]:.1f} {xy[1]:.1f} {bb(name)}"
                else:
                    coords, way = "[i]WMO[/i]", ""
                lines.append(f"[tr][td]{bb(name)}[/td][td]{coords}[/td][td]{way}[/td][/tr]")
            lines += ["[/table]", ""]
            for c in runs:
                lines += [f"[code]{c}[/code]", ""]
    path.write_text("\n".join(lines), encoding="utf-8")

if __name__ == "__main__":
    sys.exit(main())
