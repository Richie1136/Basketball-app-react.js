import requests
from bs4 import BeautifulSoup

def fetch_recent_results(reference_key, season):
    url = (
        "https://www.basketball-reference.com"
        f"/teams/{reference_key}/{season}_games.html"
    )

    response = requests.get(url, timeout=10)
    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")
    games_table = soup.find("table", id="games")

    if games_table is None:
        raise ValueError("Games table not found")

    completed_games = []

    for row in games_table.select("tbody tr"):
        result_cell = row.find(attrs={"data-stat": "game_result"})

        if result_cell is None:
            continue

        result = result_cell.get_text(strip=True)

        # Skip future games and rows without a completed result.
        if result not in ("W", "L"):
            continue

        date_cell = row.find(attrs={"data-stat": "date_game"})
        streak_cell = row.find(attrs={"data-stat": "game_streak"})

        if date_cell is None or not date_cell.get("csk"):
            raise ValueError("Completed game is missing its date")

        completed_games.append({
            "date": date_cell["csk"],
            "result": result,
            "streak": (
                streak_cell.get_text(strip=True)
                if streak_cell else ""
            ),
        })

    # Order completed games from oldest to newest.
    completed_games.sort(key=lambda game: game["date"])
    last_ten = completed_games[-10:]

    return {
        "CompletedGames": len(completed_games),
        "LastTenWins": sum(
            game["result"] == "W" for game in last_ten
        ),
        "LastTenLosses": sum(
            game["result"] == "L" for game in last_ten
        ),
        "StreakDescription": (
            completed_games[-1]["streak"].replace(" ", "")
            if completed_games else ""
        ),
    }