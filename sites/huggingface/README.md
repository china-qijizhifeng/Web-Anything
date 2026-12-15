# Hugging Face Hub

Run from this directory with the repository virtual environment.

```sh
PORT=5211 ../../.venv/bin/python app.py
```

Open `http://127.0.0.1:5211/`. The Flask app uses the Python standard library, Flask and its dependencies. It runs as a single process with one shared account, `demo-user`. The site and its state are intended for a loopback connection. No account credentials are needed.

## Data and reset

- `catalog.json.gz` contains the public records, localized card fragments and sample rows. `design.json` contains public icons, facet labels and Space ordering. `provenance.json` lists source document hashes.
- `../../.venv/bin/python db.py` rebuilds the immutable seed from these inputs. The server also builds the seed if missing. The runtime is created from the seed on first launch.
- Both GET and POST on `/_reset` discard all user changes and atomically replace `instance/app.db` with `instance_seed/seed.db`. The response includes the new SHA-256 digest. `/_health` is read-only.
- To re-extract the public catalog from the original export, run `../../.venv/bin/python extract.py /path/to/authorized-browser-export` with lxml available, then rebuild the seed. Extraction is unnecessary during normal operation.

## Scope

The home feed uses public activity and the virtual account. Directory headline totals reproduce the capture. Filtering and search operate on the packaged subset. Spaces of the week overlap the ranked list. Raw snapshot pages, private repositories and session state are excluded.

The model and dataset cards use public descriptions, tags and captured card sections where available. Repositories without full cards display their available metadata and loading examples. Repository files are reconstructed from public evidence. The bundle omits upstream revision history, gated data and model binaries. Edits in owned repositories create real file revisions.

UltraTerminal has 30 captured rows. Google PLE exposes 24 leaderboard entries. Other datasets without public rows display their catalog metadata. An owned dataset can be populated by editing `data/train.jsonl` in Files and versions.

Spaces offer offline previews including vector designs, model ranking and text statistics. Model prompts search the card. These tools do not perform remote inference, host third-party runtimes or send subscriptions or messages outside the site.

## Verification

`../../.venv/bin/python verify.py` runs Playwright against an isolated temporary copy. It exercises the browser workflows, checks database state, tests both reset methods and verifies mobile widths. The script needs Playwright and its Chromium installation. It leaves the working database alone.

The coupled pipeline can use `probes.json` with a running, freshly reset instance. The live gate modifies that instance. Reset it after testing.

