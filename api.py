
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
    request,
    jsonify,
    Response,
    stream_with_context
)

app = Flask(__name__)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("XNS-API")

VERSION = "4.0"
CACHE_TTL = 120
CACHE_LIMIT = 100

CACHE = {}
LOCK = threading.RLock()

VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")


# ==============================
# XNS CACHE SYSTEM
# ==============================

def cache_get(key):
    with LOCK:
        item = CACHE.get(key)

        if item:
            if time.time() - item["time"] < CACHE_TTL:
                return item["data"]

            CACHE.pop(key, None)

    return None


def cache_set(key, data):
    with LOCK:
        if len(CACHE) >= CACHE_LIMIT:
            CACHE.pop(next(iter(CACHE)), None)

        CACHE[key] = {
            "time": time.time(),
            "data": data
        }


# ==============================
# ERROR HANDLING
# ==============================

def error_reason(error):
    msg = str(error).lower()

    if "sign in" in msg or "not a bot" in msg:
        return "YOUTUBE_ACCESS_RESTRICTED"

    if "requested format" in msg:
        return "FORMAT_UNAVAILABLE"

    if "403" in msg:
        return "UPSTREAM_FORBIDDEN"

    if "429" in msg:
        return "RATE_LIMITED"

    if "javascript" in msg or "signature" in msg:
        return "EXTRACTOR_COMPATIBILITY_ERROR"

    if "timed out" in msg or "timeout" in msg:
        return "UPSTREAM_TIMEOUT"

    if "private video" in msg:
        return "PRIVATE_VIDEO"

    if "unavailable" in msg:
        return "VIDEO_UNAVAILABLE"

    return "EXTRACTION_FAILED"


# ==============================
# QUERY PROCESSOR
# ==============================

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


# ==============================
# EXTRACTION ENGINE
# ==============================

def extract_video(query, audio=False):

    target = get_target(query)

    key = ("audio:" if audio else "video:") + target

    cached = cache_get(key)

    if cached:
        return cached

    options = {
        "quiet": True,
        "no_warnings": False,
        "noplaylist": True,
        "socket_timeout": 20,
        "retries": 1,
        "extractor_retries": 1,
        "cachedir": False,
        "skip_download": True,

        "format": (
            "bestaudio/best"
            if audio else
            "best[ext=mp4]/best"
        )
    }

    # Detect available JS runtime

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

    logger.info("Extracting: %s", target)

    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(
            target,
            download=False
        )

    if not info:
        raise RuntimeError("No video found")

    if "entries" in info:
        entries = [
            entry
            for entry in info["entries"]
            if entry
        ]

        if not entries:
            raise RuntimeError(
                "No search results"
            )

        info = entries[0]

    if not info.get("url"):
        raise RuntimeError(
            "No playable stream available"
        )

    cache_set(key, info)

    if info.get("id"):
        canonical = get_target(info["id"])

        cache_set(
            ("audio:" if audio else "video:")
            + canonical,
            info
        )

    return info


# ==============================
# HOME
# ==============================

@app.route("/")
def home():
    return jsonify({
        "ok": True,
        "name": "XNS YOUTUBE API",
        "version": VERSION,
        "status": "ONLINE",
        "developer": "XNS",
        "endpoints": {
            "video": "/video?query=32aan",
            "audio": "/audio?query=32aan",
            "stream": "/stream?id=VIDEO_ID",
            "health": "/health"
        }
    })


# ==============================
# HEALTH CHECK
# ==============================

@app.route("/health")
def health():
    return jsonify({
        "ok": True,
        "status": "running",
        "version": VERSION,
        "yt_dlp": yt_dlp.version.__version__,
        "node": bool(shutil.which("node")),
        "deno": bool(shutil.which("deno")),
        "ffmpeg": bool(shutil.which("ffmpeg")),
        "cache_entries": len(CACHE)
    })


# ==============================
# VIDEO / AUDIO API
# ==============================

def media_response(audio=False):

    query = (
        request.args.get("query")
        or request.args.get("q")
        or request.args.get("url")
        or ""
    ).strip()

    if not query:
        return jsonify({
            "ok": False,
            "error": "Missing query"
        }), 400

    if len(query) > 500:
        return jsonify({
            "ok": False,
            "error": "Query too long"
        }), 400

    try:
        info = extract_video(query, audio)

        vid = info["id"]

        base = request.host_url.rstrip("/")

        stream_url = (
            base + "/stream?"
            + urlencode({
                "id": vid,
                "type": "audio" if audio else "video"
            })
        )

        return jsonify({
            "ok": True,
            "engine": "yt-dlp",
            "version": VERSION,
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

        logger.exception("Extraction failed")

        reason = error_reason(e)

        status = 502

        if reason == "RATE_LIMITED":
            status = 429

        elif reason == "UPSTREAM_TIMEOUT":
            status = 504

        return jsonify({
            "ok": False,
            "error": reason,
            "error_type": type(e).__name__,
            "engine": "yt-dlp",
            "version": VERSION,
            "search_url": (
                "https://www.youtube.com/results?"
                + urlencode({
                    "search_query": query
                })
            ),
            "message": "See Railway logs for details"
        }), status


@app.route("/video")
def video():
    return media_response(audio=False)


@app.route("/audio")
def audio():
    return media_response(audio=True)


# ==============================
# STREAM ENGINE
# ==============================

@app.route("/stream")
def stream():

    vid = request.args.get("id", "").strip()

    audio_mode = (
        request.args.get("type") == "audio"
    )

    if not VIDEO_ID.fullmatch(vid):
        return jsonify({
            "ok": False,
            "error": "Invalid video ID"
        }), 400

    upstream = None

    try:
        info = extract_video(
            vid,
            audio=audio_mode
        )

        headers = dict(
            info.get("http_headers") or {}
        )

        if request.headers.get("Range"):
            headers["Range"] = (
                request.headers["Range"]
            )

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

        return Response(
            stream_with_context(generate()),
            status=upstream.status_code,
            headers=response_headers
        )

    except Exception as e:

        if upstream is not None:
            upstream.close()

        logger.exception("Streaming failed")

        return jsonify({
            "ok": False,
            "error": error_reason(e),
            "error_type": type(e).__name__,
            "watch_url": (
                "https://www.youtube.com/watch?v="
                + vid
            )
        }), 502


# ==============================
# START SERVER
# ==============================

if __name__ == "__main__":

    port = int(
        os.environ.get("PORT", 5000)
    )

    print("==============================")
    print(" XNS YOUTUBE API V4")
    print(" SERVER STARTED")
    print("==============================")

    app.run(
        host="0.0.0.0",
        port=port,
        debug=False,
        threaded=True
        )
        
