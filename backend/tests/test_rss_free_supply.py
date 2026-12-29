"""RSS 7.0: audit a frozen, anonymous publication sample, not a live SLA.

Labels and matching decisions are reviewed observations from docs/RSS-7.0-무료공급량.md.
There are no original headlines, URLs, payloads or publisher credentials here.
"""

from datetime import date, datetime
from itertools import chain

from app.rss_trial import ET, day_counts

DAY = date(2026, 12, 28)
# ET snapshot batch completion and publication times, Dec 28 in feed order.
SAMPLE = {
    "D": ("194459", "070710 070708"),
    "I": (
        "194509",
        (
            "130946 115842 115418 115105 111609 110740 105354 103926 103831 094133 "
            "085723 083418 081757 070515 064327 063154 062223 053949 045505 030054 "
            "030032 010135 010050 010044 010033 010030 010028 010022 010017"
        ),
    ),
    "C": ("194509", "115451 115108 100042 010044 010044 010042 010037 010010"),
    "T": ("194509", "173028 162700 162437 153301 144110 140814 110000 100000 090400"),
}
# Only deduplicate after selecting the comparison group. C3 can be new in C alone.
REVIEWED = {
    "I2",
    "I3",
    "I4",
    "I11",
    "I12",
    "I20",
    "I23",
    "I25",
    "I26",
    "I27",
    "C1",
    "C3",
    "C4",
    "C5",
    "C6",
}
EVENT = {"C3": "I12", "C4": "I20", "C5": "I25"}
WATCH = {"I11", "I29", "C1"}


def et(hms):
    return datetime.combine(DAY, datetime.strptime(hms, "%H%M%S").time(), tzinfo=ET)


def rows(sources):
    for source in sources:
        seen, hours = SAMPLE[source]
        for number, published in enumerate(hours.split(), 1):
            yield (
                f"{source}{number}",
                {
                    "published": et(published),
                    "seen": et(seen),
                    "origin": "initial",
                },
            )


def by_event(sources):
    first = {}
    for key, item in sorted(rows(sources), key=lambda pair: pair[1]["published"]):
        if key in REVIEWED:
            first.setdefault(EVENT.get(key, key), item)
    return first


def windows(items):
    counts = day_counts(items, DAY)
    return [bucket["published"] for bucket in counts["windows"].values()]


def test_publication_is_not_a_live_receipt():
    raw = [item for _, item in rows("DICT")]
    counts = day_counts(raw, DAY)
    assert len(raw) == counts["day"]["published"] == 48
    assert windows(raw) == [3, 6, 5, 1, 1, 1, 1]
    assert counts["day"]["first_seen"] == 48
    assert counts["day"]["live_received"] == 0
    assert all(b["first_seen"] == 0 for b in counts["windows"].values())


def test_marginal_supply_does_not_add_repeat_coverage():
    base = by_event("D")
    combined = by_event("DICT")
    assert not base
    assert {s: len(by_event("D" + s)) for s in "ICT"} == {"I": 10, "C": 5, "T": 0}
    assert set(combined) == set(by_event("TCID"))
    assert len(combined.keys() - base.keys()) == 12
    assert combined.keys() & WATCH == {"I11", "C1"}
    assert set(by_event("DC")) - set(by_event("DI")) == {"C1", "C6"}
    assert len(set(by_event("DI")) - set(by_event("DC"))) == 7


def test_earliest_report_controls_the_session_regardless_of_feed_order():
    assert windows(by_event("DC").values()) == [1, 0, 1, 0, 0, 0, 0]
    assert by_event("DC")["I12"]["published"] == et("100042")
    for order in ("DICT", "TCID"):
        first = by_event(order)
        assert first["I12"]["published"] == et("083418")
        assert first["I20"]["published"] == et("010044")
        assert first["I25"]["published"] == et("010033")
        assert windows(first.values()) == [0, 0, 4, 0, 0, 0, 0]
    # Counting each source independently would give 5 here.
    assert sum(windows(chain.from_iterable(by_event(s).values() for s in "DICT"))) == 5


