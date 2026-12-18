"""Word lists and lookup tables. Kept apart from the logic so they are easy to extend."""
from __future__ import annotations

USER_AGENT = "Mozilla/5.0 (compatible; WebsiteContactExtractor/0.1)"
ROBOTS_AGENT = "WebsiteContactExtractor"

# Mailboxes that belong to a company or a team rather than to one named person.
ROLE_LOCALS = frozenset("""
info contact contacts kontakt contacto contato contatti contatto hello hallo hi hey hola ciao bonjour welcome
office buero bureau oficina ufficio kantoor mail email post e-mail team sales vertrieb ventas vendas verkauf
verkoop commercial comercial support help helpdesk service services kundenservice kundendienst customerservice
customer-service customercare care admin administration administracion verwaltung sekretariat secretariat
secretaria segreteria reception rezeption empfang accueil zentrale booking bookings reservations reservation
reservierung reservas buchung orders order bestellung bestellungen shop store studio praxis kanzlei press presse
prensa media pr marketing news newsletter events hr jobs job careers career karriere bewerbung recruiting
recruitment talent billing accounts accounting finance invoice invoices buchhaltung rechnung enquiries enquiry
inquiries inquiry anfrage anfragen general ask connect feedback partners partnerships partner privacy legal
dpo datenschutz gdpr compliance abuse webmaster postmaster hostmaster security it tech technik web website
online digital contactus contact-us getintouch write direction direktion management geschaeftsfuehrung
""".split())

NOREPLY_LOCALS = frozenset("noreply no-reply no_reply donotreply do-not-reply do_not_reply mailer-daemon bounce bounces".split())

FREE_MAIL = frozenset("""
gmail.com googlemail.com yahoo.com yahoo.co.uk yahoo.de yahoo.fr yahoo.it yahoo.es yahoo.ca yahoo.com.au
yahoo.com.br yahoo.co.in ymail.com rocketmail.com hotmail.com hotmail.co.uk hotmail.de hotmail.fr hotmail.it
hotmail.es outlook.com outlook.de outlook.fr outlook.it outlook.es live.com live.co.uk live.de live.fr live.it
live.nl msn.com icloud.com me.com mac.com aol.com gmx.de gmx.net gmx.at gmx.ch gmx.com web.de t-online.de
freenet.de arcor.de online.de posteo.de mailbox.org mail.ru yandex.ru yandex.com proton.me protonmail.com
pm.me tutanota.com tuta.io orange.fr wanadoo.fr free.fr laposte.net sfr.fr libero.it tiscali.it alice.it
virgilio.it seznam.cz wp.pl o2.pl interia.pl onet.pl bluewin.ch btinternet.com sky.com talktalk.net
comcast.net verizon.net att.net sbcglobal.net bellsouth.net cox.net shaw.ca rogers.com telus.net
bigpond.com optusnet.com.au telenet.be skynet.be ziggo.nl kpnmail.nl home.nl hetnet.nl planet.nl xs4all.nl
zoho.com hey.com fastmail.com qq.com 163.com 126.com sina.com naver.com daum.net hanmail.net rediffmail.com
uol.com.br bol.com.br terra.com.br mail.com email.com
""".split())

# Service providers whose own addresses show up on customer sites (builders, consent tools, hosts).
VENDOR_DOMAINS = frozenset("""
wix.com wixpress.com squarespace.com shopify.com godaddy.com wordpress.com wordpress.org jimdo.com weebly.com
webflow.com webnode.com strikingly.com cookiebot.com onetrust.com iubenda.com usercentrics.com termly.io
google.com facebook.com apple.com microsoft.com adobe.com cloudflare.com mailchimp.com hubspot.com
klaviyo.com typeform.com calendly.com stripe.com paypal.com trustpilot.com ionos.de ionos.com strato.de
1und1.de 1and1.com hostinger.com bluehost.com siteground.com ovh.com ovh.net gandi.net namecheap.com
github.com gitlab.com bitbucket.org w3.org schema.org jquery.com elementor.com yoast.com
""".split())

