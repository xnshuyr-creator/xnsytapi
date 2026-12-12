
import os
import re
import requests
import yt_dlp

from flask import Flask, Response, jsonify, request, stream_with_context

app = Flask(__name__)

VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")


def extract_video(query):
    query = query.strip()

    if VIDEO_ID.fullmatch(query):
        target = f"https://www.youtube.com/watch?v={query}"
    else:
        match = re.search(
            r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{11})",
            query
        )

        if match:
            target = f"https://www.youtube.com/watch?v={match.group(1)}"
        else:
            target = f"ytsearch1:{query}"

    options = {
        "quiet": True,
        "no_warnings": False,
        "noplaylist": True,
        "socket_timeout": 20,
        "retries": 2,
        "cachedir": False,
        "format": "best[ext=mp4][vcodec!=none][acodec!=none]",
        "skip_download": True,
    }

    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(target, download=False)

    if not info:
        raise RuntimeError("No video found")

    if "entries" in info:
        entries = [x for x in info["entries"] if x]

        if not entries:
            raise RuntimeError("No search results")

        info = entries[0]

    if not info.get("url"):
        raise RuntimeError("No supported MP4 stream available")

    return info


@app.route("/")
def home():
    return jsonify({
        "ok": True,
        "status": "online",
        "service": "XNS YOUTUBE API",
        "version": "3.0",
        "endpoints": {
            "video": "/video?query=32aan",
            "stream": "/stream?id=VIDEO_ID",
            "health": "/health"
        }
    })


@app.route("/health")
def health():
    return jsonify({
        "ok": True,
        "status": "running",
        "extractor": yt_dlp.version.__version__
    })


@app.route("/video")
def video():
    query = (
        request.args.get("query")
        or request.args.get("q")
        or ""
    ).strip()

    if not query:
        return jsonify({
            "ok": False,
            "error": "Missing query parameter"
        }), 400

    if len(query) > 500:
        return jsonify({
            "ok": False,
            "error": "Query too long"
        }), 400

    try:
        info = extract_video(query)
        vid = info.get("id")
        base = request.host_url.rstrip("/")

        return jsonify({
            "ok": True,
            "engine": "yt-dlp",
            "video_id": vid,
            "title": info.get("title"),
            "channel": info.get("uploader"),
            "duration": info.get("duration", 0),
            "thumbnail": info.get("thumbnail"),
            "url": info.get("url"),
            "stream_url": f"{base}/stream?id={vid}",
            "watch_url": f"https://www.youtube.com/watch?v={vid}"
        })

    except Exception as e:
        app.logger.exception("Video extraction failed")

        return jsonify({
            "ok": False,
            "error": "Video extraction failed",
            "error_type": type(e).__name__,
            "search_url": (
                "https://www.youtube.com/results?"
                + requests.compat.urlencode({
                    "search_query": query
                })
            ),
            "message": "Check Railway deployment logs"
        }), 502


@app.route("/stream")
def stream():
    vid = request.args.get("id", "").strip()

    if not VIDEO_ID.fullmatch(vid):
        return jsonify({
            "ok": False,
            "error": "Invalid video ID"
        }), 400

    upstream = None

    try:
        info = extract_video(vid)

        headers = dict(info.get("http_headers") or {})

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
                for chunk in upstream.iter_content(65536):
                    if chunk:
                        yield chunk
            finally:
                upstream.close()

        response_headers = {
            "Content-Type": "video/mp4"
        }

        for key in (
            "Content-Length",
            "Content-Range",
            "Accept-Ranges"
        ):
            if key in upstream.headers:
                response_headers[key] = upstream.headers[key]

        return Response(
            stream_with_context(generate()),
            status=upstream.status_code,
            headers=response_headers
        )

    except Exception as e:
        if upstream is not None:
            upstream.close()

        app.logger.exception("Stream failed")

        return jsonify({
            "ok": False,
            "error": "Stream unavailable",
            "error_type": type(e).__name__,
            "watch_url": f"https://www.youtube.com/watch?v={vid}"
        }), 502


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 5000))
        )
    
