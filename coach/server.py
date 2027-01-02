#!/usr/bin/env python3
"""雀魂の天鳳/6 JSONを受け取り、自動で Mortal / Miai 解析＆ファクトパネル（任意で Gemini 解説）を注入するローカルサーバー。

使い方:
  tonpuu-server --engine mortal --player <あなたの雀魂プレイヤー名>
  python3 server.py --no-open
"""
from __future__ import annotations

import argparse
import datetime
import ipaddress
import itertools
import json
import os
import queue
import re
import subprocess
import threading
import time
import urllib.error
from html import escape as html_escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from coach import load_dotenv_defaults

PROJECT_ROOT = Path(__file__).resolve().parent.parent

MAX_BODY_BYTES = 10 * 1024 * 1024   # 10 MiB max JSON request payload
MAX_FETCH_BYTES = 16 * 1024 * 1024  # 16 MiB max proxied replay blob

DEFAULT_ALLOWED_WEB_ORIGINS = frozenset(
    {
        "https://game.mahjongsoul.com",
        "https://mahjongsoul.game.yo-star.com",
        "https://game.maj-soul.net",
        "https://game.maj-soul.com",
        "https://majsoul.union-game.com",
    }
)

DEFAULT_FETCH_HOST_SUFFIXES = (
    "mahjongsoul.com",
    "yo-star.com",
    "maj-soul.com",
    "maj-soul.net",
    "majsoul.com",
    "union-game.com",
)

TONPUU_MODES = {8, 11, 15}  # 4金東, 4玉東, 4王東
SYNC_LOCK = threading.Lock()
SYNC_STATE: dict = {
    "loaded": False,
    "games": [],
}
FAILED_REFS: set[str] = set()
PRIORITY_INTERACTIVE = 10
PRIORITY_BATCH = 20
_QUEUE_SEQ = itertools.count()
JOB_QUEUE: queue.PriorityQueue[tuple[int, int, dict]] = queue.PriorityQueue()
COACH_QUEUE: queue.Queue[dict] = queue.Queue()
_REF_LOCKS_GUARD = threading.Lock()
_REF_LOCKS: dict[str, threading.Lock] = {}
_SUMMARY_LOCK = threading.Lock()
PROCESSED_REFS: set[str] = set()


def _get_ref_lock(ref: str) -> threading.Lock:
    with _REF_LOCKS_GUARD:
        lock = _REF_LOCKS.get(ref)
        if lock is None:
            lock = threading.Lock()
            _REF_LOCKS[ref] = lock
        return lock


def enqueue_job(job: dict) -> int:
    """Enqueue a review/coach job, routing coach_only to the fast lane and prioritizing interactive jobs."""
    if job.get("coach_only", False):
        COACH_QUEUE.put(job)
        return 0
    priority = PRIORITY_BATCH if job.get("batch", False) else PRIORITY_INTERACTIVE
    JOB_QUEUE.put((priority, next(_QUEUE_SEQ), job))
    return priority

DEFAULT_MORTAL_MODEL = PROJECT_ROOT / "models" / "mortal.pth"
DEFAULT_GRP_MODEL = PROJECT_ROOT / "models" / "grp.pth"
DEFAULT_REPO_TACTICS = PROJECT_ROOT / "docker" / "akochan-reviewer" / "tactics.json"

DATA_DIR = PROJECT_ROOT / "data"
BASE_DIR = DATA_DIR
INBOX_DIR = DATA_DIR / "inbox"
REPORTS_DIR = DATA_DIR / "reports"
SUMMARY_PATH = REPORTS_DIR / "mortal_summary.jsonl"
MIAI_SUMMARY_PATH = REPORTS_DIR / "miai_summary.jsonl"
TACTICS_PATH = DEFAULT_REPO_TACTICS
CONFIG: dict = {}


def refresh_runtime_config(
    start_dir: Path | None = None,
    env_file: Path | None = None,
) -> None:
    """(Re)initialize paths and runtime CONFIG from environment / .env."""
    global DATA_DIR, BASE_DIR, INBOX_DIR, REPORTS_DIR, SUMMARY_PATH, MIAI_SUMMARY_PATH, TACTICS_PATH, CONFIG

    if start_dir is not None or env_file is not None:
        load_dotenv_defaults(start_dir=start_dir, env_file=env_file)

    DATA_DIR = Path(os.environ.get("TONPUU_DATA_DIR", str(PROJECT_ROOT / "data"))).resolve()
    BASE_DIR = DATA_DIR
    INBOX_DIR = DATA_DIR / "inbox"
    REPORTS_DIR = DATA_DIR / "reports"
    SUMMARY_PATH = REPORTS_DIR / "mortal_summary.jsonl"
    MIAI_SUMMARY_PATH = REPORTS_DIR / "miai_summary.jsonl"

    env_tactics = os.environ.get("AKOCHAN_TACTICS_PATH")
    if env_tactics:
        TACTICS_PATH = Path(env_tactics).resolve()
    elif (DATA_DIR / "tactics.json").is_file():
        TACTICS_PATH = (DATA_DIR / "tactics.json").resolve()
    else:
        TACTICS_PATH = DEFAULT_REPO_TACTICS

    CONFIG = {
        "player_name": os.environ.get("TARGET_PLAYER_NAME", ""),
        "auto_open": True,
        "engine": os.environ.get("REVIEW_ENGINE", "akochan"),
        "akochan_image": os.environ.get("AKOCHAN_IMAGE", "akochan-reviewer:local"),
        "mortal_image": os.environ.get("MORTAL_IMAGE", "mortal-reviewer:local"),
        "mortal_model": Path(os.environ.get("MORTAL_MODEL", str(DEFAULT_MORTAL_MODEL))),
        "grp_model": Path(os.environ.get("MORTAL_GRP_MODEL", str(DEFAULT_GRP_MODEL))),
        "enable_coach": True,
        "coach_with_gemini": os.environ.get("COACH_WITH_GEMINI", "0") == "1",
        "coach_top": int(os.environ["COACH_TOP_N"]) if os.environ.get("COACH_TOP_N") else None,
        "coach_s_threshold": float(os.environ.get("COACH_S_THRESHOLD", "3.0")),
        "coach_min_loss": float(os.environ.get("COACH_MIN_LOSS", "1.5")),
        "coach_max_mistakes": int(os.environ.get("COACH_MAX_MISTAKES", "8")),
        "enable_miai": os.environ.get("ENABLE_MIAI", "1") != "0",
        "auto_dashboard": os.environ.get("ENABLE_AUTO_DASHBOARD", "1") != "0",
        "auto_portfolio": os.environ.get("ENABLE_AUTO_PORTFOLIO", "1") != "0",
        "portfolio_last_n": int(os.environ.get("AUTO_PORTFOLIO_LAST_N", "30")),
        "miai_bot": os.environ.get("MIAI_BOT", "C"),
        "miai_s_threshold": float(os.environ.get("MIAI_S_THRESHOLD", "0.40")),
        "miai_a_threshold": float(os.environ.get("MIAI_A_THRESHOLD", "0.15")),
        "batch_limit": int(os.environ.get("SYNC_BATCH_LIMIT", "10")),
        "sync_interval_ms": int(os.environ.get("SYNC_INTERVAL_MS", "5000")),
        "sync_jitter_ms": int(os.environ.get("SYNC_JITTER_MS", "7000")),
        "sync_cooldown_sec": int(os.environ.get("SYNC_COOLDOWN_SEC", "1800")),
        "sync_lookback_days": int(os.environ.get("SYNC_LOOKBACK_DAYS", "30")),
        "backfill_since_ts": 0,
    }


