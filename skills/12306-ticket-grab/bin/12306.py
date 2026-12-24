#!/usr/bin/env python3
"""12306 余票查询 + 盯票（零依赖，Python 3.9+ 标准库）。

只查不买：不登录、不存账号密码、不下单、不碰验证码。
下单走用户自己已登录的 12306 浏览器 tab / App，本人确认乘客与支付。

接口（2026-12-24 实测）：
- 车站表  GET /otn/resources/js/framework/station_name.js
- 查询路径 从 /otn/leftTicket/init 页面现读 CLeftTicketUrl（现为 leftTicket/queryG），
  12306 改路径不用改本脚本。
- 余票    GET /otn/<CLeftTicketUrl>?leftTicketDTO.train_date=..&leftTicketDTO.from_station=..
          &leftTicketDTO.to_station=..&purpose_codes=ADULT
- 票价    GET /otn/leftTicket/queryTicketPrice?train_no=..&from_station_no=..
          &to_station_no=..&seat_types=..&train_date=..
- 中转 lcquery 未登录会 302 到 passport，本脚本不做中转；需要时用已登录 tab 查。

退出码：0 成功（watch 找到票）/ 3 watch 未找到 / 2 参数错误 / 1 网络或被拦。
"""
import argparse
import http.cookiejar
import json
import os
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path

BASE = "https://kyfw.12306.cn"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
CACHE_DIR = Path(os.environ.get("TICKET12306_CACHE",
                                Path.home() / ".cache" / "12306-ticket-grab"))
STATION_TTL = 24 * 3600
MIN_INTERVAL = 20  # 盯票最小间隔秒，防刷接口被封 IP

# 席别: short -> (中文名, result 字段下标, 票价接口 key)
SEATS = {
    "swz": ("商务座", 32, "A9"),
    "zy":  ("一等座", 31, "M"),
    "ze":  ("二等座", 30, "O"),
    "rw":  ("软卧",   23, "A4"),
    "dw":  ("动卧",   33, "F"),
    "yw":  ("硬卧",   28, "A3"),
    "yz":  ("硬座",   29, "A1"),
    "wz":  ("无座",   26, "WZ"),
}
SEAT_BY_NAME = {v[0]: k for k, v in SEATS.items()}


class Blocked(Exception):
    pass


def opener():
    jar = http.cookiejar.CookieJar()
    return urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar),
        urllib.request.ProxyHandler(urllib.request.getproxies()))


OPENER = opener()
_query_path = None


def fetch(url, referer=None):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Referer": referer or f"{BASE}/otn/leftTicket/init",
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "X-Requested-With": "XMLHttpRequest",
    })
    try:
        with OPENER.open(req, timeout=20) as r:
            body = r.read().decode("utf-8", "replace")
            final = r.geturl()
    except urllib.error.HTTPError as e:
        raise Blocked(f"HTTP {e.code} {url}") from e
    except Exception as e:  # DNS/超时/代理
        raise Blocked(f"请求失败 {url}: {e}") from e
    if "/passport" in final:
        raise Blocked("被重定向到登录页（passport），接口要求登录或 IP 被风控")
    return body


def query_path():
    """从 init 页现读 CLeftTicketUrl，12306 改路径时自适应。"""
    global _query_path
    if _query_path:
        return _query_path
    html = fetch(f"{BASE}/otn/leftTicket/init")
    m = re.search(r"CLeftTicketUrl\s*=\s*'([^']+)'", html)
    _query_path = m.group(1) if m else "leftTicket/queryG"
    return _query_path


# ---------- 车站 ----------
def load_stations(force=False):
    cache = CACHE_DIR / "stations.json"
    if not force and cache.exists() and time.time() - cache.stat().st_mtime < STATION_TTL:
        return json.loads(cache.read_text(encoding="utf-8"))
    raw = fetch(f"{BASE}/otn/resources/js/framework/station_name.js")
    stations = []
    for chunk in raw.split("@"):
        f = chunk.split("|")
        if len(f) >= 8 and f[1] and f[2]:
            stations.append({"name": f[1], "telecode": f[2],
                             "pinyin": f[3], "city": f[7]})
    if not stations:
        raise Blocked("车站表解析为空，接口可能改版")
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(stations, ensure_ascii=False), encoding="utf-8")
    return stations


