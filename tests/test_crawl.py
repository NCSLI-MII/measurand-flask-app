"""
Crawler protection: every public page, and every link on it, must work.

* Every GET rule on the main and api blueprints is requested with parameters
  from tests/fixtures.IDS. A new route whose parameters are not in IDS fails
  the test, so it cannot ship untested.
* Starting from those pages, every same-origin link (``href`` and the ``URL``
  attributes of the Graphviz diagrams) is followed. Each must return 200: no
  5xx, no 404 and no redirect (links should be canonical).
* Retired URLs kept as permanent redirects (REDIRECT_ENDPOINTS) are not linked;
  they must return 301 to a page that returns 200.

The crawl runs against the minimal dataset and against the database init.sh
deploys: pinned resources plus the KCDB CMCs (tests/seeded.py). /admin is
excluded (it is off in production and its filter/sort URLs are unbounded; see
test_admin.py). In the full crawl, only the first CMC_DETAIL_SAMPLE of the
15,820 per-CMC JSON pages are requested (they are leaves rendered by one view;
all of them would add minutes); test_kcdb covers the CMC data itself.
"""

import re
import unittest
from collections import deque

from tests.fixtures import IDS, make_app, seed_minimal
from tests.seeded import kcdb_database

PUBLIC_BLUEPRINTS = {"main", "api"}
LINK = re.compile(r'(?:href|URL)="([^"#]*)')
SKIP_PREFIXES = ("/admin", "/static")
CMC_DETAIL = re.compile(r"^/kcdbcmc/\d+/export/json$")
CMC_DETAIL_SAMPLE = 300
# Retired URLs kept as permanent redirects (not linked from any page; checked separately).
REDIRECT_ENDPOINTS = {"main.quantity_object_redirect"}


def route_urls(app, redirects: bool = False) -> tuple[list[str], list[str]]:
    """(urls for every public GET rule, rules whose parameters are not in IDS); with
    redirects=True, only the REDIRECT_ENDPOINTS rules."""
    urls, uncovered = [], []
    with app.test_request_context():
        from flask import url_for

        for rule in app.url_map.iter_rules():
            if rule.endpoint.split(".")[0] not in PUBLIC_BLUEPRINTS or "GET" not in rule.methods:
                continue
            if (rule.endpoint in REDIRECT_ENDPOINTS) != redirects:
                continue
            missing = rule.arguments - IDS.keys()
            if missing:
                uncovered.append(f"{rule.rule} (needs {sorted(missing)})")
                continue
            urls.append(url_for(rule.endpoint, **{name: IDS[name] for name in rule.arguments}))
    return urls, uncovered


def crawl(client, start: list[str], cmc_detail_limit: int | None = None) -> tuple[int, dict[str, int]]:
    """Breadth-first crawl; returns (pages visited, {url: status} for non-200 responses)."""
    seen, failures = set(), {}
    cmc_details = 0
    queue = deque(start)
    while queue:
        url = queue.popleft()
        if url in seen or not url.startswith("/") or url.startswith("//") or url.startswith(SKIP_PREFIXES):
            continue
        if cmc_detail_limit is not None and CMC_DETAIL.match(url):
            if cmc_details >= cmc_detail_limit:
                continue
            cmc_details += 1
        seen.add(url)
        response = client.get(url)
        if response.status_code != 200:
            failures[url] = response.status_code
            continue
        if response.mimetype == "text/html":
            queue.extend(link for link in LINK.findall(response.get_data(as_text=True)) if link not in seen)
    return len(seen), failures


def summary(failures: dict[str, int], limit: int = 20) -> str:
    items = sorted(failures.items())
    return f"{len(items)} failing URL(s): " + ", ".join(f"{u} -> {s}" for u, s in items[:limit])


class CrawlMinimalTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = make_app()
        seed_minimal(cls.app)
        cls.client = cls.app.test_client()

    def test_every_public_route_has_test_parameters(self):
        _, uncovered = route_urls(self.app)
        self.assertEqual(uncovered, [], "add the parameter to tests/fixtures.IDS")

    def test_every_public_route_responds(self):
        urls, _ = route_urls(self.app)
        failures = {url: s for url in urls if (s := self.client.get(url).status_code) != 200}
        self.assertEqual(failures, {}, summary(failures))

    def test_retired_urls_redirect_permanently(self):
        urls, uncovered = route_urls(self.app, redirects=True)
        self.assertEqual(uncovered, [], "add the parameter to tests/fixtures.IDS")
        self.assertEqual(len(urls), len(REDIRECT_ENDPOINTS))
        for url in urls:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 301)
                self.assertEqual(self.client.get(response.headers["Location"]).status_code, 200)

    def test_crawl(self):
        urls, _ = route_urls(self.app)
        visited, failures = crawl(self.client, ["/", *urls])
        self.assertEqual(failures, {}, summary(failures))
        self.assertGreater(visited, len(urls))


class CrawlFullSeedTest(unittest.TestCase):
    """Crawl the database init.sh deploys (about 12k pages, under a minute)."""

    @classmethod
    def setUpClass(cls):
        db, _ = kcdb_database()
        cls.app = make_app(f"sqlite:///{db}")
        cls.client = cls.app.test_client()

    def test_crawl(self):
        start = ["/"] + [rule.rule for rule in self.app.url_map.iter_rules()
                         if rule.endpoint.split(".")[0] in PUBLIC_BLUEPRINTS
                         and "GET" in rule.methods and not rule.arguments]
        visited, failures = crawl(self.client, start, cmc_detail_limit=CMC_DETAIL_SAMPLE)
        self.assertEqual(failures, {}, summary(failures))
        self.assertGreater(visited, 5000)


if __name__ == "__main__":
    unittest.main()
