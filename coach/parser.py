"""Parser for mjai-reviewer HTML reports (supports both akochan and Mortal outputs)."""
from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass, field
from pathlib import Path


# Mapping from mjai-reviewer SVG href (#pai-XX) to unambiguous Japanese Mahjong notation
PAI_MAP: dict[str, str] = {
    "e": "東",
    "s": "南",
    "w": "西",
    "n": "北",
    "p": "白",
    "f": "發",
    "c": "中",
    "5mr": "赤5m",
    "5pr": "赤5p",
    "5sr": "赤5s",
}

WINDS = ["東", "南", "西", "北"]


def pai_code_to_ja(code: str) -> str:
    c = code.strip().lower()
    if c in PAI_MAP:
        return PAI_MAP[c]
    return c


def tenhou_code_to_ja(code: int) -> str:
    if code == 51:
        return "赤5m"
    if code == 52:
        return "赤5p"
    if code == 53:
        return "赤5s"
    if 11 <= code <= 19:
        return f"{code - 10}m"
    if 21 <= code <= 29:
        return f"{code - 20}p"
    if 31 <= code <= 39:
        return f"{code - 30}s"
    honors = {41: "東", 42: "南", 43: "西", 44: "北", 45: "白", 46: "發", 47: "中"}
    return honors.get(code, str(code))


def dora_from_indicator(code: int) -> str:
    """Convert a Tenhou dora indicator tile code to the actual dora tile name."""
    if code == 51:
        return "6m"
    if code == 52:
        return "6p"
    if code == 53:
        return "6s"
    if 11 <= code <= 19:
        return f"{1 if code == 19 else code - 10 + 1}m"
    if 21 <= code <= 29:
        return f"{1 if code == 29 else code - 20 + 1}p"
    if 31 <= code <= 39:
        return f"{1 if code == 39 else code - 30 + 1}s"
    if 41 <= code <= 44:
        return WINDS[(code - 41 + 1) % 4]
    dragons = {45: "發", 46: "中", 47: "白"}
    return dragons.get(code, "?")


def html_fragment_to_action_text(fragment: str) -> str:
    """Convert an HTML fragment containing <svg><use href=#pai-XX></svg> into clean text."""
    # Replace SVG tile tags with readable tile tokens
    def repl(match: re.Match[str]) -> str:
        return pai_code_to_ja(match.group(1))

    s = re.sub(
        r"<svg[^>]*>\s*<use[^>]*href=#pai-([0-9a-zA-Z]+)[^>]*></use>\s*</svg>",
        repl,
        fragment,
    )
    # Remove remaining HTML tags
    s = re.sub(r"<[^>]+>", "", s)
    s = html.unescape(s)
    # Normalize whitespace
    s = re.sub(r"\s+", " ", s).strip()
    return s


@dataclass
class CandidateAction:
    action: str
    ev: float | None = None
    prob: float | None = None
    deal_in_pct: float | None = None
    extra: dict[str, str] = field(default_factory=dict)


@dataclass
class MistakeEntry:
    entry_index: int  # 0-based global index among all mistake entries in the game
    kyoku_id: str  # e.g. "kyoku-0-0"
    kyoku_label: str  # e.g. "東1局"
    end_status: str  # e.g. "対面 ロン 4900"
    turn_label: str  # e.g. "4巡目 (残り54)"
    turn_num: int
    remaining_tiles: int
    player_seat: int
    player_wind: str
    is_dealer: bool
    scores: list[int]
    player_rank: int  # 1..4
    score_diff_top: int
    score_diff_last: int
    dora_indicators: list[str]
    dora_tiles: list[str]
    riichi_players: list[str]  # e.g. ["対面(6巡目)"]
    hand: list[str]
    melds: list[list[str]]
    trigger_label: str  # e.g. "自摸 1m" or "上家打 1p"
    player_action: str
    ai_action: str
    ai_name: str
    ev_label: str  # "pt EV" or "Q"
    player_ev: float | None
    ai_ev: float | None
    ev_loss: float  # ai_ev - player_ev (higher = bigger mistake)
    candidates: list[CandidateAction]
    # Byte/char span of the <details ...> block in original HTML for in-place injection
    html_start: int = 0
    html_end: int = 0
    # Raw Tenhou/6 kyoku log embedded in the HTML (for exact board snapshot reconstruction)
    kyoku_log: list | None = None


@dataclass
class GameReview:
    html_path: Path
    ai_name: str
    game_length: str
    player_id: int
    player_name: str
    rating: str
    rule: str
    players: list[str]
    total_entries: int
    mistakes: list[MistakeEntry]


