import json
from pathlib import Path

def apply_seed(c):
    c.execute("CREATE TABLE options(key TEXT PRIMARY KEY, value TEXT)")
    c.executemany("INSERT INTO options VALUES(?,?)", [('recovery','1'),('news','1'),('offers','1'),('research','1'),
                  ('history','1'),('chat','1'),('audio','0'),('retention','18')])
    c.execute("CREATE TABLE prompts(id INTEGER PRIMARY KEY,day TEXT,stamp TEXT,prompt TEXT)")
    days = json.loads(Path(__file__).with_name('history.json').read_text())
    for day, prompts in days.items():
        # Only the day-group and entry counts come from the source.
        for idx, prompt in enumerate(prompts):
            minute = 902 - idx*43
            stamp = f"{(minute//60-1)%12+1}:{minute%60:02d} {'PM' if minute>=720 else 'AM'}"
            c.execute("INSERT INTO prompts(day,stamp,prompt) VALUES(?,?,?)",(day,stamp,prompt))
