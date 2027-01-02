"""Cross-game portfolio analysis & dual-AI (Mortal x akochan) cross-check engine."""
from __future__ import annotations

import json
import re
import statistics
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from .parser import GameReview, MistakeEntry, parse_mjai_html
from .shanten import analyze_action_effect

HONORS = {"東", "南", "西", "北", "白", "發", "中"}


def classify_action_type(action: str) -> str:
    a = action.strip()
    if "スキップ" in a or "スルー" in a or a == "なし" or "Pass" in a or "パス" in a:
        return "pass"
    if "立直" in a or "リーチ" in a or "Riichi" in a:
        return "riichi"
    if any(k in a for k in ("ポン", "チー", "カン", "暗槓", "加槓", "大明槓")):
        return "call"
    if "打" in a or re.match(r"^(赤?[1-9][mps]|[東南西北白發中])$", a):
        return "discard"
    return f"other({a})"


def extract_tile(action: str) -> str | None:
    m = re.search(r"(赤?[1-9][mps]|[東南西北白發中])", action)
    return m.group(1) if m else None


def is_opp_riichi_active(m: MistakeEntry) -> bool:
    for rp in m.riichi_players:
        if not rp.startswith("自分"):
            tm = re.search(r"\((\d+)巡目\)", rp)
            if tm and int(tm.group(1)) <= m.turn_num:
                return True
    return False


def categorize_mistake(m: MistakeEntry) -> str:
    pa_t = classify_action_type(m.player_action)
    ai_t = classify_action_type(m.ai_action)
    if pa_t == "pass" and ai_t == "call":
        return "鳴きスルー(AIは鳴き)"
    if pa_t == "call" and ai_t == "pass":
        return "鳴きすぎ(AIはスルー)"
    if pa_t == "discard" and ai_t == "riichi":
        return "リーチ逃し(AIは立直)"
    if pa_t == "riichi" and ai_t == "discard":
        return "リーチしすぎ(AIはダマ等)"
    if is_opp_riichi_active(m):
        return "対リーチ押し引き/安牌選択"
    if pa_t == "discard" and ai_t == "discard":
        return "通常手組み/牌効率/打点バランス"
    return f"その他({pa_t}->{ai_t})"


def turn_bucket(turn_num: int) -> str:
    if turn_num <= 5:
        return "序盤(1-5巡)"
    if turn_num <= 11:
        return "中盤(6-11巡)"
    return "終盤(12巡~)"


def mistake_key(ref: str, m: MistakeEntry) -> tuple[str, str, int, str, str]:
    """Normalized decision key so Mortal ('4s4s ポン') and akochan ('4s4s ポン、打 6m') match."""
    return (ref, m.kyoku_id, m.turn_num, m.trigger_label, classify_action_type(m.player_action))


@dataclass
class GameRecord:
    ref: str
    rule: str
    rank: int
    final_score: int
    kyokus: int
    mortal_rating: float | None = None
    mortal_entries: int = 0
    mortal_mistakes: int = 0
    mortal_qloss_sum: float = 0.0
    ako_rating: float | None = None
    ako_entries: int = 0
    ako_mistakes: int = 0
    ako_evloss_sum: float = 0.0
    miai_decisions: int = 0
    miai_match_rate: float | None = None
    miai_total_pt_loss: float | None = None
    miai_avg_pt_loss: float | None = None
    miai_s_count: int = 0
    miai_a_count: int = 0
    miai_sa_rate: float | None = None
    miai_common_ng: int | None = None
    riichi_def_mistakes: int = 0


@dataclass
class MiaiPortfolioSummary:
    bot: str
    games_analyzed: int
    total_decisions: int
    avg_pt_loss: float
    median_pt_loss: float
    avg_total_pt_loss: float
    avg_s_per_game: float
    sa_rate_pct: float
    match_rate_pct: float
    common_ng_total: int
    common_ng_per_game: float
    riichi_def_total: int
    riichi_def_per_game: float
    worst_games_count: int
    worst_game_threshold: float = 0.080


@dataclass
class BasicStats:
    games: int = 0
    kyokus: int = 0
    ranks: dict[int, int] = field(default_factory=lambda: {1: 0, 2: 0, 3: 0, 4: 0})
    avg_rank: float = 0.0
    avg_final_score: float = 0.0
    agari: int = 0
    tsumo: int = 0
    ron: int = 0
    riichi_agari: int = 0
    furo_agari: int = 0
    dama_agari: int = 0
    avg_agari_points: float = 0.0
    houjuu: int = 0
    riichi_houjuu: int = 0
    furo_houjuu: int = 0
    avg_houjuu_points: float = 0.0
    riichi: int = 0
    furo: int = 0
    ryukyoku_count: int = 0
    ryukyoku_tenpai: int = 0


@dataclass
class CategoryStat:
    category: str
    count: int
    loss_sum: float
    loss_avg: float


