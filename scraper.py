"""
Scraper for the Bellhaven Senior Living website.

Returns one dict per community with:
  name, url, street, city, state, zip, care_offerings (list), phone, administrator

Strategy:
  1. Collect community detail links from the paginated /communities directory
     (following the "Next" pager) AND from the homepage notice block, so a
     brand-new community that is announced before it hits the directory is
     still picked up.
  2. Visit each detail page and parse the <dl class="detail"> block.

The site is server-rendered static HTML, so BeautifulSoup is enough; no
headless browser is required.
"""

import os
import re
import time
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin

SITE = os.environ.get(
    "CRM_SITE", "https://analyst-assessment-production.up.railway.app"
).rstrip("/")


def _get(url):
    r = requests.get(url, timeout=30)
    r.raise_for_status()
    return r.text


def _detail_links_from(html, base):
    """Every /communities/<slug> link on a page."""
    soup = BeautifulSoup(html, "html.parser")
    links = set()
    for a in soup.select("a[href]"):
        href = a["href"]
        if re.match(r"^/communities/[^/?]+$", href):
            links.add(urljoin(base, href))
    return links


def collect_detail_urls(site=SITE):
    urls = set()
    # Homepage (catches "new this year" announcements not yet in the directory).
    try:
        urls |= _detail_links_from(_get(site + "/"), site)
    except Exception:
        pass
    # Paginated directory.
    url = site + "/communities"
    seen_pages = set()
    while url and url not in seen_pages:
        seen_pages.add(url)
        html = _get(url)
        urls |= _detail_links_from(html, site)
        soup = BeautifulSoup(html, "html.parser")
        nxt = None
        for a in soup.select(".pager a[href]"):
            if "Next" in a.get_text():
                nxt = urljoin(site, a["href"])
        url = nxt
    return sorted(urls)


def parse_detail(html, url=""):
    soup = BeautifulSoup(html, "html.parser")
    h1 = soup.select_one("h1")
    loc = {
        "name": h1.get_text(strip=True) if h1 else "",
        "url": url,
        "street": "",
        "city": "",
        "state": "",
        "zip": "",
        "care_offerings": [],
        "phone": "",
        "administrator": "",
    }
    dl = soup.select_one("dl.detail")
    if not dl:
        return loc
    dts = dl.select("dt")
    dds = dl.select("dd")
    for dt, dd in zip(dts, dds):
        key = dt.get_text(strip=True).lower()
        if key == "address":
            # "<street><br>City, ST ZIP"
            lines = [x.strip() for x in dd.get_text("\n", strip=True).split("\n") if x.strip()]
            if lines:
                loc["street"] = lines[0]
            if len(lines) > 1:
                m = re.match(r"(.+),\s*([A-Za-z]{2})\s*(\d{5})", lines[1])
                if m:
                    loc["city"], loc["state"], loc["zip"] = (
                        m.group(1).strip(),
                        m.group(2).upper(),
                        m.group(3),
                    )
        elif key.startswith("care"):
            loc["care_offerings"] = [b.get_text(strip=True) for b in dd.select(".badge")]
        elif key == "phone":
            loc["phone"] = dd.get_text(strip=True)
        elif key.startswith("admin"):
            loc["administrator"] = dd.get_text(strip=True)
    return loc


def scrape_locations(site=SITE, polite_delay=0.0):
    locations = []
    for url in collect_detail_urls(site):
        locations.append(parse_detail(_get(url), url))
        if polite_delay:
            time.sleep(polite_delay)
    return locations


if __name__ == "__main__":
    import json

    locs = scrape_locations()
    print(f"Scraped {len(locs)} communities")
    print(json.dumps(locs[:3], indent=2))
