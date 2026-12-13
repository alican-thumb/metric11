"""2026-27 Süper Lig haftalık tahmin karnesi üretir.

`season_fixture_predictions_2026_2027.json`'daki OYNANMIŞ maçlar için modelin
tahminini (`predicted`) gerçek sonuçla (`actual_score`) karşılaştırır: hafta bazında
isabet oranı, beraberlik yakalama ve en iyi/kötü tahminleri çıkarır. Sonuçlar zaten
`advance_season_state` + `build_season_fixture_predictions` zinciriyle bir sonraki
haftanın tahminine besleniyor; bu rapor o döngüyü kullanıcıya görünür kılar.

Çıktılar: weekly_evaluation_2026_2027.{json,md,html}
"""
from __future__ import annotations

import json
import re
from datetime import datetime

from src.config import PROCESSED_DIR
from src.html_utils import md_to_html, page_html
from src.model_league_predictions import brier_score, log_loss

FIXTURE_PRED_PATH = PROCESSED_DIR / "season_fixture_predictions_2026_2027.json"
OUTPUT_JSON = PROCESSED_DIR / "weekly_evaluation_2026_2027.json"
OUTPUT_MD = PROCESSED_DIR / "weekly_evaluation_2026_2027.md"
OUTPUT_HTML = PROCESSED_DIR / "weekly_evaluation_2026_2027.html"

_PICK_LABEL = {"home": "Ev", "draw": "Beraberlik", "away": "Deplasman"}


def _actual_outcome(score: str | None) -> str | None:
    """'2-1' biçimindeki skoru 1X2 sonucuna çevirir."""
    if not score:
        return None
    m = re.match(r"\s*(\d+)\s*\D+\s*(\d+)", score)
    if not m:
        return None
    home, away = int(m.group(1)), int(m.group(2))
    if home > away:
        return "home"
    if away > home:
        return "away"
    return "draw"


def _prediction_confidence(m: dict) -> str:
    """Maç oynanmadan ÖNCEKİ model güven etiketini (HIGH/MEDIUM/LOW), o anki
    home/draw/away olasılıklarından yeniden hesaplar.

    `data_confidence` alanı oynanmış maçlarda görüntüleme amacıyla "PLAYED"
    ile eziliyor (bkz. build_season_fixture_predictions.py), bu yüzden gerçek
    güven etiketi orada saklı değil — ama olasılıkların kendisi değişmediği
    için `model_league_predictions.confidence_label` ile AYNI eşiklerle
    burada güvenilir şekilde yeniden türetilebilir.
    """
    probs = sorted([
        m.get("home_win_probability") or 0.0,
        m.get("draw_probability") or 0.0,
        m.get("away_win_probability") or 0.0,
    ], reverse=True)
    top, margin = probs[0], probs[0] - probs[1]
    if top >= 0.52 and margin >= 0.16:
        return "HIGH"
    if top >= 0.43 and margin >= 0.08:
        return "MEDIUM"
    return "LOW"


def _evaluate_match(m: dict) -> dict | None:
    if not m.get("is_played"):
        return None
    actual = _actual_outcome(m.get("actual_score"))
    if actual is None:
        return None
    predicted = m.get("predicted")
    score_pick = (m.get("recommended_scoreline") or {}).get("score") or ""
    pick = re.fullmatch(r"\s*(\d+)\s*-\s*(\d+)\s*", score_pick)
    result = re.fullmatch(r"\s*(\d+)\s*-\s*(\d+)\s*", m["actual_score"])
    return {
        "match_id": m.get("match_id"),
        "date_time": m.get("date_time"),
        "home_team": m.get("home_team"),
        "away_team": m.get("away_team"),
        "actual_score": m.get("actual_score"),
        "actual": actual,
        "predicted": predicted,
        "raw_predicted": m.get("raw_predicted"),
        "correct": predicted == actual,
        "exact_score_correct": tuple(map(int, pick.groups())) == tuple(map(int, result.groups())) if pick and result else None,
        "data_confidence": m.get("data_confidence"),
        "prediction_confidence": _prediction_confidence(m),
        "publication_decision": m.get("publication_decision"),
        "published_pick": m.get("published_pick"),
        "publication_is_prospective": bool(m.get("publication_is_prospective")),
        "challenger": m.get("challenger"),
        "home_win_probability": m.get("home_win_probability"),
        "draw_probability": m.get("draw_probability"),
        "away_win_probability": m.get("away_win_probability"),
    }


