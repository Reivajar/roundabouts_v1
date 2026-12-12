#!/usr/bin/env python3
"""
Swiss Roundabouts & Cantonal Borders (OSM + BFS)
Deduplicates OSM roundabout ways via exact shared-node graph components,
matches each physical roundabout to 26 Swiss cantons, 143 BFS districts,
and 2,172 BFS municipalities, extracts the exact BFS Röstigraben (110 shared
German-French municipal arcs), and builds processed datasets plus a minimal,
divider-free Swiss editorial figure (figures/figure.svg + figure.png).

Standard library only. Run with --fetch to refresh raw caches from APIs.
"""

import argparse
import csv
import json
import math
import shutil
import subprocess
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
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

CANTON_LABEL_POS = {
    "CH-JU": (7.16, 47.37), "CH-NE": (6.79, 47.00), "CH-VD": (6.60, 46.60),
    "CH-GE": (6.00, 46.14), "CH-FR": (7.06, 46.67), "CH-VS": (7.86, 46.23),
    "CH-BE": (7.64, 46.94), "CH-SO": (7.54, 47.27), "CH-BL": (7.72, 47.46),
    "CH-BS": (7.54, 47.61), "CH-AG": (8.16, 47.41), "CH-ZH": (8.66, 47.42),
    "CH-SH": (8.64, 47.72), "CH-TG": (9.08, 47.57), "CH-SG": (9.32, 47.24),
    "CH-AR": (9.38, 47.37), "CH-AI": (9.41, 47.31), "CH-LU": (8.12, 47.08),
    "CH-ZG": (8.54, 47.16), "CH-SZ": (8.76, 47.06), "CH-GL": (9.07, 46.98),
    "CH-NW": (8.39, 46.93), "CH-OW": (8.21, 46.85), "CH-UR": (8.64, 46.78),
    "CH-GR": (9.65, 46.66), "CH-TI": (8.82, 46.27),
}

# Warm mineral sequential choropleth ramp (perceptually ordered luminance)
CHORO_RAMP = ["#edeae2", "#e2cfba", "#d5a382", "#bf6e4f", "#963928", "#571b13"]
CHORO_BREAKS_100K = [20, 40, 60, 85, 115]
CHORO_BREAKS_ROAD = [1.5, 3.0, 5.0, 7.5, 11.0]

# Tonal block & pigment palette (zero line dividers)
PALETTE = {
    "canvas": "#ffffff",
    "slab": "#f4f2ec",
    "slab_alt": "#eae6dc",
    "dark": "#191917",
    "dark_muted": "#a3a097",
    "ink": "#161614",
    "muted": "#5d5a53",
    "subtle": "#949087",
    "FR": "#b54534",
    "IT": "#b6842c",
    "DE": "#35536b",
    "DE_light": "#7da1be",
    "RM": "#8f8b82",
}


def choro_color(val, breaks=CHORO_BREAKS_100K, ramp=CHORO_RAMP):
    for i, b in enumerate(breaks):
        if val < b:
            return ramp[i]
    return ramp[-1]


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

    # 6. Official BFS 2021 municipal road lengths (excluding motorways/Nationalstrassen, km)
    req = urllib.request.Request(
        "https://dam-api.bfs.admin.ch/hub/api/dam/assets/18864148/master", headers=headers
    )
    with urllib.request.urlopen(req, timeout=25) as r:
        (RAW_DIR / "bfs_road_length_2021.csv").write_bytes(r.read())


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


def clean_district_name(raw_name):
    prefixes = [
        "Verwaltungskreis ",
        "Arrondissement administratif ",
        "District de la ",
        "District de l'",
        "District des ",
        "District du ",
        "District de ",
        "District d'",
        "Distretto di ",
        "Distretto della ",
        "Bezirk ",
        "Wahlkreis ",
        "Region ",
        "Amt ",
        "Kanton ",
        "Canton de ",
        "Canton du ",
    ]
    out = raw_name
    for p in prefixes:
        if out.startswith(p):
            out = out[len(p):]
            break
    return out


