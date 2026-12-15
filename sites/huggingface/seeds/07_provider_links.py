"""Preserve the provider selected on an inference offer, including model references."""
import json
from html import escape
from urllib.parse import urlencode


def apply_seed(conn):
    rows = conn.execute("""
        SELECT section, position, entity, fields
        FROM panel_rows
        WHERE screen='inference_models' AND entity<>''
        ORDER BY section, position
    """).fetchall()
    for section, position, model, fields in rows:
        values = json.loads(fields)
        # The model permalink before the copy button stays unchanged. The offer
        # after that button is followed by the provider's profile and Hub slug.
        offer = values.index('Copy to clipboard') + 1
        if values[offer] != model:
            continue
        provider = values[offer + 2]
        query = urlencode({'inference_api': 'true', 'inference_provider': provider})
        values[offer] = escape(f'{model}?{query}')
        conn.execute("""
            UPDATE panel_rows SET fields=?
            WHERE screen='inference_models' AND section=? AND position=?
        """, (json.dumps(values, ensure_ascii=False), section, position))
