from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "coupled-pipeline"))

import preflight_browser  # noqa: E402
import surface_lite_crawler as slc  # noqa: E402


def _build_hub_xml(tiles: list[tuple[str, int, int, int, int]], feed_cards: int = 0) -> str:
    parts = ['<hierarchy rotation="0"><node package="com.demo.app" bounds="[0,0][1080,2400]">']
    # Top chrome
    parts.append(
        '<node class="android.widget.TextView" resource-id="com.demo.app:id/title" '
        'package="com.demo.app" text="我的" bounds="[40,80][200,150]" clickable="false"/>'
    )
    # Hub grid container
    parts.append('<node class="android.view.ViewGroup" resource-id="com.demo.app:id/services" bounds="[0,600][1080,1800]">')
    for label, x1, y1, x2, y2 in tiles:
        parts.append(
            f'<node class="android.widget.LinearLayout" resource-id="com.demo.app:id/tile" '
            f'package="com.demo.app" clickable="true" bounds="[{x1},{y1}][{x2},{y2}]">'
            f'<node class="android.widget.TextView" text="{label}" bounds="[{x1+10},{y1+90}][{x2-10},{y2-10}]"/>'
            f'</node>'
        )
    parts.append("</node>")
    # Optional repeating feed list to test folding
    if feed_cards:
        parts.append('<node class="androidx.recyclerview.widget.RecyclerView" resource-id="com.demo.app:id/feed" bounds="[0,400][1080,2100]">')
        for i in range(feed_cards):
            y0 = 420 + i * 240
            parts.append(
                f'<node class="android.widget.FrameLayout" resource-id="com.demo.app:id/video_card" '
                f'package="com.demo.app" clickable="true" text="Video #{i}" bounds="[20,{y0}][1060,{y0+210}]"/>'
            )
        parts.append("</node>")
    # Bottom tabs
    for idx, tab in enumerate(["首页", "动态", "会员购", "我的"]):
        x1 = idx * 270
        parts.append(
            f'<node class="android.widget.LinearLayout" resource-id="com.demo.app:id/tab_{idx}" '
            f'package="com.demo.app" clickable="true" text="{tab}" bounds="[{x1},2200][{x1+270},2380]"/>'
        )
    parts.append("</node></hierarchy>")
    return "".join(parts)


def test_g2_folding_stabilizes_repeating_feed_hash() -> None:
    xml_4 = _build_hub_xml([], feed_cards=4)
    xml_6 = _build_hub_xml([], feed_cards=6)
    r4 = slc.fold_repeating_xml_nodes(xml_4, package="com.demo.app")
    r6 = slc.fold_repeating_xml_nodes(xml_6, package="com.demo.app")
    assert r4["folded_groups"] >= 1
    assert r6["folded_groups"] >= 1
    # Structure hash remains identical despite different repeating card counts
    assert r4["g2_hash"] == r6["g2_hash"]


def test_detect_hub_grid_tiles_captures_all_12_service_tiles() -> None:
    labels = [
        "在用小程序", "我的课程", "免流量服务", "个性装扮",
        "我的钱包", "游戏中心", "会员购订单", "我的直播",
        "漫画", "必火推广", "社区中心", "哔哩哔哩公益",
    ]
    tiles = []
    for idx, lbl in enumerate(labels):
        row, col = divmod(idx, 4)
        x1 = 20 + col * 260
        y1 = 800 + row * 220
        tiles.append((lbl, x1, y1, x1 + 220, y1 + 180))
    xml = _build_hub_xml(tiles)
    parsed = slc.fold_repeating_xml_nodes(xml, package="com.demo.app")
    detected = slc.detect_hub_grid_tiles(parsed["controls"], screen_w=1080, screen_h=2400)
    assert [t["label"] for t in detected] == labels


def test_export_lite_nav_graph_writes_minimal_schema(tmp_path: Path) -> None:
    out = slc.export_lite_nav_graph(
        tmp_path,
        surface="mobile",
        target="tv.danmaku.bili",
        nodes={
            "mob_mine": {"label": "我的", "activity": "MainActivity", "root_tab": "我的", "depth": 0, "is_hub_grid": True},
            "mob_courses": {"label": "我的课程", "activity": "CourseActivity", "root_tab": "我的", "depth": 1},
        },
        edges=[
            {"from": "mob_mine", "to": "mob_courses", "label": "我的课程", "action_kind": "grid_1hop", "grid_tile": True},
            {"from": "mob_mine", "to": "mob_courses", "label": "我的课程", "action_kind": "grid_1hop", "grid_tile": True},
        ],
        hub_grids_swept=1,
        grid_tiles_captured=12,
    )
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["schema"] == "webanything-surface-nav-graph-v1"
    assert data["stats"]["screens"] == 2
    assert data["stats"]["edges"] == 1  # deduplicated
    assert data["stats"]["grid_tiles_captured"] == 12


def test_semantic_misroute_buckets_catch_superapp_hub_misroutes() -> None:
    # All newly covered super-app service hub entries map to explicit buckets
    expected_buckets = {
        "扫一扫": "scan",
        "投屏": "cast_tv",
        "创作中心": "creator_studio",
        "稿件管理": "creator_studio",
        "数据中心": "creator_studio",
        "我的课程": "courses",
        "免流量服务": "free_data",
        "个性装扮": "dressup",
        "游戏中心": "game_center",
        "漫画": "comics",
        "必火推广": "promo_boost",
        "哔哩哔哩公益": "charity",
        "在用小程序": "mini_program",
        "社区中心": "community_center",
        "联系客服": "customer_support",
    }
    bucket_dest = {b_id: dest_re for b_id, _t, dest_re, _p in preflight_browser.SEMANTIC_DOMAIN_BUCKETS}
    for label, expected in expected_buckets.items():
        got = preflight_browser._match_semantic_bucket(label, is_profile_hub=True)
        assert got == expected, f"{label}: got {got}, expected {expected}"

    # Verify generic fallback routes fail primary semantic matching (preventing 挂羊头卖狗肉)
    assert not bucket_dest["courses"].search("/m/channel/tech 科技区 视频列表")
    assert not bucket_dest["charity"].search("/m/channel/life 生活区 视频列表")
    assert not bucket_dest["scan"].search("/m/search 搜索 视频")
    assert not bucket_dest["creator_studio"].search("/m/space 个人空间 动态")
    assert not bucket_dest["promo_boost"].search("/m/popular?sub=rank 排行榜")
    # While dedicated semantically aligned pages pass cleanly
    assert bucket_dest["courses"].search("/m/courses 我的课程 已购课程")
    assert bucket_dest["charity"].search("/m/service/charity 哔哩哔哩公益 爱心项目")
    assert bucket_dest["scan"].search("/m/scan 扫一扫 对准二维码")
    assert bucket_dest["creator_studio"].search("/m/creator 创作中心 稿件管理")
