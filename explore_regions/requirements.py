"""Resolve which subzones the "Explore Azeroth" meta-achievement requires.

Explore Azeroth -> (criteria referencing) Explore <Continent> -> Explore <Zone>
-> explore criteria whose asset is a WorldMapOverlay -> AreaTable IDs.

The two criteria types involved are detected from the data and verified, not
hard-coded blindly.
"""
from __future__ import annotations

import csv
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

CONTINENTS = {0: "Eastern Kingdoms", 1: "Kalimdor"}


def read_csv(path: Path) -> list[dict[str, str]]:
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


@dataclass
class Requirement:
    continent_id: int
    zone_id: int
    zone_name: str
    achievement_id: int | None
    criteria_id: int | None
    criterion_name: str
    overlay_id: int | None
    area_ids: list[int]


@dataclass
class Resolution:
    source: str                       # "achievement" or "areabit-fallback"
    requirements: list[Requirement]
    notes: list[str] = field(default_factory=list)


class AchievementNotFound(Exception):
    def __init__(self, title: str, candidates: list[tuple[int, str]]):
        self.title = title
        self.candidates = candidates
        super().__init__(f"achievement {title!r} not found; candidates: {candidates}")


class Tables:
    def __init__(self, paths: dict[str, Path | None]):
        def load(name):
            p = paths.get(name)
            return read_csv(p) if p and p.exists() and p.stat().st_size > 0 else []
        self.area = {int(r["ID"]): r for r in load("AreaTable")}
        self.map = {int(r["ID"]): r for r in load("Map")}
        self.uimap = {int(r["ID"]): r for r in load("UiMap")}
        self.uimap_assign = load("UiMapAssignment")
        self.overlay = {int(r["ID"]): r for r in load("WorldMapOverlay")}
        self.achievement = {int(r["ID"]): r for r in load("Achievement")}
        self.ctree = {int(r["ID"]): r for r in load("CriteriaTree")}
        self.criteria = {int(r["ID"]): r for r in load("Criteria")}
        self.ctree_children = defaultdict(list)
        for r in self.ctree.values():
            self.ctree_children[int(r["Parent"])].append(r)
        for kids in self.ctree_children.values():
            kids.sort(key=lambda r: int(r["OrderIndex"]))

    def map_directory(self, continent_id: int) -> str:
        return self.map[continent_id]["Directory"].lower()

    def area_name(self, area_id: int) -> str:
        r = self.area.get(area_id)
        return r["AreaName_lang"] if r else f"<unknown {area_id}>"

    def zone_bounds(self, continent_id: int, zone_id: int) -> tuple[int, float, float, float, float]:
        """(uiMapID, minX, minY, maxX, maxY) for the zone's own UiMap."""
        rows = [r for r in self.uimap_assign
                if int(r["AreaID"]) == zone_id and int(r["MapID"]) == continent_id]
        if not rows:
            raise LookupError(f"no UiMapAssignment for zone {zone_id} on map {continent_id}")
        # Prefer a zone-type UiMap (Type 3) and the lowest OrderIndex.
        rows.sort(key=lambda r: (self.uimap.get(int(r["UiMapID"]), {}).get("Type") != "3",
                                 int(r["OrderIndex"])))
        r = rows[0]
        return (int(r["UiMapID"]), float(r["Region_0"]), float(r["Region_1"]),
                float(r["Region_3"]), float(r["Region_4"]))

    # -- criteria-tree helpers ------------------------------------------------
    def leaf_criteria(self, tree_id: int) -> list[tuple[dict, dict]]:
        """All (treeNode, criteria) leaves under a criteria tree."""
        out = []
        stack = [tree_id]
        while stack:
            t = stack.pop()
            node = self.ctree[t]
            cid = int(node["CriteriaID"])
            if cid and cid in self.criteria:
                out.append((node, self.criteria[cid]))
            stack.extend(int(k["ID"]) for k in reversed(self.ctree_children[t]))
        return out


def detect_types(t: Tables, root_ach: int) -> tuple[int, int]:
    """Detect (achievement-reference type, explore-overlay type) from the data.

    The reference type is the criteria type under the meta achievement whose
    assets are all Achievement IDs. The explore type is the type under the
    per-zone achievements whose assets are WorldMapOverlay IDs.
    """
    def ref_type(ach_id):
        leaves = t.leaf_criteria(int(t.achievement[ach_id]["Criteria_tree"]))
        types = {int(c["Type"]) for _, c in leaves}
        good = [ty for ty in types
                if all(int(c["Asset"]) in t.achievement for _, c in leaves if int(c["Type"]) == ty)]
        if len(good) != 1:
            raise RuntimeError(f"cannot identify achievement-reference criteria type under {ach_id}: {types}")
        return good[0], [int(c["Asset"]) for _, c in leaves if int(c["Type"]) == good[0]]

    ref, continents = ref_type(root_ach)
    zone_achs = []
    for cont in continents:
        ty, zs = ref_type(cont)
        if ty != ref:
            raise RuntimeError(f"inconsistent reference type {ty} vs {ref}")
        zone_achs += zs
    counts = Counter()
    for z in zone_achs:
        for _, c in t.leaf_criteria(int(t.achievement[z]["Criteria_tree"])):
            if int(c["Asset"]) in t.overlay:
                counts[int(c["Type"])] += 1
    if not counts:
        raise RuntimeError("no explore criteria with WorldMapOverlay assets found")
    return ref, counts.most_common(1)[0][0]


