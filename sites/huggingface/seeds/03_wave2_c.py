from seeds import install_sections

def apply_seed(conn):
    install_sections(conn, 'wave2_c')
    from pathlib import Path
    import json
    data=json.loads((Path(__file__).parent/'detail.json').read_text())
    conn.execute('CREATE TABLE article_sections(item REFERENCES items(path), position INTEGER, element TEXT, content TEXT, PRIMARY KEY(item,position))')
    for pos,(tag,text) in enumerate(data['article']):
        conn.execute('insert into article_sections values(?,?,?,?)',('/blog/ibm-research/programmatic-inference',pos,tag,text))
