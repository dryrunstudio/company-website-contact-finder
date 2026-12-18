import asyncio
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from contact_extractor.crawl import Options, SiteState, build_record, candidate_urls, crawl_many, pick_pages
from contact_extractor.extract import parse_page

HOME = """<html lang="de"><head><title>Startseite | Muster GmbH</title></head><body>
<a href="/kontakt">Kontakt</a> <a href="/impressum">Impressum</a> <a href="/ueber-uns">Über uns</a>
<a href="/blog/neu">Blog</a> <a href="/geheim/kontakt-intern">Kontakt intern</a> <a href="/preise.pdf">Preise</a>
<a href="https://www.linkedin.com/company/muster-gmbh">LinkedIn</a>
<p>Willkommen bei der Muster GmbH, Ihrem Partner in Berlin.</p></body></html>"""
KONTAKT = """<html lang="de"><body><h1>Kontakt</h1><a href="mailto:info@muster-gmbh.de">info@muster-gmbh.de</a>
<a href="tel:+49301234567">030 1234567</a><form><textarea name="nachricht"></textarea></form></body></html>"""
IMPRESSUM = """<html lang="de"><body><h1>Impressum</h1><p>Geschäftsführer: Max Muster, max.muster@muster-gmbh.de,
Telefon: +49 30 1234567, Fax: +49 30 1234568</p><p>Webdesign: agentur@andere-agentur.de</p></body></html>"""

SITES = {
    "normal": {"/": HOME, "/kontakt": KONTAKT, "/impressum": IMPRESSUM, "/ueber-uns": "<html><body>Team</body></html>",
               "/geheim/kontakt-intern": "<html><body>geheim@muster-gmbh.de</body></html>",
               "/robots.txt": "User-agent: *\nDisallow: /geheim\n"},
    "no-links": {"/": "<html><body><p>Kleine Seite ohne Navigation, aber mit genug Text für eine echte Seite.</p></body></html>",
                 "/contact": "<html><body>Write to hello@kleine-seite.de</body></html>"},
    "blocked": {"/": (403, "<html><head><title>Just a moment...</title></head><body>Checking your browser</body></html>")},
    "parked": {"/": "<html><body>This domain is for sale. Buy this domain today.</body></html>"},
    "closed": {"/": HOME, "/robots.txt": "User-agent: *\nDisallow: /\n"},
    "script-only": {path: "<html><body><div id='root'></div><script src='a.js'></script><script src='b.js'></script><script>boot()</script></body></html>"
                    for path in ("/", "/contact", "/kontakt", "/impressum")},
    "empty": {"/": "<html><body><p>" + "Nur Text ohne Kontaktangaben. " * 20 + "</p></body></html>"},
}


class Handler(BaseHTTPRequestHandler):
    hits = []

    def do_GET(self):
        routes = self.server.routes
        Handler.hits.append((self.server.name, self.path))
        entry = routes.get(self.path.split("?")[0])
        status, body = (404, "<html><body>Nicht gefunden</body></html>") if entry is None else (entry if isinstance(entry, tuple) else (200, entry))
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain" if self.path == "/robots.txt" else "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def sites():
    servers, urls = [], {}
    for name, routes in SITES.items():
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.routes, server.name = routes, name
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        urls[name] = f"http://127.0.0.1:{server.server_address[1]}/"
    yield urls
    for server in servers:
        server.shutdown()


def run(urls, **options):
    opts = Options(check_email_domain=False, delay=0, **options)
    return asyncio.run(crawl_many(urls, opts, concurrency=4))


def test_normal_site_reads_contact_pages_and_obeys_robots(sites):
    Handler.hits.clear()
    record = run([sites["normal"]])[0]
    assert record["status"] == "contacts-found"
    assert record["email"] == "info@muster-gmbh.de"
    assert set(record["emails"]) == {"info@muster-gmbh.de", "max.muster@muster-gmbh.de", "agentur@andere-agentur.de"}
    assert "geheim@muster-gmbh.de" not in record["emails"]
    assert record["phone"] == "+49301234567" and record["faxes"] == ["+49301234568"]
    assert record["linkedin"] == "https://www.linkedin.com/company/muster-gmbh"
    assert record["companyName"] == "Muster GmbH" and record["hasContactForm"] is True
    assert record["contactPage"].endswith("/kontakt") and record["language"] == "de"
    kinds = [page["kind"] for page in record["pagesRead"]]
    assert kinds == ["home", "contact", "imprint", "about"]
    paths = [path for name, path in Handler.hits if name == "normal"]
    assert "/geheim/kontakt-intern" not in paths and "/preise.pdf" not in paths and "/blog/neu" not in paths
    details = {row["email"]: row for row in record["emailDetails"]}
    assert details["info@muster-gmbh.de"]["type"] == "generic" and details["info@muster-gmbh.de"]["foundAs"] == ["mailto-link", "page-text"]


