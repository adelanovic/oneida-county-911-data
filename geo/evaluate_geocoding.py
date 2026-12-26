"""Compare point-placement methods using intersections inferred from reported street names.

A call logged at "A / B" happened where A crosses B. Taking that crossing as the true location of a call on
street A (and on street B), we ask each method to place "street A in this town" without knowing B, and measure
the distance to the crossing. These crossings use the same TIGER geometry as the geocoder; they are not
independent incident ground truth. Intersection calls are not a random sample of calls on a street (they sit at
corners, not mid-block), so read the numbers as a comparison between methods rather than an absolute error.
A few busy crossings dominate the call-weighted figures, so each distinct crossing is also counted once. There are
far too few crossings to validate accuracy either way. Streets are matched as in geocode.py (county CAD, then TIGER).

Also prints the fuzzy and landmark matches from geo/locations.csv for manual review.
"""
from pathlib import Path

import numpy as np
import pandas as pd
from shapely.geometry import Point

import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from geocode import Geocoder  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def main():
    gc = Geocoder()
    df = pd.read_csv(ROOT / "output" / "oneida_911_records.csv", keep_default_na=False, low_memory=False,
                     usecols=["street", "city"])
    inter = df[df.street.str.contains(" / ", regex=False)].groupby(["street", "city"]).size().rename("n").reset_index()

    rows = []
    for r in inter.itertuples():
        names = r.street.split(" / ")
        if len(names) != 2:
            continue
        a, b = [gc.lookup(name, r.city) for name in names]
        if not (a and b) or a["precision"] != "street" or b["precision"] != "street":
            continue
        x = a["geom"].intersection(b["geom"])
        if x.geom_type != "Point":
            continue
        truth = np.array([x.x, x.y])
        town = gc.municipality_point(r.city)[0]
        for hit in (a, b):
            res = {"street": hit["matched"], "city": r.city, "n": r.n, "crossing": (round(x.x), round(x.y)), "length_m": hit["geom"].length,
                   "town_center": np.linalg.norm(town - truth)}
            for m in ("midpoint", "uniform", "address"):
                p = gc.place_on(hit, m)[0]
                res[m] = np.linalg.norm(np.asarray(p) - truth)
            rows.append(res)
    ev = pd.DataFrame(rows)
    # The same crossing can be reported in either street order.
    once = ev.groupby(["crossing", "city", "street"], as_index=False).agg({**dict.fromkeys(ev.columns[4:], "first"), "n": "sum"})
    crossings = ev.crossing.nunique()
    print(f"test cases: {crossings} distinct crossings ({len(once)} street placements) from {ev.n.sum() // 2} intersection calls; "
          f"the busiest crossing has {ev.groupby('crossing').n.sum().max() // 2} of them\n")
    print(f"Comparison only: {crossings} crossings are too few to validate accuracy. They are inferred from road geometry, "
          "not independent incident ground truth or a representative sample.\n")
    methods = ["town_center", "midpoint", "uniform", "address"]

    def table(weights):
        def wq(col, q):
            order = once[col].argsort()
            c = weights.iloc[order].cumsum() / weights.sum()
            return once[col].iloc[order].iloc[int(np.searchsorted(c, q - 1e-9))]

        return pd.DataFrame({m: {"median_m": wq(m, .5), "mean_m": np.average(once[m], weights=weights),
                                 "p80_m": wq(m, .8), "within_500m": np.average(once[m] <= 500, weights=weights)}
                             for m in methods}).T.round(2).to_string()

    print("unweighted error by method, each street at each crossing counted once:\n" + table(pd.Series(1, once.index)))
    print("\ncall-weighted error by method:\n" + table(once.n))
    print("call-weighted means by street length:")
    for lo, hi in [(0, 1000), (1000, 3000), (3000, 1e9)]:
        s = once[(once.length_m >= lo) & (once.length_m < hi)]
        if len(s):
            print(f"  streets {lo/1000:.0f}-{hi/1000:.0f} km: n={len(s)}  " +
                  "  ".join(f"{m} {np.average(s[m], weights=s.n):.0f} m" for m in methods))
    better, worse = once.address < once.midpoint - 1, once.midpoint < once.address - 1
    print(f"address beats midpoint on {better.sum()} of {len(once)} placements and loses on {worse.sum()}; "
          f"call-weighted, {once.n[better].sum()} and {once.n[worse].sum()} (two street placements per intersection dispatch)")

    loc = pd.read_csv(ROOT / "geo" / "locations.csv", keep_default_na=False)
    for meth in ("fuzzy", "landmark", "alias"):
        s = loc[loc.match_method == meth].sort_values("records", ascending=False)
        print(f"\n{meth} matches ({len(s)} places, {s.records.astype(int).sum()} records), top 30:")
        print(s.head(30)[["street", "city", "matched_name", "records"]].to_string(index=False))


if __name__ == "__main__":
    main()
