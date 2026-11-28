"""TorrentDay: Peers (/peers?u=<uid>) and Hit & Run (/seed_back.php) pages.

The site was redesigned by 2026-11-28, and both layouts are parsed:

- header stats: tdh-stat items (before: ub-stat);
- Peers: a single table.tdm-pr-table with a Status pill per row, 100 rows a page
  (before: one tdm-peers-card section per role);
- Hit & Run: a table.tsb-table under a heading giving the count (before: a
  tdm-seedback__table).
"""

import re

from bs4 import BeautifulSoup, Tag

from trackie.parsers.common import (
    PRIVATE_COLUMNS,
    cell,
    duration,
    header_index,
    is_truncated,
    next_page,
    page_position,
    percent,
    require_columns,
    seed_time,
    session_lifetime,
    size,
    soup,
    stacked_seed_time,
    stacked_transfer,
    text,
    tracker_id,
)
from trackie.parsers.models import AccountStats, HnrPage, HnrRow, ParseError, PeerRow, PeersPage
from trackie.units import parse_number

_PEERS_ID = re.compile(r"[?;&]t=(\d+)")
_HNR_ID = re.compile(r"details\.php\?id=(\d+)")
_T_PATH = re.compile(r"/t/(\d+)")
_TORRENT_PHP = re.compile(r"/torrent\.php\?id=(\d+)")
_BRACKETED = re.compile(r"\((\d[\d,]*)\)")
_INT = re.compile(r"\d+")
_BP = re.compile(r"([\d.,]+)\s*BP", re.IGNORECASE)


def parse_account(doc: BeautifulSoup) -> AccountStats:
    redesigned = doc.select_one("header#tdh") is not None
    scope, prefix = ("#tdh", "tdh") if redesigned else ("#activityDiv", "ub")
    stats = {
        text(s.select_one(f".{prefix}-stat__k")): text(s.select_one(f".{prefix}-stat__v"))
        for s in doc.select(f"{scope} .{prefix}-stat")
    }
    down = "Down" if redesigned else "Dn"
    for label in ("Ratio", "Up", down):
        if label not in stats:
            raise ParseError(f"account header has no {label!r}; logged out or layout changed?")

    def count(selector: str) -> int:
        m = _INT.search(text(doc.select_one(selector)).replace(",", ""))
        if not m:
            raise ParseError(f"account header has no {selector}")
        return int(m.group(0))

    if redesigned:
        # The element's text is rounded by the page's script; data-v is the exact balance
        points = doc.select_one("#tdhPts")
        bonus = str(points.get("data-v", "")) if points is not None else ""
        seeding, leeching = "#tdh .tdh-peers__up b", "#tdh .tdh-peers__dn b"
    else:
        bonus = text(doc.select_one('a[href="/mybonus.php"] .ub-menu__count'))
        seeding, leeching = "#activityDiv .ub-peers__seed", "#activityDiv .ub-peers__leech"

    return AccountStats(
        ratio=parse_number(stats["Ratio"]),
        uploaded_b=size(stats["Up"], "header Up"),
        downloaded_b=size(stats[down], f"header {down}"),
        bonus=parse_number(bonus),
        seeding=count(seeding),
        leeching=count(leeching),
    )


def parse_peers(html: str) -> PeersPage:
    doc = soup(html)
    account = parse_account(doc)
    sections = doc.select("section.tdm-peers-card")
    if sections:
        return PeersPage(account=account, rows=_legacy_peer_rows(sections))

    table = doc.select_one("table.tdm-pr-table")
    if table is None:
        # Believe "no table" only when the page's own live counts are both 0
        if _peer_counts(doc) == {"seeding": "0", "leeching": "0"}:
            return PeersPage(account=account, rows=[])
        raise ParseError("no Peers table found")
    rows = _peer_rows(table)
    pager = doc.select_one("nav.tdm-pr-pager")
    if page_position(pager) is None:
        _require_whole_list(doc, len(rows))
    return PeersPage(account=account, rows=rows, next_page=next_page(pager))


def _peer_counts(doc: BeautifulSoup) -> dict[str, str]:
    """The Seeding and Leeching figures above the redesigned table, commas removed."""
    counts: dict[str, str] = {}
    for stat in doc.select("#pr .tdm-pr-stat"):
        label = text(stat.select_one("dt")).lower()
        if label in ("seeding", "leeching"):
            counts[label] = text(stat.select_one(".tdm-pr-stat__value")).replace(",", "")
    return counts


def _require_whole_list(doc: BeautifulSoup, shown: int) -> None:
    """Without a readable pager this page must be everything, or later pages go unread."""
    counts = _peer_counts(doc)
    if len(counts) != 2 or not all(n.isdecimal() for n in counts.values()):
        raise ParseError("no readable pager and no Peers counts; layout changed?")
    total = sum(int(n) for n in counts.values())
    if total > shown:
        raise ParseError(f"{shown} rows of {total} and no readable pager; layout changed?")


