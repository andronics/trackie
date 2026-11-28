"""Parsers against scrubbed pages saved from both sites on 2026-10-20.

Expected counts were checked by hand against the live pages when saved. The
*_redesign fixtures are synthetic: IPT's Peers layout from 2026-10-31, and
TorrentDay's Peers and Hit & Run layouts from 2026-11-28.
"""

import re
from collections.abc import Callable

import pytest

from trackie.parsers import ParseError, ipt, td

GB = 1024**3
MB = 1024**2
DAY = 86400
WEEK = 7 * DAY

Page = Callable[[str], str]


# --- IPT Peers ---------------------------------------------------------------


def test_ipt_peers_rows(page: Page) -> None:
    result = ipt.parse_peers(page("ipt_peers"))
    rows = result.rows
    assert len(rows) == 129
    assert all(r.role == "seeder" for r in rows)
    assert sum(r.remaining_s is not None for r in rows) == 70
    assert sum(r.seed_time_s is not None for r in rows) == 59
    assert sum(r.name_truncated for r in rows) == 78
    # Exactly one of seed_time_s / remaining_s on every row
    assert all((r.seed_time_s is None) != (r.remaining_s is None) for r in rows)
    assert len({r.tracker_id for r in rows}) == 129


def test_ipt_peers_row_values(page: Page) -> None:
    rows = {r.tracker_id: r for r in ipt.parse_peers(page("ipt_peers")).rows}

    open_row = rows[7766504]
    assert open_row.name == "A Remarkable Place To Die S02E05 1080p TVNZ WEB..."
    assert open_row.name_truncated
    assert open_row.uploaded_b == round(197 * MB)
    assert open_row.downloaded_b == round(2.04 * GB)
    assert open_row.session_uploaded_b == 0
    assert open_row.remaining_s == round(4.9 * DAY)
    assert open_row.seed_time_s is None
    assert open_row.client == "qBittorrent/5.2.4"

    met = rows[7460264]
    assert met.name == "A Good Girls Guide to Murder S02E04 480p x264-mSD"
    assert not met.name_truncated
    assert met.uploaded_b == 0  # empty cell: nothing uploaded yet
    assert met.downloaded_b == round(341 * MB)
    assert met.seed_time_s == round(2.1 * WEEK)
    assert met.remaining_s is None


def test_ipt_peers_raw_has_no_private_columns(page: Page) -> None:
    for row in ipt.parse_peers(page("ipt_peers")).rows:
        assert not {"user", "ip address"} & row.raw.keys()
        assert row.raw["seeding time"]


def test_ipt_account(page: Page) -> None:
    account = ipt.parse_peers(page("ipt_peers")).account
    assert account.ratio == pytest.approx(0.410)
    assert account.uploaded_b == 172 * GB
    assert account.downloaded_b == 421 * GB
    assert account.bonus == pytest.approx(7305.3)
    assert (account.seeding, account.leeching) == (124, 0)


def test_ipt_peers_redesign_rows(page: Page) -> None:
    result = ipt.parse_peers(page("ipt_peers_redesign"))
    rows = {r.tracker_id: r for r in result.rows}
    assert list(rows) == [1000001, 1000002, 1000003, 1000004, 1000005]
    assert result.next_page == 2
    assert [r.role for r in result.rows] == ["seeder"] * 4 + ["leecher"]
    assert not any(r.name_truncated for r in result.rows)
    assert result.account.ratio == pytest.approx(1.234)
    assert (result.account.seeding, result.account.leeching) == (6, 1)

    met = rows[1000001]
    assert met.name == "Example Show S01E01 1080p WEB-DL"
    # "2.63 GB" this session, "Total 5.95 GB" under it; the "373 KB/s" rate line is not a total
    assert met.session_uploaded_b == round(2.63 * GB)
    assert met.uploaded_b == round(5.95 * GB)
    assert met.session_downloaded_b == 0  # "-"
    assert met.downloaded_b == round(14.7 * GB)
    assert met.seed_time_s == 569 * 3600
    assert met.remaining_s is None
    assert met.client == "qBittorrent/5.2.4"

    open_row = rows[1000002]
    # No "Total" line: this session is the whole lifetime
    assert open_row.session_uploaded_b == open_row.uploaded_b == 117 * MB
    assert open_row.downloaded_b == round(1.49 * GB)
    assert open_row.remaining_s == 247 * 3600
    assert open_row.seed_time_s is None

    nothing = rows[1000003]
    assert (nothing.uploaded_b, nothing.session_uploaded_b) == (0, 0)

    leecher = rows[1000005]
    assert (leecher.seed_time_s, leecher.remaining_s) == (None, None)
    assert leecher.downloaded_b == 512 * MB


