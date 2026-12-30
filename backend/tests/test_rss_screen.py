import pytest

from app.rss_screen import screen
from app.supply_audit import COMPANIES


@pytest.mark.parametrize(
    "title",
    [
        "US watchdog sues online retailer over billing",
        "U.S. consumer price index slows to 2.1% in June",
        "New York Fed reports drop in manufacturing index",
        "Apple signs multiyear supply agreement",
        "Alphabet buys back $6 billion in shares",
        "Tesla to recall 150,000 cars in the United States",
        "Broadcom to lay off 120 employees",
        "Nvidia wins US government contract worth $50 million",
        "Federal Reserve holds rates steady",
        "US factory payrolls declined in September",
        "Microsoft's CFO steps down in September",
        "FTC sues an online retailer for tying subscriptions",
    ],
)
def test_new_event_variants(title):
    assert screen(title).kind == "candidate"


@pytest.mark.parametrize(
    "title",
    [
        "Apple stock could double as earnings rise",
        "Bitcoin prices sink as exchange reopens",
        "10 stocks to buy now instead of Microsoft",
        "Google's best shopping deals today",
        "Tesla to acquire a supplier, according to unconfirmed reports",
        "US consumer price index due Friday",
        "US company rules out layoffs",
        "How often does a US bank charge a fine?",
        "Microsoft denies it will launch new device",
        "Apple has no plans for a buyback",
        "US companies avoid layoffs amid uncertainty",
        "Tesla does not plan to cut jobs",
    ],
)
def test_noise_and_denials(title):
    assert screen(title).kind != "candidate"


@pytest.mark.parametrize(
    "title,topic",
    [
        ("U.S. payrolls rise sharply in June", "indicator"),
        ("US jobless claims fall by 15,000", "indicator"),
        ("Dallas Fed manufacturing index slips in November", "indicator"),
        ("Federal Reserve cuts interest rates by 25 bps", "policy"),
        ("White House announces new export restrictions on semiconductors", "policy"),
        ("Apple approves $4 billion buyback, shares fall", "buyback"),
        ("Microsoft will acquire US cloud business", "mna"),
        ("Amazon cuts 2,000 jobs in cloud unit", "workforce"),
        ("Netflix declares a quarterly dividend", "dividend"),
        ("AMD revenue jumps 14%", "earnings"),
        ("AAPL names Jordan Smith as CFO", "leadership"),
        ("Broadcom signs a partnership with a US firm", "operations"),
        ("Tesla unveils its new truck", "product"),
        ("US federal court bans sale of a device", "legal"),
        ("NYSE issuer announces reverse stock split", "split"),
        ("Google discloses cybersecurity incident", "cyber"),
        ("Meta Platforms raises annual guidance", "guidance"),
        ("US company files for bankruptcy", "insolvency"),
        ("US bank signs new $50M credit facility", "financing"),
        ("American energy company resumes LNG output", "operations"),
        ("US company repurchases $12M preferred shares after Bitcoin pause", "buyback"),
    ],
)
def test_specific_events(title, topic):
    decision = screen(title)
    assert (decision.kind, decision.topic) == ("candidate", topic)


@pytest.mark.parametrize(
    "title,kind",
    [
        ("Sponsored: Apple announces new buyback", "promotion"),
        ("NVDA investor alert: law firm files lawsuit", "promotion"),
        ("Best AI stocks to buy after Microsoft earnings beat", "promotion"),
        ("Why is Nvidia stock falling?", "review"),
        ("Netflix shares slip 3%", "market_only"),
        ("AMZN hits 52-week high", "market_only"),
        ("US bitcoin price surges after a weekend slump", "crypto"),
        ("Corgi AI ETF declares a dividend", "fund_batch"),
        ("WisdomTree declares quarterly distributions", "fund_batch"),
        ("Tesla signs contracts with new partners?", "review"),
        ("Could Microsoft acquire this company next year", "review"),
        ("Dell reports record quarterly revenue", "review"),
        ("India GDP rises as exports recover", "review"),
        ("Tell us why GDP fell", "review"),
        ("US CPI preview before publication", "review"),
        ("US inflation explained for beginners", "review"),
        ("Analysts expect US inflation to fall", "review"),
        ("How to configure Apple Pay", "other"),
        ("Amazon gift guide", "other"),
        ("Cubs make the playoffs", "other"),
        ("Apple denies acquisition", "review"),
        ("AAPL stock price prediction after earnings beat", "promotion"),
        ("US Apple juice sales rise", "candidate"),
        ("", "review"),
        ("X" * 601, "review"),
    ],
)
def test_no_guessed_company_or_event(title, kind):
    assert screen(title).kind == kind


