"""Sample CPU / RAM / handles / sockets of the process listening on a port, for a fixed time.

    .venv\\Scripts\\python bench\\monitor.py --port 8799 --seconds 130
"""
from __future__ import annotations

import argparse
import time

import psutil


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8799)
    ap.add_argument("--seconds", type=float, default=60)
    ap.add_argument("--every", type=float, default=2)
    a = ap.parse_args()
    pid = next(c.pid for c in psutil.net_connections("tcp") if c.laddr and c.laddr.port == a.port
               and c.status == psutil.CONN_LISTEN)
    p = psutil.Process(pid)
    p.cpu_percent()
    psutil.cpu_percent()
    rows = []
    end = time.time() + a.seconds
    while time.time() < end:
        time.sleep(a.every)
        with p.oneshot():
            conns = sum(1 for c in p.net_connections("tcp") if c.status == psutil.CONN_ESTABLISHED)
            rows.append((p.cpu_percent(), psutil.cpu_percent(), p.memory_info().rss / 2**20,
                         p.num_handles() if hasattr(p, "num_handles") else p.num_fds(), p.num_threads(), conns))
    cols = list(zip(*rows))
    names = ["server_cpu_% (100=1 core)", "machine_cpu_%", "server_rss_mb", "handles", "threads", "tcp_established"]
    for n, c in zip(names, cols):
        print(f"{n:28s} avg {sum(c) / len(c):8.1f}   max {max(c):8.1f}")
    # leak check: memory in the first vs last tenth of the run (after warm-up)
    rss = cols[2]
    tenth = max(1, len(rss) // 10)
    first, last = rss[tenth:2 * tenth] or rss[:tenth], rss[-tenth:]
    print(f"{'rss_trend_mb':28s} early {sum(first) / len(first):8.1f}   late {sum(last) / len(last):8.1f}")


if __name__ == "__main__":
    main()