def resolve(place, stations):
    """站名/城市名/电报码 -> (telecode, 说明)。城市名取同名站，无则该城第一站；
    12306 查询会自动合并同城车站（实测查北京 BJP 返回北京南 VNP 出发）。"""
    place = place.strip().removesuffix("站") if place.strip().endswith("站") \
        and not any(s["name"] == place.strip() for s in stations) else place.strip()
    for s in stations:
        if s["telecode"] == place.upper() and len(place) == 3:
            return s["telecode"], s["name"]
    for s in stations:
        if s["name"] == place:
            return s["telecode"], s["name"]
    city = [s for s in stations if s["city"] == place]
    if city:
        return city[0]["telecode"], f"{place}（同城合并，{len(city)} 个站）"
    raise SystemExit(f"查不到车站/城市: {place}（先用 stations --city 查）")


# ---------- 余票 ----------
def parse_result(line, station_map):
    f = line.split("|")
    if len(f) < 36:
        return None
    seats = {}
    for short, (name, idx, _pk) in SEATS.items():
        v = f[idx].strip()
        if v:
            seats[short] = v
    return {
        # f[0] 是下单 secretStr，故意丢弃，不输出不落盘
        "note": f[1], "train_no": f[2], "train_code": f[3],
        "from_station": station_map.get(f[6], f[6]),
        "to_station": station_map.get(f[7], f[7]),
        "from_telecode": f[6], "to_telecode": f[7],
        "start_time": f[8], "arrive_time": f[9], "duration": f[10],
        "can_buy": f[11] == "Y",
        "start_date": f"{f[13][:4]}-{f[13][4:6]}-{f[13][6:]}" if len(f[13]) == 8 else f[13],
        "from_station_no": f[16], "to_station_no": f[17],
        "seat_types": f[35], "seats": seats,
    }


def query_tickets(day, from_place, to_place, stations):
    from_code, _ = resolve(from_place, stations)
    to_code, _ = resolve(to_place, stations)
    qs = urllib.parse.urlencode({
        "leftTicketDTO.train_date": day,
        "leftTicketDTO.from_station": from_code,
        "leftTicketDTO.to_station": to_code,
        "purpose_codes": "ADULT"})
    body = fetch(f"{BASE}/otn/{query_path()}?{qs}")
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        raise Blocked(f"余票接口返回非 JSON（前 120 字）: {body[:120]}")
    if not data.get("status"):
        raise Blocked(f"余票接口报错: {data.get('messages') or body[:200]}")
    d = data.get("data") or {}
    smap = d.get("map") or {}
    trains = [t for t in (parse_result(r, smap) for r in d.get("result") or []) if t]
    return trains


def fetch_price(train, day):
    qs = urllib.parse.urlencode({
        "train_no": train["train_no"],
        "from_station_no": train["from_station_no"],
        "to_station_no": train["to_station_no"],
        "seat_types": train["seat_types"], "train_date": day})
    try:
        data = json.loads(fetch(f"{BASE}/otn/leftTicket/queryTicketPrice?{qs}"))
    except Exception:
        return {}
    raw = data.get("data") or {}
    prices = {}
    for short, (_name, _idx, pk) in SEATS.items():
        v = raw.get(pk)
        if isinstance(v, str) and v.startswith("¥"):
            prices[short] = v
    return prices


def seat_available(value):
    return value == "有" or (value.isdigit() and int(value) > 0)


def parse_seats(spec):
    if not spec:
        return list(SEATS)
    out = []
    for s in spec.split(","):
        s = s.strip()
        s = SEAT_BY_NAME.get(s, s.lower())
        if s not in SEATS:
            raise SystemExit(f"未知席别 {s}，可选 {','.join(SEATS)} 或中文名")
        out.append(s)
    return out


def filter_trains(trains, args):
    seats = parse_seats(getattr(args, "seats", ""))
    out = []
    for t in trains:
        if getattr(args, "trains", "") and t["train_code"] not in \
                [x.strip().upper() for x in args.trains.split(",")]:
            continue
        if getattr(args, "filter", "") and t["train_code"][:1] not in args.filter.upper():
            continue
        hour = int(t["start_time"][:2]) if t["start_time"][:2].isdigit() else 0
        if hour < getattr(args, "earliest", 0) or hour >= getattr(args, "latest", 24):
            continue
        if getattr(args, "only_available", False) and not any(
                seat_available(t["seats"].get(s, "")) for s in seats):
            continue
        out.append(t)
    sort = getattr(args, "sort", "start")
    if sort == "duration":
        out.sort(key=lambda t: t["duration"])
    elif sort == "arrive":
        out.sort(key=lambda t: t["arrive_time"])
    else:
        out.sort(key=lambda t: t["start_time"])
    if getattr(args, "limit", 0):
        out = out[:args.limit]
    return out


