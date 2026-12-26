"""Geocode each (street, city) using Census TIGER/Line 2024 and pinned county CAD gap-fill data.

The reports name a street (no house number) and a city/town/village. Each pair is resolved to the stretch of
that street inside the municipality, then reduced to one point:

Reviewed municipal gaps first try exact names in the saved county CAD road subsets, preserving direction and ramp
qualifiers and clipping to the same municipality tolerance. An unqualified route includes its NB/SB/EB/WB
carriageways; a leftover CAD stub of a much longer road is ignored. These use road-length medoids; facility/access
features are approximate landmarks without an incident-accuracy estimate. Other locations use the steps below.

  1. Name matching: TIGER primary names plus every alternate name (FEATNAMES, e.g. "Genesee St" = "State Rte 12"),
     ordinal spelling ("SECOND ST" -> "2ND ST"), then fuzzy matching against roads that cross the municipality.
     Adjoining stretches filed under different spellings ("ROME TABERG RD", "ROME-TABERG RD") are one road;
     variants farther apart are never merged. "ROUTE n" means a state/US route, never a county route.
  2. Point choice: the address-weighted medoid of the street stretch — the point on the street that minimizes
     the expected distance to where the street's addresses are (TIGER ADDRFEAT house-number ranges along that
     geometry, whichever of the road's names they are filed under). Rural
     stretches with no addresses pull the point less than built-up blocks. Falls back to the length-weighted
     medoid when the street has no address ranges.
  3. Named places that are not streets (apartment complexes, plazas, hospitals) are matched to TIGER point and
     area landmarks inside the municipality.
  4. Otherwise the municipality's center.

Outputs geo/locations.csv: one row per (street, city) with the point, how it was found, and how uncertain it is:
  precision        coordinates | intersection | street | street_nearby | landmark | municipality | none
  match_method     exact | alias | ordinal | spelling | fuzzy | fuzzy_risky | landmark | municipality | ...
  matched_name     the reference name used
  street_length_m  length of the matched stretch inside the municipality
  expected_error_m modeled mean straight-line distance under address-range or road-length weights; for municipality
                   fallbacks, under an assumed distribution over the municipality; not verified incident accuracy.
                   At least 25 m for street estimates; blank for intersections and landmarks
  max_error_m      farthest point of the stretch from the chosen point
  n_pieces         disconnected pieces sharing the name (>1 means the name covers separate roads), including
                   far spelling variants left out of the stretch
"""
import difflib
import json
import math
import re
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd
import shapefile
from shapely import affinity
from shapely.geometry import shape, Point, MultiLineString
from shapely.ops import unary_union, linemerge
from shapely.strtree import STRtree

ROOT = Path(__file__).resolve().parent.parent
TIGER = ROOT / "geo" / "tiger"
COUNTY_REFERENCES = {"UTICA": "utica_roads.json", "WHITESBORO VILLAGE": "whitesboro_roads.json",
                     "MARCY": "marcy_roads.json", "ROME INSIDE": "rome_inside_roads.json",
                     "ROME OUTSIDE": "rome_outside_roads.json", "VERONA": "verona_roads.json",
                     "WESTMORELAND": "westmoreland_roads.json", "KIRKLAND": "kirkland_roads.json",
                     "CLINTON VILLAGE": "clinton_roads.json", "CAMDEN VILLAGE": "camden_roads.json"}
# Explicit catalog of additional reviewed municipal subsets; never discover arbitrary JSON files.
COUNTY_REFERENCES.update(json.loads((ROOT / "geo/reference/additional_municipalities.json").read_text(encoding="utf-8")))
COUNTY_NAME_ALIASES = {"ROME INSIDE": {"BLACK RVER BLVD": "BLACK RIVER BLVD",
                                      "ERIE BLVD BLVD W": "ERIE BLVD WEST",
                                      "NORTH JAMES": "NORTH JAMES ST"},
                       "VERONA": {"COUNTY HWY 50": "COUNTY ROUTE 50",
                                  "NY STATE THRUWAY WB": "INTERSTATE 90 WB",
                                  "NY STATE THRUWAY EB": "INTERSTATE 90 EB",
                                  "NYS THRUWAY EXIT 33": "INTERSTATE 90 EXIT 33",
                                  "NY STATE THRUWAY EXIT 33": "INTERSTATE 90 EXIT 33",
                                  "NY STATE THRUWAY EXIT 33 RAMP": "INTERSTATE 90 EXIT 33 RAMP",
                                  "NYS THRUWAY WB PARKING": "INTERSTATE 90 WB PARKING",
                                  "NYS THRUWAY EB PARKING": "INTERSTATE 90 EB PARKING"},
                       "WESTMORELAND": {"NY STATE THRUWAY WB": "INTERSTATE 90 WB",
                                        "NY STATE THRUWAY EB": "INTERSTATE 90 EB",
                                        "NYS THRUWAY EXIT 32": "INTERSTATE 90 EXIT 32",
                                        "NY STATE THRUWAY EXIT 32 RAMP": "INTERSTATE 90 EXIT 32 RAMP",
                                        "NYS THRUWAY EXIT 32 RAMP": "INTERSTATE 90 EXIT 32 RAMP",
                                        "THRUWAY SERVICE ENTRANCE": "INTERSTATE 90 SERVICE ENTRANCE"}}

