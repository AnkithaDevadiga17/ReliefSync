"""Build the impact-severity training CSV from a GLIDE export.

    python ml/make_glide_training_data.py glide_events_global.csv ml/data/GLIDE_impact_train.csv
    python ml/train_model.py --csv ml/data/GLIDE_impact_train.csv --target severe --name risk \
        --task classification --positive-label 1

Rows: events with valid coordinates, a valid month and some reported impact.
Target 'severe' = at least 50 reported deaths or 100,000 people affected.
"""
import sys
import pandas as pd

src, dst = sys.argv[1], sys.argv[2]
g = pd.read_csv(src, low_memory=False)
for c in ["killed", "injured", "homeless", "affected", "latitude", "longitude", "month"]:
    g[c] = pd.to_numeric(g[c], errors="coerce")
g = g[g.latitude.between(-90, 90) & g.longitude.between(-180, 180)
      & ~((g.latitude == 0) & (g.longitude == 0)) & g.month.between(1, 12)]
d = g[g[["killed", "injured", "homeless", "affected"]].fillna(0).sum(axis=1) > 0].copy()
d["severe"] = ((d.killed.fillna(0) >= 50) | (d.affected.fillna(0) >= 100000)).astype(int)
out = pd.DataFrame({"latitude": d.latitude, "longitude": d.longitude, "month": d.month})
for t in ["FL", "TC", "EQ", "ST", "DR", "FF", "LS", "EP", "HT", "CW"]:
    out["type_" + t] = (d.event == t).astype(int)
out["severe"] = d.severe
out.to_csv(dst, index=False)
print(len(out), "rows written")
