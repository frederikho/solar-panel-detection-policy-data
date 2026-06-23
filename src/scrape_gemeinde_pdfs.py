#!/usr/bin/env python3
"""Scrape municipality (Gemeinde) PDFs for policy documents.

Consolidated, cleaned version with:
- DuckDuckGo retry/backoff
- Optional Bing page-visiting to extract PDF links
- Robust OpenAI client compatibility (pre/post 1.0)
- Logging configured via `src/logging_config.py` (writes to logs/)
"""
import argparse
import os
import sys
import time
import json
import logging
import re
import base64
from pathlib import Path
from urllib.parse import urljoin, urlparse, parse_qs, unquote
from collections import deque

LOG = logging.getLogger('scraper')
sleep = time.sleep

try:
    import requests
    import PyPDF2
    from bs4 import BeautifulSoup
except Exception:
    # ensure_deps will detect missing packages
    pass


def ensure_deps():
    missing = []
    for pkg in ('requests', 'bs4', 'PyPDF2', 'dotenv'):
        try:
            __import__(pkg if pkg != 'bs4' else 'bs4')
        except Exception:
            missing.append(pkg)
    if missing:
        print('Missing packages:', missing)
        print('Install: python3 -m pip install -r requirements.txt')
        sys.exit(2)


def load_gemeinden_from_csv(csv_path):
    import pandas as pd
    df = pd.read_csv(csv_path, dtype=str)
    if 'Gemeinde' not in df.columns:
        raise RuntimeError('CSV must contain a `Gemeinde` column')
    return sorted(df['Gemeinde'].dropna().unique().tolist())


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


def decode_bing_redirect(href: str) -> str:
    try:
        parsed = urlparse(href)
        qs = parse_qs(parsed.query)
        if 'u' in qs:
            uval = qs['u'][0]
            b = uval[2:] if uval.startswith('a1') else uval
            try:
                dec = base64.b64decode(b + '==').decode('utf-8')
                return dec
            except Exception:
                return unquote(uval)
    except Exception:
        pass
    return href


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
        # collect PDF links
        for m in re.findall(r'href=["\']([^"\']+\.pdf(?:\?[^"\']*)?)["\']', html, flags=re.I):
            pdfs.add(urljoin(url, m))
        for m in re.findall(r'(https?://[^"\'\s>]+\.pdf(?:\?[^\s>]+)?)', html, flags=re.I):
            pdfs.add(m)
        # find internal links to follow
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


def filter_pdf_urls(urls):
    return [u for u in urls if u.lower().endswith('.pdf') or '.pdf?' in u.lower()]


def robust_download(url, dest_path, session=None, retries=3, timeout=30):
    if session is None:
        session = requests.Session()
    for attempt in range(1, retries + 1):
        try:
            r = session.get(url, timeout=timeout, stream=True)
            r.raise_for_status()
            ctype = r.headers.get('content-type', '')
            if 'pdf' not in ctype.lower() and not url.lower().endswith('.pdf'):
                LOG.debug('URL does not look like PDF (content-type=%s): %s', ctype, url)
            with open(dest_path, 'wb') as f:
                for chunk in r.iter_content(chunk_size=8192):
                    if chunk:
                        f.write(chunk)
            return True
        except Exception as e:
            LOG.warning('Download attempt %d failed for %s: %s', attempt, url, e)
            sleep(2 ** attempt)
    return False


def extract_text_from_pdf(path, max_pages=20):
    try:
        reader = PyPDF2.PdfReader(str(path))
    except Exception as e:
        LOG.warning('Failed to open PDF %s: %s', path, e)
        return ''
    texts = []
    for i, page in enumerate(reader.pages):
        if i >= max_pages:
            break
        try:
            texts.append(page.extract_text() or '')
        except Exception:
            continue
    return '\n'.join(texts)


