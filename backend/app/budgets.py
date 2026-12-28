"""Per-window service allowances on the existing model_calls ledger."""

from collections import Counter


def allowances(limit):
    amounts = {"setup": limit // 5, "auto": limit * 3 // 5, "ask": limit // 10}
    return dict(amounts, reserve=limit - sum(amounts.values()))


def remaining(conn, scope, start, end, limit, purpose):
    """Caller holds the write lock for a reservation. Old rows still count against the total."""
    counts = Counter()
    for task, n in conn.execute(
        """SELECT task,count(*) FROM model_calls WHERE quota_scope=?
           AND started_at>=? AND started_at<? GROUP BY task""",
        (scope, start, end),
    ):
        counts[task.partition(":")[0]] += n
    free = limit - counts.total()
    if purpose is None:
        return max(0, free)
    if purpose not in ("setup", "auto", "ask"):
        raise ValueError("Unknown budget")
    plan = allowances(limit)
    free -= plan["reserve"]
    if purpose != "ask":
        free -= max(0, plan["ask"] - counts["ask"])
    return max(0, min(free, plan[purpose] - counts[purpose]))
