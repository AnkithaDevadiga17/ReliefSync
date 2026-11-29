# Analytics, forecasting and datasets (Module 11)

## What is implemented
| Feature | Source of numbers | ML? |
|---|---|---|
| Shelter analysis | `shelters` (capacity, occupied_count, status) grouped by affected area | No |
| Inventory analysis | `resources` + `resource_allocations` | No |
| Impact (map detail) | latest `disaster_impact_statistics` report per area | No |
| Risk & area map | `locations` latitude/longitude, observed data above, stored `risk_predictions` rows | No |
| Resource-demand estimate | fixed per-person planning norms x latest population figure, compared with stock | **No - baseline rule, labelled as such** |

## Datasets used in this module
**None.** No Kaggle or web dataset was downloaded or used. All figures come from
your own MariaDB tables. The only external reference is the Sphere Handbook
minimum water figure (15 litres per person per day) used as a planning norm.
The other norms (ration kits, hygiene kits, blankets, tarpaulins) are
adjustable planning assumptions, not published standards.

## Why no trained model yet
The database holds roughly 9 allocations and 14 resources: no history of
requests, consumption or stock over time. A rainfall or flood dataset has no
relief-demand labels, so it cannot train a demand model. The risk rows in
`risk_predictions` are desk reviews (model_version `RS-DESK-REVIEW-2026`), and
the screen labels them that way.

## Datasets to download for the next (ML) phase
Check the licence and terms on each page before use. I have not downloaded or
verified any of them.

| Dataset | Where | Use |
|---|---|---|
| Flood Risk in India | Kaggle - search the title | Optional separate flood-risk model |
| Rainfall in India (1901-2015) | Kaggle - search the title | Supporting rainfall features |
| EM-DAT | https://www.emdat.be (free registration) | Historical disaster impacts |
| NASA IMERG | https://disc.gsfc.nasa.gov (free Earthdata login) | Satellite rainfall |
| GloFAS | Copernicus Climate Data Store / Emergency Management Service | River discharge |
| NLP with Disaster Tweets | Kaggle competition page | Optional text classification, not demand |
| Humanitarian aid distribution / relief logistics records | OCHA Humanitarian Data Exchange (https://data.humdata.org) and similar | **Only realistic source of demand labels** - look for quantities per area and date |

Before training: inspect columns, source, licence, coverage, missing values;
document preprocessing, the train/test split, metrics and limits. Any synthetic
data must be labelled "synthetic - testing only" and never used to claim
real-world accuracy.
