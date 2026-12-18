import requests
import time
import sys

from fetch_recent_results import fetch_recent_results
from server import fetch_reference_standings, save_recent_results_cache, load_recent_results_cache

# Basketball Reference abbreviations used in schedule URLs.

REFERENCE_TEAMS = [
    "ATL", "BOS", "BRK", "CHI", "CHO", "CLE",
    "DAL", "DEN", "DET", "GSW", "HOU", "IND",
    "LAC", "LAL", "MEM", "MIA", "MIL", "MIN",
    "NOP", "NYK", "OKC", "ORL", "PHI", "PHO",
    "POR", "SAC", "SAS", "TOR", "UTA", "WAS"
]

# Convert source abbreviations to the keys used by the standings.

APP_TEAM_KEYS = {
    "BRK": "BKN",
    "CHO": "CHA",
    "GSW": "GS",
    "NOP": "NO",
    "NYK": "NY",
    "SAS": "SA"
}

if __name__ == "__main__":
    season = "2027"
    results_by_team = {}

    # Resue a complete cache during local development.
    force_refresh = "--force" in sys.argv
    cached = load_recent_results_cache(season)

    if (
        not force_refresh
        and cached is not None
        and isinstance(cached.get("standings"), list)
        and len(cached['standings']) == 30
        and len(cached['data']) == 30
        and 0 <= time.time() - cached['saved_at'] < 24 * 60 * 60
    ):
        print("USING CACHED RESULTS")
        print("RECENT RESULTS SAVED:", len(cached['data']))
        print("STANDINGS SAVED:", len(cached['standings']))
        sys.exit(0)

    try:
        # Fetch standings before retrieving individual team schedules.
        standings = fetch_reference_standings(season)

        # Store each team's total games played by team abbreviation.
        games_by_team = {
            team['Key']: team["Wins"] + team["Losses"]
            for team in standings
        }
        for reference_key in REFERENCE_TEAMS:
            # Fetching using Basketball Reference's abbreviation.
            results = fetch_recent_results(reference_key, season)

            # Save using the abbreviation my app expects.

            app_key = APP_TEAM_KEYS.get(reference_key, reference_key)

            # Verify that standings and schedule data cover the same games.
            expected_games = games_by_team.get(app_key)
            completed_games = results.get("CompletedGames")

            if expected_games is None or completed_games != expected_games:
                raise ValueError(
                    f"Game count mismatch for {app_key}: "
                    f"standings={expected_games}, schedule={completed_games}"
                )
            results_by_team[app_key] = results

            print(f"Fetched {app_key}:", results)

            # Pause before requesting the next team's schedule.

            if reference_key != REFERENCE_TEAMS[-1]:
                time.sleep(4)

        # Save once, after every team has been fetched successfully.

        save_recent_results_cache(season, results_by_team, standings)

        # Read the saved file to verify the write succeeded.

        cached = load_recent_results_cache(season)
        print("RECENT RESULTS SAVED:", len(cached['data']))
        print("STANDINGS SAVED:", len(cached['standings']))

    except requests.exceptions.RequestException as error:
        print("A schedule request failed. Previous cache was kept:", error)
        sys.exit(1)

    except (OSError, ValueError) as error:
        print("Unable to refresh recent results:", error)
        sys.exit(1)