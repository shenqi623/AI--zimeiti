# Folio — local publishing desk

English Web workbench for Douyin, Toutiao / Micro Posts / Baijiahao, and WeChat Official Account drafts. Xiaohongshu is disabled and never shown.

## Quick start (Windows)

```bat
scripts\start-folio.bat
```

Opens `http://127.0.0.1:8787/`. Default `FOLIO_SAFE_MODE=1` blocks real publish / comment / live draft calls.

```bat
scripts\stop-folio.bat
```

Closing the browser does **not** cancel in-flight publisher jobs.

Install dashboard dependencies once before the first launch if `dashboard/web/node_modules` is missing: the start script builds the UI when `dist/` is absent. The workbench reads the same `publisher_store` ledger used by `python main.py status`.

## Development

```powershell
# API
$env:FOLIO_SAFE_MODE=1
python -m dashboard.api

# Web (mock data)
cd dashboard\web
$env:VITE_USE_MOCK=1
npm run dev
```

Production UI is built into `dashboard/web/dist` and served by the API on the same origin.

## Tests

```powershell
python -m pytest dashboard/api/tests -q
python -m pytest -q
```

## Known limits

- SAFE_MODE is on by default; turn off only when you intentionally accept live platform side effects.
- Douyin verify/retry live paths remain CLI-backed; Folio adapters stub them under SAFE_MODE.
- Calendar is read-only (no drag reschedule).
- Account connection checks often report Unknown when a channel has no probe.
- Historical Xiaohongshu rows stay in SQLite but are filtered from every Folio API response.
- Comment plans are display-only; opening Folio never sends comments.
