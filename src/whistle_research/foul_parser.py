"""Versioned reconstruction for `foul-predictor-v1`: `canonical_candidate_v8` = v7 + heave normalization.

`canonical_candidate_v7` (`possessions.py`, hash-bound and not edited) treats the `heave` action type
that the NBA CDN feed introduced in 2025-26 as an unsupported label, a blocking issue.

From 2025-26 the NBA records an unsuccessful end-of-period heave (final three seconds, beyond about
36 feet, play started in the backcourt) as a missed field-goal attempt of the team, not of the player.
The feed labels that play `actionType = heave` with a blank subType, descriptor and shotResult,
`personId = "0"` (no player) and `isFieldGoal = 0`; a heave that goes in stays an ordinary `3pt` make.
Before 2025-26 the same missed play was recorded as `3pt / Jump Shot / Missed`, which v7 supports.

v8 rewrites each heave that carries the structural evidence of that missed team attempt into exactly
that v7-supported representation (`NORMALIZATION`) and then runs the unmodified v7 `reconstruct`.
Clock, period, team, possession, person, qualifiers, scores, action and order numbers are kept; the
source rows are never mutated (a rewritten heave is a new dict). Actions without a heave are passed to
v7 as the very same objects, so v8 equals v7 on them. A heave without the evidence is passed through
unchanged and stays a blocking `unsupported_label:heave/` issue; it is never guessed.

Every rewritten heave adds a non-blocking `heave_normalized` issue, every refused one a non-blocking
`heave_not_normalized` issue with the failed requirement, and the result carries `PARSER_VERSION`.
The normalization is a pure step (`prepare`), so callers can record it even for a game v7 then refuses.

Every v8 entry point (`reconstruct`, `reconstruct_game`, `describe`) refuses to run unless the wrapped
`possessions.py` has the pinned sha256 (`verify_base`, checked once per process and again whenever the
pin changes).
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from whistle_research import features, possessions
from whistle_research.possessions import ParseIssue, ReconstructionResult, _integer
from whistle_research.sources import file_digest

PARSER_VERSION = "canonical_candidate_v8"
BASE_PARSER_VERSION = "canonical_candidate_v7"
BASE_PARSER_MODULE = "possessions"
# sha256 of the v7 module this revision wraps; any other bytes refuse the run (`verify_base`).
BASE_PARSER_SHA256 = "9ee7d5e81b5a99f0b42bf94e617269104bcb90e47f796af02fa4d0bb256d991f"
DEFAULT_PARSER = PARSER_VERSION
NORMALIZED = "heave_normalized"
NOT_NORMALIZED = "heave_not_normalized"

HEAVE = "heave"
TARGET = {"actionType": "3pt", "subType": "Jump Shot", "shotResult": "Missed"}
# The normalization table, as [field, accepted source values, v8 value] rows (no field-named keys, so
# the table can sit in outcome-free reports). Every field not listed is kept unchanged.
NORMALIZATION = (
    {"label": "heave/",
     "fields": [["actionType", ["heave"], TARGET["actionType"]],
                ["subType", [""], TARGET["subType"]],
                ["shotResult", ["", "missed"], TARGET["shotResult"]]],
     "requires": ["teamId names a team (nonblank, nonzero)",
                  "scoreHome and scoreAway present and equal to the nearest preceding action (by orderNumber, "
                  "actionNumber) that has both, so the attempt scored no points"],
     "kept": "every other field, including clock, period, teamId, possession, personId, qualifiers, descriptor, "
             "isFieldGoal, scores, actionNumber and orderNumber",
     "reason": "NBA 2025-26 stat rule: a missed end-of-period heave is a team field-goal attempt; until 2024-25 "
               "the feed recorded the same play as 3pt / Jump Shot / Missed"},
)
PARSERS = {
    BASE_PARSER_VERSION: {"version": BASE_PARSER_VERSION, "module": BASE_PARSER_MODULE, "wraps": None,
                          "normalization": []},
    PARSER_VERSION: {"version": PARSER_VERSION, "module": "foul_parser",
                     "wraps": {"version": BASE_PARSER_VERSION, "module": BASE_PARSER_MODULE,
                               "sha256": BASE_PARSER_SHA256},
                     "normalization": [dict(row) for row in NORMALIZATION]},
}


class ParserError(RuntimeError):
    """Unknown parser name or an unverified base parser; never caught as a per-game error."""


def _blank(value) -> bool:
    return value is None or str(value).strip() == ""


def parser_spec(name: str) -> dict:
    """The registry entry of a parser; an unknown name refuses."""
    if name not in PARSERS:
        raise ParserError(f"unknown parser: {name!r}; known: {sorted(PARSERS)}")
    return PARSERS[name]


def normalized_labels(name: str) -> frozenset[str]:
    """Source labels (`actionType/subType`) this parser rewrites before v7 sees them."""
    return frozenset(row["label"] for row in parser_spec(name)["normalization"])


def verify_base(here: Path | None = None) -> str:
    """Refuse unless the wrapped v7 module has exactly the pinned bytes and version."""
    here = Path(here) if here is not None else Path(possessions.__file__).parent
    sha = file_digest(here / f"{BASE_PARSER_MODULE}.py")[1]
    if sha != BASE_PARSER_SHA256 or possessions.PARSER_VERSION != BASE_PARSER_VERSION:
        raise ParserError(f"{PARSER_VERSION} wraps {BASE_PARSER_VERSION} sha256 {BASE_PARSER_SHA256}; "
                          f"found {possessions.PARSER_VERSION} sha256 {sha}")
    return sha


_VERIFIED_BASE: str | None = None


def _require_base() -> None:
    """`verify_base` once per process (and again if the pin changes); every v8 reconstruction calls it."""
    global _VERIFIED_BASE
    if _VERIFIED_BASE != BASE_PARSER_SHA256:
        _VERIFIED_BASE = verify_base()


def describe(name: str, module_sha256: dict) -> dict:
    """Receipt entry: the parser, its module hash, what it wraps and its normalization table."""
    spec = parser_spec(name)
    if spec["wraps"] is not None:
        verify_base()
        if module_sha256.get(BASE_PARSER_MODULE) != BASE_PARSER_SHA256:
            raise ParserError("recorded base-parser hash differs from the pinned v7 hash")
    return {"version": name, "module": spec["module"], "module_sha256": module_sha256[spec["module"]],
            "wraps": spec["wraps"], "normalization": spec["normalization"]}


def _heave_refusal(action, previous_scores) -> str | None:
    """Why this heave cannot be rewritten, or None when every requirement holds."""
    if not _blank(action.get("subType")):
        return "subType is not blank"
    if str(action.get("shotResult") or "").strip().lower() not in {"", "missed"}:
        return "shotResult is neither blank nor missed"
    team = action.get("teamId")
    if _blank(team) or str(team).strip() == "0":
        return "no teamId"
    try:
        scores = tuple(_integer(action.get(k), k, True) for k in ("scoreHome", "scoreAway"))
    except ValueError:
        return "invalid score fields"
    if None in scores:
        return "score fields absent"
    if previous_scores is None:
        return "no preceding scored action"
    if scores != previous_scores:
        return "score changed on the attempt"
    return None


def normalize_actions(actions) -> tuple[list, tuple[ParseIssue, ...]]:
    """Rewrite qualifying heaves (new dicts); every other action is the same object, unchanged.

    Returns the actions in their input order and one non-blocking issue per heave. Malformed
    ordering fields leave every action unchanged, so v7 refuses the game exactly as before.
    """
    actions = list(actions)
    heaves = [i for i, a in enumerate(actions) if str(a.get("actionType") or "").strip().lower() == HEAVE]
    if not heaves:
        return actions, ()
    try:
        order = sorted(range(len(actions)), key=lambda i: (_integer(actions[i].get("orderNumber"), "orderNumber"),
                                                          _integer(actions[i].get("actionNumber"), "actionNumber")))
        numbers = [_integer(a.get("actionNumber"), "actionNumber") for a in actions]
    except ValueError:
        return actions, ()
    previous, last = {}, None
    for i in order:
        previous[i] = last
        try:
            scores = tuple(_integer(actions[i].get(k), k, True) for k in ("scoreHome", "scoreAway"))
        except ValueError:
            scores = (None, None)
        if None not in scores:
            last = scores
    out, issues = list(actions), []
    for i in heaves:
        refusal = _heave_refusal(actions[i], previous[i])
        if refusal is None:
            out[i] = {**actions[i], **TARGET}
            issues.append(ParseIssue(NORMALIZED, numbers[i], "heave/ -> 3pt/jump shot, missed (missed end-of-period "
                                                             "team attempt)", False))
        else:
            issues.append(ParseIssue(NOT_NORMALIZED, numbers[i], f"heave/ kept unsupported: {refusal}", False))
    return out, tuple(issues)


def prepare(parser: str, actions) -> tuple[list, tuple[ParseIssue, ...]]:
    """The actions the wrapped v7 parser sees under `parser`, and the normalization issues.

    Pure and independent of reconstruction: callers can record the normalization of a game even when
    v7 later refuses it. A parser without a normalization table returns the actions unchanged.
    """
    if not parser_spec(parser)["normalization"]:
        return list(actions), ()
    return normalize_actions(actions)


def _relabel(result: ReconstructionResult, issues: tuple[ParseIssue, ...]) -> ReconstructionResult:
    return replace(result, parser_version=PARSER_VERSION, issues=(*issues, *result.issues))


def reconstruct(actions, game_id, home_team_id, away_team_id, source_sha256=None) -> ReconstructionResult:
    """`canonical_candidate_v8`: normalize heaves, then the unmodified v7 `possessions.reconstruct`."""
    _require_base()
    normalized, issues = normalize_actions(actions)
    return _relabel(possessions.reconstruct(normalized, game_id, home_team_id, away_team_id, source_sha256), issues)


def reconstruct_game(parser: str, actions, game_id, metadata, source_sha256) -> ReconstructionResult:
    """`features._reconstruct_game` (tricode -> team id, then reconstruct) under the named parser."""
    parser_spec(parser)
    if parser == BASE_PARSER_VERSION:
        return features._reconstruct_game(actions, game_id, metadata, source_sha256)
    _require_base()
    normalized, issues = normalize_actions(actions)
    return _relabel(features._reconstruct_game(normalized, game_id, metadata, source_sha256), issues)