def _peer_rows(table: Tag) -> list[PeerRow]:
    head = table.select_one("thead tr")
    if head is None:
        raise ParseError("Peers table has no header row")
    cols = header_index(head)
    require_columns(cols, "torrent", "status", "uploaded", "downloaded", "seeding")

    rows: list[PeerRow] = []
    for tr in table.select("tbody > tr"):
        cells = tr.find_all("td", recursive=False)
        if not cells or (len(cells) == 1 and cells[0].get("colspan")):
            continue  # a spacer or message row, not a torrent
        link = cells[cols["torrent"]].find("a", href=_T_PATH)
        if not isinstance(link, Tag):
            raise ParseError("Peers row without a torrent link")
        # The redesign shows full names; the title carries the same text
        name = str(link.get("title") or "").strip() or text(link)
        status = text(cell(cells, cols, "status")).lower()
        if status not in ("seeding", "leeching"):
            raise ParseError(f"{name}: unknown Peers status {status!r}")
        session_up, lifetime_up = stacked_transfer(
            cell(cells, cols, "uploaded"), ".tdm-pr-sub", f"{name}: uploaded"
        )
        session_down, lifetime_down = stacked_transfer(
            cell(cells, cols, "downloaded"), ".tdm-pr-sub", f"{name}: downloaded"
        )
        seeding = cell(cells, cols, "seeding")
        seed_s, remaining_s = stacked_seed_time(seeding, ".tdm-pr-done", f"{name}: seeding")
        # A seeder with nothing still to go counts as satisfied: only the page may say so
        met = seeding is not None and seeding.select_one(".tdm-pr-done") is not None
        if status == "seeding" and remaining_s is None and (seed_s is None or not met):
            raise ParseError(f"{name}: seeding, but neither met nor to go; layout changed?")

        rows.append(
            PeerRow(
                tracker_id=tracker_id(str(link.get("href", "")), _T_PATH),
                name=name,
                name_truncated=is_truncated(name),
                role="seeder" if status == "seeding" else "leecher",
                uploaded_b=lifetime_up,
                downloaded_b=lifetime_down,
                session_uploaded_b=session_up,
                session_downloaded_b=session_down,
                seed_time_s=seed_s,
                remaining_s=remaining_s,
                # No progress column any more; only the seeding-time bar has a percentage
                progress_pct=None,
                client=text(cell(cells, cols, "client")),
                raw={
                    col: text(c)
                    for col, c in zip(cols, cells, strict=False)
                    if col not in PRIVATE_COLUMNS
                },
            )
        )
    return rows


def _legacy_peer_rows(sections: list[Tag]) -> list[PeerRow]:
    """The layout before the redesign: one tdm-peers-card section per role."""
    rows: list[PeerRow] = []
    for section in sections:
        heading = text(section.select_one(".tdm-section-header__title")).lower()
        if heading.startswith("seed"):
            role = "seeder"
        elif heading.startswith("leech"):
            role = "leecher"
        else:
            raise ParseError(f"unknown Peers section {heading!r}")
        table = section.select_one("table.tdm-peers-table")
        head = table.select_one("thead tr") if table else None
        if table is None or head is None:
            raise ParseError(f"{heading} section has no table")
        cols = header_index(head)
        require_columns(cols, "torrent", "uploaded", "downloaded")
        if role == "seeder":
            require_columns(cols, "seed time")

        for tr in table.select("tbody tr"):
            cells = tr.find_all("td", recursive=False)
            link = cells[cols["torrent"]].find("a") if cells else None
            if not isinstance(link, Tag):
                raise ParseError("Peers row without a torrent link")
            name = text(link)
            up = text(cell(cells, cols, "uploaded"))
            down = text(cell(cells, cols, "downloaded"))
            session_up, lifetime_up = session_lifetime(up, f"{name}: uploaded")
            session_down, lifetime_down = session_lifetime(down, f"{name}: downloaded")
            seed_s, remaining_s = seed_time(
                text(cell(cells, cols, "seed time")), f"{name}: seed time"
            )

            rows.append(
                PeerRow(
                    tracker_id=tracker_id(str(link.get("href", "")), _PEERS_ID),
                    name=name,
                    name_truncated=is_truncated(name),
                    role="seeder" if role == "seeder" else "leecher",
                    uploaded_b=lifetime_up,
                    downloaded_b=lifetime_down,
                    session_uploaded_b=session_up,
                    session_downloaded_b=session_down,
                    seed_time_s=seed_s,
                    remaining_s=remaining_s,
                    progress_pct=percent(text(cell(cells, cols, "progress"))),
                    client=text(cell(cells, cols, "client")),
                    raw={
                        col: text(c)
                        for col, c in zip(cols, cells, strict=False)
                        if col not in PRIVATE_COLUMNS
                    },
                )
            )
    return rows