def test_ipt_peers_redesign_last_page(page: Page) -> None:
    result = ipt.parse_peers(page("ipt_peers_redesign_p2"))
    assert result.next_page is None
    assert [r.tracker_id for r in result.rows] == [1000004, 1000006, 1000007]
    assert result.rows[2].seed_time_s == 1024 * 3600


def test_ipt_peers_redesign_raw_has_no_address(page: Page) -> None:
    for row in ipt.parse_peers(page("ipt_peers_redesign")).rows:
        assert "address" not in row.raw
        assert "192.0.2" not in " ".join(row.raw.values())
        assert row.raw["seeding"] or row.role == "leecher"


def test_ipt_peers_redesign_without_pager_is_one_page(page: Page) -> None:
    html = re.sub(r'<nav class="pr-pager">.*?</nav>', "", page("ipt_peers_redesign"), flags=re.S)
    assert ipt.parse_peers(html).next_page is None


def test_ipt_peers_redesign_empty_list_is_valid(page: Page) -> None:
    html = re.sub(
        r'<table class="pr-table">.*?</table>',
        '<p class="pr-empty">No active torrents.</p>',
        page("ipt_peers_redesign"),
        flags=re.S,
    )
    assert ipt.parse_peers(html).rows == []


# --- IPT Hit & Run -----------------------------------------------------------


def test_ipt_hnr_rows(page: Page) -> None:
    rows = ipt.parse_hnr(page("ipt_hnr")).rows
    assert len(rows) == 9
    first = rows[0]
    assert first.tracker_id == 6687960
    assert first.name == "Animal Kingdom 2016 S03 720p AMZN WEB-DL DD 5 1 H 264-playWEB"
    assert first.uploaded_b == 0
    assert first.downloaded_b == round(3.17 * GB)
    assert first.gap_b == round(3.17 * GB)
    assert first.seed_time_s == 0
    assert first.stopped_ago_s == round(508.1 * 3600)
    assert first.clear_cost_points == pytest.approx(317.02)
    assert rows[1].uploaded_b == round(25.94 * MB)


def test_ipt_hnr_empty_list_is_valid(page: Page) -> None:
    html = re.sub(
        r"<table class=t1><tr><th class=al>Torrent.*?</table>", "", page("ipt_hnr"), flags=re.S
    )
    assert ipt.parse_hnr(html).rows == []


# --- TD Peers ----------------------------------------------------------------


def test_td_peers_rows(page: Page) -> None:
    rows = td.parse_peers(page("td_peers")).rows
    assert len(rows) == 172
    assert all(r.role == "seeder" for r in rows)
    assert sum(r.remaining_s is not None for r in rows) == 17
    assert sum(r.name_truncated for r in rows) == 110
    assert all((r.seed_time_s is None) != (r.remaining_s is None) for r in rows)
    # Never more than TD's 72 h requirement ("3.0 days to go" on a fresh torrent)
    assert all(r.remaining_s <= 3 * DAY for r in rows if r.remaining_s is not None)


def test_td_peers_row_values(page: Page) -> None:
    rows = {r.tracker_id: r for r in td.parse_peers(page("td_peers")).rows}

    met = rows[10224043]
    assert met.name == "12 Rounds 2009 1080p BluRay DD 5 1 x264-playHD"
    assert met.uploaded_b == round(15.4 * GB)
    assert met.downloaded_b == round(17.1 * GB)
    assert met.seed_time_s == round(1.5 * WEEK)

    open_row = rows[10329334]
    assert open_row.name_truncated
    assert open_row.remaining_s == 23 * 3600


def test_td_account(page: Page) -> None:
    account = td.parse_peers(page("td_peers")).account
    assert account.ratio == pytest.approx(1.851)
    assert account.uploaded_b == 890 * GB
    assert account.downloaded_b == 481 * GB
    assert account.bonus == pytest.approx(2636.7)
    assert (account.seeding, account.leeching) == (172, 0)


