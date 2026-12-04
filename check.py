import os
import re
import time
import unicodedata
import requests
from playwright.sync_api import sync_playwright

LINE_CHANNEL_ACCESS_TOKEN = os.environ["LINE_TOKEN"]
LINE_USER_ID = os.environ["LINE_USER_ID"]

TARGET_URLS = [
    "https://ticket.bleague.jp/clubs/cj/events/cXLgoYboSRTraLvwM6To",
    "https://ticket.bleague.jp/clubs/bl/events/2aINBFWOTOMS5o9W9Ixc",
]

SOLD_OUT_MESSAGES = [
    "現在購入可能な席がありません",
    "予定枚数終了",
    "販売終了",
    "SOLD OUT",
    "完売",
    "受付終了",
]


def normalize_text(text: str) -> str:
    return unicodedata.normalize("NFKC", text).strip()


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
    try:
        dialog = page.locator("[data-scope='dialog'][data-state='open'], [role='dialog']")
        if dialog.count() > 0:
            dialog_text = dialog.first.inner_text(timeout=1000)
            if "Cookie" in dialog_text or "クッキー" in dialog_text:
                words = ["すべて許可", "すべて同意", "同意する", "同意して閉じる", "OK"]
                for btn_word in words:
                    btn = dialog.locator(f"button:has-text('{btn_word}')").first
                    if btn.count() > 0 and btn.is_visible():
                        btn.click()
                        print(f"🍪 Cookieポップアップを閉じました（{btn_word}）")
                        time.sleep(2)
                        return
    except Exception:
        pass


def extract_match_details(text: str, page_title: str) -> str:
    lines = [normalize_text(line) for line in text.splitlines() if normalize_text(line)]

    date_str = ""
    day_str = ""
    time_str = ""
    home_team = ""
    away_team = ""

    for i, line in enumerate(lines):
        if not date_str and re.search(r"^(\d{1,2}/\d{1,2}|\d{1,2}月\d{1,2}日)", line):
            date_match = re.search(r"(\d{1,2}/\d{1,2}|\d{1,2}月\d{1,2}日)", line)
            if date_match:
                date_str = date_match.group(1)

            nearby = " ".join(lines[i : min(len(lines), i + 4)])
            day_match = re.search(r"[月火水木金土日]", nearby)
            if day_match:
                day_str = f"({day_match.group(0)})"
            time_match = re.search(r"\d{1,2}:\d{2}", nearby)
            if time_match:
                time_str = time_match.group(0)

        if not home_team and line.upper() == "HOME":
            for j in range(1, 3):
                if i + j < len(lines):
                    cand = lines[i + j]
                    if cand not in ["確認する", "空席あり", "売切れ", "AWAY", "チケットをさがす"]:
                        home_team = cand
                        break

        if not away_team and line.upper() == "AWAY":
            for j in range(1, 3):
                if i + j < len(lines):
                    cand = lines[i + j]
                    if cand not in ["確認する", "空席あり", "売切れ", "チケットをさがす"]:
                        away_team = cand
                        break

        if not away_team and ("vs" in line.lower()):
            vs_match = re.search(r"(?:(.+?)\s*)?vs\s*(.+)", line, re.IGNORECASE)
            if vs_match:
                if vs_match.group(1) and not home_team:
                    home_team = vs_match.group(1).strip()
                if vs_match.group(2):
                    away_team = vs_match.group(2).strip()

    full_date = f"{date_str}{day_str}"
    if time_str:
        full_date = f"{full_date} {time_str}".strip()

    parts = []
    if full_date:
        parts.append(f"📅 {full_date}")
    if home_team and away_team:
        parts.append(f"🆚 {home_team} vs {away_team}")
    elif away_team:
        parts.append(f"🆚 vs {away_team}")

    if parts:
        return " ｜ ".join(parts)
    if page_title:
        return normalize_text(page_title)
    return "対象試合"


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage"]
        )
        ua = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        )
        context = browser.new_context(
            locale="ja-JP",
            viewport={"width": 1280, "height": 800},
            user_agent=ua
        )
        page = context.new_page()

        for idx, url in enumerate(TARGET_URLS, start=1):
            try:
                print(f"\n--- {idx} / {len(TARGET_URLS)} 試合目をチェック中 ---")
                print(f"URL: {url}")
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
                time.sleep(4)
                close_cookie_popup(page)

                search_btn = page.locator("button:has-text('チケットをさがす'), a:has-text('チケットをさがす')").first
                if search_btn.count() > 0 and search_btn.is_visible():
                    search_btn.click()
                    print("   👉 「チケットをさがす」をクリックしました")
                    time.sleep(3)

                for _ in range(5):
                    page.mouse.wheel(0, 800)
                    time.sleep(0.4)

                body_text = normalize_text(page.inner_text("body"))
                page_title = page.title()
                match_info = extract_match_details(body_text, page_title)
                print(f"対象試合: {match_info}")

                is_sold_out = any(word in body_text for word in SOLD_OUT_MESSAGES)
                has_buy_flow = any(
                    ok in body_text
                    for ok in ["チケット購入に進む", "席種からさがす", "空席あり", "残りわずか", "円/枚"]
                )

                if has_buy_flow and not is_sold_out:
                    print(f"🎉 空席・リセールを検知しました！: {match_info}")
                    msg_lines = [
                        "🏀【B.LEAGUEチケット】空席・リセールを検知しました！",
                        "",
                        "【試合情報】",
                        match_info,
                        "",
                        "【購入画面】",
                        url,
                    ]
                    send_line_notification("\n".join(msg_lines))
                else:
                    print("   ✅ 購入可能な席なし（変化なし）")

            except Exception as e:
                print(f"⚠️ {idx}試合目のチェック中にエラー ({url}): {e}")

            time.sleep(2)

        browser.close()


if __name__ == "__main__":
    main()
