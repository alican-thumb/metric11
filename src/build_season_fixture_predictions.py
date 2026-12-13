"""2026-27 Süper Lig fikstürü için gerçek maç tahminleri üretir.

`src/collect_tff_season_fixture.py` ile toplanan resmi TFF fikstürünü (34 hafta, 306 maç)
`model_league_predictions.py`'deki aynı Poisson/Elo/h2h/transfer motoruyla tahmine çevirir.
Motor, 2025-26 sezonunun tamamı + `src/advance_season_state.py`'nin biriktirdiği 2026-27'de
ŞİMDİYE KADAR OYNANMIŞ maçlardan hesaplanan "başlangıç durumu"nu kullanır — sezon ilerledikçe
bu durum otomatik ilerler, statik kalmaz. Oynanmış haftalar gerçek skorla, kalan haftalar
güncel state ile yeniden tahmin edilerek gösterilir.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from html import escape
from pathlib import Path

from src.config import PROCESSED_DIR, SEASON
from src import market_signals
from src.html_utils import nav_links_html, telegram_cta_html
from src.model_league_predictions import (
    compute_final_state,
    confidence_label,
    draw_calibrated_prediction,
    parse_tff_datetime,
    predict_match,
)
from src.normalization import normalize_matches, normalize_team_name

FIXTURE_PATH = PROCESSED_DIR / "tff_super_lig_fixtures_2026_2027.json"
HISTORY_INPUT_PATH = PROCESSED_DIR / f"tff_super_lig_enriched_{SEASON}.json"
PLAYED_2026_2027_PATH = PROCESSED_DIR / "tff_super_lig_matches_2026_2027.json"
OUTPUT_JSON = PROCESSED_DIR / "season_fixture_predictions_2026_2027.json"
OUTPUT_MD = PROCESSED_DIR / "season_fixture_predictions_2026_2027.md"
OUTPUT_HTML = PROCESSED_DIR / "season_fixture_predictions_2026_2027.html"
SNAPSHOT_PATH = PROCESSED_DIR / "prediction_snapshots_2026_2027.json"
CALIBRATION_AUDIT_PATH = PROCESSED_DIR / "prediction_calibration_audit_2026_2027.json"

DEFAULT_PUBLICATION_POLICY = {
    "high": {"status": "PUBLISH", "label": "Yüksek güvenli tahmin"},
    "medium": {"status": "NO_STRONG_PICK", "label": "Düşük güvenli tahmin"},
    "low": {"status": "NO_STRONG_PICK", "label": "Düşük güvenli tahmin"},
    "draw": {"status": "WEAK", "label": "Düşük güvenli beraberlik tahmini"},
}

# 2025-26 -> 2026-27 sponsor/isim değişiklikleri (aynı kulüp, farklı resmi ad).
NAME_ALIASES: dict[str, str] = {
    "İSTANBUL BAŞAKŞEHİR FK": "RAMS BAŞAKŞEHİR FUTBOL KULÜBÜ",
    "KONYASPOR": "TÜMOSAN KONYASPOR",
    "EYÜPSPOR": "İKAS EYÜPSPOR",
}
# 2025-26'da Süper Lig'de olmayan, 2026-27'de yeni çıkan takımlar (1. Lig'den yükseldi).
NEW_TEAMS = {"ÇORUM FK", "ERZURUMSPOR FK", "AMED SPORTİF FAALİYETLER"}

_TR_MONTHS = ["", "Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara"]


def load_publication_policy(path: Path = CALIBRATION_AUDIT_PATH) -> dict:
    """Son tamamlanmış kalibrasyon denetiminden yayın politikasını yükler."""
    if not path.exists():
        return DEFAULT_PUBLICATION_POLICY
    try:
        stored = json.loads(path.read_text(encoding="utf-8")).get("confidence_policy", {})
    except (json.JSONDecodeError, OSError):
        return DEFAULT_PUBLICATION_POLICY
    return {
        key: stored.get(key, fallback)
        for key, fallback in DEFAULT_PUBLICATION_POLICY.items()
    }


def publication_metadata(
    prediction: dict,
    predicted: str,
    *,
    is_new_team: bool,
    policy: dict,
) -> dict:
    """Ham model seçimini değiştirmeden kullanıcıya yayınlanacak kararı üretir."""
    band = confidence_label(prediction)
    policy_key = "draw" if predicted == "draw" else band.lower()
    decision = policy.get(policy_key, DEFAULT_PUBLICATION_POLICY[policy_key])
    if is_new_team:
        decision = DEFAULT_PUBLICATION_POLICY["low"]
    status = decision.get("status", "NO_STRONG_PICK")
    if is_new_team:
        reason = "Yeni yükselen takımın Süper Lig geçmişi sınırlı olduğu için tahmin güveni düşürüldü."
    elif predicted == "draw":
        reason = "Beraberlik tahminlerinin bu sezonki geçmiş isabeti sınırlı."
    elif status == "PUBLISH":
        reason = "Modelin yüksek güven eşiği karşılandı."
    elif band == "MEDIUM":
        reason = "Modelin orta güven bandındaki geçmiş isabeti henüz yeterli değil."
    else:
        reason = "Olasılık farkı yüksek güven eşiğini karşılamıyor."
    return {
        "prediction_confidence": band,
        "publication_decision": status,
        "publication_label": "Yüksek güvenli tahmin" if status == "PUBLISH" else "Düşük güvenli tahmin",
        "publication_reason": reason,
        "published_pick": predicted if status == "PUBLISH" else None,
    }


def _history_key(fixture_team_name: str) -> str:
    # Fikstür dosyası bazen ham/sponsorlu adları kullanır (ör. "AMED SPORTİF
    # FAALİYETLER"); global TEAM_ALIASES ile önce kanonik hale getirilmeli, yoksa
    # `_rekeyed_2026_27_matches()`'ın normalize_matches ile ürettiği team_history
    # anahtarıyla eşleşmez ve o takımın Elo/form'u hep varsayılana (1500) döner.
    canonical = normalize_team_name(fixture_team_name) or fixture_team_name
    return NAME_ALIASES.get(canonical, canonical)


def _rekeyed_2026_27_matches() -> list[dict]:
    """2026-27'de oynanan maçları (varsa) 2025-26 ile aynı takım-adı uzayına taşır.

    `advance_season_state.py`'nin TFF'den çektiği zengin maç kayıtları, kulüplerin
    GÜNCEL (2026-27) resmi adlarını kullanır. `compute_final_state` bir takımın
    formunu/Elo'sunu isim anahtarıyla biriktirdiği için, sponsor adı değişen
    kulüplerin (`NAME_ALIASES`) 2026-27 maçları da 2025-26 ile aynı anahtara
    (`_history_key`) taşınmadan birleştirilirse form/Elo devamlılığı bozulur.
    """
    if not PLAYED_2026_2027_PATH.exists():
        return []
    raw_matches = normalize_matches(
        json.loads(PLAYED_2026_2027_PATH.read_text(encoding="utf-8"))
    )
    rekeyed = []
    for match in raw_matches:
        match = dict(match)
        home_team = dict(match["home_team"])
        away_team = dict(match["away_team"])
        home_team["name"] = _history_key(home_team["name"])
        away_team["name"] = _history_key(away_team["name"])
        match["home_team"] = home_team
        match["away_team"] = away_team
        rekeyed.append(match)
    return rekeyed


def kickoff_utc(value: str | None) -> datetime | None:
    try:
        return parse_tff_datetime(value or "").replace(tzinfo=ZoneInfo("Europe/Istanbul")).astimezone(timezone.utc)
    except ValueError:
        return None


def valid_prematch_lock(record: dict, kickoff: datetime | None, teams: list[str]) -> bool:
    if not kickoff or record.get("kickoff_utc") != kickoff.isoformat() or record.get("teams") != teams:
        return False
    try:
        locked = datetime.fromisoformat(record["frozen_at"])
        return bool(record.get("model_version") and record.get("publication")
                    and kickoff - timedelta(days=1) <= locked < kickoff)
    except (KeyError, TypeError, ValueError):
        return False


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def draw_warning_challenger(raw_pick: str, display_pick: str) -> dict:
    return {
        "version": "draw-warning-v1",
        "pick": raw_pick,
        "draw_warning": display_pick == "draw" and raw_pick != "draw",
    }


def build_predictions() -> dict:
    markets = market_signals.read_cache()
    fixture_payload = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    history_matches = normalize_matches(
        json.loads(HISTORY_INPUT_PATH.read_text(encoding="utf-8"))
    )
    played_2026_27 = _rekeyed_2026_27_matches()
    all_matches = history_matches + played_2026_27
    all_matches.sort(key=lambda m: parse_tff_datetime(m["match_date"]))

    weeks_out = []
    new_team_matches = 0
    played_matches = 0
    # Walk-forward: her hafta YALNIZ o hafta başlamadan ÖNCE gerçekleşmiş maçlardan türetilen
    # team_history/Elo ile tahmin edilir (bkz. run_backtest'teki aynı ilke). Eskiden TEK bir
    # compute_final_state(all_matches) tüm haftalara uygulanıyordu — bu, ZATEN OYNANMIŞ bir
    # haftanın kendi sonucunun o haftanın "tahmini"ne SIZMASINA (look-ahead) yol açıyordu;
    # örn. Hafta 1 sonuçları girilince Hafta 1'in kendi görüntülenen tahmini/olasılıkları
    # değişiyordu — Haftalık Karne'yi (weekly_evaluation) geçersiz kılan bir hataydı
    # (kullanıcı 2026-08-16 gerçek sonuçlarla karşılaştırınca fark edildi).
    snapshots: dict[str, dict] = (
        json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8")) if SNAPSHOT_PATH.exists() else {}
    )
    publication_policy = load_publication_policy()

    remaining = list(all_matches)
    settled: list[dict] = []
    for week in fixture_payload["weeks"]:
        week_dts = []
        for m in week["matches"]:
            try:
                week_dts.append(parse_tff_datetime(m.get("date_time") or ""))
            except ValueError:
                pass
        week_start = min(week_dts) if week_dts else None
        while remaining and week_start is not None and parse_tff_datetime(remaining[0]["match_date"]) < week_start:
            settled.append(remaining.pop(0))

        state = compute_final_state(settled)
        team_history, elo = state["team_history"], state["elo"]

        week_matches = []
        for m in week["matches"]:
            home_name, away_name = m["home_team"], m["away_team"]
            home_key, away_key = _history_key(home_name), _history_key(away_name)
            home_hist = list(team_history.get(home_key, []))
            away_hist = list(team_history.get(away_key, []))
            is_new = home_name in NEW_TEAMS or away_name in NEW_TEAMS
            if is_new:
                new_team_matches += 1
            score_text = (m.get("score") or "").strip()
            is_played = bool(score_text) and score_text != "-"
            if is_played:
                played_matches += 1

            match_id_key = str(m["match_id"])
            frozen = snapshots.get(match_id_key)
            kickoff = kickoff_utc(m.get("date_time"))
            teams = [home_key, away_key]
            if frozen and "kickoff_utc" in frozen and not valid_prematch_lock(frozen, kickoff, teams):
                del snapshots[match_id_key]
                frozen = None
            frozen_publication = None
            warning = False
            market = None
            now = _utc_now()
            if frozen is not None:
                # Bu maç daha önce oynanmış HALDE bulunmuş ve dondurulmuş: aynı tahmini
                # tekrar kullan, YENİDEN HESAPLAMA. Aksi halde her pipeline çalışmasında
                # tüm geçmiş, o anki model kodu/eşikleriyle (ör. draw_calibrated_prediction
                # ayarları zamanla değişti, bkz. o fonksiyonun docstring'i) sessizce yeniden
                # hesaplanır ve haftalık karnenin (weekly_evaluation) isabet oranı geçmişe
                # dönük kayar — backtest'i geçersiz kılan bir temporal-leakage biçimi.
                # Detay: PROJECT_STATE.md 2026-09-25.
                prediction = frozen["prediction"]
                raw_predicted = frozen["raw_predicted"]
                predicted = frozen["predicted"]
                frozen_publication = frozen.get("publication")
                warning = frozen.get("draw_warning", False)
                market = frozen.get("market")
            else:
                try:
                    match_dt = parse_tff_datetime(m.get("date_time") or "")
                except ValueError:
                    match_dt = None
                prediction = predict_match(
                    home_name, away_name, home_hist, away_hist,
                    elo.get(home_key, 1500.0), elo.get(away_key, 1500.0),
                    ref_stats=None,
                    apply_transfer_signal=True,
                    apply_fixture_congestion=True,
                    apply_european_signal=True,
                    apply_suspension_signal=True,
                    match_date=match_dt,
                )
                probs = {
                    "home": prediction["home_win_probability"],
                    "draw": prediction["draw_probability"],
                    "away": prediction["away_win_probability"],
                }
                raw_predicted = max(probs, key=probs.__getitem__)
                predicted = draw_calibrated_prediction(
                    probs["home"], probs["draw"], probs["away"], prediction.get("strength_edge", 0.0)
                )
                if not is_played and kickoff and now < kickoff:
                    warning = predicted == "draw" and raw_predicted != "draw"
                    predicted = raw_predicted
                    market = market_signals.candidate(markets, home_name, away_name, kickoff, now, probs)
            publication = frozen_publication or publication_metadata(
                prediction, predicted, is_new_team=is_new, policy=publication_policy
            )
            in_window = not is_played and kickoff is not None and kickoff - timedelta(days=1) <= now < kickoff
            if frozen is None and (is_played or in_window):
                # Tahminle birlikte o anda geçerli yayın kararını da kilitle. Böylece
                # gelecekte politika değişse bile "güçlü seçim" karnesi geçmişe dönük
                # iyileşmiş/kötüleşmiş görünmez.
                frozen = snapshots[match_id_key] = {
                    "frozen_at": now.isoformat(),
                    **({"kickoff_utc": kickoff.isoformat(), "teams": teams, "model_version": "poisson-elo-2026-11-v1"} if in_window else {}),
                    "prediction": prediction,
                    "raw_predicted": raw_predicted,
                    "predicted": predicted,
                    "publication": publication,
                }
                if in_window:
                    frozen["model_version"] = "poisson-elo-argmax-2026-12-v2"
                    frozen["draw_warning"] = warning
                    frozen["market"] = market
                    frozen["challenger"] = draw_warning_challenger(raw_predicted, "draw" if warning else predicted)
                    frozen["challenger"]["version"] = "argmax-warning-v2"
            is_prospective = valid_prematch_lock(frozen or {}, kickoff, teams)
            week_matches.append({
                "match_id": m["match_id"],
                "date_time": m.get("date_time") or "",
                "home_team": home_name,
                "away_team": away_name,
                "is_played": is_played,
                "actual_score": score_text if is_played else None,
                "data_confidence": "PLAYED" if is_played else ("LOW_NEW_TEAM" if is_new else confidence_label(prediction)),
                "raw_predicted": raw_predicted,
                "predicted": predicted,
                "publication_is_prospective": is_prospective,
                "draw_warning": warning,
                "market": market,
                "challenger": frozen.get("challenger") if frozen and is_prospective else None,
                **publication,
                **prediction,
            })
        weeks_out.append({"week": week["week"], "matches": week_matches})

    SNAPSHOT_PATH.write_text(json.dumps(snapshots, ensure_ascii=False, indent=2), encoding="utf-8")

    return {
        "generated_at": datetime.now().isoformat(),
        "season": "2026-2027",
        "source_note": (
            "Tahminler 2025-26 sezonunun tamamı ve 2026-27'de şimdiye kadar oynanmış "
            f"({played_matches} maç) sonuçlardan türetilen güncel takım formu/Elo/transfer "
            "durumuna dayanır; sezon ilerledikçe bu sayfa her gün otomatik olarak yeniden "
            "hesaplanır, statik bir anlık görüntü değildir."
        ),
        "total_weeks": len(weeks_out),
        "total_matches": sum(len(w["matches"]) for w in weeks_out),
        "played_matches": played_matches,
        "new_team_matches": new_team_matches,
        "new_teams": sorted(NEW_TEAMS),
        "weeks": weeks_out,
    }


def build_markdown(payload: dict) -> str:
    lines = [
        "# 2026-27 Süper Lig Fikstürü ve Tahminleri",
        "",
        f"Üretim zamanı: {payload['generated_at']}",
        f"Toplam hafta: {payload['total_weeks']}, toplam maç: {payload['total_matches']}",
        f"Not: {payload['source_note']}",
        f"Yeni takımlar (sınırlı veri): {', '.join(payload['new_teams'])}",
        "",
    ]
    labels = {"home": "Ev", "draw": "X", "away": "Dep"}
    for week in payload["weeks"][:3]:
        lines.append(f"## Hafta {week['week']}")
        lines.append("")
        for m in week["matches"]:
            if m["is_played"]:
                lines.append(f"- {m['date_time']} | {m['home_team']} {m['actual_score']} {m['away_team']} | OYNANDI")
                continue
            model_text = labels[m["predicted"]]
            lines.append(
                f"- {m['date_time']} | {m['home_team']} - {m['away_team']} | "
                f"model tahmini={model_text}; güven={m.get('publication_label', 'Düşük güvenli tahmin')} "
                f"(Ev %{round(m['home_win_probability']*100)} · "
                f"X %{round(m['draw_probability']*100)} · Dep %{round(m['away_win_probability']*100)}) | "
                f"veri güveni={m['data_confidence']}"
            )
        lines.append("")
    return "\n".join(lines) + "\n"


def _fmt_date(date_str: str) -> str:
    try:
        dt = datetime.strptime(date_str.split(" ")[0], "%d.%m.%Y")
        return f"{dt.day} {_TR_MONTHS[dt.month]} {dt.year}"
    except (ValueError, IndexError):
        return date_str


_CSS = """
:root { --bg:#09111f; --panel:#0e1929; --panel2:#13223a; --ink:#e2e8f0; --muted:#64748b; --border:#1e3a5f; --lime:#cde94e; }
* { box-sizing:border-box; margin:0; padding:0; }
body { font-family:Inter,"Segoe UI",Arial,sans-serif; background:var(--bg); color:var(--ink); min-height:100vh; }
.topbar { background:#060e1d; border-bottom:2px solid #1a3023; min-height:54px; padding:0 clamp(12px,3vw,32px); display:flex; align-items:center; justify-content:space-between; gap:16px; }
.brand { display:flex; align-items:center; gap:9px; color:white; text-decoration:none; font-size:17px; font-weight:800; }
.brand b { width:26px; height:26px; border-radius:5px; display:grid; place-items:center; background:var(--lime); color:#060e1d; font-size:13px; font-weight:900; }
nav { display:flex; gap:2px; overflow-x:auto; scrollbar-width:none; }
nav a { white-space:nowrap; color:#64748b; padding:7px 10px; border-radius:6px; text-decoration:none; font-size:12px; font-weight:600; }
nav a:hover, nav a.active { background:#0f2030; color:white; }
.hero { background:linear-gradient(160deg,#0a1929 0%,#060e1d 100%); padding:28px clamp(12px,3vw,32px) 22px; border-bottom:1px solid var(--border); }
.hero h1 { font-size:clamp(20px,4vw,28px); font-weight:800; color:white; margin-bottom:6px; }
.hero p { font-size:13px; color:var(--muted); max-width:760px; line-height:1.6; }
.stat-bar { display:flex; gap:10px; padding:16px clamp(12px,3vw,32px); flex-wrap:wrap; max-width:1200px; margin:0 auto; }
.stat-chip { background:var(--panel); border:1px solid var(--border); border-radius:8px; padding:10px 16px; text-align:center; min-width:110px; }
.stat-chip .v { font-size:20px; font-weight:800; }
.stat-chip .l { font-size:10px; color:var(--muted); text-transform:uppercase; letter-spacing:.5px; margin-top:3px; }
.main { max-width:1200px; margin:0 auto; padding:10px clamp(12px,3vw,32px) 60px; }
.week-header { font-size:12px; font-weight:700; color:var(--lime); text-transform:uppercase; letter-spacing:1px; margin:24px 0 10px; display:flex; align-items:center; gap:8px; }
.week-header::after { content:''; flex:1; height:1px; background:var(--border); }
.match-grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(270px,1fr)); gap:10px; }
.match-card { background:var(--panel); border:1px solid var(--border); border-radius:10px; padding:12px 14px; display:flex; flex-direction:column; gap:7px; }
.mc-date { font-size:10px; color:var(--muted); }
.mc-teams { display:flex; justify-content:space-between; align-items:center; font-size:13px; font-weight:700; color:white; gap:6px; }
.mc-teams .vs { font-size:10px; color:var(--muted); font-weight:600; }
.mc-pick { font-size:12px; font-weight:700; padding:3px 9px; border-radius:5px; align-self:flex-start; }
.mc-pick.home { background:rgba(74,222,128,.12); color:#4ade80; }
.mc-pick.draw { background:rgba(148,163,184,.14); color:#94a3b8; }
.mc-pick.away { background:rgba(248,113,113,.1); color:#f87171; }
.mc-pick.no-pick { background:rgba(245,158,11,.12); color:#fbbf24; border:1px solid rgba(245,158,11,.25); }
.mc-tendency { font-size:10px; color:#94a3b8; }
.mc-probs { display:flex; gap:8px; font-size:11px; color:var(--muted); }
.mc-scoreline { display:flex; align-items:center; gap:8px; font-size:11px; color:#cbd5e1; }
.mc-scoreline .sl-score { font-weight:800; color:#fff; background:rgba(205,233,78,.14); border:1px solid rgba(205,233,78,.3); border-radius:5px; padding:1px 7px; font-size:12px; }
.mc-scoreline .sl-xg { color:var(--muted); }
.mc-ref { font-size:10px; color:#94a3b8; display:flex; align-items:center; gap:5px; }
.mc-ref .ref-flag { background:rgba(245,158,11,.14); color:#f59e0b; border-radius:4px; padding:0 5px; font-weight:700; }
.mc-conf { font-size:10px; color:#475569; }
.mc-signals { display:flex; flex-wrap:wrap; gap:5px; font-size:10px; }
.mc-signals span { background:#0f172a; border:1px solid var(--border); border-radius:5px; padding:2px 6px; color:#cbd5e1; }
.mc-signals .sig-hot { color:#f59e0b; border-color:rgba(245,158,11,.35); }
.mc-scorers { font-size:10px; color:#94a3b8; line-height:1.6; }
.mc-scorers b { color:#e2e8f0; }
footer { text-align:center; padding:32px 16px 24px; color:#1e3a5f; font-size:11px; border-top:1px solid var(--border); margin-top:32px; }
footer a { color:#1e3a5f; }
"""


def _detail_link(m: dict, label: str) -> str:
    # Döngüsel import: build_match_pages bu modülün OUTPUT_JSON'unu kullanıyor.
    from src.build_match_pages import match_page_path

    href = match_page_path(m["home_team"], m["away_team"])
    return f'<a class="mc-detail" href="{href}" style="font-size:11px;color:var(--lime);text-decoration:none;font-weight:700">{label} →</a>'


def _match_card(m: dict, signals: dict | None = None, scorers: dict | None = None, medium_unreliable: bool = False) -> str:
    if m.get("is_played"):
        return f"""<div class="match-card">
  <div class="mc-date">{escape(_fmt_date(m['date_time']))}</div>
  <div class="mc-teams"><span>{escape(m['home_team'])}</span><span class="vs">{escape(m['actual_score'])}</span><span>{escape(m['away_team'])}</span></div>
  <div class="mc-pick draw" style="background:rgba(148,163,184,.14);color:#94a3b8">OYNANDI</div>
  {_detail_link(m, "Tahmin ve sonuç")}
</div>"""
    labels = {"home": "Ev Sahibi", "draw": "Beraberlik", "away": "Deplasman"}
    model_pick = m["predicted"]
    strong_pick = m.get("published_pick")
    pick = model_pick
    if pick in {"home", "away"}:
        pick_text = m["home_team"] if pick == "home" else m["away_team"]
    else:
        pick_text = "Beraberlik"
    pick_class = pick
    model_pick_text = labels[model_pick]
    if model_pick == "home":
        model_pick_text = m["home_team"]
    elif model_pick == "away":
        model_pick_text = m["away_team"]
    confidence_reason = m.get("publication_reason") or "Modelin bu güven bandındaki geçmiş isabeti sınırlı."
    confidence_html = (
        '<div class="mc-tendency">Güven: Yüksek</div>'
        if strong_pick
        else f'<div class="mc-tendency">Güven: Düşük · {escape(confidence_reason)}</div>'
    )
    # Kesin skor tahmini + beklenen gol (xG) — model zaten üretiyor, kartta gösterilir.
    rec = m.get("recommended_scoreline") or {}
    score = rec.get("score")
    xhg, xag = m.get("expected_home_goals"), m.get("expected_away_goals")
    scoreline_html = ""
    if score:
        xg_part = (
            f'<span class="sl-xg">xG {xhg:.1f}–{xag:.1f}</span>'
            if isinstance(xhg, (int, float)) and isinstance(xag, (int, float)) else ""
        )
        scoreline_html = (
            f'<div class="mc-scoreline">Olası skor <span class="sl-score">{escape(str(score))}</span>{xg_part}</div>'
        )
    # Hakem: model, hakemin geçmiş kart/gol eğilimini beklentiye katıyor. Atama yapıldıysa göster.
    ref_cards = m.get("referee_cards_per_match")
    ref_name = m.get("main_referee")
    ref_html = ""
    if isinstance(ref_cards, (int, float)):
        flag = '<span class="ref-flag">yüksek kart</span>' if ref_cards > 5.5 else ""
        name_part = f'{escape(str(ref_name))} · ' if ref_name else ""
        ref_html = f'<div class="mc-ref">🧑‍⚖️ {name_part}{ref_cards:.1f} kart/maç {flag}</div>'
    # Ceza (kırmızı kart) sinyali — bir önceki maçta kırmızı gören oyuncu bu maçta yok.
    susp = m.get("suspension_signal") or {}
    susp_names = (susp.get("home") or {}).get("suspended_players") or []
    susp_names += (susp.get("away") or {}).get("suspended_players") or []
    susp_html = ""
    if susp_names:
        susp_html = f'<div class="mc-ref">🚫 Cezalı: {escape(", ".join(susp_names))}</div>'
    # Maç geneli gol & kart sinyali (2.5 alt/üst, KG var/yok, beklenen kart, kırmızı risk) —
    # build_match_signals.py'den, mevcut xG + 2025-26 takım/hakem kart geçmişinden türetilir.
    signals_html = ""
    sig = (signals or {}).get(str(m.get("match_id")))
    if sig:
        o25 = sig["over_2_5_probability"]
        btts = sig["btts_probability"]
        chips = [
            f'<span class="{"sig-hot" if o25 >= 0.55 else ""}">⚽ 2.5 Üst %{round(o25*100)}</span>',
            f'<span class="{"sig-hot" if btts >= 0.55 else ""}">🥅 KG Var %{round(btts*100)}</span>',
            f'<span>🟨 {sig["expected_total_cards"]:.1f} kart</span>',
        ]
        if sig["red_card_risk"] >= 0.25:
            chips.append(f'<span class="sig-hot">🟥 %{round(sig["red_card_risk"]*100)} risk</span>')
        signals_html = f'<div class="mc-signals">{"".join(chips)}</div>'
        # İlk gol + en olası dakika bandı — Poisson oranlarından (bkz. build_match_signals).
        hf, af, ng = sig["home_scores_first_probability"], sig["away_scores_first_probability"], sig["no_goal_probability"]
        first_lbl = m["home_team"] if hf >= af else m["away_team"]
        first_pct = round(max(hf, af) * 100)
        band = sig.get("likely_goal_band")
        band_html = f'<span>⏱️ {escape(band)}. dk</span>' if band else ""
        signals_html += (
            f'<div class="mc-signals">'
            f'<span>1️⃣ İlk gol: {escape(first_lbl)} %{first_pct}</span>'
            f'{band_html}'
            f'<span>0-0 riski %{round(ng*100)}</span>'
            f'</div>'
        )
    # Olası golcüler (2025-26 gol oranı × güncel 2026-27 kadro × bu haftanın beklenen golü) —
    # bkz. build_goal_scorer_predictions.py. Eşleşmeyen/yeni transfer oyuncular veri-yok kalır.
    scorers_html = ""
    sc = (scorers or {}).get(str(m.get("match_id")))
    if sc and (sc.get("home_scorers") or sc.get("away_scorers")):
        def _fmt_scorers(lst):
            if not lst:
                return "veri yok"
            def _one(s):
                tag = ' <span title="Yeni transfer — 2025-26 Süper Lig geçmişi yok, pozisyon+piyasa değerine göre tahmini oran">🆕</span>' if s.get("projected") else ""
                return f'<b>{escape(s["player"])}</b>{tag} %{round(s["scores_probability"]*100)}'
            return " · ".join(_one(s) for s in lst[:2])
        lineup_tag = (
            ' <span title="Maç günü kadrosu TFF tarafından yayınlandı — golcü adayları bugünkü kadroyla sınırlı" style="color:#4ade80">✓ kadro açıklandı</span>'
            if sc.get("lineup_confirmed") else ""
        )
        scorers_html = (
            '<div class="mc-scorers">'
            f'⚽ {escape(m["home_team"])}: {_fmt_scorers(sc.get("home_scorers"))}<br>'
            f'⚽ {escape(m["away_team"])}: {_fmt_scorers(sc.get("away_scorers"))}{lineup_tag}'
            '</div>'
        )
    card_html = f"""<div class="match-card">
  <div class="mc-date">{escape(_fmt_date(m['date_time']))}</div>
  <div class="mc-teams"><span>{escape(m['home_team'])}</span><span class="vs">vs</span><span>{escape(m['away_team'])}</span></div>
  <div class="mc-pick {pick_class}">Model tahmini: {escape(pick_text)}</div>
  {'<div class="mc-conf">Beraberlik riski var. Favori ile rakibi birbirine yakın.</div>' if m.get('draw_warning') else ''}
  {confidence_html}
  <div class="mc-probs"><span style="color:#4ade80">Ev %{round(m['home_win_probability']*100)}</span><span>X %{round(m['draw_probability']*100)}</span><span style="color:#f87171">Dep %{round(m['away_win_probability']*100)}</span></div>
  {scoreline_html}
  {signals_html}
  {ref_html}
  {susp_html}
  {scorers_html}
  <div class="mc-conf">Güven: {escape(_confidence_text(m.get('prediction_confidence', m['data_confidence']), medium_unreliable))}</div>
  {_detail_link(m, "Detaylı maç tahmini")}
</div>"""
    return "\n".join(line.rstrip() for line in card_html.splitlines())


def _load_match_signals() -> dict:
    path = PROCESSED_DIR / "match_signals_2026_2027.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("matches", {})
    except json.JSONDecodeError:
        return {}


# MEDIUM bandı canlı isabeti bu eşiğin altındaysa (yeterli örneklemle) kullanıcıya
# "Orta" yerine "Kararsız" gösterilir — model ~%46 olasılık ilan ederken 2026-27'de
# gerçekleşen %12-20 aralığında kaldı (PROJECT_STATE 2026-09-14/10-02). Etiket yalnız
# görüntüleme; data_confidence alanı ve haftalık karne bandları değişmez. Bant
# toparlanırsa etiket kendiliğinden "Orta"ya döner.
MEDIUM_UNRELIABLE_MIN_MATCHES = 15
MEDIUM_UNRELIABLE_MAX_ACCURACY = 0.35
WEEKLY_EVAL_PATH = PROCESSED_DIR / "weekly_evaluation_2026_2027.json"


def _medium_band_unreliable() -> bool:
    if not WEEKLY_EVAL_PATH.exists():
        return False
    try:
        band = json.loads(WEEKLY_EVAL_PATH.read_text(encoding="utf-8"))["summary"]["confidence_breakdown"]["MEDIUM"]
    except (json.JSONDecodeError, KeyError, TypeError):
        return False
    return band.get("matches", 0) >= MEDIUM_UNRELIABLE_MIN_MATCHES and band.get("accuracy", 1) < MEDIUM_UNRELIABLE_MAX_ACCURACY


def _confidence_text(label: str, medium_unreliable: bool) -> str:
    if label == "MEDIUM":
        return "Kararsız" if medium_unreliable else "Orta"
    return {
        "HIGH": "Yüksek",
        "LOW": "Düşük",
        "LOW_NEW_TEAM": "Düşük (yeni takım)",
        "PLAYED": "Oynandı",
    }.get(label, label)


def _load_goal_scorers() -> dict:
    path = PROCESSED_DIR / "goal_scorer_predictions_2026_2027.json"
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("matches", {})
    except json.JSONDecodeError:
        return {}


def build_html(payload: dict) -> str:
    signals = _load_match_signals()
    scorers = _load_goal_scorers()
    medium_unreliable = _medium_band_unreliable()
    nav_items = nav_links_html("season_fixture_predictions_2026_2027.html")
    stat_bar = (
        f'<div class="stat-chip"><div class="v">{payload["total_matches"]}</div><div class="l">Toplam Maç</div></div>'
        f'<div class="stat-chip"><div class="v">{payload["total_weeks"]}</div><div class="l">Hafta</div></div>'
        f'<div class="stat-chip"><div class="v">3</div><div class="l">Yeni Takım</div></div>'
    )
    weeks_html = "\n".join(
        f'<div class="week-header"><a href="super-lig-{week["week"]}-hafta-tahminleri-2026-27.html" style="color:inherit;text-decoration:none">Hafta {week["week"]}</a></div>'
        f'<div class="match-grid">{"".join(_match_card(m, signals, scorers, medium_unreliable) for m in week["matches"])}</div>'
        for week in payload["weeks"]
    )
    return f"""<!doctype html>
<html lang="tr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>2026-27 Süper Lig Fikstürü ve Tahminleri | metric11</title>
<meta name="description" content="Trendyol Süper Lig 2026-27 sezonu resmi fikstürü ve 34 haftalık 306 maç için tahminler.">
<link rel="canonical" href="https://metric11.com/season_fixture_predictions_2026_2027.html">
<link rel="icon" href="favicon.svg" type="image/svg+xml">
<style>{_CSS}</style>
</head>
<body>
<div class="topbar">
  <a class="brand" href="/"><b>11</b> metric11</a>
  <nav>{nav_items}</nav>
</div>
<div class="hero">
  <h1>🗓️ 2026-27 Süper Lig Fikstürü <span style="color:var(--lime)">ve Tahminleri</span></h1>
  <p>{escape(payload['source_note'])}</p>
</div>
<div class="stat-bar">{stat_bar}</div>
<div class="main"><div style="margin-bottom:16px">{telegram_cta_html()}</div>{weeks_html}</div>
<footer>metric11 &middot; <a href="/">metric11.com</a></footer>
<script defer src="/_vercel/insights/script.js"></script>
</body>
</html>"""


def main() -> None:
    if not FIXTURE_PATH.exists():
        print(f"HATA: {FIXTURE_PATH} bulunamadı. Önce collect_tff_season_fixture çalıştırın.")
        return
    # Maç günü kadro kontrolü: bu fonksiyon `run_daily_pipeline`'ın hem network hem
    # network-yok modunda (DEFAULT_COMMANDS'te, bkz. refresh.yml'in 6 saatlik döngüsü)
    # koşulsuz çağrılıyor — bu yüzden kickoff'a yakın kadro kontrolünü BURADA (yalnız
    # NETWORK_COMMANDS'e değil) yapmak, `collect_live_lineups`'ın gerçekten günde birkaç
    # kez (nightly pipeline dışında da) denenmesini sağlıyor (bkz. PROJECT_STATE 2026-09-04
    # — workflow dosyalarına yeni bir adım eklenemediği için bu, mevcut cadence içinde
    # kalabilecek en sık çalışma yolu).
    from src.collect_live_lineups import main as _collect_live_lineups
    try:
        _collect_live_lineups()
    except Exception as exc:  # noqa: BLE001 - kadro kontrolü opsiyonel bir iyileştirme, ana akışı kesmemeli
        print(f"UYARI: collect_live_lineups başarısız oldu ({exc}), atlanıyor.")
    payload = build_predictions()
    print("1X2 paired trial:", market_signals.trial(payload, market_signals.read_cache(), datetime.now(timezone.utc)))
    OUTPUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    OUTPUT_MD.write_text(build_markdown(payload), encoding="utf-8")
    # Gol/kart sinyalleri (Poisson O/U, KG, kart) OUTPUT_JSON'u okur — HTML'den önce, taze
    # xG üzerinden yeniden üretilmeli (aksi halde bir önceki çalışmanın bayat sinyali gösterilir).
    # Döngüsel import'tan kaçınmak için gecikmeli (lazy) import.
    from src.build_match_signals import main as _build_match_signals
    _build_match_signals()
    from src.build_goal_scorer_predictions import main as _build_goal_scorers
    _build_goal_scorers()
    OUTPUT_HTML.write_text(build_html(payload), encoding="utf-8")
    print(f"Kaydedildi: {payload['total_weeks']} hafta, {payload['total_matches']} maç")


if __name__ == "__main__":
    main()
