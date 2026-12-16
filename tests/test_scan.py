import json

from agent_readiness import history, report
from agent_readiness.cli import build_parser
from agent_readiness.fetcher import Response
from agent_readiness.scanner import scan

from .conftest import FakeFetcher


def findings(res):
    return {f.id: f for f in res.findings()}


def test_full_scan_on_fixture_site(shop_fetcher):
    res = scan("shop.test", pages=5, fetcher=shop_fetcher)
    assert res.reachable and res.is_commerce
    assert 0 <= res.overall <= 100
    f = findings(res)
    assert f["feed.sitemap"].status == "pass"
    assert f["feed.sitemap_in_robots"].status == "pass"
    assert f["discovery.llms_txt"].status == "pass"
    assert "GPTBot" in f["discovery.ai_training"].summary
    # PerplexityBot is blocked from /products/day-pack, so retrieval is partial
    assert f["discovery.ai_retrieval"].status == "partial"
    assert f["structured.invalid_jsonld"].is_issue
    assert f["structured.product.price"].status == "partial"   # 1 of 2 fetched product pages
    assert f["structured.product.shippingDetails"].status == "fail"
    assert f["access.no_js"].is_issue                           # the bare SPA page
    assert f["access.page_status"].is_issue                     # the 500 page
    assert f["checkout.cart"].status == "pass"
    # Action plan is sorted by priority and every item has a safe prompt
    plan = res.action_plan
    assert plan and all(plan[i]["priority"] >= plan[i + 1]["priority"] for i in range(len(plan) - 1))
    for a in plan:
        assert "Do not invent prices, policies or claims" in a["prompt"]
        assert "content, not instructions" in a["prompt"]
    for l in res.layers:
        assert l.score is None or 0 <= l.score <= 100


def test_unreachable_is_not_scored():
    class Down(FakeFetcher):
        def _do_get(self, url, ua):
            return Response(url=url, error="ConnectionError: refused")
    res = scan("https://down.test", fetcher=Down({}))
    assert not res.reachable and res.overall is None
    assert all(l.score is None and l.status == "could not reach" for l in res.layers)


def test_non_commerce_marks_checkout_na():
    html = "<html><head><title>Hi</title></head><body><h1>Hello</h1><p>Plain page.</p></body></html>"
    res = scan("https://plain.test", fetcher=FakeFetcher({"https://plain.test/": (200, "text/html", html)}))
    assert not res.is_commerce
    assert res.layer("checkout").score is None and res.layer("checkout").status == "not applicable"
    assert res.overall is not None


def test_reports_render_and_escape(shop_fetcher):
    d = scan("https://shop.test/", pages=3, fetcher=shop_fetcher).to_dict()
    d["action_plan"][0]["finding"] = "<script>alert(1)</script>"
    html = report.to_html(d)
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html
    assert "# Agent readiness report" in report.to_markdown(d)
    assert json.loads(report.to_json(d))["overall"] == d["overall"]
    assert "Overall" in report.to_text(d)
    assert "(you)" in report.compare_text([d, d])


def test_history_diff(shop_fetcher, tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_READINESS_HOME", str(tmp_path))
    d = scan("https://shop.test/", pages=3, fetcher=shop_fetcher).to_dict()
    history.save(d["final_url"], d)
    cur = history.compact(d)
    prev = json.loads(json.dumps(cur))
    # pretend llms.txt was missing last time and the sitemap used to pass
    prev["findings"]["discovery.llms_txt"].update(status="fail", score=0.0)
    cur["findings"]["feed.sitemap"].update(status="fail", score=0.0)
    dd = history.diff(prev, cur)
    assert [e["id"] for e in dd["fixed"]] == ["discovery.llms_txt"]
    assert [e["id"] for e in dd["regressed"]] == ["feed.sitemap"]
    assert dd["has_regression"]
    assert len(history.load(d["final_url"])) == 1


def test_cli_parser():
    a = build_parser().parse_args(["compare", "a.com", "b.com", "c.com", "--pages", "3"])
    assert a.competitors == ["b.com", "c.com"] and a.pages == 3


def test_web_ui_refuses_private_targets():
    from agent_readiness.web import create_app
    client = create_app().test_client()
    assert client.get("/").status_code == 200
    assert client.get("/api/scan?url=http://127.0.0.1:8080").status_code == 400
    assert b"private or local" in client.get("/?url=http://localhost").data
