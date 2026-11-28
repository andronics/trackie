"""Turn fetched pages into the JSON snapshot that /snapshot serves.

Per tracker, the Peers and Hit & Run rows are joined on tracker ID into one
record. Status, in order of precedence:

  hnr        on the Hit & Run list (stays there until the reset or 1:1,
             even if seeding has resumed; TorrentDay's redesigned page leaves
             out torrents being seeded, so those take their Peers status)
  required   on Peers with time still to go, or still leeching
  satisfied  on Peers with the seeding requirement met

A torrent on neither page is absent: unknown, never assumed satisfied.

Matched records are keyed by qBittorrent hash under "torrents"; the rest
stay in "unmatched".
"""

from datetime import UTC, datetime
from typing import Any, Protocol

from trackie.config import TrackerConfig
from trackie.fetch import TrackerPages
from trackie.parsers import HnrRow, PeerRow


def iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _record(
    tracker: str, tracker_id: int, peer: PeerRow | None, hnr: HnrRow | None, seen_at: str
) -> dict[str, Any]:
    if hnr is not None:
        status = "hnr"
    elif peer is not None and peer.role == "seeder" and peer.remaining_s is None:
        status = "satisfied"
    else:
        status = "required"

    # Live lifetime totals from Peers when seeding, else from H&R
    if peer is not None:
        uploaded, downloaded = peer.uploaded_b, peer.downloaded_b
    else:
        if hnr is None:  # the caller joins rows that are on at least one page
            raise ValueError(f"{tracker} {tracker_id}: on neither page")
        uploaded, downloaded = hnr.uploaded_b, hnr.downloaded_b

    return {
        "tracker": tracker,
        "tracker_id": tracker_id,
        # H&R names are always full; Peers names may be cut short
        "name": hnr.name if hnr is not None else peer.name if peer is not None else "",
        "name_truncated": hnr is None and peer is not None and peer.name_truncated,
        "status": status,
        "remaining_s": peer.remaining_s if peer is not None else None,
        "seed_time_s": peer.seed_time_s if peer is not None else None,
        "uploaded_b": uploaded,
        "downloaded_b": downloaded,
        "ratio": round(uploaded / downloaded, 3) if downloaded else None,
        "gap_b": hnr.gap_b if hnr is not None else None,
        "hnr_seed_time_s": hnr.seed_time_s if hnr is not None else None,
        "on_peers": peer is not None,
        "on_hnr": hnr is not None,
        "seen_at": seen_at,
    }


def tracker_section(pages: TrackerPages, cfg: TrackerConfig) -> dict[str, Any]:
    """Everything one fetch of one tracker contributes to the snapshot."""
    seen_at = iso(pages.fetched_at)
    peers = {r.tracker_id: r for r in pages.peers.rows}
    hnrs = {r.tracker_id: r for r in pages.hnr.rows}
    account = pages.peers.account
    return {
        "fetched_at": seen_at,
        "account": {
            "ratio": account.ratio,
            "uploaded_b": account.uploaded_b,
            "downloaded_b": account.downloaded_b,
            "bonus": account.bonus,
            "seeding": account.seeding,
            "leeching": account.leeching,
            # Counted from the live rows, not the site's cached banner
            "hnr_count": len(hnrs),
            "hnr_limit": cfg.hnr_limit,
            "hnr_grace_s": cfg.hnr_grace_s,
            "min_ratio": cfg.min_ratio,
            "announce_hosts": list(cfg.announce_hosts),
            "seen_at": seen_at,
        },
        "records": [
            _record(cfg.key, tid, peers.get(tid), hnrs.get(tid), seen_at)
            for tid in sorted(peers.keys() | hnrs.keys())
        ],
    }


class MappingLookup(Protocol):
    def lookup(self, tracker: str, tracker_id: int) -> Any: ...

    def hosts_for(self, tracker: str) -> list[str]: ...


def assemble(
    sections: dict[str, dict[str, Any]], now: datetime, mappings: MappingLookup | None = None
) -> dict[str, Any]:
    """The /snapshot document from each tracker's last good section.

    Records with a known hash go under torrents[hash]; the rest stay in
    unmatched, visible but never attached to a torrent.
    """
    torrents: dict[str, dict[str, Any]] = {}
    unmatched: list[dict[str, Any]] = []
    accounts: dict[str, dict[str, Any]] = {}
    for key, section in sections.items():
        account = dict(section["account"])
        if mappings is not None:
            account["announce_hosts"] = sorted(
                set(account["announce_hosts"]) | set(mappings.hosts_for(key))
            )
        accounts[key] = account
        for rec in section["records"]:
            m = mappings.lookup(key, rec["tracker_id"]) if mappings is not None else None
            if m is None or m.hash in torrents:
                unmatched.append({**rec, "hash": None, "match": None, "match_source": None})
            else:
                torrents[m.hash] = {
                    **rec,
                    "hash": m.hash,
                    "match": m.match,
                    "match_source": m.source,
                }
    return {
        "generated_at": iso(now),
        "fetched_at": {key: s["fetched_at"] for key, s in sections.items()},
        "accounts": accounts,
        "torrents": torrents,
        "unmatched": unmatched,
    }