def _pick_probability(ev: dict) -> float:
    return {
        "home": ev.get("home_win_probability") or 0.0,
        "draw": ev.get("draw_probability") or 0.0,
        "away": ev.get("away_win_probability") or 0.0,
    }.get(ev.get("predicted"), 0.0)


def _confidence_breakdown(evaluations: list[dict]) -> dict:
    """HIGH/MEDIUM/LOW güven bandı başına isabet oranı VE modelin o banttaki
    ORTALAMA beyan ettiği olasılık ("stated probability") kıyaslaması.

    2026-09-14 kullanıcı geri bildirimi ("tahminler kötü gidiyor, MEDIUM bandı
    hiç tutmuyor" — Göztepe-Rize örneği) üzerine eklendi. Amaç: tek bir kötü
    haftayı ("gürültü") gerçek bir kalibrasyon bozulmasından ("sinyal") ayırt
    edebilmek için kalıcı, haftadan haftaya biriken bir referans oluşturmak.
    `calibration_gap` = gerçek isabet - ortalama beyan edilen olasılık; belirgin
    negatifse model o bantta olduğundan fazla kendinden emin demektir. Küçük
    örneklemde (bkz. ilk birkaç hafta) bu tek başına aksiyon almak için yeterli
    değil — 258 maçlık 2025-26 backtest'teki referans değerler (HIGH ~%64,
    MEDIUM ~%54, LOW ~%48) ile kıyaslanarak okunmalı.
    """
    breakdown = {}
    for label in ("HIGH", "MEDIUM", "LOW"):
        items = [e for e in evaluations if e.get("prediction_confidence") == label]
        n = len(items)
        correct = sum(1 for e in items if e["correct"])
        avg_stated = round(sum(_pick_probability(e) for e in items) / n, 4) if n else None
        accuracy = round(correct / n, 4) if n else None
        breakdown[label] = {
            "matches": n,
            "correct": correct,
            "accuracy": accuracy,
            "avg_stated_probability": avg_stated,
            "calibration_gap": round(accuracy - avg_stated, 4) if n else None,
            # isabet oranı tek başına aldatıcı olabilir (favoriyi seçip düşük olasılıkla
            # tutturmak gibi) — brier/log_loss olasılıkların KENDİSİNİN ne kadar iyi
            # kalibre olduğunu ölçer. bkz. PROJECT_STATE.md 2026-09-25.
            "brier_score": round(sum(brier_score(e) for e in items) / n, 4) if n else None,
            "log_loss": round(sum(log_loss(e) for e in items) / n, 4) if n else None,
        }
    return breakdown


def _pick_side_breakdown(evaluations: list[dict]) -> dict:
    """Seçilen tarafa (ev/beraberlik/deplasman) göre isabet ve gerçekleşen sonuç dağılımı.

    2026-10-02 hata dökümü: MEDIUM+HIGH bandında deplasman seçimleri 13 maçta 1 kez
    tuttu, ev sahibi 10 kez kazandı. Ev avantajı katsayısını (0.12-0.42) taramak bunu
    düzeltmedi (backtest'i bozdu) — sorun sezon başı takım gücünün geçen sezondan
    taşınması. Bu tablo, bu örüntünün sürüp sürmediğini haftadan haftaya görünür kılar.
    """
    out = {}
    for side in ("home", "draw", "away"):
        items = [e for e in evaluations if e.get("predicted") == side]
        n = len(items)
        out[side] = {
            "matches": n,
            "correct": sum(1 for e in items if e["correct"]),
            "accuracy": round(sum(1 for e in items if e["correct"]) / n, 4) if n else None,
            "actual": {a: sum(1 for e in items if e["actual"] == a) for a in ("home", "draw", "away")},
        }
    return out


def _selective_publication_summary(evaluations: list[dict], *, prospective_only: bool) -> dict:
    population = [e for e in evaluations if e.get("publication_is_prospective")] if prospective_only else evaluations
    published = [
        e for e in population
        if e.get("publication_decision") == "PUBLISH" and e.get("published_pick")
    ]
    correct = sum(1 for e in published if e.get("published_pick") == e.get("actual"))
    return {
        "population_matches": len(population),
        "published_matches": len(published),
        "correct": correct,
        "accuracy": round(correct / len(published), 4) if published else None,
        "coverage": round(len(published) / len(population), 4) if population else None,
        "prospective_only": prospective_only,
    }


