"""Chinese webinar catalog, first captured page in discovery order."""
import json
from pathlib import Path


def apply_seed(conn):
    conn.executescript("""
        CREATE TABLE webinars(slug TEXT PRIMARY KEY,title TEXT,description TEXT,tag TEXT,
            detail TEXT,body TEXT,cover TEXT,hero TEXT,fields TEXT,times TEXT,preview TEXT,width INTEGER);
        CREATE TABLE webinar_entries(slug TEXT PRIMARY KEY REFERENCES webinars(slug),
            session_time TEXT,created TEXT);
    """)
    for item in json.loads(Path(__file__).with_name("webinars.json").read_text()):
        conn.execute("INSERT INTO webinars VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                     tuple(json.dumps(v,ensure_ascii=False) if isinstance(v,list) else v
                           for v in (item[k] for k in ('slug','title','description','tag','detail',
                                                       'body','cover','hero','fields','times','preview','width'))))
    conn.execute("UPDATE academy_resources SET href='/zh-cn/webinars' WHERE href='/academy/webinars'")
    conn.execute("""UPDATE web_parts SET markup=replace(markup,
        'data-topic="网络研讨会" role="button" tabindex="0"', 'href="/zh-cn/webinars"')
        WHERE instr(markup,'data-topic="网络研讨会"')>0""")
