# Roundabouts in Switzerland: Cantonal Border vs Language Border

Empirical test of whether the Röstigraben explains roundabout density in Switzerland, combining OpenStreetMap (OSM) road geometry with official Swiss Federal Statistical Office (BFS) municipality classifications.

![Roundabouts in Switzerland](figures/figure.png)

## Findings

Across all 2,172 BFS municipalities, French-speaking municipalities average 67.4 physical roundabouts per 100,000 residents versus 32.8 in German-speaking municipalities (2.05x). Inside the three bilingual cantons managed by a single cantonal road authority (*Tiefbauamt* / *Service des ponts et chaussées*), that discontinuity largely vanishes:

- **Fribourg:** German 85.8 vs French 99.3 per 100k (standard only: 81.1 vs 88.9)
- **Valais:** German 74.4 vs French 81.0 per 100k (standard only: 73.2 vs 78.5)
- **Bern:** German 41.8 vs French 37.4 per 100k (standard only: 39.8 vs 31.8); Jura bernois (39.1) borders Porrentruy (161.0) and Delémont (130.6) in Canton of Jura (132.8 overall)
- **District extremes across the language border:** German-speaking Leuk (137.6, VS), See/Lac (115.0, FR), and Visp (83.8, VS) sit in the top 15 of all 143 Swiss districts

Italian-speaking municipalities average 55.5 per 100k (Canton of Ticino ranks 6th nationally at 55.7 per 100k; Distretto di Mendrisio reaches 107.0), above every German-speaking canton.

## Repository Layout

```text
.
├── index.html                  # Standalone interactive visualization (zero dependencies)
├── scripts/
│   └── analyze.py              # Pure Python stdlib pipeline + SVG generator
├── figures/
│   ├── figure.svg              # Vector Swiss editorial plate
│   └── figure.png              # 2560px raster render
└── data/
    ├── raw/                    # Cached upstream snapshots (OSM, BFS, swiss-maps, Wikidata)
    └── processed/              # Derived CSV, JSON summary, and JS bundle for index.html
```

## Viewing & Reproduction

Open `index.html` directly in any browser (works over `file://` or GitHub Pages from the repository root with no build step).

Rebuild derived data and figures from cached snapshots:

```bash
python3 scripts/analyze.py
```

Refresh all upstream snapshots from Overpass API, `swiss-maps`, BFS, and Wikidata before rebuilding:

```bash
python3 scripts/analyze.py --fetch
```

## Methodology

1. Extract all `junction=roundabout` ways (5,335) and `highway=mini_roundabout` nodes (282) within Switzerland (`ISO3166-1=CH`) from Overpass API.
2. Deduplicate split roundabout ways via shared-node Union-Find connected components into 3,404 physical standard roundabouts (+ 282 standalone mini-roundabouts = 3,686 total).
3. Spatially join each physical roundabout to 26 canton polygons, 143 BFS district polygons, and 2,172 BFS municipality polygons (`SPRGEB2016` language region, `STALAN2012` urbanization tier, `MONT2019` mountain region). Moutier (2021 BFS code `700`, renumbered `6831` after its 2026 transfer to Jura) is matched to its population (7,378) inside the 2021 Bern polygon.
4. Derive the exact German-French language border from the 110 TopoJSON arcs shared between `SPRGEB2016=1` and `SPRGEB2016=2`, overlaid on the 143-district choropleth with optional canton-level, areal-density (`/100 km²`), raw-point, and mini-roundabout toggles in `index.html`.