def _hnr_count_stat(doc: BeautifulSoup) -> int | None:
    for stat in doc.select(".tdm-seedback__stat"):
        if "h&r torrents" in text(stat.select_one(".tdm-seedback__stat-k")).lower():
            value = parse_number(text(stat.select_one(".tdm-seedback__stat-v")))
            return int(value) if value is not None else None
    return None


def parse_hnr(html: str) -> HnrPage:
    doc = soup(html)
    account = parse_account(doc)
    if doc.select_one("div.tsb") is not None:
        return HnrPage(account=account, rows=_hnr_rows(doc))
    return HnrPage(account=account, rows=_legacy_hnr_rows(doc))


def _hnr_rows(doc: BeautifulSoup) -> list[HnrRow]:
    heading = _BRACKETED.search(text(doc.select_one("h2.tsb-h2 span")))
    if heading is None:
        raise ParseError("Hit & Run page gives no torrent count; layout changed?")
    stated = int(heading.group(1).replace(",", ""))

    rows: list[HnrRow] = []
    table = doc.select_one("table.tsb-table")
    if table is not None:
        head = table.select_one("thead tr")
        if head is None:
            raise ParseError("Hit & Run table has no header")
        cols = header_index(head)
        require_columns(cols, "torrent", "downloaded", "uploaded", "gap", "seeding time")

        for tr in table.select("tbody > tr"):
            cells = tr.find_all("td", recursive=False)
            if not cells or (len(cells) == 1 and cells[0].get("colspan")):
                continue  # a spacer or message row, not a torrent
            link = cells[cols["torrent"]].find("a", href=_TORRENT_PHP)
            if not isinstance(link, Tag):
                raise ParseError("H&R row without a torrent link")
            name = text(link)
            # "26.5 h of 72": the bold figure is the time seeded so far
            seeded = cells[cols["seeding time"]].select_one(".tsb-time b")
            bp = _BP.search(text(tr.select_one('button[value^="c:"]')))

            rows.append(
                HnrRow(
                    tracker_id=tracker_id(str(link.get("href", "")), _TORRENT_PHP),
                    name=name,
                    uploaded_b=size(text(cells[cols["uploaded"]]), f"{name}: uploaded"),
                    downloaded_b=size(text(cells[cols["downloaded"]]), f"{name}: downloaded"),
                    gap_b=size(text(cells[cols["gap"]]), f"{name}: gap"),
                    seed_time_s=duration(text(seeded), f"{name}: seeding time"),
                    stopped_ago_s=None,
                    clear_cost_points=parse_number(bp.group(1)) if bp else None,
                    raw={"clear": bp.group(0) if bp else ""},
                )
            )

    # A missed row could let a torrent read as satisfied, so a short list fails the poll
    if len(rows) < stated:
        raise ParseError(f"{len(rows)} Hit & Run rows of {stated}; split list or layout changed?")
    return rows


def _legacy_hnr_rows(doc: BeautifulSoup) -> list[HnrRow]:
    """The layout before the redesign."""
    table = doc.select_one("table.tdm-seedback__table")
    if table is None:
        # The page states its own count; trust "no table" only when that says 0
        if _hnr_count_stat(doc) == 0:
            return []
        raise ParseError("no Hit & Run table and no zero H&R count found")
    head = table.select_one("thead tr")
    if head is None:
        raise ParseError("Hit & Run table has no header")
    cols = header_index(head)
    require_columns(cols, "torrent", "downloaded", "uploaded", "gap", "seeding time")

    rows: list[HnrRow] = []
    for tr in table.select("tbody tr"):
        cells = tr.find_all("td", recursive=False)
        link = cells[cols["torrent"]].find("a") if cells else None
        if not isinstance(link, Tag):
            raise ParseError("H&R row without a torrent link")
        # The link text is cut short by CSS only; the title attribute is the full name
        name = str(link.get("title") or text(link))
        bp = _BP.search(text(tr.select_one(".tdm-seedback__btn--bonus")))

        rows.append(
            HnrRow(
                tracker_id=tracker_id(str(link.get("href", "")), _HNR_ID),
                name=name,
                uploaded_b=size(text(cells[cols["uploaded"]]), f"{name}: uploaded"),
                downloaded_b=size(text(cells[cols["downloaded"]]), f"{name}: downloaded"),
                gap_b=size(text(cells[cols["gap"]]), f"{name}: gap"),
                seed_time_s=duration(text(cells[cols["seeding time"]]), f"{name}: seeding time"),
                stopped_ago_s=None,
                clear_cost_points=parse_number(bp.group(1)) if bp else None,
                raw={"clear": bp.group(0) if bp else ""},
            )
        )
    return rows
