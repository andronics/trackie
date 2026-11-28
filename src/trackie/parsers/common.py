"""Helpers shared by the site parsers."""

import re

from bs4 import BeautifulSoup, Tag
from bs4.element import NavigableString

from trackie.parsers.models import ParseError
from trackie.units import UnitError, parse_duration, parse_size

# Never copied into PeerRow.raw: they hold the account name and home IP
PRIVATE_COLUMNS = frozenset({"user", "ip", "ip address", "address"})

# "0 B (35.7 MB)": this session's transfer, then lifetime in brackets
_SESSION_LIFETIME = re.compile(r"^\s*(.+?)\s*\((.+)\)\s*$")
_PAGE_OF = re.compile(r"Page\s+(\d+)\s+of\s+(\d+)", re.IGNORECASE)


def soup(html: str) -> BeautifulSoup:
    # lxml closes IPT's bare <tr><td> markup the way a browser does;
    # html.parser would nest every cell inside the one before it
    return BeautifulSoup(html, "lxml")


def text(el: Tag | None) -> str:
    return el.get_text(" ", strip=True) if el else ""


def header_index(row: Tag) -> dict[str, int]:
    """Column name -> position, so a reordered or added column doesn't shift fields.

    Repeated names get a numeric suffix ("rate", "rate 2"), keeping one entry
    per column in page order.
    """
    cols: dict[str, int] = {}
    for i, th in enumerate(row.find_all("th")):
        name = base = text(th).lower()
        n = 1
        while name in cols:
            n += 1
            name = f"{base} {n}"
        cols[name] = i
    return cols


def tracker_id(href: str, pattern: re.Pattern[str]) -> int:
    m = pattern.search(href)
    if not m:
        raise ParseError(f"no torrent ID in link {href!r}")
    return int(m.group(1))


def size(value: str, what: str) -> int:
    try:
        return parse_size(value)
    except UnitError as e:
        raise ParseError(f"{what}: {e}") from e


def session_lifetime(value: str, what: str) -> tuple[int, int]:
    """Peers transfer cell -> (session bytes, lifetime bytes). Empty means nothing yet."""
    if not value.strip():
        return 0, 0
    m = _SESSION_LIFETIME.match(value)
    if not m:
        b = size(value, what)
        return b, b
    return size(m.group(1), what), size(m.group(2), what)


def seed_time(value: str, what: str) -> tuple[int | None, int | None]:
    """Peers seed-time cell -> (seed_time_s, remaining_s); exactly one is set."""
    if not value.strip():
        return None, None
    try:
        seconds, to_go = parse_duration(value)
    except UnitError as e:
        raise ParseError(f"{what}: {e}") from e
    return (None, seconds) if to_go else (seconds, None)


# A seeder with nothing still to go counts as satisfied, and consumers delete on that:
# a cell that doesn't clearly say so must fail the poll
_UNREAD_SEEDER = "seeding, but neither met nor to go; layout changed?"


def require_seed_state(name: str, seed_s: int | None, remaining_s: int | None) -> None:
    """For a seeder in a layout with no "met" marker: it needs a time, met or to go."""
    if seed_s is None and remaining_s is None:
        raise ParseError(f"{name}: {_UNREAD_SEEDER}")


def duration(value: str, what: str) -> int:
    try:
        return parse_duration(value)[0]
    except UnitError as e:
        raise ParseError(f"{what}: {e}") from e


def percent(value: str) -> float | None:
    m = re.search(r"([\d.]+)\s*%?", value)
    return float(m.group(1)) if m and value.strip() else None


def is_truncated(name: str) -> bool:
    return name.endswith("...")


def cell(cells: list[Tag], cols: dict[str, int], *names: str) -> Tag | None:
    """The cell under the first header that exists, among several spellings."""
    for name in names:
        i = cols.get(name)
        if i is not None and i < len(cells):
            return cells[i]
    return None


def require_columns(cols: dict[str, int], *names: str) -> None:
    missing = [n for n in names if n not in cols]
    if missing:
        raise ParseError(f"table is missing columns {missing}; layout changed?")


# Both sites' redesigned Peers pages share these cell formats, under different class names


def _own_text(el: Tag) -> str:
    """The cell's text outside its child elements: "2.63 GB" without "Total 5.95 GB"."""
    return " ".join(s.strip() for s in el.children if isinstance(s, NavigableString)).strip()


def stacked_transfer(el: Tag | None, sub: str, what: str) -> tuple[int, int]:
    """Redesigned transfer cell -> (session bytes, lifetime bytes).

    "2.63 GB" with a "Total 5.95 GB" line under it is this session, then lifetime;
    without the line the two are the same. "-" means nothing this session, and a
    "494 B/s" line shows the current rate.
    """
    if el is None:
        return 0, 0
    own = _own_text(el)
    session = 0 if own in ("", "-") else size(own, what)
    # Other sub-lines show the current rate ("494 B/s") while a transfer is active
    totals = [t for t in map(text, el.select(sub)) if t.startswith("Total")]
    if not totals:
        return session, session
    return session, size(totals[0].removeprefix("Total").strip(), what)


def stacked_seed_time(el: Tag | None, done: str, what: str) -> tuple[int | None, int | None]:
    """Redesigned seeding cell: "569 h" in the done element, or "247 h to go"."""
    if el is None:
        return None, None
    met = el.select_one(done)
    value = text(met) if met is not None else _own_text(el)
    return seed_time("" if value == "-" else value, what)


def page_position(pager: Tag | None) -> tuple[int, int] | None:
    """(current, last) from a pager saying "Page 1 of 3"; None if it can't be read."""
    m = _PAGE_OF.search(text(pager))
    return (int(m.group(1)), int(m.group(2))) if m else None


def next_page(pager: Tag | None) -> int | None:
    """The page after this one; None on the last, or with no readable pager."""
    position = page_position(pager)
    if position is None:
        return None
    current, last = position
    return current + 1 if current < last else None


def require_marked_seed_state(
    name: str, el: Tag | None, done: str, seed_s: int | None, remaining_s: int | None
) -> None:
    """For a redesigned seeder: a time to go, or a time inside the met element."""
    met = el is not None and el.select_one(done) is not None
    # Only the met element is read when there is one: "to go" beside it contradicts it
    to_go = "to go" in text(el).lower()
    if remaining_s is None and (seed_s is None or not met or to_go):
        raise ParseError(f"{name}: {_UNREAD_SEEDER}")
