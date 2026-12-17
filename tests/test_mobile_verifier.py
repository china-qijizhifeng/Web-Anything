"""Unit tests for Mobile Direct Visual Diff & Zero-LLM Mobile Verifier pipeline."""

from __future__ import annotations

import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
PIPELINE_DIR = ROOT / "tools" / "coupled-pipeline"
if str(PIPELINE_DIR) not in sys.path:
    sys.path.insert(0, str(PIPELINE_DIR))

from preflight_apk_diff import _detect_dimmed_modal_scrim, render_mobile_diff_html
from surface_lite_crawler import build_apk_diff_manifest, detect_apk_popup_overlay


def _write_dummy_png(path: Path) -> None:
    from PIL import Image

    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (108, 240), (255, 255, 255)).save(path)


def test_detect_apk_popup_overlay(tmp_path: Path) -> None:
    clean_xml = tmp_path / "clean.xml"
    clean_xml.write_text(
        '<hierarchy><node text="我的钱包" content-desc="" bounds="[0,0][1080,200]"/></hierarchy>',
        encoding="utf-8",
    )
    has_popup, hits = detect_apk_popup_overlay(clean_xml)
    assert has_popup is False
    assert hits == []

    popup_xml = tmp_path / "popup.xml"
    popup_xml.write_text(
        '<hierarchy><node text="限时优惠" content-desc="" bounds="[0,0][1080,200]"/>'
        '<node text="立刻收下" content-desc="" bounds="[0,200][1080,400]"/></hierarchy>',
        encoding="utf-8",
    )
    has_popup2, hits2 = detect_apk_popup_overlay(popup_xml)
    assert has_popup2 is True
    assert "立刻收下" in hits2

    inline_promo_xml = tmp_path / "inline_promo.xml"
    inline_promo_xml.write_text(
        '<hierarchy><node text="新人限时优惠" content-desc="" bounds="[0,0][1080,200]"/></hierarchy>',
        encoding="utf-8",
    )
    assert detect_apk_popup_overlay(inline_promo_xml) == (False, [])


def test_build_apk_diff_manifest_from_nav_graph(tmp_path: Path) -> None:
    _write_dummy_png(tmp_path / "screenshots" / "t_wallet.png")
    _write_dummy_png(tmp_path / "screenshots" / "t_courses.png")
    _write_dummy_png(tmp_path / "screenshots" / "t_unknown.png")
    (tmp_path / "ui_trees").mkdir(parents=True, exist_ok=True)
    (tmp_path / "ui_trees" / "t_wallet.xml").write_text(
        '<hierarchy><node text="我的钱包" bounds="[0,0][1080,200]"/></hierarchy>',
        encoding="utf-8",
    )
    (tmp_path / "ui_trees" / "t_courses.xml").write_text(
        '<hierarchy><node text="我的课程" bounds="[0,0][1080,200]"/></hierarchy>',
        encoding="utf-8",
    )
    nav = {
        "nodes": [
            {"id": "t_wallet", "screenshot": "screenshots/t_wallet.png", "xml": "ui_trees/t_wallet.xml", "trigger_label": "我的钱包"},
            {"id": "t_courses", "screenshot": "screenshots/t_courses.png", "xml": "ui_trees/t_courses.xml", "trigger_label": "我的课程"},
            {"id": "t_unknown", "screenshot": "screenshots/t_unknown.png", "trigger_label": "未知测试弹窗"},
        ],
        "edges": [
            {"from": "t_mine", "to": "t_wallet", "label": "我的钱包"},
            {"from": "t_mine", "to": "t_courses", "label": "我的课程"},
        ],
    }
    (tmp_path / "nav_graph.json").write_text(json.dumps(nav, ensure_ascii=False), encoding="utf-8")

    out_manifest = tmp_path / "apk_manifest.json"
    res = build_apk_diff_manifest(
        tmp_path,
        out_path=out_manifest,
        available_routes={"/m/wallet", "/m/courses", "/m/mine"},
    )
    assert res["routes_matched"] == 2
    routes = {r["stem"]: r["route"] for r in res["routes"]}
    assert routes == {"wallet": "/m/wallet", "courses": "/m/courses"}
    assert len(res["unmatched_screens"]) == 1
    assert out_manifest.is_file()


