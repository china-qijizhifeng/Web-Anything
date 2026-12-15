from seeds import install_sections

def apply_seed(conn):
    install_sections(conn, 'wave2_b')
    from pathlib import Path
    import json
    data=json.loads((Path(__file__).parent/'detail.json').read_text())
    conn.execute('CREATE TABLE repo_index(item REFERENCES items(path), destination TEXT PRIMARY KEY, filename TEXT)')
    project='/deepseek-ai/DeepSeek-V4.1-Flash-1214'
    for path,name in data['files']:
        conn.execute('insert or ignore into repo_index values(?,?,?)',(project,path,name))
    for path,subject in data['discussions']:
        name=subject.splitlines()[0]
        conn.execute("""INSERT OR IGNORE INTO items(path,kind,title,description,owner,updated)
         values(?,'thread_entry',?,?,?,'')""",(path,name,subject,'deepseek-ai'))