def _compare_picks(evaluations: list[dict], *, locked_only: bool) -> dict:
    outcomes = {"home", "draw", "away"}
    population = [row for row in evaluations if not locked_only or row.get("publication_is_prospective")]
    paired = [row for row in population
              if all(row.get(key) in outcomes for key in ("actual", "raw_predicted", "predicted"))]
    changed = [row for row in paired if row["raw_predicted"] != row["predicted"]]
    draws = sum(row["actual"] == "draw" for row in paired)

    def metrics(key: str) -> dict:
        correct = sum(row[key] == row["actual"] for row in paired)
        draw_picks = sum(row[key] == "draw" for row in paired)
        draws_caught = sum(row[key] == row["actual"] == "draw" for row in paired)
        return {"correct": correct, "accuracy": round(correct / len(paired), 4) if paired else None,
                "draw_picks": draw_picks, "draws_caught": draws_caught}

    return {
        "matches": len(paired),
        "excluded": len(population) - len(paired),
        "actual_draws": draws,
        "changed": len(changed),
        "rule_helped": sum(row["predicted"] == row["actual"] for row in changed),
        "rule_hurt": sum(row["raw_predicted"] == row["actual"] for row in changed),
        "raw": metrics("raw_predicted"),
        "display": metrics("predicted"),
    }


def _summarize_challenger(evaluations: list[dict]) -> dict:
    cohort = []
    for row in evaluations:
        candidate = row.get("challenger") or {}
        if (row.get("publication_is_prospective")
                and candidate.get("version") == "draw-warning-v1"
                and candidate.get("pick") in ("home", "draw", "away")
                and row.get("predicted") in ("home", "draw", "away")):
            cohort.append(row)
    flagged = [row for row in cohort if row["challenger"]["draw_warning"]]
    return {
        "matches": len(cohort),
        "candidate_correct": sum(row["challenger"]["pick"] == row["actual"] for row in cohort),
        "display_correct": sum(row["predicted"] == row["actual"] for row in cohort),
        "actual_draws": sum(row["actual"] == "draw" for row in cohort),
        "warnings": len(flagged),
        "correct_warnings": sum(row["actual"] == "draw" for row in flagged),
    }


def _summarize(evaluations: list[dict]) -> dict:
    total = len(evaluations)
    correct = sum(1 for e in evaluations if e["correct"])
    scores = [e["exact_score_correct"] for e in evaluations if e.get("exact_score_correct") is not None]
    actual_draws = [e for e in evaluations if e["actual"] == "draw"]
    draws_caught = sum(1 for e in actual_draws if e["predicted"] == "draw")
    high_conf = [e for e in evaluations if e.get("prediction_confidence") == "HIGH"]
    high_conf_correct = sum(1 for e in high_conf if e["correct"])
    return {
        "evaluated_matches": total,
        "exact_score": {"evaluated": len(scores), "correct": sum(scores), "missing": total - len(scores),
                        "accuracy": round(sum(scores) / len(scores), 4) if scores else None},
        "correct": correct,
        "accuracy": round(correct / total, 4) if total else 0.0,
        "actual_draws": len(actual_draws),
        "draws_caught": draws_caught,
        "draw_recall": round(draws_caught / len(actual_draws), 4) if actual_draws else None,
        "high_conf_matches": len(high_conf),
        "high_conf_correct": high_conf_correct,
        "high_conf_accuracy": round(high_conf_correct / len(high_conf), 4) if high_conf else None,
        "brier_score": round(sum(brier_score(e) for e in evaluations) / total, 4) if total else None,
        "log_loss": round(sum(log_loss(e) for e in evaluations) / total, 4) if total else None,
        "confidence_breakdown": _confidence_breakdown(evaluations),
        "pick_side_breakdown": _pick_side_breakdown(evaluations),
        "pick_comparison": {
            "archive": _compare_picks(evaluations, locked_only=False),
            "locked": _compare_picks(evaluations, locked_only=True),
        },
        "draw_warning_experiment": _summarize_challenger(evaluations),
        # Diagnostic mevcut politikanın geçmiş maçlara uygulanmış görünümüdür.
        # Prospective ise yalnız kararın maç oynanmadan önce snapshot'a kilitlendiği
        # yeni maçları ölçer ve ürün iddialarında kullanılacak asıl metriktir.
        "selective_publication_diagnostic": _selective_publication_summary(
            evaluations, prospective_only=False
        ),
        "selective_publication_prospective": _selective_publication_summary(
            evaluations, prospective_only=True
        ),
    }


