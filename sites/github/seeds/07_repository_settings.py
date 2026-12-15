"""Keep earlier examples addressable without inserting them in empty captured lists."""

def apply_seed(conn):
    conn.executescript("""
        CREATE TABLE historical_threads(thread INTEGER PRIMARY KEY REFERENCES threads);
        INSERT INTO historical_threads
        SELECT t.id FROM threads t JOIN repos r ON t.repo=r.id
        WHERE r.owner='china-qijizhifeng' AND r.name='NexGarden';
        CREATE TABLE repository_trash(repo INTEGER PRIMARY KEY REFERENCES repos);
        CREATE VIEW current_repos AS SELECT * FROM repos WHERE id NOT IN (SELECT repo FROM repository_trash);
        CREATE TABLE milestones(
            id INTEGER PRIMARY KEY, repo INTEGER NOT NULL REFERENCES repos, title TEXT NOT NULL,
            state TEXT NOT NULL DEFAULT 'open', UNIQUE(repo,title)
        );
        CREATE TABLE ticket_milestones(
            thread INTEGER PRIMARY KEY REFERENCES threads, milestone INTEGER NOT NULL REFERENCES milestones
        );
    """)
    # Preserve old development examples separately from displayed discussion data.
    conn.executescript("""
        CREATE TABLE sample_comments AS
        SELECT c.* FROM comments c JOIN threads t ON t.id=c.thread JOIN repos r ON r.id=t.repo
        WHERE r.owner IN ('china-qijizhifeng','sxy1499894281','octomori')
          AND c.body IN (SELECT body FROM comments GROUP BY body HAVING COUNT(DISTINCT thread)>=8);
        DELETE FROM comments WHERE id IN (SELECT id FROM sample_comments);
        CREATE TABLE repository_stats(repo INTEGER PRIMARY KEY REFERENCES repos,
            stars INTEGER, forks INTEGER, watchers INTEGER, starred INTEGER);
        INSERT INTO repository_stats
        SELECT id,stars,forks,watchers,EXISTS(SELECT 1 FROM subscriptions WHERE repo=r.id AND kind='star')
        FROM repos r WHERE visibility='Private' AND owner IN ('china-qijizhifeng','octomori','sxy1499894281');
        UPDATE repos SET stars=CASE name WHEN 'Digital-Society-World' THEN 2 ELSE 0 END,
            forks=CASE name WHEN 'Digital-Society-World' THEN 1 ELSE 0 END,
            watchers=0 WHERE id IN (SELECT repo FROM repository_stats);
        DELETE FROM subscriptions WHERE kind='star' AND repo IN (SELECT repo FROM repository_stats);
    """)
