#!/usr/bin/env python3
"""
Swiss Roundabouts & Cantonal Borders (OSM + BFS)
Deduplicates OSM roundabout ways via exact shared-node graph components,
matches each physical roundabout to Swiss cantons and BFS municipalities,
extracts the exact BFS Röstigraben (DE-FR shared municipal arcs), and
generates processed data plus a standalone Swiss-style vector figure.svg.

Standard library only. Re-run with --fetch to refresh raw caches from APIs.
"""

import argparse
import csv
import json
import math
import shutil
import subprocess
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = ROOT / "data" / "raw"
PROCESSED_DIR = ROOT / "data" / "processed"
FIGURES_DIR = ROOT / "figures"

BFS_CANTONS = {
    1: "CH-ZH", 2: "CH-BE", 3: "CH-LU", 4: "CH-UR", 5: "CH-SZ", 6: "CH-OW", 7: "CH-NW",
    8: "CH-GL", 9: "CH-ZG", 10: "CH-FR", 11: "CH-SO", 12: "CH-BS", 13: "CH-BL", 14: "CH-SH",
    15: "CH-AR", 16: "CH-AI", 17: "CH-SG", 18: "CH-GR", 19: "CH-AG", 20: "CH-TG", 21: "CH-TI",
    22: "CH-VD", 23: "CH-VS", 24: "CH-NE", 25: "CH-GE", 26: "CH-JU",
}

CANTON_LANG = {
    "CH-GE": "FR", "CH-VD": "FR", "CH-NE": "FR", "CH-JU": "FR",
    "CH-FR": "FR/DE", "CH-VS": "FR/DE", "CH-BE": "DE/FR",
    "CH-TI": "IT", "CH-GR": "DE/RM/IT",
}

CANTON_SHORT = {
    "CH-AG": "Aargau", "CH-AI": "Appenzell I.", "CH-AR": "Appenzell A.",
    "CH-BE": "Bern", "CH-BL": "Basel-Land", "CH-BS": "Basel-Stadt",
    "CH-FR": "Fribourg", "CH-GE": "Geneva", "CH-GL": "Glarus",
    "CH-GR": "Graubünden", "CH-JU": "Jura", "CH-LU": "Lucerne",
    "CH-NE": "Neuchâtel", "CH-NW": "Nidwalden", "CH-OW": "Obwalden",
    "CH-SG": "St. Gallen", "CH-SH": "Schaffhausen", "CH-SO": "Solothurn",
    "CH-SZ": "Schwyz", "CH-TG": "Thurgau", "CH-TI": "Ticino",
    "CH-UR": "Uri", "CH-VD": "Vaud", "CH-VS": "Valais",
    "CH-ZG": "Zug", "CH-ZH": "Zurich",
}

LANG_CODE = {"1": "DE", "2": "FR", "3": "IT", "4": "RM"}
LANG_NAME = {"DE": "German", "FR": "French", "IT": "Italian", "RM": "Romansh"}
STALAN_NAME = {"1": "Urban", "2": "Intermediate", "3": "Rural"}
MONT_NAME = {"0": "Non-mountain", "1": "Mountain"}

# Hand-tuned visual label positions (lon, lat) for clean, collision-free Swiss map labels
CANTON_LABEL_POS = {
    "CH-JU": (7.16, 47.37),
    "CH-NE": (6.80, 47.00),
    "CH-VD": (6.60, 46.60),
    "CH-GE": (6.00, 46.14),
    "CH-FR": (7.06, 46.67),
    "CH-VS": (7.86, 46.23),
    "CH-BE": (7.64, 46.94),
    "CH-SO": (7.54, 47.27),
    "CH-BL": (7.72, 47.46),
    "CH-BS": (7.54, 47.61),
    "CH-AG": (8.16, 47.41),
    "CH-ZH": (8.66, 47.42),
    "CH-SH": (8.64, 47.72),
    "CH-TG": (9.08, 47.57),
    "CH-SG": (9.32, 47.24),
    "CH-AR": (9.38, 47.37),
    "CH-AI": (9.41, 47.31),
    "CH-LU": (8.12, 47.08),
    "CH-ZG": (8.54, 47.16),
    "CH-SZ": (8.76, 47.06),
    "CH-GL": (9.07, 46.98),
    "CH-NW": (8.39, 46.93),
    "CH-OW": (8.21, 46.85),
    "CH-UR": (8.64, 46.78),
    "CH-GR": (9.65, 46.66),
    "CH-TI": (8.82, 46.27),
}

# Print-inspired Swiss editorial colors
COLORS = {
    "paper": "#f7f6f2",
    "surface": "#eeece6",
    "ink": "#161614",
    "muted": "#5e5c56",
    "subtle": "#9d9a92",
    "rule": "#d4d0c7",
    "canton_stroke": "#c4c0b6",
    "lake_stroke": "#ccc8be",
    "FR": "#b54534",
    "IT": "#b6842c",
    "DE": "#35536b",
    "RM": "#8f8b82",
}


