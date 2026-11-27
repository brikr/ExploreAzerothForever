# AGENTS.md

Notes for agents and contributors working on this repository. The user-facing overview and run
commands are in [README.md](README.md).

## What this does

For a WoW Forever build, `run.py` finds every subzone the "Explore Azeroth" achievement requires.
It then works out the exact area of terrain that gives exploration credit for each one, and
writes that out as tables and ASCII maps.

The key fact: exploration credit is not a point in any database table. Each root ADT terrain
tile is split into 16×16 MCNK chunks of about 33.33 yards each, and every chunk header stores
one AreaTable ID. Standing on any chunk tagged with a subzone's ID gives credit for it. So a
subzone's trigger region is exactly the set of chunks carrying its ID.

The code uses only the Python standard library (3.10+), so there's nothing to install.

## Layout

```
run.py                       CLI entry point: orchestration, self-check, output writing
explore_regions/
  wago.py                    wago.tools HTTP client + on-disk cache (data/<build>/)
  adt.py                     root ADT parser -> Chunk(gx, gy, area_id); tile/chunk geometry
  requirements.py            DB2 loading (Tables) + achievement -> subzone resolution
  regions.py                 per-area stats, band edges, ASCII grids, ZoneBounds/map-% math
data/<build>/                cache (git-ignored): db2/*.csv, files_<map>.json, adt/*.adt
output/<build>/              results (tracked): CSV, JSON, needs_wmo.csv, summary.txt, grids/
```

## Pipeline (`run.py:main`)

1. **Pick the build.** Use `--build`, or the newest `wowf` entry from `/api/builds`.
2. **Load the DB2 tables.** `Map`, `AreaTable`, `UiMap`, `UiMapAssignment`, `WorldMapOverlay`,
   `Achievement`, `CriteriaTree` and `Criteria` are downloaded as CSV into `Tables`. A table
   that fails to download is treated as empty.
3. **Run the self-check** (`self_check`). This recomputes The Infectis Scar (area 2623 in
   Eastern Plaguelands) and compares it against the `KNOWN` constants. If anything differs,
   the run stops before processing anything else. `--skip-check` bypasses it and
   `--check-only` runs only this step.
4. **Resolve the requirements** (`requirements.resolve`):
   - Explore Azeroth → Explore Eastern Kingdoms / Explore Kalimdor → Explore \<Zone\> → explore
     criteria → `WorldMapOverlay.AreaID_0..3` → AreaTable IDs.
   - The two criteria types are found from the data, not hard-coded (`detect_types`).
     - The "complete achievement" type is the one whose assets are all Achievement IDs. It was
       type 8 in 1.60.1.
     - The "explore overlay" type is the one whose assets are WorldMapOverlay IDs. It was type
       43 in 1.60.1.
   - A zone's ID is the most common `ParentAreaID` among its overlay areas.
   - If no achievement has that exact title, `AchievementNotFound` is raised and `run.py`
     prints the candidates and exits with code 2. Don't guess a substitute: ask the user.
   - If the achievement tables are missing or the resolution fails, it falls back to every
     AreaTable row with `AreaBit > 0` that has a parent zone on continents 0 and 1. In that
     case `source` is set to `"areabit-fallback"`, and that value appears in the outputs.
5. **Load the terrain** (`World`). Each continent has its own grid,
   `{(gx, gy): area_id}`. For each zone, every tile in its UiMap bounds is loaded
   (`ZoneBounds.tiles`). `World.expand_for` then loads neighbouring tiles for up to 4 rounds,
   for as long as a required area touches a tile that hasn't been loaded yet. Regions are
   always computed from the whole continent grid, never from a single zone's tiles.
6. **Compute the regions** (`regions.region_stats`, `band_edges`):
   - Each area is processed once, even if several criteria point at it.
   - An area with zero chunks goes into `needs_wmo` instead of being dropped.
7. **Run the sanity checks.** Notes are added for:
   - unknown or wrong-continent area IDs on terrain
   - child areas of required subzones
   - missing tiles
   - chunks outside the zone's UiMap bounds
   - chunks tagged with the bare zone ID
8. **Write the outputs** (`write_outputs`).

## Geometry: the invariants

These are easy to get subtly wrong, so treat them as fixed:

- `TILE = 1600/3`, `CHUNK = TILE/16`. World X points north and world Y points west.
- The file name `<map>_<tx>_<ty>.adt` uses tx from Y and ty from X:
  `tx = floor(32 - Y/TILE)` and `ty = floor(32 - X/TILE)`.
- Chunks are keyed by **integer** global indices: `gx = tx*16 + indexX` (west → east) and
  `gy = ty*16 + indexY` (north → south). World bounds are always derived from these integers.
  Never key chunks by float coordinates: rounding produced striped grids in an earlier
  attempt.
