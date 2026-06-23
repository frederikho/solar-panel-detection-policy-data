#!/usr/bin/env python3
"""Scrape municipality (Gemeinde) PDFs for policy documents."""
import argparse
import json
import logging
import os
import time
from pathlib import Path
from urllib.parse import urlparse

import requests

from .utils import ensure_deps, safe_filename, load_gemeinden_from_csv, filter_pdf_urls
from .search import (
    search_duckduckgo_html,
    search_bing_pages,
    extract_pdf_links_from_page,
    crawl_site_for_pdfs,
    fetch_sitemap_pdfs,
)
from .pdf_utils import robust_download, extract_text_from_pdf
from .llm import call_llm_confirm_and_extract

LOG = logging.getLogger(__name__)

DEFAULT_TERMS = [
    'Bauordnung',
    'Bausatzung',
    'Bauleitplan',
    'Gestaltungssatzung',
    'Gestaltungsrichtlinie',
    'Gestaltungsleitfaden',
    'Baugestaltungsordnung',
    'Stadtbildsatzung',
    'Ortsgestaltungssatzung',
    'Abstandsflaechensatzung',
    'Aussenbereichssatzung',
]


def main():
    ensure_deps()
    parser = argparse.ArgumentParser()
    parser.add_argument('--term', help='Single search term (overrides default multi-term list)')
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

    if args.gemeinde:
        gemeinden = [args.gemeinde]
    else:
        gemeinden = load_gemeinden_from_csv(args.csv)
        if args.sample > 0:
            gemeinden = gemeinden[:args.sample]

    if args.terms:
        terms = [t.strip() for t in args.terms.split(',') if t.strip()]
    elif args.term:
        terms = [args.term]
    else:
        terms = DEFAULT_TERMS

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

            pdf_urls = []
            pages_all = []
            query = ''
            if args.dry_run:
                pdf_urls = []
            else:
                for term in terms:
                    query = f"{g} {term}"
                    if not args.no_filetype:
                        query = query + ' filetype:pdf'
                    LOG.info('Search query: %s', query)
                    urls = search_duckduckgo_html(query, max_results=args.max_results, session=session)
                    term_pdf_urls = filter_pdf_urls(urls)
                    for pu in term_pdf_urls:
                        if pu not in pdf_urls:
                            pdf_urls.append(pu)
                    if (not term_pdf_urls) and args.visit_pages:
                        pages = search_bing_pages(query, max_results=args.max_results, session=session)
                        pages_all.extend(pages)
                        for p in pages:
                            page_pdfs = extract_pdf_links_from_page(p, session=session)
                            for pu in page_pdfs:
                                if pu not in pdf_urls:
                                    pdf_urls.append(pu)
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
                            snippet = extract_text_from_pdf(dest, max_pages=4)
                        llm_result = call_llm_confirm_and_extract(openai_key, snippet, g, terms)
                        raw = llm_result.get('raw') if isinstance(llm_result, dict) else None
                        if raw:
                            LOG.debug('LLM raw output (truncated) for %s: %s', u, (raw[:2000] + '...') if len(raw) > 2000 else raw)
                        matched = llm_result.get('matched_categories', [])
                        LOG.info('LLM result for %s: confirmed=%s date=%s matched_categories=%s', u, llm_result.get('confirmed'), llm_result.get('date'), matched)
                        if llm_result.get('confirmed') and matched and not args.dry_run:
                            new_name = safe_filename('+'.join(matched)) + '.pdf'
                            new_dest = gdir / new_name
                            if new_dest != dest:
                                if new_dest.exists():
                                    new_dest = gdir / f"{new_name.rsplit('.', 1)[0]}_{tried}.pdf"
                                dest.rename(new_dest)
                                dest = new_dest
                                LOG.info('Renamed PDF to %s', dest)
                        meta = {'url': u, 'file': str(dest), 'terms': terms, 'matched_categories': matched, 'llm': llm_result}
                        metadata.append(meta)
                        if llm_result.get('confirmed'):
                            LOG.info('LLM confirmed document for %s (matched=%s): %s', g, matched, u)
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
    import importlib.util
    _src_dir = Path(__file__).resolve().parent.parent
    _spec = importlib.util.spec_from_file_location("_logging_mod", _src_dir / "logging.py")
    _logging_mod = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_logging_mod)
    _logging_mod.configure_logging(log_dir=Path('logs'), log_name='scraper.log')
    main()