@dataclass
class EngineSummary:
    engine: str
    loss_label: str
    games_analyzed: int
    total_entries: int
    total_mistakes: int
    match_rate_pct: float
    avg_rating: float | None
    total_loss: float
    categories: list[CategoryStat]
    by_turn: list[CategoryStat]
    by_rank: list[CategoryStat]
    discard_bias: dict[str, int]


@dataclass
class CrossCheckItem:
    ref: str
    kyoku_label: str
    turn_label: str
    turn_num: int
    player_rank: int
    player_wind: str
    is_dealer: bool
    scores: list[int]
    player_seat: int
    dora_tiles: list[str]
    riichi_players: list[str]
    trigger_label: str
    hand: list[str]
    melds: list[list[str]]
    end_status: str
    category: str
    player_action: str
    mortal_action: str | None
    mortal_loss: float | None
    ako_action: str | None
    ako_loss: float | None
    ako_player_dealin: float | None
    ako_ai_dealin: float | None
    player_shape: str = ""
    mortal_shape: str = ""
    miai_verdict: str = ""
    miai_action: str | None = None
    miai_pt_loss: float | None = None
    miai_actual_prob: float | None = None


@dataclass
class PortfolioAnalysis:
    generated_at: str
    player_name: str
    basic: BasicStats
    games: list[GameRecord]
    mortal: EngineSummary | None
    akochan: EngineSummary | None
    both_ng_count: int
    both_ng_exact_rec_count: int
    ako_only_ng_count: int
    mortal_only_ng_count: int
    both_ng_categories: list[CategoryStat]
    ako_only_categories: list[CategoryStat]
    mortal_only_categories: list[CategoryStat]
    top_mortal_mistakes: list[CrossCheckItem]
    mortal_overcalls: list[CrossCheckItem]
    mortal_riichi_mistakes: list[CrossCheckItem]
    top_both_ng: list[CrossCheckItem]
    trend: dict[str, dict[str, float]] = field(default_factory=dict)
    miai: MiaiPortfolioSummary | None = None
    top_miai_common_ng: list[CrossCheckItem] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


def _compute_basic_stats(
    json_paths: list[Path], player_name: str
) -> tuple[BasicStats, dict[str, GameRecord]]:
    b = BasicStats()
    records: dict[str, GameRecord] = {}
    final_scores: list[int] = []
    agari_pts: list[int] = []
    houjuu_pts: list[int] = []

    for f in json_paths:
        d = json.loads(f.read_text(encoding="utf-8"))
        names = d.get("name", [])
        if player_name not in names:
            continue
        seat = names.index(player_name)
        sc = d.get("sc", [])
        scores = [sc[i * 2] for i in range(4)]
        ordered = sorted(range(4), key=lambda i: (-scores[i], i))
        rank = ordered.index(seat) + 1

        b.games += 1
        b.ranks[rank] += 1
        final_scores.append(scores[seat])

        klogs = d.get("log", [])
        records[f.stem] = GameRecord(
            ref=f.stem,
            rule=str(d.get("rule", {}).get("disp", "")),
            rank=rank,
            final_score=scores[seat],
            kyokus=len(klogs),
        )

        for klog in klogs:
            b.kyokus += 1
            tsumos = klog[5 + 3 * seat]
            discards = klog[6 + 3 * seat]
            is_riichi = any(isinstance(x, str) and x.startswith("r") for x in discards)
            is_furo = any(
                isinstance(x, str) and any(k in x for k in ("c", "p", "m", "k"))
                for x in tsumos
            ) or any(isinstance(x, str) and ("k" in x or "a" in x) for x in discards)

            if is_riichi:
                b.riichi += 1
            if is_furo:
                b.furo += 1

            end = klog[-1]
            res_type = end[0]
            if res_type == "和了":
                idx = 1
                while idx + 1 < len(end):
                    deltas = end[idx]
                    detail = end[idx + 1]
                    winner, loser = detail[0], detail[1]
                    if winner == seat:
                        b.agari += 1
                        if winner == loser:
                            b.tsumo += 1
                        else:
                            b.ron += 1
                        agari_pts.append(deltas[seat])
                        if is_riichi:
                            b.riichi_agari += 1
                        elif is_furo:
                            b.furo_agari += 1
                        else:
                            b.dama_agari += 1
                    elif loser == seat and winner != seat:
                        b.houjuu += 1
                        houjuu_pts.append(-deltas[seat])
                        if is_riichi:
                            b.riichi_houjuu += 1
                        if is_furo:
                            b.furo_houjuu += 1
                    idx += 2
            elif "流局" in res_type or "全員" in res_type:
                b.ryukyoku_count += 1
                if len(end) > 1 and isinstance(end[1], list) and end[1][seat] > 0:
                    b.ryukyoku_tenpai += 1
                elif res_type == "全員聴牌":
                    b.ryukyoku_tenpai += 1

    if b.games:
        b.avg_rank = round(sum(r * c for r, c in b.ranks.items()) / b.games, 2)
        b.avg_final_score = round(sum(final_scores) / b.games, 0)
    if agari_pts:
        b.avg_agari_points = round(sum(agari_pts) / len(agari_pts), 0)
    if houjuu_pts:
        b.avg_houjuu_points = round(sum(houjuu_pts) / len(houjuu_pts), 0)

    return b, records


