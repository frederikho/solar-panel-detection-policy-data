Scraper for Gemeinde policy PDFs

Files:
- `scripts/scrape_gemeinde_pdfs.py`: main scraper. Supports `--dry-run` for testing without network or LLM.
- `requirements.txt`: Python dependencies.

Quick start (dry-run):

```bash
python3 scripts/scrape_gemeinde_pdfs.py --term Bauordnung --dry-run --sample 5
```

Full run example (will use internet and your OpenAI key from `.env`):

```bash
# put your OPEN_AI_KEY into a .env file in the repo root, e.g. OPEN_AI_KEY=sk-...
python3 scripts/scrape_gemeinde_pdfs.py --term Bauordnung --max-docs 5 --sample 50
```

The script saves per-Gemeinde directories under `data/gemeinde_docs/` with PDFs and `metadata.json`.
