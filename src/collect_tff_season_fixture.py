"""TFF Trendyol Süper Lig gelecek sezon resmi fikstürünü toplar (henüz oynanmamış maçlar).

`collect_tff_league_season.py`'den farklı olarak maç detayına inmez (maçlar henüz
oynanmadı, kart/gol/kadro verisi yok) — yalnızca hafta/tarih/ev-deplasman listesini
toplar. Bu fikstür `build_season_fixture_predictions.py` tarafından tahmine çevrilir.
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone, timedelta
import requests
from src.market_signals import key

from src.collectors.tff_fixture import fetch_week_matches, fixture_to_dict
from src.config import PROCESSED_DIR, ensure_data_dirs


def fill_finals(weeks, now, fetch=requests.get):
    """Only fill missing TFF scores with completed, exactly matched league games."""
    pending = {}
    for week in weeks:
        for m in week["matches"]:
            if (m.get("score") or "").strip() not in ("", "-"):
                continue
            try:
                ko = datetime.strptime(m["date_time"], "%d.%m.%Y %H:%M").replace(tzinfo=timezone(timedelta(hours=3)))
            except (TypeError, ValueError, KeyError):
                continue
            event = key(m["home_team"], m["away_team"], ko.date())
            if event and now-timedelta(days=2) <= ko < now:
                pending.setdefault(ko.date(), {})[(event, ko)] = m
    for day, games in pending.items():
        try:
            res = fetch("https://site.api.espn.com/apis/site/v2/sports/soccer/tur.1/scoreboard",
                        params={"dates":day.strftime("%Y%m%d")}, timeout=12)
            res.raise_for_status()
            events = res.json()["events"]
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            print("ESPN sonuçları alınamadı:", type(exc).__name__)
            continue
        for e in events or []:
            try:
                status = e["status"]["type"]
                if status["state"] != "post" or status["name"] != "STATUS_FULL_TIME":
                    continue
                ko = datetime.fromisoformat(e["date"].replace("Z", "+00:00"))
                sides = {c["homeAway"]:c for c in e["competitions"][0]["competitors"]}
                h,a = sides["home"], sides["away"]
                event = key(h["team"]["displayName"], a["team"]["displayName"], day)
                m = games.get((event, ko))
                if m and all(str(c["score"]).isdigit() for c in (h,a)):
                    m.update(score=f"{h['score']} - {a['score']}", score_source="espn-ft", event_id=e["id"])
            except (KeyError, IndexError, TypeError, ValueError, AttributeError):
                continue


def main() -> None:
    parser = argparse.ArgumentParser(description="TFF gelecek sezon resmi fikstürünü toplar.")
    parser.add_argument("--season", default="2026-2027")
    parser.add_argument("--seed-match-id", default="317784", help="Hedef sezona ait bilinen bir macId (hafta/tarih context'i için gerekli).")
    parser.add_argument("--weeks", type=int, default=34)
    parser.add_argument("--sleep", type=float, default=0.3)
    parser.add_argument("--output-prefix", default=None)
    args = parser.parse_args()

    ensure_data_dirs()
    prefix = args.output_prefix or f"tff_super_lig_fixtures_{args.season.replace('-', '_')}"
    json_path = PROCESSED_DIR / f"{prefix}.json"

    # Var olan dosyadaki BİLİNEN (gerçek, "-" olmayan) skorları koru. TFF'nin fikstür
    # listeleme sayfası ara sıra ağ/CI kaynaklı geçici sorunlarla tam sonucu göstermeyip
    # "-" dönebiliyor — bu durumda yeni fetch eski BİLİNEN bir skoru asla EZMEMELİ.
    # (Kullanıcı bulgusu 2026-08-17: bot'un gece çalışması, önceden doğru girilmiş 5
    # gerçek Hafta 1 sonucunu sessizce "-"ye geri döndürmüştü — Haftalık Karne'yi bozdu.)
    existing_scores: dict[str, str] = {}
    existing_ids = set()
    if json_path.exists():
        try:
            existing_payload = json.loads(json_path.read_text(encoding="utf-8"))
            for w in existing_payload.get("weeks", []):
                for m in w.get("matches", []):
                    existing_ids.add(m["match_id"])
                    score = (m.get("score") or "").strip()
                    if score and score != "-":
                        existing_scores[m["match_id"]] = m
        except (json.JSONDecodeError, KeyError):
            pass

    weeks_payload = []
    empty_streak = 0
    regressions = 0
    for week in range(1, args.weeks + 1):
        try:
            matches = fetch_week_matches(args.seed_match_id, week)
        except RuntimeError as exc:
            print(f"  Hafta {week}: HATA {exc}")
            break
        if not matches:
            empty_streak += 1
            if empty_streak >= 2:
                print(f"  Hafta {week}: art arda boş, fikstür burada bitiyor kabul edildi.")
                break
            time.sleep(args.sleep)
            continue
        empty_streak = 0
        week_matches = [fixture_to_dict(m) for m in matches]
        for m in week_matches:
            new_score = (m.get("score") or "").strip()
            known_score = existing_scores.get(m.get("match_id"))
            if (not new_score or new_score == "-") and known_score:
                if all(m.get(k) == known_score.get(k) for k in ("home_team","away_team","date_time")) or not known_score.get("score_source"):
                    m.update({k:known_score[k] for k in ("score","score_source","event_id") if k in known_score})
                regressions += 1
        weeks_payload.append({"week": week, "matches": week_matches})
        print(f"  Hafta {week}: {len(matches)} maç, ilk tarih={matches[0].date_time}")
        time.sleep(args.sleep)

    if regressions:
        print(f"  UYARI: {regressions} maçta yeni çekiş '-' döndü, bilinen eski skor korundu (regresyon önlendi).")

    total_matches = sum(len(w["matches"]) for w in weeks_payload)
    ids = {m["match_id"] for w in weeks_payload for m in w["matches"]}
    if not ids or existing_ids - ids or len(ids) != total_matches:
        raise RuntimeError("Eksik veya tekrarlı fikstür: önceki kayıt korunuyor.")
    if args.season == "2026-2027":
        fill_finals(weeks_payload, datetime.now(timezone.utc))
    payload = {
        "season": args.season,
        "seed_match_id": args.seed_match_id,
        "weeks_collected": len(weeks_payload),
        "total_matches": total_matches,
        "weeks": weeks_payload,
    }
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Kaydedildi: {json_path} ({len(weeks_payload)} hafta, {total_matches} maç)")


if __name__ == "__main__":
    main()