def _parse_float(text: str) -> float | None:
    cleaned = re.sub(r"[^\d.\-+eE]", "", text)
    if not cleaned:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _parse_candidates_table(table_html: str) -> tuple[str, list[CandidateAction]]:
    head_part = table_html.split("<tbody>", 1)[0]
    headers = [
        html.unescape(re.sub(r"<[^>]+>", "", h)).strip()
        for h in re.split(r"<th(?:\s[^>]*)?>", head_part)[1:]
    ]
    ev_col: int | None = None
    prob_col: int | None = None
    dealin_col: int | None = None
    ev_label = "pt EV"

    for idx, h in enumerate(headers):
        hl = h.lower().strip()
        if ev_col is None and (hl == "pt ev" or hl == "ev"):
            ev_col = idx
            ev_label = "pt EV"
        elif ev_col is None and ("q(" in hl or "q^" in hl or "hat q" in hl or hl.startswith("q")):
            ev_col = idx
            ev_label = "Q"
        elif prob_col is None and (
            r"\pi" in hl or hl.startswith("p(") or hl == "p" or "prob" in hl
        ):
            prob_col = idx
        elif dealin_col is None and hl.startswith("deal-in"):
            dealin_col = idx

    if ev_col is None:
        ev_col = 1

    body = table_html.split("<tbody>", 1)[1] if "<tbody>" in table_html else table_html
    rows = re.split(r"<tr(?:\s[^>]*)?>", body)[1:]
    candidates: list[CandidateAction] = []
    for row in rows:
        cells = re.split(r"<td(?:\s[^>]*)?>", row)[1:]
        if not cells:
            continue
        action = html_fragment_to_action_text(cells[0])
        ev = _parse_float(html_fragment_to_action_text(cells[ev_col])) if len(cells) > ev_col else None
        prob = (
            _parse_float(html_fragment_to_action_text(cells[prob_col]))
            if prob_col is not None and len(cells) > prob_col
            else None
        )
        deal_in = (
            _parse_float(html_fragment_to_action_text(cells[dealin_col]))
            if dealin_col is not None and len(cells) > dealin_col
            else None
        )
        candidates.append(
            CandidateAction(action=action, ev=ev, prob=prob, deal_in_pct=deal_in)
        )
    return ev_label, candidates


def _extract_riichi_info(kyoku_log: list, player_seat: int) -> list[str]:
    """Detect riichi declarations in the kyoku Tenhou/6 log and return relative seat + turn."""
    # Tenhou/6 log structure:
    # [0]=round/honba/kyotaku, [1]=scores, [2]=dora_ind, [3]=ura_ind,
    # For seat i in 0..3: haipai=[4+3*i], tsumos=[5+3*i], discards=[6+3*i]
    rel_names = {0: "自分", 1: "下家", 2: "対面", 3: "上家"}
    riichis: list[str] = []
    for seat in range(4):
        disc_idx = 6 + 3 * seat
        if disc_idx >= len(kyoku_log):
            continue
        discards = kyoku_log[disc_idx]
        if not isinstance(discards, list):
            continue
        for turn_idx, d in enumerate(discards, start=1):
            if isinstance(d, str) and d.startswith("r"):
                rel = (seat - player_seat) % 4
                riichis.append(f"{rel_names[rel]}({turn_idx}巡目)")
                break
    return riichis


def _compute_rank_and_diffs(scores: list[int], seat: int) -> tuple[int, int, int]:
    my_score = scores[seat]
    # Standard Mahjong tie-breaking: earlier seat index wins ties
    ordered = sorted(range(4), key=lambda i: (-scores[i], i))
    rank = ordered.index(seat) + 1
    top_score = scores[ordered[0]]
    last_score = scores[ordered[3]]
    return rank, my_score - top_score, my_score - last_score


def _extract_balanced_ul(html_text: str, start_pattern: str) -> str | None:
    """Extract the inner HTML of a <ul> element even when it contains nested <ul>s."""
    m = re.search(start_pattern, html_text, re.S)
    if not m:
        return None
    inner_start = m.end()
    depth = 1
    for tag in re.finditer(r"<(/?)ul\b[^>]*>", html_text[inner_start:], re.I):
        if tag.group(1) == "/":
            depth -= 1
            if depth == 0:
                return html_text[inner_start : inner_start + tag.start()]
        else:
            depth += 1
    return None


