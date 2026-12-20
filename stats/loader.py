"""Local Cricsheet CSV loader and derived IPL chase tables using Polars."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import polars as pl

from .models import DeliveryRow, MatchInfo

NON_BOWLER_WICKETS = ("run out", "retired hurt", "retired out", "obstructing the field")
STANDARD_INNINGS_BALLS = 120
DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"

# Canonical physical ground name -> (canonical venue, canonical city).
# Handles legacy Cricsheet naming differences and stadium renames in both CSVs.
CANONICAL_VENUE_MAP: dict[str, tuple[str, str]] = {
    "eden gardens": ("Eden Gardens, Kolkata", "Kolkata"),
    "eden gardens, kolkata": ("Eden Gardens, Kolkata", "Kolkata"),
    "wankhede stadium": ("Wankhede Stadium, Mumbai", "Mumbai"),
    "wankhede stadium, mumbai": ("Wankhede Stadium, Mumbai", "Mumbai"),
    "brabourne stadium": ("Brabourne Stadium, Mumbai", "Mumbai"),
    "brabourne stadium, mumbai": ("Brabourne Stadium, Mumbai", "Mumbai"),
    "dr dy patil sports academy": ("Dr DY Patil Sports Academy, Navi Mumbai", "Navi Mumbai"),
    "dr dy patil sports academy, mumbai": ("Dr DY Patil Sports Academy, Navi Mumbai", "Navi Mumbai"),
    "dr dy patil sports academy, navi mumbai": ("Dr DY Patil Sports Academy, Navi Mumbai", "Navi Mumbai"),
    "m chinnaswamy stadium": ("M Chinnaswamy Stadium, Bengaluru", "Bengaluru"),
    "m chinnaswamy stadium, bangalore": ("M Chinnaswamy Stadium, Bengaluru", "Bengaluru"),
    "m chinnaswamy stadium, bengaluru": ("M Chinnaswamy Stadium, Bengaluru", "Bengaluru"),
    "m.chinnaswamy stadium": ("M Chinnaswamy Stadium, Bengaluru", "Bengaluru"),
    "ma chidambaram stadium": ("MA Chidambaram Stadium, Chepauk, Chennai", "Chennai"),
    "ma chidambaram stadium, chepauk": ("MA Chidambaram Stadium, Chepauk, Chennai", "Chennai"),
    "ma chidambaram stadium, chepauk, chennai": ("MA Chidambaram Stadium, Chepauk, Chennai", "Chennai"),
    "arun jaitley stadium": ("Arun Jaitley Stadium, Delhi", "Delhi"),
    "arun jaitley stadium, delhi": ("Arun Jaitley Stadium, Delhi", "Delhi"),
    "feroz shah kotla": ("Arun Jaitley Stadium, Delhi", "Delhi"),
    "feroz shah kotla, delhi": ("Arun Jaitley Stadium, Delhi", "Delhi"),
    "narendra modi stadium, ahmedabad": ("Narendra Modi Stadium, Ahmedabad", "Ahmedabad"),
    "sardar patel stadium, motera": ("Narendra Modi Stadium, Ahmedabad", "Ahmedabad"),
    "sardar patel stadium, motera, ahmedabad": ("Narendra Modi Stadium, Ahmedabad", "Ahmedabad"),
    "rajiv gandhi international stadium": ("Rajiv Gandhi International Stadium, Uppal, Hyderabad", "Hyderabad"),
    "rajiv gandhi international stadium, uppal": ("Rajiv Gandhi International Stadium, Uppal, Hyderabad", "Hyderabad"),
    "rajiv gandhi international stadium, uppal, hyderabad": ("Rajiv Gandhi International Stadium, Uppal, Hyderabad", "Hyderabad"),
    "punjab cricket association stadium, mohali": ("Punjab Cricket Association IS Bindra Stadium, Mohali", "Mohali"),
    "punjab cricket association stadium, mohali, chandigarh": ("Punjab Cricket Association IS Bindra Stadium, Mohali", "Mohali"),
    "punjab cricket association is bindra stadium": ("Punjab Cricket Association IS Bindra Stadium, Mohali", "Mohali"),
    "punjab cricket association is bindra stadium, mohali": ("Punjab Cricket Association IS Bindra Stadium, Mohali", "Mohali"),
    "punjab cricket association is bindra stadium, mohali, chandigarh": ("Punjab Cricket Association IS Bindra Stadium, Mohali", "Mohali"),
    "maharaja yadavindra singh international cricket stadium, mullanpur": ("Maharaja Yadavindra Singh International Cricket Stadium, New Chandigarh", "New Chandigarh"),
    "maharaja yadavindra singh international cricket stadium, new chandigarh": ("Maharaja Yadavindra Singh International Cricket Stadium, New Chandigarh", "New Chandigarh"),
    "maharashtra cricket association stadium": ("Maharashtra Cricket Association Stadium, Pune", "Pune"),
    "maharashtra cricket association stadium, pune": ("Maharashtra Cricket Association Stadium, Pune", "Pune"),
    "subrata roy sahara stadium": ("Maharashtra Cricket Association Stadium, Pune", "Pune"),
    "subrata roy sahara stadium, pune": ("Maharashtra Cricket Association Stadium, Pune", "Pune"),
    "sawai mansingh stadium": ("Sawai Mansingh Stadium, Jaipur", "Jaipur"),
    "sawai mansingh stadium, jaipur": ("Sawai Mansingh Stadium, Jaipur", "Jaipur"),
    "bharat ratna shri atal bihari vajpayee ekana cricket stadium, lucknow": ("Ekana Cricket Stadium, Lucknow", "Lucknow"),
    "barsapara cricket stadium, guwahati": ("Barsapara Cricket Stadium, Guwahati", "Guwahati"),
    "himachal pradesh cricket association stadium": ("Himachal Pradesh Cricket Association Stadium, Dharamsala", "Dharamsala"),
    "himachal pradesh cricket association stadium, dharamsala": ("Himachal Pradesh Cricket Association Stadium, Dharamsala", "Dharamsala"),
    "holkar cricket stadium": ("Holkar Cricket Stadium, Indore", "Indore"),
    "holkar cricket stadium, indore": ("Holkar Cricket Stadium, Indore", "Indore"),
    "barabati stadium": ("Barabati Stadium, Cuttack", "Cuttack"),
    "barabati stadium, cuttack": ("Barabati Stadium, Cuttack", "Cuttack"),
    "green park": ("Green Park, Kanpur", "Kanpur"),
    "green park, kanpur": ("Green Park, Kanpur", "Kanpur"),
    "jsca international stadium complex": ("JSCA International Stadium Complex, Ranchi", "Ranchi"),
    "jsca international stadium complex, ranchi": ("JSCA International Stadium Complex, Ranchi", "Ranchi"),
    "shaheed veer narayan singh international stadium": ("Shaheed Veer Narayan Singh International Stadium, Raipur", "Raipur"),
    "shaheed veer narayan singh international stadium, raipur": ("Shaheed Veer Narayan Singh International Stadium, Raipur", "Raipur"),
    "saurashtra cricket association stadium": ("Saurashtra Cricket Association Stadium, Rajkot", "Rajkot"),
    "saurashtra cricket association stadium, rajkot": ("Saurashtra Cricket Association Stadium, Rajkot", "Rajkot"),
    "dr. y.s. rajasekhara reddy aca-vdca cricket stadium": ("ACA-VDCA Cricket Stadium, Visakhapatnam", "Visakhapatnam"),
    "dr. y.s. rajasekhara reddy aca-vdca cricket stadium, visakhapatnam": ("ACA-VDCA Cricket Stadium, Visakhapatnam", "Visakhapatnam"),
    "andhra cricket association-visakhapatnam district cricket association stadium, visakhapatnam": ("ACA-VDCA Cricket Stadium, Visakhapatnam", "Visakhapatnam"),
    "nehru stadium": ("Nehru Stadium, Kochi", "Kochi"),
    "nehru stadium, kochi": ("Nehru Stadium, Kochi", "Kochi"),
    "vidarbha cricket association stadium, jamtha": ("Vidarbha Cricket Association Stadium, Jamtha, Nagpur", "Nagpur"),
    "vidarbha cricket association stadium, jamtha, nagpur": ("Vidarbha Cricket Association Stadium, Jamtha, Nagpur", "Nagpur"),
    "dubai international cricket stadium": ("Dubai International Cricket Stadium", "Dubai"),
    "sharjah cricket stadium": ("Sharjah Cricket Stadium", "Sharjah"),
    "sheikh zayed stadium": ("Sheikh Zayed Stadium, Abu Dhabi", "Abu Dhabi"),
    "sheikh zayed stadium, abu dhabi": ("Sheikh Zayed Stadium, Abu Dhabi", "Abu Dhabi"),
    "zayed cricket stadium, abu dhabi": ("Sheikh Zayed Stadium, Abu Dhabi", "Abu Dhabi"),
    "kingsmead": ("Kingsmead, Durban", "Durban"),
    "kingsmead, durban": ("Kingsmead, Durban", "Durban"),
    "newlands": ("Newlands, Cape Town", "Cape Town"),
    "newlands, cape town": ("Newlands, Cape Town", "Cape Town"),
    "supersport park": ("SuperSport Park, Centurion", "Centurion"),
    "supersport park, centurion": ("SuperSport Park, Centurion", "Centurion"),
    "st george's park": ("St George's Park, Port Elizabeth", "Port Elizabeth"),
    "st george's park, port elizabeth": ("St George's Park, Port Elizabeth", "Port Elizabeth"),
    "buffalo park": ("Buffalo Park, East London", "East London"),
    "buffalo park, east london": ("Buffalo Park, East London", "East London"),
    "new wanderers stadium": ("Wanderers Stadium, Johannesburg", "Johannesburg"),
    "wanderers stadium, johannesburg": ("Wanderers Stadium, Johannesburg", "Johannesburg"),
    "de beers diamond oval": ("Diamond Oval, Kimberley", "Kimberley"),
    "diamond oval, kimberley": ("Diamond Oval, Kimberley", "Kimberley"),
    "outsurance oval": ("Mangaung Oval, Bloemfontein", "Bloemfontein"),
    "mangaung oval, bloemfontein": ("Mangaung Oval, Bloemfontein", "Bloemfontein"),
}

CANONICAL_CITY_MAP: dict[str, str] = {
    "bangalore": "Bengaluru",
    "bengaluru": "Bengaluru",
    "mullanpur": "New Chandigarh",
}


def canonical_venue(raw: str | None) -> str:
    if not raw:
        return ""
    key = " ".join(raw.strip().lower().split())
    hit = CANONICAL_VENUE_MAP.get(key)
    return hit[0] if hit else raw.strip()


def canonical_city(raw_city: str | None, raw_venue: str | None = None) -> str | None:
    if raw_venue:
        hit = CANONICAL_VENUE_MAP.get(" ".join(raw_venue.strip().lower().split()))
        if hit:
            return hit[1]
    if not raw_city:
        return None
    cleaned = raw_city.strip()
    return CANONICAL_CITY_MAP.get(cleaned.lower(), cleaned)


def format_overs(legal_balls: int) -> str:
    """Convert completed legal balls to cricket notation (e.g. 114 -> '19.0', 115 -> '19.1')."""
    overs, balls = divmod(max(0, legal_balls), 6)
    return f"{overs}.{balls}"


def format_ball_label(
    runs_off_bat: int,
    wides: int,
    noballs: int,
    byes: int,
    legbyes: int,
    is_wicket_lost: bool,
) -> str:
    """Return compact scorecard label for a single delivery row."""
    if is_wicket_lost:
        return "W"
    if wides > 0:
        return "Wd" if wides == 1 else f"{wides}Wd"
    if noballs > 0:
        return "Nb" if runs_off_bat == 0 else f"Nb+{runs_off_bat}"
    if byes > 0:
        return f"{byes}b"
    if legbyes > 0:
        return f"{legbyes}lb"
    return str(runs_off_bat)


@dataclass
class IPLArchive:
    """Read-only in-memory IPL archive built strictly from local CSV files."""

    data_dir: Path
    matches: pl.DataFrame
    deliveries: pl.DataFrame
    match_players: pl.DataFrame
    chase_snapshots: pl.DataFrame
    rosters: dict[int, list[str]]
    player_first_date: dict[str, str]
    all_players: list[str]
    match_info_cache: dict[int, MatchInfo]
    _innings_cache: dict[tuple[int, int], list[DeliveryRow]]

    def list_matches(self, match_ids: list[int] | None = None) -> list[MatchInfo]:
        """List replay-safe match metadata (no winners, results, or player of match)."""
        df = self.matches
        if match_ids is not None:
            df = df.filter(pl.col("match_id").is_in(match_ids))
        ids = df.sort(["date", "match_id"], descending=[True, True])["match_id"].to_list()
        return [info for mid in ids if (info := self.get_match_info(mid)) is not None]

    def get_match_info(self, match_id: int) -> MatchInfo | None:
        if match_id in self.match_info_cache:
            return self.match_info_cache[match_id]

        row = self.matches.filter(pl.col("match_id") == match_id)
        if row.is_empty():
            return None
        meta = row.row(0, named=True)

        inn1 = self.deliveries.filter(
            (pl.col("match_id") == match_id) & (pl.col("innings") == 1)
        )
        inn2 = self.deliveries.filter(
            (pl.col("match_id") == match_id) & (pl.col("innings") == 2)
        )
        if inn1.is_empty() or inn2.is_empty():
            return None

        info = MatchInfo(
            match_id=int(meta["match_id"]),
            season=str(meta["season"]),
            date=str(meta["date"]),
            match_number=str(meta["match_number"]) if meta["match_number"] is not None else None,
            venue=str(meta["venue"]),
            city=str(meta["city"]) if meta["city"] is not None else None,
            team1=str(meta["team1"]),
            team2=str(meta["team2"]),
            toss_winner=str(meta["toss_winner"]) if meta["toss_winner"] is not None else None,
            toss_decision=str(meta["toss_decision"]) if meta["toss_decision"] is not None else None,
            method=str(meta["method"]) if meta["method"] is not None else None,
            first_innings_total=int(inn1["total_runs"].sum()),
            first_innings_team=str(inn1["batting_team"][0]),
            second_innings_team=str(inn2["batting_team"][0]),
            second_innings_deliveries=int(inn2.height),
        )
        self.match_info_cache[match_id] = info
        return info

    def get_match_outcome_record(self, match_id: int) -> dict[str, object] | None:
        """Internal historical lookup — callers MUST enforce date < replay_date."""
        row = self.matches.filter(pl.col("match_id") == match_id)
        if row.is_empty():
            return None
        return row.row(0, named=True)

    def get_innings_deliveries(self, match_id: int, innings: int = 2) -> list[DeliveryRow]:
        key = (match_id, innings)
        if key in self._innings_cache:
            return self._innings_cache[key]

        df = self.deliveries.filter(
            (pl.col("match_id") == match_id) & (pl.col("innings") == innings)
        ).sort(["over", "ball_in_over"])

        rows: list[DeliveryRow] = []
        legal_count = 0
        for idx, rec in enumerate(df.iter_rows(named=True), start=1):
            is_legal = bool(rec["is_legal"])
            if is_legal:
                legal_count += 1
            is_wicket_lost = bool(rec["is_wicket_lost"])
            rows.append(
                DeliveryRow(
                    index=idx,
                    over_number=int(rec["over"]),
                    ball_in_over=int(rec["ball_in_over"]),
                    legal_ball_number=legal_count,
                    overs_notation=format_overs(legal_count),
                    batter=str(rec["batter"]),
                    non_striker=str(rec["non_striker"]),
                    bowler=str(rec["bowler"]),
                    runs_off_bat=int(rec["runs_off_bat"]),
                    extras=int(rec["extras"]),
                    total_runs=int(rec["total_runs"]),
                    wides=int(rec["wides"]),
                    noballs=int(rec["noballs"]),
                    byes=int(rec["byes"]),
                    legbyes=int(rec["legbyes"]),
                    penalty=int(rec["penalty"]),
                    is_legal=is_legal,
                    is_wicket=bool(rec["is_wicket"] == 1),
                    is_wicket_lost=is_wicket_lost,
                    is_bowler_wicket=bool(rec["is_bowler_wicket"]),
                    wicket_type=str(rec["wicket_type"]) if rec["wicket_type"] is not None else None,
                    player_dismissed=(
                        str(rec["player_dismissed"])
                        if rec["player_dismissed"] is not None
                        else None
                    ),
                    label=format_ball_label(
                        int(rec["runs_off_bat"]),
                        int(rec["wides"]),
                        int(rec["noballs"]),
                        int(rec["byes"]),
                        int(rec["legbyes"]),
                        is_wicket_lost,
                    ),
                )
            )
        self._innings_cache[key] = rows
        return rows


def load_archive(data_dir: str | Path | None = None) -> IPLArchive:
    """Load and normalize the three Cricsheet CSV files from local disk."""
    resolved = Path(data_dir or os.environ.get("THIRD_MIC_DATA_DIR") or DEFAULT_DATA_DIR)
    required = ("matches.csv", "deliveries.csv", "match_players.csv")
    missing = [name for name in required if not (resolved / name).is_file()]
    if missing:
        raise FileNotFoundError(
            f"Missing IPL CSV file(s) in {resolved}: {', '.join(missing)}. "
            "Place deliveries.csv, matches.csv, and match_players.csv under data/ "
            "or set THIRD_MIC_DATA_DIR."
        )

    matches_raw = pl.read_csv(
        resolved / "matches.csv",
        schema_overrides={"season": pl.Utf8, "match_number": pl.Utf8},
    ).unique(subset=["match_id"], keep="first")

    venue_lookup = {
        raw: vals[0] for raw, vals in CANONICAL_VENUE_MAP.items()
    }
    city_from_venue = {
        raw: vals[1] for raw, vals in CANONICAL_VENUE_MAP.items()
    }
    matches = matches_raw.with_columns(
        [
            pl.col("venue").map_elements(canonical_venue, return_dtype=pl.Utf8).alias("venue_canonical"),
            pl.struct(["city", "venue"])
            .map_elements(
                lambda s: canonical_city(s["city"], s["venue"]),
                return_dtype=pl.Utf8,
            )
            .alias("city_canonical"),
            pl.col("date").str.slice(0, 4).cast(pl.Int64).alias("season_year"),
        ]
    )
    match_norm_cols = matches.select(["match_id", "venue_canonical", "city_canonical", "season_year"])

    deliveries = (
        pl.read_csv(
            resolved / "deliveries.csv",
            schema_overrides={"season": pl.Utf8},
        )
        .unique(maintain_order=True)
        .sort(["match_id", "innings", "over", "ball_in_over"])
        .join(match_norm_cols, on="match_id", how="left")
        .with_columns(
            [
                pl.when(pl.col("venue_canonical").is_not_null())
                .then(pl.col("venue_canonical"))
                .otherwise(pl.col("venue").map_elements(lambda v: venue_lookup.get(" ".join(v.strip().lower().split()), v.strip()) if v else "", return_dtype=pl.Utf8))
                .alias("venue_canonical"),
                pl.when(pl.col("city_canonical").is_not_null())
                .then(pl.col("city_canonical"))
                .otherwise(pl.col("venue").map_elements(lambda v: city_from_venue.get(" ".join(v.strip().lower().split())) if v else None, return_dtype=pl.Utf8))
                .alias("city_canonical"),
                pl.when(pl.col("season_year").is_not_null())
                .then(pl.col("season_year"))
                .otherwise(pl.col("date").str.slice(0, 4).cast(pl.Int64))
                .alias("season_year"),
                ((pl.col("wides") == 0) & (pl.col("noballs") == 0)).alias("is_legal"),
                (pl.col("wides") == 0).alias("is_batter_ball"),
                (
                    (pl.col("is_wicket") == 1)
                    & (pl.col("wicket_type").fill_null("") != "retired hurt")
                ).alias("is_wicket_lost"),
                (
                    (pl.col("is_wicket") == 1)
                    & ~pl.col("wicket_type").fill_null("").is_in(NON_BOWLER_WICKETS)
                ).alias("is_bowler_wicket"),
                (pl.col("runs_off_bat") + pl.col("wides") + pl.col("noballs")).alias(
                    "bowler_runs"
                ),
            ]
        )
        .with_columns(
            (pl.col("is_legal") & (pl.col("total_runs") == 0)).alias("is_dot_ball")
        )
    )

    match_players = pl.read_csv(resolved / "match_players.csv").unique(maintain_order=True)

    # Roster map per match for contextual name resolution
    rosters: dict[int, list[str]] = {}
    for mid, grp in match_players.group_by("match_id", maintain_order=False):
        key = int(mid[0])
        rosters[key] = sorted(grp["player"].drop_nulls().unique().to_list())

    # Earliest observed match date per player (prevents leaking future players)
    batters = deliveries.select([pl.col("batter").alias("player"), "date"])
    bowlers = deliveries.select([pl.col("bowler").alias("player"), "date"])
    non_strikers = deliveries.select([pl.col("non_striker").alias("player"), "date"])
    earliest = (
        pl.concat([batters, bowlers, non_strikers])
        .group_by("player")
        .agg(pl.col("date").min().alias("first_date"))
    )
    player_first_date = {
        str(p): str(dt) for p, dt in earliest.iter_rows() if p is not None and dt is not None
    }
    all_players = sorted(
        set(player_first_date.keys())
        | set(match_players["player"].drop_nulls().unique().to_list())
    )

    # Precompute standard 120-ball second-innings legal-ball chase snapshots.
    inn1_summary = (
        deliveries.filter(pl.col("innings") == 1)
        .group_by("match_id")
        .agg(
            [
                pl.col("total_runs").sum().alias("inn1_runs"),
                pl.col("is_legal").sum().alias("first_legal"),
                pl.col("is_wicket_lost").sum().alias("inn1_wickets"),
            ]
        )
    )

    match_meta = matches.select(
        ["match_id", "date", "venue", "winner", "result", "method"]
    ).with_columns(pl.col("date").str.slice(0, 4).cast(pl.Int64).alias("year"))

    # Restrict the index to standard chases whose endpoints can be reconciled.
    # A shortened game can reach over 20 without having 120 legal balls.
    chases = (
        deliveries.filter(pl.col("innings") == 2)
        .join(match_meta, on="match_id", how="inner", suffix="_match")
        .join(inn1_summary, on="match_id", how="inner")
        .filter(
            pl.col("method").is_null()
            & (pl.col("result").fill_null("").str.to_lowercase() != "no result")
            & (pl.col("first_legal") <= STANDARD_INNINGS_BALLS)
            & ((pl.col("first_legal") == STANDARD_INNINGS_BALLS) | (pl.col("inn1_wickets") == 10))
        )
        .sort(["match_id", "over", "ball_in_over"])
        .with_columns(
            [
                (pl.col("inn1_runs") + 1).alias("target"),
                pl.col("is_legal").sum().over("match_id").alias("final_legal"),
                pl.col("is_wicket_lost").sum().over("match_id").alias("final_wickets"),
                pl.col("total_runs").sum().over("match_id").alias("final_runs"),
                pl.col("over").shift(-1).over("match_id").is_not_null().alias("still_playing"),
                pl.col("total_runs").cum_sum().over("match_id").alias("cum_runs"),
                pl.col("is_legal").cast(pl.Int64).cum_sum().over("match_id").alias("cum_legal"),
            ]
        )
        .with_columns(
            [
                (pl.col("target") - pl.col("cum_runs")).alias("runs_needed"),
                (STANDARD_INNINGS_BALLS - pl.col("cum_legal")).alias("balls_left"),
                (pl.col("result").fill_null("").str.to_lowercase() == "tie").alias("is_tie"),
            ]
        )
        .with_columns(
            (
                (pl.col("winner") == pl.col("batting_team")) & ~pl.col("is_tie")
            )
            .fill_null(False)
            .alias("chase_won")
        )
        .filter(
            (pl.col("final_legal") <= STANDARD_INNINGS_BALLS)
            & ((pl.col("final_runs") >= pl.col("target")) == pl.col("chase_won"))
            & (pl.col("chase_won") | (pl.col("final_legal") == STANDARD_INNINGS_BALLS)
               | (pl.col("final_wickets") == 10))
        )
    )
    # Include the initial target, before any opening extras. Never index an
    # already completed chase at the ball on which the last wicket fell.
    chase_snapshots = (
        pl.concat([
            chases.unique(subset=["match_id"], keep="first").with_columns(
                pl.lit(0, dtype=chases.schema["cum_runs"]).alias("cum_runs"),
                pl.lit(0, dtype=pl.Int64).alias("cum_legal"),
                pl.col("target").alias("runs_needed"),
                pl.lit(STANDARD_INNINGS_BALLS, dtype=pl.Int64).alias("balls_left"),
            ),
            chases.filter(
            pl.col("is_legal") & pl.col("still_playing")
            & (pl.col("runs_needed") > 0)
            & (pl.col("balls_left") > 0)
            ),
        ])
        .select(
            [
                "match_id",
                "date",
                "year",
                "venue",
                "batting_team",
                "bowling_team",
                "target",
                "cum_runs",
                "cum_legal",
                "runs_needed",
                "balls_left",
                "chase_won",
                "is_tie",
                "result",
            ]
        )
        .unique(subset=["match_id", "runs_needed", "balls_left"], keep="first")
        .sort(["date", "match_id"])
    )

    return IPLArchive(
        data_dir=resolved,
        matches=matches,
        deliveries=deliveries,
        match_players=match_players,
        chase_snapshots=chase_snapshots,
        rosters=rosters,
        player_first_date=player_first_date,
        all_players=all_players,
        match_info_cache={},
        _innings_cache={},
    )