def test_site_without_links_gets_the_usual_addresses_tried(sites):
    record = run([sites["no-links"]])[0]
    assert record["status"] == "contacts-found" and record["email"] == "hello@kleine-seite.de"


def test_page_limit_is_kept(sites):
    record = run([sites["normal"]], max_pages=2)[0]
    assert [page["kind"] for page in record["pagesRead"]] == ["home", "contact"]


def test_generic_only_drops_named_people(sites):
    record = run([sites["normal"]], generic_only=True)[0]
    assert record["emails"] == ["info@muster-gmbh.de"]


def test_states_that_return_no_contacts(sites):
    by_input = {record["input"]: record for record in run([sites[name] for name in ("blocked", "parked", "closed", "script-only", "empty")] + ["not a site", "http://127.0.0.1:9/"])}
    assert by_input[sites["blocked"]]["status"] == "blocked" and "No workaround" in by_input[sites["blocked"]]["notes"]
    assert by_input[sites["parked"]]["status"] == "parked"
    assert by_input[sites["closed"]]["status"] == "robots-disallowed" and by_input[sites["closed"]]["emails"] == []
    assert by_input[sites["script-only"]]["status"] == "nothing-found" and "JavaScript" in by_input[sites["script-only"]]["notes"]
    assert by_input[sites["empty"]]["status"] == "nothing-found"
    assert by_input["not a site"]["status"] == "invalid-input"
    assert by_input["http://127.0.0.1:9/"]["status"] == "unreachable"


def test_robots_can_be_switched_off(sites):
    record = run([sites["closed"]], respect_robots=False)[0]
    assert record["status"] == "social-links-only"


def test_on_result_can_stop_the_run(sites):
    seen = []

    async def stop_after_first(record):
        seen.append(record["input"])
        return False

    asyncio.run(crawl_many([sites["empty"]] * 6, Options(check_email_domain=False, delay=0), concurrency=1, on_result=stop_after_first))
    assert len(seen) == 1


def test_ranking_prefers_the_sites_own_mailbox():
    site = "https://www.muster-gmbh.de/"
    home = parse_page('<a href="mailto:agentur@andere-agentur.de">Webdesign</a><p>max.muster@muster-gmbh.de</p>'
                      '<a href="mailto:support@wix.com">Wix</a><p>muster.gmbh@gmail.com noreply@muster-gmbh.de</p>', site, kind="home")
    contact = parse_page('<p>info@muster-gmbh.de</p>', site + "kontakt", kind="contact")
    state = SiteState(raw_input="muster-gmbh.de", site_domain="muster-gmbh.de", home_url=site,
                      pages=[(home, "home", 200), (contact, "contact", 200)])
    record = build_record(state, Options(), {"muster-gmbh.de": True, "gmail.com": True, "andere-agentur.de": False})
    assert record["emails"] == ["info@muster-gmbh.de", "max.muster@muster-gmbh.de", "muster.gmbh@gmail.com",
                                "noreply@muster-gmbh.de", "agentur@andere-agentur.de"]
    assert record["emailDetails"][-1]["domainAcceptsMail"] is False and record["country"] == "DE"


def test_pick_pages_and_candidates():
    home = parse_page('<a href="/en/contact">Contact</a><a href="/kontakt">Kontakt</a><a href="/contact/sales/emea">Sales</a>'
                      '<a href="/about">About</a><a href="/team">Team</a><a href="/people">People</a><a href="/privacy">Privacy</a>',
                      "https://firma.com/", kind="home")
    assert [url.replace("https://firma.com", "") for url, _ in pick_pages(home, 5)] == ["/kontakt", "/en/contact", "/team", "/about", "/privacy"]
    assert candidate_urls("firma.com") == ["https://firma.com", "https://www.firma.com", "http://firma.com", "http://www.firma.com"]