def fmt_train(t, seats):
    parts = []
    for s in seats:
        if s in t["seats"]:
            price = t.get("prices", {}).get(s, "")
            parts.append(f"{SEATS[s][0]} {t['seats'][s]}{price}")
    note = "" if t["note"] in ("预订", "") else f" [{t['note']}]"
    return (f"{t['train_code']} {t['from_station']}→{t['to_station']} "
            f"{t['start_time']}→{t['arrive_time']} ({t['duration']}) "
            + " ".join(parts) + note)


def add_common(p):
    p.add_argument("--date", required=True, help="YYYY-MM-DD")
    p.add_argument("--from", dest="from_place", required=True, help="出发站/城市/电报码")
    p.add_argument("--to", dest="to_place", required=True, help="到达站/城市/电报码")
    p.add_argument("--seats", default="", help="席别优先级，逗号分隔，如 ze,zy 或 二等座,一等座")
    p.add_argument("--trains", default="", help="只看这些车次，如 G1,G3")
    p.add_argument("--filter", default="", help="车次类型字母，如 GD")
    p.add_argument("--earliest", type=int, default=0, help="最早发车小时（含）")
    p.add_argument("--latest", type=int, default=24, help="最晚发车小时（不含）")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--sort", choices=["start", "arrive", "duration"], default="start")
    p.add_argument("--format", choices=["text", "json"], default="text")


def check_date(day):
    try:
        d = date.fromisoformat(day)
    except ValueError:
        raise SystemExit(f"日期格式应为 YYYY-MM-DD: {day}")
    if d < date.today():
        raise SystemExit(f"日期已过: {day}（今天 {date.today()}）")
    if d > date.today() + timedelta(days=15):
        print(f"提示: {day} 超出约 15 天预售期，大概率未开售", file=sys.stderr)
    return day


# ---------- 命令 ----------
def cmd_stations(args):
    stations = load_stations(force=args.refresh)
    rows = [s for s in stations if s["city"] == args.city or s["name"] == args.city] \
        if args.city else stations
    if args.format == "json":
        print(json.dumps(rows, ensure_ascii=False))
    else:
        for s in rows:
            print(f"{s['name']} {s['telecode']} ({s['city']})")
    return 0


def cmd_query(args):
    check_date(args.date)
    stations = load_stations()
    trains = filter_trains(query_tickets(args.date, args.from_place, args.to_place, stations), args)
    seats = parse_seats(args.seats)
    if args.price:
        for t in trains[:20]:
            t["prices"] = fetch_price(t, args.date)
    if args.format == "json":
        print(json.dumps({"date": args.date, "from": args.from_place,
                          "to": args.to_place, "trains": trains}, ensure_ascii=False))
    else:
        print(f"{args.date} {args.from_place}→{args.to_place} 共 {len(trains)} 趟")
        for t in trains:
            print(fmt_train(t, seats))
    return 0


def watch_once(args, stations):
    trains = filter_trains(query_tickets(args.date, args.from_place, args.to_place, stations), args)
    seats = parse_seats(args.seats)
    hits = []
    for t in trains:
        for s in seats:  # 按席别优先级，命中即记
            if seat_available(t["seats"].get(s, "")):
                hits.append({"train": t, "seat": s})
                break
    return hits, seats


def cmd_watch(args):
    check_date(args.date)
    stations = load_stations()
    interval = max(args.interval, MIN_INTERVAL)
    deadline = time.time() + args.timeout if args.timeout else None
    backoff = interval
    seen = set()
    while True:
        try:
            hits, seats = watch_once(args, stations)
            backoff = interval
        except Blocked as e:
            print(f"[{time.strftime('%H:%M:%S')}] 查询失败: {e}，{backoff}s 后重试",
                  file=sys.stderr)
            hits = None
            backoff = min(backoff * 2, 600)
        if hits:
            fresh = [h for h in hits
                     if (h["train"]["train_code"], h["seat"]) not in seen]
            seen.update((h["train"]["train_code"], h["seat"]) for h in hits)
            if fresh or not args.loop:
                lines = [fmt_train(h["train"], seats) for h in (fresh or hits)]
                alert = (f"【有票】{args.date} {args.from_place}→{args.to_place}\n"
                         + "\n".join(lines)
                         + "\n立刻去已登录的 12306 tab/App 预订，本人确认乘客与支付。")
                if args.format == "json":
                    print(json.dumps({"available": True, "alert_text": alert,
                                      "hits": [{"train_code": h["train"]["train_code"],
                                                "seat": h["seat"],
                                                "start_time": h["train"]["start_time"]}
                                               for h in hits]}, ensure_ascii=False))
                else:
                    print(alert)
                return 0
        elif hits is not None and not args.loop:
            msg = f"【暂无票】{args.date} {args.from_place}→{args.to_place} 目标车次/席别无余票"
            print(json.dumps({"available": False, "alert_text": msg}, ensure_ascii=False)
                  if args.format == "json" else msg)
            return 3
        if deadline and time.time() >= deadline:
            print("盯票超时，未等到票", file=sys.stderr)
            return 3
        wait = backoff * random.uniform(0.85, 1.2)  # 抖动，避免整点齐刷
        if deadline:
            wait = min(wait, max(1, deadline - time.time()))
        time.sleep(wait)


