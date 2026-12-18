from flask import Flask, jsonify, request
from flask_cors import CORS
from nba_api.stats.static import players
from nba_api.stats.endpoints import playercareerstats, commonallplayers
import time
import unicodedata
import os
import json
import requests
from bs4 import BeautifulSoup, Comment
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
from dotenv import load_dotenv
from vercel.blob import sync as blob
from vercel.blob import BlobError

load_dotenv(Path(__file__).with_name(".env"))

app = Flask(__name__)
CORS(app)

@app.route("/")
def home():
    return {
        "message": "NBA Basketball Stats API is running"
    }

# Reuse saved player stats for one hour before fetching an updated response.

CACHE_TTL_SECONDS = 60 * 60

# Serverless deployments use temporary writable storage; this cache is disposable.
if os.environ.get("VERCEL"):
    CACHE_DIR = "/tmp/cache"
else:
    CACHE_DIR = "cache"


os.makedirs(CACHE_DIR, exist_ok=True)

API_KEY = os.getenv('VITE_APP_API_KEY')



def normalize_name(value):
    normalized = unicodedata.normalize("NFKD", value or "")
    without_accents = "".join(
        character for character in normalized if not unicodedata.combining(character)
    )
    return " ".join(without_accents.lower().split())

def cache_file_path(key):
    safe_key = normalize_name(key).replace(" ", "_").replace(".", "")
    return os.path.join(CACHE_DIR, f"{safe_key}.json")

def get_file_cache(key):
    path = cache_file_path(key)
    # A missing file means this player needs a fresh fetch.
    if not os.path.exists(path):
        return None
    
    # Measure the file's age using its last modification time.
    cache_age = time.time() - os.path.getmtime(path)
    
    # Return None so the route fetches new stats when the cache expires.
    if cache_age >= CACHE_TTL_SECONDS:
        print("FILE CACHE EXPIRED:", key, flush=True)
        return None
    
    # Return the saved response while it is still within the cache lifetime.
    with open(path, "r") as file:
        return json.load(file)
        
def save_file_cache(key, data):
    path = cache_file_path(key)
    # Writing fresh stats also resets the file's modification time.
    with open(path, "w") as file:
        json.dump(data, file)

def get_player_id(first_name, last_name, allow_network_lookup=True):
    normalized_first_name = normalize_name(first_name)
    normalized_last_name = normalize_name(last_name)
    normalized_full_name = f"{normalized_first_name} {normalized_last_name}"

    # Try the bundled player list first to avoid a network request for known names.
    all_players = players.get_players()
    static_matches = [
        player
        for player in all_players
            if normalize_name(player["full_name"]) == normalized_full_name

    ]
    if static_matches:
        active_player = next(
        (player for player in static_matches if player["is_active"]),
        static_matches[0]
    )
        return active_player["id"]
    # Skip the network lookup on Vercel or when the caller disables it.
    if os.environ.get("VERCEL") or not allow_network_lookup:
        return None
    
    # For names absent from the bundled list, try the current-season NBA roster.
    # NBA endpoints use a start/end label rather than the frontend's ending year.
    today = datetime.now(ZoneInfo("America/New_York"))

    start_year = today.year if today.month >= 10 else today.year - 1

    current_season = f"{start_year}-{str(start_year + 1)[-2:]}"
    season_players = commonallplayers.CommonAllPlayers(
        is_only_current_season=1,
        season=current_season,
        timeout=5
    ).get_data_frames()[0]

    for _, row in season_players.iterrows():
        display_name = row.get("DISPLAY_FIRST_LAST", "")
        if normalize_name(display_name) == normalized_full_name:
            return int(row["PERSON_ID"])

    return None