def run():
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    FIGURES_DIR.mkdir(parents=True, exist_ok=True)

    osm = json.loads((RAW_DIR / "osm_roundabouts_ch.json").read_text())
    topo = json.loads((RAW_DIR / "swiss_maps_2021_topo.json").read_text())
    bfs_rows = json.loads((RAW_DIR / "bfs_communes_2021.json").read_text())
    canton_meta = json.loads((RAW_DIR / "wikidata_cantons.json").read_text())
    wd_muni_raw = json.loads((RAW_DIR / "wikidata_municipalities.json").read_text())

    # Official BFS 2021 non-motorway road lengths per municipality (km)
    muni_road_km = {}
    with (RAW_DIR / "bfs_road_length_2021.csv").open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f, delimiter=";"):
            if r["GEO_COMM"].isdigit():
                muni_road_km[int(r["GEO_COMM"])] = float(r["VALUE"])

    # Remap Moutier (BFS 700 in 2021 polygons -> BFS 6831 after 2026 transfer to Jura)
    wd_muni = {int(k): v for k, v in wd_muni_raw.items()}
    if 700 not in wd_muni and 6831 in wd_muni:
        wd_muni[700] = wd_muni[6831]

    bfs_by_id = {int(r["BfsCode"]): r for r in bfs_rows}
    decoded_arcs = decode_topo(topo)

    # 1. Canton polygons
    canton_polys = {}
    for g in topo["objects"]["cantons"]["geometries"]:
        iso = BFS_CANTONS[int(g["id"])]
        polys = extract_polys(g, decoded_arcs)
        canton_polys[iso] = (polys, bbox_of_polys(polys))

    # 2. District polygons (143 Swiss districts)
    dist_polys = {}
    for g in topo["objects"]["districts"]["geometries"]:
        tdid = int(g["id"])
        polys = extract_polys(g, decoded_arcs)
        dist_polys[tdid] = (polys, bbox_of_polys(polys))

    # 3. Lakes
    lake_polys = []
    for g in topo["objects"]["lakes"]["geometries"]:
        lake_polys.extend(extract_polys(g, decoded_arcs))

    # 4. Municipalities, exact Röstigraben arcs, and exact 1-to-1 district bijection
    muni_polys = []
    grid = defaultdict(list)
    arc_langs = defaultdict(set)
    dist_votes = defaultdict(Counter)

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

        # Match municipality to its containing TopoJSON district polygon
        outer = max((p[0] for p in polys), key=len)
        cx = sum(p[0] for p in outer) / len(outer)
        cy = sum(p[1] for p in outer) / len(outer)
        for tx, ty in [(cx, cy)] + outer[:5]:
            matched_tdid = None
            for tdid, (dpolys, dbb) in dist_polys.items():
                if dbb[0] <= tx <= dbb[2] and dbb[1] <= ty <= dbb[3]:
                    if any(pt_in_poly(tx, ty, p) for p in dpolys):
                        matched_tdid = tdid
                        break
            if matched_tdid is not None:
                dist_votes[matched_tdid][int(bfs_by_id[mid]["DistrictId"])] += 1
                break

    topo_to_bfs_dist = {tdid: cnt.most_common(1)[0][0] for tdid, cnt in dist_votes.items()}
    bfs_to_topo_dist = {bdid: tdid for tdid, bdid in topo_to_bfs_dist.items()}

    rosti_arc_ids = sorted(aid for aid, langs in arc_langs.items() if "1" in langs and "2" in langs)
    de_it_arc_ids = sorted(aid for aid, langs in arc_langs.items() if "1" in langs and "3" in langs)

    # 5. Deduplicate OSM roundabouts
    physical, raw_ways, n_std, n_mini = deduplicate_osm(osm)

    # 6. Spatial join to canton and BFS municipality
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
            pt["district_id"] = bfs_to_topo_dist.get(int(r["DistrictId"]))
            pt["lang"] = LANG_CODE[r["SPRGEB2016"]]
            pt["urban"] = STALAN_NAME[r["STALAN2012"]]
            pt["mountain"] = MONT_NAME[r["MONT2019"]]
            muni_counts[m_id]["std" if pt["kind"] == "standard" else "mini"] += 1
        else:
            pt["muni_name"] = ""
            pt["district_id"] = None
            pt["lang"] = CANTON_LANG.get(c_iso, "DE").split("/")[0] if c_iso else "DE"
            pt["urban"] = ""
            pt["mountain"] = ""

    # Write clean CSV
    with (PROCESSED_DIR / "roundabouts_ch.csv").open("w", newline="") as f:
        w = csv.DictWriter(
            f,
            fieldnames=[
                "id", "lon", "lat", "kind", "ways", "canton",
                "district_id", "bfs_muni", "muni_name", "lang", "urban", "mountain",
            ],
        )
        w.writeheader()
        for pt in physical:
            w.writerow({**pt, "lon": f"{pt['lon']:.6f}", "lat": f"{pt['lat']:.6f}"})

    # 7. District-level summaries (all 143 Swiss districts)
    dist_agg = defaultdict(
        lambda: {
            "name": "", "canton_code": "", "pop": 0, "area": 0.0, "road_km": 0.0,
            "std": 0, "mini": 0, "lang_pop": defaultdict(int),
        }
    )
    canton_road_km = defaultdict(float)
    for mid, r in bfs_by_id.items():
        bdid = int(r["DistrictId"])
        tdid = bfs_to_topo_dist[bdid]
        w = wd_muni.get(mid, {"pop": 0, "area": 0.0})
        rkm = muni_road_km.get(mid, 0.0)
        c = muni_counts[mid]
        c_iso = BFS_CANTONS[int(r["CantonId"])]
        canton_road_km[c_iso] += rkm
        d = dist_agg[tdid]
        d["name"] = clean_district_name(r["District"])
        d["canton_code"] = c_iso.split("-")[1]
        d["pop"] += w["pop"]
        d["area"] += w["area"]
        d["road_km"] += rkm
        d["std"] += c["std"]
        d["mini"] += c["mini"]
        d["lang_pop"][LANG_CODE[r["SPRGEB2016"]]] += max(w["pop"], 1)

    district_rows = []
    for tdid, d in sorted(dist_agg.items()):
        tot = d["std"] + d["mini"]
        pop = d["pop"]
        area = d["area"]
        rkm = d["road_km"]
        maj_lang = max(d["lang_pop"].items(), key=lambda kv: kv[1])[0]
        district_rows.append({
            "id": str(tdid),
            "name": d["name"],
            "canton": d["canton_code"],
            "lang": maj_lang,
            "std": d["std"],
            "mini": d["mini"],
            "total": tot,
            "pop": pop,
            "area_km2": round(area, 1),
            "road_km": round(rkm, 1),
            "per_100k": round(tot / pop * 100000, 1) if pop else 0.0,
            "std_per_100k": round(d["std"] / pop * 100000, 1) if pop else 0.0,
            "per_100km2": round(tot / area * 100, 1) if area else 0.0,
            "std_per_100km2": round(d["std"] / area * 100, 1) if area else 0.0,
            "per_100km_road": round(tot / rkm * 100, 2) if rkm else 0.0,
            "std_per_100km_road": round(d["std"] / rkm * 100, 2) if rkm else 0.0,
        })

    # 8. Canton summaries
    canton_rows = []
    for iso, meta in canton_meta.items():
        c = canton_counts[iso]
        tot = c["std"] + c["mini"]
        pop = meta["pop"]
        area = meta["area_km2"]
        rkm = canton_road_km[iso]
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
            "road_km": round(rkm, 1),
            "per_100k": round(tot / pop * 100000, 1),
            "std_per_100k": round(c["std"] / pop * 100000, 1),
            "per_100km2": round(tot / area * 100, 1),
            "std_per_100km2": round(c["std"] / area * 100, 1),
            "per_100km_road": round(tot / rkm * 100, 2) if rkm else 0.0,
            "std_per_100km_road": round(c["std"] / rkm * 100, 2) if rkm else 0.0,
        })
    canton_rows.sort(key=lambda r: r["per_100k"], reverse=True)

    # 9. Language, urbanization, mountain, and bilingual canton aggregates
    def aggregate_munis(key_fn):
        agg = defaultdict(lambda: {"munis": 0, "std": 0, "mini": 0, "pop": 0, "area": 0.0, "road_km": 0.0})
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
            agg[k]["road_km"] += muni_road_km.get(mid, 0.0)
        out = {}
        for k, v in agg.items():
            tot = v["std"] + v["mini"]
            pop = v["pop"]
            area = v["area"]
            rkm = v["road_km"]
            out[k] = {
                "munis": v["munis"],
                "std": v["std"],
                "mini": v["mini"],
                "total": tot,
                "pop": pop,
                "area_km2": round(area, 1),
                "road_km": round(rkm, 1),
                "per_100k": round(tot / pop * 100000, 1) if pop else 0.0,
                "std_per_100k": round(v["std"] / pop * 100000, 1) if pop else 0.0,
                "per_100km2": round(tot / area * 100, 1) if area else 0.0,
                "per_100km_road": round(tot / rkm * 100, 2) if rkm else 0.0,
                "std_per_100km_road": round(v["std"] / rkm * 100, 2) if rkm else 0.0,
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
            "total_road_km": round(sum(muni_road_km.get(mid, 0.0) for mid in bfs_by_id), 1),
            "districts": len(district_rows),
            "rostigraben_arcs": len(rosti_arc_ids),
            "note": "Road lengths from BFS STL 2021 (cantonal + municipal/other roads >=2.8m, excluding motorways; 2,172/2,172 municipalities).",
        },
        "by_lang": by_lang,
        "by_urban_lang": by_urban_lang,
        "by_mont_lang": by_mont_lang,
        "bilingual_cantons": bilingual_pairs,
        "cantons": canton_rows,
        "districts": district_rows,
    }
    (PROCESSED_DIR / "summary.json").write_text(json.dumps(summary, indent=2))

    # 10. Projected SVG geometry (860 x 540 map coordinate box for razor-sharp rendering)
    all_lons = [p[0] for iso in canton_polys for poly in canton_polys[iso][0] for p in poly[0]]
    all_lats = [p[1] for iso in canton_polys for poly in canton_polys[iso][0] for p in poly[0]]
    lon_min, lon_max = min(all_lons), max(all_lons)
    lat_min, lat_max = min(all_lats), max(all_lats)

    map_w, map_h = 860.0, 540.0
    proj = make_projector(lon_min, lon_max, lat_min, lat_max, 12.0, 12.0, map_w - 24.0, map_h - 24.0)

    canton_paths = {}
    canton_label_xy = {}
    for iso, (polys, _) in canton_polys.items():
        canton_paths[iso] = polys_to_svg_path(polys, proj, dec=1)
        lx, ly = proj(*CANTON_LABEL_POS[iso])
        canton_label_xy[iso] = [round(lx, 1), round(ly, 1)]

    district_paths = {
        str(tdid): polys_to_svg_path(polys, proj, dec=1)
        for tdid, (polys, _) in dist_polys.items()
    }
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
        "districtPaths": district_paths,
        "cantonLabels": canton_label_xy,
        "lakePath": lake_path,
        "rostiPath": rosti_path,
        "deItPath": de_it_path,
        "points": compact_pts,
    }
    (PROCESSED_DIR / "dataset.js").write_text(
        "window.SWISS_ROUNDABOUTS = " + json.dumps(dataset_js, separators=(",", ":")) + ";\n"
    )

    rsvg = shutil.which("rsvg-convert")
    for metric_mode, fname in [("per_100k", "figure"), ("per_100km_road", "figure_road_network")]:
        svg = build_static_svg(dataset_js, metric=metric_mode)
        svg_path = FIGURES_DIR / f"{fname}.svg"
        png_path = FIGURES_DIR / f"{fname}.png"
        svg_path.write_text(svg)
        if rsvg:
            subprocess.run([rsvg, "-w", "2880", str(svg_path), "-o", str(png_path)], check=True)

    print(f"Done. {len(physical)} roundabouts across {len(district_rows)} districts, 26 cantons, {summary['meta']['total_road_km']:,.1f} km road.")


