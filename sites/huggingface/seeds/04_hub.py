"""Public task taxonomy and paper announcement references from the Hub."""
import json
from pathlib import Path

def apply_seed(conn):
    data = json.loads(Path(__file__).with_name("hub_filters.json").read_text())
    conn.executescript("""
        CREATE TABLE model_tasks(category TEXT,slug TEXT PRIMARY KEY,label TEXT,icon TEXT);
        CREATE TABLE announcements(item TEXT PRIMARY KEY REFERENCES items(path),posted TEXT,
                                   seen INTEGER NOT NULL DEFAULT 1);
    """)
    conn.executemany("INSERT INTO model_tasks VALUES(?,?,?,?)", data["tasks"])
    conn.executemany("INSERT INTO announcements(item,posted) VALUES(?,?)", data["notices"])
    import re
    media = json.loads(Path(__file__).with_name("hub_media.json").read_text())
    assets = iter(media["logos"])
    for name in ("endpoints","pro","new","new_dataset","new_space"):
        shell = conn.execute("SELECT shell FROM screens WHERE name=?", (name,)).fetchone()[0]
        if name=="endpoints":
            shell=re.sub(r'<image ',lambda m:'<image href="'+next(assets)+'" ',shell)
        elif name=="pro":
            slot='relative flex items-center justify-center overflow-hidden bg-white">'
            shell=shell.replace(slot,slot+'<img src="'+media["poster"]+'" alt="Spaces" class="inset-y-0 right-0 h-full w-full object-cover">',1)
        else:
            # Keep the captured license choices in the native form when JavaScript is unavailable.
            shell=re.sub(r'<input[^>]+id="license"[^>]*>\s*<datalist[^>]*>(.*?)</datalist>',
                r'<select name="license" class="form-input" id="license"><option value="">License</option>\1</select>',shell,flags=re.S)
        conn.execute("UPDATE screens SET shell=? WHERE name=?", (shell,name))
    for path,body in conn.execute("SELECT path,body FROM items WHERE body LIKE '%data-command%'").fetchall():
        def code_fragment(match):
            if match[1]:return match[0]
            return re.sub(r' (?:title="Copy code"|role="button"|tabindex="0"|data-command="copy")','',match[0])
        body=re.sub(r'(<pre\b[^>]*>\s*)?<code\b[^>]*>',code_fragment,body)
        conn.execute("UPDATE items SET body=? WHERE path=?", (body,path))
    images=media['public_images']
    shell=conn.execute("SELECT shell FROM screens WHERE name='pro'").fetchone()[0]
    shell=shell.replace('<image id="ho-i"', '<image href="'+images['pcuenq']+'" id="ho-i"')
    for label,url in images.items():
        shell=re.sub(r'<span alt="'+re.escape(label)+r'"([^>]*)></span>',
            lambda m:'<img alt="'+label+'" src="'+url+'"'+m[1]+'>',shell)
    conn.execute("UPDATE screens SET shell=? WHERE name='pro'", (shell,))
    conn.execute("CREATE TABLE partner_images(label TEXT PRIMARY KEY, src TEXT)")
    conn.executemany("INSERT INTO partner_images VALUES (?,?)", ((k,images[k]) for k in ['Phamily','Waymark']))
