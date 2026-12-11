"""Shared match selection for the homepage and matchday media."""

import json
from datetime import datetime, timezone
from html import escape
from zoneinfo import ZoneInfo

ISTANBUL = ZoneInfo("Europe/Istanbul")


def featured_match(snapshot: dict, fixtures: dict, now: datetime) -> dict | None:
    upcoming = {}
    for week in fixtures.get("weeks", []):
        for match in week.get("matches", []):
            if match.get("is_played") is not False or not match.get("match_id"):
                continue
            try:
                kickoff = datetime.strptime(match["date_time"], "%d.%m.%Y %H:%M").replace(tzinfo=ISTANBUL)
            except (KeyError, ValueError, TypeError):
                continue
            if kickoff > now:
                upcoming[str(match["match_id"])] = match
    by_match = {}
    for row in snapshot.get("scenarios", []):
        next_match = row["next_match"]
        match_id = str(next_match["match_id"])
        match = upcoming.get(match_id)
        if not match or next_match["date_time"] != match["date_time"]:
            continue
        by_match.setdefault(match_id, []).append(row)
    if not by_match:
        return None

    match_id, rows = max(by_match.items(), key=lambda item: max(row["swing"] for row in item[1]))
    lead = max(rows, key=lambda row: row["swing"])
    match = lead["next_match"]
    sides = {row["next_match"]["is_home"]: row["name"] for row in rows}
    fallback = lambda name: name.removesuffix(" A.Ş.").replace("I", "ı").replace("İ", "i").lower().title()
    home = sides.get(True) or fallback(match["home_team"])
    away = sides.get(False) or fallback(match["away_team"])
    labels = [f"{home} kazanır", "Berabere biter", f"{away} kazanır"]
    teams = []
    for row in sorted(rows, key=lambda row: not row["next_match"]["is_home"]):
        keys = ("win", "draw", "loss") if row["next_match"]["is_home"] else ("loss", "draw", "win")
        teams.append({
            "name": row["name"], "baseline": row["baseline"]["champion"],
            "options": [row["outcomes"][key]["champion"] for key in keys],
        })
    return {
        "id": match_id, "home": home, "away": away, "kickoff": match["date_time"],
        "kickoff_iso": datetime.strptime(match["date_time"], "%d.%m.%Y %H:%M").replace(tzinfo=ISTANBUL).isoformat(),
        "week": match["week"], "match_page": match["page_path"],
        "scenario_page": snapshot["page_path"], "generated_on": snapshot["generated_on"],
        "runs": snapshot["n_sims_per_outcome"], "focus": lead["name"], "swing": lead["swing"],
        "labels": labels, "teams": teams,
    }


def percent(value: float) -> str:
    digits = 2 if 0 < value < 0.01 else 1
    return f"%{value * 100:.{digits}f}".replace(".", ",")


def render_featured_match(match: dict | None) -> str:
    if not match:
        return ""
    controls = "".join(
        f'<button type="button" aria-pressed="false" data-option="{index}">{escape(label)}</button>'
        for index, label in enumerate(match["labels"])
    )
    rows = "".join(
        f'<div class="matchday-team"><div><strong>{escape(team["name"])}</strong>'
        f'<small>Maç öncesi {percent(team["baseline"])}</small></div>'
        f'<strong class="matchday-number" data-chances="{escape("|".join(map(percent, team["options"])))}">'
        f'{percent(team["baseline"])}</strong></div>'
        for team in match["teams"]
    )
    fallback = "".join(
        '<li>' + escape(label) + ': ' + ' · '.join(
            f'{escape(team["name"])} {percent(team["options"][index])}' for team in match["teams"]
        ) + '</li>' for index, label in enumerate(match["labels"])
    )
    generated = datetime.fromisoformat(match["generated_on"]).strftime("%d.%m.%Y")
    runs = f"{match['runs']:,}".replace(",", ".")
    return f"""
<section class="matchday" aria-labelledby="matchday-heading" data-match-id="{escape(match['id'])}" data-kickoff="{escape(match['kickoff_iso'])}">
  <header>
    <p class="matchday-kicker"><strong data-matchday-kicker>Haftanın Maçı</strong> <span>· Süper Lig {match['week']}. hafta</span></p>
    <h2 id="matchday-heading">{escape(match['home'])} <span>–</span> {escape(match['away'])}</h2>
    <p>{escape(match['kickoff'])} (TSİ)</p>
  </header>
  <div class="matchday-options" role="group" aria-label="Maç sonucu senaryosu" hidden>{controls}</div>
  <div class="matchday-chances" aria-live="polite" aria-atomic="true">
    <h3>Şampiyonluk ihtimali <span data-matchday-state>· Maç öncesi</span></h3>
    {rows}
  </div>
  <noscript><ul class="matchday-fallback">{fallback}</ul></noscript>
  <p class="matchday-note">{generated} · Her sonuç için {runs} sezon simülasyonu. Bu yüzdeler maç sonucunu değil, lig şampiyonluğunu gösterir.</p>
  <div class="matchday-links">
    <a href="/{escape(match['match_page'])}">Maç öncesi analiz →</a>
    <a href="/{escape(match['scenario_page'])}">Tüm şampiyonluk senaryoları →</a>
  </div>
</section>
""".strip()


