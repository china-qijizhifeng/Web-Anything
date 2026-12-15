import json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
PROFILE=json.loads((ROOT/"auth_profile.json").read_text())

def apply_seed(c):
    c.executemany(
        "INSERT INTO people VALUES(?,?,?,?)",
        [
            (1, PROFILE["display_name"], PROFILE["email"], "#008c95"),
            (2, "Mia Chen", "mia@example.org", "#08783f"),
            (3, "Sam Rivera", "sam@example.org", "#7852bd"),
            (4, "Jules Reed", "jules@example.org", "#bd1766"),
        ],
    )
    
    def add(
        name,
        kind,
        day,
        body="",
        parent=None,
        owner=1,
        star=0,
        state="live",
        media=None,
        mime=None,
        opened=True,
        source="Drive",
    ):
        stamp = "2026-" + day + " 10:20:00"
        i = c.execute(
            """INSERT INTO items(name,kind,parent,owner,created,modified,opened,starred,state,source)
                       VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (
                name,
                kind,
                parent,
                owner,
                stamp,
                stamp,
                stamp if opened else None,
                star,
                state,
                source,
            ),
        ).lastrowid
        if kind != "folder":
            c.execute(
                "INSERT INTO contents(item,body,media,mime) VALUES(?,?,?,?)",
                (i, json.dumps(body) if isinstance(body, list) else body, media, mime),
            )
        c.execute(
            "INSERT INTO activity(item,actor,event,stamp) VALUES(?,?,?,?)",
            (i, owner, "created " + name, stamp),
        )
        if owner != 1:
            c.execute("INSERT INTO permissions VALUES(?,1,'Editor')", (i,))
            c.execute(
                "INSERT INTO activity(item,actor,event,stamp) VALUES(?,?,?,?)",
                (i, owner, "shared this item with you", stamp),
            )
        return i
    
    lab = add("Open Source Lab", "folder", "08-12")
    brand = add("Studio assets", "folder", "07-13")
    sub = add("Benchmarks", "folder", "06-08", parent=lab)
    brief = add(
        "Field guide to vector search",
        "doc",
        "11-24",
        "<h1>Field guide to vector search</h1><p><b>Engineering notes &nbsp; / &nbsp; Search infrastructure</b></p><p>How do we find a relevant paragraph when the query and the answer share no keywords? Start with an exact search over a small collection. It gives us a reference ranking before we introduce an approximate index.</p><h2>01 &nbsp; Build the baseline</h2><p>Split each article at section boundaries. Keep the heading with each passage and store the source path alongside its embedding. Normalize both passages and queries to unit length so the inner product equals cosine similarity.</p><h2>02 &nbsp; Evaluate the index</h2><p>Compare the nearest ten passages against the exact ranking. Track the fraction recovered for each query and report the slowest five percent of requests separately.</p><ul><li>Freeze the corpus and save the query set.</li><li>Warm the index before measuring response times.</li><li>Review missed matches with the editorial team.</li></ul><h2>Next review</h2><p>Inspect failures on short queries and abbreviations before increasing the graph search budget.</p>",
        star=1,
    )
    add(
        "Inference cost planner",
        "sheet",
        "11-21",
        [
            ["Service", "GPU hours", "Rate ($/h)", "Cost ($)", "Region", "Owner"],
            ["Embeddings", "120", "1.5", "=B2*C2", "Central", "Mia"],
            ["Reranking", "48", "2.5", "=B3*C3", "West", "Alex"],
            ["Generation", "320", "3.2", "=B4*C4", "Central", "Sam"],
            ["Batch jobs", "60", "1.2", "=B5*C5", "East", "Alex"],
            ["Total", "=SUM(B2:B5)", "", "=SUM(D2:D5)"],
        ],
    )
    add(
        "Open data review · Fall",
        "slide",
        "11-19",
        [
            ["Open data review", "Fall assembly   /   Community research", "blue"],
            [
                "What changed?",
                "18 new city archives\n42 contributors across 6 time zones\n3 releases since the summer review",
                "green",
            ],
            [
                "Mapping the gaps",
                "Most missing records come from two regions. Prioritize field verification before expanding coverage.",
                "sand",
            ],
            [
                "Next quarter",
                "Publish the data dictionary.\nSchedule a maintainer workshop.\nInvite partner teams to audit the release.",
                "blue",
            ],
        ],
        owner=2,
    )
    add(
        "Stream processing primer.pdf",
        "pdf",
        "11-18",
        media=(ROOT / "samples/primer.pdf").read_bytes(),
        mime="application/pdf",
        owner=3,
        star=1,
    )
    add(
        "Coastal observations.png",
        "image",
        "11-12",
        parent=brand,
        media=(ROOT / "samples/coast.png").read_bytes(),
        mime="image/png",
    )
    add(
        "Release checklist",
        "doc",
        "10-24",
        "<h1>Release checklist</h1><ol><li>Tag the stable commit and freeze dependencies.</li><li>Rebuild packages on Linux and macOS.</li><li>Check hashes, sign the archive and update the changelog.</li></ol>",
        parent=lab,
    )
    add(
        "Search latency",
        "sheet",
        "10-16",
        [
            ["Index", "Recall at 10", "p95 (ms)"],
            ["Exact", "100%", "126"],
            ["HNSW", "97%", "12"],
            ["IVF", "93%", "19"],
        ],
        parent=sub,
    )
    add("Workshop materials", "folder", "08-05", owner=4)
    add(
        "Community reading list",
        "doc",
        "09-12",
        "<h1>Systems reading group</h1><h2>September</h2><p>MapReduce: Simplified Data Processing on Large Clusters</p><h2>October</h2><p>The Google File System</p>",
        owner=2,
    )
    add(
        "Old launch outline",
        "doc",
        "05-25",
        "<h1>Launch outline</h1><p>Archive the spring landing page after the release.</p>",
        state="trash",
    )
    add(
        "Unrequested invitation.txt",
        "text",
        "06-09",
        "Claim a promotional membership today.",
        owner=4,
        state="spam",
    )
    laptop = add("Work laptop", "folder", "10-05", source="Computer")
    add(
        "Inventory.csv",
        "text",
        "10-05",
        "device,quantity\nmonitor,2\ndock,1",
        parent=laptop,
        source="Computer",
        opened=False,
    )
    c.execute("INSERT INTO permissions VALUES(?,2,'Commenter')", (brief,))
    c.execute(
        "INSERT INTO activity(item,actor,event,stamp) VALUES(?,1,'shared with Mia Chen','2026-11-25 14:00:00')",
        (brief,),
    )
    c.execute(
        "INSERT INTO organizer(kind,text,due) VALUES('tasks','Review release notes','2026-12-18')"
    )
    
    
    

    c.execute("CREATE TABLE share_dates(item INTEGER PRIMARY KEY REFERENCES items ON DELETE CASCADE,stamp TEXT)")
    c.executemany("INSERT INTO share_dates VALUES(?,?)",[(6,'2026-08-25'),(7,'2026-07-30'),(12,'2026-01-05'),(11,'2025-12-04')])
    # Account storage also covers data outside the visible file collection.
    c.execute("CREATE TABLE account_usage(bytes INTEGER)")
    c.execute("INSERT INTO account_usage SELECT ?-SUM(size) FROM catalog WHERE owner=1",(round(40.9*1024**2),))
