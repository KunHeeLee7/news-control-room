"""Check the running server the way several visitors use it. Standard library only.

python deploy/load_test.py https://HOST read
python deploy/load_test.py https://HOST ask --event EVENT_ID --tickers NVDA,AMD,AMZN
"ask" calls the real model 8 times. --ip skips DNS, so a Tailscale computer can test the public path.
"""

import argparse
import http.client
import json
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from urllib.parse import urlsplit

FIRST = "이 발표가 이 기업과 어떤 관련이 있어?"
NEXT = "그 공시에서는 이 회사의 상황을 뭐라고 설명했어?"


def connect(url):
    kind = http.client.HTTPSConnection if url.scheme == "https" else http.client.HTTPConnection
    return kind(url.netloc, timeout=70)


def call(url, path, body=None):
    """A new connection each time, so every request also pays for the handshake."""
    start = time.monotonic()
    c = connect(url)
    try:
        c.request(
            "POST" if body else "GET",
            path,
            json.dumps(body).encode() if body else None,
            {"Content-Type": "application/json"},
        )
        r = c.getresponse()
        data = json.loads(r.read())
        return r.status, data, r.getheader("X-Chat-History"), time.monotonic() - start
    except (OSError, http.client.HTTPException, ValueError) as exc:
        return type(exc).__name__, None, None, time.monotonic() - start
    finally:
        c.close()


def read(url, sessions, minutes, total):
    tickers = [x["ticker"] for x in call(url, "/companies")[1]]
    each = total // sessions
    gap = minutes * 60 / each
    start = time.monotonic()

    def visitor(n):
        rows = []
        for i in range(each):
            time.sleep(max(0, start + gap * (i + n / sessions) - time.monotonic()))
            path = f"/briefings?tickers={tickers[n % len(tickers)]}" if i % 2 else "/events"
            status, data, _, spent = call(url, path)
            rows.append((status == 200 and bool(data), spent, status, path))
        return rows

    with ThreadPoolExecutor(sessions) as pool:
        rows = [r for part in pool.map(visitor, range(sessions)) for r in part]
    times = sorted(r[1] for r in rows)
    good = sum(r[0] for r in rows)
    p95 = times[int(len(times) * 0.95) - 1]
    print(
        f"{good}/{len(rows)} ok, median {times[len(times) // 2]:.2f}s, p95 {p95:.2f}s, max {times[-1]:.2f}s"
    )
    print("failed:", [r[2:] for r in rows if not r[0]])
    return good >= len(rows) * 0.99 and p95 <= 2


def ask(url, event, tickers):
    gate = Barrier(len(tickers) + 1)

    def own(reply, ticker):
        status, data, reset, _ = reply
        return (
            status == 200
            and not reset
            and (data["event_id"], data["ticker"]) == (event, ticker)
            and all(e.get("ticker", ticker) == ticker for e in data["evidence"])
        )

    def visitor(ticker):
        base = {"event_id": event, "ticker": ticker}
        gate.wait()
        one = call(url, "/ask", base | {"question": FIRST})
        gate.wait()
        if one[0] != 200:
            return ticker, one, one, False
        history = [{"question": FIRST, "answer": one[1]["answer"]}]
        two = call(url, "/ask", base | {"question": NEXT, "history": history})
        return ticker, one, two, own(one, ticker) and own(two, ticker)

    def leaver():
        """Send a question each round, then close the connection before the answer."""
        for _ in range(2):
            gate.wait()
            c = connect(url)
            body = {"event_id": event, "ticker": tickers[0], "question": FIRST}
            c.request("POST", "/ask", json.dumps(body).encode(), {"Content-Type": "application/json"})
            time.sleep(0.3)
            c.close()

    with ThreadPoolExecutor(len(tickers) + 1) as pool:
        gone = pool.submit(leaver)
        results = list(pool.map(visitor, tickers))
        gone.result()
    for ticker, one, two, ok in results:
        print(f"\n{ticker} {'PASS' if ok else 'FAIL'}")
        for status, data, reset, spent in (one, two):
            print(
                f"  {status} {spent:.1f}s reset={reset} {data and (data.get('answer_status'), data.get('answer') or data)}"
            )
    return all(r[3] for r in results)


def main():
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("url", type=urlsplit)
    p.add_argument("mode", choices=("read", "ask"))
    p.add_argument("--ip")
    p.add_argument("--sessions", type=int, default=10)
    p.add_argument("--minutes", type=float, default=10)
    p.add_argument("--total", type=int, default=400)
    p.add_argument("--event")
    p.add_argument("--tickers", type=lambda x: x.split(","))
    a = p.parse_args()
    if a.mode == "ask" and not (a.event and a.tickers):
        p.error("ask needs --event and --tickers")
    if a.ip:
        find = socket.getaddrinfo
        socket.getaddrinfo = lambda host, *rest, **kw: find(a.ip, *rest, **kw)
    ok = (
        read(a.url, a.sessions, a.minutes, a.total)
        if a.mode == "read"
        else ask(a.url, a.event, a.tickers)
    )
    print("\nPASS" if ok else "\nFAIL")
    raise SystemExit(not ok)


if __name__ == "__main__":
    main()