refresh_runtime_config()


def is_allowed_origin(origin: str | None) -> bool:
    """Validate browser Origin header to prevent cross-site abuse of localhost endpoints."""
    if not origin:
        return True
    norm = origin.strip().rstrip("/")
    if not norm:
        return True

    parsed = urlparse(norm)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").lower()

    if scheme in ("chrome-extension", "moz-extension") and parsed.netloc:
        return True
    if scheme in ("http", "https") and host in ("127.0.0.1", "localhost"):
        return True
    if norm in DEFAULT_ALLOWED_WEB_ORIGINS:
        return True

    extra = os.environ.get("TONPUU_ALLOWED_ORIGINS", "")
    if extra:
        allowed_extra = {item.strip().rstrip("/") for item in extra.split(",") if item.strip()}
        if norm in allowed_extra:
            return True
    return False


def is_allowed_fetch_url(target_url: str) -> bool:
    """Allow /fetch-url only for HTTPS replay CDN hosts (blocks SSRF / arbitrary open proxy)."""
    if not target_url or not isinstance(target_url, str):
        return False
    parsed = urlparse(target_url.strip())
    if (parsed.scheme or "").lower() != "https":
        return False
    if parsed.username or parsed.password:
        return False
    try:
        port = parsed.port
    except ValueError:
        return False
    if port not in (None, 443):
        return False

    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        return False
    try:
        ipaddress.ip_address(host)
        return False
    except ValueError:
        pass

    suffixes = list(DEFAULT_FETCH_HOST_SUFFIXES)
    extra_hosts = os.environ.get("TONPUU_FETCH_ALLOW_HOSTS", "")
    if extra_hosts:
        suffixes.extend(h.strip().lower().lstrip(".") for h in extra_hosts.split(",") if h.strip())

    return any(host == s or host.endswith("." + s) for s in suffixes)


