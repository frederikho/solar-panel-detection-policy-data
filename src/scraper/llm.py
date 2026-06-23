import json
import logging
import re

LOG = logging.getLogger(__name__)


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
        try:
            from openai import OpenAI
            client = OpenAI(api_key=openai_key)
            resp = client.chat.completions.create(model=model, messages=messages, max_tokens=512)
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
            if hasattr(openai, 'ChatCompletion'):
                openai.api_key = openai_key
                resp = openai.ChatCompletion.create(model=model, messages=messages, max_tokens=512)
                text = resp['choices'][0]['message']['content']
            else:
                raise
    except Exception as e:
        LOG.warning('LLM call failed: %s', e)
        return {'confirmed': None, 'date': None, 'matched_categories': [], 'raw': None}

    jmatch = re.search(r'\{.*\}', text or '', re.S)
    if jmatch:
        try:
            parsed = json.loads(jmatch.group(0))
            return {'confirmed': parsed.get('confirmed'), 'date': parsed.get('date'), 'matched_categories': parsed.get('matched_categories', []), 'raw': text}
        except Exception:
            return {'confirmed': None, 'date': None, 'matched_categories': [], 'raw': text}
    low = (text or '').lower()
    confirmed = 'yes' in low or 'true' in low
    dmatch = re.search(r'(\d{4}-\d{2}-\d{2})', text or '')
    if not dmatch:
        ymatch = re.search(r'(20\d{2}|19\d{2})', text or '')
        date = ymatch.group(0) if ymatch else None
    else:
        date = dmatch.group(1)
    return {'confirmed': bool(confirmed), 'date': date, 'matched_categories': [], 'raw': text}
