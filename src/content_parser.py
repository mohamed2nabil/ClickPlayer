import re
import json
import logging
import base64
import requests
import urllib.parse
from dataclasses import dataclass
from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad

from pathlib import Path

logger = logging.getLogger(__name__)

def get_assets_dir() -> Path:
    root_dir = Path(__file__).resolve().parent.parent
    assets_dir = root_dir / "assets"
    if assets_dir.exists():
        return assets_dir
    return Path.cwd() / "assets"

@dataclass
class PlaybackSession:
    student_id: str = ""
    token: str = ""
    stream_url: str | None = None


def parse_launch_url(raw_url: str) -> PlaybackSession:
    url = urllib.parse.unquote(raw_url.strip().strip('"').strip("'"))
    if not url.lower().startswith("clickplayer://") and not url.lower().startswith("clickplayer:"):
        return PlaybackSession()

    query_start = url.find("?")
    if query_start == -1:
        return PlaybackSession()

    params: dict[str, str] = {}
    for pair in url[query_start + 1:].split("&"):
        key, separator, value = pair.partition("=")
        if separator:
            k = urllib.parse.unquote(key).strip()
            v = urllib.parse.unquote(value).strip().strip('"').strip("'")
            params[k] = v

    stream_url = params.get("url") or params.get("stream_url") or ""
    if stream_url.endswith("/"):
        if stream_url.lower().endswith((".mp4/", ".m3u8/", ".mkv/", ".avi/")) or any(ext in stream_url.lower() for ext in [".mp4", ".m3u8", ".mkv", ".avi"]):
            stream_url = stream_url.rstrip("/")

    # إصلاح التوكن بتحويل المسافات لعلامات بلس غصباً عنها
    raw_token = params.get("token", "")
    fixed_token = raw_token.replace(" ", "+")

    return PlaybackSession(
        student_id=params.get("enrolled", ""),
        token=fixed_token,
        stream_url=stream_url if stream_url else None,
    )


def universal_extract_items(data: dict, key: str) -> list:
    val = data.get(key)
    if not val:
        return []
    if isinstance(val, list):
        return val
    if isinstance(val, dict):
        if "items" in val:
            if isinstance(val["items"], list):
                return val["items"]
            if isinstance(val["items"], dict):
                return list(val["items"].values())
        return list(val.values())
    return []


def universal_extract_audio_url(data: dict, key: str) -> str | None:
    val = data.get(key)
    if not val:
        return None
    if isinstance(val, str):
        return val
    
    items = []
    if isinstance(val, list):
        items = val
    elif isinstance(val, dict):
        if "url" in val:
            return val["url"]
        if "items" in val:
            if isinstance(val["items"], list):
                items = val["items"]
            elif isinstance(val["items"], dict):
                items = list(val["items"].values())
        else:
            items = list(val.values())
            
    for item in items:
        if isinstance(item, dict) and item.get("extension") == "m4a" and item.get("url"):
            return item["url"]
            
    for item in items:
        if isinstance(item, dict) and item.get("url"):
            return item["url"]
        elif isinstance(item, str) and item.startswith("http"):
            return item
            
    return None


def quality_number(label: str) -> int:
    match = re.search(r"\d+", label or "")
    return int(match.group()) if match else 0


def _source_score(source: dict) -> tuple[int, int, int]:
    mime_type = source.get("mimeType", "")
    return (
        1 if source.get("hasAudio") else 0,
        1 if "video/mp4" in mime_type else 0,
        quality_number(source.get("label", "")),
    )


def build_sources(index_data: dict | None, session: PlaybackSession) -> list[dict]:
    if session.stream_url:
        return [{"label": "Auto", "videoUrl": session.stream_url, "audioUrl": None}]

    if not index_data:
        return []

    audio_url = universal_extract_audio_url(index_data, "audios")
    grouped: dict[str, dict] = {}
    video_items = universal_extract_items(index_data, "videos")

    for item in video_items:
        if not isinstance(item, dict):
            continue
        label = item.get("quality")
        video_url = item.get("url")
        if not label or not video_url:
            continue

        candidate = {
            "label": label,
            "videoUrl": video_url,
            "audioUrl": None if item.get("hasAudio") else audio_url,
            "mimeType": item.get("mimeType", ""),
            "hasAudio": bool(item.get("hasAudio")),
            "width": item.get("width"),
            "height": item.get("height"),
        }

        current = grouped.get(label)
        if current is None or _source_score(candidate) > _source_score(current):
            grouped[label] = candidate

    sources = sorted(
        grouped.values(),
        key=lambda source: quality_number(source["label"]),
        reverse=True,
    )

    if not sources:
        return []

    auto = dict(sources[0])
    auto["label"] = "Auto"
    return [auto, *sources]


def decrypt_laravel_response(encrypted_data):
    try:
        key = b"abcdefghijklmnopqrstuvwxyz123456"
        raw_payload = base64.b64decode(encrypted_data)
        iv_length = 16
        iv = raw_payload[:iv_length]
        encrypted_text = raw_payload[iv_length:]
        
        cipher = AES.new(key, AES.MODE_CBC, iv)
        decrypted_bytes = unpad(cipher.decrypt(encrypted_text), AES.block_size)
        decrypted_str = decrypted_bytes.decode('utf-8')
        
        try:
            return json.loads(decrypted_str)
        except json.JSONDecodeError:
            return decrypted_str

    except Exception as e:
        print(f"Decryption Error Detail: {e}")
        return None