def test_build_apk_diff_manifest_from_pages_manifest_filters_missing_routes(tmp_path: Path) -> None:
    pages = tmp_path / "pages"
    _write_dummy_png(pages / "wallet.png")
    _write_dummy_png(pages / "vip.png")
    (pages / "vip.xml").write_text(
        '<hierarchy><node text="惊喜大福利" bounds="[0,0][1080,200]"/></hierarchy>',
        encoding="utf-8",
    )
    (pages / "manifest.json").write_text(
        json.dumps([
            {"slug": "wallet", "png": str(pages / "wallet.png"), "texts": ["我的钱包"]},
            {"slug": "vip", "png": str(pages / "vip.png"), "texts": ["大会员中心"]},
        ], ensure_ascii=False),
        encoding="utf-8",
    )
    res = build_apk_diff_manifest(tmp_path, available_routes={"/m/wallet", "/m/vip"})
    assert res["routes_matched"] == 2
    by_stem = {r["stem"]: r for r in res["routes"]}
    assert by_stem["vip"]["has_popup_overlay"] is True
    assert by_stem["wallet"]["has_popup_overlay"] is False

    # Filter out /m/vip -> only /m/wallet remains
    res_filtered = build_apk_diff_manifest(tmp_path, available_routes={"/m/wallet"})
    assert [r["route"] for r in res_filtered["routes"]] == ["/m/wallet"]


def test_render_mobile_diff_html(tmp_path: Path) -> None:
    fake_report = {
        "status": "passed",
        "routes_compared": 2,
        "p0_failure_count": 0,
        "p1_warning_count": 1,
        "mean_pixel_similarity": 0.91,
        "mean_source_fidelity_composite": 0.84,
        "mean_dilated_edge_f1": 0.62,
        "mean_coarse_layout_corr": 0.71,
        "mean_text_f1": 0.68,
        "routes": [
            {
                "stem": "wallet",
                "source_label": "我的钱包",
                "route": "/m/wallet",
                "verdict": "passed",
                "has_popup_overlay": False,
                "source_fidelity_composite": 0.85,
                "visual": {
                    "pixel_similarity": 0.91,
                    "ssim": 0.56,
                    "dilated_edge_f1": 0.55,
                    "coarse_layout_corr": 0.64,
                    "annotated_diff_png": "preflight-diff-wallet.png",
                },
                "text_f1": {"f1": 0.72},
                "p0_failures": [],
                "p1_warnings": [],
            },
            {
                "stem": "vip",
                "source_label": "大会员中心",
                "route": "/m/vip",
                "verdict": "warning",
                "has_popup_overlay": True,
                "source_fidelity_composite": 0.52,
                "visual": {
                    "pixel_similarity": 0.58,
                    "ssim": 0.19,
                    "dilated_edge_f1": 0.55,
                    "coarse_layout_corr": 0.46,
                    "annotated_diff_png": "preflight-diff-vip.png",
                },
                "text_f1": None,
                "p0_failures": [],
                "p1_warnings": [
                    {"priority": "P1", "gate": "apk_capture_popup", "observed": "modal overlay"}
                ],
            },
        ],
    }
    out_html = render_mobile_diff_html(fake_report, tmp_path / "mobile-diff-report.html")
    body = out_html.read_text(encoding="utf-8")
    assert "PASSED" in body
    assert "preflight-diff-wallet.png" in body
    assert "POPUP MASKED" in body
    assert "我的钱包" in body


def test_detect_dimmed_modal_scrim(tmp_path: Path) -> None:
    from PIL import Image

    dimmed_apk = tmp_path / "apk_modal.png"
    light_cand = tmp_path / "cand_light.png"
    dark_apk = tmp_path / "apk_dark.png"
    dark_cand = tmp_path / "cand_dark.png"

    Image.new("RGB", (120, 240), (125, 125, 125)).save(dimmed_apk)
    Image.new("RGB", (120, 240), (246, 247, 249)).save(light_cand)
    Image.new("RGB", (120, 240), (44, 46, 51)).save(dark_apk)
    Image.new("RGB", (120, 240), (44, 46, 51)).save(dark_cand)

    assert _detect_dimmed_modal_scrim(dimmed_apk, light_cand) is True
    assert _detect_dimmed_modal_scrim(dark_apk, dark_cand) is False
    assert _detect_dimmed_modal_scrim(light_cand, light_cand) is False


