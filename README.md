Scraper for Gemeinde policy PDFs

```
src/
├── logging.py                  # logging configuration (RotatingFileHandler + console)
├── convert_dta.py
└── scraper/
    ├── __init__.py             # package init
    ├── __main__.py             # entry point for `python -m src.scraper`
    ├── main.py                 # CLI args, orchestration loop
    ├── utils.py                # helpers (deps, filename sanitization, CSV loading)
    ├── search.py               # search engines (DuckDuckGo, Bing, crawling, sitemap)
    ├── pdf_utils.py            # PDF download + text extraction
    └── llm.py                  # LLM confirmation + date extraction
```

Supports `--dry-run` for testing without network or LLM calls.

## Search categories

The following 11 document types are searched by default. When the LLM confirms a match, the PDF is renamed to the matched category name.

| German term | English translation |
|---|---|
| Bauordnung | Building code |
| Bausatzung | Building statutes |
| Bauleitplan | Zoning plan |
| Gestaltungssatzung | Design statutes |
| Gestaltungsrichtlinie | Design guidelines |
| Gestaltungsleitfaden | Design guidelines |
| Baugestaltungsordnung | Building design code |
| Stadtbildsatzung | Cityscape statutes |
| Ortsgestaltungssatzung | (place) Design statutes |
| Abstandsflaechensatzung | Clearance area statutes |
| Aussenbereichssatzung | Outskirt/exterior statutes |

Use `--term` to search a single category, or `--terms` to specify a custom comma-separated list.

## Examples

Quick start (dry-run):

```bash
python -m src.scraper --dry-run --sample 5
```

Full run (uses internet + OpenAI key from `.env`):

```bash
# put your OPEN_AI_KEY into a .env file in the repo root, e.g. OPEN_AI_KEY=sk-...
python -m src.scraper --max-docs 5 --sample 50
```

Single category:

```bash
python -m src.scraper --term Bauordnung --max-docs 5 --sample 50
```

Custom categories with page-visiting fallback:

```bash
python -m src.scraper --gemeinde "Lüdinghausen" --terms "Gestaltungssatzung,Bauordnung" --visit-pages --max-docs 3
```

## Output

Per-Gemeinde results are saved under `data/gemeinde_docs/` with PDFs and `metadata.json`. Confirmed PDFs are renamed to their matched category (e.g. `Gestaltungssatzung.pdf`).