def cmd_plan(args):
    """多日期 × 多出发/到达地备选，一次查全并按席别优先级+历时排序。"""
    stations = load_stations()
    dates = [check_date(d.strip()) for d in args.dates.split(",")]
    froms = [x.strip() for x in args.from_place.split("|")]
    tos = [x.strip() for x in args.to_place.split("|")]
    seats = parse_seats(args.seats)
    rows = []
    for day in dates:
        for fp in froms:
            for tp in tos:
                try:
                    trains = query_tickets(day, fp, tp, stations)
                except Blocked as e:
                    print(f"{day} {fp}→{tp} 查询失败: {e}", file=sys.stderr)
                    continue
                for t in filter_trains(trains, args):
                    rank = next((i for i, s in enumerate(seats)
                                 if seat_available(t["seats"].get(s, ""))), 99)
                    rows.append((rank, day, t["duration"], day, fp, tp, t))
                time.sleep(1)  # 串行 + 间隔，不并发刷接口
    rows.sort(key=lambda r: (r[0], r[1], r[2]))
    rows = rows[:args.limit or 20]
    if args.format == "json":
        print(json.dumps([{"date": r[3], "from_query": r[4], "to_query": r[5],
                           "seat_rank": r[0], "train": r[6]} for r in rows],
                         ensure_ascii=False))
    else:
        for rank, _d, _dur, day, fp, tp, t in rows:
            tag = "有票" if rank < 99 else "无票/候补"
            print(f"[{tag}] {day} {fmt_train(t, seats)}")
    return 0


def main():
    ap = argparse.ArgumentParser(description="12306 余票查询 + 盯票（只查不买）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("stations", help="查城市车站与电报码")
    p.add_argument("--city", default="")
    p.add_argument("--refresh", action="store_true")
    p.add_argument("--format", choices=["text", "json"], default="text")
    p.set_defaults(fn=cmd_stations)

    p = sub.add_parser("query", help="查直达余票")
    add_common(p)
    p.add_argument("--only-available", action="store_true")
    p.add_argument("--price", action="store_true", help="附票价（每趟多一次请求，最多 20 趟）")
    p.set_defaults(fn=cmd_query)

    p = sub.add_parser("watch", help="盯票：单次检查或循环到有票")
    add_common(p)
    p.add_argument("--loop", action="store_true", help="循环盯到有票/超时")
    p.add_argument("--interval", type=int, default=60, help=f"间隔秒（最小 {MIN_INTERVAL}）")
    p.add_argument("--timeout", type=int, default=0, help="循环总时长秒，0=不限")
    p.set_defaults(fn=cmd_watch)

    p = sub.add_parser("plan", help="多日期/多站备选方案")
    p.add_argument("--dates", required=True, help="逗号分隔，如 2026-12-25,2026-12-26")
    p.add_argument("--from", dest="from_place", required=True, help="多个用 | 分隔")
    p.add_argument("--to", dest="to_place", required=True, help="多个用 | 分隔")
    p.add_argument("--seats", default="")
    p.add_argument("--trains", default="")
    p.add_argument("--filter", default="")
    p.add_argument("--earliest", type=int, default=0)
    p.add_argument("--latest", type=int, default=24)
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--sort", choices=["start", "arrive", "duration"], default="duration")
    p.add_argument("--format", choices=["text", "json"], default="text")
    p.set_defaults(fn=cmd_plan)

    args = ap.parse_args()
    try:
        return args.fn(args)
    except Blocked as e:
        print(f"失败: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
