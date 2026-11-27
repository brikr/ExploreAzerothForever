"""wago.tools access with a local on-disk cache.

Everything is downloaded sequentially and stored under data/<build>/ so a
re-run only fetches what is missing.
"""
from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://wago.tools"
USER_AGENT = "explore-regions/1.0"
REQUEST_DELAY = 0.25  # seconds between network requests


def _get(url: str, retries: int = 3) -> bytes:
    last = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = resp.read()
            time.sleep(REQUEST_DELAY)
            return data
        except Exception as exc:  # network hiccup: back off and retry
            last = exc
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"GET {url} failed: {last}")


def latest_build(product: str = "wowf") -> str:
    builds = json.loads(_get(f"{BASE}/api/builds"))
    if product not in builds or not builds[product]:
        raise RuntimeError(f"no builds listed for product {product!r}")
    return builds[product][0]["version"]


class Wago:
    def __init__(self, build: str, data_root: Path):
        self.build = build
        self.root = data_root / build
        (self.root / "db2").mkdir(parents=True, exist_ok=True)
        (self.root / "adt").mkdir(parents=True, exist_ok=True)

    def db2_csv(self, table: str) -> Path:
        path = self.root / "db2" / f"{table}.csv"
        if not path.exists():
            url = f"{BASE}/db2/{table}/csv?build={urllib.parse.quote(self.build)}"
            print(f"  fetching DB2 {table}")
            path.write_bytes(_get(url))
        return path

    def root_adt_index(self, map_dir: str) -> dict[tuple[int, int], int]:
        """Map (tx, ty) -> fileDataID for root ADTs of a map (no _obj/_tex/_lod)."""
        map_dir = map_dir.lower()
        path = self.root / f"files_{map_dir}.json"
        if not path.exists():
            q = urllib.parse.urlencode({"search": f"world/maps/{map_dir}/{map_dir}_", "version": self.build})
            print(f"  fetching file listing for {map_dir}")
            path.write_bytes(_get(f"{BASE}/api/files?{q}"))
        listing = json.loads(path.read_text())
        pat = re.compile(rf"^world/maps/{re.escape(map_dir)}/{re.escape(map_dir)}_(\d+)_(\d+)\.adt$")
        out = {}
        for fdid, name in listing.items():
            m = pat.match(name.lower())
            if m:
                out[(int(m.group(1)), int(m.group(2)))] = int(fdid)
        return out

    def adt(self, map_dir: str, tx: int, ty: int, fdid: int) -> bytes:
        path = self.root / "adt" / f"{map_dir.lower()}_{tx}_{ty}.adt"
        if not path.exists():
            print(f"  downloading {path.name} (fdid {fdid})")
            data = _get(f"{BASE}/api/casc/{fdid}?download&version={urllib.parse.quote(self.build)}")
            tmp = path.with_suffix(".part")
            tmp.write_bytes(data)
            tmp.replace(path)
        return path.read_bytes()
