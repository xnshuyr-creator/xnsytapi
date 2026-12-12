import os
import re
import subprocess
import urllib.parse
import requests
from flask import Flask, Response, jsonify, request, stream_with_context
import yt_dlp

app = Flask(__name__)

COOKIES_FILE = "cookies.txt" if os.path.exists("cookies.txt") else None

PIPED_INSTANCES = [
    "https://pipedapi.kavin.rocks",
    "https://pipedapi.tokhmi.xyz",
    "https://pipedapi.moomoo.me",
    "https://pipedapi.syncpundit.io",
]

INVIDIOUS_INSTANCES = [
    "https://inv.nadeko.net",
    "https://invidious.nerdvpn.de",
    "https://invidious.jing.rocks",
    "https://iv.ggtyler.dev",
]


def search_youtube_id(query):
    """YouTube search HTML se top video metadata aur ID nikalta hai (zero API key, zero block)."""
    if re.match(r"^[A-Za-z0-9_-]{11}$", query):
        return {"video_id": query, "title": query, "channel": "YouTube", "duration": 0}

    m_url = re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{11})", query)
    if m_url:
        vid = m_url.group(1)
        return {"video_id": vid, "title": vid, "channel": "YouTube", "duration": 0}

    url = f"https://www.youtube.com/results?search_query={urllib.parse.quote(query)}"
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept-Language": "en-US,en;q=0.9",
    }
    resp = requests.get(url, headers=headers, timeout=15)
    m = re.search(r"var ytInitialData = (\{.*?\});</script>", resp.text)
    if not m:
        return None

    import json
    data = json.loads(m.group(1))
    sections = (
        data.get("contents", {})
        .get("twoColumnSearchResultsRenderer", {})
        .get("primaryContents", {})
        .get("sectionListRenderer", {})
        .get("contents", [])
    )
    for sec in sections:
        for it in sec.get("itemSectionRenderer", {}).get("contents", []):
            vr = it.get("videoRenderer")
            if not vr or not vr.get("videoId"):
                continue
            vid = vr["videoId"]
            title_runs = vr.get("title", {}).get("runs", [])
            title = title_runs[0]["text"] if title_runs else query
            ch_runs = vr.get("ownerText", {}).get("runs", [])
            channel = ch_runs[0]["text"] if ch_runs else "YouTube"
            dur_txt = vr.get("lengthText", {}).get("simpleText", "0:00")
            parts = [int(p) for p in dur_txt.split(":") if p.isdigit()]
            dur_sec = sum(val * (60 ** idx) for idx, val in enumerate(reversed(parts)))
            return {
                "video_id": vid,
                "title": title,
                "channel": channel,
                "duration": dur_sec,
                "thumbnail": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
            }
    return None


def resolve_via_ytdlp(video_id):
    yt_url = f"https://www.youtube.com/watch?v={video_id}"
    configs = []
    if COOKIES_FILE:
        configs.append({
            "quiet": True, "no_warnings": True, "cookiefile": COOKIES_FILE,
            "extractor_args": {"youtube": {"player_client": ["web", "mweb"]}},
        })
    configs.append({
        "quiet": True, "no_warnings": True,
        "extractor_args": {"youtube": {"player_client": ["android_vr", "ios", "tv_embedded"]}},
    })
    configs.append({"quiet": True, "no_warnings": True})

    errors = []
    for opts in configs:
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(yt_url, download=False)
                formats = info.get("formats") or []
                prog = [
                    f for f in formats
                    if f.get("ext") == "mp4"
                    and f.get("acodec") not in (None, "none")
                    and f.get("vcodec") not in (None, "none")
                    and f.get("url")
                    and (f.get("protocol") or "").startswith("http")
                ]
                if prog:
                    prog.sort(key=lambda x: x.get("height") or 0)
                    chosen = next((f for f in prog if 360 <= (f.get("height") or 0) <= 720), prog[-1])
                    return chosen["url"], "yt-dlp", info
        except Exception as e:
            errors.append(str(e))
    return None, " | ".join(errors), {}


