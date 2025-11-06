# -*- coding: utf-8 -*-
"""
RC-S380 ロガー（カードタッチで Start/End 音）
----------------------------------------------
・カードをかざすと START/END をトグル記録（usage_log.csv）
・利用開始時は start.wav、利用終了時は end.wav を再生（同フォルダ）
・wav が無い/再生失敗時は Windows のビープにフォールバック
・users.csv（IDm,氏名）で氏名を紐づけ（無ければ空欄）

使い方:
  py rc_s380_logger_beep.py
"""

import csv, json, os, time, threading
from datetime import datetime

# nfcpy が必要
try:
    import nfc
except ImportError:
    print("nfcpy がインストールされていません。'py -m pip install nfcpy' を実行してください。")
    raise

# winsound は Windows 標準
try:
    import winsound
except Exception:
    winsound = None

BASE_DIR   = os.path.dirname(os.path.abspath(__file__))
USERS_CSV  = os.path.join(BASE_DIR, "users.csv")     # 形式: IDm,氏名
LOG_CSV    = os.path.join(BASE_DIR, "usage_log.csv") # 形式: 日時,カードID,氏名,動作
STATE_JSON = os.path.join(BASE_DIR, "session_state.json")

SOUND_START = os.path.join(BASE_DIR, "start.wav")
SOUND_END   = os.path.join(BASE_DIR, "end.wav")

DEBOUNCE_SEC = 1.5  # 連続タッチのチャタリング対策（秒）

def play_sound(path: str):
    """非同期で wav を再生。無ければビープにフォールバック。"""
    if not winsound:
        return
    try:
        if os.path.exists(path):
            winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC)
        else:
            winsound.MessageBeep(winsound.MB_ICONASTERISK)
    except Exception:
        try:
            winsound.MessageBeep()
        except Exception:
            pass

def load_users():
    """users.csv: IDm,氏名 を読み込む（IDmは大文字化）。"""
    mapping = {}
    if os.path.exists(USERS_CSV):
        # CP932/UTF-8(BOM) の両対応
        for enc in ("cp932", "utf-8-sig", "utf-8"):
            try:
                with open(USERS_CSV, "r", encoding=enc, newline="") as f:
                    for row in csv.reader(f):
                        if len(row) >= 2:
                            mapping[(row[0] or "").strip().upper()] = (row[1] or "").strip()
                break
            except Exception:
                mapping = {}
                continue
    return mapping

def ensure_log_header():
    """usage_log.csv が無ければヘッダ行を作成。"""
    if not os.path.exists(LOG_CSV) or os.path.getsize(LOG_CSV) == 0:
        with open(LOG_CSV, "w", newline="", encoding="cp932", errors="replace") as f:
            w = csv.writer(f)
            w.writerow(["日時", "カードID", "氏名", "動作"])

def save_log(idm, name, action):
    """ログ追記（CP932で書き込み。Web側はCP932/UTF-8両対応読み込みにしてある）。"""
    now = datetime.now()
    with open(LOG_CSV, "a", newline="", encoding="cp932", errors="replace") as f:
        w = csv.writer(f)
        w.writerow([now.strftime("%Y-%m-%d %H:%M:%S"), idm, name, action])

def load_state():
    if os.path.exists(STATE_JSON):
        try:
            with open(STATE_JSON, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}

def save_state(state):
    try:
        with open(STATE_JSON, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

def get_idm(tag):
    """タグから IDm/UID を16進大文字で取得。"""
    try:
        if hasattr(tag, "idm") and isinstance(tag.idm, (bytes, bytearray)):
            return tag.idm.hex().upper()
        if hasattr(tag, "identifier") and isinstance(tag.identifier, (bytes, bytearray)):
            return tag.identifier.hex().upper()
    except Exception:
        pass
    return ""

def main():
    print("RC-S380 ロガー（Start/End 音）起動: カードをタッチしてください (Ctrl+C で終了)")
    users = load_users()
    state = load_state()
    last_touch = {}  # {idm: last_time}

    ensure_log_header()

    try:
        clf = nfc.ContactlessFrontend('usb')
    except Exception:
        print("RC-S380 が見つかりません。Zadig で libusbK ドライバに変更済みか確認してください。")
        return

    def on_connect(tag):
        idm = get_idm(tag)
        if not idm:
            print("非対応のカードです。")
            return True

        # デバウンス
        now_ts = time.time()
        if now_ts - last_touch.get(idm, 0.0) < DEBOUNCE_SEC:
            return True
        last_touch[idm] = now_ts

        name = users.get(idm, "")
        nowt = datetime.now().strftime("%H:%M:%S")

        # トグル：同じIDが「利用開始」状態なら終了、それ以外は開始
        if state.get(idm) == "利用開始":
            action = "利用終了"
            state.pop(idm, None)
            print(f"[{nowt}] 利用終了 - {name or idm}")
            # 終了音
            threading.Thread(target=play_sound, args=(SOUND_END,), daemon=True).start()
        else:
            action = "利用開始"
            state[idm] = "利用開始"
            print(f"[{nowt}] 利用開始 - {name or idm}")
            # 開始音
            threading.Thread(target=play_sound, args=(SOUND_START,), daemon=True).start()

        save_log(idm, name, action)
        save_state(state)
        return True  # 1回で接続解除

    try:
        while True:
            clf.connect(rdwr={'on-connect': on_connect, 'beep-on-connect': False})
            time.sleep(0.05)
    except KeyboardInterrupt:
        print("\n終了します。")
    finally:
        try:
            clf.close()
        except Exception:
            pass

if __name__ == "__main__":
    main()
