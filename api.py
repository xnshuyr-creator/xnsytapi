
import os
import re
import time
import shutil
import logging
import threading

from urllib.parse import urlencode

import requests
import yt_dlp

from flask import (
    Flask,
    jsonify,
    request,
    Response,
    stream_with_context
)

app = Flask(__name__)

VERSION = "6.0"
BASE_URL = "https://xnsapi.up.railway.app"

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("XNS-V6")

CACHE = {}
CACHE_TTL = 120
CACHE_LIMIT = 100

LOCK = threading.RLock()
EXTRACT_LOCK = threading.Lock()

VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")


# ==========================
# CACHE SYSTEM
# ==========================

def cache_get(key):
    with LOCK:
        item = CACHE.get(key)

        if item:
            if time.monotonic() - item[0] < CACHE_TTL:
                return item[1]

            CACHE.pop(key, None)

    return None


def cache_set(key, data):
    with LOCK:
        if len(CACHE) >= CACHE_LIMIT:
            CACHE.pop(next(iter(CACHE)), None)

        CACHE[key] = (
            time.monotonic(),
            data
        )


# ==========================
# ERROR HANDLING
# ==========================

def classify_error(error):

    msg = str(error).lower()

    if "not a bot" in msg or "sign in" in msg:
        return "YOUTUBE_ACCESS_RESTRICTED", 502

    if "requested format" in msg:
        return "FORMAT_UNAVAILABLE", 502

    if "429" in msg:
        return "RATE_LIMITED", 429

    if "403" in msg:
        return "UPSTREAM_FORBIDDEN", 502

    if "timeout" in msg or "timed out" in msg:
        return "UPSTREAM_TIMEOUT", 504

    return "EXTRACTION_FAILED", 502


# ==========================
# QUERY PROCESSOR
# ==========================

def get_target(query):

    query = query.strip()

    if VIDEO_ID.fullmatch(query):
        return (
            "https://www.youtube.com/watch?v="
            + query
        )

    match = re.search(
        r"(?:v=|youtu\.be/|shorts/)"
        r"([A-Za-z0-9_-]{11})",
        query
    )

    if match:
        return (
            "https://www.youtube.com/watch?v="
            + match.group(1)
        )

    return "ytsearch1:" + query


# ==========================
# EXTRACTION ENGINE
# ==========================

def extract_media(query, audio=False):

    target = get_target(query)

    prefix = "audio:" if audio else "video:"
    key = prefix + target

    cached = cache_get(key)

    if cached:
        return cached

    with EXTRACT_LOCK:

        cached = cache_get(key)

        if cached:
            return cached

        options = {
            "quiet": True,
            "no_warnings": False,
            "noplaylist": True,
            "socket_timeout": 20,
            "retries": 0,
            "extractor_retries": 0,
            "cachedir": False,
            "skip_download": True,
            "format": (
                "bestaudio/best"
                if audio else
                "best[ext=mp4]/best"
            )
        }

        deno = shutil.which("deno")
        node = shutil.which("node")

        if deno:
            options["js_runtimes"] = {
                "deno": {"path": deno}
            }

        elif node:
            options["js_runtimes"] = {
                "node": {"path": node}
            }

        logger.info("Extracting media")

        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(
                target,
                download=False
            )

        if not info:
            raise RuntimeError("No result found")

        if "entries" in info:

            entries = [
                entry for entry in info["entries"]
                if entry
            ]

            if not entries:
                raise RuntimeError("No search results")

            info = entries[0]

        if not info.get("url"):
            raise RuntimeError("No playable format")

        cache_set(key, info)

        if info.get("id"):
            cache_set(
                prefix + get_target(info["id"]),
                info
            )

        return info


# ==========================
# HOME
# ==========================

@app.route("/")
def home():

    return jsonify({
        "ok": True,
        "name": "XNS YOUTUBE API",
        "developer": "XNS",
        "version": VERSION,
        "status": "ONLINE",
        "authentication_required": False,
        "endpoints": {
            "health": "/health",
            "video": "/video?query=32aan",
            "audio": "/audio?query=32aan",
            "stream": "/stream?id=VIDEO_ID"
        }
    })


