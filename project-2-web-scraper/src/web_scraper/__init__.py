"""Project 2: a professional, polite web scraper (learning project)."""

import sys

from web_scraper.cli import main as _cli_main


def main() -> None:
    """Console-script entry point (see [project.scripts] in pyproject.toml)."""
    sys.exit(_cli_main())
