"""
Generate a SYNTHETIC resource-demand dataset for testing the demand model pipeline.

    python ml/make_synthetic_demand.py            # writes ml/data/SYNTHETIC_demand.csv

Every row is invented: demand multiplier = demand relative to a base rate (the planning norms
used by the baseline estimate) x factors for disaster type, severity, share of people
displaced and days since the event started, plus random variation.  A model trained on
this only re-learns that formula.  It proves the pipeline works; it does NOT show
what real relief demand looks like.  Replace it with real records (for example parsed
ASDMA daily flood reports) as soon as you have them.
"""
import csv
import math
import random
from pathlib import Path

SEED = 7
ROWS_PER_RESOURCE = 2000
OUT = Path(__file__).resolve().parent / "data" / "SYNTHETIC_demand.csv"

# per person per day (same norms as the baseline estimate, household of 5)
BASE = {"water": 15.0, "food": 1 / 5 / 7, "hygiene": 1 / 5 / 30}
DISASTER = {"flood": 1.00, "cyclone": 0.90, "landslide": 0.80, "earthquake": 1.10}
SEVERITY = {1: 0.80, 2: 0.90, 3: 1.00, 4: 1.15}


def main():
    rnd = random.Random(SEED)
    cols = ["res_water", "res_food", "res_hygiene", "dis_flood", "dis_cyclone",
            "dis_landslide", "dis_earthquake", "severity", "displaced_share",
            "day_of_response", "demand_multiplier"]
    OUT.parent.mkdir(exist_ok=True)
    with OUT.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for res, base in BASE.items():
            for _ in range(ROWS_PER_RESOURCE):
                dis = rnd.choice(list(DISASTER))
                sev = rnd.choice(list(SEVERITY))
                share = round(rnd.uniform(0.05, 1.0), 3)
                day = rnd.randint(1, 30)
                ramp = 1 - 0.3 * math.exp(-(day - 1) / 2)          # supply scales up over first days
                value = base * DISASTER[dis] * SEVERITY[sev] * (0.8 + 0.4 * share) * ramp
                value *= rnd.lognormvariate(0, 0.10)               # ~10 % random variation
                multiplier = value / base                          # demand relative to the planning norm
                w.writerow([int(res == "water"), int(res == "food"), int(res == "hygiene"),
                            int(dis == "flood"), int(dis == "cyclone"), int(dis == "landslide"),
                            int(dis == "earthquake"), sev, share, day, round(multiplier, 5)])
    print("wrote", OUT)


if __name__ == "__main__":
    main()