def test_td_peers_redesign_rows(page: Page) -> None:
    result = td.parse_peers(page("td_peers_redesign"))
    rows = {r.tracker_id: r for r in result.rows}
    assert list(rows) == [1000001, 1000002, 1000003, 1000004, 1000005]
    assert result.next_page == 2
    assert [r.role for r in result.rows] == ["seeder"] * 4 + ["leecher"]
    assert not any(r.name_truncated for r in result.rows)

    met = rows[1000001]
    assert met.name == "Example Show S01E01 1080p WEB-DL"
    # "901 KB" this session, "Total 959 MB" under it; the "513 B/s" rate line is not a total
    assert met.session_uploaded_b == 901 * 1024
    assert met.uploaded_b == 959 * MB
    assert met.session_downloaded_b == 0  # "-"
    assert met.downloaded_b == round(14.7 * GB)
    assert met.seed_time_s == 6 * WEEK
    assert met.remaining_s is None
    assert met.progress_pct is None
    assert met.client == "qBittorrent/5.2.4"

    open_row = rows[1000002]
    # No "Total" line: this session is the whole lifetime
    assert open_row.session_uploaded_b == open_row.uploaded_b == 117 * MB
    assert open_row.downloaded_b == round(1.49 * GB)
    assert open_row.remaining_s == 2 * DAY
    assert open_row.seed_time_s is None

    nothing = rows[1000003]
    assert (nothing.uploaded_b, nothing.session_uploaded_b) == (0, 0)

    leecher = rows[1000005]
    assert (leecher.seed_time_s, leecher.remaining_s) == (None, None)
    assert leecher.downloaded_b == 512 * MB


def test_td_redesign_account(page: Page) -> None:
    account = td.parse_peers(page("td_peers_redesign")).account
    assert account.ratio == pytest.approx(1.234)
    assert account.uploaded_b == round(1.5 * 1024 * GB)
    assert account.downloaded_b == 900 * GB
    # The exact balance, not the "12.3k" the page's script writes over it
    assert account.bonus == pytest.approx(12345.6)
    assert (account.seeding, account.leeching) == (6, 1)


def test_td_redesign_account_counts_over_a_thousand(page: Page) -> None:
    html = page("td_peers_redesign").replace("<b>6</b></span>", "<b>1,234</b></span>")
    assert td.parse_peers(html).account.seeding == 1234


@pytest.mark.parametrize(
    ("old", "new"),
    [("Leeching</dt>", "Downloaders</dt>"), ('tdm-pr-stat__value">6<', 'tdm-pr-stat__value">?<')],
)
def test_td_peers_redesign_no_pager_needs_both_counts(page: Page, old: str, new: str) -> None:
    html = page("td_peers_redesign").replace("tdm-pr-pager", "tdm-pr-pages")
    assert old in html
    with pytest.raises(ParseError, match="no Peers counts"):
        td.parse_peers(html.replace(old, new))


def test_td_peers_redesign_one_page_needs_no_pager(page: Page) -> None:
    html = re.sub(r"<nav [^>]*tdm-pr-pager.*?</nav>", "", page("td_peers_redesign"), flags=re.S)
    # Make the counts match the five rows shown
    html = html.replace('tdm-pr-stat__value">6<', 'tdm-pr-stat__value">4<')
    assert td.parse_peers(html).next_page is None


def test_td_redesign_account_missing_stat_is_an_error(page: Page) -> None:
    html = page("td_peers_redesign").replace(">Down</span>", ">Downloaded</span>")
    with pytest.raises(ParseError):
        td.parse_peers(html)


def test_td_peers_redesign_last_page(page: Page) -> None:
    result = td.parse_peers(page("td_peers_redesign_p2"))
    assert result.next_page is None
    assert [r.tracker_id for r in result.rows] == [1000006, 1000007]


def test_td_peers_redesign_raw_has_no_address(page: Page) -> None:
    for row in td.parse_peers(page("td_peers_redesign")).rows:
        assert "address" not in row.raw
        assert "192.0.2" not in " ".join(row.raw.values())


def _td_without_table(html: str) -> str:
    return re.sub(r"<table .*?</table>", "", html, flags=re.S)


def test_td_peers_redesign_empty_list_is_valid(page: Page) -> None:
    html = _td_without_table(page("td_peers_redesign"))
    html = re.sub(r'(tdm-pr-stat__value">)[61]<', r"\g<1>0<", html)
    assert td.parse_peers(html).rows == []


def test_td_peers_redesign_missing_table_is_an_error(page: Page) -> None:
    # The page still counts 6 seeding, so a missing table is a layout problem
    with pytest.raises(ParseError, match="no Peers table"):
        td.parse_peers(_td_without_table(page("td_peers_redesign")))