def fetch_raw():
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    headers = {"User-Agent": "SwissRoundaboutsMiniProject/1.0"}

    # 1. OSM roundabouts in Switzerland
    q = """
    [out:json][timeout:60];
    area["ISO3166-1"="CH"][admin_level=2]->.ch;
    (
      way["junction"="roundabout"](area.ch);
      node["highway"="mini_roundabout"](area.ch);
    );
    out body center;
    """
    req = urllib.request.Request(
        "https://overpass-api.de/api/interpreter",
        data=urllib.parse.urlencode({"data": q}).encode(),
        headers=headers,
    )
    with urllib.request.urlopen(req, timeout=70) as r:
        (RAW_DIR / "osm_roundabouts_ch.json").write_bytes(r.read())

    # 2. swiss-maps 2021 TopoJSON
    req = urllib.request.Request(
        "https://cdn.jsdelivr.net/npm/swiss-maps@4/2021/ch-combined.json", headers=headers
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        (RAW_DIR / "swiss_maps_2021_topo.json").write_bytes(r.read())

    # 3. Official BFS 2021 commune levels (language, urbanization, mountain)
    req = urllib.request.Request(
        "https://www.agvchapp.bfs.admin.ch/api/communes/levels?date=01-01-2021", headers=headers
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        txt = r.read().decode("utf-8-sig")
    rows = list(csv.DictReader(txt.splitlines()))
    (RAW_DIR / "bfs_communes_2021.json").write_text(json.dumps(rows))

    # 4. Wikidata Swiss cantons (population and area)
    sparql_cantons = """
    SELECT ?iso ?cantonLabel ?pop ?area WHERE {
      ?canton wdt:P31 wd:Q23058 ;
              wdt:P300 ?iso ;
              wdt:P1082 ?pop ;
              wdt:P2046 ?area .
      SERVICE wikibase:label { bd:serviceParam wikibase:language "en". }
    }
    """
    req = urllib.request.Request(
        "https://query.wikidata.org/sparql?"
        + urllib.parse.urlencode({"query": sparql_cantons, "format": "json"}),
        headers=headers,
    )
    with urllib.request.urlopen(req, timeout=25) as r:
        wdata = json.loads(r.read().decode())["results"]["bindings"]
    cantons = {
        b["iso"]["value"]: {
            "name": b["cantonLabel"]["value"],
            "pop": int(float(b["pop"]["value"])),
            "area_km2": float(b["area"]["value"]),
        }
        for b in wdata
    }
    (RAW_DIR / "wikidata_cantons.json").write_text(json.dumps(cantons))

    # 5. Wikidata Swiss municipalities (population and area by BFS code)
    sparql_munis = """
    SELECT ?bfs (MAX(?pop) AS ?p) (MAX(?area) AS ?a) WHERE {
      ?m wdt:P771 ?bfs .
      ?m wdt:P31/wdt:P279* wd:Q70208 .
      OPTIONAL { ?m wdt:P1082 ?pop . }
      OPTIONAL { ?m wdt:P2046 ?area . }
    } GROUP BY ?bfs
    """
    req = urllib.request.Request(
        "https://query.wikidata.org/sparql?"
        + urllib.parse.urlencode({"query": sparql_munis, "format": "json"}),
        headers=headers,
    )
    with urllib.request.urlopen(req, timeout=35) as r:
        wres = json.loads(r.read().decode())["results"]["bindings"]
    wmap = {}
    for b in wres:
        try:
            bid = int(b["bfs"]["value"])
            wmap[str(bid)] = {
                "pop": int(float(b["p"]["value"])) if "p" in b else 0,
                "area": float(b["a"]["value"]) if "a" in b else 0.0,
            }
        except ValueError:
            pass
    (RAW_DIR / "wikidata_municipalities.json").write_text(json.dumps(wmap))


def decode_topo(topo):
    sx, sy = topo["transform"]["scale"]
    tx, ty = topo["transform"]["translate"]
    arcs = []
    for arc in topo["arcs"]:
        pts = []
        x = y = 0
        for dx, dy in arc:
            x += dx
            y += dy
            pts.append((x * sx + tx, y * sy + ty))
        arcs.append(pts)
    return arcs


def decode_ring(arc_indices, arcs):
    ring = []
    for idx in arc_indices:
        pts = arcs[idx] if idx >= 0 else list(reversed(arcs[~idx]))
        ring.extend(pts[1:] if ring else pts)
    return ring


def extract_polys(geom, arcs):
    t = geom["type"]
    if t == "Polygon":
        return [[decode_ring(r, arcs) for r in geom["arcs"]]]
    if t == "MultiPolygon":
        return [[decode_ring(r, arcs) for r in poly] for poly in geom["arcs"]]
    return []


def pt_in_ring(x, y, ring):
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / (yj - yi) + xi):
            inside = not inside
        j = i
    return inside


def pt_in_poly(x, y, poly):
    if not pt_in_ring(x, y, poly[0]):
        return False
    for hole in poly[1:]:
        if pt_in_ring(x, y, hole):
            return False
    return True


def bbox_of_polys(polys):
    xs = [p[0] for poly in polys for p in poly[0]]
    ys = [p[1] for poly in polys for p in poly[0]]
    return (min(xs), min(ys), max(xs), max(ys))


def deduplicate_osm(osm):
    ways = [e for e in osm["elements"] if e["type"] == "way"]
    minis = [e for e in osm["elements"] if e["type"] == "node"]

    parent = {i: i for i in range(len(ways))}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    node_to_way = {}
    for i, w in enumerate(ways):
        for nid in w.get("nodes", []):
            if nid in node_to_way:
                union(i, node_to_way[nid])
            else:
                node_to_way[nid] = i

    comps = defaultdict(list)
    for i, w in enumerate(ways):
        comps[find(i)].append(w)

    physical = []
    for idx, (_, wlist) in enumerate(sorted(comps.items()), start=1):
        lons = [w["center"]["lon"] for w in wlist if "center" in w]
        lats = [w["center"]["lat"] for w in wlist if "center" in w]
        physical.append({
            "id": f"std-{idx}",
            "lon": sum(lons) / len(lons),
            "lat": sum(lats) / len(lats),
            "kind": "standard",
            "ways": len(wlist),
        })

    mini_idx = 0
    for m in minis:
        if m["id"] not in node_to_way:
            mini_idx += 1
            physical.append({
                "id": f"mini-{mini_idx}",
                "lon": m["lon"],
                "lat": m["lat"],
                "kind": "mini",
                "ways": 1,
            })

    return physical, len(ways), len(comps), mini_idx


def make_projector(lon_min, lon_max, lat_min, lat_max, x0, y0, width, height):
    cos_lat = math.cos(math.radians((lat_min + lat_max) / 2.0))
    span_x = (lon_max - lon_min) * cos_lat
    span_y = lat_max - lat_min
    scale = min(width / span_x, height / span_y)
    used_w = span_x * scale
    used_h = span_y * scale
    ox = x0 + (width - used_w) / 2.0
    oy = y0 + (height - used_h) / 2.0

    def project(lon, lat):
        px = ox + (lon - lon_min) * cos_lat * scale
        py = oy + (lat_max - lat) * scale
        return (px, py)

    return project


def polys_to_svg_path(polys, project, dec=1):
    parts = []
    for poly in polys:
        for ring in poly:
            if len(ring) < 3:
                continue
            coords = [project(lon, lat) for lon, lat in ring]
            d = f"M{coords[0][0]:.{dec}f},{coords[0][1]:.{dec}f}"
            d += "".join(f"L{x:.{dec}f},{y:.{dec}f}" for x, y in coords[1:]) + "Z"
            parts.append(d)
    return " ".join(parts)


def arcs_to_svg_path(arc_ids, decoded_arcs, project, dec=1):
    parts = []
    for aid in arc_ids:
        pts = decoded_arcs[aid]
        if len(pts) < 2:
            continue
        coords = [project(lon, lat) for lon, lat in pts]
        d = f"M{coords[0][0]:.{dec}f},{coords[0][1]:.{dec}f}"
        d += "".join(f"L{x:.{dec}f},{y:.{dec}f}" for x, y in coords[1:])
        parts.append(d)
    return " ".join(parts)


def run():
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    FIGURES_DIR.mkdir(parents=True, exist_ok=True)
    osm = json.loads((RAW_DIR / "osm_roundabouts_ch.json").read_text())
    topo = json.loads((RAW_DIR / "swiss_maps_2021_topo.json").read_text())
    bfs_rows = json.loads((RAW_DIR / "bfs_communes_2021.json").read_text())
    canton_meta = json.loads((RAW_DIR / "wikidata_cantons.json").read_text())
    wd_muni_raw = json.loads((RAW_DIR / "wikidata_municipalities.json").read_text())

    # Remap Moutier (BFS 700 in 2021 polygons -> BFS 6831 after 2026 transfer to Jura)
    wd_muni = {int(k): v for k, v in wd_muni_raw.items()}
    if 700 not in wd_muni and 6831 in wd_muni:
        wd_muni[700] = wd_muni[6831]

    bfs_by_id = {int(r["BfsCode"]): r for r in bfs_rows}
    decoded_arcs = decode_topo(topo)

    # Extract canton polygons
    canton_polys = {}
    for g in topo["objects"]["cantons"]["geometries"]:
        iso = BFS_CANTONS[int(g["id"])]
        polys = extract_polys(g, decoded_arcs)
        canton_polys[iso] = (polys, bbox_of_polys(polys))

    # Extract lake polygons
    lake_polys = []
    for g in topo["objects"]["lakes"]["geometries"]:
        lake_polys.extend(extract_polys(g, decoded_arcs))

    # Extract municipality polygons + spatial grid + exact Röstigraben shared arcs
    muni_polys = []
    grid = defaultdict(list)
    arc_langs = defaultdict(set)

    def collect_arcs(obj, lang):
        if isinstance(obj, int):
            arc_langs[obj if obj >= 0 else ~obj].add(lang)
        else:
            for item in obj:
                collect_arcs(item, lang)

    for g in topo["objects"]["municipalities"]["geometries"]:
        mid = int(g["id"])
        if mid not in bfs_by_id:
            continue
        collect_arcs(g["arcs"], bfs_by_id[mid]["SPRGEB2016"])
        polys = extract_polys(g, decoded_arcs)
        if not polys:
            continue
        bb = bbox_of_polys(polys)
        idx = len(muni_polys)
        muni_polys.append((mid, polys, bb))
        for gx in range(int(bb[0] * 10), int(bb[2] * 10) + 1):
            for gy in range(int(bb[1] * 10), int(bb[3] * 10) + 1):
                grid[(gx, gy)].append(idx)

    rosti_arc_ids = sorted(aid for aid, langs in arc_langs.items() if "1" in langs and "2" in langs)
    de_it_arc_ids = sorted(aid for aid, langs in arc_langs.items() if "1" in langs and "3" in langs)

    # Deduplicate physical roundabouts
    physical, raw_ways, n_std, n_mini = deduplicate_osm(osm)

    # Spatial join each roundabout to canton and BFS municipality
    canton_counts = defaultdict(lambda: {"std": 0, "mini": 0})
    muni_counts = defaultdict(lambda: {"std": 0, "mini": 0})

    for pt in physical:
        lon, lat = pt["lon"], pt["lat"]
        c_iso = None
        for iso, (polys, bb) in canton_polys.items():
            if bb[0] <= lon <= bb[2] and bb[1] <= lat <= bb[3]:
                if any(pt_in_poly(lon, lat, p) for p in polys):
                    c_iso = iso
                    break
        pt["canton"] = c_iso
        if c_iso:
            canton_counts[c_iso]["std" if pt["kind"] == "standard" else "mini"] += 1

        cell = (int(lon * 10), int(lat * 10))
        m_id = None
        for idx in grid.get(cell, []):
            mid, polys, bb = muni_polys[idx]
            if bb[0] <= lon <= bb[2] and bb[1] <= lat <= bb[3]:
                if any(pt_in_poly(lon, lat, p) for p in polys):
                    m_id = mid
                    break
        pt["bfs_muni"] = m_id
        if m_id is not None:
            r = bfs_by_id[m_id]
            pt["muni_name"] = r["Name"]
            pt["lang"] = LANG_CODE[r["SPRGEB2016"]]
            pt["urban"] = STALAN_NAME[r["STALAN2012"]]
            pt["mountain"] = MONT_NAME[r["MONT2019"]]
            muni_counts[m_id]["std" if pt["kind"] == "standard" else "mini"] += 1
        else:
            pt["muni_name"] = ""
            # Fallback to canton majority language if slightly on border
            pt["lang"] = CANTON_LANG.get(c_iso, "DE").split("/")[0] if c_iso else "DE"
            pt["urban"] = ""
            pt["mountain"] = ""

    # Write clean CSV of all deduplicated physical roundabouts
    with (PROCESSED_DIR / "roundabouts_ch.csv").open("w", newline="") as f:
        w = csv.DictWriter(
            f,
            fieldnames=[
                "id", "lon", "lat", "kind", "ways", "canton",
                "bfs_muni", "muni_name", "lang", "urban", "mountain",
            ],
        )
        w.writeheader()
        for pt in physical:
            w.writerow({
                **pt,
                "lon": f"{pt['lon']:.6f}",
                "lat": f"{pt['lat']:.6f}",
            })

    # Compute canton summaries
    canton_rows = []
    for iso, meta in canton_meta.items():
        c = canton_counts[iso]
        tot = c["std"] + c["mini"]
        pop = meta["pop"]
        area = meta["area_km2"]
        lang_tag = CANTON_LANG.get(iso, "DE")
        canton_rows.append({
            "iso": iso,
            "code": iso.split("-")[1],
            "name": CANTON_SHORT[iso],
            "lang": lang_tag,
            "primary_lang": lang_tag.split("/")[0],
            "bilingual": "/" in lang_tag,
            "std": c["std"],
            "mini": c["mini"],
            "total": tot,
            "pop": pop,
            "area_km2": round(area, 2),
            "per_100k": round(tot / pop * 100000, 1),
            "std_per_100k": round(c["std"] / pop * 100000, 1),
            "per_100km2": round(tot / area * 100, 1),
            "std_per_100km2": round(c["std"] / area * 100, 1),
        })
    canton_rows.sort(key=lambda r: r["per_100k"], reverse=True)

    # Aggregate by language region, urbanization x language, mountain x language, bilingual cantons
    def aggregate_munis(key_fn):
        agg = defaultdict(lambda: {"munis": 0, "std": 0, "mini": 0, "pop": 0, "area": 0.0})
        for mid, r in bfs_by_id.items():
            k = key_fn(r)
            if k is None:
                continue
            c = muni_counts[mid]
            w = wd_muni.get(mid, {"pop": 0, "area": 0.0})
            agg[k]["munis"] += 1
            agg[k]["std"] += c["std"]
            agg[k]["mini"] += c["mini"]
            agg[k]["pop"] += w["pop"]
            agg[k]["area"] += w["area"]
        out = {}
        for k, v in agg.items():
            tot = v["std"] + v["mini"]
            pop = v["pop"]
            area = v["area"]
            out[k] = {
                "munis": v["munis"],
                "std": v["std"],
                "mini": v["mini"],
                "total": tot,
                "pop": pop,
                "area_km2": round(area, 1),
                "per_100k": round(tot / pop * 100000, 1) if pop else 0.0,
                "std_per_100k": round(v["std"] / pop * 100000, 1) if pop else 0.0,
                "per_100km2": round(tot / area * 100, 1) if area else 0.0,
            }
        return out

    by_lang = aggregate_munis(lambda r: LANG_CODE[r["SPRGEB2016"]])
    by_urban_lang = aggregate_munis(lambda r: f"{STALAN_NAME[r['STALAN2012']]}|{LANG_CODE[r['SPRGEB2016']]}")
    by_mont_lang = aggregate_munis(lambda r: f"{MONT_NAME[r['MONT2019']]}|{LANG_CODE[r['SPRGEB2016']]}")
    bilingual_raw = aggregate_munis(
        lambda r: f"{r['CantonId']}|{LANG_CODE[r['SPRGEB2016']]}"
        if r["CantonId"] in ("2", "10", "23")
        else None
    )

    bilingual_pairs = [
        {"canton": "Fribourg", "code": "FR", "DE": bilingual_raw["10|DE"], "FR": bilingual_raw["10|FR"]},
        {"canton": "Valais", "code": "VS", "DE": bilingual_raw["23|DE"], "FR": bilingual_raw["23|FR"]},
        {"canton": "Bern", "code": "BE", "DE": bilingual_raw["2|DE"], "FR": bilingual_raw["2|FR"]},
    ]

    summary = {
        "meta": {
            "raw_ways": raw_ways,
            "standard_roundabouts": n_std,
            "mini_roundabouts": n_mini,
            "total_roundabouts": len(physical),
            "rostigraben_arcs": len(rosti_arc_ids),
            "note": "Moutier (2021 BFS 700, pop 7,378) included in Bern French side to match 2021 geometries.",
        },
        "by_lang": by_lang,
        "by_urban_lang": by_urban_lang,
        "by_mont_lang": by_mont_lang,
        "bilingual_cantons": bilingual_pairs,
        "cantons": canton_rows,
    }
    (PROCESSED_DIR / "summary.json").write_text(json.dumps(summary, indent=2))

    # Build clean projected SVG paths (normalized coordinate box 760 x 490 for both static SVG and HTML)
    all_lons = [p[0] for iso in canton_polys for poly in canton_polys[iso][0] for p in poly[0]]
    all_lats = [p[1] for iso in canton_polys for poly in canton_polys[iso][0] for p in poly[0]]
    lon_min, lon_max = min(all_lons), max(all_lons)
    lat_min, lat_max = min(all_lats), max(all_lats)

    map_w, map_h = 740.0, 470.0
    proj = make_projector(lon_min, lon_max, lat_min, lat_max, 10.0, 10.0, map_w - 20.0, map_h - 20.0)

    canton_paths = {}
    canton_label_xy = {}
    for iso, (polys, _) in canton_polys.items():
        canton_paths[iso] = polys_to_svg_path(polys, proj, dec=1)
        lx, ly = proj(*CANTON_LABEL_POS[iso])
        canton_label_xy[iso] = [round(lx, 1), round(ly, 1)]

    lake_path = polys_to_svg_path(lake_polys, proj, dec=1)
    rosti_path = arcs_to_svg_path(rosti_arc_ids, decoded_arcs, proj, dec=1)
    de_it_path = arcs_to_svg_path(de_it_arc_ids, decoded_arcs, proj, dec=1)

    compact_pts = []
    for pt in physical:
        px, py = proj(pt["lon"], pt["lat"])
        compact_pts.append([
            round(px, 1),
            round(py, 1),
            pt["lang"],
            1 if pt["kind"] == "mini" else 0,
            pt["canton"].split("-")[1] if pt["canton"] else "",
        ])

    dataset_js = {
        "mapBox": [map_w, map_h],
        "summary": summary,
        "cantonPaths": canton_paths,
        "cantonLabels": canton_label_xy,
        "lakePath": lake_path,
        "rostiPath": rosti_path,
        "deItPath": de_it_path,
        "points": compact_pts,
    }
    (PROCESSED_DIR / "dataset.js").write_text(
        "window.SWISS_ROUNDABOUTS = " + json.dumps(dataset_js, separators=(",", ":")) + ";\n"
    )

    # Render standalone Swiss-editorial vector figure.svg (and PNG if rsvg-convert is installed)
    svg = build_static_svg(dataset_js)
    svg_path = FIGURES_DIR / "figure.svg"
    png_path = FIGURES_DIR / "figure.png"
    svg_path.write_text(svg)
    rsvg = shutil.which("rsvg-convert")
    if rsvg:
        subprocess.run([rsvg, "-w", "2560", str(svg_path), "-o", str(png_path)], check=True)

    print(f"Done. Physical roundabouts: {len(physical)} ({n_std} std + {n_mini} mini)")
    print("Bilingual cantons (with Moutier pop=7,378 in BE FR):")
    for bp in bilingual_pairs:
        print(
            f"  {bp['canton']:10} DE={bp['DE']['per_100k']:5.1f} (std {bp['DE']['std_per_100k']:5.1f}) "
            f"| FR={bp['FR']['per_100k']:5.1f} (std {bp['FR']['std_per_100k']:5.1f})"
        )


def build_static_svg(ds):
    W, H = 1280, 830
    C = COLORS
    s = ds["summary"]
    by_lang = s["by_lang"]
    u_lang = s["by_urban_lang"]
    cantons = s["cantons"]
    bilingual = s["bilingual_cantons"]

    # Left column: x=44..784 (740px), Right column: x=824..1236 (412px)
    L_X = 44
    R_X = 824
    R_W = 412

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}">',
        "<style>",
        "  text { font-family: 'Helvetica Neue', Helvetica, Arial, sans-serif; fill: #161614; }",
        "  .num { font-variant-numeric: tabular-nums; }",
        "  .sec { font-size: 10px; font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase; fill: #161614; }",
        "  .sub { font-size: 11.5px; fill: #5e5c56; }",
        "  .lbl { font-size: 10px; fill: #5e5c56; }",
        "  .val { font-size: 10px; font-variant-numeric: tabular-nums; fill: #161614; }",
        "  .clbl { font-size: 8.5px; font-weight: 600; fill: #4a4842; letter-spacing: 0.03em; }",
        "  .ann { font-size: 9.5px; fill: #161614; }",
        "  .ann-sub { font-size: 9px; fill: #5e5c56; }",
        "</style>",
        f'<rect width="{W}" height="{H}" fill="{C["paper"]}"/>',
        # Top Swiss editorial rule + title
        f'<line x1="{L_X}" y1="30" x2="{W - L_X}" y2="30" stroke="{C["ink"]}" stroke-width="1.5"/>',
        f'<text x="{L_X}" y="58" font-size="22" font-weight="600" letter-spacing="-0.02em">Roundabouts in Switzerland: Cantonal Border vs Language Border</text>',
        f'<text x="{L_X}" y="77" font-size="12" fill="{C["muted"]}">3,686 physical roundabouts from OpenStreetMap (5,335 ways merged via shared nodes + 282 mini-roundabouts), joined to 2,172 BFS municipalities</text>',
    ]

    # Minimal legend top-right aligned with title baseline
    leg_y = 77
    leg_items = [
        ("French", C["FR"]),
        ("Italian", C["IT"]),
        ("German", C["DE"]),
        ("Romansh", C["RM"]),
    ]
    lx = 900
    for name, col in leg_items:
        lines.append(f'<circle cx="{lx}" cy="{leg_y - 3.5}" r="3.5" fill="{col}"/>')
        lines.append(f'<text x="{lx + 8}" y="{leg_y}" font-size="10.5" fill="{C["muted"]}">{name}</text>')
        lx += 62 if name != "Romansh" else 74
    lines.append(
        f'<line x1="{lx}" y1="{leg_y - 3.5}" x2="{lx + 18}" y2="{leg_y - 3.5}" stroke="{C["ink"]}" stroke-width="1.4" stroke-dasharray="3.5,2.5"/>'
    )
    lines.append(f'<text x="{lx + 24}" y="{leg_y}" font-size="10.5" fill="{C["muted"]}">Röstigraben</text>')

    lines.append(f'<line x1="{L_X}" y1="92" x2="{W - L_X}" y2="92" stroke="{C["rule"]}" stroke-width="0.75"/>')

    # ================= PANEL A: SWISS MAP (LEFT) =================
    map_top = 112
    lines.append(f'<text x="{L_X}" y="{map_top + 4}" class="sec">A. Physical Roundabouts by Municipal Language</text>')
    lines.append(
        f'<text x="{L_X}" y="{map_top + 20}" class="sub">Dashed line traces the exact BFS German-French language border (110 shared municipal arcs)</text>'
    )

    map_g_y = map_top + 30
    lines.append(f'<g transform="translate({L_X},{map_g_y})">')

    # Canton base fills (highlight bilingual cantons BE, FR, VS with slightly warmer stone)
    for iso, d in ds["cantonPaths"].items():
        fill = "#e8e4da" if iso in ("CH-FR", "CH-VS", "CH-BE") else C["surface"]
        stroke = "#b5b0a4" if iso in ("CH-FR", "CH-VS", "CH-BE") else C["canton_stroke"]
        sw = "0.95" if iso in ("CH-FR", "CH-VS", "CH-BE") else "0.65"
        lines.append(f'<path d="{d}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}" stroke-linejoin="round"/>')

    # Lakes cut out in paper color
    lines.append(f'<path d="{ds["lakePath"]}" fill="{C["paper"]}" stroke="{C["lake_stroke"]}" stroke-width="0.6"/>')

    # All 3,686 physical roundabouts
    for px, py, lang, is_mini, _ in ds["points"]:
        col = C.get(lang, C["RM"])
        r = "1.2" if is_mini else "1.5"
        op = "0.65" if is_mini else "0.80"
        lines.append(f'<circle cx="{px}" cy="{py}" r="{r}" fill="{col}" fill-opacity="{op}"/>')

    # Exact Röstigraben dashed line
    lines.append(
        f'<path d="{ds["rostiPath"]}" fill="none" stroke="{C["ink"]}" stroke-width="1.5" stroke-dasharray="4,2.8" stroke-linecap="round"/>'
    )

    # Selective non-cluttered canton labels (major / referenced cantons)
    show_labels = [
        "CH-JU", "CH-NE", "CH-VD", "CH-GE", "CH-FR", "CH-VS",
        "CH-BE", "CH-ZH", "CH-AG", "CH-TG", "CH-SG", "CH-GR", "CH-TI", "CH-LU", "CH-BS",
    ]
    for iso in show_labels:
        cx, cy = ds["cantonLabels"][iso]
        code = iso.split("-")[1]
        lines.append(
            f'<text x="{cx}" y="{cy}" text-anchor="middle" class="clbl" '
            f'paint-order="stroke" stroke="{C["paper"]}" stroke-width="2.6" stroke-linejoin="round">{code}</text>'
        )

    # Three clean direct cartographic annotations in open map margin areas
    # 1. Top-left margin: JU vs Jura bernois (BE)
    lines.append(f'<line x1="210" y1="126" x2="156" y2="56" stroke="{C["ink"]}" stroke-width="0.7"/>')
    lines.append(f'<text x="12" y="42" class="ann" font-weight="600">Canton border drop</text>')
    lines.append(f'<text x="12" y="55" class="ann-sub">JU 132.8 vs French BE 37.4 /100k</text>')

    # 2. Bottom-left margin: Valais crosses Röstigraben cleanly into Oberwallis
    lines.append(f'<line x1="274" y1="358" x2="196" y2="418" stroke="{C["ink"]}" stroke-width="0.7"/>')
    lines.append(f'<text x="12" y="416" class="ann" font-weight="600">Crosses language border</text>')
    lines.append(f'<text x="12" y="429" class="ann-sub">German VS 74.4 vs French VS 81.0 /100k</text>')

    # 3. Bottom-right margin: Ticino
    lines.append(f'<line x1="484" y1="358" x2="554" y2="394" stroke="{C["ink"]}" stroke-width="0.7"/>')
    lines.append(f'<text x="558" y="394" class="ann" font-weight="600">Ticino (Italian): 55.7 /100k</text>')
    lines.append(f'<text x="558" y="407" class="ann-sub">Ranks #6, above all German cantons</text>')

    lines.append("</g>")

    # ================= PANEL C: COMPACT SUMMARY TABLE (BOTTOM-LEFT) =================
    tbl_y = 638
    lines.append(f'<line x1="{L_X}" y1="{tbl_y - 12}" x2="{L_X + 740}" y2="{tbl_y - 12}" stroke="{C["rule"]}" stroke-width="0.75"/>')
    lines.append(f'<text x="{L_X}" y="{tbl_y + 4}" class="sec">C. Aggregate Rates by Official BFS Language Region &amp; Urbanization</text>')

    cols = [
        ("Language region", 0, "start"),
        ("Munis", 190, "end"),
        ("Total", 252, "end"),
        ("Per 100k", 328, "end"),
        ("Std /100k", 408, "end"),
        ("Urban /100k", 498, "end"),
        ("Interm. /100k", 588, "end"),
        ("Rural /100k", 668, "end"),
        ("/100 km²", 740, "end"),
    ]
    hy = tbl_y + 26
    for label, dx, anchor in cols:
        lines.append(f'<text x="{L_X + dx}" y="{hy}" text-anchor="{anchor}" font-size="9.5" font-weight="600" fill="{C["muted"]}">{label}</text>')
    lines.append(f'<line x1="{L_X}" y1="{hy + 6}" x2="{L_X + 740}" y2="{hy + 6}" stroke="{C["ink"]}" stroke-width="0.9"/>')

    lang_order = ["FR", "IT", "DE", "RM"]
    for i, code in enumerate(lang_order):
        ry = hy + 24 + i * 24
        row = by_lang[code]
        u_v = u_lang.get(f"Urban|{code}", {}).get("per_100k", 0.0)
        m_v = u_lang.get(f"Intermediate|{code}", {}).get("per_100k", 0.0)
        r_v = u_lang.get(f"Rural|{code}", {}).get("per_100k", 0.0)
        lines.append(f'<circle cx="{L_X + 4}" cy="{ry - 3.5}" r="3.2" fill="{C[code]}"/>')
        lines.append(f'<text x="{L_X + 14}" y="{ry}" font-size="10.5" font-weight="500">{LANG_NAME[code]}</text>')
        vals = [
            (f"{row['munis']:,}", 190),
            (f"{row['total']:,}", 252),
            (f"{row['per_100k']:.1f}", 328),
            (f"{row['std_per_100k']:.1f}", 408),
            (f"{u_v:.1f}" if code != "RM" else "n/a", 498),
            (f"{m_v:.1f}", 588),
            (f"{r_v:.1f}", 668),
            (f"{row['per_100km2']:.1f}", 740),
        ]
        for txt, dx in vals:
            fw = "600" if dx == 328 else "400"
            lines.append(f'<text x="{L_X + dx}" y="{ry}" text-anchor="end" class="val" font-weight="{fw}">{txt}</text>')
        if i < len(lang_order) - 1:
            lines.append(f'<line x1="{L_X}" y1="{ry + 7}" x2="{L_X + 740}" y2="{ry + 7}" stroke="{C["rule"]}" stroke-width="0.5"/>')

    # Vertical hairline separating left and right columns
    lines.append(f'<line x1="{R_X - 20}" y1="106" x2="{R_X - 20}" y2="778" stroke="{C["rule"]}" stroke-width="0.75"/>')

    # ================= PANEL B: BILINGUAL CANTONS NATURAL EXPERIMENT (TOP-RIGHT) =================
    b_top = 112
    lines.append(f'<text x="{R_X}" y="{b_top + 4}" class="sec">B. Bilingual Cantons (Same Road Authority)</text>')
    lines.append(
        f'<text x="{R_X}" y="{b_top + 20}" class="sub">Roundabouts per 100k residents across internal language borders</text>'
    )

    bx0 = R_X + 68
    bw = R_W - 88  # 324px for 0..140 scale
    max_v = 140.0

    def bx(v):
        return bx0 + (v / max_v) * bw

    b_chart_top = b_top + 46
    b_chart_bot = b_chart_top + 124

    # Vertical reference grid + national DE/FR averages
    for tick in [0, 40, 80, 120]:
        tx = bx(tick)
        lines.append(f'<line x1="{tx:.1f}" y1="{b_chart_top - 6}" x2="{tx:.1f}" y2="{b_chart_bot}" stroke="{C["rule"]}" stroke-width="0.6"/>')
        lines.append(f'<text x="{tx:.1f}" y="{b_chart_bot + 13}" text-anchor="middle" font-size="9" fill="{C["subtle"]}" class="num">{tick}</text>')

    # National DE and FR averages
    de_avg = by_lang["DE"]["per_100k"]
    fr_avg = by_lang["FR"]["per_100k"]
    for val, col, lbl in [(de_avg, C["DE"], f"DE avg {de_avg:.1f}"), (fr_avg, C["FR"], f"FR avg {fr_avg:.1f}")]:
        rx = bx(val)
        lines.append(
            f'<line x1="{rx:.1f}" y1="{b_chart_top - 8}" x2="{rx:.1f}" y2="{b_chart_bot}" stroke="{col}" stroke-width="0.9" stroke-dasharray="2,2" stroke-opacity="0.7"/>'
        )
        lines.append(f'<text x="{rx:.1f}" y="{b_chart_top - 12}" text-anchor="middle" font-size="8.5" fill="{col}" font-weight="600">{lbl}</text>')

    # Bilingual canton dumbbell rows
    for i, bp in enumerate(bilingual):
        ry = b_chart_top + 14 + i * 28
        v_de = bp["DE"]["per_100k"]
        v_fr = bp["FR"]["per_100k"]
        x_de = bx(v_de)
        x_fr = bx(v_fr)
        lines.append(f'<text x="{bx0 - 10}" y="{ry + 3.5}" text-anchor="end" font-size="10.5" font-weight="500">{bp["canton"]}</text>')
        lines.append(f'<line x1="{min(x_de, x_fr):.1f}" y1="{ry}" x2="{max(x_de, x_fr):.1f}" y2="{ry}" stroke="{C["ink"]}" stroke-width="1.5"/>')
        lines.append(f'<circle cx="{x_de:.1f}" cy="{ry}" r="4.2" fill="{C["DE"]}"/>')
        lines.append(f'<circle cx="{x_fr:.1f}" cy="{ry}" r="4.2" fill="{C["FR"]}"/>')
        # Place labels strictly outside left/right of the pair with paper halo over vertical gridlines
        halo = f'paint-order="stroke" stroke="{C["paper"]}" stroke-width="3.2" stroke-linejoin="round"'
        if x_de <= x_fr:
            lines.append(f'<text x="{x_de - 8:.1f}" y="{ry + 3.5}" text-anchor="end" class="val" fill="{C["DE"]}" {halo}>{v_de:.1f}</text>')
            lines.append(f'<text x="{x_fr + 8:.1f}" y="{ry + 3.5}" text-anchor="start" class="val" fill="{C["FR"]}" {halo}>{v_fr:.1f}</text>')
        else:
            lines.append(f'<text x="{x_fr - 8:.1f}" y="{ry + 3.5}" text-anchor="end" class="val" fill="{C["FR"]}" {halo}>{v_fr:.1f}</text>')
            lines.append(f'<text x="{x_de + 8:.1f}" y="{ry + 3.5}" text-anchor="start" class="val" fill="{C["DE"]}" {halo}>{v_de:.1f}</text>')

    # Reference row: Canton of Jura right below Bern
    jura_row = next(r for r in cantons if r["code"] == "JU")
    jy = b_chart_top + 14 + 3 * 28 + 8
    lines.append(f'<line x1="{R_X}" y1="{jy - 15}" x2="{R_X + R_W}" y2="{jy - 15}" stroke="{C["rule"]}" stroke-width="0.6" stroke-dasharray="2,2"/>')
    lines.append(f'<text x="{bx0 - 10}" y="{jy + 3.5}" text-anchor="end" font-size="10.5" font-weight="500">Jura (ref.)</text>')
    jx = bx(jura_row["per_100k"])
    lines.append(f'<line x1="{bx(0):.1f}" y1="{jy}" x2="{jx:.1f}" y2="{jy}" stroke="{C["rule"]}" stroke-width="1"/>')
    lines.append(f'<circle cx="{jx:.1f}" cy="{jy}" r="4.2" fill="{C["FR"]}"/>')
    lines.append(f'<text x="{jx + 7:.1f}" y="{jy + 3.5}" text-anchor="start" class="val" font-weight="600">{jura_row["per_100k"]:.1f}</text>')

    # ================= PANEL D: ALL 26 CANTONS RANKED (BOTTOM-RIGHT) =================
    d_top = 318
    lines.append(f'<line x1="{R_X}" y1="{d_top - 12}" x2="{R_X + R_W}" y2="{d_top - 12}" stroke="{C["rule"]}" stroke-width="0.75"/>')
    lines.append(f'<text x="{R_X}" y="{d_top + 4}" class="sec">D. All 26 Cantons Ranked (Per 100k Residents)</text>')

    dx0 = R_X + 94
    dw = R_W - 134  # 278px for 0..140
    row_h = 16.0
    d_start_y = d_top + 26

    def dx_pos(v):
        return dx0 + (v / max_v) * dw

    # Subtle vertical grid
    for tick in [0, 40, 80, 120]:
        tx = dx_pos(tick)
        lines.append(f'<line x1="{tx:.1f}" y1="{d_start_y - 8}" x2="{tx:.1f}" y2="{d_start_y + 25 * row_h + 6}" stroke="{C["rule"]}" stroke-width="0.5"/>')
        lines.append(f'<text x="{tx:.1f}" y="{d_start_y + 25 * row_h + 18}" text-anchor="middle" font-size="8.5" fill="{C["subtle"]}" class="num">{tick}</text>')

    for i, c in enumerate(cantons):
        ry = d_start_y + i * row_h
        xv = dx_pos(c["per_100k"])
        col = C.get(c["primary_lang"], C["DE"])
        # Name + code
        lines.append(
            f'<text x="{dx0 - 10}" y="{ry + 3.2}" text-anchor="end" font-size="9.5" fill="{C["ink"] if c["bilingual"] or i < 6 or c["code"] in ("GE","ZH","BS") else C["muted"]}">'
            f'{c["name"]} <tspan fill="{C["subtle"]}" font-size="8.5">{c["code"]}</tspan></text>'
        )
        # Hairline lollipop stem
        lines.append(f'<line x1="{dx0:.1f}" y1="{ry}" x2="{xv:.1f}" y2="{ry}" stroke="{C["rule"]}" stroke-width="0.9"/>')
        # Bilingual cantons get clean double-ring marker
        if c["bilingual"]:
            lines.append(f'<circle cx="{xv:.1f}" cy="{ry}" r="3.4" fill="{C["paper"]}" stroke="{col}" stroke-width="1.6"/>')
        else:
            lines.append(f'<circle cx="{xv:.1f}" cy="{ry}" r="3.1" fill="{col}"/>')
        lines.append(f'<text x="{xv + 7:.1f}" y="{ry + 3.2}" class="val" font-size="9.2">{c["per_100k"]:.1f}</text>')

    # Quiet footnote under ranked chart explaining ringed dots
    lines.append(
        f'<circle cx="{R_X + 4}" cy="{d_start_y + 26 * row_h + 17}" r="3.0" fill="{C["paper"]}" stroke="{C["ink"]}" stroke-width="1.4"/>'
    )
    lines.append(
        f'<text x="{R_X + 12}" y="{d_start_y + 26 * row_h + 20}" font-size="9" fill="{C["muted"]}">Ringed dot = multilingual canton (FR, VS, BE, GR)</text>'
    )

    # ================= FOOTER =================
    lines.append(f'<line x1="{L_X}" y1="{H - 42}" x2="{W - L_X}" y2="{H - 42}" stroke="{C["rule"]}" stroke-width="0.75"/>')
    lines.append(
        f'<text x="{L_X}" y="{H - 22}" font-size="9.5" fill="{C["muted"]}">'
        'Sources: OpenStreetMap via Overpass API (2026-12-11), Swiss Federal Statistical Office BFS (2021 commune boundaries, SPRGEB2016, STALAN2012), Wikidata populations.'
        "</text>"
    )
    lines.append(
        f'<text x="{W - L_X}" y="{H - 22}" text-anchor="end" font-size="9.5" fill="{C["subtle"]}">'
        'ETH Fall 2026 · Mini Project'
        "</text>"
    )
    lines.append("</svg>\n")
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fetch", action="store_true", help="Refresh raw caches from live APIs")
    args = parser.parse_args()
    if args.fetch:
        fetch_raw()
    run()
