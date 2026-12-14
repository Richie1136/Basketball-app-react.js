import requests
import time
import sys

from fetch_recent_results import fetch_recent_results
from server import save_recent_results_cache, load_recent_results_cache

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

    try:
        for reference_key in REFERENCE_TEAMS:
            # Fetching using Basketball Reference's abbreviation.
            results = fetch_recent_results(reference_key, season)

            # Save using the abbreviation my app expects.

            app_key = APP_TEAM_KEYS.get(reference_key, reference_key)
            results_by_team[app_key] = results

            print(f"Fetched {app_key}:", results)

            # Pause before requesting the next team's schedule.

            if reference_key != REFERENCE_TEAMS[-1]:
                time.sleep(4)

        # Save once, after every team has been fetched successfully.

        save_recent_results_cache(season, results_by_team)

        # Read the saved file to verify the write succeeded.

        cached = load_recent_results_cache(season)
        print("TEAMS SAVED:", len(cached['data']))

    except requests.exceptions.RequestException as error:
        print("A schedule request failed. Previous cache was kept:", error)
        sys.exit(1)

    except (OSError, ValueError) as error:
        print("Unable to refresh recent results:", error)
        sys.exit(1)