def resolve_from_achievements(t: Tables, title: str = "Explore Azeroth") -> Resolution:
    matches = [a for a in t.achievement.values() if a["Title_lang"] == title]
    if not matches:
        cands = sorted((int(a["ID"]), a["Title_lang"]) for a in t.achievement.values()
                       if "explore" in a["Title_lang"].lower() or "azeroth" in a["Title_lang"].lower())
        raise AchievementNotFound(title, cands)
    if len(matches) > 1:
        raise RuntimeError(f"multiple achievements titled {title!r}: {[m['ID'] for m in matches]}")
    root = int(matches[0]["ID"])
    ref_type, explore_type = detect_types(t, root)
    notes = [f"'{title}' = achievement {root}; criteria type {ref_type} = 'complete achievement', "
             f"type {explore_type} = 'explore WorldMapOverlay' (detected from data)"]

    reqs: list[Requirement] = []
    seen = set()

    def walk(ach_id: int, depth: int = 0):
        if ach_id in seen:
            return
        seen.add(ach_id)
        ach = t.achievement[ach_id]
        leaves = t.leaf_criteria(int(ach["Criteria_tree"]))
        explore = [(n, c) for n, c in leaves if int(c["Type"]) == explore_type]
        for n, c in leaves:
            ty = int(c["Type"])
            if ty == ref_type:
                walk(int(c["Asset"]), depth + 1)
            elif ty != explore_type:
                notes.append(f"achievement {ach_id} '{ach['Title_lang']}': ignored criteria {c['ID']} "
                             f"of unexpected type {ty} ('{n['Description_lang']}')")
        if not explore:
            return
        # Zone = most common parent of the overlay areas.
        parents = Counter()
        for _, c in explore:
            ov = t.overlay.get(int(c["Asset"]))
            for i in range(4):
                a = int(ov[f"AreaID_{i}"]) if ov else 0
                if a and a in t.area:
                    parents[int(t.area[a]["ParentAreaID"]) or a] += 1
        zone_id = parents.most_common(1)[0][0]
        zone = t.area[zone_id]
        cont = int(zone["ContinentID"])
        for n, c in explore:
            ov_id = int(c["Asset"])
            ov = t.overlay.get(ov_id)
            areas = [int(ov[f"AreaID_{i}"]) for i in range(4) if ov and int(ov[f"AreaID_{i}"])] if ov else []
            if not ov:
                notes.append(f"criteria {c['ID']} '{n['Description_lang']}': overlay {ov_id} missing")
            for a in areas:
                ar = t.area.get(a)
                if ar is None:
                    notes.append(f"overlay {ov_id}: area {a} not in AreaTable")
                    continue
                if int(ar["ContinentID"]) != cont:
                    notes.append(f"area {a} '{ar['AreaName_lang']}' is on continent {ar['ContinentID']} "
                                 f"but zone {zone_id} is on {cont}")
                if int(ar["ParentAreaID"]) not in (zone_id, 0):
                    notes.append(f"area {a} '{ar['AreaName_lang']}' parent is {ar['ParentAreaID']}, "
                                 f"not zone {zone_id} '{zone['AreaName_lang']}'")
            reqs.append(Requirement(cont, zone_id, zone["AreaName_lang"], ach_id, int(c["ID"]),
                                    n["Description_lang"], ov_id, areas))

    walk(root)
    return Resolution("achievement", reqs, notes)


def resolve_from_areabits(t: Tables) -> Resolution:
    reqs = []
    for a in sorted(t.area.values(), key=lambda r: int(r["ID"])):
        cont = int(a["ContinentID"])
        parent = int(a["ParentAreaID"])
        if cont not in CONTINENTS or int(a["AreaBit"]) <= 0 or parent == 0:
            continue
        zone = t.area.get(parent)
        reqs.append(Requirement(cont, parent, zone["AreaName_lang"] if zone else str(parent),
                                None, None, a["AreaName_lang"], None, [int(a["ID"])]))
    return Resolution("areabit-fallback", reqs,
                      ["Achievement tables missing/incomplete: fell back to every AreaTable row "
                       "with AreaBit > 0 and a parent zone on continents 0 and 1."])


def resolve(t: Tables, title: str = "Explore Azeroth") -> Resolution:
    if not (t.achievement and t.ctree and t.criteria and t.overlay):
        return resolve_from_areabits(t)
    try:
        res = resolve_from_achievements(t, title)
    except AchievementNotFound:
        raise
    except (KeyError, RuntimeError) as exc:
        fb = resolve_from_areabits(t)
        fb.notes.insert(0, f"Achievement resolution failed ({exc}).")
        return fb
    if not res.requirements:
        fb = resolve_from_areabits(t)
        fb.notes.insert(0, "Achievement resolution produced no explore criteria.")
        return fb
    return res
