"""The site's logo on the report cover."""
import asyncio
import base64
import json


from dpdp_mcp import agents
from dpdp_mcp import report_html as rh
from dpdp_mcp.collector import collect
from dpdp_mcp.report import build_report
from test_report_html import ev
from test_scan import _serve

SVG = '<svg width="120" height="40" viewBox="0 0 120 40"><rect width="120" height="40" fill="#0a7"/></svg>'
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")


def visit(tmp_path, monkeypatch, html, files=None):
    monkeypatch.setenv("DPDP_ALLOW_PRIVATE", "1")
    (tmp_path / "index.html").write_text(html)
    for name, data in (files or {}).items():
        (tmp_path / name).write_bytes(data)
    srv = _serve(tmp_path)
    try:
        return asyncio.run(collect(f"http://127.0.0.1:{srv.server_port}/", max_pages=1, max_depth=0, delay_s=0.01))
    finally:
        srv.shutdown()


def test_a_header_logo_is_captured(tmp_path, monkeypatch):
    e = visit(tmp_path, monkeypatch, f'<html><body><header><a href="/" class="site-logo">{SVG}</a></header><p>Hello</p></body></html>')
    assert e.logo["source"] == "page header" and base64.b64decode(e.logo["data"])[:4] == b"\x89PNG"


def test_a_big_hero_image_is_not_a_logo(tmp_path, monkeypatch):
    hero = '<svg class="logo" width="900" height="400"><rect width="900" height="400"/></svg>'
    assert visit(tmp_path, monkeypatch, f"<html><body>{hero}</body></html>").logo == {}


def test_an_unrelated_small_image_is_not_a_logo(tmp_path, monkeypatch):
    assert visit(tmp_path, monkeypatch, f"<html><body><main>{SVG}</main></body></html>").logo == {}


def test_the_site_icon_is_the_fallback(tmp_path, monkeypatch):
    e = visit(tmp_path, monkeypatch, '<html><head><link rel="icon" type="image/png" href="/i.png"></head><body>Hi</body></html>', {"i.png": PNG})
    assert e.logo["source"] == "site icon" and e.logo["type"] == "image/png"


def test_an_icon_that_is_not_an_image_is_refused(tmp_path, monkeypatch):
    e = visit(tmp_path, monkeypatch, '<html><head><link rel="icon" href="/i.html"></head><body>Hi</body></html>', {"i.html": b"<script>x</script>"})
    assert e.logo == {}


def test_the_cover_shows_the_logo_and_copes_without_one():
    with_logo = rh.render_html(build_report(ev(logo={"type": "image/png", "data": "eA==", "source": "site icon"})), "Shop")
    assert 'class="logo" src="data:image/png;base64,eA=="' in with_logo and 'alt="Shop logo"' in with_logo
    assert 'class="logo"' not in rh.render_html(build_report(ev()), "Shop")


def test_json_output_leaves_out_the_image_data():
    e = ev(logo={"type": "image/png", "data": "eA==", "source": "site icon"})
    out = json.loads(asyncio.run(agents.report_writer(e, "json", "")))
    assert out["logo"] == {"type": "image/png", "source": "site icon"}