def call_llm_confirm_and_extract(openai_key, text_snippet, gemeinde, terms, model='gpt-3.5-turbo'):
    if not openai_key:
        LOG.info('No OPENAI key available; skipping LLM check')
        return {'confirmed': None, 'date': None, 'raw': None, 'matched_categories': []}
    try:
        import openai
    except Exception:
        LOG.warning('openai package missing; install with pip install openai')
        return {'confirmed': None, 'date': None, 'raw': None, 'matched_categories': []}

    terms_str = ', '.join(terms)
    messages = [
        {"role": "system", "content": "You are an assistant that reads municipal legal texts and extracts whether a document pertains to a given municipality and any of the specified search categories."},
        {"role": "user", "content": (
            f"Gemeinde: {gemeinde}\nSearch categories: {terms_str}\n\n"
            "Here is an excerpt from a PDF (this is the first 4 pages and may be partial).\n"
            "Answer in JSON with keys: confirmed (true if the document relates to any of the search categories for this municipality, false otherwise), "
            "matched_categories (list of search categories that match, empty if none), "
            "date (YYYY-MM-DD or year if only year), and explanation.\n\nExcerpt:\n" + text_snippet[:4000]
        )}
    ]

    try:
        # Prefer the new OpenAI client when available
        try:
            from openai import OpenAI
            client = OpenAI(api_key=openai_key)
            resp = client.chat.completions.create(model=model, messages=messages, max_tokens=512)
            # extract content robustly
            try:
                text = resp['choices'][0]['message']['content']
            except Exception:
                try:
                    choice = resp.choices[0]
                    if hasattr(choice, 'message'):
                        m = choice.message
                        if isinstance(m, dict):
                            text = m.get('content')
                        else:
                            text = getattr(m, 'content', None)
                    else:
                        text = getattr(choice, 'text', None) or (choice.get('text') if isinstance(choice, dict) else None)
                except Exception:
                    text = str(resp)
        except Exception:
            # Fall back to older openai package shape
            if hasattr(openai, 'ChatCompletion'):
                openai.api_key = openai_key
                resp = openai.ChatCompletion.create(model=model, messages=messages, max_tokens=512)
                text = resp['choices'][0]['message']['content']
            else:
                raise
    except Exception as e:
        LOG.warning('LLM call failed: %s', e)
        return {'confirmed': None, 'date': None, 'raw': None}

    # Try to parse JSON out of text
    jmatch = re.search(r'\{.*\}', text or '', re.S)
    if jmatch:
        try:
            parsed = json.loads(jmatch.group(0))
            return {'confirmed': parsed.get('confirmed'), 'date': parsed.get('date'), 'raw': text}
        except Exception:
            return {'confirmed': None, 'date': None, 'raw': text}
    low = (text or '').lower()
    confirmed = 'yes' in low or 'true' in low
    dmatch = re.search(r'(\d{4}-\d{2}-\d{2})', text or '')
    if not dmatch:
        ymatch = re.search(r'(20\d{2}|19\d{2})', text or '')
        date = ymatch.group(0) if ymatch else None
    else:
        date = dmatch.group(1)
    return {'confirmed': bool(confirmed), 'date': date, 'raw': text}


def safe_filename(value: str) -> str:
    return ''.join(c for c in value if c.isalnum() or c in (' ', '_', '-')).rstrip().replace(' ', '_')