def fetch_production_content(token: str) -> tuple[dict | None, str | None]:
    api_url = "https://edu.click-pixel.com/api/user/get-content-encrypt"
    request_data = {"payload": token}
    api_headers = {
        "Accept": "application/json",
        "X-Secure-Api-Key": "ClickPixel_Secure_Token_2026_"
    }

    try:
        logger.info("Sending POST request to production API: %s", api_url)
        response = requests.post(api_url, json=request_data, headers=api_headers, timeout=15.0)

        try:
            response_json = response.json()
        except Exception:
            response_json = {}

        api_msg = response_json.get("message") if isinstance(response_json, dict) else None

        if response.status_code == 200:
            if isinstance(response_json, dict) and response_json.get("success") and "data" in response_json:
                encrypted_data = response_json["data"]
                decrypted = decrypt_laravel_response(encrypted_data)
                if decrypted:
                    return decrypted, None
                else:
                    return None, api_msg or "Failed to decrypt response data."
            else:
                return None, api_msg or f"Request failed with status code {response.status_code}"
        else:
            return None, api_msg or f"HTTP Error {response.status_code}: {response.reason if hasattr(response, 'reason') else ''}"

    except Exception as e:
        logger.error("Failed to fetch production content: %s", e)
        return None, str(e)


def build_player_config(session: PlaybackSession) -> dict:
    if session.token and not session.stream_url:
        logger.info("Production token detected without stream URL. Fetching content from API...")
        api_data, error_msg = fetch_production_content(session.token)
        if error_msg:
            return {
                "title": "Error - ClickPlayer",
                "error": error_msg,
                "student": {
                    "id": session.student_id or "Unknown student",
                    "token": session.token,
                },
                "sources": [],
            }
        if api_data:
            watermark_str = api_data.get("watermark") or ""
            video_type = api_data.get("video_type")
            student_info = {
                "id": session.student_id or "Unknown student",
                "token": session.token,
            }

            if video_type == "youtube":
                logger.info("Content type: YouTube video. Processing video_items...")
                audio_url = universal_extract_audio_url(api_data, "audio_items")
                video_items = universal_extract_items(api_data, "video_items")

                grouped: dict[str, dict] = {}
                highest_video_url = None
                highest_q = 0

                for item in video_items:
                    if not isinstance(item, dict):
                        continue
                    url = item.get("url")
                    if not url:
                        continue

                    q_num = quality_number(item.get("quality"))
                    label = f"{q_num}p" if q_num else "Auto"

                    if q_num > highest_q:
                        highest_q = q_num
                        highest_video_url = url

                    candidate = {
                        "label": label,
                        "videoUrl": url,
                        "audioUrl": None if item.get("hasAudio") else audio_url,
                        "mimeType": item.get("mimeType", ""),
                        "hasAudio": bool(item.get("hasAudio")),
                        "width": item.get("width"),
                        "height": item.get("height"),
                    }

                    current = grouped.get(label)
                    if current is None or _source_score(candidate) > _source_score(current):
                        grouped[label] = candidate

                sources = sorted(
                    grouped.values(),
                    key=lambda source: quality_number(source["label"]),
                    reverse=True,
                )

                if sources:
                    auto = dict(sources[0])
                    auto["label"] = "Auto"
                    sources.insert(0, auto)

                if not sources:
                    return {
                        "title": "Error - ClickPlayer",
                        "error": "لم يتم العثور على مصادر فيديو صالحة للتشغيل.",
                        "student": student_info,
                        "sources": [],
                    }



                return {
                    "title": api_data.get("title") or "ClickPlayer",
                    "content_type": "video",
                    "student": student_info,
                    "watermark": watermark_str,
                    "sources": sources,
                }

            elif video_type == "other":
                iframe_link = api_data.get("video_iframe_link")
                if not iframe_link:
                    return {
                        "title": "Error - ClickPlayer",
                        "error": "لم يتم العثور على رابط تشغيل الفيديو.",
                        "student": student_info,
                        "sources": [],
                    }

                logger.info("Content type: Other video (iframe). Link: %s", iframe_link)
                return {
                    "title": api_data.get("title") or "ClickPlayer",
                    "content_type": "iframe",
                    "student": student_info,
                    "watermark": watermark_str,
                    "iframe_url": iframe_link,
                    "sources": [],
                }

            else:
                file_link = api_data.get("file_link_data")
                if file_link and isinstance(file_link, str) and file_link.strip():
                    logger.info("Content type: PDF/File. Link: %s", file_link)
                    return {
                        "title": api_data.get("title") or "ClickPlayer",
                        "content_type": "pdf",
                        "student": student_info,
                        "watermark": watermark_str,
                        "pdf_url": file_link.strip(),
                        "sources": [],
                    }

                logger.error("Unknown content type or missing data. video_type=%s", video_type)
                return {
                    "title": "Error - ClickPlayer",
                    "error": "نوع المحتوى غير معروف أو لا تتوفر بيانات كافية للتشغيل.",
                    "student": student_info,
                    "sources": [],
                }
        else:
            logger.error("Failed to fetch or decrypt production content.")
            return {
                "title": "Error - ClickPlayer",
                "error": "فشل جلب أو فك تشفير محتوى الفيديو. يرجى التحقق من الرابط.",
                "student": {
                    "id": session.student_id or "Unknown student",
                    "token": session.token,
                },
                "sources": [],
            }

    elif session.stream_url:
        return {
            "title": "Local Playback - ClickPlayer",
            "student": {
                "id": session.student_id or "Local Student",
                "token": session.token or "No token",
            },
            "sources": [{"label": "Auto", "videoUrl": session.stream_url, "audioUrl": None}],
        }

    else:
        logger.info("Direct launch detected without token or stream URL.")
        return {
            "title": "Error - ClickPlayer",
            "error": "يرجى تشغيل الفيديو من خلال الرابط المخصص في متصفح المنصة.",
            "student": {
                "id": "Unknown student",
                "token": "No token",
            },
            "sources": [],
        }
