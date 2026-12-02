"""One-time OAuth consent helper for YouTube auto-upload.

Run once on your local computer:
  python src/auth_once.py --client-secret secrets/client_secret.json
Then copy the contents of secrets/token.json into GitHub Secret: YOUTUBE_TOKEN_JSON
"""

from __future__ import annotations

import argparse
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube",
    "https://www.googleapis.com/auth/youtube.force-ssl",
]
ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate YouTube OAuth token.json once.")
    parser.add_argument(
        "--client-secret",
        type=Path,
        default=ROOT / "secrets" / "client_secret.json",
        help="Path to downloaded OAuth client_secret.json from Google Cloud Console",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=ROOT / "secrets" / "token.json",
        help="Where to write token.json",
    )
    args = parser.parse_args()

    if not args.client_secret.exists():
        raise FileNotFoundError(
            f"{args.client_secret} not found. Download OAuth Desktop client JSON from Google Cloud Console first."
        )

    flow = InstalledAppFlow.from_client_secrets_file(str(args.client_secret), SCOPES)
    creds = flow.run_local_server(port=0, prompt="consent", access_type="offline")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(creds.to_json(), encoding="utf-8")

    print(f"\nSaved OAuth token to: {args.out}")
    print("Next step: Copy the entire contents of this file into GitHub Repository Secret 'YOUTUBE_TOKEN_JSON'.")
    print("Tip: Make sure your Google Cloud OAuth consent screen is set to 'Production' so the token does not expire in 7 days.")


if __name__ == "__main__":
    main()
