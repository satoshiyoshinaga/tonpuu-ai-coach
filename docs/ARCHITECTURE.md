# Architecture & Invariants (`tonpuu-ai-coach`)

This document is the single-page map for contributors and AI agents maintaining `tonpuu-ai-coach`. Keep it concise and focused on stable boundaries and invariants rather than function-level details.

## Data Flow

```mermaid
flowchart LR
    T6["Tenhou/6 JSON<br/>(inbox/*.json)"] --> Conv["coach/mjai_converter.py<br/>MJAI stream & hand state"]
    Conv --> Run["coach/mikiri_runner.py<br/>mikiri-cli & cache"]
    Run --> Adp["coach/miai_adapter.py<br/>GameReview & Mortal match"]
    T6 --> Snap["coach/board_snapshot.py<br/>4-seat river/meld/dora snapshot"]
    Snap --> Adp
    Adp --> Coach["coach/gemini_coach.py<br/>coach/shanten.py"]
    Coach --> Ren["coach/renderer.py<br/>coach/table_renderer.py"]
    Ren --> HTML["Review HTML & *_coach.md"]

    T6 -.-> Ver["coach/verify.py<br/>Batch invariant verifier"]
    Conv -.-> Ver
    Snap -.-> Ver
```

## Module Map

| Module | Responsibility | Dependencies |
| :--- | :--- | :--- |
| `coach/mjai_converter.py` | Pure Tenhou/6 → MJAI event stream conversion, actual-action inference, canonical hand reconstruction | Stdlib only (zero internal deps) |
| `coach/mikiri_runner.py` | `mikiri-cli` subprocess execution, disk cache (`MIKIRI_CACHE_VERSION`), parallel batch runner, compatibility re-exports | `mjai_converter`, `miai_adapter` |
| `coach/miai_adapter.py` | Converts raw Miai JSON into `GameReview` / `MistakeEntry` and matches against Mortal | `mjai_converter`, `board_snapshot`, `parser` |
| `coach/board_snapshot.py` | Reconstructs 4-seat rivers, melds, riichi state, and visible kan-dora at a target moment | Stdlib only |
| `coach/shanten.py` | Exact shanten, live ukeire, yaku, and post-call discard evaluation | Stdlib only |
| `coach/parser.py` | Parses `mjai-reviewer` (Mortal/akochan) HTML reports into `GameReview` | Stdlib only |
| `coach/gemini_coach.py` | Mistake ranking, deterministic fact-block formatting, optional Gemini API prose coaching | `board_snapshot`, `shanten`, `parser` |
| `coach/renderer.py` / `table_renderer.py` | Dual-toggle HTML injection (Miai primary / Mortal toggle) and ASCII/HTML table rendering | `gemini_coach`, `board_snapshot`, `shanten` |
| `coach/server.py` / `cli.py` | Local HTTP review server (`tonpuu-server`) and single-report CLI (`tonpuu-coach`) | All pipeline modules |
| `coach/crosscheck.py` / `miai_stats.py` / `stats.py` / `dashboard.py` / `profile.py` | Cross-game analytics, time-series PNGs, and interactive rank-point × AI dashboard | `mikiri_runner`, `parser` |
| `coach/verify.py` | Batch invariant verifier (`tonpuu-verify`) for local `inbox/*.json` archives | `mjai_converter`, `board_snapshot` |

## Invariants (Do Not Break)

1. **Single source of truth for hand state**: Never write a separate Tenhou/6 draw/discard loop to reconstruct concealed hands. Always derive viewer hands from `tenhou6_to_mjai_events()` in `coach/mjai_converter.py`.
2. **Viewer-centric turn numbering**: All decision metadata (`tsumo`, `dahai`, `meld`) must record `turn` from `viewer_seat`'s perspective (`0` before viewer's first draw, matching `mjai-reviewer` / Mortal conventions).
3. **Call priority & kan timing**:
   - On simultaneous calls for the same discard, **pon / daiminkan take priority over chi** (enforced in both `mjai_converter.py` and `board_snapshot.py`).
   - Ankan reveals kan-dora immediately; kakan / daiminkan reveal kan-dora after the rinshan discard (never leak future kan-dora).
   - Post-meld discard snapshots (`trigger_kind == "meld"`) must already include the newly called meld.
4. **Cache versioning**: Whenever `mikiri_runner.py` or `mjai_converter.py` changes the shape or semantics of cached `decisions` (e.g. `turn`, `trigger_kind`, `pt_loss`), bump `MIKIRI_CACHE_VERSION` so stale disk caches regenerate automatically.
5. **Public repo boundary**: Never commit personal replay JSONs, player names, local paths, or API keys to this repository (enforced by `.githooks/pre-commit` and `pre-push`).

## Verification Workflow

Run both checks after modifying conversion, snapshot, shanten, or rendering logic:

```bash
# 1. Unit & regression test suite (always runs in pre-push and CI)
python -m unittest discover -s tests -q

# 2. Batch invariant check against your local private inbox (optional, zero personal data in repo)
python -m coach.verify --inbox /path/to/inbox --player "<PlayerName>"
```
