"""Reuse the same strict site build in navigation integration tests."""

import atexit
from functools import lru_cache
import os
import re
from pathlib import Path
import tempfile

from mkdocs.commands.build import build
from mkdocs.config import load_config


@lru_cache(maxsize=1)
def built_site():
    repository = Path(__file__).resolve().parents[1]
    existing_site = os.environ.get("KOSMIGEN_TEST_SITE_DIR")
    site_dir = existing_site
    if not existing_site:
        temporary = tempfile.TemporaryDirectory()
        atexit.register(temporary.cleanup)
        site_dir = temporary.name
    config = load_config(str(repository / "mkdocs.yml"), strict=True, site_dir=site_dir)
    if not existing_site:
        build(config)
    return Path(config.site_dir), config


def asset_paths(html):
    """Normalize content hashes when checking which page owns a style."""
    return re.sub(r"(?<=/)v-[0-9a-f]{20}-", "", html)
