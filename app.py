# Flaskアプリ（ID.csv & Master.csv & phs.csv 連携：社員番号ベース / 履歴表示 / チーム利用グラフ）
# 仕様まとめ（列定義）
# - usage_log.csv : 日時, カードID, 氏名(不要でも可), 動作(利用開始/利用終了)
# - ID.csv        : B=社員番号, D=ID1, E=ID2        ← カードIDは D/E を探索して社員番号を取得
# - Master.csv    : A=社員番号, B=氏名, E=部署, F=グループ, G=チーム
# - phs.csv       : B=PHS番号,  C=社員番号          ← 社員番号→PHS番号
# 表示（現在/履歴 共通の項目）: 部署 / グループ / チーム / 氏名 / 社員番号 / PHS番号 / 利用開始(=日時) / 経過時間(履歴は"-")

from flask import Flask, render_template_string
import csv, os
from datetime import datetime, timedelta, timezone
from typing import List, Dict, Any, Tuple

JST = timezone(timedelta(hours=9))
LOG_CSV = os.environ.get("USAGE_LOG_CSV", "usage_log.csv")
REFRESH_SEC = int(os.environ.get("REFRESH_SEC", 10))

app = Flask(__name__)

# ---------- HTMLテンプレート ----------
BASE_HTML = r"""
<!DOCTYPE html>
<html lang="ja">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  {% if refresh_sec %}<meta http-equiv="refresh" content="{{ refresh_sec }}"/>{% endif %}
  <title>{{ title }}</title>
  <style>
    body{margin:0;padding:28px;font-family:system-ui,'Noto Sans JP',Meiryo,sans-serif;background:#0e1116;color:#e5e7eb}
    .shell{max-width:1280px;margin:0 auto}
    .navbar{background:#151a21;padding:14px;border-radius:10px;margin-bottom:20px;display:flex;gap:12px;flex-wrap:wrap}
    .navbar a{color:#e5e7eb;text-decoration:none;padding:8px 12px;border:1px solid #232933;border-radius:8px;background:#1e2633}
    table{border-collapse:collapse;width:100%;border:1px solid #232933;border-radius:10px;overflow:hidden}
    th,td{border-bottom:1px solid #232933;padding:10px 12px;font-size:14px}
    th{background:#1a202c;text-align:left}
    tr:nth-child(even){background:#101721}
    tr:hover{background:#182230}
    .badge{display:inline-block;padding:3px 10px;border-radius:999px;font-size:12px;background:#1f2937}
    .warn{color:#f59e0b;font-weight:600}
    .ok{color:#19c37d;font-weight:600}
    .empty{border:1px dashed #232933;padding:20px;border-radius:12px;background:#151a21;text-align:center}
    .muted{color:#9aa0a6}
  </style>
</head>
<body>
  <div class="shell">
    <div class="navbar">
      <a href="/">現在の使用状況</a>
      <a href="/history">履歴（最新200件）</a>
      <a href="/stats">チーム利用グラフ</a>
    </div>

    <h2>{{ title }}</h2>
    <div class="muted">{{ subtitle }}</div>
    <div style="margin-top:10px">{{ body|safe }}</div>
  </div>
</body>
</html>
"""

INDEX_BODY = r"""
{% if rows %}
<table>
  <thead>
    <tr>
      <th>部署</th>
      <th>グループ</th>
      <th>チーム</th>
      <th>氏名</th>
      <th>社員番号</th>
      <th>PHS番号</th>
      <th>利用開始</th>
      <th>経過時間</th>
    </tr>
  </thead>
  <tbody>
  {% for r in rows %}
    {% set warn = (r.duration_min|int) >= 30 %}
    <tr>
      <td>{{ r.department or '' }}</td>
      <td>{{ r.group or '' }}</td>
      <td>{{ r.team or '' }}</td>
      <td>{{ r.name or '（未登録）' }}</td>
      <td>{{ r.emp_no or '' }}</td>
      <td>{{ r.phs or '' }}</td>
      <td>{{ r.start_local }}</td>
      <td class="badge {{ 'warn' if warn else 'ok' }}">{{ r.duration_hm }}</td>
    </tr>
  {% endfor %}
  </tbody>
</table>
{% else %}
<div class="empty">現在、使用中のユーザーはいません。</div>
{% endif %}
"""

HISTORY_BODY = r"""
{% if rows %}
<table>
  <thead>
    <tr>
      <th>日時</th>
      <th>部署</th>
      <th>グループ</th>
      <th>チーム</th>
      <th>氏名</th>
      <th>社員番号</th>
      <th>動作</th>
    </tr>
  </thead>
  <tbody>
  {% for r in rows %}
    <tr>
      <td>{{ r.dt_local }}</td>
      <td>{{ r.department or '' }}</td>
      <td>{{ r.group or '' }}</td>
      <td>{{ r.team or '' }}</td>
      <td>{{ r.name or '（未登録）' }}</td>
      <td>{{ r.emp_no or '' }}</td>
      <td>{{ r.action }}</td>
    </tr>
  {% endfor %}
  </tbody>
</table>
{% else %}
<div class="empty">履歴がありません。まずはロガーで記録を作成してください。</div>
{% endif %}
"""