def _summarize_engine(
    engine: str,
    loss_label: str,
    reviews: list[tuple[str, GameReview]],
) -> tuple[EngineSummary | None, dict[tuple, MistakeEntry]]:
    if not reviews:
        return None, {}

    total_entries = 0
    total_mistakes = 0
    ratings: list[float] = []
    mistake_map: dict[tuple, MistakeEntry] = {}

    cat_cnt: Counter[str] = Counter()
    cat_loss: defaultdict[str, float] = defaultdict(float)
    turn_cnt: Counter[str] = Counter()
    turn_loss: defaultdict[str, float] = defaultdict(float)
    rank_cnt: Counter[str] = Counter()
    rank_loss: defaultdict[str, float] = defaultdict(float)
    bias = {
        "player_num_vs_ai_honor": 0,
        "player_honor_vs_ai_num": 0,
        "player_mid_vs_ai_terminal": 0,
        "player_terminal_vs_ai_mid": 0,
    }

    for ref, rev in reviews:
        total_entries += rev.total_entries
        total_mistakes += len(rev.mistakes)
        try:
            ratings.append(float(rev.rating))
        except ValueError:
            pass
        for m in rev.mistakes:
            mistake_map[mistake_key(ref, m)] = m
            cat = categorize_mistake(m)
            cat_cnt[cat] += 1
            cat_loss[cat] += m.ev_loss

            tb = turn_bucket(m.turn_num)
            turn_cnt[tb] += 1
            turn_loss[tb] += m.ev_loss

            rb = f"{m.player_rank}着目"
            rank_cnt[rb] += 1
            rank_loss[rb] += m.ev_loss

            if cat == "通常手組み/牌効率/打点バランス":
                pt = extract_tile(m.player_action)
                at = extract_tile(m.ai_action)
                if pt and at:
                    if pt not in HONORS and at in HONORS:
                        bias["player_num_vs_ai_honor"] += 1
                    elif pt in HONORS and at not in HONORS:
                        bias["player_honor_vs_ai_num"] += 1
                    else:
                        pm = re.search(r"([1-9])", pt)
                        am = re.search(r"([1-9])", at)
                        if pm and am:
                            p_t = int(pm.group(1)) in (1, 9)
                            a_t = int(am.group(1)) in (1, 9)
                            if not p_t and a_t:
                                bias["player_mid_vs_ai_terminal"] += 1
                            elif p_t and not a_t:
                                bias["player_terminal_vs_ai_mid"] += 1

    categories = [
        CategoryStat(c, cat_cnt[c], round(loss, 3), round(loss / cat_cnt[c], 3))
        for c, loss in sorted(cat_loss.items(), key=lambda x: -x[1])
    ]
    by_turn = [
        CategoryStat(
            tb,
            turn_cnt[tb],
            round(turn_loss[tb], 3),
            round(turn_loss[tb] / turn_cnt[tb], 3) if turn_cnt[tb] else 0.0,
        )
        for tb in ("序盤(1-5巡)", "中盤(6-11巡)", "終盤(12巡~)")
    ]
    by_rank = [
        CategoryStat(
            rb,
            rank_cnt[rb],
            round(rank_loss[rb], 3),
            round(rank_loss[rb] / rank_cnt[rb], 3) if rank_cnt[rb] else 0.0,
        )
        for rb in ("1着目", "2着目", "3着目", "4着目")
    ]
    match_rate = round((1 - total_mistakes / total_entries) * 100, 1) if total_entries else 0.0
    summary = EngineSummary(
        engine=engine,
        loss_label=loss_label,
        games_analyzed=len(reviews),
        total_entries=total_entries,
        total_mistakes=total_mistakes,
        match_rate_pct=match_rate,
        avg_rating=round(sum(ratings) / len(ratings), 2) if ratings else None,
        total_loss=round(sum(cat_loss.values()), 3),
        categories=categories,
        by_turn=by_turn,
        by_rank=by_rank,
        discard_bias=bias,
    )
    return summary, mistake_map


def _build_category_stats(keys: set[tuple], source: dict[tuple, MistakeEntry]) -> list[CategoryStat]:
    cnt: Counter[str] = Counter()
    loss: defaultdict[str, float] = defaultdict(float)
    for k in keys:
        m = source[k]
        c = categorize_mistake(m)
        cnt[c] += 1
        loss[c] += m.ev_loss
    return [
        CategoryStat(c, cnt[c], round(l, 3), round(l / cnt[c], 3))
        for c, l in sorted(loss.items(), key=lambda x: -x[1])
    ]


