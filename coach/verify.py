"""Batch integrity verifier for local Tenhou/6 replay archives.

Runs deterministic invariant checks across an entire `inbox/*.json` directory
without requiring any private data in the repository:
  1. `tenhou6_to_mjai_events` converts every round cleanly without errors.
  2. `_reconstruct_viewer_hand` matches the canonical MJAI hand 100% at every
     tsumo, opponent-discard call, and post-meld discard point.
  3. Concealed hand tile count satisfies `13 - 3 * melds` (or `+1` right after
     chi/pon before discarding).
  4. `reconstruct_snapshot_from_klog` matches the viewer's true meld count.

Usage:
    python -m coach.verify --inbox /path/to/inbox --player "<PlayerName>"
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from .board_snapshot import reconstruct_snapshot_from_klog
from .mikiri_runner import resolve_default_data_dir
from .mjai_converter import (
    _actual_action_after,
    _reconstruct_viewer_hand,
    find_player_seat,
    mjai_tile_to_ja,
    tenhou6_to_mjai_events,
)


@dataclass
class VerifySummary:
    games_checked: int = 0
    decisions_checked: int = 0
    conversion_errors: list[str] = field(default_factory=list)
    hand_mismatches: list[str] = field(default_factory=list)
    count_anomalies: list[str] = field(default_factory=list)
    snapshot_meld_mismatches: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not (
            self.conversion_errors
            or self.hand_mismatches
            or self.count_anomalies
            or self.snapshot_meld_mismatches
        )


def verify_replay_file(
    json_path: Path,
    player_name: str = "",
    summary: VerifySummary | None = None,
) -> VerifySummary:
    """Verify a single Tenhou/6 JSON replay file against canonical invariants."""
    res = summary if summary is not None else VerifySummary()
    ref = json_path.stem
    gdata = json.loads(json_path.read_text(encoding="utf-8"))
    if not gdata.get("log"):
        return res

    if player_name:
        try:
            viewer_seat = find_player_seat(gdata, player_name)
        except ValueError:
            return res
    else:
        viewer_seat = 0

    res.games_checked += 1
    try:
        events, metas = tenhou6_to_mjai_events(gdata, viewer_seat=viewer_seat)
    except Exception as exc:
        res.conversion_errors.append(f"{ref}: {exc}")
        return res

    klog_by_id = {f"kyoku-{k[0][0]}-{k[0][1]}": k for k in gdata.get("log", [])}
    true_hand: list[str] = []
    true_melds = 0

    def _check_point(kid: str, turn: int, kind: str, tlabel: str, expected_len: int) -> None:
        res.decisions_checked += 1
        klog = klog_by_id[kid]
        rec_hand = _reconstruct_viewer_hand(klog, viewer_seat, turn, tlabel)
        if Counter(rec_hand) != Counter(true_hand):
            res.hand_mismatches.append(f"{ref} {kid} turn={turn} {kind} ({tlabel})")
        if len(rec_hand) != expected_len:
            res.count_anomalies.append(
                f"{ref} {kid} turn={turn} {kind} ({tlabel}): len={len(rec_hand)} expected={expected_len}"
            )
        snap = reconstruct_snapshot_from_klog(klog, viewer_seat, turn, tlabel)
        if snap is not None:
            ms = next((s for s in snap.seats if s.seat == viewer_seat), None)
            if ms is not None and len(ms.melds) != true_melds:
                res.snapshot_meld_mismatches.append(
                    f"{ref} {kid} turn={turn} {kind} ({tlabel}): snap={len(ms.melds)} true={true_melds}"
                )

    for idx, (ev, meta) in enumerate(zip(events, metas)):
        et = ev.get("type")
        if et == "start_kyoku":
            true_hand = [mjai_tile_to_ja(t) for t in ev["tehais"][viewer_seat]]
            true_melds = 0
            continue

        if et == "tsumo" and ev.get("actor") == viewer_seat:
            kid = meta["kyoku_id"]
            turn = meta["turn"]
            pai_ja = mjai_tile_to_ja(ev["pai"])
            _check_point(kid, turn, "tsumo", f"自摸 {pai_ja}", 13 - 3 * true_melds)
            true_hand.append(pai_ja)
        elif et == "dahai":
            if ev.get("actor") == viewer_seat:
                p = mjai_tile_to_ja(ev["pai"])
                if p in true_hand:
                    true_hand.remove(p)
            else:
                actual = _actual_action_after(events, idx, viewer_seat)
                if actual and actual[0] == "call":
                    kid = meta["kyoku_id"]
                    turn = meta["turn"]
                    rel = (int(ev["actor"]) - viewer_seat) % 4
                    rel_name = {1: "下家", 2: "対面", 3: "上家"}[rel]
                    pai_ja = mjai_tile_to_ja(ev["pai"])
                    _check_point(kid, turn, "dahai", f"{rel_name}打 {pai_ja}", 13 - 3 * true_melds)
        elif et in ("chi", "pon", "daiminkan") and ev.get("actor") == viewer_seat:
            for c in ev.get("consumed", []):
                p = mjai_tile_to_ja(c)
                if p in true_hand:
                    true_hand.remove(p)
            true_melds += 1
            if et in ("chi", "pon"):
                kid = meta["kyoku_id"]
                turn = meta["turn"]
                pai_ja = mjai_tile_to_ja(ev["pai"])
                _check_point(kid, turn, "meld", f"{et} {pai_ja}", 13 - 3 * true_melds + 1)
        elif et == "ankan" and ev.get("actor") == viewer_seat:
            for c in ev.get("consumed", []):
                p = mjai_tile_to_ja(c)
                if p in true_hand:
                    true_hand.remove(p)
            true_melds += 1
        elif et == "kakan" and ev.get("actor") == viewer_seat:
            p = mjai_tile_to_ja(ev["pai"])
            if p in true_hand:
                true_hand.remove(p)

    return res


def verify_inbox(
    inbox_dir: Path,
    player_name: str = "",
    limit: int | None = None,
) -> VerifySummary:
    """Verify all Tenhou/6 JSON files inside `inbox_dir`."""
    summary = VerifySummary()
    paths = sorted(inbox_dir.glob("*.json"))
    if limit is not None and limit > 0:
        paths = paths[-limit:]
    for jp in paths:
        verify_replay_file(jp, player_name=player_name, summary=summary)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify MJAI conversion, hand reconstruction, and board snapshots across local Tenhou/6 replays."
    )
    parser.add_argument(
        "--inbox",
        type=Path,
        default=None,
        help="Path to directory containing Tenhou/6 *.json replays (default: $TONPUU_DATA_DIR/inbox).",
    )
    parser.add_argument(
        "--player",
        default=os.environ.get("TARGET_PLAYER_NAME", ""),
        help="Target player name (default: $TARGET_PLAYER_NAME, or seat 0 if omitted).",
    )
    parser.add_argument(
        "--last",
        type=int,
        default=None,
        help="Check only the latest N replay files.",
    )
    args = parser.parse_args(argv)
    inbox_dir = args.inbox or (resolve_default_data_dir() / "inbox")
    if not inbox_dir.is_dir():
        print(f"Inbox directory not found: {inbox_dir}", file=sys.stderr)
        return 2

    summary = verify_inbox(inbox_dir, player_name=args.player, limit=args.last)
    print(f"=== Replay Integrity Verification ({summary.games_checked} games, {summary.decisions_checked} points) ===")
    print(f"  1. Conversion errors       : {len(summary.conversion_errors)}")
    print(f"  2. Hand mismatches         : {len(summary.hand_mismatches)}")
    print(f"  3. Tile count anomalies    : {len(summary.count_anomalies)}")
    print(f"  4. Snapshot meld mismatches: {len(summary.snapshot_meld_mismatches)}")
    for label, items in (
        ("CONV", summary.conversion_errors),
        ("HAND", summary.hand_mismatches),
        ("LEN ", summary.count_anomalies),
        ("SNAP", summary.snapshot_meld_mismatches),
    ):
        for msg in items[:10]:
            print(f"    [{label}] {msg}")
    return 0 if summary.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