def resolve_via_pytubefix(video_id):
    try:
        from pytubefix import YouTube
        yt_url = f"https://www.youtube.com/watch?v={video_id}"
        for client in ("WEB", "ANDROID_VR", "IOS", "MWEB"):
            try:
                yt = YouTube(yt_url, client=client)
                stream = yt.streams.filter(progressive=True, file_extension="mp4").order_by("resolution").desc().first()
                if stream and stream.url:
                    return stream.url, f"pytubefix-{client}"
            except Exception:
                continue
    except Exception as e:
        return None, str(e)
    return None, "pytubefix_no_stream"


def resolve_via_invidious_or_piped(video_id):
    # 1. Invidious progressive formatStreams
    for base in INVIDIOUS_INSTANCES:
        try:
            r = requests.get(f"{base}/api/v1/videos/{video_id}", timeout=8)
            if r.status_code == 200:
                data = r.json()
                f_streams = data.get("formatStreams") or []
                mp4s = [s for s in f_streams if "mp4" in (s.get("type") or "") and s.get("url")]
                if mp4s:
                    return mp4s[-1]["url"], f"invidious:{base}"
        except Exception:
            continue

    # 2. Piped videoStreams (combined audio+video)
    for base in PIPED_INSTANCES:
        try:
            r = requests.get(f"{base}/streams/{video_id}", timeout=8)
            if r.status_code == 200:
                data = r.json()
                v_streams = data.get("videoStreams") or []
                prog = [s for s in v_streams if not s.get("videoOnly") and s.get("format") == "MPEG_4" and s.get("url")]
                if prog:
                    return prog[0]["url"], f"piped:{base}"
        except Exception:
            continue

    return None, "public_instances_unavailable"


def resolve_stream_url(video_id):
    debug_log = {}

    url, info_or_err, info = resolve_via_ytdlp(video_id)
    if url:
        return url, "yt-dlp", info, debug_log
    debug_log["yt_dlp"] = info_or_err

    url, src = resolve_via_pytubefix(video_id)
    if url:
        return url, src, {}, debug_log
    debug_log["pytubefix"] = src

    url, src = resolve_via_invidious_or_piped(video_id)
    if url:
        return url, src, {}, debug_log
    debug_log["invidious_piped"] = src

    return None, "failed", {}, debug_log


@app.route("/", methods=["GET"])
def home():
    return jsonify({
        "status": "online",
        "service": "XNS Video API v2",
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
        meta = search_youtube_id(query)
        if not meta:
            return jsonify({"ok": False, "error": "No YouTube search results found"}), 404

        video_id = meta["video_id"]
        direct_url, engine, ytdlp_info, debug_log = resolve_stream_url(video_id)

        if not direct_url:
            return jsonify({
                "ok": False,
                "video_id": video_id,
                "title": meta["title"],
                "error": "All extraction engines failed on server IP",
                "details": debug_log
            }), 502

        base_host = request.host_url.rstrip("/")
        return jsonify({
            "ok": True,
            "engine": engine,
            "video_id": video_id,
            "title": ytdlp_info.get("title") or meta["title"],
            "channel": ytdlp_info.get("uploader") or meta["channel"],
            "duration": int(ytdlp_info.get("duration") or meta["duration"] or 0),
            "thumbnail": ytdlp_info.get("thumbnail") or meta.get("thumbnail", ""),
            "url": direct_url,
            "stream_url": f"{base_host}/stream?id={video_id}"
        })

    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/stream", methods=["GET"])
def stream_video():
    video_id = (request.args.get("id") or "").strip()
    if not video_id or not re.match(r"^[A-Za-z0-9_-]{6,20}$", video_id):
        return jsonify({"ok": False, "error": "Invalid video id"}), 400

    try:
        direct_url, engine, _, debug_log = resolve_stream_url(video_id)
        if not direct_url:
            return jsonify({"ok": False, "error": "Stream unavailable", "details": debug_log}), 502

        upstream = requests.get(
            direct_url,
            headers={"User-Agent": "Mozilla/5.0"},
            stream=True,
            timeout=30,
        )
        upstream.raise_for_status()

        def generate():
            try:
                for chunk in upstream.iter_content(chunk_size=65536):
                    if chunk:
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
    
