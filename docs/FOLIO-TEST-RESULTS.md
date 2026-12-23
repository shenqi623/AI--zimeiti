# Folio Phase 3 — test results

Date: 2026-12-15

## Commands

```powershell
python -m pytest dashboard/api/tests -q
python -m pytest tests/test_recovery.py -q
```

## Results

| Suite | Result |
|-------|--------|
| `dashboard/api/tests` | 10 passed |
| `tests/test_recovery.py` | 20 passed |

Covered: XHS exclusion, Chinese title passthrough, SAFE_MODE, preview token invalidation, 72h wait boundary, WeChat partial success simulation, resolve confirmation gate, settings round-trip, ~1000-row filter under 300ms.

## Manual UI check

- `scripts\start-folio.bat` → `http://127.0.0.1:8787/`
- Screenshots in `docs/folio-screenshots/`
- Platform filter options do not include Xiaohongshu
