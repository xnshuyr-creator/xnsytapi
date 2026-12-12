import os
import re
import subprocess
import urllib.request
from flask import Flask, Response, jsonify, request, stream_with_context
import yt_dlp

app = Flask(__name__)

COOKIES_FILE = "cookies.txt" if os.path.exists("cookies.txt") else None


def get_ydl_opts(mode="with_cookies"):
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "geo_bypass": True,
        "ignore_no_formats_error": True,
    }
    if mode == "with_cookies" and COOKIES_FILE:
        opts["cookiefile"] = COOKIES_FILE
        opts["extractor_args"] = {
            "youtube": {
                "player_client": ["web", "mweb", "tv_embedded"],
            }
        }
    else:
        # Bina cookies ke ios / android_vr clients direct progressive MP4 dete hain
        opts["extractor_args"] = {
            "youtube": {
                "player_client": ["ios", "android_vr", "tv_embedded"],
            }
        }
    return opts


def pick_best_mp4_url(info):
    formats = info.get("formats") or []

    # 1. Direct progressive MP4 (audio + video combined)
    prog_mp4 = [
        f for f in formats
        if f.get("ext") == "mp4"
        and f.get("acodec") not in (None, "none")
        and f.get("vcodec") not in (None, "none")
        and f.get("url")
        and f.get("protocol") in ("https", "http")
    ]
    if prog_mp4:
        prog_mp4.sort(key=lambda x: x.get("height") or 0)
        chosen = next((f for f in prog_mp4 if 360 <= (f.get("height") or 0) <= 720), prog_mp4[-1])
        return chosen.get("url", ""), "direct_mp4"

    # 2. Any direct HTTP(S) combined format
    prog_any = [
        f for f in formats
        if f.get("acodec") not in (None, "none")
        and f.get("vcodec") not in (None, "none")
        and f.get("url")
        and f.get("protocol") in ("https", "http")
    ]
    if prog_any:
        prog_any.sort(key=lambda x: x.get("height") or 0)
        return prog_any[-1].get("url", ""), "direct_any"

    # 3. HLS (m3u8) stream jismein video + audio ho (FFmpeg se stream hoga)
    hls_formats = [
        f for f in formats
        if f.get("vcodec") not in (None, "none")
        and f.get("url")
        and "m3u8" in (f.get("protocol") or "")
    ]
    if hls_formats:
        hls_formats.sort(key=lambda x: x.get("height") or 0)
        chosen = next((f for f in hls_formats if 360 <= (f.get("height") or 0) <= 480), hls_formats[0])
        return chosen.get("url", ""), "hls"

    return info.get("url", ""), "fallback"


def extract_with_fallback(target_url):
    last_err = None
    modes = ["with_cookies", "no_cookies"] if COOKIES_FILE else ["no_cookies"]
    for mode in modes:
        try:
            with yt_dlp.YoutubeDL(get_ydl_opts(mode=mode)) as ydl:
                info = ydl.extract_info(target_url, download=False)
                if "entries" in info and info["entries"]:
                    info = info["entries"][0]
                if info:
                    url, kind = pick_best_mp4_url(info)
                    if url:
                        return info, url, kind
        except Exception as e:
            last_err = e
    raise last_err or RuntimeError("No playable stream URL found across all player clients")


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
        info, direct_url, stream_kind = extract_with_fallback(search_target)

        video_id = info.get("id", "")
        title = info.get("title", query)
        channel = info.get("uploader") or info.get("channel") or "Unknown"
        duration = int(info.get("duration") or 0)
        thumbnail = info.get("thumbnail", "")

        base_host = request.host_url.rstrip("/")
        proxy_stream_url = f"{base_host}/stream?id={video_id}" if video_id else direct_url

        return jsonify({
            "ok": True,
            "video_id": video_id,
            "title": title,
            "channel": channel,
            "duration": duration,
            "thumbnail": thumbnail,
            "stream_type": stream_kind,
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
        _, direct_url, stream_kind = extract_with_fallback(yt_url)

        # Agar HLS (m3u8) mila toh FFmpeg se live fragmented MP4 mein stream karo
        if stream_kind == "hls" or ".m3u8" in direct_url:
            cmd = [
                "ffmpeg", "-loglevel", "error",
                "-i", direct_url,
                "-c:v", "copy", "-c:a", "aac",
                "-movflags", "frag_keyframe+empty_moov",
                "-f", "mp4", "pipe:1"
            ]
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

            def generate_ffmpeg():
                try:
                    while True:
                        chunk = proc.stdout.read(65536)
                        if not chunk:
                            break
                        yield chunk
                finally:
                    proc.stdout.close()
                    proc.wait()

            return Response(stream_with_context(generate_ffmpeg()), headers={"Content-Type": "video/mp4"})

        # Direct HTTP(S) MP4 proxy stream
        req = urllib.request.Request(direct_url, headers={"User-Agent": "Mozilla/5.0"})
        upstream = urllib.request.urlopen(req, timeout=30)

        def generate_http():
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

        return Response(stream_with_context(generate_http()), headers=headers)

    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
        