def build_evaluation() -> dict:
    payload = json.loads(FIXTURE_PRED_PATH.read_text(encoding="utf-8"))
    weeks_out = []
    all_evals: list[dict] = []
    last_played_week = None
    for week in payload.get("weeks", []):
        evals = [e for e in (_evaluate_match(m) for m in week.get("matches", [])) if e]
        if not evals:
            continue
        all_evals.extend(evals)
        week_summary = _summarize(evals)
        weeks_out.append({"week": week["week"], "summary": week_summary, "matches": evals})
        last_played_week = week["week"]

    overall = _summarize(all_evals)
    locked = _summarize([e for e in all_evals if e["publication_is_prospective"]])

    # Ana sayfa özeti için en son oynanan hafta.
    last_week_block = next((w for w in reversed(weeks_out)), None)

    return {
        "generated_at": datetime.now().isoformat(),
        "season": "2026-2027",
        "summary": overall,
        "prematch": locked,
        "last_played_week": last_played_week,
        "last_week": last_week_block,
        "weeks": weeks_out,
        "feedback_note": (
            "Oynanan her maçın sonucu, tahmin motorunun takım formu/Elo durumunu ilerletir; "
            "bu yüzden bir sonraki haftanın skor tahminleri geçen haftanın gerçek sonuçlarıyla "
            "güncellenir. Doğrulanan transferler de aynı şekilde güce yansır."
        ),
    }


def _pct(value: float | None) -> str:
    return "—" if value is None else f"%{round(value * 100)}"


_BACKTEST_REF_ACCURACY = {"HIGH": 0.64, "MEDIUM": 0.541, "LOW": 0.476}
# 258 maçlık 2025-26 backtest'indeki (data/processed/league_prediction_model_2025_2026.json
# "rows") gerçek brier_score/log_loss ortalamaları, güven bandına göre gruplanıp
# src.model_league_predictions.brier_score/log_loss ile hesaplandı (2026-09-25) — düşük
# değer daha iyi. Canlı sezon bunlardan belirgin kötüyse model o banda güvenmemeli.
_BACKTEST_REF_BRIER = {"HIGH": 0.516, "MEDIUM": 0.619, "LOW": 0.670}
_BACKTEST_REF_LOG_LOSS = {"HIGH": 0.885, "MEDIUM": 1.032, "LOW": 1.103}


def _fmt_score(value: float | None) -> str:
    return "—" if value is None else f"{value:.3f}"