STATS_BODY = r"""
<div class="muted" style="margin-bottom:10px">使用ログからチーム別の累計利用時間（分）を集計して表示します。</div>
<canvas id="chart" height="120"></canvas>
<script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
<script>
  const labels = {{ labels|tojson }};
  const data = {{ data|tojson }};
  const ctx = document.getElementById('chart').getContext('2d');
  new Chart(ctx, {
    type: 'bar',
    data: { labels, datasets: [{ label: '累計利用時間（分）', data }] },
    options: { responsive: true, plugins: { legend: { display: true } }, scales: { y: { beginAtZero: true } } }
  });
</script>
"""

# ---------- CSV読み取り ----------
def read_log_rows(max_rows: int | None = 100) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    if not os.path.exists(LOG_CSV):
        return rows

    for enc in ("cp932", "utf-8-sig", "utf-8"):
        try:
            with open(LOG_CSV, "r", encoding=enc, newline="") as f:
                reader = csv.reader(f)
                headers = next(reader, None)
                if not headers:
                    return []
                def idx(cands):
                    for c in cands:
                        if c in headers:
                            return headers.index(c)
                    return -1
                i_dt = idx(["日時","datetime"])
                i_idm = idx(["カードID","idm"])
                i_name = idx(["氏名","name"])
                i_action = idx(["動作","action"])
                if i_dt < 0:
                    continue
                for row in reader:
                    try:
                        dt = datetime.strptime(row[i_dt], "%Y-%m-%d %H:%M:%S").replace(tzinfo=JST)
                        rows.append({
                            "dt": dt,
                            "idm": (row[i_idm] if i_idm>=0 else '').strip().upper(),
                            "name": (row[i_name] if i_name>=0 else '').strip(),
                            "action": (row[i_action] if i_action>=0 else '').strip(),
                        })
                    except Exception:
                        continue
            break
        except Exception:
            continue
    rows.sort(key=lambda x: x["dt"], reverse=True)
    if max_rows:
        rows = rows[:max_rows]
    return rows

# ---------- 参照テーブル読込（社員番号ベース） ----------
# ID.csv: B=社員番号, D=ID1, E=ID2 → {カードID(hex大文字): 社員番号}
def load_id_to_empno() -> Dict[str, str]:
    mapping: Dict[str, str] = {}
    if not os.path.exists("ID.csv"):
        return mapping
    for enc in ("cp932","utf-8-sig","utf-8"):
        try:
            with open("ID.csv","r",encoding=enc,newline="") as f:
                for row in csv.reader(f):
                    # E列まで最低5列必要: A,B,C,D,E …だがB/D/Eだけ使う
                    if len(row) < 5:
                        continue
                    emp_no = (row[1] or '').strip()         # B列=社員番号
                    for idx in (3, 4):                      # D,E 列のカードIDを探索
                        card_id = (row[idx] or '').strip().upper()
                        if card_id and emp_no:
                            mapping[card_id] = emp_no
            break
        except Exception:
            continue
    return mapping

# Master.csv: A=社員番号, B=氏名, E=部署, F=グループ, G=チーム → {社員番号: プロフィール}
def load_master_by_empno() -> Dict[str, Dict[str,str]]:
    profs: Dict[str, Dict[str,str]] = {}
    if not os.path.exists("Master.csv"):
        return profs
    for enc in ("cp932","utf-8-sig","utf-8"):
        try:
            with open("Master.csv","r",encoding=enc,newline="") as f:
                for row in csv.reader(f):
                    if len(row) < 7:
                        continue
                    emp_no = (row[0] or '').strip()  # A
                    name   = (row[1] or '').strip()  # B
                    dept   = (row[4] or '').strip()  # E
                    group  = (row[5] or '').strip()  # F
                    team   = (row[6] or '').strip()  # G
                    if emp_no:
                        profs[emp_no] = {
                            'name': name,
                            'department': dept,
                            'group': group,
                            'team': team,
                        }
            break
        except Exception:
            continue
    return profs

# phs.csv: B=PHS番号, C=社員番号 → {社員番号: PHS番号}
def load_phs_by_empno() -> Dict[str, str]:
    mapping: Dict[str, str] = {}
    if not os.path.exists("phs.csv"):
        return mapping
    for enc in ("cp932", "utf-8-sig", "utf-8"):
        try:
            with open("phs.csv", "r", encoding=enc, newline="") as f:
                for row in csv.reader(f):
                    if len(row) < 3:
                        continue
                    phs   = (row[1] or "").strip()  # B
                    empno = (row[2] or "").strip()  # C
                    if empno:
                        mapping[empno] = phs
            break
        except Exception:
            continue
    return mapping

