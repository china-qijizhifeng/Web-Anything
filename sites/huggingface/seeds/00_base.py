from seeds import catalog, install_sections

def apply_seed(conn):
    data = catalog()
    conn.executescript("""
    CREATE TABLE screens(route TEXT PRIMARY KEY, name TEXT UNIQUE, shell TEXT, label TEXT);
    CREATE TABLE row_templates(key TEXT PRIMARY KEY, markup TEXT);
    CREATE TABLE panel_rows(screen TEXT REFERENCES screens(name), section INTEGER, position INTEGER,
      entity TEXT, layout TEXT REFERENCES row_templates(key), fields TEXT, searchable TEXT,
      PRIMARY KEY(screen,section,position));
    CREATE INDEX panel_entity ON panel_rows(entity);
    CREATE TABLE sources(key TEXT PRIMARY KEY, label TEXT, citation TEXT, origin TEXT);
    CREATE TABLE messages(id INTEGER PRIMARY KEY, origin TEXT, actor TEXT, body TEXT, model TEXT);
    CREATE TABLE requests(id INTEGER PRIMARY KEY, category TEXT, actor TEXT, detail TEXT);
    """)
    conn.executemany("INSERT INTO row_templates VALUES (?,?)", data['templates'].items())
    conn.executemany("INSERT INTO sources VALUES (?,?,?,?)", ((k,*r) for k,r in data['references'].items()))
    conn.executemany("INSERT INTO items(path,kind,title,description,image,owner,likes,updated) VALUES (?,?,?,?,?,?,?,'')",data['entities'])
    install_sections(conn,'base')
    for path, tags in data['tags'].items():
        for tag in tags:
            field,sep,value=tag.partition(':')
            if not sep:
                field,value=('language' if len(tag)==2 else 'other'),tag
            if field in ('language','library','other','task_categories','format','modality'):
                conn.execute('insert or ignore into facets values(?,?,?)',(path,field,value))
