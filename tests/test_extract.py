import json

import pytest

from contact_extractor.extract import (classify_social, clean_email, decode_cfemail, email_kind, email_relation,
                                       guess_region, page_kind, parse_page, parse_phone, registrable)

SITE = "https://www.muster-gmbh.de/"


def page(body, url=SITE, head="", lang="de", **kwargs):
    return parse_page(f'<html lang="{lang}"><head>{head}</head><body>{body}</body></html>', url, **kwargs)


def emails(body, **kwargs):
    return [hit.value for hit in page(body, **kwargs).emails]


def phones(body, **kwargs):
    return [(hit.value, hit.kind) for hit in page(body, **kwargs).phones]


def cf_encode(email, key=0x5A):
    return bytes([key] + [ord(ch) ^ key for ch in email]).hex()


# ------------------------------------------------------------------ emails

def test_mailto_link_with_subject_and_encoding():
    found = page('<a href="mailto:Info%40Muster-GmbH.de?subject=Hallo%20Welt">Mail</a>').emails
    assert [(hit.value, hit.source) for hit in found] == [("info@muster-gmbh.de", "mailto-link")]


def test_plain_text_and_html_entities():
    assert emails("<p>Schreiben Sie uns: kontakt&#64;muster-gmbh&#46;de.</p>") == ["kontakt@muster-gmbh.de"]


def test_text_glued_to_the_address_is_cut_off():
    assert emails("<p>info@muster-gmbh.de.Wir freuen uns</p>") == ["info@muster-gmbh.de"]


@pytest.mark.parametrize("text", [
    "vertrieb [at] muster-gmbh [dot] de", "vertrieb(at)muster-gmbh.de", "vertrieb (ät) muster-gmbh (punkt) de",
    "vertrieb{at}muster-gmbh.de", "vertrieb [AT] muster-gmbh [DOT] de",
])
def test_written_out_at_signs(text):
    assert emails(f"<p>{text}</p>") == ["vertrieb@muster-gmbh.de"]


def test_weak_masks_only_count_for_the_sites_own_domain_or_free_mail():
    assert emails("<p>max.muster(a)muster-gmbh.de</p>") == ["max.muster@muster-gmbh.de"]
    assert emails("<p>praxis @ muster-gmbh.de</p>") == ["praxis@muster-gmbh.de"]
    assert emails("<p>praxis.muster @ gmail.com</p>") == ["praxis.muster@gmail.com"]
    assert emails("<p>Follow us @ instagram.com and see option (a) other-company.com</p>") == []


def test_cloudflare_protected_address():
    code = cf_encode("empfang@muster-gmbh.de")
    assert decode_cfemail(code) == "empfang@muster-gmbh.de"
    assert emails(f'<a class="__cf_email__" data-cfemail="{code}">[email&#160;protected]</a>') == ["empfang@muster-gmbh.de"]
    assert emails(f'<a href="/cdn-cgi/l/email-protection#{code}">Mail</a>') == ["empfang@muster-gmbh.de"]


def test_joomla_hidden_mail_both_generations():
    new = '<joomla-hidden-mail is-link="1" is-email="1" first="aW5mbw==" last="bXVzdGVyLWdtYmguZGU=">Mail</joomla-hidden-mail>'
    assert emails(new) == ["info@muster-gmbh.de"]
    old = ("<script>var prefix = '&#109;a' + 'i&#108;' + '&#116;o'; var addy4711 = '&#105;nf&#111;' + '&#64;';"
           " addy4711 = addy4711 + 'm&#117;ster-gmbh' + '&#46;' + 'de';</script>")
    assert emails(old) == ["info@muster-gmbh.de"]


def test_address_split_over_data_attributes():
    assert emails('<a data-user="buero" data-domain="muster-gmbh.de">Mail</a>') == ["buero@muster-gmbh.de"]
    assert emails('<span data-email="buero [at] muster-gmbh.de"></span>') == ["buero@muster-gmbh.de"]


def test_structured_data_and_broken_structured_data():
    good = json.dumps({"@context": "https://schema.org", "@graph": [{"@type": "LocalBusiness", "name": "Muster GmbH",
                       "email": "mailto:office@muster-gmbh.de", "telephone": "030 1234567",
                       "sameAs": ["https://www.instagram.com/mustergmbh/"],
                       "address": {"@type": "PostalAddress", "streetAddress": "Hauptstr. 1", "postalCode": "10115",
                                   "addressLocality": "Berlin", "addressCountry": {"@type": "Country", "name": "Germany"}}}]})
    result = page("", head=f'<script type="application/ld+json">{good}</script>')
    assert [hit.value for hit in result.emails] == ["office@muster-gmbh.de"]
    assert [hit.value for hit in result.phones] == ["+49301234567"]
    assert result.socials == [("instagram", "https://www.instagram.com/mustergmbh")]
    assert (result.org_name, result.address) == ("Muster GmbH", "Hauptstr. 1, 10115 Berlin, Germany")
    broken = '<script type="application/ld+json">{"@type": "Organization", "email": "office@muster-gmbh.de",}</script>'
    assert emails("", head=broken) == ["office@muster-gmbh.de"]


