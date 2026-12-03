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

# 売り切れ時に表示されるメッセージ
SOLD_OUT_MESSAGE = "現在購入可能な席がありません"

# 復活したときに現れるボタン・文言（誤検知防止用の二重チェック）
AVAILABLE_INDICATORS = ["チケットをさがす", "空席あり", "リセール", "チケットを購入"]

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

def close_cookie_popup(page):
    """「Cookie」と書かれた同意ダイアログだけを閉じる"""
    try:
        dialog = page.locator("[data-scope='dialog'][data-state='open'], [role='dialog']")
        if dialog.count() > 0:
            dialog_text = dialog.first.inner_text(timeout=1000)
            if "Cookie" in dialog_text or "クッキー" in dialog_text:
                for btn_word in ["すべて許可", "すべて同意", "同意する", "同意して閉じる", "OK"]:
                    btn = dialog.locator(f"button:has-text('{btn_word}')").first
                    if btn.count() > 0 and btn.is_visible():
                        btn.click()
                        print(f"🍪 Cookieポップアップを閉じました（{btn_word}）")
                        time.sleep(2)
                        return
    except Exception:
        pass

def main():
    with sync_playwright() as p:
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
                page.goto(url, wait_until="domcontentloaded", timeout=45000)
                time.sleep(5)
                close_cookie_popup(page)

                body_text = page.inner_text("body")

                # ページ自体が正しく読み込まれているか確認（通信エラー画面などの誤検知防止）
                if len(body_text.strip()) < 100:
                    print("⚠️ ページの読み込みが不完全なためスキップします")
                    continue

                if SOLD_OUT_MESSAGE in body_text:
                    print(f"変化なし（「{SOLD_OUT_MESSAGE}」のまま）")
                else:
                    # 売り切れ表示が消えて、購入ボタンや空席表示が出ているか確認
                    found = [w for w in AVAILABLE_INDICATORS if w in body_text]
                    if found:
                        print(f"🎉 空席・リセール復活を検知しました！: {found}")
                        msg = (
                            f"🎫 チケットの空席・リセールが復活しました！\n"
                            f"（「{SOLD_OUT_MESSAGE}」が解除されました）\n\n"
                            f"今すぐ購入画面へ：\n{url}"
                        )
                        send_line_notification(msg)
                    else:
                        print("変化なし（購入可能ボタン未表示）")
            except Exception as e:
                print(f"⚠️ エラー: {e}")

            time.sleep(3)

        browser.close()

if __name__ == "__main__":
    main()
