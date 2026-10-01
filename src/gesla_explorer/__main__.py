"""Allows ``python -m gesla_explorer <command>``."""
from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
