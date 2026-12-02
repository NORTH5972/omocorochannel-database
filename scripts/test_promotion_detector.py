#!/usr/bin/env python3
# When invoked as `python scripts/test_promotion_detector.py`, Python adds
# the scripts directory (not the repository root) to sys.path.
from collect_youtube_promotions import detect_promotion

cases = [
    ("この動画は株式会社テストの提供でお送りします。", "confirmed"),
    ("#PR\n今回は新商品を紹介します。", "confirmed"),
    ("有料プロモーションを含みます", "confirmed"),
    ("今回は商品を提供いただきました。", "candidate"),
    ("クーポンコード OMOCORO を使ってください", "candidate"),
    ("今日はカレーを作ります。", "none"),
    ("PRという文字をタイトルに使っただけ", "none"),
]
for description, expected in cases:
    actual, _ = detect_promotion(description)
    assert actual == expected, (description, expected, actual)
print("Promotion detector tests passed.")