def _make_item(
    ref: str,
    mm: MistakeEntry | None,
    am: MistakeEntry | None,
) -> CrossCheckItem:
    base = mm or am
    assert base is not None
    p_di = None
    a_di = None
    if am is not None:
        a_di = am.candidates[0].deal_in_pct if am.candidates else None
        for c in am.candidates:
            if c.action == am.player_action:
                p_di = c.deal_in_pct
                break

    p_shape = analyze_action_effect(base.hand, len(base.melds), base.trigger_label, base.player_action) or ""
    m_shape = (
        analyze_action_effect(mm.hand, len(mm.melds), mm.trigger_label, mm.ai_action) or ""
        if mm is not None
        else ""
    )
    return CrossCheckItem(
        ref=ref,
        kyoku_label=base.kyoku_label,
        turn_label=base.turn_label,
        turn_num=base.turn_num,
        player_rank=base.player_rank,
        player_wind=base.player_wind,
        is_dealer=base.is_dealer,
        scores=base.scores,
        player_seat=base.player_seat,
        dora_tiles=base.dora_tiles,
        riichi_players=base.riichi_players,
        trigger_label=base.trigger_label,
        hand=base.hand,
        melds=base.melds,
        end_status=base.end_status,
        category=categorize_mistake(base),
        player_action=base.player_action,
        mortal_action=mm.ai_action if mm else None,
        mortal_loss=round(mm.ev_loss, 3) if mm else None,
        ako_action=am.ai_action if am else None,
        ako_loss=round(am.ev_loss, 3) if am else None,
        ako_player_dealin=round(p_di, 2) if p_di is not None else None,
        ako_ai_dealin=round(a_di, 2) if a_di is not None else None,
        player_shape=p_shape,
        mortal_shape=m_shape,
    )


def _load_miai_summary_map(reports_dir: Path, bot: str = "C") -> dict[str, dict]:
    path = reports_dir / "miai_summary.jsonl"
    result: dict[str, dict] = {}
    if not path.is_file():
        return result
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            if rec.get("bot", bot) != bot:
                continue
            ref = str(rec.get("ref") or "")
            if ref:
                result[ref] = rec
    except OSError:
        return result
    return result


def _load_mikiri_cache_for_ref(reports_dir: Path, ref: str, bot: str = "C") -> dict | None:
    cache_dir = reports_dir / "mikiri_cache"
    if not cache_dir.is_dir():
        return None
    for suffix in (f"_{bot}_east_outcome.json", f"_{bot}_east.json"):
        p = cache_dir / f"{ref}{suffix}"
        if p.is_file():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                return None
    return None


def _attach_miai_to_item(
    it: CrossCheckItem,
    mm: MistakeEntry | None,
    mikiri_cache: dict[str, dict | None],
) -> CrossCheckItem:
    if mm is None:
        return it
    mk = mikiri_cache.get(it.ref)
    if not mk:
        return it
    from .crosscheck import _match_mikiri_decision, classify_agreement

    dec = _match_mikiri_decision(mm, mk.get("decisions") or [])
    if not dec:
        return it
    verdict = classify_agreement(mm, dec)
    it.miai_verdict = verdict
    it.miai_action = dec.get("top_action")
    pt_loss = dec.get("pt_loss")
    it.miai_pt_loss = round(float(pt_loss), 4) if pt_loss is not None else None
    ap = dec.get("actual_prob")
    it.miai_actual_prob = round(float(ap), 4) if ap is not None else None
    return it


