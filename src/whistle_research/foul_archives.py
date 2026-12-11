"""Declared archive registry for the foul-predictor study (`foul-predictor-v1`).

Every play-by-play archive the study reads, with its declared season and game
type, and the manifest/cache pair that verifies its bytes. Archive identities
are declared here, never inferred from game-ID prefixes. The hash-bound
`sources.OFFICIAL_ARCHIVES` is left untouched; this registry is a superset.
"""

from pathlib import Path

STUDY = "foul-predictor-v1"
LEGACY_SOURCE_DIR = Path("research/hypotheses_2026_09_12")
STUDY_SOURCE_DIR = Path("research/foul_sources_2026_12_11")
UPSTREAM = "shufinskiy/nba_data"
PINNED_COMMIT = "46488f0f8e1cab58fc1256511ea808166a443a15"


def season_label(start_year: int) -> str:
    return f"{start_year}-{str(start_year + 1)[-2:]}"


def _entry(name, start_year, game_type, source_dir):
    return {"file": name, "season": season_label(start_year), "game_type": game_type,
            "manifest": source_dir / "source_manifest.json", "cache": source_dir / "cache"}


# Already-hashed archives (shufinskiy/nba_data @ e829d46, research/hypotheses_2026_09_12).
_LEGACY = [_entry(f"cdnnba_{y}.tar.xz", y, "regular_season", LEGACY_SOURCE_DIR) for y in range(2020, 2025)]
_LEGACY.append(_entry("cdnnba_po_2024.tar.xz", 2024, "playoffs", LEGACY_SOURCE_DIR))
# Owner-approved downloads at the pinned commit (2026-12-11).
_NEW = [_entry("cdnnba_2025.tar.xz", 2025, "regular_season", STUDY_SOURCE_DIR)]
_NEW += [_entry(f"cdnnba_po_{y}.tar.xz", y, "playoffs", STUDY_SOURCE_DIR) for y in (2020, 2021, 2022, 2023, 2025)]

ARCHIVES = {e["file"]: e for e in sorted(_LEGACY + _NEW, key=lambda e: (e["season"], e["game_type"]))}

# Exact approved sizes; a download whose size differs must be refused, not substituted.
APPROVED_DOWNLOADS = {
    "cdnnba_2025.tar.xz": 19_290_552,
    "cdnnba_po_2025.tar.xz": 919_392,
    "cdnnba_po_2020.tar.xz": 1_183_336,
    "cdnnba_po_2021.tar.xz": 1_199_840,
    "cdnnba_po_2022.tar.xz": 1_218_416,
    "cdnnba_po_2023.tar.xz": 1_160_972,
}

# Season roles (owner decision 2026-12-11). Test seasons combine regular season and playoffs.
DEVELOPMENT = ("2020-21", "2021-22")
TRAINING = ("2020-21", "2021-22", "2022-23", "2023-24")
TUNING = "2023-24"
TEST = ("2024-25", "2025-26")
# Outcome lock, phase 1: no target/foul/WMI summary for these seasons until the Stage 3 spec is pushed.
PROTECTED_PHASE1 = ("2022-23", "2023-24", "2024-25", "2025-26")
# Outcome lock, phase 2: these stay locked until the Stage 4 freeze tag exists.
PROTECTED_PHASE2 = ("2024-25", "2025-26")


def archive_url(name: str, commit: str = PINNED_COMMIT) -> str:
    return f"https://raw.githubusercontent.com/{UPSTREAM}/{commit}/datasets/{name}"