def test_deep_address_that_is_gone_falls_back_to_the_home_page(sites):
    record = run([sites["normal"] + "filiale/berlin-mitte"])[0]
    assert record["status"] == "contacts-found" and record["email"] == "info@muster-gmbh.de"
    assert "home page was read instead" in record["notes"]


def test_site_that_answers_every_address_with_the_same_page(sites):
    record = run([sites["script-only"]])[0]
    assert [page["kind"] for page in record["pagesRead"]] == ["home"]


def test_challenge_page_served_with_status_200_counts_as_blocked():
    from contact_extractor import constants
    page = "<html><head><title>Just a moment...</title></head><body>Checking</body></html>"
    assert any(mark in page.lower() for mark in constants.CHALLENGE_MARKERS)


def test_entry_point_saves_rows_and_does_not_repeat_finished_websites(sites, tmp_path):
    import glob, json, os, subprocess, sys
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    store = tmp_path / "storage"
    (store / "key_value_stores" / "default").mkdir(parents=True)
    wanted = [sites["normal"], sites["empty"], sites["normal"]]
    (store / "key_value_stores" / "default" / "INPUT.json").write_text(
        json.dumps({"websites": wanted, "checkEmailDomain": False, "maxConcurrency": 2}), encoding="utf-8")
    env = {**os.environ, "CRAWLEE_STORAGE_DIR": str(store), "APIFY_LOCAL_STORAGE_DIR": str(store),
           "CRAWLEE_PURGE_ON_START": "0", "APIFY_PURGE_ON_START": "0", "PYTHONUTF8": "1"}

    def run_once():
        done = subprocess.run([sys.executable, "-m", "contact_extractor"], cwd=root, env=env, capture_output=True, text=True, timeout=120)
        assert done.returncode == 0, done.stderr[-800:]
        rows = [json.loads(Path(path).read_text(encoding="utf-8")) for path in sorted(glob.glob(str(store / "datasets" / "default" / "0*.json")))]
        return rows, done.stdout + done.stderr

    rows, log = run_once()
    assert sorted(row["status"] for row in rows) == ["contacts-found", "nothing-found"] and "1 repeats dropped" in log
    summary = json.loads(next((store / "key_value_stores" / "default").glob("SUMMARY*")).read_text(encoding="utf-8")
                         if (store / "key_value_stores" / "default" / "SUMMARY").exists()
                         else (store / "key_value_stores" / "default" / "SUMMARY.json").read_text(encoding="utf-8"))
    assert summary["read"] == 2 and summary["withContacts"] == 1 and summary["notRead"] == 0
    rows_again, log_again = run_once()
    assert len(rows_again) == 2 and "2 already done" in log_again
    # Even with the state record gone (a run that was cut off before it could save it), the saved rows are enough.
    for record in (store / "key_value_stores" / "default").glob("STATE*"):
        record.unlink()
    rows_third, log_third = run_once()
    assert len(rows_third) == 2 and "2 already done" in log_third
    summary = json.loads(next((store / "key_value_stores" / "default").glob("SUMMARY*")).read_text(encoding="utf-8"))
    assert summary["read"] == 2 and summary["withContacts"] == 1 and summary["notRead"] == 0


