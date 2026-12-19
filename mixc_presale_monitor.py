#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""万象城影院预售监控（猫眼数据源）

监控指定影院在猫眼上的排片/预售情况：某部电影一开预售（影院出现场次），
或者出现新场次，就通过邮件 / 推送 Webhook / 桌面提示音通知你。

用法示例：
    # 看看城市里有哪些"万象"影院，拿到影院 id
    python mixc_presale_monitor.py --city 南京 --list-cinemas 万象

    # 监控：每 5 分钟查一次，发现新场次就发邮件
    python mixc_presale_monitor.py --cinema-id 42180 --interval 300

    # 只关注某部电影（名字包含即可），首次运行把当前场次当基线不通知
    python mixc_presale_monitor.py --cinema-id 42180 --movie 复仇者

通知配置写在 mixc_config.json（同目录），也可以复制 example 后修改：
{
  "email": {
    "smtp_host": "smtp.qq.com",
    "smtp_port": 465,
    "use_ssl": true,
    "user": "you@qq.com",
    "password": "邮箱授权码",
    "to": ["you@qq.com"]
  },
  "webhook": "https://sctapi.ftqq.com/XXXX.send?title={title}&desp={body}"
}
webhook 里的 {title} / {body} 会被 URL 编码后替换；也可以写 Bark / 企业微信机器人地址。
仅依赖 Python 标准库，Python 3.7+ 可用。
"""

import argparse
import json
import os
import re
import smtplib
import ssl
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from email.message import EmailMessage

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(BASE_DIR, "mixc_state.json")
CONFIG_FILE = os.path.join(BASE_DIR, "mixc_config.json")

UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) "
      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1")
HEADERS = {
    "User-Agent": UA,
    "Referer": "https://m.maoyan.com/",
    "Accept": "application/json, text/javascript, */*; q=0.01",
}


# ---------------------------------------------------------------- 网络请求
def http_get_json(url, timeout=20):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    return json.loads(raw.decode("utf-8", "replace"))


# ---------------------------------------------------------------- 猫眼接口
def get_city_id(city):
    """city 可以是数字 id、城市名或拼音。"""
    if str(city).isdigit():
        return int(city)
    data = http_get_json("https://m.maoyan.com/dianying/cities.json")
    for c in data.get("cts", []):
        if city in (c.get("nm"), c.get("py")):
            return int(c["id"])
    raise SystemExit("找不到城市: %s（试试拼音，例如 nanjing）" % city)


def list_cinemas(city_id, keyword, max_pages=20):
    """分页拉取城市影院列表，按名称关键字过滤。"""
    found = []
    for page in range(max_pages):
        url = ("https://m.maoyan.com/ajax/cinemaList?cityId=%d&offset=%d&limit=50&orderType=0"
               % (city_id, page * 50))
        data = http_get_json(url)
        cinemas = data.get("cinemas") or []
        if not cinemas:
            break
        for c in cinemas:
            if keyword in (c.get("nm") or ""):
                found.append(c)
        if len(cinemas) < 50:
            break
    return found


def fetch_cinema_shows(cinema_id):
    """返回 {movie_name: {"id": mid, "dates": {date: [show, ...]}}}"""
    data = http_get_json("https://m.maoyan.com/ajax/cinemaDetail?cinemaId=%s" % cinema_id)
    show_data = data.get("showData") or {}
    result = {}
    for m in show_data.get("movies") or []:
        name = m.get("nm") or str(m.get("id"))
        entry = {"id": m.get("id"), "dates": {}}
        for show in m.get("shows") or []:
            date = show.get("showDate") or ""
            times = []
            for p in show.get("plist") or []:
                times.append({
                    "time": p.get("tm") or "",
                    "hall": p.get("th") or "",
                    "type": p.get("tp") or "",
                    "lang": p.get("lang") or "",
                    "seq": p.get("seqNo") or "",
                    "dt": p.get("dt") or date,
                })
            entry["dates"][date] = times
        result[name] = entry
    return show_data.get("cinemaName") or "", result


def flatten(snapshot):
    """把快照拍平成 {(电影, 日期, 时间, 影厅): 场次信息}"""
    flat = {}
    for movie, entry in snapshot.items():
        for date, times in entry["dates"].items():
            for t in times:
                key = "%s|%s|%s|%s" % (movie, t["dt"] or date, t["time"], t["hall"])
                flat[key] = t
    return flat


# ---------------------------------------------------------------- 通知
def format_event_lines(events):
    lines = []
    for movie, date, t in events:
        lines.append("· %s  %s %s  %s  %s" % (movie, date, t["time"], t["hall"], t["type"]))
    return "\n".join(lines)


def notify_email(cfg, subject, body):
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = cfg["user"]
    msg["To"] = ", ".join(cfg["to"])
    msg.set_content(body)
    port = int(cfg.get("smtp_port", 465))
    ctx = ssl.create_default_context()
    if cfg.get("use_ssl", True):
        with smtplib.SMTP_SSL(cfg["smtp_host"], port, context=ctx, timeout=30) as s:
            s.login(cfg["user"], cfg["password"])
            s.send_message(msg)
    else:
        with smtplib.SMTP(cfg["smtp_host"], port, timeout=30) as s:
            s.starttls(context=ctx)
            s.login(cfg["user"], cfg["password"])
            s.send_message(msg)


def notify_webhook(url, title, body):
    url = url.replace("{title}", urllib.parse.quote(title))
    url = url.replace("{body}", urllib.parse.quote(body[:1800]))
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=20) as resp:
        resp.read()


def notify_desktop(title, body):
    # 提示音 + 控制台；Windows 上额外弹一个 toast（失败不影响主流程）
    try:
        import winsound
        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
    except Exception:
        sys.stdout.write("\a")
    if os.name == "nt":
        safe = (title + " " + body.replace("\n", " ").replace("'", "")[:300])
        ps = ("[reflection.assembly]::LoadWithPartialName('System.Windows.Forms');"
              "$n=New-Object System.Windows.Forms.NotifyIcon;"
              "$n.Icon=[System.Drawing.SystemIcons]::Information;"
              "$n.Visible=$true;"
              "$n.ShowBalloonTip(10000,'%s','%s',"
              "[System.Windows.Forms.ToolTipIcon]::Info)" % (title.replace("'", ""), safe))
        try:
            import subprocess
            subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                           timeout=15, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except Exception:
            pass


def send_all(config, title, body, cli_email=False):
    print("\n[通知] %s\n%s" % (title, body))
    failed = []
    email_cfg = config.get("email")
    if email_cfg and (cli_email or email_cfg.get("enabled", True)):
        try:
            notify_email(email_cfg, title, body)
            print("[通知] 邮件已发送 -> %s" % ", ".join(email_cfg["to"]))
        except Exception as e:
            print("[通知] 邮件发送失败: %s" % e)
            failed.append("email")
    webhook = config.get("webhook")
    if webhook:
        try:
            notify_webhook(webhook, title, body)
            print("[通知] Webhook 已推送")
        except Exception as e:
            print("[通知] Webhook 推送失败: %s" % e)
            failed.append("webhook")
    notify_desktop(title, body)
    # 有配置的通知渠道全部失败时让退出码非 0，工作流会标红，便于发现问题
    configured = [c for c in (email_cfg, webhook) if c]
    if configured and len(failed) == len(configured):
        sys.exit(1)


# ---------------------------------------------------------------- 状态
def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------- 主流程
def check_once(args, config, state):
    cinema_name, snapshot = fetch_cinema_shows(args.cinema_id)
    if args.movie:
        snapshot = {k: v for k, v in snapshot.items() if args.movie in k}

    flat = flatten(snapshot)
    key = str(args.cinema_id)
    seen = set((state.get(key) or {}).get("seen") or [])

    events = []
    for k, t in flat.items():
        if k not in seen:
            movie, date, _, _ = k.split("|")
            events.append((movie, date, t))

    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if events:
        events.sort(key=lambda e: (e[0], e[1], e[2]["time"]))
        title = "%s 预售有新场次（%d 场）" % (cinema_name or args.cinema_id, len(events))
        body = "%s\n影院: %s\n\n%s" % (ts, cinema_name, format_event_lines(events))
        send_all(config, title, body)
    else:
        print("[%s] %s 无新场次（当前共 %d 场）" % (ts, cinema_name or args.cinema_id, len(flat)))

    state[key] = {
        "cinema_name": cinema_name,
        # 合并而不是覆盖：不同 --movie 查询之间不会互相抹掉状态
        "seen": sorted(seen | set(flat.keys())),
        "updated_at": ts,
    }
    save_state(state)
    return len(events)


def main():
    ap = argparse.ArgumentParser(description="万象城影院预售监控（猫眼）")
    ap.add_argument("--city", default="南京", help="城市名/拼音/城市 id，默认 南京")
    ap.add_argument("--list-cinemas", metavar="关键字",
                    help="只列出城市里名称包含关键字的影院（例如 万象），然后退出")
    ap.add_argument("--cinema-id", help="要监控的影院 id（猫眼）")
    ap.add_argument("--movie", help="只看名字包含该关键字的电影")
    ap.add_argument("--interval", type=int, default=300, help="轮询间隔秒数，默认 300")
    ap.add_argument("--once", action="store_true", help="只查一次就退出")
    ap.add_argument("--reset", action="store_true", help="清空已见场次状态，下次运行全部当作新场次")
    ap.add_argument("--no-email", action="store_true", help="本次不发送邮件（仍会打印/提示音）")
    ap.add_argument("--test-email", action="store_true", help="发一封测试邮件后退出，用于验证通知配置")
    args = ap.parse_args()

    if args.reset and os.path.exists(STATE_FILE):
        os.remove(STATE_FILE)

    if args.list_cinemas:
        city_id = get_city_id(args.city)
        cinemas = list_cinemas(city_id, args.list_cinemas)
        if not cinemas:
            print("城市 %s 中没有名称包含“%s”的影院" % (args.city, args.list_cinemas))
        for c in cinemas:
            print("id=%-8s %s\n          %s" % (c.get("id"), c.get("nm"), c.get("addr")))
        return

    if not args.cinema_id and not args.test_email:
        ap.error("需要 --cinema-id（可以先用 --list-cinemas 万象 查）")

    config = {}
    if os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            config = json.load(f)
    if args.no_email:
        config.pop("email", None)

    if args.test_email:
        send_all(config, "[测试] 影院预售监控通知", "这是一封测试邮件：收到说明通知配置正确。")
        return

    state = load_state()
    print("开始监控影院 %s，每 %d 秒查询一次，Ctrl+C 退出" % (args.cinema_id, args.interval))
    while True:
        try:
            check_once(args, config, state)
        except KeyboardInterrupt:
            raise
        except Exception as e:
            print("[%s] 查询失败: %s" % (datetime.now().strftime("%H:%M:%S"), e))
        if args.once:
            break
        time.sleep(max(30, args.interval))


if __name__ == "__main__":
    main()