def _parse_tehai_state(body_html: str) -> tuple[list[str], list[list[str]], str]:
    """Parse <ul class=tehai-state> into (concealed_hand, melds, trigger_label)."""
    hand: list[str] = []
    melds: list[list[str]] = []
    trigger_label = ""

    inner = _extract_balanced_ul(body_html, r"<ul\s+class=[\"']?tehai-state[\"']?[^>]*>")
    if inner is None:
        return hand, melds, trigger_label

    # 1. Extract nested fuuro melds: <li class=fuuro><ul class=consumed>...</ul>
    fuuro_pat = re.compile(
        r"<li\b[^>]*\bclass=[\"']?fuuro\b[^>]*>(.*?)</ul>",
        re.S | re.I,
    )
    for fm in fuuro_pat.finditer(inner):
        tiles = [
            pai_code_to_ja(t)
            for t in re.findall(r"href=#pai-([0-9a-zA-Z]+)", fm.group(1))
            if t.lower() != "back"
        ]
        if tiles:
            melds.append(tiles)

    # 2. Remove fuuro blocks and parse remaining concealed hand + tsumo/call trigger
    remaining = fuuro_pat.sub("", inner)
    li_parts = re.split(r"<li\b", remaining)[1:]
    for li in li_parts:
        tag_end = li.find(">")
        if tag_end < 0:
            continue
        li_attrs = li[:tag_end]
        li_content = li[tag_end + 1 :]
        tiles = [
            pai_code_to_ja(t)
            for t in re.findall(r"href=#pai-([0-9a-zA-Z]+)", li_content)
            if t.lower() != "back"
        ]
        if "class=tsumo" in li_attrs or 'class="tsumo"' in li_attrs:
            bm = re.search(r'before="([^"]*)"', li_attrs)
            prefix = bm.group(1).strip() if bm else "ツモ"
            trigger_label = f"{prefix} {' '.join(tiles)}".strip()
        elif "class=fuuro" in li_attrs or 'class="fuuro"' in li_attrs:
            if tiles:
                melds.append(tiles)
        else:
            hand.extend(tiles)

    return hand, melds, trigger_label


def _strip_coach_markers(text: str) -> str:
    for tag in ("STYLE", "SUMMARY", "ENTRY"):
        text = re.sub(
            rf"<!-- GEMINI_COACH_{tag}_START -->.*?<!-- GEMINI_COACH_{tag}_END -->",
            "",
            text,
            flags=re.S,
        )
    return text