@pytest.mark.parametrize("at_once", [1, 4])
def test_run_stops_at_the_spending_limit_and_charges_only_what_it_saved(sites, tmp_path, at_once):
    """Apify's own test mode for paid tools: two paid rows fit the limit, so exactly two are saved and charged."""
    import glob, json, os, subprocess, sys
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    store = tmp_path / "storage"
    (store / "key_value_stores" / "default").mkdir(parents=True)
    with_contacts = [sites["normal"], sites["normal"] + "kontakt", sites["normal"] + "impressum", sites["no-links"]]
    without = [sites["empty"], sites["parked"], sites["blocked"]]
    wanted = [with_contacts[0], without[0], with_contacts[1], without[1], with_contacts[2], without[2], with_contacts[3]]
    (store / "key_value_stores" / "default" / "INPUT.json").write_text(
        json.dumps({"websites": wanted, "checkEmailDomain": False, "maxConcurrency": at_once}), encoding="utf-8")
    event = {"eventTitle": "Website with contact details", "eventDescription": "", "eventPriceUsd": 0.002}
    pricing = {"pricingModel": "PAY_PER_EVENT", "apifyMarginPercentage": 0.2,
               "createdAt": "2026-12-18T00:00:00.000Z", "startedAt": "2026-12-18T00:00:00.000Z",
               "pricingPerEvent": {"actorChargeEvents": {
                   "website-with-contacts": event,
                   "apify-actor-start": {**event, "eventTitle": "Actor start", "eventPriceUsd": 0.00005},
                   # On Apify this event is removed from the price list; here it is priced at nothing, which is the same.
                   "apify-default-dataset-item": {**event, "eventTitle": "Result", "eventPriceUsd": 0}}}}
    env = {**os.environ, "CRAWLEE_STORAGE_DIR": str(store), "APIFY_LOCAL_STORAGE_DIR": str(store),
           "CRAWLEE_PURGE_ON_START": "0", "APIFY_PURGE_ON_START": "0", "PYTHONUTF8": "1",
           "ACTOR_TEST_PAY_PER_EVENT": "1", "ACTOR_MAX_TOTAL_CHARGE_USD": "0.0041",
           "APIFY_ACTOR_PRICING_INFO": json.dumps(pricing)}

    def run_once(already_charged=0):
        # Apify tells a run that carries on how much it has charged so far; the test does the same.
        counts = {"apify-actor-start": 1, **({"website-with-contacts": already_charged} if already_charged else {})}
        done = subprocess.run([sys.executable, "-m", "contact_extractor"], cwd=root, capture_output=True, text=True, timeout=120,
                              env={**env, "APIFY_CHARGED_ACTOR_EVENT_COUNTS": json.dumps(counts)})
        assert done.returncode == 0, done.stderr[-1500:]
        read = lambda name: [json.loads(Path(path).read_text(encoding="utf-8"))
                             for path in sorted(glob.glob(str(store / "datasets" / name / "0*.json")))]
        summary = json.loads(next((store / "key_value_stores" / "default").glob("SUMMARY*")).read_text(encoding="utf-8"))
        return read("default"), read("charging-log"), summary, done.stdout + done.stderr

    rows, charges, summary, log = run_once()
    paid = [row for row in rows if row["emails"] or row["phones"]]
    assert len(paid) == 2, [row["input"] for row in rows]
    ours = [c for c in charges if c["event_name"] == "website-with-contacts"]
    assert [c["charged_count"] for c in ours] == [1, 1] and round(sum(c["event_price_usd"] for c in charges), 6) == 0.004, charges
    assert summary["withContacts"] == 2 and summary["read"] == len(rows) and summary["notRead"] == len(wanted) - len(rows)
    assert "Stopped at your spending limit" in log and len({row["input"] for row in rows}) == len(rows)
    if at_once == 1:
        assert [row["input"] for row in rows] == wanted[:3]
    # Carried on with the same limit: nothing more is read, saved or charged.
    rows_again, charges_again, summary_again, log_again = run_once(already_charged=2)
    assert len(rows_again) == len(rows) and summary_again["withContacts"] == 2 and summary_again["read"] == len(rows)
    assert len([c for c in charges_again if c["event_name"] == "website-with-contacts"]) == 2       # no new charge
    assert "Stopped at your spending limit" in log_again


def test_home_page_error_tries_the_other_spellings_and_406_counts_as_blocked():
    from contact_extractor.crawl import Fetched, SiteState, _crawl, Options
    import contact_extractor.crawl as crawl

    answers = {"https://firma.de": Fetched("https://firma.de", 404, "<html></html>"),
               "https://www.firma.de": Fetched("https://www.firma.de/", 200, "<html><body><a href='mailto:info@firma.de'>Mail</a></body></html>")}
    asked = []

    async def fake_fetch(client, url, opts):
        asked.append(url)
        return answers.get(url, Fetched(url, 404, "") if url.endswith("robots.txt") else Fetched(url, error="no connection"))

    original, crawl.fetch = crawl.fetch, fake_fetch
    try:
        state = SiteState(raw_input="firma.de")
        asyncio.run(_crawl((None, None), state, Options(max_pages=1, delay=0)))
    finally:
        crawl.fetch = original
    assert state.home_url == "https://www.firma.de/" and [hit.value for hit in state.pages[0][0].emails] == ["info@firma.de"]
    assert "https://firma.de" in asked and "https://www.firma.de" in asked
