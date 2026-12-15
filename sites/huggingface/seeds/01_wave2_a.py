from seeds import install_sections

def apply_seed(conn):
    install_sections(conn, 'wave2_a')
    # Isolated, invented owner content. Nothing from the upstream private repository.
    from db import populate_files, USER
    path = '/datasets/' + USER + '/research-data'
    description = 'Research notes and evaluation records. Each record contains a topic and a split.'
    conn.execute("INSERT INTO items(path,kind,title,owner,description,updated,private,size) VALUES(?,?,?,?,?,?,1,2)",
                 (path,'dataset',path[10:],USER,description,'2026-12-01'))
    conn.executemany('INSERT INTO samples VALUES(?,?,?)', [
        (path,0,'{"topic":"classification","split":"train"}'),
        (path,1,'{"topic":"summarization","split":"test"}')])
    populate_files(conn,path,'dataset','Research data',description,{'split':'train'})