def main():
    ensure_deps()
    parser = argparse.ArgumentParser()
    parser.add_argument('--term', default='Bauordnung', help='Search term (default: Bauordnung)')
    parser.add_argument('--terms', help='Comma-separated list of search terms (overrides --term)')
    parser.add_argument('--gemeinde', help='Process only this single Gemeinde (overrides CSV)')
    parser.add_argument('--max-docs', type=int, default=5, help='Max PDFs to try per Gemeinde')
    parser.add_argument('--csv', default='data/municipal_building_codes_Carattini_Figge_Gordan_Loeschel.csv', help='CSV to read Gemeinde list from')
    parser.add_argument('--outdir', default='data/gemeinde_docs', help='Output directory')
    parser.add_argument('--dry-run', action='store_true', help='Do not hit network or call LLM; just simulate')
    parser.add_argument('--resume', action='store_true', help='Resume from state file')
    parser.add_argument('--sample', type=int, default=0, help='Process only first N Gemeinden (for testing)')
    parser.add_argument('--max-results', type=int, default=20, help='Search results to fetch per query')
    parser.add_argument('--no-filetype', action='store_true', help='Do not append "filetype:pdf" to search queries')
    parser.add_argument('--visit-pages', action='store_true', help='Visit result pages (Bing) to extract PDF links when direct PDF results are not returned')
    args = parser.parse_args()

    try:
        from dotenv import load_dotenv as _load
        _load()
    except Exception:
        pass

    openai_key = os.environ.get('OPEN_AI_KEY') or os.environ.get('OPENAI_API_KEY')

    # Determine which Gemeinden to process
    if args.gemeinde:
        gemeinden = [args.gemeinde]
    else:
        gemeinden = load_gemeinden_from_csv(args.csv)
        if args.sample > 0:
            gemeinden = gemeinden[:args.sample]

    # Determine search terms: --terms overrides single --term
    if args.terms:
        terms = [t.strip() for t in args.terms.split(',') if t.strip()]
    else:
        terms = [args.term]

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    state_file = outdir / 'state.json'
    state = {'processed': {}}
    if args.resume and state_file.exists():
        try:
            state = json.loads(state_file.read_text(encoding='utf-8'))
        except Exception:
            state = {'processed': {}}

    session = requests.Session() if not args.dry_run else None

    try:
        for g in gemeinden:
            if g in state.get('processed', {}):
                LOG.info('Skipping already-processed Gemeinde: %s', g)
                continue
            LOG.info('Processing Gemeinde: %s', g)
            gslug = safe_filename(g)
            gdir = outdir / gslug
            gdir.mkdir(parents=True, exist_ok=True)
            metadata = []

            # Search for each term separately and collect unique PDF URLs
            pdf_urls = []
            pages_all = []
            if args.dry_run:
                pdf_urls = []
            else:
                for term in terms:
                    query = f"{g} {term}"
                    if not args.no_filetype:
                        query = query + ' filetype:pdf'
                    LOG.info('Search query: %s', query)
                    # DuckDuckGo HTML search (may timeout in some environments)
                    urls = search_duckduckgo_html(query, max_results=args.max_results, session=session)
                    term_pdf_urls = filter_pdf_urls(urls)
                    for pu in term_pdf_urls:
                        if pu not in pdf_urls:
                            pdf_urls.append(pu)
                    # If no direct PDF hits for this term, visit pages via Bing
                    if (not term_pdf_urls) and args.visit_pages:
                        pages = search_bing_pages(query, max_results=args.max_results, session=session)
                        pages_all.extend(pages)
                        for p in pages:
                            page_pdfs = extract_pdf_links_from_page(p, session=session)
                            for pu in page_pdfs:
                                if pu not in pdf_urls:
                                    pdf_urls.append(pu)
                    # If nothing found and we used filetype filtering, retry without it
                    if (not pdf_urls) and (not args.no_filetype):
                        LOG.info('No PDFs found using filetype filter; retrying without filetype for %s', g)
                        for term in terms:
                            query = f"{g} {term}"
                            LOG.info('Retry search query (no filetype): %s', query)
                            urls = search_duckduckgo_html(query, max_results=args.max_results, session=session)
                            term_pdf_urls = filter_pdf_urls(urls)
                            for pu in term_pdf_urls:
                                if pu not in pdf_urls:
                                    pdf_urls.append(pu)
                            if (not term_pdf_urls) and args.visit_pages:
                                pages = search_bing_pages(query, max_results=args.max_results, session=session)
                                for p in pages:
                                    page_pdfs = extract_pdf_links_from_page(p, session=session)
                                    for pu in page_pdfs:
                                        if pu not in pdf_urls:
                                            pdf_urls.append(pu)
                    # If still nothing found, try site-limited searches on discovered domains
                    if (not pdf_urls) and pages_all:
                        domains = set()
                        for p in pages_all:
                            try:
                                d = urlparse(p).netloc
                                if d.startswith('www.'):
                                    d = d[4:]
                                domains.add(d)
                            except Exception:
                                continue
                        for domain in domains:
                            for term in terms:
                                squery = f"site:{domain} {term}"
                                if not args.no_filetype:
                                    squery = squery + ' filetype:pdf'
                                LOG.info('Site-limited search: %s', squery)
                                urls = search_bing_pages(squery, max_results=args.max_results, session=session)
                                for u in urls:
                                    if u not in pdf_urls and u.lower().endswith('.pdf'):
                                        pdf_urls.append(u)
                    # Final fallback: crawl the municipality site for PDF links
                    if (not pdf_urls):
                        for domain in domains:
                            start_url = 'https://' + domain
                            LOG.info('Crawling site for PDFs: %s (max_pages=200)', start_url)
                            try:
                                site_pdfs = crawl_site_for_pdfs(start_url, session=session, max_pages=200)
                                for sp in site_pdfs:
                                    if sp not in pdf_urls:
                                        pdf_urls.append(sp)
                            except Exception as e:
                                LOG.debug('Site crawl failed for %s: %s', domain, e)
                        # also try sitemap parsing for PDFs
                        if (not pdf_urls):
                            for domain in domains:
                                try:
                                    LOG.info('Checking sitemap for PDFs on: %s', domain)
                                    sm = fetch_sitemap_pdfs(domain, session=session)
                                    for p in sm:
                                        if p not in pdf_urls:
                                            pdf_urls.append(p)
                                except Exception as e:
                                    LOG.debug('Sitemap check failed for %s: %s', domain, e)

            tried = 0
            try:
                for u in pdf_urls:
                    if tried >= args.max_docs:
                        break
                    tried += 1
                    fname = urlparse(u).path.split('/')[-1]
                    if not fname.lower().endswith('.pdf'):
                        fname = f'doc_{tried}.pdf'
                    dest = gdir / fname
                    success = False
                    if args.dry_run:
                        LOG.info('[dry-run] would download: %s -> %s', u, dest)
                    else:
                        success = robust_download(u, dest, session=session)
                        if success:
                            try:
                                size = dest.stat().st_size
                                LOG.info('Saved PDF: %s (%d bytes)', dest, size)
                            except Exception:
                                LOG.info('Saved PDF: %s', dest)
                    snippet = ''
                    if success or args.dry_run:
                        if not args.dry_run:
                            # Extract only first 4 pages for LLM to keep prompts short
                            snippet = extract_text_from_pdf(dest, max_pages=4)
                        # For multi-term searches, include the term in metadata and LLM prompt
                        confirmed_for_any_term = False
                        for term in terms:
                            llm_result = call_llm_confirm_and_extract(openai_key, snippet, g, term)
                            # Log the LLM raw output (truncated) and structured result
                            raw = llm_result.get('raw') if isinstance(llm_result, dict) else None
                            if raw:
                                LOG.debug('LLM raw output (truncated) for %s (term=%s): %s', u, term, (raw[:2000] + '...') if len(raw) > 2000 else raw)
                            LOG.info('LLM result for %s (term=%s): confirmed=%s date=%s', u, term, llm_result.get('confirmed'), llm_result.get('date'))
                            meta = {'url': u, 'file': str(dest), 'term': term, 'llm': llm_result}
                            metadata.append(meta)
                            if llm_result.get('confirmed'):
                                LOG.info('LLM confirmed document for %s (term=%s): %s', g, term, u)
                                confirmed_for_any_term = True
                                break
                        # stop trying more PDFs if confirmed for any term
                        if confirmed_for_any_term or any((m.get('llm', {}).get('confirmed') for m in metadata)):
                            break
                if not pdf_urls:
                    LOG.info('No PDF URLs found for %s (query=%s)', g, query)
            except Exception as e:
                LOG.exception('Error processing PDFs for %s: %s', g, e)
            finally:
                try:
                    meta_path = gdir / 'metadata.json'
                    meta_path.write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding='utf-8')
                    LOG.info('Wrote metadata for %s: %s (items=%d)', g, meta_path, len(metadata))
                except Exception:
                    LOG.exception('Failed to write metadata for %s', g)
                state['processed'][g] = {'time': time.time(), 'found': len(metadata)}
                try:
                    state_file.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding='utf-8')
                except Exception:
                    LOG.exception('Failed to write state file')
    except KeyboardInterrupt:
        LOG.warning('KeyboardInterrupt received — saving state and exiting')
        try:
            state_file.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding='utf-8')
        except Exception:
            LOG.exception('Failed to write state file on KeyboardInterrupt')
        raise


if __name__ == '__main__':
    # ensure logs directory exists and configure logging
    import logging_config
    logging_config.configure_logging(log_dir=Path('logs'), log_name='scraper.log')
    main()