def test_page_data_of_script_built_sites_is_read():
    data = '<script id="__NEXT_DATA__" type="application/json">{"props":{"text":"\\u003cb\\u003ehallo@muster-gmbh.de\\u003c/b\\u003e"}}</script>'
    assert emails(data) == ["hallo@muster-gmbh.de"]


@pytest.mark.parametrize("junk", [
    "logo@2x.png", "sprite@3x.webp", "you@example.com", "name@domain.com", "your@email.com",
    "a1b2c3d4e5f6a7b8c9d0a1b2c3d4e5f6@o123.ingest.sentry.io", "git@github.com", "react@18.2.0", "user@localhost",
    "8f14e45fceea167a5a36dedd4bea2543@sentry-next.wixpress.com",
])
def test_junk_is_dropped(junk):
    assert emails(f"<p>{junk}</p>") == []


def test_scripts_and_styles_are_not_read_as_text():
    assert emails("<script>var a = 'tracker@stats-firma.com';</script><style>/* x@y.de */</style><p>ok</p>") == []


def test_email_kind_and_relation():
    assert [email_kind(e) for e in ("info@x.de", "sales2@x.de", "max.muster@x.de", "mmuster@x.de", "no-reply@x.de")] == [
        "generic", "generic", "personal", "other", "noreply"]
    assert email_relation("info@muster-gmbh.de", "muster-gmbh.de") == "same-domain"
    assert email_relation("info@muster-gmbh.com", "muster-gmbh.de") == "related-domain"
    assert email_relation("muster@gmail.com", "muster-gmbh.de") == "free-mail"
    assert email_relation("support@wix.com", "muster-gmbh.de") == "vendor"
    assert email_relation("info@agentur-x.de", "muster-gmbh.de") == "other-domain"
    assert clean_email("Info", "Muster-GmbH.DE") == "info@muster-gmbh.de"


# ------------------------------------------------------------------ phones

def test_tel_links_use_the_sites_country():
    assert phones('<a href="tel:030%201234567">Anrufen</a>') == [("+49301234567", "fixed-line")]
    assert phones('<a href="tel:+49 (0) 30 1234567">Anrufen</a>') == [("+49301234567", "fixed-line")]
    assert phones('<a href="tel:0044 20 7946 0958">Call</a>') == [("+442079460958", "fixed-line")]


def test_labelled_numbers_fax_and_non_phones():
    body = "<p>Telefon: 030 / 765 43 21 Fax: 030 / 765 43 22 USt-IdNr.: DE 123456789 Stand 17.12.2026 HRB 123456</p>"
    assert phones(body) == [("+49307654321", "fixed-line"), ("+49307654322", "fax")]


def test_unlabelled_numbers_need_an_international_format_or_a_contact_page():
    body = "<p>Rufen Sie an +49 171 2345678 oder 030 765 43 21</p>"
    assert phones(body) == [("+491712345678", "mobile")]
    assert phones(body, kind="contact") == [("+491712345678", "mobile"), ("+49307654321", "fixed-line")]


def test_without_a_country_only_international_numbers_are_read():
    body = '<a href="tel:020 7946 0958">Call</a><p>Phone: +44 20 7946 0958</p>'
    assert phones(body, url="https://muster.com/", lang="") == [("+442079460958", "fixed-line")]
    assert phones(body, url="https://muster.com/", lang="", default_region="GB") == [("+442079460958", "fixed-line")] * 2


def test_whatsapp_link_is_a_phone_and_a_social():
    result = page('<a href="https://wa.me/491712345678?text=Hi">WhatsApp</a>')
    assert result.socials == [("whatsapp", "https://wa.me/491712345678")]
    assert [(hit.value, hit.kind) for hit in result.phones] == [("+491712345678", "whatsapp")]


def test_parse_phone_rejects_short_and_invalid():
    assert parse_phone("12345", "DE") is None and parse_phone("+49 30", None) is None


# ------------------------------------------------------------------ links and page facts