# Domains that are always placeholders or machine addresses.
JUNK_DOMAINS = frozenset("""
example.com example.org example.net example.de example.co.uk domain.com domain.de domain.tld yourdomain.com
your-domain.com yourcompany.com yourwebsite.com yoursite.com mysite.com mydomain.com website.com site.com
company.com test.com sample.com acme.com beispiel.de musterfirma.de mustermann.de ihredomain.de ihre-domain.de
meinedomain.de domaine.com dominio.com tuempresa.com votredomaine.fr sentry.io sentry-next.wixpress.com
sentry.wixpress.com wixpress.com email.tld mail.tld
""".split())

PLACEHOLDER_LOCALS = frozenset("""
you your yourname your.name your-name youremail your.email your-email name username user email e-mail mail
example test firstname.lastname first.last john.doe jane.doe johndoe john max.mustermann mustermann nom
nombre vorname.nachname prenom.nom
""".split())

FILE_SUFFIXES = frozenset("""
png jpg jpeg gif svg webp avif bmp ico css js mjs json xml html htm php pdf woff woff2 ttf eot otf mp4 webm
mp3 zip map ts tsx jsx scss less
""".split())

AT_WORDS_STRONG = ("at", "ät", "aet", "æt", "arroba", "kukac", "malpa", "małpa", "zavinac", "zavináč", "snabel-a",
                   "snabela", "apenstaartje", "miukumauku", "at-sign", "@")
AT_WORDS_WEAK = ("a", "et", "chez", "bei")
DOT_WORDS = ("dot", "punkt", "piste", "punto", "point", "ponto", "tecka", "tečka", "kropka", "pont", "punt", "prik", ".")

# Page kinds, by words in the link address or the link text. Order matters: first match wins.
PAGE_KINDS = (
    ("contact", 100, ("contact", "kontakt", "contacto", "contatt", "contato", "nous-contacter", "get-in-touch",
                      "getintouch", "reach-us", "reach-out", "yhteystiedot", "yhteys", "kapcsolat", "iletisim",
                      "contacte", "kontakta", "ota-yhteytta", "connect-with", "dove-siamo", "dove siamo", "dovesiamo",
                      "nous-trouver", "nous trouver", "donde-estamos", "donde estamos", "dónde estamos",
                      "onde-estamos", "onde estamos", "so-finden-sie-uns")),
    ("imprint", 95, ("impressum", "imprint", "legal-notice", "legal-disclosure", "mentions-legales", "mentions légales",
                     "aviso-legal", "aviso legal", "note-legali", "note legali", "colofon", "colophon", "anbieterkennzeichnung")),
    ("about", 60, ("about", "ueber-uns", "uber-uns", "über uns", "ueber uns", "a-propos", "à propos", "qui-sommes",
                   "quienes-somos", "quiénes somos", "sobre-nos", "sobre-nosotros", "sobre nosotros", "chi-siamo",
                   "chi siamo", "over-ons", "over ons", "om-oss", "om oss", "om-os", "o-nas", "o nas", "meista", "rolunk",
                   "team", "people", "staff", "leadership", "management", "unternehmen", "company", "who-we-are")),
    ("legal", 30, ("privacy", "datenschutz", "confidentialite", "privacidad", "privacidade", "terms", "agb",
                   "conditions", "legal", "disclaimer", "cgv", "cgu")),
    ("other", 25, ("support", "help", "customer-service", "kundenservice", "service", "locations", "location",
                   "standort", "offices", "find-us", "anfahrt", "directions", "press", "presse", "careers", "jobs",
                   "karriere", "faq")),
)

FALLBACK_PATHS = ("/contact", "/kontakt", "/impressum", "/contact-us", "/about")

PHONE_WORDS = ("tel", "telefon", "telefono", "teléfono", "telefone", "telephone", "téléphone", "tél", "phone", "fon",
               "call", "anruf", "mobile", "mobil", "handy", "cell", "gsm", "whatsapp", "hotline", "puhelin", "puh",
               "telefoon", "ring", "llámanos", "chiamaci", "appelez")
FAX_WORDS = ("fax", "telefax", "télécopie", "faks")
NOT_PHONE_WORDS = ("ust", "vat", "hrb", "hra", "iban", "bic", "steuer", "st.-nr", "tax", "siret", "siren", "kvk",
                   "register", "plz", "zip", "isbn", "id", "nr.", "no.", "ref", "cif", "nif", "p.iva", "piva",
                   "company number", "reg.", "order", "invoice", "kundennummer")

