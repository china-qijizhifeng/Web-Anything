"""Declare known entry URLs while keeping dynamic handlers for newly created objects."""
from pathlib import Path
import json
from urllib.parse import urlsplit


def install(app, get_conn):
    manifest = Path(__file__).resolve().parents[1] / 'route_map.json'
    routes = json.loads(manifest.read_text())
    paths = sorted({urlsplit(url).path for url in routes.values()})
    adapter = app.url_map.bind('localhost')
    for path in paths:
        rule, values = adapter.match(path, method='GET', return_rule=True)
        if not rule.arguments:
            continue
        # Reuse the original handler, including form methods and ownership checks.
        methods = rule.methods.intersection({'GET','POST'})
        app.add_url_rule(path, 'entry:' + path, app.view_functions[rule.endpoint],
                         defaults=values, methods=methods)