# Local equirectangular projection (meters) — error well under 1% across one county.
LAT0 = 43.2
KX, KY = 111_320 * math.cos(math.radians(LAT0)), 110_950


def to_m(g):
    return affinity.scale(g, xfact=KX, yfact=KY, origin=(0, 0))


def to_deg(p):
    return p.y / KY, p.x / KX


ORDINALS = {"FIRST": "1ST", "SECOND": "2ND", "THIRD": "3RD", "FOURTH": "4TH", "FIFTH": "5TH", "SIXTH": "6TH",
            "SEVENTH": "7TH", "EIGHTH": "8TH", "NINTH": "9TH", "TENTH": "10TH"}
ORDINAL_RE = re.compile(r"\b(" + "|".join(ORDINALS) + r")\b")


def ordinal_suffix(n):
    return "TH" if 10 <= n % 100 <= 20 else {1: "ST", 2: "ND", 3: "RD"}.get(n % 10, "TH")


def ordinal_name(name):
    alt = ORDINAL_RE.sub(lambda m: ORDINALS[m.group(1)], name)
    return re.sub(r"^(\d+) ST\b", lambda m: m.group(1) + ordinal_suffix(int(m.group(1))) + " ST", alt)


def norm_tiger(name):
    n = name.upper()
    # A county route is a different road from the state/US route with the same number.
    n = re.sub(r"^(CO RD|CO RTE|CO HWY|COUNTY RD)\s*(?=\d)", "COUNTY ROUTE ", n)
    n = re.sub(r"^(STATE RTE|STATE HWY|US HWY|US RTE|NY-|NYS RTE)\s*", "ROUTE ", n)
    n = re.sub(r"^SAINT ", "ST ", n)
    return re.sub(r"\s+", " ", n).strip()


def strip_house_number(street):
    s = street.upper().strip()
    # A few rows carry a house number; keep "6 ST" (6th Street) intact.
    m = re.match(r"^\d+[A-Z]?\s+(.+)$", s)
    if m and m.group(1) not in SUFFIXES and not re.match(r"^(ST|ND|RD|TH)\b", m.group(1)):
        s = m.group(1)
    return s


def has_house_number(name):
    """True for a leading or trailing address number; route, exit, ordinal and numbered-drive names are not addresses."""
    name = name.upper().strip()
    trailing = re.search(r"(\S+)\s+#?\d+[A-Z]?(?:-\d+[A-Z]?)?$", name)
    words = {"ROUTE", "RTE", "RT", "HWY", "HIGHWAY", "INTERSTATE", "EXIT", "MILE", "STOP", "DR", "DRIVE", "MNR", "MANOR"}
    return strip_house_number(name) != name or bool(trailing and trailing[1] not in words)


def norm_cad(street):
    # A ramp, exit or carriageway is a different feature from the main road.
    return strip_house_number(street)


# Spelling-insensitive key: "ROME-ORISKANY RD" = "ROME ORISKANY RD", "MC QUADE" = "MCQUADE", "MNR" = "MANOR".
KEY_WORDS = {"MNR": "MANOR", "TERR": "TER", "TERRACE": "TER", "PK": "PARK", "CORS": "CORNERS", "CTR": "CENTER",
             "HTS": "HEIGHTS", "MT": "MOUNT", "FT": "FORT", "PKY": "PKWY", "PARKWAY": "PKWY", "EXT": "EXD",
             "LA": "LN", "CRT": "CT", "AV": "AVE", "BL": "BLVD", "TPK": "TPKE", "HWY": "HWY"}
SUFFIXES = {"ST", "RD", "AVE", "BLVD", "DR", "LN", "PL", "CT", "CIR", "TER", "WAY", "PKWY", "HWY", "TPKE", "PARK",
            "SQ", "TRL", "LOOP", "PLZ", "ROW", "XING", "EXD", "RUN", "PATH", "PT", "VW", "HL", "CV"}


def match_key(name):
    toks = re.sub(r"['.]", "", name.upper()).replace("-", " ").split()
    return "".join(KEY_WORDS.get(t, t) for t in toks)


