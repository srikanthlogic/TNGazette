# TN Gazette Archiver — Code Quality & Robustness Plan

## Goal
Improve the maintainability, robustness, and testability of `tn_gazette_archiver.py` and its CI/CD pipeline without changing core scraping behavior.

## Decisions
- **Testing framework**: pytest (added to `requirements-dev.txt`)
- **Logging**: Python `logging` module with timestamps and levels
- **Error handling**: Graceful degradation — log errors and continue, never crash the whole run
- **CI**: Fix existing broken configs, add test step to workflow

## Out of Scope
- Refactoring the scraping logic itself (table parsing, URL construction)
- Changing the CSV output format or column names
- Fixing the `url_exists` inverted naming (cosmetic, not a correctness bug for `Deleted` column)
- Fixing the `WaybackMachineSaveAPI()` missing URL argument (would change archive behavior — flagged for user to confirm separately)
- Fixing the hardcoded `range(2008, 2023)` in FULL mode (would change data scope — flagged for user to confirm separately)

## Tasks

### 1. Add structured logging
**File**: `tn_gazette_archiver.py`
- Add `import logging` and configure a module-level logger with `logging.basicConfig` (format: `%(asctime)s [%(levelname)s] %(message)s`, level `INFO`)
- Add log statements at key points:
  - Script start/end with archive mode
  - Each year iteration start
  - Each URL fetch attempt (debug level)
  - Wayback archival progress (info level)
  - Error conditions (error level)

### 2. Add error handling to `table_to_dataframe`
**File**: `tn_gazette_archiver.py`
- Wrap `requests.get(url)` in try/except (`requests.RequestException`)
- On failure: log error, return empty DataFrame with expected columns
- Add timeout parameter to `requests.get` (e.g., `timeout=30`)

### 3. Add error handling to `url_exists`
**File**: `tn_gazette_archiver.py`
- Wrap `s.get(url, stream=True)` in try/except
- On failure: log error, return `True` (assume deleted/broken)
- Add timeout parameter to the request
- Reuse a module-level `requests.Session` instead of creating one per call

### 4. Add error handling to `wayback_archival`
**File**: `tn_gazette_archiver.py`
- Replace bare `except:` with specific exception types (`waybackpy.exceptions` and `requests.RequestException`)
- Log errors with the failing URL
- Continue processing remaining URLs on failure

### 5. Add error handling to `main` loop
**File**: `tn_gazette_archiver.py`
- Wrap each year's extraction in try/except
- On failure for a year: log error, skip that year, continue to next
- Wrap `pd.concat` calls to handle empty lists gracefully

### 6. Create `requirements-dev.txt`
**File**: `requirements-dev.txt` (new)
- Include all deps from `requirements.txt` plus `pytest>=7.0.0`
- Pin `lxml` and `datasette` versions for consistency

### 7. Add pytest tests
**File**: `tests/test_tn_gazette_archiver.py` (new directory + file)
- Test `url_exists` logic: mock `requests.Session.get` to return 200 → returns `False`; returns 404 → returns `True`; raises exception → returns `True` (graceful)
- Test `table_to_dataframe`: mock `requests.get` with sample HTML, verify DataFrame structure and `Link` column
- Test `extract_extraordinary_gazette`: mock `table_to_dataframe`, verify column names and date parsing
- Test `extract_gazatte_issue_dataframes`: verify column names
- Test `extract_gazette_dataframe`: verify column names
- Test `ArchiveMode` enum values

### 8. Fix `.gitignore`
**File**: `.gitignore`
- Add `__pycache__/`, `*.pyc`, `*.pyo`, `.pytest_cache/`, `venv/`, `data/*.csv`
- Keep existing `venv/` entry

### 9. Fix Dependabot config
**File**: `.github/dependabot.yml`
- Change `package-ecosystem: ""` to `package-ecosystem: "pip"`

### 10. Fix `main.yml` workflow
**File**: `.github/workflows/main.yml`
- Add `with` config to `git-auto-commit-action` (commit message, file patterns)
- Add a test step: install `requirements-dev.txt`, run `pytest`
- Add `--archive-mode current-year` explicitly to the run command for clarity

### 11. Update README
**File**: `README.md`
- Fix filename reference: `tn_gazette_extractor.py` → `tn_gazette_archiver.py`
- Add testing instructions (install dev deps, run pytest)
- Add note about logging output

## Validation
- Run `pytest tests/` locally — all tests pass
- Run `python tn_gazette_archiver.py --archive-mode current-year` (dry run not possible without network; verify no import errors and logging output appears)
- Verify `python -m py_compile tn_gazette_archiver.py` succeeds
- Verify `.github/dependabot.yml` is valid YAML with `pip` ecosystem

## Risks
- Adding timeouts to network requests may cause failures on slow responses — set generous timeout (30s)
- Mocking `requests.get` in tests requires `pytest-mock` or `unittest.mock` — use `unittest.mock` to avoid extra dependency
- Existing committed CSV files in `data/` will now be gitignored — they remain in git history, no data loss
