"""Fetch and parse each tracker's Peers and Hit & Run pages.

Politeness: one request at a time per site with a minimum gap between them,
a browser User-Agent, no retries within a cycle. A failure raises; the
caller keeps its last good snapshot and tries again next cycle.
"""

import logging
import random
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlparse

import requests

from trackie.config import TrackerConfig
from trackie.parsers import HnrPage, ParseError, PeersPage
from trackie.sites import Site

log = logging.getLogger(__name__)

_PROFILE_LINK = re.compile(r'href="/u/(\d+)"')
_USER_PARAM = re.compile(r"([?&;]u=)\d+")
_PASSWORD_FIELD = re.compile(r"<input[^>]+type=[\"']?password", re.IGNORECASE)
_CLOUDFLARE = ("cf-chl", "challenge-platform", "Just a moment...")
# Both sites show 100 Peers rows a page: this allows 2,000 torrents, and stops a pager loop
MAX_PEERS_PAGES = 20


class FetchError(Exception):
    """The site could not be read this cycle: network, server or Cloudflare."""


class AuthError(FetchError):
    """The site answered with a login page: the cookie is missing, wrong or expired."""


@dataclass(frozen=True)
class TrackerPages:
    tracker: str
    user_id: int
    peers: PeersPage
    hnr: HnrPage
    fetched_at: datetime


class SiteClient:
    def __init__(
        self,
        site: Site,
        cfg: TrackerConfig,
        timeout_s: float = 30,
        session: requests.Session | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.site = site
        self.cfg = cfg
        self.timeout_s = timeout_s
        self.session = session or requests.Session()
        # The one place the cookie is revealed: the header the site reads
        self.session.headers.update({"User-Agent": cfg.user_agent, "Cookie": cfg.cookie.reveal()})
        self._clock = clock
        self._sleep = sleep
        self._last_request: float | None = None

    def _wait_turn(self) -> None:
        if self._last_request is None:
            return
        # Politeness jitter, not security: random is right here
        gap = self.cfg.request_gap_s + random.uniform(0, self.cfg.request_gap_s / 2)  # noqa: S311
        wait = self._last_request + gap - self._clock()
        if wait > 0:
            self._sleep(wait)

    def get(self, path: str) -> str:
        self._wait_turn()
        url = f"{self.cfg.base_url}{path}"
        # Messages end up in logs and /health: keep the user ID out of them
        shown = _USER_PARAM.sub(r"\1…", path)
        try:
            resp = self.session.get(url, timeout=self.timeout_s)
        except requests.RequestException as e:
            # The exception text can include the URL but never the headers
            raise FetchError(f"{self.site.name}: {type(e).__name__} fetching {shown}") from None
        finally:
            self._last_request = self._clock()

        body = resp.text
        final_path = urlparse(resp.url).path.lower()
        if "login" in final_path or _PASSWORD_FIELD.search(body):
            raise AuthError(
                f"{self.site.name}: got a login page for {shown}; cookie rejected or expired"
            )
        if any(marker in body for marker in _CLOUDFLARE):
            raise FetchError(f"{self.site.name}: Cloudflare challenge on {shown}")
        if resp.status_code >= 400:
            raise FetchError(f"{self.site.name}: HTTP {resp.status_code} for {shown}")
        log.debug("%s: fetched %s (%d bytes)", self.site.name, shown, len(body))
        return body

    def _peers(self, path: str) -> PeersPage:
        """All of the Peers pages, joined: the account header comes from the first."""
        first = page = self.site.parse_peers(self.get(path))
        rows = {r.tracker_id: r for r in first.rows}
        fetched = 1
        while page.next_page is not None:
            if fetched >= MAX_PEERS_PAGES or page.next_page <= fetched:
                raise ParseError(
                    f"{self.site.name}: Peers pager asks for page {page.next_page} "
                    f"after {fetched} pages"
                )
            sep = "&" if "?" in path else "?"
            page = self.site.parse_peers(self.get(f"{path}{sep}p={page.next_page}"))
            fetched += 1
            # A torrent can move to the next page between requests: keep its first row
            for row in page.rows:
                rows.setdefault(row.tracker_id, row)
        return PeersPage(account=first.account, rows=list(rows.values()))

    def fetch(self) -> TrackerPages:
        """H&R first: it needs no user ID, and its header reveals the ID for Peers."""
        hnr_html = self.get(self.site.hnr_path)
        hnr = self.site.parse_hnr(hnr_html)

        user_id = self.cfg.user_id
        if user_id is None:
            m = _PROFILE_LINK.search(hnr_html)
            if not m:
                raise ParseError(f"{self.site.name}: no profile link to read the user ID from")
            user_id = int(m.group(1))

        peers = self._peers(self.site.peers_path.format(uid=user_id))
        return TrackerPages(
            tracker=self.site.key,
            user_id=user_id,
            peers=peers,
            hnr=hnr,
            fetched_at=datetime.now(UTC),
        )