def test_aggregate_only_traffic_reconciliation():
    # In order: curated, company query, invalid link, overlap, distinct HTTPS URLs.
    bins = [
        (124, 60, 0, 9, 175),
        (95, 76, 0, 6, 165),
        (105, 72, 0, 8, 169),
        (88, 55, 0, 3, 140),
        (88, 49, 0, 2, 135),
        (85, 62, 1, 5, 141),
        (32, 20, 0, 0, 52),
    ]
    assert all(a + b - bad - repeat == total for a, b, bad, repeat, total in bins)
    assert list(map(sum, zip(*bins))) == [617, 394, 1, 33, 977]
    # Browser counts after tracking parameters were removed and the earliest
    # publication won. One additional URL had already appeared before 09:30.
    tracking = [1, 5, 0, 0, 0, 1, 2]
    preopen = [1, 0, 0, 0, 0, 0, 0]
    distinct = [row[-1] - t - p for row, t, p in zip(bins, tracking, preopen, strict=True)]
    assert distinct == [173, 160, 169, 140, 135, 140, 50]
    assert sum(distinct) == 967
    direct = windows(item for _, item in rows("DICT"))
    overlap = windows(item for key, item in rows("DICT") if key in {"T5", "T6", "T7", "T8"})
    union = [a + b - c for a, b, c in zip(distinct, direct, overlap, strict=True)]
    assert sum(union) == 981  # addresses, not eligible events

# RSS 7.0-A. Same Dec 28 publication cutoff, later one-time views.
# Feed-specific IDs and the review rationale are in docs/RSS-7.0-A-무료출처.md.
SECTOR_SAMPLE = {
    "L": (
        50, "200838",
        "181017 181006 180610 171329 171319 171310 171301 171250 171240 171231 "
        "171223 170912 142134 132711 131529 130911 130707 130645 130634 130625 "
        "130338 121812 111844 111832 111811",
    ),
    "H": (50, "200944", "131245 131222"),
    "R": (20, "200842", "141125 115808 113658 110101 103929 103037 100045 093024 090030 085652 083948"),
    "X": (30, "200841", "152901 140001 124002 122001 120001 054935 054747"),
    "E": (30, "200851", "140001 124002"),
    "M": (30, "200852", ""),
    "B": (30, "200852", ""),
    "N": (30, "200925", ""),
    "V": (30, "200925", ""),
    "O": (10, "200844", ""),
}


def sector_rows():
    return {
        f"{source}{i}": {"published": et(hms), "seen": et(seen), "origin": "initial"}
        for source, (_, seen, published) in SECTOR_SAMPLE.items()
        for i, hms in enumerate(published.split(), 1)
    }


def test_sector_snapshot_cutoff_and_session_counts():
    items = sector_rows()
    assert sum(size for size, _, _ in SECTOR_SAMPLE.values()) == 310
    assert all(r["published"] < et("194000") < r["seen"] for r in items.values())
    counts = day_counts(items.values(), DAY)
    assert counts["day"]["published"] == counts["day"]["first_seen"] == len(items) == 47
    assert counts["day"]["live_received"] == 0
    assert all(b["first_seen"] == 0 for b in counts["windows"].values())
    assert windows(items.values()) == [2, 6, 5, 12, 4, 1, 0]
    same_link = {"E1": "X2", "E2": "X3"}
    for child, parent in same_link.items():
        assert items[child]["published"] == items[parent]["published"]
    unique = [r for k, r in items.items() if k not in same_link]
    assert len(unique) == 45
    assert windows(unique) == [2, 6, 5, 11, 3, 1, 0]


def test_sector_evidence_is_exhaustive_without_promoting_an_old_decision():
    items = sector_rows()
    repeat = {"E1", "E2"} | {f"L{i}" for i in range(4, 11)}  # retain earliest, L11
    old = {"R1", "R2", "R3", "R11"} | {f"L{i}" for i in range(16, 22)}
    deals = {"R6", "R7", "R8", "R9"}
    other = {
        "L3", "L11", "L13", "L14", "L15", "L22", "L23", "L24", "H1", "R4", "R5", "R10"
    } | {f"X{i}" for i in range(1, 8)}
    primary = {"L12", "L25", "H2"}
    secondary = {"L1", "L2"}
    groups = [repeat, old, deals, other, primary, secondary]
    assert [len(g) for g in groups] == [9, 10, 4, 19, 3, 2]
    assert set.union(*groups) == set(items)
    assert sum(map(len, groups)) == len(items)
    assert min(repeat - {"E1", "E2"} | {"L11"}, key=lambda k: items[k]["published"]) == "L11"
    assert windows(items[k] for k in primary) == [0, 1, 0, 1, 0, 0, 0]
    assert sum(windows(items[k] for k in secondary)) == 0
    title_mentions = {"H2", "R6", "R11"}
    with_descriptions = title_mentions | {"L12", "R1", "R9"}
    assert primary & title_mentions == {"H2"}
    assert primary & with_descriptions == {"H2", "L12"}
