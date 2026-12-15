"""The terms version and address agree across the page and both apps (#324).

Each app stores the version a user accepted and asks again when its own
constant differs. If a release bumped `docs/terms.html` and only one app,
the other would keep treating an acceptance of the old text as current, so
the three must change together. Same idea as
`tests/test_counter_schema_parity.py`.
"""

from __future__ import annotations

import re
from pathlib import Path

from like_spotify.hosts import _common

ROOT = Path(__file__).resolve().parent.parent
TERMS_PAGE = ROOT / "docs" / "terms.html"
APP_CONSTANTS = ROOT / "lib" / "core" / "app_constants.dart"


def _page_version() -> str:
    html = TERMS_PAGE.read_text(encoding="utf-8")
    found = re.findall(r'<meta name="terms-version" content="([^"]+)">', html)
    assert len(found) == 1, f"expected one terms-version meta, found {found}"
    return found[0]


def _dart_constant(name: str) -> str:
    source = APP_CONSTANTS.read_text(encoding="utf-8")
    found = re.findall(rf"static const {name} =\s*'([^']+)';", source)
    assert len(found) == 1, f"expected one AppConstants.{name}, found {found}"
    return found[0]


def test_both_apps_ask_for_the_version_the_page_shows() -> None:
    page = _page_version()

    assert _dart_constant("termsVersion") == page
    assert _common.TERMS_VERSION == page
    # The visible header names the same version the apps compare against.
    assert f"version {page}" in TERMS_PAGE.read_text(encoding="utf-8")


def test_both_apps_link_the_published_terms_page() -> None:
    # The page's own canonical address, where GitHub Pages serves docs/.
    url = "https://osasuwu.github.io/like-current-song/terms.html"
    assert f'<link rel="canonical" href="{url}">' in TERMS_PAGE.read_text(encoding="utf-8")

    assert _dart_constant("termsUrl") == url
    assert _common.TERMS_URL == url