# Country-code domains that are mostly used as generic names, so they say nothing about the country.
CITY_TLDS = {"nyc": "US", "miami": "US", "vegas": "US", "boston": "US", "london": "GB", "scot": "GB", "wales": "GB",
             "cymru": "GB", "berlin": "DE", "hamburg": "DE", "koeln": "DE", "cologne": "DE", "bayern": "DE", "nrw": "DE",
             "ruhr": "DE", "saarland": "DE", "paris": "FR", "bzh": "FR", "alsace": "FR", "corsica": "FR", "wien": "AT",
             "tirol": "AT", "tokyo": "JP", "osaka": "JP", "kyoto": "JP", "nagoya": "JP", "yokohama": "JP",
             "sydney": "AU", "melbourne": "AU", "amsterdam": "NL", "frl": "NL", "brussels": "BE", "vlaanderen": "BE",
             "gent": "BE", "madrid": "ES", "barcelona": "ES", "cat": "ES", "eus": "ES", "gal": "ES", "quebec": "CA",
             "moscow": "RU", "istanbul": "TR", "ist": "TR", "stockholm": "SE", "helsinki": "FI", "zuerich": "CH",
             "swiss": "CH", "capetown": "ZA", "joburg": "ZA", "durban": "ZA", "dubai": "AE", "abudhabi": "AE",
             "rio": "BR", "kiwi": "NZ", "irish": "IE", "taipei": "TW"}
GENERIC_CCTLDS = frozenset("io co ai tv me cc ly fm gg sh to so app dev eu la vc ws nu tk ml ga cf gq st im".split())
LANG_DEFAULT_REGION = {"de": "DE", "fr": "FR", "it": "IT", "nl": "NL", "pl": "PL", "sv": "SE", "da": "DK", "nb": "NO",
                       "no": "NO", "fi": "FI", "cs": "CZ", "hu": "HU", "ro": "RO", "el": "GR", "tr": "TR", "ja": "JP",
                       "ko": "KR", "he": "IL", "uk": "UA", "sk": "SK", "sl": "SI", "hr": "HR", "bg": "BG", "lt": "LT",
                       "lv": "LV", "et": "EE", "is": "IS"}
COUNTRY_NAMES = {"germany": "DE", "deutschland": "DE", "france": "FR", "italy": "IT", "italia": "IT", "spain": "ES",
                 "españa": "ES", "espana": "ES", "netherlands": "NL", "nederland": "NL", "belgium": "BE",
                 "belgië": "BE", "belgique": "BE", "austria": "AT", "österreich": "AT", "switzerland": "CH",
                 "schweiz": "CH", "suisse": "CH", "united kingdom": "GB", "uk": "GB", "great britain": "GB",
                 "england": "GB", "scotland": "GB", "wales": "GB", "ireland": "IE", "united states": "US",
                 "united states of america": "US", "usa": "US", "canada": "CA", "australia": "AU",
                 "new zealand": "NZ", "poland": "PL", "polska": "PL", "sweden": "SE", "sverige": "SE",
                 "norway": "NO", "norge": "NO", "denmark": "DK", "danmark": "DK", "finland": "FI", "suomi": "FI",
                 "portugal": "PT", "brazil": "BR", "brasil": "BR", "mexico": "MX", "méxico": "MX", "india": "IN",
                 "czech republic": "CZ", "czechia": "CZ", "greece": "GR", "turkey": "TR", "japan": "JP"}

PARKED_MARKERS = ("this domain is for sale", "domain is for sale", "buy this domain", "diese domain steht zum verkauf",
                  "this domain is parked", "parked free", "sedoparking", "domain parking", "ce domaine est à vendre",
                  "this domain name is for sale", "hugedomains.com", "dan.com/buy-domain")
CHALLENGE_MARKERS = ("<title>just a moment...</title>", "verify you are human", "px-captcha", "captcha-delivery",
                     "are you a robot", "request unsuccessful. incapsula")
BLOCK_MARKERS = ("just a moment...", "attention required", "cf-chl-", "challenge-platform", "captcha-delivery",
                 "verify you are human", "access denied", "request unsuccessful. incapsula", "px-captcha",
                 "are you a robot", "ddos protection by")
