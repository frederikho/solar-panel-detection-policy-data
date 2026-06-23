import sys
import logging
import base64
from urllib.parse import urlparse, parse_qs, unquote

LOG = logging.getLogger(__name__)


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


def safe_filename(value: str) -> str:
    return ''.join(c for c in value if c.isalnum() or c in (' ', '_', '-')).rstrip().replace(' ', '_')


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


def load_gemeinden_from_csv(csv_path):
    import pandas as pd
    df = pd.read_csv(csv_path, dtype=str)
    if 'Gemeinde' not in df.columns:
        raise RuntimeError('CSV must contain a `Gemeinde` column')
    return sorted(df['Gemeinde'].dropna().unique().tolist())


def filter_pdf_urls(urls):
    return [u for u in urls if u.lower().endswith('.pdf') or '.pdf?' in u.lower()]
