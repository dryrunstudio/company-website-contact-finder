<img src="docs/logo.png" width="72" align="right" alt="">

# Company Website Contact Finder

Give it a list of company websites. For each one it returns the public email addresses, phone numbers and social profiles that the site itself publishes, with the best email and the best phone already picked out.

It reads only what a company put on its own website. It doesn't guess addresses, and it doesn't pull data from social networks or other databases.

**Don't want to run code?** Use the hosted version on [Apify](https://apify.com/dryrunstudio/company-website-contact-finder): paste your list, press Start, download CSV or Excel. You pay only for websites where it found a contact, $2 per 1,000 on Apify's free plan and less on paid plans.

![The contact finder reading a website's contact page](docs/screenshot.png)

## How it works

1. It opens the address you give it. A bare domain such as `example.com` is enough.
2. It follows the site's own links to its contact page, its legal notice (Impressum, mentions légales, aviso legal) and its about page, in that order, up to the page limit. If the site links to none of them, it tries the usual addresses such as `/contact` and `/kontakt`.
3. Emails are read from mail links, from the site's structured data, from the visible text, and from the common ways sites hide an address from spam robots: Cloudflare's email protection, "name [at] company [dot] com", and the mail cloaking of Joomla, WordPress Email Encoder and TYPO3.
4. Phone numbers are read from call links, structured data and labelled text. Each one is checked against its country's numbering plan, so order numbers, tax numbers and dates aren't mistaken for phones.
5. Everything is ranked. A shared mailbox on the company's own domain, found on the contact page, comes first. Addresses of web agencies and site builders go to the back or are dropped.

## What you get for each website

One website, one row (a made-up company, some fields left out):

```json
{
  "input": "example.com",
  "url": "https://www.example.com/",
  "status": "contacts-found",
  "companyName": "Example GmbH",
  "email": "info@example.com",
  "phone": "+493023125100",
  "emails": ["info@example.com", "max.muster@example.com"],
  "phones": ["+493023125100"],
  "faxes": ["+493023125101"],
  "linkedin": "https://www.linkedin.com/company/example-gmbh",
  "instagram": "https://www.instagram.com/examplegmbh",
  "contactPage": "https://www.example.com/kontakt",
  "hasContactForm": true,
  "address": "Hauptstr. 1, 10115 Berlin, DE",
  "country": "DE",
  "emailDetails": [
    {
      "email": "info@example.com",
      "type": "generic",
      "relation": "same-domain",
      "foundAs": ["mailto-link", "page-text"],
      "foundOn": ["https://www.example.com/kontakt"],
      "domainAcceptsMail": true
    }
  ],
  "notes": null
}
```

| Field | What it holds |
| --- | --- |
| `email`, `phone` | The best email and the best phone number for reaching the company |
| `emails`, `phones`, `faxes` | Everything found, best first. Phones in international format |
| `emailDetails` | For every email: company mailbox or named person, whether it's on the site's own domain, how and where it was found, whether its domain can receive mail |
| `phoneDetails` | For every phone: fixed line or mobile, how and where it was found |
| `linkedin`, `facebook`, `instagram`, `x`, `youtube`, `tiktok`, `whatsapp`, `otherSocials` | The company's own profiles. Share buttons and single posts are left out |
| `companyName`, `address`, `country`, `language`, `description` | From the site's own data |
| `contactPage`, `hasContactForm` | Where the contact page is and whether it has a message form |
| `status`, `notes` | What happened, in plain words |
| `pagesRead` | The pages that were opened |

| `status` | Meaning |
| --- | --- |
| `contacts-found` | At least one email or phone |
| `social-links-only` | Only social profiles |
| `nothing-found` | The site opened, nothing to find |
| `blocked` | The site turned the tool away |
| `robots-disallowed` | robots.txt asks robots to stay out |
| `parked` | The domain is parked or for sale |
| `unreachable`, `error` | Offline, broken, or not a web page |
| `invalid-input` | The line isn't a web address |

On Apify, only `contacts-found` rows are charged.

## Input

```json
{
  "websites": ["gnu.org", "creativecommons.org", "wikimediafoundation.org"],
  "maxPagesPerWebsite": 6,
  "defaultCountry": "",
  "genericEmailsOnly": false,
  "checkEmailDomain": true
}
```

| Setting | Default | What it does |
| --- | --- | --- |
| `websites` | required | Domains or full addresses. Repeats are read once |
| `maxPagesPerWebsite` | 6 | The most pages to read on one website (1 to 15) |
| `defaultCountry` | empty | Two-letter country for phone numbers without a country code, when the site gives no hint |
| `genericEmailsOnly` | false | Return only shared mailboxes such as info@ or sales@ |
| `checkEmailDomain` | true | Check that each email's domain can receive mail (no message is sent) |
| `respectRobotsTxt` | true | Follow each site's robots.txt |
| `maxConcurrency` | 20 | Websites read at the same time. Each website is read one page at a time |

## How well it works

Measured on 18 December 2026 on 286 small-business websites in 13 cities in Europe, the United States and Australia (restaurants, hotels, pubs, pharmacies, museums, cafes). The list came from OpenStreetMap, where volunteers had recorded each business's own email, which gives an independent answer to compare with.

- 217 of the 286 websites (76%) could be opened. The rest turned automated visitors away (30), were offline or broken (34), or asked robots to stay out (5).
- Of the websites that opened, 94% gave an email or a phone number, 92% at least one email and 84% at least one phone.
- The email OpenStreetMap lists for the business was among the results for 64% of the opened websites. In the other cases the site showed a different address or none.
- A typical website took about three page loads.

## Limits

- **No JavaScript.** Pages are read as the server sends them. A site that builds its whole page in the browser returns little, and `notes` says so.
- **Blocked means blocked.** No proxies, no CAPTCHA solving, no pretending to be a browser. The tool identifies itself as `WebsiteContactExtractor`.
- **Local phone numbers need a country.** A number written without a country code is read using the site's country (from its domain ending, language or own data). Set `defaultCountry` if your list is from one country.
- **It isn't a mailbox verifier.** The optional check only tells you whether an email's domain can receive mail at all.
- It reads a handful of pages per website, not the whole site.

## Run it yourself

It's built and tested on Python 3.13.

```bash
git clone https://github.com/dryrunstudio/company-website-contact-finder
cd company-website-contact-finder
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

Write your input to `storage/key_value_stores/default/INPUT.json`, for example `{"websites": ["example.com"]}`, then run:

```bash
python -m contact_extractor
```

The results are written to `storage/datasets/default/`, one JSON file per website. Locally the tool logs that it ignores charge events; that only matters on Apify. With the [Apify CLI](https://docs.apify.com/cli) you can also run `apify run --input '{"websites": ["example.com"]}'`.

Tests: `pip install -r requirements-dev.txt`, then `pytest`.

## Using the results responsibly

The tool returns business contact details that companies publish themselves. An email address of a named person is still personal data in many countries. If you plan to email the addresses, the rules of the countries involved apply to you (for example GDPR and ePrivacy in Europe, CAN-SPAM in the United States). `genericEmailsOnly` leaves out addresses that look like a named person.

## License

The source is available under the [PolyForm Noncommercial License 1.0.0](LICENSE.md): free for personal, research, educational and non-profit use. For business use, run the [hosted version on Apify](https://apify.com/dryrunstudio/company-website-contact-finder).

## More from Dry Run Studio

- [Company Careers Job Finder](https://github.com/dryrunstudio/company-careers-job-finder): every open job at each company on a list, read from its own job board. [Hosted on Apify](https://apify.com/dryrunstudio/company-careers-job-finder).
- [Document to Text (OCR)](https://github.com/dryrunstudio/document-to-text-ocr): text and Markdown from PDFs, scans, Office files and images. [Hosted on Apify](https://apify.com/dryrunstudio/document-to-text-ocr).