@pytest.mark.parametrize("url,expected", [
    ("https://www.linkedin.com/company/muster-gmbh/about/?x=1", ("linkedin", "https://www.linkedin.com/company/muster-gmbh")),
    ("https://de.linkedin.com/in/max-muster", ("linkedin", "https://www.linkedin.com/in/max-muster")),
    ("https://www.facebook.com/mustergmbh/", ("facebook", "https://www.facebook.com/mustergmbh")),
    ("https://www.facebook.com/profile.php?id=1000123", ("facebook", "https://www.facebook.com/profile.php?id=1000123")),
    ("https://twitter.com/mustergmbh", ("x", "https://x.com/mustergmbh")),
    ("https://www.youtube.com/@mustergmbh/videos", ("youtube", "https://www.youtube.com/@mustergmbh")),
    ("https://www.youtube.com/channel/UC123", ("youtube", "https://www.youtube.com/channel/UC123")),
    ("https://www.tiktok.com/@mustergmbh", ("tiktok", "https://www.tiktok.com/@mustergmbh")),
    ("https://api.whatsapp.com/send?phone=%2B49%20171%202345678", ("whatsapp", "https://wa.me/491712345678")),
    ("https://t.me/mustergmbh", ("telegram", "https://t.me/mustergmbh")),
])
def test_social_profiles_are_tidied(url, expected):
    assert classify_social(url) == expected


@pytest.mark.parametrize("url", [
    "https://www.facebook.com/sharer/sharer.php?u=https://x.de", "https://twitter.com/intent/tweet?text=hi",
    "https://www.linkedin.com/shareArticle?url=x", "https://www.instagram.com/p/Cabc123/", "https://www.youtube.com/watch?v=abc",
    "https://www.instagram.com/", "https://www.pinterest.com/pin/123/", "https://t.me/share/url?url=x", "https://www.muster-gmbh.de/kontakt",
])
def test_share_buttons_and_posts_are_not_profiles(url):
    assert classify_social(url) is None


def test_only_same_site_links_are_kept_and_base_href_is_used():
    body = '<a href="kontakt">Kontakt</a><a href="https://shop.muster-gmbh.de/hilfe">Hilfe</a><a href="https://andere-firma.de/">X</a>'
    result = page(body, head='<base href="https://www.muster-gmbh.de/de/">')
    assert result.links == [("https://www.muster-gmbh.de/de/kontakt", "Kontakt"), ("https://shop.muster-gmbh.de/hilfe", "Hilfe")]


def test_page_kind_and_region_and_form():
    assert page_kind("https://x.de/kontakt")[0] == "contact" and page_kind("https://x.de/a", "Impressum")[0] == "imprint"
    assert page_kind("https://x.de/ueber-uns")[0] == "about" and page_kind("https://x.de/blog/post") == ("", 0)
    assert guess_region("https://x.co.uk/") == "GB" and guess_region("https://x.io/", "en-AU") == "AU"
    assert guess_region("https://x.com/", "en", "en_US") == "US" and guess_region("https://x.com/", "fi") == "FI"
    assert guess_region("https://x.com/", "en", default="ca") == "CA" and guess_region("https://x.com/", "en") is None
    assert guess_region("https://x.com/", country="Deutschland") == "DE"
    assert registrable("www.shop.firma.co.uk") == "firma.co.uk"
    assert page("<form><input type='email'><textarea></textarea></form>").has_form
    assert not page("<form><input type='search'></form>").has_form


# ------------------------------------------------------------------ added after the first real-site trial

def test_contact_details_in_meta_tags():
    head = ('<meta property="restaurant:contact_info:email" content="info@muster-gmbh.de">'
            '<meta property="business:contact_data:phone_number" content="030 1234567">'
            '<meta name="format-detection" content="telephone=no">')
    result = page("", head=head)
    assert [(hit.value, hit.source) for hit in result.emails] == [("info@muster-gmbh.de", "structured-data")]
    assert [hit.value for hit in result.phones] == ["+49301234567"]


def test_wordpress_email_encoder_and_typo3_protection():
    from contact_extractor.extract import decode_typo3
    assert emails('<a href="javascript:;" data-enc-email="bssvpr[at]zhfgre-tzou.qr" class="mail-link">Mail</a>') == ["office@muster-gmbh.de"]
    assert decode_typo3("ocknvq,kphqBgzcorng0eqo") == "info@example.com"
    assert emails('<a href="javascript:linkTo_UnCryptMailto(%27ocknvq%2CkphqBowuvgt%5C%2Fiodj0fg%27);">Mail</a>') == []
    assert emails("<a href=\"javascript:linkTo_UnCryptMailto('ocknvq,kphqBowuvgt/iodj0fg');\">Mail</a>") == ["info@muster-gmbh.de"]
    assert emails('<a href="#" data-mailto-token="nbjmup+jogpAnvtufs.hnci/ef" data-mailto-vector="1">Mail</a>') == ["info@muster-gmbh.de"]


def test_city_domains_and_north_american_numbers_without_a_country():
    assert guess_region("https://littlealley.nyc/") == "US" and guess_region("https://apotheke.wien/") == "AT"
    body = '<a href="tel:6469983976">Call</a><p>Phone: (212) 343-3355 or 917.555.0188 or 98765 43210</p>'
    assert phones(body, url="https://muster.com/", lang="en") == [("+16469983976", "fixed-line-or-mobile"), ("+12123433355", "fixed-line-or-mobile")]
    assert phones(body, url="https://muster.com/", lang="es") == []
