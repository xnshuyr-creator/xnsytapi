import os
import re
import urllib.request
from flask import Flask, Response, jsonify, request, stream_with_context
import yt_dlp

app = Flask(__name__)

# Root folder mein cookies.txt mile toh automatic use karega
COOKIES_FILE = "cookies.txt" if os.path.exists("cookies.txt") else None


def get_ydl_opts():
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "format": "best[ext=mp4][height<=480]/best[ext=mp4]/best",
        "geo_bypass": True,
    }
    if COOKIES_FILE:
        opts["cookiefile"] = COOKIES_FILE
    return opts


@app.route("/", methods=["GET"])
def home():
    return jsonify({
        "status": "online",
        "service": "XNS Video API",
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
        with yt_dlp.YoutubeDL(get_ydl_opts()) as ydl:
            info = ydl.extract_info(search_target, download=False)
            if "entries" in info and info["entries"]:
                info = info["entries"][0]

            if not info:
                return jsonify({"ok": False, "error": "No video found"}), 404

            video_id = info.get("id", "")
            title = info.get("title", query)
            channel = info.get("uploader") or info.get("channel") or "Unknown"
            duration = int(info.get("duration") or 0)
            thumbnail = info.get("thumbnail", "")
            direct_url = info.get("url", "")

            if not direct_url and info.get("formats"):
                mp4_formats = [
                    f for f in info["formats"]
                    if f.get("ext") == "mp4"
                    and f.get("acodec") != "none"
                    and f.get("vcodec") != "none"
                    and f.get("url")
                ]
                if mp4_formats:
                    mp4_formats.sort(key=lambda x: x.get("height") or 0)
                    chosen = next((f for f in mp4_formats if (f.get("height") or 0) >= 360), mp4_formats[-1])
                    direct_url = chosen.get("url", "")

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
        with yt_dlp.YoutubeDL(get_ydl_opts()) as ydl:
            info = ydl.extract_info(yt_url, download=False)
            direct_url = info.get("url", "")
            if not direct_url and info.get("formats"):
                mp4s = [
                    f for f in info["formats"]
                    if f.get("ext") == "mp4"
                    and f.get("acodec") != "none"
                    and f.get("vcodec") != "none"
                    and f.get("url")
                ]
                if mp4s:
                    direct_url = mp4s[0]["url"]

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
  