@pytest.mark.parametrize(
    "line",
    [
        "Apple pie recipe",
        "Amazon River trip",
        "meta-analysis",
        "alphabet soup",
        "AMDX",
        "metaverse",
        "Netflixing",
    ],
)
def test_ambiguous_names(line):
    assert not screen(line).mentions


def test_issuers_dedup_case_and_width():
    assert screen("GOOG Alphabet Google GOOGL").mentions == ("GOOGL",)
    assert screen("ＭＳＦＴ and Nvidia launch new chips").mentions == ("MSFT", "NVDA")
    assert set(screen(" ".join(COMPANIES)).mentions) == set(COMPANIES)


# RSS 7.0-B: authored examples, no publisher text. None means do not admit.
REPRODUCTION = [
    ("region", "Michigan insurer acquires a regional broker", "mna"),
    ("region", "Los Angeles broadcaster sues cable company over distribution rights", "legal"),
    ("sale", "US manufacturer sells its packaging unit to a rival", "mna"),
    ("sale", "US bank completes sale of its mortgage business", "mna"),
    ("flights", "US airlines cancel 120 flights as snow hits hubs", "operations"),
    ("flights", "More than 200 flights canceled at Chicago airport", "operations"),
    ("regulator", "US regulator imposes a ban on sales of imported equipment", "policy"),
    ("regulator", "US agriculture agency announces a review of pesticide rules", "policy"),
    ("orders", "US manufacturer agrees to pay $3 million for safety violations", "legal"),
    ("orders", "California jury awards $8 million in damages against supplier", "legal"),
    ("orders", "Federal appeals court dismisses patent appeal involving Amazon", "legal"),
    ("orders", "Delaware court certifies interlocutory appeal over merger", "legal"),
    ("orders", "US court denies petition to transfer patent case", "legal"),
    ("leadership", "US insurer names Taylor Reed as head of surety business", "leadership"),
    ("region", "LA firm acquires a broker", None),
    ("region", "Michigan fans applaud a foreign acquisition", None),
    ("sale", "US executive sells shares in a personal account", None),
    ("flights", "Travelers cancel flights to attend a US festival", None),
    ("regulator", "US regulator considers a ban on sales of imported equipment", None),
    ("orders", "US resident sues neighbor in private property dispute", None),
    ("negation", "Michigan insurer never agreed to acquire a broker", None),
    ("negation", "US airlines may cancel 120 flights tomorrow", None),
    ("negation", "Tesla denies plans to sell its battery unit", None),
    ("old", "Recap: US manufacturer acquires rival in last year's deal", None),
    ("old", "US court orders payment in a case decided last month", None),
    ("promo", "Save big while codes last: Microsoft launches software bundle", None),
    ("promo", "Sponsored: US insurer names a new head of sales", None),
    ("market", "MSFT shares rise on merger rumors", None),
    ("market", "AAPL appears on a list of stocks to watch", None),
    ("control", "US firm announces buyback as shares fall", "buyback"),
    ("control", "US court issues a new ruling in last year's patent dispute", "legal"),
]

# Separate phrasings fixed before the first rule edit. Not an external benchmark.
REVIEW_SET = [
    ("region", "Ohio-based bank agrees to buy a mortgage lender", "mna"),
    ("sale", "Broadcom divests its networking division", "mna"),
    ("flights", "American carrier cancels 85 flights amid outages", "operations"),
    ("regulator", "US watchdog bans sales of unsafe batteries", "policy"),
    ("orders", "Texas court orders contractor to pay $800,000 in damages", "legal"),
    ("leadership", "US broker appoints Alex Gray director of underwriting", "leadership"),
    ("control", "Apple announces new chip partnership", "operations"),
    ("region", "IN company sells its software division", None),
    ("region", "French insurer acquires another broker", None),
    ("region", "New York trip inspires novel about an acquisition", None),
    ("sale", "US store sells unit of furniture for $100", None),
    ("flights", "US travelers canceled 200 flights booked through an app", None),
    ("regulator", "US watchdog weighs restrictions on sales", None),
    ("negation", "US insurer will not divest its retail division", None),
    ("negation", "Texas firm has no intention to acquire rival", None),
    ("old", "Reprint: US jury awards $2 million in damages", None),
    ("orders", "US couple settles divorce dispute", None),
    ("promo", "Microsoft launches limited-time offer for $19.99", None),
    ("market", "AMZN stock slips after analyst note", None),
]


