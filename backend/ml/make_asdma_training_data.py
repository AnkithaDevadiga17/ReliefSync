"""Build ml/data/ASDMA_relief_train.csv from real ASDMA (Assam) daily flood reports.

Source rows: data/ASDMA_assam_relief_district_day_2023_2024.csv (8 reports, 2023-2024, tables
transcribed from the ASDMA PDFs and checked against each report's Total rows).
One training row = one district on one report date with rice distributed.
Target: log10 of rice distributed (kg).  Inputs: people affected, people in relief camps,
relief camps/centres open (all log10(1+x)).
Run:  python ml/make_asdma_training_data.py
"""
import numpy as np, pandas as pd
from pathlib import Path
here = Path(__file__).resolve().parent / "data"
d = pd.read_csv(here / "ASDMA_assam_relief_district_day_2023_2024.csv")
d = d[(d.rice_quintal > 0) & (d.suspect_source_anomaly == 0) & (d.people_affected > 0)].copy()
out = pd.DataFrame({
    "log10_people_affected": np.log10(1 + d.people_affected),
    "log10_people_in_camps": np.log10(1 + d.people_in_camps),
    "log10_relief_centres": np.log10(1 + d.camps_and_centres),
    "log10_rice_kg": np.log10(d.rice_quintal * 100),
})
out.to_csv(here / "ASDMA_relief_train.csv", index=False)
print(len(out), "training rows")
# observed ration ratios, used by the app to turn rice into dal / salt / oil
r = d[d.rice_quintal > 0]
print("dal/rice", round((r.dal_quintal / r.rice_quintal).median(), 3),
      "salt/rice", round((r.salt_quintal / r.rice_quintal).median(), 3),
      "oil_l_per_quintal_rice", round((r.mustard_oil_litre / r.rice_quintal).median(), 2),
      "median rice kg per affected person", round((r.rice_quintal * 100 / r.people_affected).median(), 2))
