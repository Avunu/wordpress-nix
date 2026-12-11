"""Reading ``.github/wordpress-nix.json``, whichever wrote it.

``wordpress-init --migrate`` writes ``name`` and ``home``; ``wordpress-nix sync``, which
owns the file once a site is synced, writes ``slug`` and ``homeUrl``. Either is read.
"""

from typing import Any


def site_home(site: dict[str, Any]) -> str:
    return site.get("home") or site.get("homeUrl") or ""


def site_name(site: dict[str, Any]) -> str:
    return site.get("name") or site.get("slug") or ""