# Counterexamples collected after the first pass. Kept separate from the frozen cases.
EXTRA = [
    ("sale", "US tech retailer sells business laptops to students", None),
    ("sale", "US producer sells 1 unit at auction", None),
    ("sale", "Apple sells a business software subscription", None),
    ("sale", "US firm sells a minority stake in the chip maker", "mna"),
    ("sale", "US firm sells hardware division for $35 million", "mna"),
    ("sale", "Idaho retailer agrees to sell a local subsidiary", "mna"),
    ("sales", "US regulator considers restrictions on sales of chips", None),
    ("sales", "US consumers debate sales of electric cars", None),
    ("sales", "Nvidia records sales of $9 billion", "earnings"),
    ("sales", "US chipmaker reports sales of 2 million units", "earnings"),
    ("sales", "US watchdog warns of a possible ban on sales of used cars", None),
    ("region", "Nevada-based firm acquires manufacturing division", "mna"),
    ("region", "LA retailer sells its logistics business", None),
    ("region", "OR firm announces a European merger", None),
    ("region", "Georgia bank agrees to buy a lender", None),
    ("orders", "US appeals court denies motion to transfer, company denies merger", None),
    ("orders", "US court dismisses an appeal over a rejected merger", "legal"),
    ("orders", "US judge rejects motion to transfer a corporate tax case", "legal"),
    ("orders", "US court denies claims that a merger occurred", None),
    ("orders", "Judge denies transfer petition in France", None),
    ("flights", "US airlines canceled 50 flights last week.", None),
    ("flights", "US airlines plan to cancel 50 flights", None),
    ("flights", "US carrier cancels 0 flights", None),
    ("flights", "Indian carrier cancels 90 flights during storm", None),
    ("flights", "US airline grounds all flights after outage", "operations"),
    ("flights", "US airlines cancel more than 2,000 flights after ice storm", "operations"),
    ("flights", "250 flights were cancelled at Dallas international airport", "operations"),
    ("regulator", "US agency proposes a new ban on sales of toys", None),
    ("regulator", "US regulator lifts ban on sales of equipment", "policy"),
    ("promo", "Save 80% on Microsoft tools as vendor launches new sale", None),
    ("promo", "US retailer launches discount code for holiday sales", None),
    ("old", "US agency announces review of trade rules in previously reported move", None),
    ("control", "Texas court denies motion in patent case after last year's merger", "legal"),
    ("control", "US court dismisses appeal despite earlier merger rumors", None),
    ("control", "US court has not granted petition to block merger", None),
    ("control", "Amazon seeks a transfer after a supplier files a lawsuit", "legal"),
    ("control", "US company says it won't sell its logistics unit", None),
    ("control", "US carrier cuts flights but avoids layoffs", None),
    ("negation", "US company rejects plan to divest its battery subsidiary", None),
    ("negation", "US company confirms no flights canceled", None),
    ("negation", "US firm cannot acquire rival without regulatory approval", None),
    ("negation", "US firm calls off sale of its hardware unit", None),
    ("negation", "US firm says no to acquisition proposal", None),
]


# A procedural verb alone cannot establish an economic event.
BOUNDARIES = [
    ("orders", "Texas court dismisses an appeal in a private custody case", None),
    ("orders", "US judge issues a ruling on a murder conviction", None),
    ("orders", "US court denies petition to transfer a criminal case", None),
    ("orders", "California jury awards $1 million in damages to a neighbor in a family dispute", None),
    ("old", "AAPL stock gains as analysts discuss last year's acquisition", None),
    ("orders", "US court dismisses an appeal over a supply contract", "legal"),
    ("orders", "US judge grants a motion in a corporate tax case", "legal"),
    ("sales", "US chipmaker records sales of USD 12.5 million", "earnings"),
]


@pytest.mark.parametrize("group,title,expected", REPRODUCTION + REVIEW_SET + EXTRA + BOUNDARIES)
def test_event_screening_examples(group, title, expected):
    decision = screen(title)
    if expected is None:
        assert decision.kind != "candidate", group
    else:
        assert (decision.kind, decision.topic) == ("candidate", expected), group