# ---------- 集計: 現在使用中 ----------
def current_users() -> List[Dict[str, Any]]:
    rows = read_log_rows(1000)
    latest_by_idm: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        idm = r['idm']
        if idm and idm not in latest_by_idm:
            latest_by_idm[idm] = r

    id2emp = load_id_to_empno()
    master = load_master_by_empno()
    phsmap = load_phs_by_empno()
    now = datetime.now(JST)

    results: List[Dict[str, Any]] = []
    for idm, r in latest_by_idm.items():
        if r['action'] in ('利用開始','START','Start'):
            start_dt = r['dt']
            dur = now - start_dt
            h = int(dur.total_seconds() // 3600)
            m = int((dur.total_seconds() % 3600) // 60)
            emp_no = id2emp.get(idm, '')
            prof = master.get(emp_no, {})
            name = prof.get('name', r.get('name',''))
            results.append({
                'idm': idm,
                'emp_no': emp_no,
                'name': name,
                'department': prof.get('department',''),
                'group': prof.get('group',''),
                'team': prof.get('team',''),
                'phs': phsmap.get(emp_no, ''),   # 社員番号→PHS
                'start': start_dt,
                'start_local': start_dt.strftime('%Y-%m-%d %H:%M:%S'),
                'duration_hm': f"{h}時間{m}分" if h else f"{m}分",
                'duration_min': int(dur.total_seconds() // 60),
            })
    results.sort(key=lambda x: x['start'])
    return results

# ---------- 集計: 履歴（同じ項目で表示。PHSは履歴表に出さない仕様） ----------
def history_rows(limit: int = 200) -> List[Dict[str,Any]]:
    base = read_log_rows(max_rows=None)
    id2emp = load_id_to_empno()
    master = load_master_by_empno()
    out: List[Dict[str,Any]] = []
    for r in base:
        idm = r['idm']
        emp_no = id2emp.get(idm, '')
        prof = master.get(emp_no, {})
        name = prof.get('name', r.get('name',''))
        out.append({
            'dt': r['dt'],
            'dt_local': r['dt'].strftime('%Y-%m-%d %H:%M:%S'),
            'idm': idm,
            'emp_no': emp_no,
            'name': name,
            'department': prof.get('department',''),
            'group': prof.get('group',''),
            'team': prof.get('team',''),
            'action': r.get('action',''),
        })
    out.sort(key=lambda x: x['dt'], reverse=True)
    return out[:limit]

# ---------- 集計: チーム別利用時間（分） ----------
def team_usage_minutes() -> List[Tuple[str,int]]:
    logs = read_log_rows(max_rows=None)
    id2emp = load_id_to_empno()
    master = load_master_by_empno()

    logs.sort(key=lambda r: r['dt'])  # 古い順
    open_sessions: Dict[str, datetime] = {}
    team_totals: Dict[str, int] = {}

    for r in logs:
        idm = r['idm']
        action = r.get('action','')
        if action in ('利用開始','START','Start'):
            open_sessions[idm] = r['dt']
        elif action in ('利用終了','END','End'):
            start_dt = open_sessions.pop(idm, None)
            if start_dt:
                minutes = int((r['dt'] - start_dt).total_seconds() // 60)
                emp_no = id2emp.get(idm, '')
                team = master.get(emp_no, {}).get('team','') or '未設定'
                team_totals[team] = team_totals.get(team, 0) + max(0, minutes)

    # 未終了セッションは現在時刻までで加算
    now = datetime.now(JST)
    for idm, start_dt in open_sessions.items():
        minutes = int((now - start_dt).total_seconds() // 60)
        emp_no = id2emp.get(idm, '')
        team = master.get(emp_no, {}).get('team','') or '未設定'
        team_totals[team] = team_totals.get(team, 0) + max(0, minutes)

    items = sorted(team_totals.items(), key=lambda x: x[1], reverse=True)
    return items

# ---------- ルーティング ----------
@app.route('/')
def index():
    rows = current_users()
    body = render_template_string(INDEX_BODY, rows=rows)
    html = render_template_string(
        BASE_HTML,
        title='マイクロスコープ利用状況（現在）',
        subtitle='参照: ID.csv(B,D,E), Master.csv(A,B,E,F,G), phs.csv(B,C) / ログ: ' + os.path.abspath(LOG_CSV),
        body=body,
        refresh_sec=REFRESH_SEC,
    )
    return html

@app.route('/history')
def history():
    rows = history_rows(limit=200)
    body = render_template_string(HISTORY_BODY, rows=rows)
    html = render_template_string(
        BASE_HTML,
        title='マイクロスコープ利用履歴（最新200件）',
        subtitle='ログ: ' + os.path.abspath(LOG_CSV),
        body=body,
        refresh_sec=REFRESH_SEC,
    )
    return html

@app.route('/stats')
def stats():
    items = team_usage_minutes()
    labels = [k for k,_ in items]
    data = [v for _,v in items]
    body = render_template_string(STATS_BODY, labels=labels, data=data)
    html = render_template_string(
        BASE_HTML,
        title='チーム別 累計利用時間（分）',
        subtitle='START/END を突き合わせて集計。未終了セッションは現在時刻までカウント。',
        body=body,
        refresh_sec=0,
    )
    return html

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=8000, debug=False)
