"""Keep the list card metadata when an article also appears as a related link."""
import hashlib
import re


def apply_seed(conn):
    spans = conn.execute("""SELECT markup FROM web_parts WHERE markup LIKE
        '%o1Wduq_length%阅读时长：7 分钟</span></div>%' LIMIT 1""").fetchone()[0]
    length = re.search(r'<div class="o1Wduq_details">.*?</span>',spans)[0]
    variants = {
        'make-work-more-efficient-database-button-property': (),
        'your-centralized-product-development-hub-in-notion': ('Engineering','Product'),
    }
    for slug, tags in variants.items():
        row = conn.execute("""SELECT web_cards.id,markup FROM web_cards JOIN web_parts
            ON layout=web_parts.id WHERE href=?""",('/zh-cn/help/guides/'+slug,)).fetchone()
        card, markup = row
        if 'o1Wduq_details' in markup:
            continue
        meta = length + ''.join('<span class="N9sCua_badge N9sCua_badgeMono">'+t+'</span>' for t in tags) + '</div>'
        markup = markup.replace('<h3 ','<h2 ').replace('</h3>', '</h2>'+meta)
        key = hashlib.sha256(markup.encode()).hexdigest()[:16]
        conn.execute("INSERT OR IGNORE INTO web_parts VALUES(?,?)",(key,markup))
        conn.execute("UPDATE web_cards SET layout=? WHERE id=?",(key,card))