def county_name_key(name):
    """Exact spelling/abbreviation key for county street names; never a fuzzy match."""
    words = {**DIR_WORDS, "ROAD": "RD", "SAINT": "ST", "PLACE": "PL", "DRIVE": "DR",
             "AVENUE": "AVE", "STREET": "ST", "BOULEVARD": "BLVD", "CIRCLE": "CIR", "LANE": "LN"}
    name = re.sub(r"^STATE (?:ROUTE|RTE)\b", "ROUTE", strip_house_number(name))
    # CAD sometimes separates the two roads in a named connector ramp with a slash.
    # Preserve separators for ordinary intersections and preserve the RAMP qualifier.
    if name.startswith("ROUTE ") and name.endswith(" RAMP"):
        name = name.replace(" / ", " ")
    return match_key(" ".join(words.get(t, t) for t in name.split()))


def suffix_of(name):
    toks = re.sub(r"['.]", "", name.upper()).replace("-", " ").split()
    for t in reversed(toks):
        t = KEY_WORDS.get(t, t)
        if t in SUFFIXES:
            return t
    return ""


CARRIAGEWAYS = ("NB", "SB", "EB", "WB")
DIR_WORDS = {"N": "N", "S": "S", "E": "E", "W": "W", "NORTH": "N", "SOUTH": "S", "EAST": "E", "WEST": "W"}


def directions(name):
    return {DIR_WORDS[t] for t in name.upper().split() if t in DIR_WORDS}


# Words a landmark's name may add to the reported name and still be the same place.
GENERIC_WORDS = {"THE", "OF", "AT", "AND", "INC", "LLC", "CO", "CORP", "BUILDING", "COMPLEX"}
LANDMARK_WORDS = {"APTS": "APARTMENTS", "APT": "APARTMENTS", "MNR": "MANOR", "CTR": "CENTER", "PLZ": "PLAZA",
                  "HOSP": "HOSPITAL", "HTS": "HEIGHTS", "VLG": "VILLAGE", "TWRS": "TOWERS", "CMNTY": "COMMUNITY",
                  "COLL": "COLLEGE", "UNIV": "UNIVERSITY", "SCH": "SCHOOL", "HS": "HIGH SCHOOL", "MT": "MOUNT",
                  "PK": "PARK", "SHOPPING": "SHOPPING"}


def norm_landmark(s):
    toks = re.sub(r"[^A-Z0-9 ]", " ", s.upper()).split()
    return " ".join(LANDMARK_WORDS.get(t, t) for t in toks)


def load(path):
    r = shapefile.Reader(str(path))
    return [(rec.record.as_dict(), shape(rec.shape.__geo_interface__)) for rec in r.iterShapeRecords()]


def municipality_lookup(cousub, place):
    towns = {r["NAME"].upper(): g for r, g in cousub if r["COUNTYFP"] == "065"}
    towns_all = {r["NAME"].upper(): g for r, g in cousub}
    places = {r["NAME"].upper(): g for r, g in place}
    nym = places.get("NEW YORK MILLS")
    special = {
        "ROME INSIDE": towns["ROME"], "ROME OUTSIDE": towns["ROME"], "ROME": towns["ROME"],
        "TRENTON HINCKLEY": towns["TRENTON"],
        "ONEIDA CITY INSIDE": places.get("ONEIDA"),
        "SHERRILL": places.get("SHERRILL"),
        # New York Mills village straddles two towns; the CAD code names the part.
        "NEW YORK MILLS NEW HARTFORD": nym.intersection(towns["NEW HARTFORD"]),
        "NEW YORK MILLS WHITESTOWN": nym.intersection(towns["WHITESTOWN"]),
        "CLEVELAND OSWEGO CO": places.get("CLEVELAND"),
        "CONSTANTIA OSWEGO COUNTY": towns_all.get("CONSTANTIA"),
        "POLAND VILLAGE HERKIMER CO": places.get("POLAND"),
        "PULASKI": places.get("PULASKI"),
        "OHIO": towns_all.get("OHIO"),
        "WEST LEYDEN": towns_all.get("LEYDEN"),
        "CANASTOTA": places.get("CANASTOTA"),
        "PLAINFIELD OTSEGO CO": towns_all.get("PLAINFIELD"),
        "RUSSIA": towns_all.get("RUSSIA"),
        "RUSSIA HERKIMER COUNTY": towns_all.get("RUSSIA"),
    }

    def poly(city):
        c = city.upper()
        if c in special:
            return special[c]
        if c.endswith(" VILLAGE"):
            return places.get(c[: -len(" VILLAGE")])
        return towns.get(c) or places.get(c)

    return poly