@app.route('/api/player_stats', methods=['GET'])
def get_player_stats():
    first_name = request.args.get('firstName', "").strip()
    last_name = request.args.get('lastName', "").strip()
    bbref_id = request.args.get("bbrefId", "").strip()


    if not first_name or not last_name:
        return jsonify({"error": "Missing firstName or lastName"}), 400

    # Reconcile SportsData player names with the names used by the stats providers.
    if first_name == 'Ron' and last_name == 'Holland II':
        first_name = 'Ronald'
    if first_name == 'L.J.' and last_name == 'Cryer':
        first_name = 'LJ'
    if first_name == 'Bronny' and last_name == 'James Jr.':
        last_name = 'James'
    if first_name == 'Alperen' and last_name == 'Sengün':
        last_name = 'Sengun'
    if first_name == 'Yanic Konan' and last_name == 'Niederhauser':
        last_name = 'Niederhäuser'
    if first_name == 'GG' and last_name == 'Jackson II':
        last_name = 'Jackson'
    if first_name == 'David' and last_name == 'Jones-Garcia':
        last_name = 'Jones Garcia'
    if first_name == 'Alexandre' and last_name == 'Sarr':
        first_name = 'Alex'

    key = f"{first_name} {last_name}"

    # Check the file cache and fetch fresh stats if it has expired.
    file_cached = get_file_cache(key)

    if file_cached is not None:
        print("FILE CACHE HIT:", key, flush=True)
        return jsonify(file_cached)
    
    # Missing or expired cached data continues to the fetch logic below.
    print("FETCHING FRESH STATS:", key, flush=True)

    retries = 1
    retry_delay = 1

    for attempt in range(retries):
        
        try:
            # Use Basketball Reference directly when its player ID is supplied.
            if bbref_id:
                raise RuntimeError("Using Basketball Reference directly") 
            # Avoid NBA requests on Vercel when no Basketball Reference ID is supplied.
            if os.environ.get("VERCEL"):
                raise RuntimeError("Skipping NBA API on Vercel")
            
            # Lookup failures also continue to the fallback
            player_id = get_player_id(first_name, last_name, allow_network_lookup=not bool(bbref_id))
            if not player_id:
                raise ValueError("NBA player ID not found")
            career = playercareerstats.PlayerCareerStats(
                player_id=player_id,
                timeout=3
                )
            data = career.get_data_frames()
            if not data or len(data) == 0:
                return jsonify({"error": "No stats found"}), 404

            stats = data[0].to_dict(orient='records')
            print("STATS", stats)

            if not stats:
                print("No NBA career stats returned for:", key)
                raise ValueError("NBA career stats unavailable")

            # Cache only nonempty successful responses so failures can be retried.

            save_file_cache(key, stats)

            print("Fetched + cached:", key)
            return jsonify(stats)
        except Exception as nba_error:
            print("Using Basketball Reference", repr(nba_error))
            try:
                if not bbref_id:
                    raise ValueError("Missing Basketball Reference ID")
                lastNameFirstLetter = bbref_id[0]
                bbref_url = f"https://www.basketball-reference.com/players/{lastNameFirstLetter}/{bbref_id}.html"
                response = requests.get(bbref_url, timeout=10)

                response.raise_for_status()
                soup = BeautifulSoup(response.text, "html.parser")
                per_game_table = soup.find("table", id="per_game_stats")
                if not per_game_table:
                    raise ValueError("Per game stats table not found")
                
                table_body = per_game_table.find("tbody")
                if not table_body:
                    raise ValueError("Per game stats table body not found")
                rows = table_body.find_all("tr")

                season_stats = []

                for row in rows:
                    season = {}
                    cells = row.find_all(["th", "td"])

                    for cell in cells:
                        data_stat = cell.get("data-stat")

                        if data_stat:
                            season[data_stat] = cell.get_text(strip=True)
                    if season:
                        season_stats.append(season)

                # Preserve provider field names; the frontend normalizes the response.
                response_data = {
                    "message": "Basketball Reference fallback succeeded",
                    "bbrefId": bbref_id,
                    "status": response.status_code,
                    "seasonStats": season_stats
                }
                save_file_cache(key, response_data)
                return jsonify(response_data), 200
            except Exception as error:
                print(f"Player stats error (attempt {attempt + 1}):", 
                  repr(error))
            if attempt < retries - 1:
                time.sleep(retry_delay)
            else:
                return jsonify({
                    "error": "NBA stats request timed out"
                }), 504
            

@app.route('/api/player_info', methods=['GET'])
def get_player_info():
        player_id = request.args.get('playerId', "").strip()
        if not player_id:
            return jsonify({"error": "No Player ID found"}), 400
        player_info_url = f"https://api.sportsdata.io/v3/nba/scores/json/Player/{player_id}?key={API_KEY}"
        response = requests.get(player_info_url, timeout=10)
        return jsonify(response.json())

