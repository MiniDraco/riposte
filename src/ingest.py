"""
ingest.py - video URL -> clean transcript.

Primary path: YouTube captions via youtube_transcript_api (fast, free, no audio
download). Fallback hook: yt-dlp to grab audio for local Whisper if a video has
no captions (left as a stub so the dependency stays optional).
"""
import re, json


def video_id(url_or_id):
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", url_or_id):
        return url_or_id
    m = re.search(r"(?:v=|youtu\.be/|/shorts/|/embed/)([A-Za-z0-9_-]{11})", url_or_id)
    if not m:
        raise ValueError(f"Could not find a YouTube video id in: {url_or_id}")
    return m.group(1)


def fetch_transcript(url_or_id):
    """Returns {"video_id", "segments": [{start,dur,text}], "text": <merged>}."""
    vid = video_id(url_or_id)
    from youtube_transcript_api import YouTubeTranscriptApi
    fetched = YouTubeTranscriptApi().fetch(vid)
    segs = [{"start": round(s.start, 2), "dur": round(s.duration, 2),
             "text": s.text.replace("\n", " ").strip()} for s in fetched]
    return {"video_id": vid, "segments": segs, "text": merge(segs)}


def merge(segments):
    """Join caption fragments into readable prose."""
    text = " ".join(s["text"] for s in segments if s["text"])
    text = re.sub(r"\s+", " ", text)
    # caption auto-punctuation is rough; this is good enough for claim-splitting
    return text.strip()