def analyze_portfolio(
    inbox_dir: Path,
    reports_dir: Path,
    player_name: str = "",
    last_n: int | None = None,
    top_n: int = 10,
    miai_bot: str = "C",
    mortal_min_loss: float = 1.5,
) -> PortfolioAnalysis:
    json_paths = sorted(inbox_dir.glob("*.json"))
    if last_n is not None and last_n > 0:
        json_paths = json_paths[-last_n:]

    basic, records = _compute_basic_stats(json_paths, player_name)
    miai_summary_map = _load_miai_summary_map(reports_dir, bot=miai_bot)
    mikiri_cache_by_ref: dict[str, dict | None] = {}

    mortal_reviews: list[tuple[str, GameReview]] = []
    ako_reviews: list[tuple[str, GameReview]] = []

    for f in json_paths:
        ref = f.stem
        if ref not in records:
            continue
        rec = records[ref]
        mp = reports_dir / f"{ref}_mortal.html"
        ap = reports_dir / f"{ref}.html"
        mr: GameReview | None = None
        if mp.is_file():
            mr = parse_mjai_html(mp)
            mortal_reviews.append((ref, mr))
            try:
                rec.mortal_rating = float(mr.rating)
            except ValueError:
                pass
            rec.mortal_entries = mr.total_entries
            rec.mortal_mistakes = len(mr.mistakes)
            rec.mortal_qloss_sum = round(sum(m.ev_loss for m in mr.mistakes), 3)
            rec.riichi_def_mistakes = sum(
                1
                for m in mr.mistakes
                if m.ev_loss >= mortal_min_loss
                and categorize_mistake(m) == "対リーチ押し引き/安牌選択"
            )
        if ap.is_file():
            ar = parse_mjai_html(ap)
            ako_reviews.append((ref, ar))
            try:
                rec.ako_rating = float(ar.rating)
            except ValueError:
                pass
            rec.ako_entries = ar.total_entries
            rec.ako_mistakes = len(ar.mistakes)
            rec.ako_evloss_sum = round(sum(m.ev_loss for m in ar.mistakes), 3)

        mk = _load_mikiri_cache_for_ref(reports_dir, ref, bot=miai_bot)
        mikiri_cache_by_ref[ref] = mk
        ms = miai_summary_map.get(ref)
        if ms:
            dec_n = int(ms.get("total_decisions") or 0)
            s_cnt = int(ms.get("s_count") or 0)
            a_cnt = int(ms.get("a_count") or 0)
            rec.miai_decisions = dec_n
            rec.miai_match_rate = float(ms["match_rate"]) if ms.get("match_rate") is not None else None
            rec.miai_total_pt_loss = float(ms["total_pt_loss"]) if ms.get("total_pt_loss") is not None else None
            if ms.get("avg_pt_loss") is not None:
                rec.miai_avg_pt_loss = float(ms["avg_pt_loss"])
            elif rec.miai_total_pt_loss is not None and dec_n > 0:
                rec.miai_avg_pt_loss = round(rec.miai_total_pt_loss / dec_n, 4)
            rec.miai_s_count = s_cnt
            rec.miai_a_count = a_cnt
            if ms.get("sa_rate") is not None:
                rec.miai_sa_rate = float(ms["sa_rate"])
            elif dec_n > 0:
                rec.miai_sa_rate = round((s_cnt + a_cnt) / dec_n * 100.0, 2)
            if ms.get("common_ng_count") is not None:
                rec.miai_common_ng = int(ms["common_ng_count"])
        elif mk:
            decs = mk.get("decisions") or []
            dec_n = len(decs)
            tot_pt = float(mk.get("total_pt_loss") or 0.0)
            s_cnt = sum(1 for d in decs if not d.get("match") and float(d.get("pt_loss") or 0.0) >= 0.40)
            a_cnt = sum(
                1 for d in decs if not d.get("match") and 0.15 <= float(d.get("pt_loss") or 0.0) < 0.40
            )
            rec.miai_decisions = dec_n
            rec.miai_match_rate = float(mk["match_rate"]) if mk.get("match_rate") is not None else None
            rec.miai_total_pt_loss = round(tot_pt, 4)
            rec.miai_avg_pt_loss = round(tot_pt / dec_n, 4) if dec_n > 0 else 0.0
            rec.miai_s_count = s_cnt
            rec.miai_a_count = a_cnt
            rec.miai_sa_rate = round((s_cnt + a_cnt) / dec_n * 100.0, 2) if dec_n > 0 else 0.0

        # Compute Miai x Mortal common NG from cache if not present in summary JSONL
        if rec.miai_common_ng is None and mk and mr is not None:
            from .crosscheck import _match_mikiri_decision, classify_agreement

            mk_decs = mk.get("decisions") or []
            cng = 0
            for m_err in mr.mistakes:
                if m_err.ev_loss < mortal_min_loss:
                    continue
                md = _match_mikiri_decision(m_err, mk_decs)
                if md and classify_agreement(m_err, md) == "both_agree_same":
                    cng += 1
            rec.miai_common_ng = cng

    mortal_sum, mortal_map = _summarize_engine("Mortal (東風特化)", "Q", mortal_reviews)
    ako_sum, ako_map = _summarize_engine("akochan", "pt EV", ako_reviews)

    m_keys = set(mortal_map.keys())
    a_keys = set(ako_map.keys())
    both_keys = m_keys & a_keys
    ako_only_keys = a_keys - m_keys
    mortal_only_keys = m_keys - a_keys

    exact_rec = sum(1 for k in both_keys if mortal_map[k].ai_action == ako_map[k].ai_action)

    top_mortal_mistakes = [
        _attach_miai_to_item(_make_item(k[0], mortal_map[k], ako_map.get(k)), mortal_map[k], mikiri_cache_by_ref)
        for k in sorted(m_keys, key=lambda k: -mortal_map[k].ev_loss)[:top_n]
    ]
    mortal_overcalls = [
        _attach_miai_to_item(_make_item(k[0], mortal_map[k], ako_map.get(k)), mortal_map[k], mikiri_cache_by_ref)
        for k in sorted(
            (k for k in m_keys if categorize_mistake(mortal_map[k]) == "鳴きすぎ(AIはスルー)"),
            key=lambda k: -mortal_map[k].ev_loss,
        )
    ]
    mortal_riichi_mistakes = [
        _attach_miai_to_item(_make_item(k[0], mortal_map[k], ako_map.get(k)), mortal_map[k], mikiri_cache_by_ref)
        for k in sorted(
            (
                k
                for k in m_keys
                if categorize_mistake(mortal_map[k]) in ("リーチしすぎ(AIはダマ等)", "リーチ逃し(AIは立直)")
            ),
            key=lambda k: -mortal_map[k].ev_loss,
        )
    ]
    top_both = [
        _attach_miai_to_item(_make_item(k[0], mortal_map[k], ako_map[k]), mortal_map[k], mikiri_cache_by_ref)
        for k in sorted(both_keys, key=lambda k: -mortal_map[k].ev_loss)[:top_n]
    ]

    # Top Miai x Mortal common NG items sorted by Miai pt_loss descending
    from .crosscheck import _match_mikiri_decision, classify_agreement

    miai_common_items: list[CrossCheckItem] = []
    for k in m_keys:
        mm = mortal_map[k]
        if mm.ev_loss < mortal_min_loss:
            continue
        mk = mikiri_cache_by_ref.get(k[0])
        if not mk:
            continue
        md = _match_mikiri_decision(mm, mk.get("decisions") or [])
        if md and classify_agreement(mm, md) == "both_agree_same":
            it = _attach_miai_to_item(_make_item(k[0], mm, ako_map.get(k)), mm, mikiri_cache_by_ref)
            miai_common_items.append(it)
    miai_common_items.sort(
        key=lambda x: (x.miai_pt_loss if x.miai_pt_loss is not None else -1.0, x.mortal_loss or 0.0),
        reverse=True,
    )
    top_miai_common_ng = miai_common_items[:top_n]

    ordered_games = [records[f.stem] for f in json_paths if f.stem in records]

    # Aggregate Miai portfolio summary
    miai_games = [g for g in ordered_games if g.miai_avg_pt_loss is not None]
    miai_summary: MiaiPortfolioSummary | None = None
    if miai_games:
        n_m = len(miai_games)
        avg_pts = [g.miai_avg_pt_loss for g in miai_games if g.miai_avg_pt_loss is not None]
        tot_pts = [g.miai_total_pt_loss for g in miai_games if g.miai_total_pt_loss is not None]
        match_rs = [g.miai_match_rate for g in miai_games if g.miai_match_rate is not None]
        sa_rs = [g.miai_sa_rate for g in miai_games if g.miai_sa_rate is not None]
        cng_vals = [g.miai_common_ng for g in miai_games if g.miai_common_ng is not None]
        rd_total = sum(g.riichi_def_mistakes for g in ordered_games)
        n_mortal_g = max(1, sum(1 for g in ordered_games if g.mortal_entries > 0))
        miai_summary = MiaiPortfolioSummary(
            bot=miai_bot,
            games_analyzed=n_m,
            total_decisions=sum(g.miai_decisions for g in miai_games),
            avg_pt_loss=round(sum(avg_pts) / len(avg_pts), 4),
            median_pt_loss=round(statistics.median(avg_pts), 4),
            avg_total_pt_loss=round(sum(tot_pts) / len(tot_pts), 2) if tot_pts else 0.0,
            avg_s_per_game=round(sum(g.miai_s_count for g in miai_games) / n_m, 2),
            sa_rate_pct=round(sum(sa_rs) / len(sa_rs), 2) if sa_rs else 0.0,
            match_rate_pct=round(sum(match_rs) / len(match_rs), 2) if match_rs else 0.0,
            common_ng_total=sum(cng_vals),
            common_ng_per_game=round(sum(cng_vals) / len(cng_vals), 2) if cng_vals else 0.0,
            riichi_def_total=rd_total,
            riichi_def_per_game=round(rd_total / n_mortal_g, 2),
            worst_games_count=sum(1 for x in avg_pts if x >= 0.080),
        )

    # Simple first-half vs second-half trend when >= 6 games have results
    trend: dict[str, dict[str, float]] = {}
    trend_games = [g for g in ordered_games if g.miai_avg_pt_loss is not None or g.mortal_entries > 0]
    if len(trend_games) >= 6:
        mid = len(trend_games) // 2
        for label, grp in (("前半", trend_games[:mid]), ("後半", trend_games[mid:])):
            tot_e = sum(g.mortal_entries for g in grp)
            tot_m = sum(g.mortal_mistakes for g in grp)
            rats = [g.mortal_rating for g in grp if g.mortal_rating is not None]
            m_pts = [g.miai_avg_pt_loss for g in grp if g.miai_avg_pt_loss is not None]
            m_sas = [g.miai_sa_rate for g in grp if g.miai_sa_rate is not None]
            m_s = [g.miai_s_count for g in grp if g.miai_avg_pt_loss is not None]
            m_cng = [g.miai_common_ng for g in grp if g.miai_common_ng is not None]
            entry: dict[str, float] = {
                "games": float(len(grp)),
                "avg_rank": round(sum(g.rank for g in grp) / len(grp), 2),
                "mortal_match_rate": round((1 - tot_m / tot_e) * 100, 1) if tot_e else 0.0,
                "mortal_avg_rating": round(sum(rats) / len(rats), 2) if rats else 0.0,
                "riichi_def_per_game": round(sum(g.riichi_def_mistakes for g in grp) / len(grp), 2),
            }
            if m_pts:
                entry["miai_avg_pt_loss"] = round(sum(m_pts) / len(m_pts), 4)
                entry["miai_s_per_game"] = round(sum(m_s) / len(m_s), 2)
            if m_sas:
                entry["miai_sa_rate"] = round(sum(m_sas) / len(m_sas), 2)
            if m_cng:
                entry["common_ng_per_game"] = round(sum(m_cng) / len(m_cng), 2)
            trend[label] = entry

    return PortfolioAnalysis(
        generated_at=datetime.now().strftime("%Y-%m-%d %H:%M"),
        player_name=player_name,
        basic=basic,
        games=ordered_games,
        mortal=mortal_sum,
        akochan=ako_sum,
        both_ng_count=len(both_keys),
        both_ng_exact_rec_count=exact_rec,
        ako_only_ng_count=len(ako_only_keys),
        mortal_only_ng_count=len(mortal_only_keys),
        both_ng_categories=_build_category_stats(both_keys, mortal_map),
        ako_only_categories=_build_category_stats(ako_only_keys, ako_map),
        mortal_only_categories=_build_category_stats(mortal_only_keys, mortal_map),
        top_mortal_mistakes=top_mortal_mistakes,
        mortal_overcalls=mortal_overcalls,
        mortal_riichi_mistakes=mortal_riichi_mistakes,
        top_both_ng=top_both,
        trend=trend,
        miai=miai_summary,
        top_miai_common_ng=top_miai_common_ng,
    )


