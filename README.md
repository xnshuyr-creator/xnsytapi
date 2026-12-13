# XNS YT API

**Developed by XNS | License by XNS**

A Python Flask API for searching and retrieving authorized media information and available audio/video streams using yt-dlp. Designed for integration with bots and remote applications.

- Repository: https://github.com/xnshuyr-creator/xnsytapi
- API: https://xnsapi.up.railway.app
- Health: https://xnsapi.up.railway.app/health

## 1. Features

- Audio and video search by query or supported video URL
- JSON responses
- API-key authentication using the `X-API-Key` header
- Railway Docker deployment
- Bot integration from VPS, local computers and cloud hosting
- Public health endpoint
- FFmpeg and Deno support through the Docker environment

## 2. Project structure

Expected structure for the Docker-based deployment:

```text
xnsytapi/
├── api.py
├── Dockerfile
├── requirements.txt
├── railway.json
└── README.md
```

Keep your existing working `api.py` and deployment files. This README does not replace them.

## 3. Railway deployment

1. Sign in at https://railway.com/.
2. Select **New Project → Deploy from GitHub repo**.
3. Connect GitHub and select `xnsytapi` (fork or use your authorized copy if needed).
4. Open the deployed service and select **Variables**.
5. Add the variables described below using **New Variable**.
6. Deploy the service. Railway should build the existing Dockerfile.
7. Under **Settings → Networking**, generate a public domain if one does not already exist.
8. Open `/health` on that domain to check the service.

Railway supplies `PORT` automatically. The application must listen on `0.0.0.0` and the assigned port.

## 4. Environment variables

| Variable name | Required | Purpose |
|---|---|---|
| `XNS_API_KEY` | Yes | Secret used to authenticate API requests |
| `YOUTUBE_COOKIES` | For the existing cookie-enabled configuration | Private authorized session data in the format expected by the existing code |
| `PORT` | Railway-managed | HTTP listening port |

`XNS_SESSION_SECRET` is not needed for the current header-only V5 configuration. It is only relevant if a browser-session login feature is implemented later.

### Create your own API key

Run this command in Termux, Windows CMD, PowerShell or a Linux terminal with Python installed:

```bash
python -c "import secrets; print(secrets.token_hex(32))"
```

On systems using `python3`:

```bash
python3 -c "import secrets; print(secrets.token_hex(32))"
```

This generates a random 64-character hexadecimal key. Copy the output privately.

In Railway → service → Variables → New Variable:

```text
Name:  XNS_API_KEY
Value: <your generated secret key>
```

Save and deploy. Use the same key in your bot's environment. You do not need to generate a new key for each request, restart or deployment. Rotate it if exposed or compromised.

### Configure YOUTUBE_COOKIES

If your existing deployment uses authorized YouTube session cookies, configure the variable privately in Railway:

```text
Name:  YOUTUBE_COOKIES
Value: <your authorized Netscape-format cookie data, as expected by api.py>
```

Use only session data you are authorized to use and only media you have permission to access. Cookies are sensitive credentials, not API keys. Never publish them in GitHub, README files, screenshots, logs or bot messages. If authentication is rejected, respect the provider's access restrictions. Cookies can expire or be revoked; successful extraction is not guaranteed.

## 5. API endpoints

Base URL: `https://xnsapi.up.railway.app`

| Method | Endpoint | Authentication |
|---|---|---|
| GET | `/` | Public |
| GET | `/health` | Public |
| GET | `/audio?query=32aan` | API key |
| GET | `/video?query=32aan` | API key |
| GET | `/stream?id=VIDEO_ID&type=audio` | API key |
| GET | `/stream?id=VIDEO_ID&type=video` | API key |

These routes describe the previously discussed V5 configuration. Exact response fields and supported formats depend on your deployed `api.py`.

## 6. Test using curl

Replace `YOUR_API_KEY` with your private key locally. Do not publish the resulting command.

### Health check

```bash
curl "https://xnsapi.up.railway.app/health"
```

### Audio search

```bash
curl -H "X-API-Key: YOUR_API_KEY" "https://xnsapi.up.railway.app/audio?query=32aan"
```

### Video search

```bash
curl -H "X-API-Key: YOUR_API_KEY" "https://xnsapi.up.railway.app/video?query=32aan"
```

### Save an authorized audio stream locally

Use the video ID returned by the API. The example filename does not specify a codec because the returned format may vary.

