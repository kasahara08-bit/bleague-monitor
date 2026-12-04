import json
import os
import re
import time
from datetime import datetime, timezone, timedelta
import unicodedata
import requests
from playwright.sync_api import sync_playwright

LINE_CHANNEL_ACCESS_TOKEN = os.environ.get("LINE_TOKEN", "")
LINE_USER_ID = os.environ.get("LINE_USER_ID", "")
DISCORD_WEBHOOK_URL = os.environ.get("DISCORD_WEBHOOK", "")

BASE_URL = "https://ticket.bleague.jp/clubs/ir/events"
STATE_FILE = "state.json"

SEAT_LABELS = {
    "コートエンド席3 1列": "1️⃣ HOME側エンド※ベンチ側 1列",
    "コートエンド席4 1列": "2️⃣ HOME側エンド※サイド側 1列",
    "コートサイド席5 1列": "3️⃣ コートサイド 1列",
    "コートエンド席6 1列": "4️⃣ AWEY側エンド※サイド側 1列",
    "コートエンド席7 1列": "5️⃣ AWEY側エンド※ベンチ側 1列",
}

SOLD_OUT_WORDS = [
    "売切れ", "売り切れ", "空席なし", "予定枚数終了",
    "販売終了", "SOLD OUT", "完売", "受付終了"
]


def load_state() -> dict:
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                print(f"📂 前回の履歴を読み込みました: {data}")
                return data
        except Exception as e:
            print(f"⚠️ 履歴読み込みエラー: {e}")
            return {}
    print("📂 初回実行のため履歴ファイルがまだありません")
    return {}


def save_state(state: dict):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    print(f"💾 最新の履歴を保存しました: {state}")


def normalize_text(text: str) -> str:
    return unicodedata.normalize("NFKC", text).strip()


def extract_event_id(url: str, fallback_index: int) -> str:
    """URLから試合固有のID（例: QXSqKYxVn6xVqjfBKt3p）を取り出す"""
    match = re.search(r"/events/([^/?#]+)", url)
    if match:
        return match.group(1)
    return f"match_{fallback_index + 1}"


def send_notifications(message: str):
    if LINE_CHANNEL_ACCESS_TOKEN and LINE_USER_ID:
        try:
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
        except Exception as e:
            print(f"⚠️ LINE通知エラー: {e}")

    if DISCORD_WEBHOOK_URL:
        try:
            res = requests.post(
                DISCORD_WEBHOOK_URL,
                json={"content": message},
                timeout=10
            )
            res.raise_for_status()
            print("✅ Discordに通知を送りました！")
        except Exception as e:
            print(f"⚠️ Discord通知エラー: {e}")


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


def extract_match_details(text: str, match_index: int) -> str:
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
        parts.append(f"🆚 茨城 vs {away_team}")

    if parts:
        return " ｜ ".join(parts) + f"（一覧{match_index + 1}番目）"
    return f"一覧{match_index + 1}番目の試合"


def click_button_by_text(page, text: str, timeout: int = 8000) -> bool:
    close_cookie_popup(page)
    try:
        selector = (
            f"button:has-text('{text}'), "
            f"a:has-text('{text}'), "
            f"[role='button']:has-text('{text}')"
        )
        target = page.locator(selector).first
        target.wait_for(state="visible", timeout=timeout)
        target.click()
        print(f"   👉 「{text}」をクリックしました")
        time.sleep(3)
        return True
    except Exception:
        try:
            target = page.get_by_text(text).first
            target.wait_for(state="visible", timeout=3000)
            target.click()
            print(f"   👉 「{text}」をクリックしました")
            time.sleep(3)
            return True
        except Exception:
            return False


