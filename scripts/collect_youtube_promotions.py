#!/usr/bin/env python3
"""Detect YouTube paid-promotion disclosures from public player responses.

The owner-only Data API field is not used for this check. Instead, this script
reads the viewer-facing ytInitialPlayerResponse and checks for paidContentOverlay.
Description wording remains as a separate fallback/evidence source.
"""
import concurrent.futures
import json
import os
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

DATA = Path("data/videos.json")
API = "https://www.googleapis.com/youtube/v3/videos"
BATCH_SIZE = 50
PLAYER_WORKERS = 6
PLAYER_RETRIES = 4

CONFIRMED_PATTERNS = [
    (r"有料プロモーションを含みます|有料プロモーションが含まれています", "YouTube有料プロモーション表示（概要欄）"),
    (r"この動画は.{0,80}(?:提供|スポンサー).{0,40}(?:お送りします|でお送りします)", "提供・スポンサー明記"),
    (r"(?im)^\s*(?:#\s*)?(?:PR|広告)\s*(?:$|[：:：])", "概要欄のPR・広告表記"),
    (r"(?i)\b(?:sponsored\s+by|paid\s+promotion|advertisement)\b", "英語の広告表記"),
    (r"(?i)\bPR案件\b|タイアップ動画|タイアップ企画|PR動画", "PR・タイアップ表記"),
]
CANDIDATE_PATTERNS = [
    (r"商品提供|製品提供|サービス提供|ご提供いただき|提供いただきました", "商品・サービス提供の記載"),
    (r"協賛|スポンサー|特別協力", "協賛・スポンサーの記載"),
    (r"クーポンコード|紹介コード|割引コード", "購入・紹介コードの記載"),
]


def detect_promotion(description):
    text = description if isinstance(description, str) else ""
    for pattern, evidence in CONFIRMED_PATTERNS:
        if re.search(pattern, text):
            return "confirmed", evidence
    for pattern, evidence in CANDIDATE_PATTERNS:
        if re.search(pattern, text):
            return "candidate", evidence
    return "none", ""


def fetch_batch(video_ids, api_key):
    query = urllib.parse.urlencode({
        "part": "snippet",
        "id": ",".join(video_ids),
        "key": api_key,
    })
    request = urllib.request.Request(
        f"{API}?{query}",
        headers={"User-Agent": "OmocoroVideoDatabase/1.0"},
    )
    with urllib.request.urlopen(request, timeout=45) as response:
        return json.loads(response.read().decode("utf-8"))


def extract_player_response(html):
    """Extract the balanced JSON object assigned to ytInitialPlayerResponse."""
    marker = "ytInitialPlayerResponse"
    marker_at = html.find(marker)
    if marker_at < 0:
        raise ValueError("ytInitialPlayerResponse was not found")
    start = html.find("{", marker_at + len(marker))
    if start < 0:
        raise ValueError("ytInitialPlayerResponse JSON object was not found")

    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(html)):
        char = html[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return json.loads(html[start:index + 1])
    raise ValueError("ytInitialPlayerResponse JSON object was incomplete")


def fetch_player_overlay(video_id):
    url = "https://www.youtube.com/watch?v=" + urllib.parse.quote(video_id)
    last_error = None
    for attempt in range(PLAYER_RETRIES):
        try:
            request = urllib.request.Request(
                url,
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                    ),
                    "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
                },
            )
            with urllib.request.urlopen(request, timeout=35) as response:
                html = response.read().decode("utf-8", errors="replace")
            player = extract_player_response(html)
            return "paidContentOverlay" in player
        except Exception as error:
            last_error = error
            if attempt + 1 < PLAYER_RETRIES:
                time.sleep(2 ** attempt)
    raise RuntimeError(f"{video_id}: player response unavailable: {last_error}")


def main():
    api_key = os.environ.get("YOUTUBE_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("YOUTUBE_API_KEY is not set.")
    videos = json.loads(DATA.read_text(encoding="utf-8"))
    by_id = {
        str(v.get("id") or v.get("videoId")): v
        for v in videos if isinstance(v, dict) and (v.get("id") or v.get("videoId"))
    }
    ids = list(by_id)
    checked_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    # Keep the existing Data API description scan, then independently inspect
    # the viewer-facing player response for every video.
    descriptions = {}
    unavailable_api = []
    for start in range(0, len(ids), BATCH_SIZE):
        batch = ids[start:start + BATCH_SIZE]
        payload = fetch_batch(batch, api_key)
        returned = {item["id"]: item for item in payload.get("items", [])}
        print(f"DESCRIPTION_BATCH {start // BATCH_SIZE + 1}: requested={len(batch)} returned={len(returned)}")
        for video_id in batch:
            item = returned.get(video_id)
            if item is None:
                unavailable_api.append(video_id)
            else:
                descriptions[video_id] = (item.get("snippet") or {}).get("description") or ""

    if unavailable_api:
        raise SystemExit(f"Data API did not return {len(unavailable_api)} videos: {', '.join(unavailable_api[:10])}")

    overlays = {}
    failures = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=PLAYER_WORKERS) as executor:
        futures = {executor.submit(fetch_player_overlay, video_id): video_id for video_id in ids}
        completed = 0
        for future in concurrent.futures.as_completed(futures):
            video_id = futures[future]
            try:
                overlays[video_id] = future.result()
            except Exception as error:
                failures.append(str(error))
            completed += 1
            if completed % 50 == 0 or completed == len(ids):
                print(f"PLAYER_PROGRESS: {completed}/{len(ids)}")
    if failures:
        raise SystemExit(
            f"Player response check failed for {len(failures)}/{len(ids)} videos; "
            f"no results were written. Examples: {'; '.join(failures[:10])}"
        )

    confirmed = candidate = none = 0
    overlay_count = 0
    for video_id, record in by_id.items():
        overlay = overlays[video_id]
        description_status, description_evidence = detect_promotion(descriptions[video_id])
        record["promotionPlayerOverlay"] = overlay
        record["promotionPlayerCheckedAt"] = checked_at
        if overlay:
            record["promotionStatus"] = "confirmed"
            record["promotionEvidence"] = "YouTubeプレイヤーのpaidContentOverlay"
            overlay_count += 1
        else:
            record["promotionStatus"] = description_status
            record["promotionEvidence"] = description_evidence
        record["promotionCheckedAt"] = checked_at

        if record["promotionStatus"] == "confirmed":
            confirmed += 1
        elif record["promotionStatus"] == "candidate":
            candidate += 1
        else:
            none += 1

    DATA.write_text(json.dumps(videos, ensure_ascii=False, indent=2) + "\\n", encoding="utf-8")
    print(f"PROMOTION_PLAYER_CHECKED: {len(overlays)}/{len(ids)}")
    print(f"PROMOTION_PLAYER_OVERLAY: {overlay_count}")
    print(f"PROMOTION_CONFIRMED_TOTAL: {confirmed}")
    print(f"PROMOTION_CANDIDATE_TOTAL: {candidate}")
    print(f"PROMOTION_NONE_TOTAL: {none}")


if __name__ == "__main__":
    main()