```bash
curl -L -H "X-API-Key: YOUR_API_KEY" "https://xnsapi.up.railway.app/stream?id=VIDEO_ID&type=audio" -o audio.media
```

## 7. Android / Termux

```bash
pkg update
pkg install python curl -y
```

Enter your key without displaying it on screen:

```bash
read -s -p "API Key: " XNS_KEY
printf '\n'
curl -H "X-API-Key: $XNS_KEY" "https://xnsapi.up.railway.app/audio?query=32aan"
```

When finished:

```bash
unset XNS_KEY
```

### Direct browser access

Open https://xnsapi.up.railway.app/health in Chrome to view service status. The current protected audio/video routes cannot be opened directly from the Chrome address bar with a custom authentication header. Use Termux or a trusted local HTTP client. Do not put the key into a URL. A browser-login feature would require a separate code update.

## 8. Python bot integration

Install the HTTP client:

```bash
pip install requests
```

Add `XNS_API_KEY` to the bot hosting environment with the same value as the API service. For local testing, set it in your shell privately. Example for Bash:

```bash
read -s -p "API Key: " XNS_API_KEY
export XNS_API_KEY
```

Example `bot_api.py`:

```python
import os
from urllib.parse import urljoin
import requests

BASE_URL = "https://xnsapi.up.railway.app"
HEADERS = {"X-API-Key": os.environ["XNS_API_KEY"]}


def search_media(query, media_type="audio"):
    if media_type not in ("audio", "video"):
        raise ValueError("Invalid media type")
    response = requests.get(
        f"{BASE_URL}/{media_type}",
        params={"query": query},
        headers=HEADERS,
        timeout=90,
    )
    response.raise_for_status()
    data = response.json()
    if data.get("ok") is False:
        raise RuntimeError(data.get("error", "API request failed"))
    return data


def download_stream(video_id, filename, media_type="audio"):
    if media_type not in ("audio", "video"):
        raise ValueError("Invalid media type")
    with requests.get(
        f"{BASE_URL}/stream",
        params={"id": video_id, "type": media_type},
        headers=HEADERS,
        stream=True,
        timeout=(15, 90),
    ) as response:
        response.raise_for_status()
        if "application/json" in response.headers.get("Content-Type", ""):
            raise RuntimeError("Expected media, received JSON")
        with open(filename, "wb") as output:
            for chunk in response.iter_content(65536):
                if chunk:
                    output.write(chunk)


if __name__ == "__main__":
    print(search_media("32aan"))
```

Your bot can call `search_media()` from a song command handler. If using a protected stream endpoint, send the authentication header again when retrieving media. Never forward your API key to an external media host or to bot users. Direct upstream stream URLs may expire.

## 9. Response and troubleshooting

A successful response may contain `ok`, title, video ID, duration, format information, and stream URLs. Field names vary by version. Inspect the actual JSON before integrating it with your bot.

| Problem | What to check |
|---|---|
| 401 / UNAUTHORIZED | Missing or incorrect `X-API-Key` header |
| 429 | Rate limit, if implemented, or upstream throttling; wait before retrying |
| 502 | Check Railway deployment logs and upstream availability |
| YOUTUBE_ACCESS_RESTRICTED | Provider authentication or access restrictions; do not assume extraction is available |
| FFmpeg or Deno missing | Confirm Dockerfile build and inspect `/health` |
| Browser cannot open audio route | Address bar cannot send the required custom header |
| Stream URL stops working | Upstream URL may have expired; request fresh metadata if authorized |

A healthy server does not necessarily mean media extraction is working. Test an authorized media request separately.

## 10. Security and usage

- Keep API keys and session credentials in private environment variables.
- Never commit `.env`, cookie files or secrets to GitHub.
- Rotate exposed API keys and update the bot configuration at the same time.
- Use HTTPS and reasonable request limits; avoid aggressive retries.
- Access only media you own or have permission to retrieve, consistent with applicable laws and provider terms.
- This is an independent project, not an official YouTube API.

Suggested `.gitignore` entries:

```gitignore
.env
.env.*
!.env.example
cookies.txt
*.cookies.txt
__pycache__/
*.pyc
```

## 11. Credits and license

**Project:** XNS YT API  
**Developer:** XNS  
**License by:** XNS  
**Copyright © 2026 XNS. All rights reserved.**

No permission to redistribute, modify or sublicense the project is granted by this README alone. Contact the project owner for licensing permission. Third-party dependencies retain their respective licenses.

---

**Designed & Developed by XNS**