def parse_mjai_html(html_path: str | Path) -> GameReview:
    """Parse a mjai-reviewer HTML file into structured GameReview with ranked mistakes."""
    path = Path(html_path)
    text = _strip_coach_markers(path.read_text(encoding="utf-8"))

    # 1. Metadata
    meta_map: dict[str, str] = {}
    meta_match = re.search(r"<summary>メタデータ</summary>\s*<dl>(.*?)</dl>", text, re.S)
    if meta_match:
        for k, v in re.findall(r"<dt>(.*?)<dd>(.*?)(?=<dt>|$)", meta_match.group(1), re.S):
            meta_map[html.unescape(k).strip()] = html.unescape(re.sub(r"<[^>]+>", "", v)).strip()

    ai_name = meta_map.get("AI", "AI")
    game_length = meta_map.get("対局の長さ", "東風")
    player_id = int(meta_map.get("プレイヤーID", "0"))
    rating = meta_map.get("rating", "N/A")

    players: list[str] = []
    rule = ""
    total_entries = 0
    mistakes: list[MistakeEntry] = []

    # 2. Iterate each kyoku <section ...>...</section>
    for sec_match in re.finditer(r"<section[^>]*>(.*?)</section>", text, re.S):
        sec_start = sec_match.start()
        sec_html = sec_match.group(0)

        kh = re.search(
            r'<h1 class=kyoku-heading id=([^>\s]+)>.*?<a[^>]*>(.*?)</a>.*?<span class=end-status>(.*?)</span>',
            sec_html,
            re.S,
        )
        if not kh:
            continue
        kyoku_id = kh.group(1)
        kyoku_label = html.unescape(kh.group(2)).strip()
        end_status = html.unescape(kh.group(3)).strip().replace("\xa0", " ")

        # Extract embedded Tenhou/6 JSON for this kyoku
        scores = [25000, 25000, 25000, 25000]
        dora_ind_codes: list[int] = []
        kyoku_idx = 0
        riichi_players: list[str] = []
        kyoku_log: list | None = None

        iframe_match = re.search(r"#json=(\{.*?\})'", sec_html)
        if iframe_match:
            try:
                tjson = json.loads(html.unescape(iframe_match.group(1)))
                if not players and "name" in tjson:
                    players = list(tjson["name"])
                if not rule and isinstance(tjson.get("rule"), dict):
                    rule = str(tjson["rule"].get("disp", ""))
                if tjson.get("log"):
                    klog = tjson["log"][0]
                    kyoku_log = klog
                    kyoku_idx = int(klog[0][0])
                    scores = [int(x) for x in klog[1]]
                    dora_ind_codes = [int(x) for x in klog[2]]
                    riichi_players = _extract_riichi_info(klog, player_id)
            except Exception:
                pass

        dealer_seat = kyoku_idx % 4
        player_wind = WINDS[(player_id - dealer_seat) % 4]
        is_dealer = player_id == dealer_seat
        player_rank, diff_top, diff_last = _compute_rank_and_diffs(scores, player_id)
        dora_indicators = [tenhou_code_to_ja(c) for c in dora_ind_codes]
        dora_tiles = [dora_from_indicator(c) for c in dora_ind_codes]

        # 3. Find all decision entries in this section
        entry_pattern = re.compile(
            r'<details class="collapse entry"([^>]*)><summary>(.*?)</summary>(.*?)</details>\s*</details>',
            re.S,
        )
        for em in entry_pattern.finditer(sec_html):
            total_entries += 1
            attrs = em.group(1)
            summary_plain = html.unescape(re.sub(r"<[^>]+>", " ", em.group(2))).replace("\xa0", " ")
            summary_plain = re.sub(r"\s+", " ", summary_plain).strip()
            body_html = em.group(3)

            is_mistake = ("data-mark-red" in attrs) or ("❌" in summary_plain)
            if not is_mistake:
                continue

            turn_m = re.search(r"(\d+)巡目", summary_plain)
            rem_m = re.search(r"残り(\d+)", summary_plain)
            turn_num = int(turn_m.group(1)) if turn_m else 0
            remaining_tiles = int(rem_m.group(1)) if rem_m else 0
            turn_label = (
                f"{turn_num}巡目 (残り{remaining_tiles})"
                if turn_m and rem_m
                else summary_plain.replace("❌", "").strip()
            )

            # Parse tehai-state (handles nested <li class=fuuro><ul class=consumed>...</ul>)
            hand, melds, trigger_label = _parse_tehai_state(body_html)

            # Parse player action & AI action
            pa_m = re.search(
                r"<span class=role>プレイヤー:\s*</span>(.*?)</span>", body_html, re.S
            )
            ai_m = re.search(
                r"<br>\s*<span class=role>([^:<]+):\s*</span>(.*?)<details>", body_html, re.S
            )
            player_action = html_fragment_to_action_text(pa_m.group(1)) if pa_m else ""
            entry_ai_name = ai_m.group(1).strip() if ai_m else ai_name
            ai_action = html_fragment_to_action_text(ai_m.group(2)) if ai_m else ""

            # Parse candidates table
            table_m = re.search(r"<table[^>]*class=data[^>]*>(.*?)</table>", body_html, re.S)
            if table_m:
                ev_label, candidates = _parse_candidates_table(table_m.group(1))
            else:
                ev_label, candidates = "pt EV", []

            ai_ev = candidates[0].ev if candidates else None
            player_ev = None
            for c in candidates:
                if c.action == player_action:
                    player_ev = c.ev
                    break
            ev_loss = (
                round(ai_ev - player_ev, 5)
                if (ai_ev is not None and player_ev is not None)
                else 0.0
            )

            mistakes.append(
                MistakeEntry(
                    entry_index=len(mistakes),
                    kyoku_id=kyoku_id,
                    kyoku_label=kyoku_label,
                    end_status=end_status,
                    turn_label=turn_label,
                    turn_num=turn_num,
                    remaining_tiles=remaining_tiles,
                    player_seat=player_id,
                    player_wind=player_wind,
                    is_dealer=is_dealer,
                    scores=scores,
                    player_rank=player_rank,
                    score_diff_top=diff_top,
                    score_diff_last=diff_last,
                    dora_indicators=dora_indicators,
                    dora_tiles=dora_tiles,
                    riichi_players=riichi_players,
                    hand=hand,
                    melds=melds,
                    trigger_label=trigger_label,
                    player_action=player_action,
                    ai_action=ai_action,
                    ai_name=entry_ai_name,
                    ev_label=ev_label,
                    player_ev=player_ev,
                    ai_ev=ai_ev,
                    ev_loss=ev_loss,
                    candidates=candidates,
                    html_start=sec_start + em.start(),
                    html_end=sec_start + em.end(),
                    kyoku_log=kyoku_log,
                )
            )

    player_name = players[player_id] if 0 <= player_id < len(players) else f"P{player_id}"
    return GameReview(
        html_path=path,
        ai_name=ai_name,
        game_length=game_length,
        player_id=player_id,
        player_name=player_name,
        rating=rating,
        rule=rule or f"{game_length}戦",
        players=players,
        total_entries=total_entries,
        mistakes=mistakes,
    )
