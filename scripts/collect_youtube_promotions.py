#!/usr/bin/env python3
"""Detect paid-promotion disclosures from public YouTube descriptions.

The YouTube paidProductPlacementDetails flag is owner-only, so this public
indexer uses explicit description wording and a conservative candidate tier.
"""
import json
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

DATA = Path("data/videos.json")
API = "https://www.googleapis.com/youtube/v3/videos"
BATCH_SIZE = 50

CONFIRMED_PATTERNS = [
    (r"有料プロモーションを含みます|有料プロモーションが含まれています", "YouTube有料プロモーション表示"),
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
    checked = confirmed = candidate = none = unavailable = 0
    checked_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for start in range(0, len(ids), BATCH_SIZE):
        batch = ids[start:start + BATCH_SIZE]
        payload = fetch_batch(batch, api_key)
        returned = {item["id"]: item for item in payload.get("items", [])}
        print(f"PROMOTION_BATCH {start // BATCH_SIZE + 1}: requested={len(batch)} returned={len(returned)}")
        for video_id in batch:
            item = returned.get(video_id)
            if item is None:
                unavailable += 1
                continue
            description = (item.get("snippet") or {}).get("description") or ""
            status, evidence = detect_promotion(description)
            record = by_id[video_id]
            record["promotionStatus"] = status
            record["promotionEvidence"] = evidence
            record["promotionCheckedAt"] = checked_at
            checked += 1
            if status == "confirmed":
                confirmed += 1
            elif status == "candidate":
                candidate += 1
            else:
                none += 1
    DATA.write_text(json.dumps(videos, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"PROMOTION_CHECKED: {checked}/{len(ids)}")
    print(f"PROMOTION_CONFIRMED: {confirmed}")
    print(f"PROMOTION_CANDIDATE: {candidate}")
    print(f"PROMOTION_NONE: {none}")
    print(f"PROMOTION_UNAVAILABLE: {unavailable}")


if __name__ == "__main__":
    main()