@app.route('/api/team_roster', methods=['GET'])
def get_team_roster():
    team = request.args.get('team', "").strip()
    if not team:
        return jsonify({"error": "No Team Found"}), 400
    team_abbr_url = f"https://api.sportsdata.io/v3/nba/scores/json/Players/{team}?key={API_KEY}"
    response = requests.get(team_abbr_url, timeout=10)
    return jsonify(response.json())

STANDINGS_CACHE_TTL_SECONDS = 24 * 60 * 60

def load_standings_cache(season):
    path = Path(CACHE_DIR) / f"standings_{season}.json"

    if not path.exists():
        return None
    
    try:
        with path.open() as file:
            cached = json.load(file)

        # Ignore files that don't have the expected cache format.

        if (
            not isinstance(cached, dict)
            or not isinstance(cached.get("data"), list)
            or not isinstance(cached.get("saved_at"), (int, float))
        ):
            return None
        
        return cached
    
    except (OSError, ValueError):
        return None
    
def save_standings_cache(season, data):
    path = Path(CACHE_DIR) / f"standings_{season}.json"

    # Store the response and when it was successfully fetched.

    cached = {
        "saved_at": time.time(),
        "data": data
    }

    with path.open("w") as file:
        json.dump(cached, file)


def load_recent_results_cache(season):
    # Read this season's saved Last 10 and streak data.

    try:
        if os.getenv("VERCEL"):
            # Deployed requests read from persistent private Blob storage.
            result = blob.get_blob(f"recent_results_{season}.json", access="private")
            cached = json.loads(result.body)

        else:
           # Local development continues using the file on the mac.

            path = Path(CACHE_DIR) / f"recent_results_{season}.json"

            with path.open() as file:
                cached = json.load(file)

        # Validate the structure before passing it to the merge function.

        if ( 
            not isinstance(cached, dict)
            or not isinstance(cached.get("data"), dict)
            or not isinstance(cached.get("saved_at"), (int, float))
        ):

            
            return None
       
        return cached

    except BlobError:
        # Keep basic standings available if Blob cannot be read.

        app.logger.warning("Could not load recent results from Blob for %s", season)

        return None 


    
    except (OSError, ValueError):
        return None
    

def save_recent_results_cache(season, results_by_team, standings):
    path = Path(CACHE_DIR) / f"recent_results_{season}.json"

    # Save standings and recent results from the same refresh.
    cached = {
        "saved_at": time.time(),
        "data": results_by_team,
        "standings": standings
    }

    # Write a temporary file to avoid exposing partially written JSON.

    temporary_path = path.with_suffix(".tmp")

    with temporary_path.open("w") as file:
        json.dump(cached, file)

    # Replace the previous cache once writing finishes.
    temporary_path.replace(path)

