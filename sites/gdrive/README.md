# Drive

Run from `sites/gdrive` with a Python environment containing Flask.

```sh
PORT=5214 python -B app.py
```

Open `http://127.0.0.1:5214/`. The server listens on loopback. Python 3.11+ and Flask are needed for the app. Playwright with Chromium is used only for tests. No package downloads or Google account are needed at runtime.

## State and scope

The workspace opens as Alex Morgan. All folders, people, files and activity are fictional. Sharing records permissions for this workspace and sends no email. The account meter combines a fixed non-file allocation with the current bytes of owned content, including items in trash until permanent deletion. Each upload request has a 64 MiB limit. PDF and image rotation and notes are stored separately from the original download. Docs export as HTML, Sheets as CSV and presentations as JSON. The spreadsheet supports A–Z columns, arithmetic, cell references and rectangular SUM, MIN, MAX and AVERAGE ranges.

The captured Drive workspace opens at `/drive/my-drive`. The default start page is Home. The account chooser, Google One pages, Gemini activity controls, policy and captured help articles use local routes. Sign out blocks file, media and workspace access until reset. Uncaptured external references are limited to related local material or a Help Center search. Google sign-in, billing, outbound invitations, cloud synchronization, real-time collaboration and unrelated Google properties are outside this build.

## Reproducibility

- `db.py` rebuilds the deterministic baseline in `instance_seed/seed.db` from the ordered seeds, public content sections and the two sample files. The equivalent explicit entry point is `python -B tools/build_seed.py`. First launch creates a missing runtime database.
- `GET /_health` reports service identity. Either HTTP method GET or POST on `/_reset` **discards all runtime changes** by replacing the database with a byte copy of the baseline.
- `python -B verify.py` runs browser workflows on a temporary database, verifies mutations and reset, and writes `gdrive_smoke.json` unless `DRIVE_REPORT` selects another path.
- Set `REPORT_DIR` to an existing output directory outside the candidate. Both repository gates below write to the running workspace. Use a clean, disposable instance. Start the application first for the second gate. Its bare CLI lacks a live HTTP endpoint, probes and a database, so those checks are skipped unless the corresponding flags are supplied.

```sh
python -B ../../tools/coupled-pipeline/preflight_browser.py "$PWD" "$REPORT_DIR/preflight_gdrive.json" --all-routes
python -B ../../tools/coupled-pipeline/anti_laziness_gate.py \
  --site-dir "$PWD" --base-url http://127.0.0.1:5214 --db-path instance/app.db \
  --table items --title-column name --search-path '/drive/search?location=all' --query-param q \
  --routes '/,/drive/my-drive,/drive/shared-with-me,/drive/recent,/drive/starred,/drive/quota,/drive/trash,/drive/spam,/drive/computers,/drive/settings,/drive/folders/1,/drive/file/4,/drive/file/5,/drive/file/6,/drive/file/7,/drive/file/8' \
  --probes probes.json --json-out "$REPORT_DIR/gdrive_anti.json"
```

## Assets

The Drive mark, side app icons and fonts are from the supplied browser export. The icon sheet combines cleaned vector paths from the Drive routes with hand-authored editor controls. No captured pages or screenshots are served. PDF.js 4.10.38 and its standard fonts are vendored under `static/pdf` with their licenses.

The public section and asset indexes are in `seeds/`. The application does not need access to the original browser export. `coverage-manifest.json` identifies template families and query variants. All timestamps use the baseline configured in `site_config.json`.