@pytest.mark.parametrize(
    ("old", "new", "error"),
    [
        (">Seeding</a>", ">Seeded</a>", "missing columns"),
        (">Leeching</span>", ">Paused</span>", "unknown Peers status"),
        ('class="tdm-pr-done"', 'class="tdm-pr-met"', "neither met nor to go"),
        # "to go" moved out of the cell's own text: the duration alone must not read as met
        ("2 days to go<span", "2 days<span> to go</span><span", "neither met nor to go"),
        ("tdm-pr-pager", "tdm-pr-pages", "no readable pager"),
        (">Page 1 of 2<", ">Page 1 / 2<", "no readable pager"),
        ("Total 959 MB", "Total lots", "unrecognised size"),
        (
            "2 days to go<span",
            '2 days to go<span class="tdm-pr-done">1 day</span><span',
            "neither met",
        ),
    ],
)
def test_td_peers_redesign_layout_change_is_an_error(
    page: Page, old: str, new: str, error: str
) -> None:
    html = page("td_peers_redesign")
    assert old in html
    with pytest.raises(ParseError, match=error):
        td.parse_peers(html.replace(old, new))


# --- TD Hit & Run ------------------------------------------------------------


def test_td_hnr_rows(page: Page) -> None:
    rows = td.parse_hnr(page("td_hnr")).rows
    assert [r.tracker_id for r in rows] == [10241322, 9636354]
    first = rows[0]
    assert first.name == "Tuner 2026 1080p BluRay REMUX AVC tmos-TRiToN"
    assert first.downloaded_b == round(2.33 * GB)
    assert first.uploaded_b == 0
    assert first.gap_b == round(2.33 * GB)
    assert first.seed_time_s == 0
    assert first.stopped_ago_s is None
    assert first.clear_cost_points == 233


def test_td_hnr_empty_list_needs_zero_count(page: Page) -> None:
    no_table = re.sub(
        r'<table class="tdm-seedback__table">.*?</table>', "", page("td_hnr"), flags=re.S
    )
    # The page still says 2 H&R torrents, so a missing table is a layout problem
    with pytest.raises(ParseError):
        td.parse_hnr(no_table)
    zero = re.sub(
        r'(H&amp;R Torrents</span>\s*<span class="tdm-seedback__stat-v">)2<', r"\g<1>0<", no_table
    )
    assert td.parse_hnr(zero).rows == []


def test_td_hnr_redesign_rows(page: Page) -> None:
    result = td.parse_hnr(page("td_hnr_redesign"))
    assert [r.tracker_id for r in result.rows] == [1000101, 1000102]
    assert result.account.ratio == pytest.approx(1.234)

    fresh, part = result.rows
    assert fresh.name == "Example Show S02E03 480p x264"
    assert fresh.downloaded_b == round(51.26 * MB)
    assert fresh.uploaded_b == 0  # "0.00 kB"
    assert fresh.gap_b == round(51.26 * MB)
    assert fresh.seed_time_s == 0  # not the "72.0 h to go" under it
    assert fresh.stopped_ago_s is None
    assert fresh.clear_cost_points == 5

    assert part.uploaded_b == 512 * MB
    assert part.gap_b == round(1.05 * GB)
    assert part.seed_time_s == round(26.5 * 3600)
    assert part.clear_cost_points == pytest.approx(1055.5)


def test_td_hnr_redesign_empty_list_needs_zero_count(page: Page) -> None:
    no_table = _td_without_table(page("td_hnr_redesign"))
    # The heading still says 2, so a missing table is a layout problem
    with pytest.raises(ParseError, match="0 Hit & Run rows of 2"):
        td.parse_hnr(no_table)
    assert td.parse_hnr(no_table.replace("<span>(2)</span>", "<span>(0)</span>")).rows == []


@pytest.mark.parametrize(
    ("old", "new", "error"),
    [
        ("<span>(2)</span>", "", "no torrent count"),
        ("<span>(2)</span>", "<span>(1,000)</span>", "2 Hit & Run rows of 1000"),
        (">Gap</th>", ">Owed</th>", "missing columns"),
        ('href="/torrent.php?id=1000101"', 'href="/t/x"', "without a torrent link"),
        ('class="tsb-time"', 'class="tsb-clock"', "seeding time"),
    ],
)
def test_td_hnr_redesign_layout_change_is_an_error(
    page: Page, old: str, new: str, error: str
) -> None:
    html = page("td_hnr_redesign")
    assert old in html
    with pytest.raises(ParseError, match=error):
        td.parse_hnr(html.replace(old, new))