# ---------------------------------------------------------------------------------------------------------------
# Point choice on a (multi)line, in meters

def samples(geom_m, weights=None, step=25.0, cap=600):
    """Points spaced along the geometry with a weight per point (length share x address density)."""
    pts, ws = [], []
    parts = [geom_m] if geom_m.geom_type == "LineString" else list(getattr(geom_m, "geoms", []))
    total = sum(p.length for p in parts if p.geom_type == "LineString")
    if total == 0:
        return np.empty((0, 2)), np.empty(0)
    step = max(step, total / cap)
    for i, part in enumerate(parts):
        if part.geom_type != "LineString" or part.length == 0:
            continue
        n = max(1, int(part.length / step))
        dens = weights[i] if weights is not None else 1.0
        for k in range(n):
            q = part.interpolate((k + 0.5) / n, normalized=True)
            pts.append((q.x, q.y))
            ws.append(dens * part.length / n)
    return np.array(pts), np.array(ws)


def medoid(pts, ws):
    """Sample minimizing the weighted mean distance to all samples; returns (point, expected error, max error)."""
    if len(pts) == 1:
        return pts[0], 0.0, 0.0
    d = np.sqrt(((pts[:, None, :] - pts[None, :, :]) ** 2).sum(-1))
    cost = d @ ws
    i = int(cost.argmin())
    wsum = ws.sum()
    return pts[i], float(cost[i] / wsum) if wsum else 0.0, float(d[i][ws > 0].max()) if (ws > 0).any() else 0.0


def midpoint(geom_m):
    """The original method: middle of the longest connected piece."""
    merged = linemerge(geom_m) if geom_m.geom_type == "MultiLineString" else geom_m
    if merged.geom_type == "MultiLineString":
        merged = max(merged.geoms, key=lambda g: g.length)
    if merged.geom_type != "LineString":
        p = geom_m.representative_point()
        return np.array([p.x, p.y])
    p = merged.interpolate(0.5, normalized=True)
    return np.array([p.x, p.y])


PIECE_GAP = 150.0


def line_parts(geom):
    return [p for p in getattr(geom, "geoms", [geom]) if p.geom_type == "LineString" and p.length > 0]


def n_pieces(geom_m, gap=PIECE_GAP):
    """Count clusters of pieces separated by more than `gap` meters."""
    parts = [geom_m] if geom_m.geom_type == "LineString" else list(getattr(geom_m, "geoms", []))
    clusters = []
    for p in parts:
        hit = [c for c in clusters if any(p.distance(q) <= gap for q in c)]
        merged = [p] + [q for c in hit for q in c]
        clusters = [c for c in clusters if c not in hit] + [merged]
    return len(clusters)


# ---------------------------------------------------------------------------------------------------------------