- Chunk corners: `max_x = 32*TILE - gy*CHUNK` and `max_y = 32*TILE - gx*CHUNK`. The minimum
  corners are those minus `CHUNK`.
- `parse_root_adt` asserts two things: that each MCNK header's position (+0x68) matches the
  computed corner to within 0.01 yards, and that every tile has 256 chunks. Don't weaken
  these checks to get past an error. A failure means the format or the formula has changed.
- Root ADT layout: chunk magics are stored reversed (`KNCM` = MCNK), and each chunk is a
  4-byte magic followed by a 4-byte little-endian size. MCNK header offsets: `indexX` at
  +0x04, `indexY` at +0x08, `areaId` at +0x34, and the position at +0x68.
- Map %: `map_x = (maxY - Y)/(maxY - minY)*100` and `map_y = (maxX - X)/(maxX - minX)*100`.
  Bounds come from the **parent zone's** `UiMapAssignment` row (`Region_0/1/3/4` =
  minX/minY/maxX/maxY), never the continent's. Values outside 0–100 are legitimate for
  coastal regions and for Orgrimmar.
- The "best spot" is the chunk *inside* the region whose center is nearest the centroid, and
  it's reported at that chunk's center. A plain centroid can fall outside a concave region.
- `WorldMapOverlay` hit rectangles and texture offsets are **not** trigger regions. Use
  overlays only to link criteria to area IDs.

## wago.tools access (`wago.py`)

- Endpoints:
  - `/api/builds`
  - `/db2/<Table>/csv?build=`
  - `/api/files?search=&version=`
  - `/api/casc/<fdid>?download&version=`
- No authentication is needed. Requests are sequential, with a 0.25 s delay and 3 retries.
- A single file search per map (`world/maps/<dir>/<dir>_`) lists every file for that map. It's
  cached as `files_<dir>.json` and filtered by a regex down to root tiles, which drops the
  `_obj`, `_tex` and `_lod` variants. A tile missing from the listing means there's no
  terrain there (open ocean). It is not an error.
- Every download is cached and skipped if it's already present. ADT tiles are written to a
  `.part` file first and then renamed. A full run downloads about 600 MB. The map folder name
  comes from `Map.Directory` (`azeroth` for map 0, `kalimdor` for map 1).

## Outputs (`output/<build>/`)

| File | Contents |
|---|---|
| `explore_regions.csv` | One row per required area. `criteria_id` groups the areas that share a criterion. |
| `explore_regions.json` | `meta` (build, source, zone bounds, notes) plus every area's stats, `band_edges` and full chunk list. |
| `needs_wmo.csv` | Required areas with zero terrain chunks. |
| `summary.txt` | Counts, the WMO list and every sanity note. The same text is printed at the end of the run. |
| `grids/<Continent>__<Zone>.txt` | ASCII maps. North is up and west is on the left. `#` marks the subzone, `X` its best spot, `.` area 0, a space a missing tile, and letters are other areas (see the legend). |

Outputs are deterministic for a given build, so diffing `output/<old>/` against `output/<new>/`
is a good way to review changes between builds.

## Known behaviour (1.60.1.71139)

- In this build the achievement has 549 criteria covering 597 areas, and 45 criteria
  reference more than one area.
- A criterion seems to be completed by exploring any one area of its overlay, but this hasn't
  been confirmed in game.
- Child areas such as Stormwind Harbor, Darnassus's terraces and Thunder Bluff's rises have
  their own IDs. Their chunks are **not** counted in the parent city's region.
- Zones that aren't in the original game: Riverglades (16591), Mount Hyjal (616) and
  Shen'dralas (16651).
- EPL's UiMap ID is 1423 in this build. Look UiMaps up through
  `UiMapAssignment.AreaID == zone`, never by a hard-coded ID.

## Not implemented

**WMO areas.** Cities and caves such as Undercity take their area from WMO groups and
`WMOAreaTable`, not from terrain chunks, so they appear in `needs_wmo.csv`. The maintainer
chose not to publish coordinates for these, because there are only a few and they're well
known. Don't add WMO parsing unless asked.

## Working on the code

- **Self-check constants.** `KNOWN` in `run.py` is pinned to build 1.60.1.71139. If a future
  build legitimately changes Eastern Plaguelands' terrain, the check will fail. Confirm the
  change is real (for example by inspecting the grid) before updating `KNOWN`, and don't just
  loosen the tolerances. The current 0.06 tolerance only exists because the reference values
  were rounded to one decimal place.
- **Read the notes.** When something looks off, check `summary.txt` first: unexpected
  conditions are reported there as notes, not raised as errors.
- **Faster iteration.** Use `--zone` to process a single zone and keep runs short. The cache
  makes re-runs fast either way.
- **Don't commit `data/`.**
- **Keep the module split.** Network code goes in `wago.py`, binary parsing in `adt.py`, game
  data logic in `requirements.py`, geometry and rendering in `regions.py`, and orchestration
  and file output in `run.py`.