def fetch_reference_standings(season):
    abbreviation_map = {
        "BRK": "BKN",
        "GSW": "GS",
        "NOP": "NO",
        "NYK": "NY",
        "PHO": "PHO",
        "SAS": "SA",
        "CHO": "CHA"
    }

    # Use Basketball Reference's team abbreviations here.

    division_groups = {
        "A": ['BOS', "BRK", "NYK", "PHI", "TOR"],
        "C": ['CHI', "CLE", "DET", "IND", "MIL"],
        "SE": ['ATL', "CHO", "MIA", "ORL", "WAS"],
        "NW": ['DEN', "MIN", "OKC", "POR", "UTA"],
        "P": ['GSW', "LAC", "LAL", "PHO", "SAC"],
        "SW": ['DAL', "HOU", "MEM", "NOP", "SAS"]
    }

    division_by_team = {
        team: division
        for division, teams in division_groups.items()
        for team in teams
    }

    url = (
        "https://www.basketball-reference.com"
        f"/leagues/NBA_{season}_standings.html"
    )

    response = requests.get(url, timeout=10)
    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")

    # Look for the expanded table directly or inside HTML comments.

    expanded_table = soup.find("table", id="expanded_standings")

    if expanded_table is None:
        for comment in soup.find_all(string=lambda text: isinstance(text, Comment)):
            if "expanded_standings" not in comment:
                continue

            comment_soup = BeautifulSoup(str(comment), "html.parser")
            expanded_table = comment_soup.find("table", id="expanded_standings")

            if expanded_table is not None:
                break 

    if expanded_table is None:
        raise ValueError("Missing expanded standings table")
    
    # Index home/road records by Basketball Reference abbreviation.

    records_by_team = {}

    for row in expanded_table.select("tbody tr"):
        team_cell = row.find(attrs={"data-stat": "team_name"})
        team_link = team_cell.find("a") if team_cell else None

        if team_link is None:
            continue

        reference_key = team_link['href'].split("/")[2]

        row_data = {
            cell['data-stat']: cell.get_text(strip=True)
            for cell in row.find_all(["th", "td"])
            if cell.get("data-stat")
        }

        print(reference_key, row_data, flush=True)

        home_wins, home_losses = map(int, row_data['Home'].split("-"))
        away_wins, away_losses = map(int, row_data['Road'].split("-"))
        east_wins, east_losses = map(int, row_data['E'].split("-"))
        west_wins, west_losses = map(int, row_data['W'].split("-"))

        division_code = division_by_team[reference_key]
        division_wins, division_losses = map(int, row_data[division_code].split("-"))

        records_by_team[reference_key] = {
            "HomeWins": home_wins,
            "HomeLosses": home_losses,
            "AwayWins": away_wins,
            "AwayLosses": away_losses,
            "EastWins": east_wins,
            "EastLosses": east_losses,
            "WestWins": west_wins,
            "WestLosses": west_losses,
            "DivisionWins": division_wins,
            "DivisionLosses": division_losses
        }

    standings = []

    for table_id, conference in [
        ("confs_standings_E", "Eastern"),
        ("confs_standings_W", "Western")
    ]:
        table = soup.find("table", id=table_id)

        if table is None:
            raise ValueError(f"Missing standings table: {table_id}")
        
        for row in table.select("tbody tr"):
            team_cell = row.find(attrs={"data-stat": "team_name"})
            team_link = team_cell.find("a") if team_cell else None

            # Skip rows that don't represent a team.

            if team_link is None:
                continue

            fields = {
                cell.get("data-stat"): cell.get_text(strip=True)
                for cell in row.find_all(["th", "td"])
                if cell.get("data-stat")
            }

            # Example: /teams/BRK/2027.html - BRK -> BKN.
            reference_key = team_link['href'].split("/")[2]
            team_key = abbreviation_map.get(
                reference_key, reference_key
            )

            team_records = records_by_team[reference_key]
            conference_prefix = "East" if conference == "Eastern" else "West"

            standings.append({
                "Key": team_key,
                # The frontend displays City followed by Name.
                # Store the full team name in Name.
                "City": "",
                "Name": team_link.get_text(strip=True),
                "Conference": conference,
                "Wins": int(fields['wins']),
                "Losses": int(fields['losses']),
                "GamesBack": (
                    0 if fields["gb"] in ("—", "-", "")
                    else float(fields['gb'])
                ),
                "PointsPerGameFor": float(fields['pts_per_g']),
                "PointsPerGameAgainst": float(fields['opp_pts_per_g']),
                # Merge the matching team's home and road records.
                **team_records,
                # Use the record against this team's own conference.
                "ConferenceWins": team_records[f"{conference_prefix}Wins"],
                "ConferenceLosses": team_records[f"{conference_prefix}Losses"],
            })

        # Avoid saving incomplete standings to the cache.

    if len(standings) != 30:
        raise ValueError("Expected standings for 30 teams.")
        
    return standings

