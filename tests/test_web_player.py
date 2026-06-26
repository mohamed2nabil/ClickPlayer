from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent


def test_player_html_uses_plyr_hls_and_assets() -> None:
    html = (ROOT / "assets" / "player.html").read_text(encoding="utf-8")
    js = (ROOT / "assets" / "script.js").read_text(encoding="utf-8")

    assert "https://cdn.plyr.io/3.7.8/plyr.css" in html
    assert "https://cdn.plyr.io/3.7.8/plyr.polyfilled.js" in js
    assert "https://cdn.jsdelivr.net/npm/hls.js@1" in js
    assert "يرجى تشغيل الفيديو من خلال الرابط المخصص في متصفح المنصة." in js
    assert "studentWatermark" in html
    assert "quality" in js
    assert "loding.png" in html
    assert "logo.png" in html
    assert "icon_taskBar.png" in html


def test_main_uses_webview_and_display_affinity() -> None:
    main_py = (ROOT / "src" / "main.py").read_text(encoding="utf-8")

    assert (ROOT / "assets" / "icon_taskBar.ico").exists()
    assert "webview.create_window" in main_py
    assert "webview.start(on_loaded, window" in main_py
    assert "icon_taskBar.ico" in main_py
    assert "window.native" in main_py
    assert "apply_anti_capture" in main_py
    assert "core.security" in main_py
    assert "WDA_EXCLUDEFROMCAPTURE = 17" in main_py
    assert "load_index_data" in main_py
    assert "build_player_config" in main_py