def test_detect_stale_xml_cluster(tmp_path: Path) -> None:
    from PIL import Image
    from preflight_apk_diff import _detect_stale_xml_cluster

    p1 = tmp_path / "a.png"
    p2 = tmp_path / "b.png"
    p3 = tmp_path / "c.png"
    # Visually distinct screenshots for a and b
    Image.new("RGB", (120, 240), (20, 120, 240)).save(p1)
    Image.new("RGB", (120, 240), (50, 48, 45)).save(p2)
    Image.new("RGB", (120, 240), (245, 245, 248)).save(p3)

    stale_hub_text = "离线缓存 历史记录 我的收藏 稍后再看 创作中心 稿件管理 数据中心 有奖活动 我的服务 我的钱包 游戏中心 漫画 必火推广 社区中心 哔哩哔哩公益 首页 动态 会员购 我的"
    entries = [{"stem": "community"}, {"stem": "listen"}, {"stem": "wallet"}]
    parsed = {
        "community": {"visible_text": stale_hub_text},
        "listen": {"visible_text": stale_hub_text + " 听视频"},
        "wallet": {"visible_text": "我的钱包 我的B币 充值 我的收入 贝壳 福利红包 卡券包 联名卡福利"},
    }
    flagged = _detect_stale_xml_cluster(entries, {"community": p1, "listen": p2, "wallet": p3}, parsed)
    assert "community" in flagged
    assert "listen" in flagged
    assert "wallet" not in flagged


def test_compute_shell_ssim_decouples_media_slots(tmp_path: Path) -> None:
    from PIL import Image, ImageDraw
    from preflight_apk_diff import compute_shell_ssim

    apk_p = tmp_path / "apk.png"
    cand_aligned = tmp_path / "cand_aligned.png"
    cand_shifted = tmp_path / "cand_shifted.png"

    # Build identical white UI shell with a header bar and a content card slot at y=0.25..0.75, x=0.10..0.90
    for path, slot_color, slot_y in (
        (apk_p, (20, 90, 210), (100, 300)),
        (cand_aligned, (220, 50, 80), (100, 300)),
        (cand_shifted, (220, 50, 80), (20, 220)),
    ):
        im = Image.new("RGB", (200, 400), (248, 249, 251))
        d = ImageDraw.Draw(im)
        d.rectangle([0, 0, 200, 36], fill=(255, 255, 255))
        d.rectangle([20, slot_y[0], 180, slot_y[1]], fill=slot_color)
        im.save(path)

    res_aligned = compute_shell_ssim(apk_p, cand_aligned, [[0.10, 0.25, 0.90, 0.75]], tmp_dir=tmp_path, stem="ok")
    res_shifted = compute_shell_ssim(apk_p, cand_shifted, [[0.10, 0.05, 0.90, 0.55]], tmp_dir=tmp_path, stem="bad")
    assert res_aligned["shell_ssim"] >= 0.95
    assert res_aligned["media_slot_coverage"] >= 0.35
    assert res_shifted["shell_ssim"] < res_aligned["shell_ssim"] - 0.08


def test_dismiss_first_open_popup_if_present() -> None:
    import io
    from PIL import Image
    from surface_lite_crawler import dismiss_first_open_popup_if_present

    def _png_bytes(rgb: tuple[int, int, int]) -> bytes:
        buf = io.BytesIO()
        Image.new("RGB", (120, 240), rgb).save(buf, format="PNG")
        return buf.getvalue()

    class FakeAdb:
        width = 1080
        height = 2400

        def __init__(self) -> None:
            self.taps: list[tuple[float, float]] = []

        def tap_norm(self, nx: float, ny: float) -> dict:
            self.taps.append((nx, ny))
            return {"ok": True}

        def screenshot_png(self) -> bytes:
            return _png_bytes((245, 246, 248))

        def dump_xml(self) -> str:
            return '<hierarchy><node text="会员中心"/></hierarchy>'

    adb = FakeAdb()
    dimmed = _png_bytes((118, 118, 118))
    modal_xml = '<hierarchy><node text="立刻收下"/></hierarchy>'
    new_xml, new_png, dismissed = dismiss_first_open_popup_if_present(
        adb, modal_xml, dimmed, controls=[{"label": "关闭", "cx": 540, "cy": 1900}], depth=1
    )
    assert dismissed is True
    assert len(adb.taps) == 1
    assert "会员中心" in new_xml
    assert new_png != dimmed