def _confidence_breakdown_lines(breakdown: dict) -> list[str]:
    lines = [
        "| Güven bandı | Maç | İsabet | Beyan edilen ort. olasılık | Brier | Log loss | Referans (2025-26: isabet / brier / logloss) |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for label in ("HIGH", "MEDIUM", "LOW"):
        b = breakdown.get(label, {})
        n = b.get("matches") or 0
        row_acc = f"{b['correct']}/{n} ({_pct(b['accuracy'])})" if n else "—"
        row_stated = _pct(b.get("avg_stated_probability")) if n else "—"
        row_brier = _fmt_score(b.get("brier_score"))
        row_log_loss = _fmt_score(b.get("log_loss"))
        ref = f"{_pct(_BACKTEST_REF_ACCURACY[label])} / {_BACKTEST_REF_BRIER[label]:.3f} / {_BACKTEST_REF_LOG_LOSS[label]:.3f}"
        lines.append(f"| {label} | {n} | {row_acc} | {row_stated} | {row_brier} | {row_log_loss} | {ref} |")
    return lines


def _pick_side_lines(breakdown: dict) -> list[str]:
    lines = [
        "| Seçim | Maç | İsabet | Gerçekleşen (Ev / X / Dep) |",
        "| --- | --- | --- | --- |",
    ]
    for side in ("home", "draw", "away"):
        b = breakdown.get(side) or {}
        n = b.get("matches") or 0
        if not n:
            continue
        a = b.get("actual", {})
        lines.append(
            f"| {_PICK_LABEL.get(side, side)} | {n} | {b['correct']}/{n} ({_pct(b['accuracy'])}) | "
            f"{a.get('home', 0)} / {a.get('draw', 0)} / {a.get('away', 0)} |"
        )
    return lines


def _pick_comparison_lines(comparison: dict) -> list[str]:
    lines = [
        "### Ham model ve ekrandaki seçim",
        "",
        "Ham seçim en yüksek olasılıklı sonuçtur; ekrandaki seçim karar kuralını da içerir. "
        "İkisi aynı maçlarda karşılaştırılır. Arşiv canlı test değildir ve kilitli kayıtları da içerir.",
        "",
        "| Örneklem | Maç | Ham isabet | Ekran isabeti | Ham beraberlik | Ekran beraberliği | Kuralın kazandırdığı / kaybettirdiği |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for key, label in (("archive", "Sezon arşivi"), ("locked", "Maç öncesi kilitli")):
        row = comparison[key]
        n, draws = row["matches"], row["actual_draws"]
        raw, display = row["raw"], row["display"]
        lines.append(
            f"| {label} | {n} | {raw['correct']}/{n} | {display['correct']}/{n} | "
            f"{raw['draws_caught']}/{draws} | {display['draws_caught']}/{draws} | "
            f"{row['rule_helped']} / {row['rule_hurt']} ({row['changed']} farklı seçim) |"
        )
    return lines + ["", f"Eşleşmeyen veya eksik seçim: arşiv {comparison['archive']['excluded']}, "
                    f"kilitli {comparison['locked']['excluded']}.", ""]


def build_markdown(payload: dict) -> str:
    locked = payload.get("prematch", {})
    verified = []
    if locked.get("evaluated_matches"):
        exact = locked["exact_score"]
        verified = [
            "## Maç başlamadan kaydedilen tahminler", "",
            f"- Maç sonucu: **{locked['correct']}/{locked['evaluated_matches']}** ({_pct(locked['accuracy'])})",
            f"- Tam skor: **{exact['correct']}/{exact['evaluated']}** ({_pct(exact['accuracy'])})",
            f"- Olasılık hatası (Brier): **{_fmt_score(locked['brier_score'])}**. Düşük değer daha iyi.", "",
            "Yalnızca başlama saatinden önce kaydedildiği doğrulanan tahminler sayılır. "
            "Aşağıdaki sezon arşivinde geriye dönük hesaplamalar da vardır.", "",
        ]
    s = payload["summary"]
    diagnostic = s.get("selective_publication_diagnostic", {})
    prospective = s.get("selective_publication_prospective", {})
    experiment = s.get("draw_warning_experiment", {})
    lines = [
        "# 2026-27 Süper Lig — Haftalık Tahmin Karnesi",
        "",
        payload["feedback_note"],
        "",
        *verified,
        "## Genel Karne",
        "",
        f"- Değerlendirilen maç: **{s['evaluated_matches']}**",
        f"- Maç sonucu (ev / beraberlik / deplasman): **{s['correct']}/{s['evaluated_matches']}** ({_pct(s['accuracy'])})",
        f"- Tam skor: **{s['exact_score']['correct']}/{s['exact_score']['evaluated']}** "
        f"({_pct(s['exact_score']['accuracy'])}); karşılaştırılamayan maç: {s['exact_score']['missing']}.",
        f"- Beraberlik yakalama: **{s['draws_caught']}/{s['actual_draws']}** ({_pct(s['draw_recall'])})",
        f"- Yüksek güvenli maç isabeti: **{s['high_conf_correct']}/{s['high_conf_matches']}** ({_pct(s['high_conf_accuracy'])})",
        f"- Güçlü seçim tanı metriği: **{diagnostic.get('correct', 0)}/{diagnostic.get('published_matches', 0)}** "
        f"({_pct(diagnostic.get('accuracy'))}), kapsam {_pct(diagnostic.get('coverage'))}",
        f"- İleriye dönük kilitli güçlü seçim: **{prospective.get('correct', 0)}/{prospective.get('published_matches', 0)}** "
        f"({_pct(prospective.get('accuracy'))}), kapsam {_pct(prospective.get('coverage'))}",
        f"- Maç öncesinde kaydı doğrulanabilen: **{prospective.get('population_matches', 0)}/{s['evaluated_matches']} maç**. "
        "Geri kalan maçlar ileriye dönük isabete dahil değildir.",
        f"- Brier score: **{_fmt_score(s.get('brier_score'))}** (düşük daha iyi; 2025-26 referans 0.600)",
        f"- Log loss: **{_fmt_score(s.get('log_loss'))}** (düşük daha iyi; 2025-26 referans 1.005)",
        "",
        "_Tanı metriği bugünkü yayın politikasını geçmiş maçlara uygular ve ürün iddiası değildir. "
        "İleriye dönük metrik, karar maçtan önce snapshot'a kilitlendikten sonra birikir._",
        "",
        "### Güven bandı kalibrasyonu",
        "",
        "_\"Beyan edilen ort. olasılık\" ile \"İsabet\" arasındaki fark büyükse (özellikle "
        "isabet daha düşükse) model o banttaki kendine güvenini haklı çıkaramıyor demektir. "
        "İsabet oranı tek başına aldatıcı olabilir — favoriyi seçip düşük bir olasılıkla "
        "tutturmak yüksek isabet ama kötü kalibrasyon demektir. Brier/log loss olasılıkların "
        "KENDİSİNİN kalitesini ölçer (düşük = iyi). Referans sütunu geçmiş sezonun 258 maçlık "
        "backtest'inden — küçük örneklemli erken hafta sapmalarını buna göre yorumlayın._",
        "",
        *_confidence_breakdown_lines(s.get("confidence_breakdown", {})),
        "",
        "### Seçilen tarafa göre isabet",
        "",
        "_Model hangi tarafı seçtiğinde ne oldu? Belirli bir seçimde (ör. deplasman favorisi) "
        "sistematik hata varsa burada görünür. MEDIUM bandı canlı isabeti %35'in altında "
        "kaldıkça fikstür sayfasında bu bant \"Kararsız\" olarak gösterilir._",
        "",
        *_pick_side_lines(s.get("pick_side_breakdown", {})),
        "",
        *(_pick_comparison_lines(s["pick_comparison"]) if "pick_comparison" in s else []),
        "### Beraberlik uyarısı deneyi",
        "",
        (f"Maçtan önce kilitlenen {experiment['matches']} maçta aday {experiment['candidate_correct']}, "
         f"mevcut kural {experiment['display_correct']} kez tuttu. "
         f"{experiment['warnings']} uyarının {experiment['correct_warnings']} tanesi doğru; "
         f"toplam gerçek beraberlik {experiment['actual_draws']}."
         if experiment.get("matches") else "Henüz sonuçlanmış deney maçı yok."),
        "",
        "[Olasılık kovaları ve seçici yayın politikası →](prediction_calibration_audit_2026_2027.html)",
        "",
    ]
    if s["evaluated_matches"] == 0:
        lines += ["_Sezon henüz başlamadı; ilk maçlar oynandıkça karne otomatik dolacak._", ""]
        return "\n".join(lines) + "\n"

    for week in reversed(payload["weeks"]):
        ws = week["summary"]
        lines.append(f"## Hafta {week['week']} — {ws['correct']}/{ws['evaluated_matches']} isabet ({_pct(ws['accuracy'])})")
        lines.append("")
        lines.append("| Maç | Skor | Tahmin | Sonuç | Güven |")
        lines.append("| --- | --- | --- | --- | --- |")
        for e in week["matches"]:
            mark = "✅" if e["correct"] else "❌"
            lines.append(
                f"| {e['home_team']} - {e['away_team']} | {e['actual_score']} | "
                f"{_PICK_LABEL.get(e['predicted'], e['predicted'])} | {mark} | {e['prediction_confidence']} |"
            )
        lines.append("")
    return "\n".join(lines) + "\n"


def build_html(payload: dict) -> str:
    body = md_to_html(build_markdown(payload))
    return page_html(
        "2026-27 Haftalık Tahmin Karnesi",
        body,
        description="Süper Lig 2026-27 maç tahminlerinin her hafta gerçek sonuçlarla karşılaştırıldığı isabet karnesi.",
        active_nav="Haftalık Karne",
        og_image="og_weekly_evaluation.png",
        canonical_path="weekly_evaluation_2026_2027.html",
    )


def main() -> None:
    if not FIXTURE_PRED_PATH.exists():
        print(f"HATA: {FIXTURE_PRED_PATH} bulunamadı. Önce build_season_fixture_predictions çalıştırın.")
        return
    payload = build_evaluation()
    OUTPUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    OUTPUT_MD.write_text(build_markdown(payload), encoding="utf-8")
    OUTPUT_HTML.write_text(build_html(payload), encoding="utf-8")
    s = payload["summary"]
    print(f"Kaydedildi: {s['evaluated_matches']} maç değerlendirildi, isabet {_pct(s['accuracy'])}")


if __name__ == "__main__":
    main()