def build_static_svg(ds, metric="per_100k"):
    """Build a minimal, zero-line-divider Swiss editorial poster using tonal blocks and typography."""
    W, H = 1440, 1020
    P = PALETTE
    s = ds["summary"]
    by_lang = s["by_lang"]
    u_lang = s["by_urban_lang"]
    is_road = metric == "per_100km_road"
    cantons = sorted(s["cantons"], key=lambda r: r[metric], reverse=True)
    bilingual = s["bilingual_cantons"]
    dist_by_id = {d["id"]: d for d in s["districts"]}
    breaks = CHORO_BREAKS_ROAD if is_road else CHORO_BREAKS_100K

    M = 48  # outer margin
    G = 22  # clean white gutter between tonal blocks

    if is_road:
        title = "Swiss roundabouts per 100 km of road network"
        deck1 = "Roundabouts per 100 km of non-motorway road across 143 Swiss districts (3,686 OSM junctions / 81,857 km official BFS STL roads)."
        deck2 = "Normalizing by road length moves Geneva (#1, 12.3) and Ouest lausannois (20.6) to the top while preserving a 1.91× French-over-German gap."
        map_sub = "143 BFS districts shaded by roundabouts per 100 km road · white strokes show cantons"
        leg_unit = "Per 100 km road"
        leg_labels = ["&lt; 1.5", "1.5–3", "3–5", "5–7.5", "7.5–11", "11+"]
        dark_kicker = "NATIONAL AGGREGATE · PER 100 KM ROAD"
        bi_max = 10.5
        bar_max = 13.0
        canton_kicker = "ALL 26 CANTONS · PER 100 KM ROAD NETWORK"
        canton_sub = "Geneva (12.3) leads Switzerland at 3.1× Zurich (3.9) and 2.2× Basel-Stadt (5.7); rural Jura drops from #1 per capita to #8"
        fmt = lambda v: f"{v:.1f}"
    else:
        title = "Cantonal borders govern Swiss roundabouts"
        deck1 = "Roundabouts per 100,000 residents across 143 Swiss districts (3,686 physical junctions from OpenStreetMap). Density stays high across both"
        deck2 = "sides of the language border inside Fribourg and Valais, while dropping sharply at the cantonal boundary of Bern."
        map_sub = "143 BFS districts shaded by roundabouts per 100k residents · white strokes show cantons"
        leg_unit = "Per 100k residents"
        leg_labels = ["&lt; 20", "20–40", "40–60", "60–85", "85–115", "115+"]
        dark_kicker = "NATIONAL AGGREGATE · PER 100K"
        bi_max = 142.0
        bar_max = 140.0
        canton_kicker = "ALL 26 CANTONS · PER 100K RESIDENTS"
        canton_sub = "Top 6 are majority French or Italian; dense tram cities (ZH 19.8, BS 12.0, GE 41.6) rank lower per capita"
        fmt = lambda v: f"{v:.1f}"

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" fill="{P["ink"]}">',
        "<style>",
        "  text { font-family: 'Helvetica Neue', Helvetica, Arial, sans-serif; }",
        "  .num { font-variant-numeric: tabular-nums; }",
        "</style>",
        # Pure crisp white canvas
        f'<rect width="{W}" height="{H}" fill="{P["canvas"]}"/>',
        # ================= HEADER (Floating cleanly in open white space, ZERO rules) =================
        f'<text x="{M}" y="68" font-size="34" font-weight="600" letter-spacing="-0.03em">{title}</text>',
        f'<text x="{M}" y="94" font-size="13.5" fill="{P["muted"]}">{deck1}</text>',
        f'<text x="{M}" y="112" font-size="13.5" fill="{P["muted"]}">{deck2}</text>',
    ]

    # ================= TOP ROW: MAP SLAB (LEFT, 908px) + DARK ANCHOR & BILINGUAL BLOCKS (RIGHT, 414px) =================
    row1_y = 138
    row1_h = 588
    map_slab_x = M
    map_slab_w = 908

    lines.append(f'<rect x="{map_slab_x}" y="{row1_y}" width="{map_slab_w}" height="{row1_h}" fill="{P["slab"]}"/>')
    lines.append(
        f'<text x="{map_slab_x + 28}" y="{row1_y + 34}" font-size="11" font-weight="700" letter-spacing="0.08em" fill="{P["ink"]}">DISTRICT DENSITY MAP</text>'
    )
    lines.append(
        f'<text x="{map_slab_x + 178}" y="{row1_y + 34}" font-size="11.5" fill="{P["muted"]}">{map_sub}</text>'
    )

    mx = map_slab_x + 28
    my = row1_y + 42
    mscale = 0.965
    lines.append(f'<g transform="translate({mx},{my}) scale({mscale:.4f})">')

    # 1. All 143 districts shaded by active metric
    for tdid, dpath in ds["districtPaths"].items():
        dobj = dist_by_id[tdid]
        fill = choro_color(dobj[metric], breaks=breaks)
        lines.append(f'<path d="{dpath}" fill="{fill}" stroke="{P["slab"]}" stroke-width="0.45" stroke-linejoin="round"/>')

    # 2. Canton boundaries in crisp white
    for iso, cpath in ds["cantonPaths"].items():
        lines.append(f'<path d="{cpath}" fill="none" stroke="{P["canvas"]}" stroke-width="1.45" stroke-linejoin="round"/>')

    # 3. Lakes cut cleanly in pure white
    lines.append(f'<path d="{ds["lakePath"]}" fill="{P["canvas"]}" stroke="{P["slab"]}" stroke-width="0.5"/>')

    # 4. Exact BFS Röstigraben
    lines.append(
        f'<path d="{ds["rostiPath"]}" fill="none" stroke="{P["ink"]}" stroke-width="2.1" stroke-dasharray="5.5,3.5" stroke-linecap="round"/>'
    )

    # 5. Clean minimal canton codes (contrast-aware based on actual fill)
    show_codes = [
        "CH-JU", "CH-NE", "CH-VD", "CH-GE", "CH-FR", "CH-VS",
        "CH-BE", "CH-ZH", "CH-AG", "CH-TG", "CH-SG", "CH-GR", "CH-TI", "CH-LU", "CH-BS",
    ]
    canton_by_iso = {c["iso"]: c for c in cantons}
    for iso in show_codes:
        cx, cy = ds["cantonLabels"][iso]
        code = iso.split("-")[1]
        cfill = choro_color(canton_by_iso[iso][metric], breaks=breaks)
        is_dark = cfill in CHORO_RAMP[3:]
        txt_fill = "#ffffff" if is_dark else "#2b2a27"
        halo = "rgba(22,22,20,0.45)" if is_dark else P["slab"]
        lines.append(
            f'<text x="{cx}" y="{cy}" text-anchor="middle" font-size="9.5" font-weight="700" '
            f'letter-spacing="0.04em" fill="{txt_fill}" paint-order="stroke" stroke="{halo}" stroke-width="2.2" stroke-linejoin="round">{code}</text>'
        )

    # Three crisp unboxed typographic callouts in open map corners
    if is_road:
        lines.append(f'<text x="16" y="42" font-size="11" font-weight="700" fill="{P["ink"]}">Jura 5.6 vs Jura bernois 1.9</text>')
        lines.append(f'<text x="16" y="57" font-size="10.5" fill="{P["muted"]}">Canton border jump stays 2.9× per 100 km</text>')
        lines.append(f'<text x="16" y="484" font-size="11" font-weight="700" fill="{P["ink"]}">Arc lémanique leads Switzerland</text>')
        lines.append(f'<text x="16" y="499" font-size="10.5" fill="{P["muted"]}">Ouest lausannois 20.6 · Geneva 12.3 / 100 km</text>')
        lines.append(f'<text x="610" y="484" font-size="11" font-weight="700" fill="{P["ink"]}">Southern Ticino: Mendrisio 12.6</text>')
        lines.append(f'<text x="610" y="499" font-size="10.5" fill="{P["muted"]}">Canton Ticino 5.4 · Graubünden cools to 2.1</text>')
    else:
        lines.append(f'<text x="16" y="42" font-size="11" font-weight="700" fill="{P["ink"]}">Porrentruy (JU) 161</text>')
        lines.append(f'<text x="16" y="57" font-size="10.5" fill="{P["muted"]}">vs Jura bernois (BE) 39 / 100k</text>')
        lines.append(f'<text x="16" y="484" font-size="11" font-weight="700" fill="{P["ink"]}">German districts inside FR &amp; VS</text>')
        lines.append(f'<text x="16" y="499" font-size="10.5" fill="{P["muted"]}">Leuk 138 · See 115 · Visp 84 / 100k</text>')
        lines.append(f'<text x="610" y="484" font-size="11" font-weight="700" fill="{P["ink"]}">Ticino (Italian) 55.7 / 100k</text>')
        lines.append(f'<text x="610" y="499" font-size="10.5" fill="{P["muted"]}">Mendrisio 107 · ranks #6 of 26 cantons</text>')

    lines.append("</g>")

    # Compact density color ramp & Röstigraben key at bottom of Map Slab
    leg_y = row1_y + row1_h - 28
    leg_x = map_slab_x + 28
    lines.append(f'<text x="{leg_x}" y="{leg_y + 1}" font-size="10" font-weight="600" fill="{P["muted"]}">{leg_unit}</text>')
    sw_x = leg_x + 106
    for i, col in enumerate(CHORO_RAMP):
        lines.append(f'<rect x="{sw_x + i * 52}" y="{leg_y - 10}" width="50" height="8" fill="{col}"/>')
        lines.append(
            f'<text x="{sw_x + i * 52 + 25}" y="{leg_y + 11}" text-anchor="middle" font-size="9" fill="{P["muted"]}" class="num">{leg_labels[i]}</text>'
        )
    rx = sw_x + 6 * 52 + 26
    lines.append(
        f'<line x1="{rx}" y1="{leg_y - 6}" x2="{rx + 26}" y2="{leg_y - 6}" stroke="{P["ink"]}" stroke-width="2" stroke-dasharray="5,3"/>'
    )
    lines.append(f'<text x="{rx + 34}" y="{leg_y - 2}" font-size="10" fill="{P["ink"]}" font-weight="500">Exact BFS Röstigraben (DE–FR border)</text>')

    # ================= RIGHT COLUMN OF ROW 1: DARK ANCHOR BLOCK + BILINGUAL BLOCK =================
    r_x = map_slab_x + map_slab_w + G
    r_w = W - M - r_x

    dark_h = 266
    lines.append(f'<rect x="{r_x}" y="{row1_y}" width="{r_w}" height="{dark_h}" fill="{P["dark"]}"/>')
    lines.append(
        f'<text x="{r_x + 28}" y="{row1_y + 34}" font-size="10.5" font-weight="700" letter-spacing="0.08em" fill="{P["dark_muted"]}">{dark_kicker}</text>'
    )

    pulls = [
        (fmt(by_lang["FR"][metric]), "French", f"{by_lang['FR']['road_km']:,.0f} km · 1,451" if is_road else "626 munis · 1,451", P["FR"]),
        (fmt(by_lang["IT"][metric]), "Italian", f"{by_lang['IT']['road_km']:,.0f} km · 202" if is_road else "126 munis · 202", P["IT"]),
        (fmt(by_lang["DE"][metric]), "German", f"{by_lang['DE']['road_km']:,.0f} km · 2,014" if is_road else "1,403 munis · 2,014", P["DE_light"]),
    ]
    for i, (num, lname, sub, col) in enumerate(pulls):
        px = r_x + 28 + i * 124
        py = row1_y + 92
        lines.append(f'<rect x="{px}" y="{py - 38}" width="18" height="3" fill="{col}"/>')
        lines.append(f'<text x="{px}" y="{py}" font-size="36" font-weight="600" letter-spacing="-0.03em" fill="#f7f5f0" class="num">{num}</text>')
        lines.append(f'<text x="{px}" y="{py + 19}" font-size="11.5" font-weight="600" fill="#f7f5f0">{lname}</text>')
        lines.append(f'<text x="{px}" y="{py + 34}" font-size="9.5" fill="{P["dark_muted"]}">{sub}</text>')

    if is_road:
        lines.append(f'<text x="{r_x + 28}" y="{row1_y + 168}" font-size="12" fill="#e2dfd7">Controlling for road length keeps French roads at</text>')
        lines.append(f'<text x="{r_x + 28}" y="{row1_y + 186}" font-size="12" fill="#e2dfd7">1.91× the German rate (2.11× inside urban areas).</text>')
        lines.append(f'<text x="{r_x + 28}" y="{row1_y + 212}" font-size="11.5" fill="{P["dark_muted"]}">Urban Geneva jumps to #1 nationally, while rural alpine</text>')
        lines.append(f'<text x="{r_x + 28}" y="{row1_y + 229}" font-size="11.5" fill="{P["dark_muted"]}">regions (Graubünden 2.1, Jura 5.6) drop sharply.</text>')
        lines.append(f'<text x="{r_x + 28}" y="{row1_y + 246}" font-size="11.5" fill="{P["dark_muted"]}">Romansh municipalities (1,054 km): 0.3 per 100 km.</text>')
    else:
        lines.append(f'<text x="{r_x + 28}" y="{row1_y + 168}" font-size="12" fill="#e2dfd7">French municipalities average 2.05× the German rate</text>')
        lines.append(f'<text x="{r_x + 28}" y="{row1_y + 186}" font-size="12" fill="#e2dfd7">across urban, intermediate, and rural tiers alike.</text>')
        lines.append(f'<text x="{r_x + 28}" y="{row1_y + 212}" font-size="11.5" fill="{P["dark_muted"]}">Inside bilingual cantons under one road office, both</text>')
        lines.append(f'<text x="{r_x + 28}" y="{row1_y + 229}" font-size="11.5" fill="{P["dark_muted"]}">language halves converge on cantonal engineering norms.</text>')
        lines.append(f'<text x="{r_x + 28}" y="{row1_y + 246}" font-size="11.5" fill="{P["dark_muted"]}">Romansh municipalities (17): 12.7 per 100k (3 total).</text>')

    # Block 1C (Bottom-Right): Bilingual Cantons Natural Experiment
    bi_y = row1_y + dark_h + G
    bi_h = row1_h - dark_h - G
    lines.append(f'<rect x="{r_x}" y="{bi_y}" width="{r_w}" height="{bi_h}" fill="{P["slab"]}"/>')
    lines.append(
        f'<text x="{r_x + 28}" y="{bi_y + 34}" font-size="10.5" font-weight="700" letter-spacing="0.08em" fill="{P["ink"]}">BILINGUAL CANTONS · NATURAL EXPERIMENT</text>'
    )
    lines.append(
        f'<text x="{r_x + 28}" y="{bi_y + 52}" font-size="11.5" fill="{P["muted"]}">Same cantonal road office, opposite sides of the border</text>'
    )

    bx0 = r_x + 96
    bw = r_w - 134

    def bx(v):
        return bx0 + (v / bi_max) * bw

    band_top = bi_y + 82
    band_bot = bi_y + 256
    de_avg = by_lang["DE"][metric]
    fr_avg = by_lang["FR"][metric]
    lines.append(
        f'<rect x="{bx(de_avg):.1f}" y="{band_top}" width="{bx(fr_avg) - bx(de_avg):.1f}" height="{band_bot - band_top}" fill="{P["slab_alt"]}"/>'
    )
    lines.append(f'<text x="{bx(de_avg):.1f}" y="{band_top - 7}" text-anchor="middle" font-size="9" font-weight="600" fill="{P["DE"]}">DE {fmt(de_avg)}</text>')
    lines.append(f'<text x="{bx(fr_avg):.1f}" y="{band_top - 7}" text-anchor="middle" font-size="9" font-weight="600" fill="{P["FR"]}">FR {fmt(fr_avg)}</text>')

    for i, bp in enumerate(bilingual):
        ry = band_top + 26 + i * 44
        v_de = bp["DE"][metric]
        v_fr = bp["FR"][metric]
        x_de, x_fr = bx(v_de), bx(v_fr)
        lines.append(f'<text x="{bx0 - 12}" y="{ry + 4}" text-anchor="end" font-size="12" font-weight="600">{bp["canton"]}</text>')
        lines.append(f'<rect x="{min(x_de, x_fr):.1f}" y="{ry - 2}" width="{max(abs(x_fr - x_de), 1):.1f}" height="4" fill="{P["ink"]}"/>')
        lines.append(f'<circle cx="{x_de:.1f}" cy="{ry}" r="5.5" fill="{P["DE"]}"/>')
        lines.append(f'<circle cx="{x_fr:.1f}" cy="{ry}" r="5.5" fill="{P["FR"]}"/>')
        if x_de <= x_fr:
            lines.append(f'<text x="{x_de - 10:.1f}" y="{ry + 4}" text-anchor="end" font-size="11" font-weight="600" fill="{P["DE"]}" class="num">{fmt(v_de)}</text>')
            lines.append(f'<text x="{x_fr + 10:.1f}" y="{ry + 4}" text-anchor="start" font-size="11" font-weight="600" fill="{P["FR"]}" class="num">{fmt(v_fr)}</text>')
        else:
            lines.append(f'<text x="{x_fr - 10:.1f}" y="{ry + 4}" text-anchor="end" font-size="11" font-weight="600" fill="{P["FR"]}" class="num">{fmt(v_fr)}</text>')
            lines.append(f'<text x="{x_de + 10:.1f}" y="{ry + 4}" text-anchor="start" font-size="11" font-weight="600" fill="{P["DE"]}" class="num">{fmt(v_de)}</text>')

    # Adjacent Jura reference row
    jura = next(c for c in cantons if c["code"] == "JU")
    jy = band_top + 26 + 3 * 44 + 8
    jx = bx(jura[metric])
    lines.append(f'<text x="{bx0 - 12}" y="{jy + 4}" text-anchor="end" font-size="11.5" fill="{P["muted"]}">Jura (adj.)</text>')
    lines.append(f'<rect x="{bx(0):.1f}" y="{jy - 1.5}" width="{jx - bx(0):.1f}" height="3" fill="#dbd6ca"/>')
    lines.append(f'<circle cx="{jx:.1f}" cy="{jy}" r="5.5" fill="{P["FR"]}"/>')
    lines.append(f'<text x="{jx + 9:.1f}" y="{jy + 4}" text-anchor="start" font-size="11" font-weight="700" fill="{P["ink"]}" class="num">{fmt(jura[metric])}</text>')

    lines.append(f'<circle cx="{r_x + 32}" cy="{bi_y + bi_h - 18}" r="4" fill="{P["DE"]}"/>')
    lines.append(f'<text x="{r_x + 42}" y="{bi_y + bi_h - 14}" font-size="10" fill="{P["muted"]}">German municipalities</text>')
    lines.append(f'<circle cx="{r_x + 174}" cy="{bi_y + bi_h - 18}" r="4" fill="{P["FR"]}"/>')
    lines.append(f'<text x="{r_x + 184}" y="{bi_y + bi_h - 14}" font-size="10" fill="{P["muted"]}">French municipalities</text>')

    # ================= BOTTOM ROW: 26 CANTONS (2-COL OPEN WHITE) + URBANIZATION SLAB =================
    row2_y = row1_y + row1_h + G
    row2_h = 224

    c2_x = M
    lines.append(
        f'<text x="{c2_x}" y="{row2_y + 18}" font-size="10.5" font-weight="700" letter-spacing="0.08em" fill="{P["ink"]}">{canton_kicker}</text>'
    )
    lines.append(
        f'<text x="{c2_x + (292 if is_road else 250)}" y="{row2_y + 18}" font-size="11" fill="{P["muted"]}">{canton_sub}</text>'
    )

    col_w = 436
    bar_span = 230.0
    for i, c in enumerate(cantons):
        col_i = 0 if i < 13 else 1
        row_i = i if i < 13 else i - 13
        ox = c2_x + col_i * (col_w + 36)
        ry = row2_y + 38 + row_i * 14.5
        bw_c = (c[metric] / bar_max) * bar_span
        col = P.get(c["primary_lang"], P["DE"])
        lbl_col = P["ink"] if i < 6 or c["bilingual"] or c["code"] in ("GE", "ZH", "BS") else P["muted"]
        lines.append(
            f'<text x="{ox + 114}" y="{ry + 3.5}" text-anchor="end" font-size="10.5" fill="{lbl_col}">{c["name"]} <tspan fill="{P["subtle"]}" font-size="9">{c["code"]}</tspan></text>'
        )
        lines.append(f'<rect x="{ox + 124}" y="{ry - 3.5}" width="{bar_span:.0f}" height="7" fill="#f3f1eb"/>')
        lines.append(f'<rect x="{ox + 124}" y="{ry - 3.5}" width="{bw_c:.1f}" height="7" fill="{col}"/>')
        lines.append(f'<text x="{ox + 124 + bar_span + 10:.1f}" y="{ry + 3.5}" font-size="10" font-weight="600" class="num">{fmt(c[metric])}</text>')

    # Right: Urbanization & Cross-Metric Slab
    u_x = r_x
    u_w = r_w
    lines.append(f'<rect x="{u_x}" y="{row2_y}" width="{u_w}" height="{row2_h}" fill="{P["slab"]}"/>')
    u_title = "URBANIZATION · PER 100 KM ROAD" if is_road else "URBANIZATION · PER 100K &amp; ROAD"
    lines.append(
        f'<text x="{u_x + 28}" y="{row2_y + 32}" font-size="10.5" font-weight="700" letter-spacing="0.08em" fill="{P["ink"]}">{u_title}</text>'
    )

    u_cols = [("Urban", 174), ("Interm.", 244), ("Rural", 308), ("/100k" if is_road else "/100 km", 386)]
    hy = row2_y + 58
    for lbl, dx in u_cols:
        lines.append(f'<text x="{u_x + dx}" y="{hy}" text-anchor="end" font-size="9.5" font-weight="600" fill="{P["subtle"]}">{lbl}</text>')

    for i, code in enumerate(["FR", "IT", "DE"]):
        ry = hy + 28 + i * 32
        row = by_lang[code]
        uv = u_lang[f"Urban|{code}"][metric]
        mv = u_lang[f"Intermediate|{code}"][metric]
        rv = u_lang[f"Rural|{code}"][metric]
        alt_v = row["per_100k"] if is_road else row["per_100km_road"]
        lines.append(f'<rect x="{u_x + 28}" y="{ry - 10}" width="8" height="8" fill="{P[code]}"/>')
        lines.append(f'<text x="{u_x + 44}" y="{ry - 2}" font-size="12" font-weight="600">{LANG_NAME[code]}</text>')
        for val, dx, fw in [(uv, 174, "600"), (mv, 244, "500"), (rv, 308, "500"), (alt_v, 386, "400")]:
            lines.append(f'<text x="{u_x + dx}" y="{ry - 2}" text-anchor="end" font-size="12" font-weight="{fw}" class="num">{val:.1f}</text>')

    if is_road:
        lines.append(
            f'<text x="{u_x + 28}" y="{row2_y + row2_h - 32}" font-size="10.5" fill="{P["muted"]}">Within every urbanization tier, French roads carry ~2× as</text>'
        )
        lines.append(
            f'<text x="{u_x + 28}" y="{row2_y + row2_h - 17}" font-size="10.5" fill="{P["muted"]}">many roundabouts per 100 km as German roads (13.5 vs 6.4 urban).</text>'
        )
    else:
        lines.append(
            f'<text x="{u_x + 28}" y="{row2_y + row2_h - 32}" font-size="10.5" fill="{P["muted"]}">Per 100 km of road (right column), French municipalities still</text>'
        )
        lines.append(
            f'<text x="{u_x + 28}" y="{row2_y + row2_h - 17}" font-size="10.5" fill="{P["muted"]}">sit at 1.91× German ones (6.9 vs 3.6); Geneva rises to #1 (12.3).</text>'
        )

    # ================= QUIET FOOTER =================
    lines.append(
        f'<text x="{M}" y="{H - 18}" font-size="10" fill="{P["subtle"]}">'
        'Sources: OpenStreetMap via Overpass API (2026-12-11; 3,404 standard + 282 mini), BFS (2021 communes, SPRGEB2016, STALAN2012, STL road length 81,857 km), Wikidata.'
        "</text>"
    )
    lines.append(
        f'<text x="{W - M}" y="{H - 18}" text-anchor="end" font-size="10" fill="{P["subtle"]}">Reivajar/roundabouts_v1</text>'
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
