import os
import re
import urllib.request
from flask import Flask, Response, jsonify, request, stream_with_context
import yt_dlp

app = Flask(__name__)

COOKIES_FILE = "cookies.txt" if os.path.exists("cookies.txt") else None


def get_ydl_opts(use_custom_clients=True):
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "geo_bypass": True,
        "ignore_no_formats_error": True,
    }
    if COOKIES_FILE:
        opts["cookiefile"] = COOKIES_FILE
    if use_custom_clients:
        opts["extractor_args"] = {
            "youtube": {
                "player_client": ["tv_embedded", "ios", "mweb", "web"],
            }
        }
    return opts


def extract_with_fallback(target_url):
    last_err = None
    for custom_flag in (True, False):
        try:
            with yt_dlp.YoutubeDL(get_ydl_opts(use_custom_clients=custom_flag)) as ydl:
                info = ydl.extract_info(target_url, download=False)
                if "entries" in info and info["entries"]:
                    info = info["entries"][0]
                if info and (info.get("formats") or info.get("url")):
                    return info
        except Exception as e:
            last_err = e
    raise last_err or RuntimeError("Failed to extract video formats")


def pick_best_mp4_url(info):
    formats = info.get("formats") or []

    # 1. Combined MP4 (audio + video dono ek hi file mein)
    prog_mp4 = [
        f for f in formats
        if f.get("ext") == "mp4"
        and f.get("acodec") not in (None, "none")
        and f.get("vcodec") not in (None, "none")
        and f.get("url")
    ]
    if prog_mp4:
        prog_mp4.sort(key=lambda x: x.get("height") or 0)
        chosen = next((f for f in prog_mp4 if 360 <= (f.get("height") or 0) <= 720), prog_mp4[-1])
        return chosen.get("url", "")

    # 2. Koi bhi combined audio + video format (webm/mp4)
    prog_any = [
        f for f in formats
        if f.get("acodec") not in (None, "none")
        and f.get("vcodec") not in (None, "none")
        and f.get("url")
    ]
    if prog_any:
        prog_any.sort(key=lambda x: x.get("height") or 0)
        return prog_any[-1].get("url", "")

    # 3. Fallback: direct video stream ya root url
    vid_only = [
        f for f in formats
        if f.get("ext") == "mp4" and f.get("vcodec") not in (None, "none") and f.get("url")
    ]
    if vid_only:
        vid_only.sort(key=lambda x: x.get("height") or 0)
        chosen = next((f for f in vid_only if (f.get("height") or 0) <= 480), vid_only[0])
        return chosen.get("url", "")

    return info.get("url", "")


@app.route("/", methods=["GET"])
def home():
    return jsonify({
        "status": "online",
        "service": "XNS Video API",
        "yt_dlp_version": getattr(yt_dlp.version, "__version__", "unknown"),
        "cookies_loaded": bool(COOKIES_FILE),
        "endpoints": {
            "search_video": "/video?query=<song name>",
            "stream_mp4": "/stream?id=<video_id>"
        }
    })


@app.route("/video", methods=["GET"])
def get_video():
    query = (request.args.get("query") or request.args.get("q") or "").strip()
    if not query:
        return jsonify({"ok": False, "error": "Missing 'query' parameter"}), 400

    try:
        search_target = query if query.startswith(("http://", "https://")) else f"ytsearch1:{query}"
        info = extract_with_fallback(search_target)

        video_id = info.get("id", "")
        title = info.get("title", query)
        channel = info.get("uploader") or info.get("channel") or "Unknown"
        duration = int(info.get("duration") or 0)
        thumbnail = info.get("thumbnail", "")
        direct_url = pick_best_mp4_url(info)

        if not direct_url:
            return jsonify({"ok": False, "error": "No playable stream URL found for this video"}), 404

        base_host = request.host_url.rstrip("/")
        proxy_stream_url = f"{base_host}/stream?id={video_id}" if video_id else direct_url

        return jsonify({
            "ok": True,
            "video_id": video_id,
            "title": title,
            "channel": channel,
            "duration": duration,
            "thumbnail": thumbnail,
            "url": direct_url,
            "stream_url": proxy_stream_url
        })

    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/stream", methods=["GET"])
def stream_video():
    video_id = (request.args.get("id") or "").strip()
    if not video_id or not re.match(r"^[A-Za-z0-9_-]{6,20}$", video_id):
        return jsonify({"ok": False, "error": "Invalid video id"}), 400

    yt_url = f"https://www.youtube.com/watch?v={video_id}"
    try:
        info = extract_with_fallback(yt_url)
        direct_url = pick_best_mp4_url(info)

        if not direct_url:
            return jsonify({"ok": False, "error": "Stream URL unavailable"}), 404

        req = urllib.request.Request(direct_url, headers={"User-Agent": "Mozilla/5.0"})
        upstream = urllib.request.urlopen(req, timeout=30)

        def generate():
            try:
                while True:
                    chunk = upstream.read(65536)
                    if not chunk:
                        break
                    yield chunk
            finally:
                upstream.close()

        headers = {"Content-Type": "video/mp4"}
        if upstream.headers.get("Content-Length"):
            headers["Content-Length"] = upstream.headers["Content-Length"]

        return Response(stream_with_context(generate()), headers=headers)

    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
    
