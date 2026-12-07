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

# 監視する試合URLリスト
TARGET_URLS = [
    "https://ticket.bleague.jp/clubs/cj/events/cXLgoYboSRTraLvwM6To",
    "https://ticket.bleague.jp/clubs/bl/events/2aINBFWOTOMS5o9W9Ixc",
]

STATE_FILE = "state.json"

# 生存確認（ヘルスチェック）を送る日本時間の「時」（10 = 毎朝10時以降の初回巡回時に1日1回送信）
HEARTBEAT_HOUR = 10

SOLD_OUT_WORDS = [
    "売切れ", "売り切れ", "空席なし", "予定枚数終了",
    "販売終了", "SOLD OUT", "完売", "受付終了"
]

AVAILABLE_WORDS = [
    "円/枚", "円/グループ", "残りわずか", "空席あり", "リセール"
]

# 席種名ではない画面上のボタン・見出し等を除外するリスト
IGNORE_SEAT_NAMES = [
    "条件を確定して席種一覧に進む", "チケットをさがす", "チケット購入に進む",
    "席種からさがす", "座席を選択する", "席種一覧", "販売状況", "料金",
    "戻る", "閉じる", "次へ", "ログイン", "会員登録", "カートを見る"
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
    """URLから試合固有のIDを取り出す"""
    match = re.search(r"/events/([^/?#]+)", url)
    if match:
        return match.group(1)
    return f"event_{fallback_index + 1}"


def send_line(message: str):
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


def send_discord(message: str):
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


def extract_match_details(text: str, url: str) -> str:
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
                    if cand not in ["確認する", "空席あり", "売切れ", "AWAY", "チケットをさがす"]:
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
    return url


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


def is_valid_seat_name(text: str) -> bool:
    """直前の行が席種名として妥当かどうかを判定する"""
    if not text or len(text) < 2 or len(text) > 40:
        return False
    if text in IGNORE_SEAT_NAMES:
        return False
    if any(w in text for w in SOLD_OUT_WORDS + AVAILABLE_WORDS):
        return False
    if re.fullmatch(r"[\d,円/枚グループ\s\-〜~()（）]+", text):
        return False
    return True


def check_all_seats_from_lines(page) -> dict:
    """席種に関わらず、画面上で購入可能になっているすべての席種を検出する"""
    for _ in range(10):
        page.mouse.wheel(0, 800)
        time.sleep(0.4)

    body_lines = [normalize_text(line) for line in page.inner_text("body").splitlines() if normalize_text(line)]
    print(f"   📄 読み込んだ画面行数: {len(body_lines)} 行")
    detected = {}

    for idx, line in enumerate(body_lines):
        if any(ok in line for ok in AVAILABLE_WORDS) and not any(ng in line for ng in SOLD_OUT_WORDS):
            seat_name = ""
            status_parts = [line]

            if idx - 1 >= 0 and is_valid_seat_name(body_lines[idx - 1]):
                seat_name = body_lines[idx - 1]
                if idx + 1 < len(body_lines) and any(ok in body_lines[idx + 1] for ok in AVAILABLE_WORDS):
                    status_parts.append(body_lines[idx + 1])
            elif idx - 2 >= 0 and is_valid_seat_name(body_lines[idx - 2]):
                prev_1 = body_lines[idx - 1]
                if not any(ng in prev_1 for ng in SOLD_OUT_WORDS):
                    seat_name = body_lines[idx - 2]
                    status_parts = [prev_1, line]

            if seat_name and seat_name not in detected:
                status_text = " ".join(status_parts)
                detected[seat_name] = f"🎫 {seat_name}（{status_text}）"
                print(f"      ・空席検知: {seat_name} → [{status_text}]")

    return detected


def main():
    prev_state = load_state()
    new_state = {}
    jst = timezone(timedelta(hours=9))
    checked_matches_count = 0
    total_matches = len(TARGET_URLS)
    monitored_matches = []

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

        for i, target_url in enumerate(TARGET_URLS):
            event_id = extract_event_id(target_url, i)
            prev_seats = set(prev_state.get(event_id, []))

            try:
                print(f"\n--- {i + 1} / {total_matches} 試合目をチェック中 ({event_id}) ---")
                print(f"URL: {target_url}")
                page.goto(target_url, wait_until="domcontentloaded", timeout=30000)
                time.sleep(4)
                close_cookie_popup(page)

                detail_body = page.inner_text("body")
                match_info = extract_match_details(detail_body, target_url)
                print(f"対象試合: {match_info}")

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
                    new_state[event_id] = list(prev_seats)
                    monitored_matches.append(f"・{match_info}（⚠️ 席種一覧に到達不可）")
                    continue

                time.sleep(3)
                checked_matches_count += 1
                current_hits = check_all_seats_from_lines(page)
                current_seats = set(current_hits.keys())
                new_state[event_id] = sorted(list(current_seats))

                status_summary = f"空席 {len(current_seats)} 席種" if current_seats else "売切れ"
                monitored_matches.append(f"・{match_info}（{status_summary}）")

                newly_opened = sorted(list(current_seats - prev_seats))
                already_opened = sorted(list(current_seats & prev_seats))

                if newly_opened:
                    current_url = page.url
                    detected_time = datetime.now(jst).strftime("%Y/%m/%d %H:%M:%S")

                    print(f"🎉 新規の空席を検知しました！: {newly_opened}")

                    title = "🏀【Bリーグ・全席種監視】✨新規空席あり✨ チケット検知！"
                    seat_lines = []
                    for s in newly_opened:
                        seat_lines.append(f"🆕【新規】{current_hits[s]}")
                    for s in already_opened:
                        seat_lines.append(f"・{current_hits[s]}")

                    msg_lines = [
                        title,
                        f"⏰ 検知時刻: {detected_time}",
                        "",
                        "【試合情報】",
                        match_info,
                        "",
                        "【購入可能な席種】",
                        "\n".join(seat_lines),
                        "",
                        "【購入画面】",
                        current_url,
                    ]
                    message = "\n".join(msg_lines)
                    send_discord(message)
                    send_line(message)
                elif current_seats:
                    print(f"   ℹ️ 空席継続中（新規なしのため通知スキップ）: {len(current_seats)} 席種")
                else:
                    print("   ✅ 席種一覧まで到達・全席種「売切れ」（変化なし）")

            except Exception as e:
                print(f"⚠️ {i + 1}試合目のチェック中にエラー ({event_id}): {e}")
                new_state[event_id] = list(prev_seats)
                monitored_matches.append(f"・{target_url}（⚠️ エラー）")

            time.sleep(2)

        browser.close()

    # --- 1日1回の生存確認（ヘルスチェック） ---
    now_jst = datetime.now(jst)
    today_str = now_jst.strftime("%Y-%m-%d")
    last_heartbeat = prev_state.get("_last_heartbeat_date", "")

    if now_jst.hour >= HEARTBEAT_HOUR and last_heartbeat != today_str:
        matches_text = "\n".join(monitored_matches) if monitored_matches else "・取得なし"
        heartbeat_msg = (
            f"💚【Bリーグ全席種監視・生存確認】正常に稼働中です\n"
            f"⏰ 確認時刻: {now_jst.strftime('%Y/%m/%d %H:%M:%S')}\n"
            f"📋 チェック完了: {checked_matches_count} / {total_matches} 件\n"
            f"🎯 監視対象: 全席種（売切れからの復活を5分おきに監視中）\n\n"
            f"【監視中の試合一覧】\n"
            f"{matches_text}"
        )
        send_discord(heartbeat_msg)
        send_line(heartbeat_msg)
        new_state["_last_heartbeat_date"] = today_str
        print(f"💚 本日（{today_str}）の生存確認通知を送信しました")
    elif last_heartbeat:
        new_state["_last_heartbeat_date"] = last_heartbeat

    save_state(new_state)


if __name__ == "__main__":
    main()
# END