class Geocoder:
    BUF = 200.0  # meters of tolerance at municipal boundaries
    MAX_ADDRESS_DENSITY = 1.0  # address-range proxy per meter; larger values are suspect
    MAX_EDGE_ADDRESSES = 1000
    MIN_EXPECTED_ERROR = 25.0  # floor for street estimates: a one-sample stub must not claim 0 m
    MIN_CAD_SHARE = 0.05  # below this share of the same-named TIGER road, CAD geometry is a leftover stub

    def __init__(self):
        roads = load(TIGER / "tl_2024_36065_roads" / "tl_2024_36065_roads")
        cousub = load(TIGER / "tl_2024_36_cousub" / "tl_2024_36_cousub")
        place = load(TIGER / "tl_2024_36_place" / "tl_2024_36_place")
        poly_deg = municipality_lookup(cousub, place)
        self._poly_cache = {}
        self.poly_deg = poly_deg
        county = unary_union([g for r, g in cousub if r["COUNTYFP"] == "065"])
        self.county_area = to_m(county)

        geom_by_lid = {r["LINEARID"]: to_m(g) for r, g in roads}
        # Every name (primary and alternate) a road carries, from FEATNAMES.
        names = defaultdict(set)   # norm name -> LINEARIDs
        primary = defaultdict(set)
        for r, g in roads:
            if r["FULLNAME"]:
                names[norm_tiger(r["FULLNAME"])].add(r["LINEARID"])
                primary[norm_tiger(r["FULLNAME"])].add(r["LINEARID"])
        fn = shapefile.Reader(str(TIGER / "tl_2024_36065_featnames" / "tl_2024_36065_featnames.dbf"))
        for rec in fn.iterRecords(fields=["FULLNAME", "LINEARID"]):
            if rec["FULLNAME"] and rec["LINEARID"] in geom_by_lid:
                names[norm_tiger(rec["FULLNAME"])].add(rec["LINEARID"])
        self.geom = {n: unary_union([geom_by_lid[l] for l in lids]) for n, lids in names.items()}
        self.is_primary = {n: n in primary for n in names}
        self.primary_len = {n: unary_union([geom_by_lid[l] for l in lids]).length for n, lids in primary.items()}
        self.by_key = defaultdict(list)
        for n in self.geom:
            self.by_key[match_key(n)].append(n)

        # House-number ranges per edge, for weighting.
        records = []
        for r, g in load(TIGER / "tl_2024_36065_addrfeat" / "tl_2024_36065_addrfeat"):
            sides = [sorted((int(a), int(b))) if a.isdigit() and b.isdigit() else None
                     for a, b in ((r["LFROMHN"], r["LTOHN"]), (r["RFROMHN"], r["RTOHN"]))]
            records.append((r["TLID"], to_m(g), [range(s[0], s[1] + 1, 2) if s else () for s in sides]))
        self.set_addresses(records)

        # Landmarks (points and areas) in and around the county.
        area = county.buffer(0.05)
        self.landmarks = []  # (normalized name, raw name, geom_m)
        for path in [TIGER / "tl_2024_36_pointlm" / "tl_2024_36_pointlm", TIGER / "tl_2024_36_arealm" / "tl_2024_36_arealm"]:
            for r, g in load(path):
                if r["FULLNAME"] and g.intersects(area):
                    self.landmarks.append((norm_landmark(r["FULLNAME"]), r["FULLNAME"], to_m(g)))
        self._cand = {}
        self._street = {}
        # Pinned public county CAD geometry fills reviewed gaps in the Census file.
        # Restrict each snapshot to its reviewed municipality and exact names,
        # preserving ramp/direction qualifiers.
        self.county_roads = defaultdict(list)
        self.county_requested = {}
        self.county_aliases = {}
        for city, filename in COUNTY_REFERENCES.items():
            reference = json.loads((ROOT / "geo/reference" / filename).read_text(encoding="utf-8"))
            if reference["city"] != city:
                raise ValueError(f"Reference municipality mismatch: {filename}: {reference['city']} != {city}")
            self.county_requested[city] = set(reference["requested_names"])
            self.county_aliases[city] = {**reference.get("reviewed_aliases", {}), **COUNTY_NAME_ALIASES.get(city, {})}
            for feature in reference["features"]:
                attrs = feature["attributes"]
                geom = to_m(MultiLineString(feature["geometry"]["paths"]))
                self.county_roads[city, county_name_key(attrs["FULL_STNAM"])].append((attrs["FULL_STNAM"], geom))

    def set_addresses(self, records):
        """Index (geometry, address count) by position from (edge id, geometry, house numbers per side) records.

        TIGER repeats an edge under each of its road's names, so each house number counts once per edge and side.
        """
        self.addr, seen = [], defaultdict(set)
        for edge, geom, sides in records:
            n = sum(map(len, sides))
            if not 0 < n <= min(self.MAX_EDGE_ADDRESSES, self.MAX_ADDRESS_DENSITY * geom.length):
                continue
            new = [set(numbers) - seen[edge, i] for i, numbers in enumerate(sides)]
            for i, numbers in enumerate(new):
                seen[edge, i] |= numbers
            if any(new):
                self.addr.append((geom, sum(map(len, new))))
        self.addr_tree = STRtree([s for s, _ in self.addr])

    def addresses_on(self, geom, area):
        """Address edges lying along the geometry whatever name they carry (not streets crossing it), clipped to area."""
        near, out = geom.buffer(1), []
        for i in sorted(self.addr_tree.query(near, predicate="intersects")):
            s, n = self.addr[i]
            clip = s if area is None else s.intersection(area)
            if clip.length > 0 and clip.intersection(near).length > .5 * clip.length:
                out.append((clip, n * clip.length / s.length))
        return out

    def county_street(self, name, city):
        """An exact county CAD name match, clipped to the reported municipality."""
        # Reference geometry can share a canonical name with already-mapped roads.
        # Apply this gap-fill only to the explicitly reviewed dispatch names.
        if name not in self.county_requested.get(city, set()):
            return None
        # A small, explicit correction list; no global suffix or direction guessing.
        target = self.county_aliases.get(city, {}).get(name, name)
        if city in {"ROME INSIDE", "ROME OUTSIDE"} and county_name_key(name) == "ERIEBLVD":
            return None  # A short CAD segment cannot resolve an unqualified east/west report.
        if name in {"NY STATE THRUWAY RAMP", "NYS THRUWAY RAMP", "INTERSTATE 90 RAMP"}:
            return None  # The report does not identify an exit or ramp direction.
        key = county_name_key(target)
        matches = self.county_roads.get((city, key), [])
        if not matches:
            return None
        # CAD files a divided highway's carriageways separately; an unqualified report can mean either.
        matches = matches + [m for d in CARRIAGEWAYS for m in self.county_roads.get((city, key + d), [])]
        area = self.poly(city).buffer(self.BUF)
        geom = unary_union([g for _, g in matches]).intersection(area)
        if geom.is_empty or geom.length <= 0:
            return None
        # A route's CAD segments under its number can be a remnant, the rest being filed under local names. Other
        # streets keep a short CAD extent, which follows the reporting area, unless it is only a sliver.
        if key.startswith("ROUTE") or geom.length < self.MIN_EXPECTED_ERROR:
            road = self.street(norm_cad(target), city)
            if road and road["method"] != "fuzzy" and geom.length < self.MIN_CAD_SHARE * road["geom"].length:
                return None
        # Marcy's CAD uses this generic label for separate turnarounds kilometers
        # apart. A name-only report cannot identify which one was involved.
        if county_name_key(name) == "UTURN" and n_pieces(geom) > 1:
            return None
        # CAD includes named access drives inside complexes. Their road extent does
        # not establish the building, entrance, or incident's positional accuracy.
        tokens = set(name.upper().split())
        facility = bool({"APTS", "APARTMENTS", "ACRS", "ENTRANCE", "PARKING", "RESORT"} & tokens)
        facility = facility or (suffix_of(name) in {"", "PARK"} and bool({"SCHOOL", "MNR", "MANOR", "PK", "PARK"} & tokens))
        facility = facility or (city == "VERONA" and target in {
            "MARION MANOR", "MARION MNR", "TURNING STONE CASINO RESORT", "VILLAGES AT STONEY CREEK",
            "INTERSTATE 90 EB PARKING", "INTERSTATE 90 WB PARKING"})
        facility = facility or (city == "WESTMORELAND" and target in {
            "ONEIDA SERVICE CENTER", "INTERSTATE 90 SERVICE ENTRANCE"})
        facility = facility or name.upper() in {"THE BEECHES", "RCH", "U TURN"}
        return dict(geom=geom, matched=" / ".join(sorted({n for n, _ in matches})),
                    method="county_roads_alias" if target != name else "county_roads",
                    precision="landmark" if facility else "street", area=area)

    def poly(self, city):
        if city not in self._poly_cache:
            g = self.poly_deg(city) if city else None
            self._poly_cache[city] = to_m(g) if g is not None and not g.is_empty else None
        return self._poly_cache[city]

    def candidates(self, city):
        if city not in self._cand:
            area = self.poly(city).buffer(self.BUF)
            self._cand[city] = [n for n, g in self.geom.items() if g.intersects(area)]
        return self._cand[city]

    def resolve(self, name, city):
        # This one reported name repeats its municipality after a comma. Keep the
        # original source text; do not strip arbitrary comma qualifiers globally.
        if (name, city) == ("MAIN ST, WHITESBORO", "WHITESBORO VILLAGE"):
            matched, method = self.resolve("MAIN ST", city)
            return (matched, "reviewed_alias") if matched and method == "exact" else (None, None)
        alt = ordinal_name(name)
        muni = self.poly(city)
        if city and muni is None:
            return None, None  # An unsupported reported municipality is not an unknown local street.
        if muni is not None and muni.intersection(self.county_area).area < muni.area * .01:
            return None, None  # County-only TIGER roads cannot establish a neighboring-county road.
        if muni is None and name.startswith("COUNTY ROUTE "):
            return None, None  # Every county numbers its own routes.
        local = set(self.candidates(city)) if muni is not None else set()
        choices = []
        if name in self.geom:
            choices.append((name, "exact" if self.is_primary[name] else "alias"))
        if alt != name and alt in self.geom:
            choices.append((alt, "ordinal"))
        choices.extend((n, "spelling") for n in sorted(self.by_key.get(match_key(alt), [])))
        # A same-named road elsewhere in the county must not mask a local ordinal/spelling variant.
        for candidate in choices:
            if muni is None or candidate[0] in local:
                return candidate
        if muni is not None:
            fuzzy = []
            for cand in difflib.get_close_matches(alt, sorted(local), n=3, cutoff=0.86):
                dc, dn = directions(cand), directions(name)
                if dc != dn:
                    continue  # Missing direction is not evidence for the same directional branch.
                qualifiers = lambda s: re.findall(r"\b(?:EB|WB|NB|SB|RAMP|EXIT|ACCESS)\b", s)
                if qualifiers(cand) != qualifiers(alt):
                    continue
                risky = suffix_of(cand) != suffix_of(alt) or re.findall(r"\d+", cand) != re.findall(r"\d+", alt)
                if risky:
                    continue  # conflicting street types/numbers require a reviewed alias
                fuzzy.append(cand)
            # An unqualified street name cannot establish which directional branch was reported.
            if not directions(name) and len({tuple(sorted(directions(c))) for c in fuzzy if directions(c)}) > 1:
                return None, None
            # Spelling variants of the best match are the same candidate; road() combines them.
            fuzzy = fuzzy[:1] + [c for c in fuzzy[1:] if match_key(c) != match_key(fuzzy[0])]
            if len(fuzzy) > 1:
                scores = [difflib.SequenceMatcher(None, alt, candidate).ratio() for candidate in fuzzy[:2]]
                area = muni.buffer(self.BUF)
                first, second = (self.geom[candidate].intersection(area) for candidate in fuzzy[:2])
                if scores[0] - scores[1] < .03 and not first.equals(second):
                    return None, None  # Similar names for different features need a reviewed correction.
            if fuzzy:
                return fuzzy[0], "fuzzy"
        return None, None

    def road(self, name, matched, area):
        """-> matched road joined with adjoining spelling variants, and the variant stretches too far away to join"""
        clip = lambda n: self.geom[n] if area is None else self.geom[n].intersection(area)
        geom = clip(matched)
        spellings = {n for key in (match_key(matched), match_key(ordinal_name(name))) for n in self.by_key.get(key, [])}
        rest = [p for n in sorted(spellings - {matched}) for p in line_parts(clip(n))]
        rest = [p for p in rest if p.difference(geom.buffer(1)).length > 1]
        while near := [p for p in rest if p.distance(geom) <= PIECE_GAP]:
            rest = [p for p in rest if p.distance(geom) > PIECE_GAP]
            geom = unary_union([geom, *near])
        return geom, rest

    def street(self, name, city):
        """-> dict(geom_m, matched_name, method, precision, pieces) or None"""
        key = (name, city)
        if key in self._street:
            return self._street[key]
        out = None
        matched, method = self.resolve(name, city)
        if matched:
            muni = self.poly(city)
            area = None if muni is None else muni.buffer(self.BUF)
            g, far = self.road(name, matched, area)
            hit = dict(geom=g, matched=matched, method=method, area=area, pieces=n_pieces(unary_union([g, *far])))
            if far and matched != name:
                pass  # Several separate roads fit and none is spelled as reported.
            elif muni is not None:
                if g.length > 0:
                    out = dict(hit, precision="street")
                # No whole-road fallback: one nearby piece can share a name with distant roads.
            elif g.length < 5_000 and hit["pieces"] == 1:
                out = dict(hit, precision="street_nearby")
        self._street[key] = out
        return out

    def lookup(self, name, city):
        """The published match for one reported street name: reviewed county CAD geometry, then TIGER."""
        return self.county_street(name, city) or self.street(norm_cad(name), city)

    def place_on(self, hit, method="address"):
        """Choose a point on a matched street. method: address (published; road length for CAD) | uniform | midpoint."""
        g = hit["geom"]
        if method == "midpoint":
            p = midpoint(g)
            pts, ws = samples(g)
            d = np.sqrt(((pts - p) ** 2).sum(-1)) if len(pts) else np.zeros(1)
            return p, float((d * ws).sum() / ws.sum()) if len(pts) else 0.0, float(d.max())
        if method == "address" and not hit.get("method", "").startswith("county_roads"):
            segs = self.addresses_on(g, hit["area"])
            if segs:
                geoms, dens = [], []
                for s, n in segs:
                    for part in ([s] if s.geom_type == "LineString" else list(s.geoms)):
                        if part.geom_type == "LineString" and part.length > 0:
                            geoms.append(part)
                            dens.append(n / s.length)
                # Address-less stretches still count a little (businesses, through traffic).
                floor = 0.1 * np.median(dens)
                rest = g.difference(unary_union(geoms).buffer(5))
                rest_parts = [rest] if rest.geom_type == "LineString" else [p for p in getattr(rest, "geoms", []) if p.geom_type == "LineString"]
                rest_parts = [p for p in rest_parts if not p.is_empty and p.length > 1]
                allg = geoms + rest_parts
                alld = dens + [floor] * len(rest_parts)
                pts, ws = samples(MultiLineString(allg), weights=alld)
                if len(pts):
                    return medoid(pts, ws)
        pts, ws = samples(g)
        return medoid(pts, ws)

    def municipality_point(self, city):
        muni = self.poly(city)
        p = muni.representative_point()
        # Expected error of a town-center guess: mean distance to points spread over the municipality.
        minx, miny, maxx, maxy = muni.bounds
        rng = np.random.default_rng(0)
        xs, ys = rng.uniform(minx, maxx, 4000), rng.uniform(miny, maxy, 4000)
        inside = [(x, y) for x, y in zip(xs, ys) if muni.contains(Point(x, y))][:800]
        d = [math.hypot(x - p.x, y - p.y) for x, y in inside] or [0.0]
        return np.array([p.x, p.y]), float(np.mean(d)), float(np.max(d))

    def landmark(self, name, city):
        muni = self.poly(city)
        if muni is None:
            return None
        area = muni.buffer(self.BUF)
        q = norm_landmark(name)
        if q == norm_landmark(city.removesuffix(" VILLAGE")):
            return None  # A municipality name is not a specific facility.
        qt = set(q.split())
        best = None
        for ln, raw, g in self.landmarks:
            if not g.intersects(area):
                continue
            lt = set(ln.split())
            specific = {"HELIPORT", "AIRPORT", "PARKING", "ENTRANCE", "STATION", "TERMINAL",
                        "SCHOOL", "CHURCH", "CEMETERY", "HOSPITAL"}
            if (lt & specific) - qt:
                continue  # A resort's heliport is not the resort itself.
            if qt < lt and lt - qt - GENERIC_WORDS:
                continue  # "Oneida Lake Beach East" is one place on "ONEIDA LAKE", not the lake.
            score = difflib.SequenceMatcher(None, q, ln).ratio()
            if qt and qt <= lt:
                score = max(score, 0.9)
            if score >= 0.85 and (best is None or score > best[0]):
                best = (score, raw, g)
        return best


