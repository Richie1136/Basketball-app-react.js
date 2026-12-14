import json 
import os 
from pathlib import Path

from dotenv import load_dotenv
from vercel.blob import sync as blob 

load_dotenv(Path(__file__).with_name(".env"))

if __name__ == "__main__":
    if not os.getenv("BLOB_READ_WRITE_TOKEN"):
        raise ValueError("Missing BLOB_READ_WRITE_TOKEN")
    
    season = "2027"
    cache_path = (
        Path(__file__).parent 
        / "cache"
        / f"recent_results_{season}.json"
    )

    # Read the existing cache without changing its original save timestamp.

    content = cache_path.read_bytes()
    cached = json.loads(content)

    if not isinstance(cached.get("data"), dict) or len(cached['data']) != 30:
        raise ValueError("Expected recent results for 30 teams")
    
    # Store the JSON privately at a predictable path.

    uploaded = blob.put_blob(
        f"recent_results_{season}.json",
        content,
        access="private",
        content_type="application/json",
        add_random_suffix=False,
        allow_overwrite=True,
        cache_control_max_age=60
    )

    print("UPLOADED:", uploaded.pathname)