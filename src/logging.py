import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path


def configure_logging(log_dir='logs', log_name='scraper.log', level=logging.INFO):
    """Configure root and file logging. Creates `log_dir` if missing."""
    p = Path(log_dir)
    p.mkdir(parents=True, exist_ok=True)

    root = logging.getLogger()
    root.setLevel(level)

    # avoid adding duplicate handlers when called multiple times
    if any(isinstance(h, RotatingFileHandler) and h.baseFilename.endswith(log_name) for h in root.handlers if hasattr(h, 'baseFilename')):
        return

    # Console handler
    ch = logging.StreamHandler()
    ch.setLevel(level)
    ch.setFormatter(logging.Formatter('%(levelname)s %(message)s'))
    root.addHandler(ch)

    # Rotating file handler
    fh = RotatingFileHandler(p / log_name, maxBytes=5 * 1024 * 1024, backupCount=5, encoding='utf-8')
    fh.setLevel(level)
    fh.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(name)s %(message)s'))
    root.addHandler(fh)
