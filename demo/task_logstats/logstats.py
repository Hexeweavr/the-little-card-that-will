"""Summarize request latencies from an access log.

Each line looks like:  2026-12-03T21:00:01 GET /api/v1/models 200 41ms
"""


def parse_line(line):
    parts = line.split()
    if len(parts) != 5:
        return None
    ts, method, path, status, latency = parts
    return {"ts": ts, "method": method, "path": path,
            "status": int(status), "ms": int(latency.rstrip("ms"))}


def percentile(values, p):
    """Nearest-rank percentile, p in [0, 100]."""
    if not values:
        raise ValueError("no values")
    ordered = sorted(values)
    rank = int(round(p / 100 * len(ordered)))
    return ordered[rank]


def summarize(lines):
    rows = [r for r in (parse_line(l) for l in lines) if r]
    ok = [r["ms"] for r in rows if r["status"] < 400]
    return {
        "requests": len(rows),
        "errors": sum(1 for r in rows if r["status"] > 400),
        "p50_ms": percentile(ok, 50),
        "p95_ms": percentile(ok, 95),
    }
