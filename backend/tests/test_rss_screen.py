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
