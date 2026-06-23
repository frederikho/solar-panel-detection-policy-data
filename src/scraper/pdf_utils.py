import logging
import time

import PyPDF2
import requests

LOG = logging.getLogger(__name__)
sleep = time.sleep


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
