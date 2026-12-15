"""Restore image references at the positions retained by the sanitized Hub import."""
import json
import re
from html import escape
from pathlib import Path


def apply_seed(conn):
    data = json.loads(Path(__file__).with_name('illustrations.json').read_text())
    covers = data.pop('learn')
    conn.execute("CREATE TABLE course_covers(route TEXT PRIMARY KEY, image TEXT NOT NULL)")
    conn.executemany("INSERT INTO course_covers VALUES(?,?)", covers.items())
    texture = data.pop('topography')
    conn.execute("INSERT INTO partner_images VALUES('container-topography',?)", (texture,))
    for name, pictures in data.items():
        path, shell = conn.execute('SELECT route,shell FROM screens WHERE name=?', (name,)).fetchone()
        if name == 'docs_hub_containers':
            for image in pictures:
                shell = re.sub(r'<span (class="[^"]+" alt="The vLLM [^"]+")></span>',
                               r'<img src="' + image['src'] + r'" \1>', shell, count=1)
            conn.execute('UPDATE screens SET shell=? WHERE route=?', (shell, path))
            continue
        body = conn.execute('SELECT body FROM items WHERE path=?', (path,)).fetchone()[0]
        for image in pictures:
            src = image['src']
            width = ' width="' + escape(image['width']) + '"' if image['width'] else ''
            img = '<img src="' + src + '" alt="' + escape(image['alt']) + '"' + width + '>'
            if width:
                body, count = re.subn(r'<div align="center">\s*</div>',
                                      lambda m: '<div align="center">' + img + '</div>', body, count=1)
            else:
                body, count = re.subn(r'<span rel="nofollow"></span>',
                                      lambda m: '<a href="' + src + '">' + img + '</a>', body, count=1)
            if count != 1:
                raise ValueError('Missing illustration slot for ' + path)
        conn.execute('UPDATE items SET body=? WHERE path=?', (body, path))