def main():
    gc = Geocoder()
    df = pd.read_csv(ROOT / "output" / "oneida_911_records.csv", keep_default_na=False, low_memory=False,
                     usecols=["street", "city"])
    locs = df.groupby(["street", "city"]).size().rename("n").reset_index()
    rows = []
    for r in locs.itertuples():
        row = {"street": r.street, "city": r.city, "records": r.n, "latitude": None, "longitude": None,
               "precision": "none", "match_method": "", "matched_name": "", "street_length_m": None,
               "expected_error_m": None, "max_error_m": None, "n_pieces": None}
        muni = gc.poly(r.city) if r.city else None
        # Coordinate-only dispatches are preserved individually by attach_geocodes.py.
        # A (blank street, city) lookup must never stand in for a reported point.
        if r.street:
            hits = [gc.lookup(part, r.city) for part in r.street.split(" / ")]
            if len(hits) == 2:
                a, b = hits
                if a and b:
                    x = a["geom"].intersection(b["geom"])
                    if x.geom_type == "Point":
                        lat, lon = to_deg(x)
                        row.update(latitude=lat, longitude=lon, precision="intersection", match_method="intersection",
                                   matched_name=f"{a['matched']} / {b['matched']}")  # no error estimate for a crossing
            if row["precision"] == "none":
                for hit in hits:
                    if hit:
                        p, err, mx = gc.place_on(hit)
                        err = max(err, gc.MIN_EXPECTED_ERROR)
                        lat, lon = to_deg(Point(p))
                        row.update(latitude=lat, longitude=lon, precision=hit["precision"], match_method=hit["method"],
                                   matched_name=hit["matched"], street_length_m=round(hit["geom"].length),
                                   expected_error_m=None if hit["precision"] == "landmark" else round(err),
                                   max_error_m=None if hit["precision"] == "landmark" else round(max(mx, err)),
                                   n_pieces=hit.get("pieces") or n_pieces(hit["geom"]))
                        break
            if row["precision"] == "none" and muni is not None:
                lm = gc.landmark(r.street, r.city)
                if lm:
                    c = lm[2].representative_point() if lm[2].geom_type != "Point" else lm[2]
                    lat, lon = to_deg(c)
                    row.update(latitude=lat, longitude=lon, precision="landmark", match_method="landmark",
                               matched_name=lm[1])  # Facility geometry does not establish incident accuracy.
        if r.street and row["precision"] == "none" and muni is not None:
            p, err, mx = gc.municipality_point(r.city)
            lat, lon = to_deg(Point(p))
            row.update(latitude=lat, longitude=lon, precision="municipality", match_method="municipality",
                       expected_error_m=round(err), max_error_m=round(mx))
        rows.append(row)

    out = pd.DataFrame(rows)
    out.to_csv(ROOT / "geo" / "locations.csv", index=False)
    w = out.groupby("precision").records.sum()
    print("records by precision:\n" + (w / w.sum()).round(4).to_string())
    m = out[out.match_method != ""].groupby("match_method").records.sum()
    print("records by match method:\n" + m.to_string())


if __name__ == "__main__":
    main()
