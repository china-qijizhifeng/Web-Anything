def apply_seed(c):
    c.execute("CREATE TABLE session_status(person INTEGER PRIMARY KEY, signed_in INTEGER NOT NULL, locale TEXT)")
    c.execute("INSERT INTO session_status VALUES(1,1,'en-US')")