# ==========================
# HEALTH CHECK
# ==========================

@app.route("/health")
def health():

    return jsonify({
        "ok": True,
        "version": VERSION,
        "status": "running",
        "public_access": True,
        "yt_dlp": yt_dlp.version.__version__,
        "deno": bool(shutil.which("deno")),
        "node": bool(shutil.which("node")),
        "ffmpeg": bool(shutil.which("ffmpeg")),
        "cache_entries": len(CACHE)
    })


# ==========================
# VIDEO / AUDIO API
# ==========================

def media_response(audio=False):

    query = (
        request.args.get("query")
        or request.args.get("q")
        or request.args.get("url")
        or ""
    ).strip()

    if not query or len(query) > 500:

        return jsonify({
            "ok": False,
            "error": "INVALID_QUERY"
        }), 400

    try:

        info = extract_media(query, audio)

        vid = info["id"]

        stream_url = (
            BASE_URL + "/stream?"
            + urlencode({
                "id": vid,
                "type": "audio" if audio else "video"
            })
        )

        return jsonify({
            "ok": True,
            "version": VERSION,
            "engine": "yt-dlp",
            "video_id": vid,
            "title": info.get("title"),
            "channel": info.get("uploader"),
            "duration": info.get("duration"),
            "thumbnail": info.get("thumbnail"),
            "format": info.get("ext"),
            "quality": info.get("format_note"),
            "url": info.get("url"),
            "stream_url": stream_url,
            "download_url": stream_url,
            "watch_url": (
                "https://www.youtube.com/watch?v="
                + vid
            )
        })

    except Exception as e:

        reason, status = classify_error(e)

        logger.warning(
            "Extraction failed: %s",
            reason
        )

        return jsonify({
            "ok": False,
            "version": VERSION,
            "error": reason,
            "error_type": type(e).__name__,
            "search_url": (
                "https://www.youtube.com/results?"
                + urlencode({
                    "search_query": query
                })
            )
        }), status


@app.route("/video")
def video():
    return media_response(False)


@app.route("/audio")
def audio():
    return media_response(True)


# ==========================
# STREAM ENGINE
# ==========================

@app.route("/stream")
def stream():

    vid = request.args.get("id", "").strip()

    audio = request.args.get("type") == "audio"

    if not VIDEO_ID.fullmatch(vid):

        return jsonify({
            "ok": False,
            "error": "INVALID_VIDEO_ID"
        }), 400

    upstream = None

    try:

        info = extract_media(vid, audio)

        headers = dict(
            info.get("http_headers") or {}
        )

        headers["Accept-Encoding"] = "identity"

        if request.headers.get("Range"):
            headers["Range"] = request.headers["Range"]

        upstream = requests.get(
            info["url"],
            headers=headers,
            stream=True,
            timeout=(15, 45)
        )

        upstream.raise_for_status()

        def generate():

            try:

                for chunk in upstream.iter_content(
                    chunk_size=65536
                ):

                    if chunk:
                        yield chunk

            finally:
                upstream.close()

        response_headers = {
            "Content-Type": upstream.headers.get(
                "Content-Type",
                "application/octet-stream"
            )
        }

        for name in (
            "Content-Length",
            "Content-Range",
            "Accept-Ranges"
        ):

            if name in upstream.headers:

                response_headers[name] = (
                    upstream.headers[name]
                )

        response = Response(
            stream_with_context(generate()),
            status=upstream.status_code,
            headers=response_headers
        )

        response.call_on_close(upstream.close)

        return response

    except Exception as e:

        if upstream is not None:
            upstream.close()

        reason, status = classify_error(e)

        return jsonify({
            "ok": False,
            "error": reason
        }), status


# ==========================
# SERVER START
# ==========================

if __name__ == "__main__":

    print("================================")
    print("       XNS YOUTUBE API V6")
    print("       PUBLIC ACCESS EDITION")
    print("       DEVELOPED BY XNS")
    print("================================")

    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 8080)),
        debug=False,
        threaded=True
    )
    
