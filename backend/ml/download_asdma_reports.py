"""
Download ASDMA daily flood report PDFs (run this on YOUR computer, it needs internet).

    python ml/download_asdma_reports.py            # writes ./asdma/<year>_<mmdd>.pdf

Then zip the 'asdma' folder and attach it to the chat so the PDFs can be converted
into a real training CSV. Reports only exist for flood days; missing days are skipped.
Source: Assam State Disaster Management Authority (https://asdma.gov.in). Cite it.
"""
import datetime
import os
import urllib.request

os.makedirs("asdma", exist_ok=True)
found = 0
for year in (2023, 2024):
    day = datetime.date(year, 6, 1)
    while day <= datetime.date(year, 8, 31):
        name = f"Daily_Flood_Report_{day:%d.%m.%Y}.pdf"
        try:
            urllib.request.urlretrieve(f"https://asdma.gov.in/pdf/flood_report/{year}/{name}",
                                       f"asdma/{year}_{day:%m%d}.pdf")
            found += 1
            print("ok", name)
        except Exception:
            pass                      # no report that day
        day += datetime.timedelta(days=1)
print(found, "reports downloaded into ./asdma")