FEATURED_CSS = """
.matchday{background:#102822;color:#f1f7f2;border-top:4px solid #d4ed64;border-radius:8px;margin-bottom:18px;padding:22px;min-width:0}
.matchday header{margin-bottom:20px}
.matchday header p{color:#b8cbc1;font-size:13px}
.matchday header .matchday-kicker{color:#d4ed64;font-weight:800}
.matchday-kicker span,.matchday h2 span{color:#b8cbc1}
.matchday h2{font-size:30px;line-height:1.16;margin:9px 0;overflow-wrap:anywhere}
.matchday-options:not([hidden]){display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:7px}
.matchday-options button{font:inherit;font-size:13px;font-weight:700;min-height:48px;background:#203b35;color:#fff;border:1px solid #657e75;border-radius:6px;padding:6px;overflow-wrap:anywhere;cursor:pointer}
.matchday-options button:hover{background:#305247}
.matchday-options [aria-pressed="true"]{background:#d4ed64;color:#102822;border-color:#d4ed64}
.matchday :focus-visible{outline:2px solid #fff;outline-offset:3px}
.matchday-chances{margin-top:16px}
.matchday-chances h3{font-size:14px;margin-bottom:6px}
.matchday-chances h3 span{font-weight:400;color:#b8cbc1}
.matchday-team{display:flex;align-items:center;justify-content:space-between;gap:12px;border-top:1px solid #476057;padding:9px 0}
.matchday-team small{display:block;margin-top:3px;color:#b8cbc1}
.matchday-number{font-size:25px;color:#d4ed64;font-variant-numeric:tabular-nums}
.matchday-note,.matchday-fallback{font-size:12px;color:#b8cbc1;line-height:1.5}
.matchday-fallback{padding:8px 0 8px 20px}
.matchday-links{display:flex;flex-wrap:wrap;gap:4px 20px;margin-top:6px}
.matchday-links a{display:flex;align-items:center;min-height:44px;color:#d4ed64;font-size:13px;font-weight:700;text-underline-offset:3px}
@media(max-width:540px){.matchday{padding:16px 12px}.matchday h2{font-size:24px}}
"""

FEATURED_SCRIPT = """
<script>
(() => {
  const match = document.querySelector('.matchday');
  if (!match) return;
  const options = match.querySelector('.matchday-options');
  const buttons = options.querySelectorAll('button');
  const values = match.querySelectorAll('[data-chances]');
  const state = match.querySelector('[data-matchday-state]');
  if (Date.now() >= Date.parse(match.dataset.kickoff)) {
    match.querySelector('[data-matchday-kicker]').textContent = 'Maç Öncesi Arşiv';
  }
  options.addEventListener('click', (event) => {
    const option = event.target.closest('[data-option]');
    if (!option) return;
    buttons.forEach(button => button.setAttribute('aria-pressed', String(button === option)));
    state.textContent = '· ' + option.textContent;
    values.forEach(value => {
      value.textContent = value.dataset.chances.split('|')[Number(option.dataset.option)];
    });
  });
  options.hidden = false;
})();
</script>
"""


def main() -> None:
    from src.config import PROCESSED_DIR

    def load(stem: str) -> dict:
        return json.loads((PROCESSED_DIR / f"{stem}_2026_2027.json").read_text(encoding="utf-8"))

    match = featured_match(load("season_scenarios"), load("season_fixture_predictions"), datetime.now(timezone.utc))
    if match is None:
        raise SystemExit("No upcoming match has championship scenarios.")
    print(json.dumps(match, ensure_ascii=False))


if __name__ == "__main__":
    main()