def render_portfolio_markdown(pa: PortfolioAnalysis, llm_commentary: str | None = None) -> str:
    b = pa.basic
    k = b.kyokus or 1
    lines: list[str] = [
        f"# 🀄 複数対局 横断分析レポート（Mortal主軸）({pa.player_name})",
        "",
        f"- 生成日時: {pa.generated_at}",
        f"- 対象対局数: **{b.games}試合（計{b.kyokus}局）**",
    ]
    if pa.mortal:
        ref_ako = f"（参考: akochan {pa.akochan.games_analyzed}試合）" if pa.akochan else ""
        lines.append(f"- 主評価エンジン: **Mortal（東風特化）** {pa.mortal.games_analyzed}試合 {ref_ako}")
    lines.append("")

    if llm_commentary:
        lines.extend([
            "## 🤖 AIコーチ 複数試合総合診断（Mortal主軸）",
            "",
            llm_commentary.strip(),
            "",
            "---",
            "",
        ])

    lines.extend([
        "## 1. 基本対局スタッツ",
        "",
        "| 指標 | 数値 | 内訳・補足 |",
        "| :--- | :--- | :--- |",
        f"| 着順分布 / 平均着順 | `{b.ranks[1]}-{b.ranks[2]}-{b.ranks[3]}-{b.ranks[4]}` / **{b.avg_rank:.2f}** | 平均最終点棒: {b.avg_final_score:,.0f}点 |",
        f"| 和了率 / 平均打点 | **{b.agari/k*100:.1f}%** ({b.agari}/{b.kyokus}) / **{b.avg_agari_points:,.0f}点** | 立直{b.riichi_agari}・副露{b.furo_agari}・ダマ{b.dama_agari}（ツモ{b.tsumo}/ロン{b.ron}） |",
        f"| 放銃率 / 平均打点 | **{b.houjuu/k*100:.1f}%** ({b.houjuu}/{b.kyokus}) / **{b.avg_houjuu_points:,.0f}点** | 立直時{b.riichi_houjuu}・副露時{b.furo_houjuu} |",
        f"| 立直率 / 副露率 | **{b.riichi/k*100:.1f}%** / **{b.furo/k*100:.1f}%** | 流局時聴牌: {b.ryukyoku_tenpai}/{b.ryukyoku_count} |",
        "",
    ])

    if pa.mortal:
        rat = f"{pa.mortal.avg_rating:.2f}" if pa.mortal.avg_rating is not None else "N/A"
        lines.extend([
            "## 2. Mortal（東風特化）評価サマリ・弱点分布",
            "",
            f"- **一致率**: **{pa.mortal.match_rate_pct:.1f}%**（悪手 {pa.mortal.total_mistakes} / 総判断 {pa.mortal.total_entries}） / **平均Rating**: **{rat}** / **総Qロス**: {pa.mortal.total_loss:.2f}",
            "",
            "### カテゴリ別悪手（Qロス順）",
            "",
            "| カテゴリ | 件数 | Qロス計 | 1回あたり平均 |",
            "| :--- | :---: | :---: | :---: |",
        ])
        for c in pa.mortal.categories:
            lines.append(f"| {c.category} | {c.count} | {c.loss_sum:.2f} | {c.loss_avg:.2f} |")

        lines.extend([
            "",
            "### 巡目別・着順別の悪手分布",
            "",
            "| 巡目 | 悪手数 | Qロス計 | 平均Qロス |",
            "| :--- | :---: | :---: | :---: |",
        ])
        for c in pa.mortal.by_turn:
            lines.append(f"| {c.category} | {c.count} | {c.loss_sum:.2f} | {c.loss_avg:.2f} |")
        lines.extend([
            "",
            "| 着順 | 悪手数 | Qロス計 | 平均Qロス |",
            "| :--- | :---: | :---: | :---: |",
        ])
        for c in pa.mortal.by_rank:
            lines.append(f"| {c.category} | {c.count} | {c.loss_sum:.2f} | {c.loss_avg:.2f} |")
        lines.extend([
            "",
            "### 通常手組みの切り牌傾向（Mortal基準）",
            "",
            f"- 自分:数牌切り vs Mortal:字牌切り = **{pa.mortal.discard_bias['player_num_vs_ai_honor']}回** / 逆（自分:字牌 vs Mortal:数牌） = **{pa.mortal.discard_bias['player_honor_vs_ai_num']}回**",
            f"- 自分:中張牌切り vs Mortal:1・9牌切り = **{pa.mortal.discard_bias['player_mid_vs_ai_terminal']}回** / 逆 = **{pa.mortal.discard_bias['player_terminal_vs_ai_mid']}回**",
            "",
        ])

    if pa.trend:
        lines.extend([
            "### 時系列トレンド（前半 vs 後半）",
            "",
            "| 区分 | 試合数 | 平均着順 | Mortal一致率 | Mortal平均Rating |",
            "| :--- | :---: | :---: | :---: | :---: |",
        ])
        for label in ("前半", "後半"):
            t = pa.trend.get(label)
            if t:
                lines.append(
                    f"| {label} | {int(t['games'])} | {t['avg_rank']:.2f} | {t['mortal_match_rate']:.1f}% | {t['mortal_avg_rating']:.2f} |"
                )
        lines.append("")

    def _append_items(title: str, prefix: str, items: list[CrossCheckItem]) -> None:
        if not items:
            return
        lines.extend([f"## {title}", ""])
        for idx, it in enumerate(items, start=1):
            uid = f"{prefix}{idx}"
            dora = ", ".join(it.dora_tiles) if it.dora_tiles else "-"
            riichi = ", ".join(it.riichi_players) if it.riichi_players else "なし"
            ref_parts = []
            if it.ako_action:
                ref_str = f"akochanもNG(推奨:{it.ako_action}"
                if it.ako_player_dealin is not None and it.ako_ai_dealin is not None:
                    ref_str += f", 放銃率 自分{it.ako_player_dealin:.1f}% vs AI {it.ako_ai_dealin:.1f}%"
                ref_str += ")"
                ref_parts.append(ref_str)
            ref_note = f" / 参考: {'; '.join(ref_parts)}" if ref_parts else ""

            lines.append(
                f"### {uid} [{it.category}] `{it.ref}` {it.kyoku_label} {it.turn_label} (Mortal Qロス `{it.mortal_loss:.2f}`)"
            )
            lines.append(
                f"- 状況: {it.player_rank}着 {it.player_wind}家 ({it.scores[it.player_seat]:,}点) / ドラ: {dora} / リーチ: {riichi} / 結果: {it.end_status}"
            )
            lines.append(f"- 手牌: `{' '.join(it.hand)}` / 対象: {it.trigger_label}")
            lines.append(f"- 選択: 自分 **{it.player_action}** vs Mortal: **{it.mortal_action}**{ref_note}")
            if it.player_shape or it.mortal_shape:
                lines.append(f"- 牌姿変化: 自分({it.player_shape or '-'}) / Mortal({it.mortal_shape or '-'})")
            lines.append("")

    _append_items("3. Mortal ワースト局面 TOP（最優先の振り返り対象）", "M", pa.top_mortal_mistakes)
    _append_items("4. Mortal 指摘「鳴きすぎ」一覧", "C", pa.mortal_overcalls)
    _append_items("5. Mortal 指摘「リーチ判断ミス」一覧", "R", pa.mortal_riichi_mistakes)

    if pa.mortal and pa.akochan:
        ako_rat = f"{pa.akochan.avg_rating:.2f}" if pa.akochan.avg_rating is not None else "N/A"
        lines.extend([
            "## 6. 参考：akochan とのクロスチェック",
            "",
            f"- akochan 参考成績: 一致率 {pa.akochan.match_rate_pct:.1f}% ({pa.akochan.total_mistakes}/{pa.akochan.total_entries}) / 平均Rating {ako_rat}",
            f"- Mortal 悪手 {pa.mortal.total_mistakes}件のうち、akochan でも共通NG: **{pa.both_ng_count}件**（うち推奨手も完全一致: **{pa.both_ng_exact_rec_count}件**）",
            "",
        ])

    lines.extend([
        "## 7. 対局一覧",
        "",
        "| 試合ID | ルール | 着順 | 最終点棒 | 局数 | Mortal Rating (悪手) | 参考 ako Rating |",
        "| :--- | :--- | :---: | :---: | :---: | :---: | :---: |",
    ])
    for g in pa.games:
        mr_s = f"{g.mortal_rating:.2f} ({g.mortal_mistakes}/{g.mortal_entries})" if g.mortal_rating is not None else "-"
        ar_s = f"{g.ako_rating:.2f}" if g.ako_rating is not None else "-"
        lines.append(
            f"| `{g.ref}` | {g.rule} | {g.rank}着 | {g.final_score:,} | {g.kyokus} | {mr_s} | {ar_s} |"
        )
    lines.append("")
    return "\n".join(lines)
