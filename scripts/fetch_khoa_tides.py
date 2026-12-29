#!/usr/bin/env python3
"""Build public KHOA high/low tide forecasts without exposing API keys."""
import concurrent.futures
import datetime as dt
import json
import math
import os
import pathlib
import time
import urllib.parse
import urllib.request

BASE = "https://apis.data.go.kr/1192136/tideFcstHghLw/GetTideFcstHghLwApiService"
KST = dt.timezone(dt.timedelta(hours=9))
OUT = pathlib.Path("data/tides.json")
STATIONS = pathlib.Path("data/khoa-stations.json")
WORKERS = 5
REQUEST_TIMEOUT = 15
MAX_SECONDS = 30 * 60

def get(code, day, key):
    params = {"serviceKey": key, "obsCode": code, "reqDate": day.strftime("%Y%m%d"),
              "pageNo": "1", "numOfRows": "300", "type": "json"}
    req = urllib.request.Request(BASE + "?" + urllib.parse.urlencode(params),
                                 headers={"User-Agent": "BadaHannun/2.4"})
    with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as response:
        return json.loads(response.read(1_000_000))

def parse(obj, day):
    envelope = obj.get("response", obj)
    if not isinstance(envelope, dict):
        raise ValueError("invalid envelope")
    header = envelope.get("header", {})
    if not isinstance(header, dict):
        raise ValueError("invalid API header")
    code = str(header.get("resultCode", "00"))
    if code not in ("00", "0", "0000"):
        raise ValueError("API response not successful")
    body = envelope.get("body")
    if not isinstance(body, dict):
        raise ValueError("invalid API body")
    items = body.get("items") or {}
    if not isinstance(items, dict):
        raise ValueError("invalid API items")
    raw = items.get("item") or []
    if isinstance(raw, dict):
        raw = [raw]
    if not isinstance(raw, list):
        raise ValueError("invalid API rows")
    result = {}
    for row in raw:
        if not isinstance(row, dict):
            continue
        try:
            stamp = str(row["predcDt"]).strip().replace("T", " ")
            if len(stamp) < 16 or stamp[10] != " ":
                continue
            date = dt.date.fromisoformat(stamp[:10])
            hhmm = stamp[11:16]
            dt.time.fromisoformat(hhmm)
            if date != day or len(hhmm) != 5 or hhmm[2] != ":":
                continue
            value = float(row["predcTdlvVl"])
            if not math.isfinite(value) or not -500 <= value <= 1800:
                continue
        except (KeyError, ValueError, TypeError, OverflowError):
            continue
        typ = str(row.get("extrSe", "")).strip()
        kind = "만조" if typ in ("1", "3") else "간조" if typ in ("2", "4") else None
        if kind:
            result[(date.isoformat(), hhmm, kind)] = {
                "date": date.isoformat(), "time": hhmm, "kind": kind, "cm": round(value)}
    return sorted(result.values(), key=lambda e: (e["date"], e["time"], e["kind"]))

def read_station_day(station, day, key, deadline):
    if time.monotonic() >= deadline:
        return [], "deadline"
    try:
        events = parse(get(station["code"], day, key), day)
        return events, "ok" if events else "empty"
    except Exception as error:
        # Never print request URLs, exception messages, or API keys.
        return [], type(error).__name__

def write_data(stations, events, days):
    collected = [dict(st, events=sorted(events[st["code"]],
                 key=lambda e: (e["date"], e["time"], e["kind"])))
                 for st in stations if events[st["code"]]]
    counts = {d.isoformat(): sum(any(e["date"] == d.isoformat() for e in st["events"])
                                 for st in collected) for d in days}
    payload = {
        "source": "KHOA high-low tide forecast",
        "generatedAt": dt.datetime.now(dt.timezone.utc).isoformat(),
        "reference": "Official chart datum values (cm)",
        "coverage": {"expectedStations": len(stations), "stationsByDate": counts},
        "stations": collected
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                   encoding="utf-8")
    tmp.replace(OUT)
    return counts

def main():
    key = urllib.parse.unquote(os.environ.get("KHOA_API_KEY", "").strip())
    if not key:
        raise RuntimeError("Missing Actions secret KHOA_API_KEY")
    stations = json.loads(STATIONS.read_text(encoding="utf-8"))["stations"]
    if not stations:
        raise RuntimeError("Empty station list")
    today = dt.datetime.now(KST).date()
    days = [today + dt.timedelta(days=i) for i in range(3)]
    deadline = time.monotonic() + MAX_SECONDS
    events = {st["code"]: [] for st in stations}
    # Validate a known station before making hundreds of requests.
    first = next(st for st in stations if st["code"] == "DT_0001")
    first_events, status = read_station_day(first, today, key, deadline)
    if not first_events:
        # One retry, with no secret or URL in the log.
        time.sleep(2)
        first_events, status = read_station_day(first, today, key, deadline)
    if not first_events:
        raise RuntimeError("KHOA probe returned no valid current events: " + status)
    events[first["code"]].extend(first_events)
    print("KHOA probe validated", len(first_events), "events; stations:", len(stations), flush=True)
    # Date-first collection prevents a slow station from blocking the other stations' today data.
    with concurrent.futures.ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for day in days:
            targets = [st for st in stations if day != today or st["code"] != first["code"]]
            counts = {}
            pending = {pool.submit(read_station_day, st, day, key, deadline): st for st in targets}
            for future in concurrent.futures.as_completed(pending):
                st = pending[future]
                result, status = future.result()
                events[st["code"]].extend(result)
                counts[status] = counts.get(status, 0) + 1
            coverage = write_data(stations, events, days)
            print("KHOA", day.isoformat(), "station results:", counts,
                  "coverage:", coverage, flush=True)
            if time.monotonic() >= deadline:
                break
    # Do not replace the last deployment with an empty or one-day-only feed.
    if not all(coverage[d.isoformat()] > 0 for d in days[:2]):
        raise RuntimeError("No valid forecasts for today and tomorrow")
    print("KHOA collection finished. Date coverage:", coverage, flush=True)

if __name__ == "__main__":
    main()