# --- Seeders that can't be read ----------------------------------------------

UNREAD = "neither met nor to go"


@pytest.mark.parametrize(
    ("old", "new"),
    [
        # The met element renamed: its time must not be taken as met
        ('<span class="pr-done">569 h</span>', '<span class="pr-met">569 h</span>'),
        # "to go" moved out of the cell's own text: the duration alone is not met
        ("247 h to go<span", "247 h<span> to go</span><span"),
        # Nothing readable at all
        ('<span class="pr-done">569 h</span>', ""),
        ('<span class="pr-done">569 h</span>', '<span class="pr-done"></span>'),
        # A met element beside "to go" text contradicts itself
        ("247 h to go<span", '247 h to go<span class="pr-done">89 h</span><span'),
    ],
)
def test_ipt_redesign_unread_seeder_is_an_error(page: Page, old: str, new: str) -> None:
    html = page("ipt_peers_redesign")
    assert old in html
    with pytest.raises(ParseError, match=UNREAD):
        ipt.parse_peers(html.replace(old, new))


@pytest.mark.parametrize(
    ("parse", "name", "cell"),
    [
        (ipt.parse_peers, "ipt_peers", "4.9 days to go"),
        (td.parse_peers, "td_peers", "23.0 hours to go"),
    ],
)
def test_legacy_blank_seeder_is_an_error(
    page: Page, parse: Callable[[str], object], name: str, cell: str
) -> None:
    html = page(name)
    assert cell in html
    with pytest.raises(ParseError, match=UNREAD):
        parse(html.replace(cell, "", 1))


# --- Failure modes -----------------------------------------------------------

LOGIN_PAGE = (
    "<html><head><title>Login</title></head><body><form><input name=username></form></body></html>"
)


@pytest.mark.parametrize("parse", [ipt.parse_peers, ipt.parse_hnr, td.parse_peers, td.parse_hnr])
def test_login_page_is_an_error_not_empty(parse: Callable[[str], object]) -> None:
    with pytest.raises(ParseError):
        parse(LOGIN_PAGE)


def test_ipt_peers_missing_table_is_an_error(page: Page) -> None:
    html = re.sub(
        r"<table class=t1><tr><th><a[^>]*>Torrent.*?</table>", "", page("ipt_peers"), flags=re.S
    )
    with pytest.raises(ParseError, match="no Peers table"):
        ipt.parse_peers(html)


def test_ipt_peers_redesign_missing_table_is_an_error(page: Page) -> None:
    html = re.sub(
        r'<table class="pr-table">.*?</table>', "", page("ipt_peers_redesign"), flags=re.S
    )
    with pytest.raises(ParseError, match="no Peers table"):
        ipt.parse_peers(html)


def test_ipt_peers_redesign_missing_column_is_an_error(page: Page) -> None:
    html = page("ipt_peers_redesign").replace(">Seeding</a></th>", ">Seeded</a></th>")
    with pytest.raises(ParseError, match="missing columns"):
        ipt.parse_peers(html)


def test_ipt_peers_redesign_unknown_size_is_an_error(page: Page) -> None:
    html = page("ipt_peers_redesign").replace("Total 5.95 GB", "Total 5.95 GQ")
    with pytest.raises(ParseError, match="GQ"):
        ipt.parse_peers(html)


def test_td_peers_missing_column_is_an_error(page: Page) -> None:
    html = page("td_peers").replace(">Seed Time</a>", ">Seeded</a>")
    with pytest.raises(ParseError, match="missing columns"):
        td.parse_peers(html)


def test_ipt_peers_unknown_duration_is_an_error(page: Page) -> None:
    html = page("ipt_peers").replace("4.9 days to go", "4.9 fortnights to go", 1)
    with pytest.raises(ParseError, match="fortnights"):
        ipt.parse_peers(html)


def test_ipt_hnr_page_without_marker_is_an_error(page: Page) -> None:
    html = re.sub(
        r"<table class=t1><tr><th class=al>Torrent.*?</table>", "", page("ipt_hnr"), flags=re.S
    )
    html = html.replace("This list is just a record", "Something else")
    with pytest.raises(ParseError):
        ipt.parse_hnr(html)