def check_target_seats_from_lines(page) -> dict:
    for _ in range(8):
        page.mouse.wheel(0, 800)
        time.sleep(0.5)

    body_lines = [line.strip() for line in page.inner_text("body").splitlines() if line.strip()]
    print(f"   📄 読み込んだ画面行数: {len(body_lines)} 行")
    detected = {}

    for idx, line in enumerate(body_lines):
        clean_line = normalize_text(line)
        clean_no_space = clean_line.replace(" ", "")

        for seat, display_label in SEAT_LABELS.items():
            if seat in clean_line or seat.replace(" ", "") in clean_no_space:
                next_1 = body_lines[idx + 1] if idx + 1 < len(body_lines) else ""
                next_2 = body_lines[idx + 2] if idx + 2 < len(body_lines) else ""

                print(f"      ・確認: {seat} → [{next_1} / {next_2}]")

                if any(ng in next_1 for ng in SOLD_OUT_WORDS):
                    continue

                check_pair = normalize_text(f"{next_1} {next_2}")
                ok_words = ["円/枚", "円/グループ", "残りわずか", "空席あり", "リセール"]
                if any(ok in check_pair for ok in ok_words):
                    detected[display_label] = f"{display_label}（{next_1} {next_2}）"

    return detected


def main():
    prev_state = load_state()
    new_state = dict(prev_state)
    jst = timezone(timedelta(hours=9))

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

        print(f"一覧ページを開きます: {BASE_URL}")
        page.goto(BASE_URL, wait_until="domcontentloaded", timeout=30000)
        time.sleep(4)
        close_cookie_popup(page)

        confirm_buttons = page.locator("button:has-text('確認する'), a:has-text('確認する')")
        total_matches = confirm_buttons.count()
        print(f"見つかった試合数（確認するボタン）: {total_matches} 件")

        for i in range(total_matches):
            event_id = f"match_{i + 1}"
            try:
                print(f"\n--- {i + 1} / {total_matches} 試合目をチェック中 ---")
                page.goto(BASE_URL, wait_until="domcontentloaded", timeout=30000)
                time.sleep(3)
                close_cookie_popup(page)

                btn = page.locator("button:has-text('確認する'), a:has-text('確認する')").nth(i)
                btn.click()
                time.sleep(4)

                # 移動した先のURLから試合固有のIDを取得
                event_id = extract_event_id(page.url, i)
                prev_labels = set(prev_state.get(event_id, []))

                detail_body = page.inner_text("body")
                match_info = extract_match_details(detail_body, i)
                print(f"対象試合 ({event_id}): {match_info}")

                steps = [
                    "チケットをさがす",
                    "チケット購入に進む",
                    "席種からさがす",
                    "条件を確定して席種一覧に進む",
                ]

                step_success = True
                for step_text in steps:
                    if not click_button_by_text(page, step_text):
                        print(f"   ⏭️ 「{step_text}」に進めないためこの試合をスキップします")
                        step_success = False
                        break

                if not step_success:
                    continue

                time.sleep(3)
                current_hits = check_target_seats_from_lines(page)
                current_labels = set(current_hits.keys())
                new_state[event_id] = sorted(list(current_labels))

                newly_opened = sorted(list(current_labels - prev_labels))
                already_opened = sorted(list(current_labels & prev_labels))

                if newly_opened:
                    current_url = page.url
                    detected_time = datetime.now(jst).strftime("%Y/%m/%d %H:%M:%S")

                    print(f"🎉 新規の指定席を検知しました！: {newly_opened}")
                    print(f"   (前回: {sorted(list(prev_labels))} / 新規: {newly_opened})")

                    title = "🏀【茨城ロボッツ】✨新規空席あり✨ チケット検知！"
                    seat_lines = []
                    for lbl in newly_opened:
                        seat_lines.append(f"🆕【新規】{current_hits[lbl]}")
                    for lbl in already_opened:
                        seat_lines.append(f"・{current_hits[lbl]}")

                    msg_lines = [
                        title,
                        f"⏰ 検知時刻: {detected_time}",
                        "",
                        "【試合情報】",
                        match_info,
                        "",
                        "【対象席種】",
                        "\n".join(seat_lines),
                        "",
                        "【購入画面】",
                        current_url,
                    ]
                    send_notifications("\n".join(msg_lines))
                elif current_labels:
                    print(f"   ℹ️ 空席継続中（新規なしのため通知スキップ）: {sorted(list(current_labels))}")
                else:
                    print("   ✅ 席種一覧まで到達・指定席はすべて「売切れ」（変化なし）")

            except Exception as e:
                print(f"⚠️ {i + 1}試合目のチェック中にエラー ({event_id}): {e}")

            time.sleep(2)

        browser.close()

    save_state(new_state)


if __name__ == "__main__":
    main()
