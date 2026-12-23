"""Outcome-free directory for the foul forecast: players, teams and officials with their ids and names.

Sources: person ids and short names from the hashed CDN archives (names and team codes only), full names from the
hashed ``box.csv`` and from ESPN's public 2026-27 team rosters (no statistic is read), official names from the
hashed ``assignments.csv``. The rosters are saved with their fetch time, so a rebuild with ``--rosters FILE`` is
offline. Nothing here reads a foul, a score or any 2026-27 game.
"""

import argparse
import csv
import datetime as dt
import io
import json
from pathlib import Path
import re
import tarfile
import time
import unicodedata

import requests

from whistle_research import foul_archives

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / "research/hypotheses_2026_09_12/cache"
ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
# ESPN abbreviation -> league tricode where they differ.
ESPN_TRICODE = {"GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "UTAH": "UTA", "WSH": "WAS"}
SUFFIX = re.compile(r"\b(jr|sr|ii|iii|iv|v)\b")
# Names ESPN and the league spell differently (normalized ESPN name -> normalized league name).
NAME_ALIASES = {"yanic konan niederhauser": "y niederhauser"}


def norm(name: str) -> str:
    """Lowercase ASCII letters without punctuation or generational suffixes."""
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    text = re.sub(r"[.'`]", "", text).replace("-", " ")
    return " ".join(SUFFIX.sub("", text).split())


def fetch_rosters() -> dict:
    teams = requests.get(f"{ESPN}/teams?limit=40", timeout=30).json()["sports"][0]["leagues"][0]["teams"]
    out = {"fetched_at_utc": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "source": ESPN, "teams": []}
    for item in teams:
        team = item["team"]
        time.sleep(0.4)
        roster = requests.get(f"{ESPN}/teams/{team['id']}/roster", timeout=30).json()
        out["teams"].append({
            "espn_id": team["id"], "tricode": ESPN_TRICODE.get(team["abbreviation"], team["abbreviation"]),
            "city": team["location"], "nickname": team["name"], "color": team["color"],
            "alternate": team.get("alternateColor"), "season": roster["season"]["displayName"],
            "players": [{"espn_id": a["id"], "name": a["displayName"], "position": a["position"]["abbreviation"],
                         "jersey": a.get("jersey")} for a in roster["athletes"]]})
    return out


def archive_people() -> tuple[dict, dict]:
    """{person id: (last date-ordered short name, last tricode)} and {tricode: team id} from every archive."""
    people, teams = {}, {}
    for name, entry in foul_archives.ARCHIVES.items():
        with tarfile.open(ROOT / entry["cache"] / name) as tar:
            member = next(m for m in tar if m.name.endswith(".csv"))
            for row in csv.DictReader(io.TextIOWrapper(tar.extractfile(member), "utf-8", errors="replace")):
                pid, tricode = row["personId"], row["teamTricode"]
                if tricode and row["teamId"]:
                    teams[tricode] = int(float(row["teamId"]))
                if pid not in ("", "0") and row["playerNameI"] and tricode:
                    people[int(float(pid))] = (row["playerNameI"], row["playerName"], tricode, entry["season"])
    return people, teams


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rosters", type=Path, help="saved rosters JSON (offline); otherwise fetched")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    rosters = json.loads(args.rosters.read_text()) if args.rosters else fetch_rosters()
    (args.output / "rosters.json").write_text(json.dumps(rosters, indent=1, ensure_ascii=False) + "\n")
    people, team_ids = archive_people()
    full = {}
    with (CACHE / "box.csv").open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            full[int(row["PLAYER_ID"])] = row["PLAYER_NAME"]
    by_name, by_short = {}, {}
    for pid, (short, last, tricode, _season) in people.items():
        if pid in full:
            by_name.setdefault(norm(full[pid]), []).append(pid)
        by_short.setdefault((short[:1].lower(), norm(last)), []).append(pid)
    players, unmatched, ambiguous = {}, [], []
    for team in rosters["teams"]:
        for athlete in team["players"]:
            key = norm(athlete["name"])
            key = NAME_ALIASES.get(key, key)
            hits = by_name.get(key, [])
            if len(hits) != 1:
                parts = key.split(" ", 1)
                hits = by_short.get((parts[0][:1], parts[-1]), []) if len(parts) == 2 else []
                hits = [h for h in hits if norm(full.get(h, "")) in ("", key)]
            if len(hits) == 1:
                players[hits[0]] = {**athlete, "team": team["tricode"]}
            else:
                (ambiguous if hits else unmatched).append({**athlete, "team": team["tricode"], "candidates": hits})
    out = {}
    for pid, (short, _last, tricode, season) in people.items():
        now = players.get(pid)
        out[str(pid)] = {"name": now["name"] if now else full.get(pid, short), "team": now["team"] if now else None,
                         "last_team": tricode, "last_season": season,
                         **({"espn_id": now["espn_id"], "position": now["position"], "jersey": now["jersey"]} if now else {})}
    officials = {}
    with (CACHE / "assignments.csv").open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            for k in (1, 2, 3, 4):
                name, code = row[f"official{k}"], row[f"official{k}_code"]
                if name not in ("", "NA") and code not in ("", "NA"):
                    officials[str(int(float(code)))] = name
    directory = {"rosters_fetched_at_utc": rosters["fetched_at_utc"], "players": out, "team_ids": team_ids,
                 "officials": officials, "new_players": unmatched, "ambiguous": ambiguous}
    (args.output / "directory.json").write_text(json.dumps(directory, indent=1, ensure_ascii=False) + "\n")
    print(f"{len(out)} archive players, {len(players)} on current rosters, {len(unmatched)} without NBA history here, "
          f"{len(ambiguous)} ambiguous, {len(officials)} officials, {len(team_ids)} teams")
    for item in ambiguous:
        print("ambiguous", item)
    print("no history:", ", ".join(f"{a['name']} ({a['team']})" for a in unmatched))


if __name__ == "__main__":
    main()
