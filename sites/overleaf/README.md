# Overleaf

Run from this directory with the Web-Anything virtual environment.

```sh
PORT=5212 python3 app.py
```

Open `http://127.0.0.1:5212/project` or `/project/sample-paper`. Flask binds to loopback. The UI uses the local Noto Sans and DM Mono fonts, CodeMirror 5.65.16, KaTeX 0.16.22 and SVGs. PDF export and the browser tests use the environment's preinstalled Playwright Chromium. No network installation is performed at startup.

## Data and verification

- `db.py` builds the deterministic seed. Run `python3 db.py` to regenerate it. The running workspace uses `instance/app.db`. GET and POST on `/_reset` replace that file with the seed and discard workspace edits.
- `python3 verify_workflows.py` starts an isolated server with a temporary database, runs browser interactions and checks the resulting rows, archived files, PDF signature, integrity and reset bytes.
- `probes.json` contains the Playwright mutation probes for the coupled pipeline. Run these against a clean disposable instance. The catalog endpoint is `/gallery?q=...` backed by `templates.name`.
- The fictional account and project data are generated from `auth_profile.json` and `db.py`. The source workspace's private documents and authentication state are excluded. Public category metadata, template titles, product copy, fonts, branding, navigation glyphs and category illustrations come from the supplied export. Additional controls use Phosphor 2.1.1. The fourteen captured template detail pages use the corresponding public LaTeX sources and published PDF files. Contact fields and identifying example data are sanitized. Links to external services in the PDF files are removed. TeX commands in the source viewer are plain text. Other gallery entries are bounded to the available catalog and local teaching examples.

For projects created from those fourteen templates, an exact match to the original local file set uses the published PDF and rendered pages. The check covers the root file, source text and both accompanying files. Changes to these inputs switch the next compile to the local renderer. Reverting to the original files restores the published version. The download uses the same compiled snapshot as the preview. The repository contains the document assets, so no additional PDF libraries are required at runtime.

## Scope

The compiler parses selected LaTeX environments and commands, expands project inputs and resolves bibliography keys. KaTeX handles math. The browser renders paginated HTML and exports A4 PDF. It does not run arbitrary TeX packages, scripts or external tools on submitted sources. Code is the editable view. Visual displays the typeset output.

The account represents one workspace. Sharing stores member roles and revocable view/edit links. No invitation mail, simultaneous editing service, external account connection, payment, or sales submission is performed. Public guides and product pages use selected content from the capture.