def merge_recent_results(season, standings, cached):

    if cached is None:
        return standings
    
    # Determine the current season using the ending year.

    today = datetime.now(ZoneInfo("America/New_York"))
    current_season = today.year + 1 if today.month >= 10 else today.year

    # Allow extra time for delayed scheduled refreshes.
    # Completed seasons do not need to expire.

    if int(season) >= current_season:
        cache_age = time.time() - cached['saved_at']

        if cache_age >= 48 * 60 * 60:
            return standings
        
    # Use standings saved during the same refresh as the recent results.
    # Fall back to the original standings if synchronized data is unavilable.

    cached_standings = cached.get("standings")

    if isinstance(cached_standings, list) and len(cached_standings) == 30:
        standings = cached_standings
    
    merged_standings = []

    for team in standings:
        # Copy the team to preserve the orginal standings data.
        updated_team = dict(team)
        # Find this team's saved results using its abbreviation.
        recent = cached['data'].get(team['Key'])

        if recent is not None:

            games_played = int(team['Wins']) + int(team['Losses'])

            # Combine results only when both sources cover the same game count.
            if recent.get("CompletedGames") == games_played:
                updated_team.update({
                    "LastTenWins": recent['LastTenWins'],
                    "LastTenLosses": recent['LastTenLosses'],
                    "StreakDescription": recent['StreakDescription']
                })
        # Kepp all teams, including those without saved recent results.
        merged_standings.append(updated_team)
    
    return merged_standings

@app.route('/api/standings', methods=['GET'])
def get_standings():
    season = request.args.get('season', "").strip()
    if not season:
        return jsonify({"error": "No Season Found"}), 400
    
    # Only accept a four-digit year before using it in a file path.
    if len(season) != 4 or not season.isascii() or not season.isdigit():
        return jsonify({"error": "Invalid season"}), 400
    # Local development can use sample data without spending API calls.
    use_sample_data = (
        os.getenv("USE_SAMPLE_STANDINGS", "").lower() == "true"
        and not os.getenv("VERCEL")
    ) 
    if use_sample_data:
        sample_path = (
             Path(__file__).parent
            / "sample_data"
            / f"standings_{season}.json"
        )
        if not sample_path.exists():
            return jsonify({"error": "Sample standings unavailable"}), 404
        with sample_path.open() as file:
            return jsonify(json.load(file)), 200
        
    # Retrieve standings and recent results from the same refresh.

    recent_cache = load_recent_results_cache(season)

    if recent_cache is not None:
        cached_standings = recent_cache.get("standings")

        # Determine the current season using the ending year.
         
        today = datetime.now(ZoneInfo("America/New_York"))
        current_season = today.year + 1 if today.month >= 10 else today.year

        cache_age = time.time() - recent_cache['saved_at']

        # Historical seasons do not expire.
        # Allow 48 hours for current season results.
         
        if (
            isinstance(cached_standings, list)
            and len(cached_standings) == 30
            and (
                int(season) < current_season
                or 0 <= cache_age < 48 * 60 * 60
            )
        ):
            print("SYNCHRONIZED CACHE HIT:", season, flush=True)
            return jsonify(
                merge_recent_results(season, cached_standings, recent_cache)
            ), 200 
        
    # Reuse this season's saved data while it is under 24 hours old

    cached = load_standings_cache(season)

    if cached is not None:
        cached_age = time.time() - cached['saved_at']

        if cached_age < STANDINGS_CACHE_TTL_SECONDS:
            print("STANDINGS CACHE HIT:", season, flush=True)
            return jsonify(merge_recent_results(season, cached['data'], recent_cache)), 200
    try:
        data = fetch_reference_standings(season)

        # Return fetched standings even if saving the cache fails.
        try:
            save_standings_cache(season, data)

        except OSError:
            app.logger.warning("Could not save standings cache for %s", season)
        return jsonify(merge_recent_results(season, data, recent_cache)), 200
    except requests.exceptions.Timeout:
        return jsonify({"error": "Standings request timed out"}), 504
    
    except requests.exceptions.HTTPError:
        return jsonify({"error": "The standings provider is temporarily unavailable"}), 502
    
    except requests.exceptions.RequestException:
        return jsonify({"error": "Unable to connect to the standings provider."}), 502
        
    except (ValueError, KeyError, IndexError, TypeError):
        return jsonify({"error": "Invalid standings response from provider."}), 502

@app.route('/api/teams', methods=['GET'])
def get_league_teams():
    league_url = f"https://api.sportsdata.io/v3/nba/scores/json/teams?key={API_KEY}"
    response = requests.get(league_url, timeout=10)
    return jsonify(response.json())

if __name__ == "__main__":
    app.run(debug=True, port=5001)