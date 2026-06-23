import logging
import re
import time
from collections import deque
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from .utils import decode_bing_redirect

LOG = logging.getLogger(__name__)
sleep = time.sleep


def search_duckduckgo_html(query, max_results=20, session=None, backoff=1.0):
    if session is None:
        session = requests.Session()
    session.headers.update({'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'})
    base = 'https://html.duckduckgo.com/html/'
    params = {'q': query}
    attempts = 3
    for attempt in range(1, attempts + 1):
        try:
            r = session.post(base, data=params, timeout=15)
            r.raise_for_status()
            break
        except Exception as e:
            LOG.warning('DuckDuckGo search attempt %d failed: %s', attempt, e)
            if attempt == attempts:
                LOG.info('DuckDuckGo search failed after %d attempts', attempts)
                return []
            sleep(backoff * (2 ** (attempt - 1)))
    soup = BeautifulSoup(r.text, 'html.parser')
    links = []
    for a in soup.select('a.result__a'):
        href = a.get('href')
        if href:
            links.append(href)
            if len(links) >= max_results:
                break
    if not links:
        for a in soup.find_all('a'):
            href = a.get('href')
            if href and href.startswith('http'):
                links.append(href)
                if len(links) >= max_results:
                    break
    return links


def search_bing_pages(query, max_results=20, session=None):
    if session is None:
        session = requests.Session()
    base = 'https://www.bing.com/search'
    try:
        r = session.get(base, params={'q': query, 'count': max_results}, timeout=15)
        r.raise_for_status()
    except Exception as e:
        LOG.warning('Bing search failed: %s', e)
        return []
    soup = BeautifulSoup(r.text, 'html.parser')
    links = []
    for a in soup.select('li.b_algo h2 a'):
        href = a.get('href')
        if not href:
            continue
        real = decode_bing_redirect(href)
        links.append(real)
        if len(links) >= max_results:
            break
    return links


def extract_pdf_links_from_page(url, session=None):
    if session is None:
        session = requests.Session()
    try:
        r = session.get(url, timeout=15)
        r.raise_for_status()
    except Exception as e:
        LOG.debug('Failed to fetch page %s: %s', url, e)
        return []
    html = r.text
    found = set()
    for m in re.findall(r'href=["\']([^"\']+\.pdf(?:\?[^"\']*)?)["\']', html, flags=re.I):
        found.add(urljoin(url, m))
    for m in re.findall(r'(https?://[^"\'\s>]+\.pdf(?:\?[^\s>]+)?)', html, flags=re.I):
        found.add(m)
    return list(found)


def crawl_site_for_pdfs(start_url, session=None, max_pages=200):
    if session is None:
        session = requests.Session()
    q = deque([start_url])
    visited = set()
    pdfs = set()
    pages = 0
    root_netloc = urlparse(start_url).netloc
    headers = {'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64)'}
    while q and pages < max_pages:
        url = q.popleft()
        if url in visited:
            continue
        visited.add(url)
        pages += 1
        try:
            r = session.get(url, timeout=15, headers=headers)
            r.raise_for_status()
            html = r.text
        except Exception:
            continue
        for m in re.findall(r'href=["\']([^"\']+\.pdf(?:\?[^"\']*)?)["\']', html, flags=re.I):
            pdfs.add(urljoin(url, m))
        for m in re.findall(r'(https?://[^"\'\s>]+\.pdf(?:\?[^\s>]+)?)', html, flags=re.I):
            pdfs.add(m)
        for a in re.findall(r'href=["\']([^"\']+)["\']', html, flags=re.I):
            href = a.strip()
            if href.startswith('#'):
                continue
            joined = urljoin(url, href)
            parsed = urlparse(joined)
            if parsed.netloc and parsed.netloc.endswith(root_netloc):
                if joined not in visited:
                    q.append(joined)
    return list(pdfs)


def fetch_sitemap_pdfs(domain, session=None):
    if session is None:
        session = requests.Session()
    candidates = [f'https://{domain}/sitemap.xml', f'https://{domain}/sitemap_index.xml']
    pdfs = set()
    for s in candidates:
        try:
            r = session.get(s, timeout=15)
            if r.status_code != 200:
                continue
            for m in re.findall(r'<loc>([^<]+)</loc>', r.text, flags=re.I):
                if m.lower().endswith('.pdf'):
                    pdfs.add(m)
        except Exception:
            continue
    return list(pdfs)
