"""Synthetic engineering data for the shared summary and the inline project tracker."""
import json
from db import block, database, document, snapshot, write_blocks


def apply_seed(conn):
    # A first visit uses the page layout. An explicit sidebar change takes priority.
    conn.execute("UPDATE preferences SET value='auto' WHERE key='collapsed'")
    summary = document(conn, 1)['blocks']
    sample = [
        ['测试集', 'Retrieval method', 'Recall@10', 'Precision', 'Latency', 'Query count', 'Data split', 'Build', 'Owner'],
        ['Python API', 'Hybrid (dense + sparse)', '0.91', '0.84', '135 ms', '1,250', 'Test', 'B-217', '韩琪'],
        ['Rust Wiki', 'BM25 (baseline)', '0.82', '0.78', '92 ms', '1,100', 'Dev', 'B-216', '林夏'],
        ['PostgreSQL reference', 'Hybrid with reranking (CPU)', '0.86', '0.81', '156 ms', '1,300', 'Test', 'B-217', '陈默'],
    ]
    summary[8]['body'] = '1.1 检索评估总览'
    summary.insert(9, block('grid', detail=json.dumps(sample, ensure_ascii=False)))
    write_blocks(conn, 1, summary)
    snapshot(conn, 1)

    starter = document(conn, 2)['blocks']
    if starter[1]['body'] == starter[2]['body'] == '':
        del starter[2]
    starter[8]['body'] = ('点击侧边栏的 <b>Notion 日历</b>，安排项目时间、团队会议和交付日期，'
                          '在日历中查看每周进度。')
    write_blocks(conn, 2, starter)
    snapshot(conn, 2)

    original = document(conn, 4)['blocks']
    notes = '\n'.join(part for b in original for part in (b['body'], b['detail']) if part)
    conn.execute("UPDATE pages SET title=? WHERE id=4", ('Atlas Search · 分布式检索设计笔记',))
    tracker = database('检索架构设计记录', 'table', [
        ('倒排索引分片与负载均衡', '进行中', '检索', '林夏', 18, notes)
    ])
    tracker['detail'] = 'inline'
    write_blocks(conn, 4, [
        block('paragraph', '记录 Atlas Search 分片、路由和合并策略的设计取舍。'),
        block('paragraph', '每次评审后在下表更新方案和验证状态。'),
        tracker,
    ])
    snapshot(conn, 4)
