"""Policy checks only. Do not fetch feeds or access the service database."""

from dataclasses import FrozenInstanceError, replace
from datetime import date
from urllib.parse import urlsplit

import pytest

from app.rss_sources import SOURCES, Use, source_for

ACTIVE = frozenset({"cdw", "fed_bcreg"})


def test_only_the_reviewed_feeds_can_be_selected():
    assert SOURCES.keys() == ACTIVE | {"insurance_journal", "claims_journal"}
    assert {k for k, s in SOURCES.items() if s.allows(Use.STORE_TITLE)} == ACTIVE
    assert {k for k, s in SOURCES.items() if s.allows(Use.READ_BODY)} == {"cdw"}
    cdw = source_for("cdw", Use.FETCH, enabled=ACTIVE)
    fed = source_for("fed_bcreg", Use.FETCH, enabled=ACTIVE)
    assert cdw.feed_url == "https://capitaldatawire.com/feeds/main.rss"
    assert fed.feed_url == "https://www.federalreserve.gov/feeds/press_bcreg.xml"
    assert (cdw.kind, cdw.interval_minutes, cdw.mark_ai_authored) == ("news", 5, True)
    assert (fed.kind, fed.interval_minutes, fed.mark_ai_authored) == ("official", 15, False)
    assert (cdw.article_host, cdw.article_path_prefix) == ("capitaldatawire.com", "/stories/")
    assert (fed.article_host, fed.article_path_prefix) == (
        "www.federalreserve.gov",
        "/newsevents/pressreleases/bcreg",
    )


@pytest.mark.parametrize("key", sorted(ACTIVE))
def test_each_permission_has_its_own_reviewed_basis(key):
    source = SOURCES[key]
    assert source.reviewed_on == date(2026, 12, 29 if key == "cdw" else 28)
    for use in (Use.FETCH, Use.STORE_TITLE, Use.DISPLAY_TITLE):
        assert source_for(key, use, enabled=ACTIVE) is source
        url = urlsplit(source.evidence[use])
        assert url.scheme == "https" and url.hostname == source.article_host and url.path
    assert source_for(key, Use.EXTERNAL_MODEL, enabled=ACTIVE) is None
    assert source_for(key, "unknown", enabled=ACTIVE) is None


@pytest.mark.parametrize("use", list(Use))
def test_disabled_by_default_and_independent_per_source(use):
    for key in ACTIVE:
        assert source_for(key, use) is None
        assert source_for(key, use, enabled=ACTIVE - {key}) is None
    assert source_for("cdw", Use.FETCH, enabled={"cdw"}) is SOURCES["cdw"]


@pytest.mark.parametrize(
    "key",
    ["bls_cpi", "bls_empsit", "sec", "cdw_atom", "https://capitaldatawire.com/feeds/main.atom", "fed"],
)
def test_enabling_an_unreviewed_key_or_url_cannot_register_it(key):
    for use in Use:
        assert source_for(key, use, enabled={key}) is None


@pytest.mark.parametrize("missing", [Use.FETCH, Use.STORE_TITLE, Use.DISPLAY_TITLE])
def test_removing_one_basis_does_not_grant_or_revoke_other_uses(missing):
    current = SOURCES["cdw"]
    evidence = dict(current.evidence)
    del evidence[missing]
    restricted = replace(current, evidence=evidence)
    for use in Use:
        assert restricted.allows(use) == (use in evidence)


@pytest.mark.parametrize("url", ["", "  ", "http://capitaldatawire.com/terms", "https://example.org/"])
def test_absent_or_untrusted_policy_is_not_evidence(url):
    assert not replace(SOURCES["cdw"], evidence={Use.FETCH: url}).allows(Use.FETCH)


def test_no_accidental_enablement_or_mutation():
    assert source_for("cdw", Use.FETCH, enabled="not-cdw") is None
    source = SOURCES["cdw"]
    with pytest.raises(TypeError):
        SOURCES["extra"] = source
    with pytest.raises(TypeError):
        source.evidence[Use.EXTERNAL_MODEL] = source.evidence[Use.FETCH]
    with pytest.raises(FrozenInstanceError):
        source.feed_url = "https://example.org/"
