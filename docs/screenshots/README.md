# Screenshots

Drop your screenshots into this folder with these filenames so they appear in the main README:

- `start.png` — start page of a new installation without data (`tools/readme_screenshots.py --empty`)
- `dashboard.png` — main dashboard with KPI cards, charts, and live vehicle widget
- `dashboard-dark.png` — dashboard in dark mode
- `input.png` — new charge form with Start/Stop buttons
- `history.png` — charge history with filters
- `settings.png` — settings page (or just the Vehicle API section)
- `export-import.png` — Settings > Database: charge export and the import preview of an edited file
- `data-act-import.png` — the XPENG data export import page with the preview of detected charges and trips
- `xpeng-connect.png` — the "Add XPENG" assistant with the live sign-in window of the optional helper
- `leapmotor-mate.png` — car wizard: the Leapmotor Mate connect step and the connection test
- `discounts.png` — the discounts page: savings, open and expired vouchers, points account
- `report.png` — first page of the generated PDF report

Recommended size: 1200-1600 px wide. PNG or JPG.

To renew the screenshots of the main views from the demo data set (no real
data, map tiles left out so no real place names show):

    EV_DATA_DIR=/tmp/ev-demo python tools/seed_demo.py
    EV_DATA_DIR=/tmp/ev-demo python tools/readme_screenshots.py

The views that need a special state (data-export preview, export/import
preview, XPENG assistant, Leapmotor Mate step, vehicle extras) are taken by hand.