class _SafeRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not is_allowed_fetch_url(newurl):
            raise urllib.error.HTTPError(
                newurl, 403, "redirect to disallowed host blocked", headers, fp
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _safe_ref(ref: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", ref)


def _games_cache_path() -> Path:
    existing = sorted(BASE_DIR.glob("player_games_*.json"))
    if existing:
        return existing[0]
    return BASE_DIR / "player_games_local.json"


def load_player_games() -> list[dict]:
    """ローカルキャッシュ（DATA_DIR/player_games_*.json）を読み込む。"""
    with SYNC_LOCK:
        if SYNC_STATE["loaded"]:
            return SYNC_STATE["games"]

        cache_file = _games_cache_path()
        games: list[dict] = []
        if cache_file.exists():
            try:
                games = json.loads(cache_file.read_text(encoding="utf-8"))
            except Exception:
                games = []
        else:
            seed_files = sorted(BASE_DIR.glob("cache_*.json"))
            if seed_files:
                try:
                    games = json.loads(seed_files[0].read_text(encoding="utf-8"))
                    cache_file.write_text(json.dumps(games, ensure_ascii=False), encoding="utf-8")
                    print(
                        f"[sync] seeded {len(games)} games from {seed_files[0].name}",
                        flush=True,
                    )
                except Exception:
                    games = []

        games.sort(key=lambda g: int(g.get("startTime") or 0), reverse=True)
        SYNC_STATE["games"] = games
        SYNC_STATE["loaded"] = True
        return games


def merge_player_games(incoming: list[dict]) -> dict:
    """拡張機能（雀魂公式 fetchGameRecordList）から受け取った対局一覧をキャッシュへマージする。"""
    games = load_player_games()
    with SYNC_LOCK:
        by_uuid: dict[str, dict] = {}
        for g in games:
            u = g.get("uuid")
            if u:
                by_uuid[u] = g

        added = 0
        for item in incoming:
            if not isinstance(item, dict):
                continue
            u = str(item.get("uuid") or "")
            if not u:
                continue
            if u not in by_uuid:
                added += 1
            by_uuid[u] = {
                "uuid": u,
                "startTime": int(item.get("startTime") or item.get("start_time") or 0),
                "endTime": int(item.get("endTime") or item.get("end_time") or 0),
                "modeId": int(item.get("modeId") or item.get("mode_id") or 0),
            }

        merged = sorted(
            by_uuid.values(),
            key=lambda g: int(g.get("startTime") or 0),
            reverse=True,
        )
        SYNC_STATE["games"] = merged
        BASE_DIR.mkdir(parents=True, exist_ok=True)
        cache_file = _games_cache_path()
        cache_file.write_text(json.dumps(merged, ensure_ascii=False), encoding="utf-8")
        print(
            f"[sync] merged {len(incoming)} records from Majsoul (+{added} new, total={len(merged)})",
            flush=True,
        )
        return {"added": added, "total": len(merged)}


def _needs_backfill(games: list[dict], since_ts: int) -> bool:
    """since_ts 以降に連続した最新キャッシュがあるか簡易判定（最初の15日間に記録が無ければ補完要）。"""
    if since_ts <= 0:
        return False
    window_end = since_ts + 15 * 86400
    for g in games:
        ts = int(g.get("startTime") or 0)
        if since_ts <= ts <= window_end:
            return False
    return True


def get_pending_tonpuu_uuids(limit: int, now_ts: int | None = None) -> dict:
    games = load_player_games()
    tonpuu_games = [g for g in games if g.get("modeId") in TONPUU_MODES and g.get("uuid")]
    latest_ts = int(games[0].get("startTime") or 0) if games else 0
    since_ts = int(CONFIG.get("backfill_since_ts") or 0)
    lookback_days = int(CONFIG.get("sync_lookback_days") or 0)
    if since_ts > 0:
        min_start_ts = since_ts
    elif lookback_days > 0:
        base_now = int(now_ts if now_ts is not None else time.time())
        min_start_ts = base_now - lookback_days * 86400
    else:
        min_start_ts = 0

    pending: list[str] = []
    for g in tonpuu_games:
        start_ts = int(g.get("startTime") or 0)
        if min_start_ts > 0 and start_ts < min_start_ts:
            continue
        uuid = g["uuid"]
        sref = _safe_ref(uuid)
        if sref in FAILED_REFS:
            continue
        if (INBOX_DIR / f"{sref}.json").exists():
            continue
        pending.append(uuid)
    return {
        "uuids": pending[:limit],
        "total_tonpuu": len(tonpuu_games),
        "total_pending": len(pending),
        "latest_cached_start_time": latest_ts,
        "backfill_until_ts": since_ts,
        "backfill_needed": _needs_backfill(games, since_ts),
        "sync_lookback_days": lookback_days,
        "sync_min_start_time": min_start_ts,
        "batch_limit": limit,
        "interval_ms": CONFIG["sync_interval_ms"],
        "jitter_ms": CONFIG["sync_jitter_ms"],
        "cooldown_sec": CONFIG["sync_cooldown_sec"],
    }


def append_summary(entry: dict) -> None:
    with _SUMMARY_LOCK:
        REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        with SUMMARY_PATH.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def append_miai_summary(entry: dict) -> None:
    with _SUMMARY_LOCK:
        REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        with MIAI_SUMMARY_PATH.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _has_miai_summary_for_ref(ref: str) -> bool:
    with _SUMMARY_LOCK:
        if not MIAI_SUMMARY_PATH.is_file():
            return False
        try:
            for line in MIAI_SUMMARY_PATH.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                if json.loads(line).get("ref") == ref:
                    return True
        except Exception:
            return False
        return False


def run_miai_analysis_for_game(
    ref: str,
    json_path: Path,
    html_path: Path,
    played_at: str | None,
    seat: int,
    is_batch: bool,
) -> dict | None:
    """Run Miai (mikiri --outcome) locally without Gemini API and append miai_summary.jsonl."""
    from coach.mikiri_runner import (
        analyze_game_with_mikiri,
        match_mikiri_for_mistake,
        resolve_default_mikiri_cli,
        resolve_default_model_path,
    )

    mikiri_cli = resolve_default_mikiri_cli()
    mikiri_model = resolve_default_model_path()
    if not mikiri_cli.is_file() or not mikiri_model.is_file():
        return None
    if not json_path.is_file():
        return None

    bot = str(CONFIG["miai_bot"])
    s_th = float(CONFIG["miai_s_threshold"])
    a_th = float(CONFIG["miai_a_threshold"])
    t0 = time.time()
    mk = analyze_game_with_mikiri(
        json_path,
        player_name=CONFIG["player_name"],
        bot=bot,
        east_only=True,
        top_k=40,
        with_outcome=True,
    )
    elapsed = time.time() - t0
    decs = mk.get("decisions") or []
    total_d = int(mk.get("total_decisions") or len(decs))
    matched_d = int(mk.get("matched_decisions") or 0)
    match_rate = float(mk.get("match_rate") or 0.0)
    s_cnt = sum(1 for d in decs if not d.get("match") and float(d.get("pt_loss") or 0.0) >= s_th)
    a_cnt = sum(
        1
        for d in decs
        if not d.get("match") and a_th <= float(d.get("pt_loss") or 0.0) < s_th
    )
    sa_rate = round((s_cnt + a_cnt) / total_d * 100.0, 2) if total_d > 0 else 0.0
    total_pt_loss = float(mk.get("total_pt_loss") or 0.0)
    avg_pt_loss = round(total_pt_loss / total_d, 4) if total_d > 0 else 0.0

    # Cross-check with Mortal HTML if available to count common NG
    common_ng: int | None = None
    if html_path.is_file():
        try:
            from coach.parser import parse_mjai_html

            m_review = parse_mjai_html(html_path)
            c_ng = 0
            for mm in m_review.mistakes:
                if mm.ev_loss < float(CONFIG["coach_min_loss"]):
                    continue
                info = match_mikiri_for_mistake(mm, mk)
                if info and info.get("verdict") == "both_agree_same":
                    c_ng += 1
            common_ng = c_ng
        except Exception:
            common_ng = None

    rec = {
        "ref": ref,
        "played_at": played_at,
        "timestamp": int(time.time()),
        "engine": "miai",
        "bot": bot,
        "east_only": True,
        "model": mk.get("model", mikiri_model.name),
        "seat": seat,
        "match_count": matched_d,
        "total_decisions": total_d,
        "match_rate": match_rate,
        "s_count": s_cnt,
        "a_count": a_cnt,
        "sa_rate": sa_rate,
        "total_pt_loss": round(total_pt_loss, 4),
        "avg_pt_loss": avg_pt_loss,
        "common_ng_count": common_ng,
        "elapsed_sec": round(elapsed, 2),
        "batch": is_batch,
    }
    append_miai_summary(rec)
    cng_str = f", common_NG={common_ng}" if common_ng is not None else ""
    print(
        f"[worker] DONE {ref} (miai {bot}{', batch' if is_batch else ''}) in {elapsed:.1f}s "
        f"(match={match_rate:.1f}%, S={s_cnt}, A={a_cnt}, S+A={sa_rate:.1f}%, avg_pt={avg_pt_loss:.3f}{cng_str})",
        flush=True,
    )
    return rec


def requeue_unreviewed_inbox() -> int:
    INBOX_DIR.mkdir(parents=True, exist_ok=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    suffix = "_mortal" if CONFIG["engine"] == "mortal" else ""
    queued = 0
    for json_path in sorted(INBOX_DIR.glob("*.json"), reverse=True):
        sref = json_path.stem
        if (REPORTS_DIR / f"{sref}{suffix}.html").exists():
            continue
        try:
            tenhou_log = json.loads(json_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        seat = detect_seat(tenhou_log, CONFIG["player_name"])
        PROCESSED_REFS.add(sref)
        enqueue_job({"ref": sref, "seat": seat, "batch": True})
        queued += 1
    return queued


def notify_macos(title: str, message: str) -> None:
    try:
        subprocess.run(
            [
                "osascript",
                "-e",
                "on run argv",
                "-e",
                "display notification (item 2 of argv) with title (item 1 of argv)",
                "-e",
                "end run",
                "--",
                str(title),
                str(message),
            ],
            check=False,
            timeout=5,
        )
    except Exception:
        pass


def detect_seat(tenhou_log: dict, player_name: str) -> int:
    names = tenhou_log.get("name", [])
    for idx, name in enumerate(names):
        if name == player_name:
            return idx
    return 0


def parse_rating_from_log(output: str) -> str | None:
    matches = re.findall(r"\(\d+/\d+/\d+,\s*([0-9.]+)\)", output)
    return matches[-1] if matches else None


def parse_report_metrics(html_path: Path) -> dict:
    """生成された mjai-reviewer HTML から rating と AI一致率を抽出する。"""
    metrics: dict = {
        "rating": None,
        "match_count": None,
        "total_decisions": None,
        "match_rate": None,
    }
    if not html_path.exists():
        return metrics
    try:
        text = html_path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return metrics

    m_rating = re.search(r"<dt>(?:rating|レーティング)<dd>([0-9]+(?:\.[0-9]+)?)", text, re.IGNORECASE)
    if m_rating:
        metrics["rating"] = float(m_rating.group(1))

    m_match = re.search(
        r"<dt>(?:AI一致率|Matches/total)<dd>(\d+)/(\d+)\s*=\s*([0-9]+(?:\.[0-9]+)?)%",
        text,
        re.IGNORECASE,
    )
    if m_match:
        metrics["match_count"] = int(m_match.group(1))
        metrics["total_decisions"] = int(m_match.group(2))
        metrics["match_rate"] = float(m_match.group(3))
    return metrics


def extract_game_info(json_path: Path) -> tuple[str | None, str | None]:
    """inbox JSON の title から (対局卓, 対局日時) を取り出す。"""
    if not json_path.exists():
        return None, None
    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
    except Exception:
        return None, None
    title = data.get("title")
    if isinstance(title, list):
        room = str(title[0]).strip() if len(title) >= 1 and title[0] else None
        played_at = str(title[1]).strip() if len(title) >= 2 and title[1] else None
        return room, played_at
    return None, None


def inject_game_metadata(html_path: Path, json_path: Path) -> str | None:
    """レポートHTMLに対局日時・対局卓を冪等に埋め込み、対局日時文字列を返す。"""
    room, played_at = extract_game_info(json_path)
    if not played_at or not html_path.exists():
        return played_at
    try:
        text = html_path.read_text(encoding="utf-8")
    except Exception:
        return played_at

    updated = text
    if "<dt>対局日時<dd>" not in updated:
        rows = f"<dt>対局日時<dd>{html_escape(played_at)}"
        if room:
            rows = f"<dt>対局卓<dd>{html_escape(room)}{rows}"
        if "<dt>対局の長さ<dd>" in updated:
            updated = updated.replace("<dt>対局の長さ<dd>", f"{rows}<dt>対局の長さ<dd>", 1)
        elif "<dt>生成日時<dd>" in updated:
            updated = updated.replace("<dt>生成日時<dd>", f"{rows}<dt>生成日時<dd>", 1)

    if "<title>牌譜検討</title>" in updated:
        updated = updated.replace(
            "<title>牌譜検討</title>",
            f"<title>牌譜検討 ({html_escape(played_at)})</title>",
            1,
        )

    if updated != text:
        html_path.write_text(updated, encoding="utf-8")
    return played_at


def has_gemini_coach(html_path: Path, *, require_gemini: bool = False) -> bool:
    if not html_path.exists():
        return False
    try:
        text = html_path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return False
    if "(API失敗・盤面のみ表示)" in text or "※Gemini API エラー（" in text:
        return False
    has_markers = (
        "<!-- GEMINI_COACH_SUMMARY_START -->" in text
        or "<!-- GEMINI_COACH_ENTRY_START -->" in text
    )
    if not has_markers:
        return False
    if require_gemini:
        return (
            "gc-summary-advice" in text
            or "<!-- GEMINI_COACH_ENTRY_START -->" in text
            or "gc-no-major" in text
        )
    return True


def update_point_ai_dashboard() -> Path | None:
    """Refresh reports/point_ai_dashboard.html atomically after review completion."""
    try:
        from coach.dashboard import build_dashboard_html, load_dashboard_rows

        player, rows = load_dashboard_rows(
            inbox_dir=INBOX_DIR,
            reports_dir=REPORTS_DIR,
            player_name=CONFIG.get("player_name", ""),
        )
        if not rows:
            return None
        out_path = REPORTS_DIR / "point_ai_dashboard.html"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        html_doc = build_dashboard_html(player, rows)
        tmp_path = out_path.with_suffix(".html.tmp")
        tmp_path.write_text(html_doc, encoding="utf-8")
        os.replace(tmp_path, out_path)
        print(f"[worker] updated dashboard ({len(rows)} games) -> {out_path.name}", flush=True)
        return out_path
    except Exception as exc:
        print(f"[worker] dashboard update skipped/failed: {exc}", flush=True)
        return None


def update_portfolio_summary() -> Path | None:
    """Refresh reports/portfolio_summary.html (and .md) atomically after review completion."""
    try:
        from coach.portfolio import analyze_portfolio, render_portfolio_markdown
        from coach.portfolio_html import render_portfolio_html

        last_n_raw = int(CONFIG.get("portfolio_last_n", 30) or 0)
        last_n = last_n_raw if last_n_raw > 0 else None
        pa = analyze_portfolio(
            inbox_dir=INBOX_DIR,
            reports_dir=REPORTS_DIR,
            player_name=CONFIG.get("player_name", ""),
            last_n=last_n,
            miai_bot=str(CONFIG.get("miai_bot", "C")),
        )
        if pa.basic.games == 0:
            return None

        REPORTS_DIR.mkdir(parents=True, exist_ok=True)
        md_out = REPORTS_DIR / "portfolio_summary.md"
        md_tmp = md_out.with_suffix(".md.tmp")
        md_tmp.write_text(render_portfolio_markdown(pa), encoding="utf-8")
        os.replace(md_tmp, md_out)

        html_out = REPORTS_DIR / "portfolio_summary.html"
        html_tmp = html_out.with_suffix(".html.tmp")
        html_tmp.write_text(
            render_portfolio_html(pa, reports_dir=REPORTS_DIR, inbox_dir=INBOX_DIR),
            encoding="utf-8",
        )
        os.replace(html_tmp, html_out)
        print(
            f"[worker] updated portfolio ({pa.basic.games} games) -> {html_out.name}",
            flush=True,
        )
        return html_out
    except Exception as exc:
        print(f"[worker] portfolio update skipped/failed: {exc}", flush=True)
        return None


def _process_coach_only_job(ref: str, seat: int) -> None:
    engine = CONFIG["engine"]
    json_path = INBOX_DIR / f"{ref}.json"
    suffix = "_mortal" if engine == "mortal" else ""
    html_path = REPORTS_DIR / f"{ref}{suffix}.html"
    if not html_path.exists():
        return

    played_at = inject_game_metadata(html_path, json_path)
    metrics = parse_report_metrics(html_path)
    rating_str = f"{metrics['rating']:.3f}" if metrics["rating"] is not None else "N/A"
    print(
        f"[coach-worker] reuse existing report: {ref} (rating={rating_str})",
        flush=True,
    )
    if CONFIG["enable_miai"] and json_path.is_file() and not _has_miai_summary_for_ref(ref):
        try:
            run_miai_analysis_for_game(
                ref=ref,
                json_path=json_path,
                html_path=html_path,
                played_at=played_at,
                seat=seat,
                is_batch=False,
            )
        except Exception as miai_exc:
            print(f"[coach-worker] miai skipped/failed for {ref}: {miai_exc}", flush=True)
    want_gemini = bool(CONFIG.get("coach_with_gemini", False))
    if CONFIG["enable_coach"] and not has_gemini_coach(
        html_path, require_gemini=want_gemini
    ):
        try:
            from coach.cli import run_coach_on_report

            print(
                f"[coach-worker] running coach injection on cached report: {ref}",
                flush=True,
            )
            run_coach_on_report(
                html_path,
                top_n=CONFIG["coach_top"],
                s_threshold=CONFIG["coach_s_threshold"],
                a_threshold=CONFIG["coach_min_loss"],
                max_mistakes=CONFIG["coach_max_mistakes"],
                inject_html=True,
                enable_gemini=want_gemini,
            )
        except Exception as coach_exc:
            print(f"[coach-worker] coach skipped/failed for {ref}: {coach_exc}", flush=True)
    notify_macos(f"{engine}レポート表示", f"Rating: {rating_str} - {ref}")
    if CONFIG["auto_open"] and html_path.exists():
        subprocess.run(["open", str(html_path)], check=False)


def coach_worker_loop() -> None:
    INBOX_DIR.mkdir(parents=True, exist_ok=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)

    while True:
        job = COACH_QUEUE.get()
        try:
            ref = job["ref"]
            seat = job["seat"]
            with _get_ref_lock(ref):
                _process_coach_only_job(ref, seat)
        except Exception as exc:
            print(f"[coach-worker] unexpected error: {exc}", flush=True)
        finally:
            COACH_QUEUE.task_done()


def _process_review_job(job: dict) -> None:
    ref = job["ref"]
    seat = job["seat"]
    is_batch = bool(job.get("batch", False))
    coach_only = bool(job.get("coach_only", False))
    engine = CONFIG["engine"]
    json_path = INBOX_DIR / f"{ref}.json"
    suffix = "_mortal" if engine == "mortal" else ""
    html_path = REPORTS_DIR / f"{ref}{suffix}.html"

    with _get_ref_lock(ref):
        if is_batch and html_path.exists():
            if CONFIG["enable_miai"] and json_path.is_file() and not _has_miai_summary_for_ref(ref):
                try:
                    played_at = inject_game_metadata(html_path, json_path)
                    run_miai_analysis_for_game(
                        ref=ref,
                        json_path=json_path,
                        html_path=html_path,
                        played_at=played_at,
                        seat=seat,
                        is_batch=True,
                    )
                except Exception as miai_exc:
                    print(f"[worker] miai skipped/failed for {ref}: {miai_exc}", flush=True)
            print(f"[worker] skip duplicate batch (already reviewed): {ref}", flush=True)
            return

        if (coach_only or not is_batch) and html_path.exists():
            _process_coach_only_job(ref, seat)
            return

        print(
            f"[worker] start review ({engine}{', batch' if is_batch else ''}): {ref} (seat={seat})",
            flush=True,
        )
        t0 = time.time()
        if engine == "mortal":
            mortal_model = Path(CONFIG["mortal_model"]).resolve()
            grp_model = Path(CONFIG["grp_model"]).resolve()
            # mjai-reviewer refuses tonpuu logs for `-e mortal`, so patch rule.disp temporarily
            # while keeping all East 1-4 kyokus intact for our tonpuu-trained Mortal + GRP models.
            out_dir = BASE_DIR / "out"
            out_dir.mkdir(parents=True, exist_ok=True)
            patched_json = out_dir / f"{ref}_mortal_in.json"
            raw_log = json.loads(json_path.read_text(encoding="utf-8"))
            orig_disp = ""
            if isinstance(raw_log.get("rule"), dict) and isinstance(raw_log["rule"].get("disp"), str):
                orig_disp = raw_log["rule"]["disp"]
                raw_log["rule"]["disp"] = orig_disp.replace("東", "南")
            patched_json.write_text(json.dumps(raw_log, ensure_ascii=False), encoding="utf-8")

            cmd = [
                "docker", "run", "--rm",
                "-v", f"{BASE_DIR}:/work",
                "-v", f"{mortal_model}:/models/mortal.pth:ro",
                "-v", f"{grp_model}:/models/grp.pth:ro",
                CONFIG["mortal_image"],
                "-e", "mortal",
                "--mortal-exe", "/app/mortal/mortal",
                "--mortal-cfg", "/app/mortal/config.toml",
                "--no-open",
                "--show-rating",
                "--lang", "ja",
                "-i", f"/work/out/{patched_json.name}",
                "-a", str(seat),
                "-o", f"/work/reports/{html_path.name}",
            ]
        else:
            patched_json = None
            orig_disp = ""
            cmd = [
                "docker", "run", "--rm",
                "-v", f"{DATA_DIR}:/work",
            ]
            if TACTICS_PATH.resolve() != (DATA_DIR / "tactics.json").resolve():
                cmd.extend(["-v", f"{TACTICS_PATH}:/work/tactics.json:ro"])
            cmd.extend(
                [
                    CONFIG["akochan_image"],
                    "-e", "akochan",
                    "--akochan-tactics", "/work/tactics.json",
                    "--no-open",
                    "--show-rating",
                    "--lang", "ja",
                    "-i", f"/work/inbox/{json_path.name}",
                    "-a", str(seat),
                    "-o", f"/work/reports/{html_path.name}",
                ]
            )
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if patched_json is not None and patched_json.exists():
            patched_json.unlink(missing_ok=True)
        if proc.returncode == 0 and engine == "mortal" and html_path.exists():
            # Restore tonpuu display labels in generated HTML
            html_text = html_path.read_text(encoding="utf-8")
            html_text = html_text.replace("<dt>対局の長さ<dd>半荘", "<dt>対局の長さ<dd>東風")
            if orig_disp and orig_disp != orig_disp.replace("東", "南"):
                html_text = html_text.replace(orig_disp.replace("東", "南"), orig_disp)
            html_path.write_text(html_text, encoding="utf-8")
        elapsed = time.time() - t0
        combined = (proc.stdout or "") + "\n" + (proc.stderr or "")

        if proc.returncode != 0:
            print(f"[worker] FAILED {ref} ({engine}, {elapsed:.1f}s):\n{combined}", flush=True)
            notify_macos(f"{engine}解析エラー", f"{ref} の解析に失敗しました")
            return

        played_at = inject_game_metadata(html_path, json_path)
        metrics = parse_report_metrics(html_path)
        rating_val = metrics["rating"]
        if rating_val is None:
            fallback = parse_rating_from_log(combined)
            if fallback is not None:
                rating_val = float(fallback)
        rating_str = f"{rating_val:.3f}" if rating_val is not None else "N/A"
        match_str = (
            f", match={metrics['match_rate']:.1f}%"
            if metrics["match_rate"] is not None
            else ""
        )
        print(
            f"[worker] DONE {ref} ({engine}) in {elapsed:.1f}s "
            f"(rating={rating_str}{match_str}) -> {html_path}",
            flush=True,
        )

        append_summary(
            {
                "ref": ref,
                "played_at": played_at,
                "timestamp": int(time.time()),
                "engine": engine,
                "model": CONFIG["mortal_model"].name if engine == "mortal" else "akochan",
                "seat": seat,
                "rating": rating_val,
                "match_count": metrics["match_count"],
                "total_decisions": metrics["total_decisions"],
                "match_rate": metrics["match_rate"],
                "elapsed_sec": round(elapsed, 2),
                "batch": is_batch,
                "html": html_path.name,
            }
        )

        if CONFIG["enable_miai"]:
            try:
                run_miai_analysis_for_game(
                    ref=ref,
                    json_path=json_path,
                    html_path=html_path,
                    played_at=played_at,
                    seat=seat,
                    is_batch=is_batch,
                )
            except Exception as miai_exc:
                print(f"[worker] miai skipped/failed for {ref}: {miai_exc}", flush=True)

        if CONFIG["enable_coach"] and not is_batch and html_path.exists():
            try:
                from coach.cli import run_coach_on_report

                run_coach_on_report(
                    html_path,
                    top_n=CONFIG["coach_top"],
                    s_threshold=CONFIG["coach_s_threshold"],
                    a_threshold=CONFIG["coach_min_loss"],
                    max_mistakes=CONFIG["coach_max_mistakes"],
                    inject_html=True,
                    enable_gemini=bool(CONFIG.get("coach_with_gemini", False)),
                )
            except Exception as coach_exc:
                print(f"[worker] coach skipped/failed for {ref}: {coach_exc}", flush=True)

        if not is_batch:
            notify_macos(f"{engine}解析完了", f"Rating: {rating_str} ({elapsed:.0f}秒) - {ref}")

        if CONFIG["auto_open"] and not is_batch and html_path.exists():
            subprocess.run(["open", str(html_path)], check=False)

    if not is_batch or JOB_QUEUE.empty():
        if CONFIG["auto_dashboard"]:
            update_point_ai_dashboard()
        if CONFIG.get("auto_portfolio", True) and CONFIG["auto_dashboard"]:
            update_portfolio_summary()


def worker_loop() -> None:
    INBOX_DIR.mkdir(parents=True, exist_ok=True)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)

    while True:
        _priority, _seq, job = JOB_QUEUE.get()
        try:
            _process_review_job(job)
        except Exception as exc:
            print(f"[worker] unexpected error: {exc}", flush=True)
        finally:
            JOB_QUEUE.task_done()


class ReviewHandler(BaseHTTPRequestHandler):
    def _check_origin(self) -> bool:
        origin = self.headers.get("Origin")
        if not is_allowed_origin(origin):
            self._send_json(403, {"error": "forbidden origin"}, include_cors=False)
            return False
        return True

    def _apply_cors_headers(self) -> None:
        origin = self.headers.get("Origin")
        if origin and is_allowed_origin(origin):
            self.send_header("Access-Control-Allow-Origin", origin.strip().rstrip("/"))
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _send_json(self, status: int, payload: dict, *, include_cors: bool = True) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        if include_cors:
            self._apply_cors_headers()
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_body_bytes(self, *, allow_empty: bool = True) -> bytes | None:
        raw_len = self.headers.get("Content-Length", "0")
        try:
            length = int(raw_len)
        except ValueError:
            self._send_json(400, {"error": "invalid Content-Length"})
            return None
        if length < 0:
            self._send_json(400, {"error": "negative Content-Length"})
            return None
        if length > MAX_BODY_BYTES:
            self._send_json(413, {"error": f"payload too large (max {MAX_BODY_BYTES} bytes)"})
            return None
        if length == 0:
            if not allow_empty:
                self._send_json(400, {"error": "empty body"})
                return None
            return b""
        return self.rfile.read(length)

    def do_OPTIONS(self) -> None:
        if not self._check_origin():
            return
        self._send_json(200, {"ok": True})

    def do_GET(self) -> None:
        if not self._check_origin():
            return
        parsed = urlparse(self.path)
        if parsed.path == "/health":
            analysis_q = JOB_QUEUE.qsize()
            coach_q = COACH_QUEUE.qsize()
            self._send_json(
                200,
                {
                    "status": "ok",
                    "queue_size": analysis_q + coach_q,
                    "analysis_queue_size": analysis_q,
                    "coach_queue_size": coach_q,
                },
            )
            return
        if parsed.path == "/pending-uuids":
            qs = parse_qs(parsed.query)
            try:
                limit = max(1, min(500, int(qs.get("limit", [str(CONFIG["batch_limit"])])[0])))
            except ValueError:
                limit = CONFIG["batch_limit"]
            payload = get_pending_tonpuu_uuids(limit=limit)
            print(
                f"[sync] /pending-uuids -> returning {len(payload['uuids'])} "
                f"(pending={payload['total_pending']}/{payload['total_tonpuu']})",
                flush=True,
            )
            self._send_json(200, payload)
            return
        self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:
        if not self._check_origin():
            return
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)

        if parsed.path == "/sync/records":
            raw = self._read_body_bytes(allow_empty=True)
            if raw is None:
                return
            try:
                body = json.loads((raw or b"{}").decode("utf-8"))
                records = body.get("records") if isinstance(body, dict) else body
                if not isinstance(records, list):
                    raise ValueError("records must be a list")
            except Exception as exc:
                self._send_json(400, {"error": f"invalid records payload: {exc}"})
                return
            result = merge_player_games(records)
            self._send_json(200, {"ok": True, **result})
            return

        if parsed.path == "/sync/fail":
            raw = self._read_body_bytes(allow_empty=True)
            if raw is None:
                return
            try:
                body = json.loads((raw or b"{}").decode("utf-8"))
            except Exception:
                body = {}
            uuid = str(body.get("uuid") or "") if isinstance(body, dict) else ""
            reason = str(body.get("reason") or "unknown") if isinstance(body, dict) else "unknown"
            if uuid:
                FAILED_REFS.add(_safe_ref(uuid))
                print(f"[sync] marked failed: {uuid} ({reason})", flush=True)
            self._send_json(200, {"ok": True, "uuid": uuid})
            return

        if parsed.path == "/fetch-url":
            raw = self._read_body_bytes(allow_empty=False)
            if raw is None:
                return
            try:
                body = json.loads(raw.decode("utf-8"))
                target_url = str(body.get("url") or "") if isinstance(body, dict) else ""
            except Exception as exc:
                self._send_json(400, {"error": f"invalid json: {exc}"})
                return
            if not is_allowed_fetch_url(target_url):
                self._send_json(
                    403,
                    {"error": "disallowed target url (only official replay CDN https hosts permitted)"},
                )
                return
            try:
                opener = build_opener(_SafeRedirectHandler)
                req = Request(target_url, headers={"User-Agent": "tonpuu-ai-coach/1.0"})
                with opener.open(req, timeout=30) as resp:
                    data = resp.read(MAX_FETCH_BYTES + 1)
                if len(data) > MAX_FETCH_BYTES:
                    self._send_json(413, {"error": "upstream response too large"})
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self._apply_cors_headers()
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except urllib.error.HTTPError as exc:
                status = 403 if exc.code == 403 else 502
                self._send_json(status, {"error": f"fetch failed: HTTP {exc.code}"})
            except Exception as exc:
                self._send_json(502, {"error": f"fetch failed: {exc}"})
            return

        if parsed.path != "/review":
            self._send_json(404, {"error": "not found"})
            return

        raw = self._read_body_bytes(allow_empty=False)
        if raw is None:
            return
        try:
            tenhou_log = json.loads(raw.decode("utf-8"))
            if not isinstance(tenhou_log, dict):
                raise ValueError("payload must be a JSON object")
        except Exception as exc:
            self._send_json(400, {"error": f"invalid json: {exc}"})
            return

        is_batch = (
            qs.get("batch", ["0"])[0] in ("1", "true", "yes")
            or bool(tenhou_log.pop("_batch", False))
        )

        ref = str(tenhou_log.get("ref") or f"game_{int(time.time())}")
        safe_ref = _safe_ref(ref)

        suffix = "_mortal" if CONFIG["engine"] == "mortal" else ""
        html_exists = (REPORTS_DIR / f"{safe_ref}{suffix}.html").exists()
        if html_exists and is_batch:
            print(f"[server] skip duplicate (batch): {safe_ref}", flush=True)
            self._send_json(200, {"status": "skipped", "ref": safe_ref, "reason": "already reviewed"})
            return

        if html_exists and not is_batch:
            seat = detect_seat(tenhou_log, CONFIG["player_name"])
            PROCESSED_REFS.add(safe_ref)
            enqueue_job({"ref": safe_ref, "seat": seat, "batch": False, "coach_only": True})
            print(f"[server] queued (fast-lane coach/open): {safe_ref}", flush=True)
            self._send_json(
                202,
                {
                    "status": "queued",
                    "ref": safe_ref,
                    "seat": seat,
                    "cached": True,
                    "fast_lane": True,
                },
            )
            return

        INBOX_DIR.mkdir(parents=True, exist_ok=True)
        json_dest = INBOX_DIR / f"{safe_ref}.json"
        json_tmp = INBOX_DIR / f".{safe_ref}.json.tmp"
        json_tmp.write_text(
            json.dumps(tenhou_log, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(json_tmp, json_dest)

        seat = detect_seat(tenhou_log, CONFIG["player_name"])
        PROCESSED_REFS.add(safe_ref)
        enqueue_job({"ref": safe_ref, "seat": seat, "batch": is_batch})
        kind_label = "batch" if is_batch else "priority"
        print(
            f"[server] queued ({kind_label}): {safe_ref} (seat={seat})",
            flush=True,
        )
        self._send_json(202, {"status": "queued", "ref": safe_ref, "seat": seat, "batch": is_batch})

    def log_message(self, format: str, *args) -> None:
        pass


def main(
    argv: list[str] | None = None,
    *,
    start_dir: Path | None = None,
    env_file: Path | None = None,
) -> None:
    refresh_runtime_config(start_dir=start_dir, env_file=env_file)

    parser = argparse.ArgumentParser(
        description="Local Mortal + Miai auto-review server (deterministic fact panel + optional Gemini)"
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--player", default=CONFIG["player_name"])
    parser.add_argument(
        "--engine",
        choices=["mortal", "akochan"],
        default=CONFIG["engine"],
        help="解析エンジン（デフォルト: REVIEW_ENGINE または akochan）",
    )
    parser.add_argument(
        "--mortal-model",
        default=str(CONFIG["mortal_model"]),
        help="Mortal v4 の .pth モデルパス",
    )
    parser.add_argument(
        "--grp-model",
        default=str(CONFIG["grp_model"]),
        help="東風 GRP の .pth モデルパス",
    )
    parser.add_argument("--no-open", action="store_true")
    parser.add_argument("--no-coach", action="store_true", help="HTML へのファクトパネル／コーチ注入を無効化する")
    parser.add_argument(
        "--with-gemini",
        action="store_true",
        default=CONFIG["coach_with_gemini"],
        help="コーチ注入時に Gemini API による自然言語解説も生成する（環境変数 COACH_WITH_GEMINI=1 でも可）",
    )
    parser.add_argument(
        "--no-dashboard",
        action="store_true",
        help="対局解析完了後の point_ai_dashboard.html 自動更新を無効化する",
    )
    parser.add_argument(
        "--no-miai",
        action="store_true",
        help="バッチ・通常時の Miai (mikiri) 解析を無効化する",
    )
    parser.add_argument(
        "--miai-bot",
        default=CONFIG["miai_bot"],
        choices=["A", "B", "C", "H"],
        help="Miai ボットID（デフォルト: C）",
    )
    parser.add_argument(
        "--coach-top",
        type=int,
        default=CONFIG["coach_top"],
        help="抽出エラー件数を固定する場合に指定（未指定時は重大度しきい値ベース）",
    )
    parser.add_argument(
        "--coach-s-threshold",
        type=float,
        default=CONFIG["coach_s_threshold"],
        help="S級エラーの Q 値損失しきい値（デフォルト: 3.0）",
    )
    parser.add_argument(
        "--coach-min-loss",
        type=float,
        default=CONFIG["coach_min_loss"],
        help="A級エラー（抽出対象）の Q 値損失しきい値（デフォルト: 1.5）",
    )
    parser.add_argument(
        "--coach-max-mistakes",
        type=int,
        default=CONFIG["coach_max_mistakes"],
        help="自動抽出時の最大解説件数（デフォルト: 8）",
    )
    parser.add_argument(
        "--batch-limit",
        type=int,
        default=CONFIG["batch_limit"],
        help="自動同期1回あたりの最大取得件数（デフォルト: 10）",
    )
    parser.add_argument(
        "--sync-interval-ms",
        type=int,
        default=CONFIG["sync_interval_ms"],
        help="拡張機能からの牌譜取得リクエスト最小間隔ミリ秒（デフォルト: 5000）",
    )
    parser.add_argument(
        "--sync-jitter-ms",
        type=int,
        default=CONFIG["sync_jitter_ms"],
        help="リクエスト間隔に加えるランダム揺らぎ最大ミリ秒（デフォルト: 7000 → 5〜12秒）",
    )
    parser.add_argument(
        "--sync-cooldown-sec",
        type=int,
        default=CONFIG["sync_cooldown_sec"],
        help="前回の自動同期から次回開始までのクールダウン秒数（デフォルト: 1800 = 30分）",
    )
    parser.add_argument(
        "--sync-lookback-days",
        type=int,
        default=CONFIG["sync_lookback_days"],
        help="自動同期で遡る最大日数（デフォルト: 30、0で無制限。--backfill-since 指定時はそちらを優先）",
    )
    parser.add_argument(
        "--backfill-since",
        default="",
        help="この日付(YYYY-MM-DD)まで fetchGameRecordList でUUID一覧を遡って補完する（例: 2026-09-01）",
    )
    parser.add_argument(
        "--requeue-inbox",
        action="store_true",
        help="起動時に inbox/ 内の未解析JSONをバッチキューへ再投入する",
    )
    args = parser.parse_args(argv)

    CONFIG["player_name"] = args.player
    CONFIG["engine"] = args.engine
    CONFIG["mortal_model"] = Path(args.mortal_model)
    CONFIG["grp_model"] = Path(args.grp_model)
    CONFIG["auto_open"] = not args.no_open
    CONFIG["enable_coach"] = not args.no_coach
    CONFIG["coach_with_gemini"] = bool(args.with_gemini)
    if args.no_dashboard:
        CONFIG["auto_dashboard"] = False
    CONFIG["enable_miai"] = not args.no_miai
    CONFIG["miai_bot"] = args.miai_bot
    CONFIG["coach_top"] = args.coach_top
    CONFIG["coach_s_threshold"] = args.coach_s_threshold
    CONFIG["coach_min_loss"] = args.coach_min_loss
    CONFIG["coach_max_mistakes"] = args.coach_max_mistakes
    CONFIG["batch_limit"] = args.batch_limit
    CONFIG["sync_interval_ms"] = args.sync_interval_ms
    CONFIG["sync_jitter_ms"] = args.sync_jitter_ms
    CONFIG["sync_cooldown_sec"] = args.sync_cooldown_sec
    CONFIG["sync_lookback_days"] = args.sync_lookback_days
    if args.backfill_since:
        dt = datetime.datetime.strptime(args.backfill_since, "%Y-%m-%d")
        CONFIG["backfill_since_ts"] = int(dt.timestamp())
        print(f"[sync] backfill target enabled: since {args.backfill_since}", flush=True)

    if args.requeue_inbox:
        n_requeued = requeue_unreviewed_inbox()
        print(f"[server] requeued {n_requeued} unreviewed json files from inbox/", flush=True)

    worker = threading.Thread(target=worker_loop, daemon=True)
    worker.start()
    coach_worker = threading.Thread(target=coach_worker_loop, daemon=True)
    coach_worker.start()

    server = ThreadingHTTPServer((args.host, args.port), ReviewHandler)
    print(
        f"[server] listening on http://{args.host}:{args.port} "
        f"(engine={CONFIG['engine']}, miai={CONFIG['enable_miai']}:{CONFIG['miai_bot']}, "
        f"player={CONFIG['player_name']}, coach={CONFIG['enable_coach']})",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[server] shutting down...")


if __name__ == "__main__":
    main()
