from .main import main

if __name__ == '__main__':
    from pathlib import Path
    import importlib.util
    _src_dir = Path(__file__).resolve().parent.parent
    _spec = importlib.util.spec_from_file_location("_logging_mod", _src_dir / "logging.py")
    _logging_mod = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_logging_mod)
    _logging_mod.configure_logging(log_dir=Path('logs'), log_name='scraper.log')
    main()
