import os
import time
import requests
from playwright.sync_api import sync_playwright

# GitHub Secrets（金庫）からLINEの情報を安全に読み込む
LINE_CHANNEL_ACCESS_TOKEN = os.environ["LINE_TOKEN"]
LINE_USER_ID = os.environ["LINE_USER_ID"]

# 監視したいURLリスト
TARGET_URLS = [
    "https://ticket.bleague.jp/clubs/cj/events/cXLgoYboSRTraLvwM6To",
    "https://ticket.bleague.jp/clubs/bl/events/2aINBFWOTOMS5o9W9Ixc",
]

# 枠内にこれらが出ていたら「買える・リセールあり」と判定するワード
AVAILABLE_KEYWORDS = ["空席あり", "リセール", "残りわずか", "〇", "○", "△"]

# 枠内にこれらが含まれていたら「売り切れ」とみなして除外するワード
SOLD_OUT_KEYWORDS = ["空席なし", "予定枚数終了", "販売終了", "SOLD OUT", "完売", "受付終了"]

def send_line_notification(message: str):
    url = "https://api.line.me/v2/bot/message/push"
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {LINE_CHANNEL_ACCESS_TOKEN}"
    }
    data = {
        "to": LINE_USER_ID,
        "messages": [{"type": "text", "text": message}]
    }
    res = requests.post(url, headers=headers, json=data, timeout=10)
    res.raise_for_status()
    print("✅ LINEに通知を送りました！")

def main():
    with sync_playwright() as p:
        # クラウド（Linux）上で動かすため画面なしモードで起動
        browser = p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"]
        )
        context = browser.new_context(
            locale="ja-JP",
            viewport={"width": 1280, "height": 800},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        )
        page = context.new_page()

        for url in TARGET_URLS:
            try:
                print(f"チェック中: {url}")
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
                time.sleep(5)

                body_text = page.inner_text("body")
                found_words = [w for w in AVAILABLE_KEYWORDS if w in body_text]

                if found_words:
                    print(f"🎉 検知しました！: {found_words}")
                    msg = (
                        f"🎫 チケット・リセール情報を検知しました！\n"
                        f"検知ワード: {', '.join(found_words)}\n\n"
                        f"今すぐ確認：\n{url}"
                    )
                    send_line_notification(msg)
                else:
                    print("変化なし")
            except Exception as e:
                print(f"⚠️ エラー: {e}")

            time.sleep(3)

        browser.close()

if __name__ == "__main__":
    main()
