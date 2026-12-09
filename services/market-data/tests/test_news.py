"""News normieren, abgleichen, Duplikate erkennen (D6.2, NEWS-01, 02, 04, 05, 13).

- Kein Volltext: Auszug hoechstens 300 Zeichen, ohne HTML.
- Duplikate: gleiche kanonische URL (ohne Tracking-Parameter, Fragment, Schluss-Schraegstrich)
  oder gleiche Schlagzeile, Quelle und Tag.
- Zuordnung ueber alle Symbole der Wertpapiere (``source_symbol``): das gefragte Wertpapier und
  jedes andere der Abdeckung, das die Quelle nennt.
- Relevanz: Hauptthema bei hoechstens zwei verschiedenen Titeln oder dem Namen in der Schlagzeile,
  sonst Erwaehnung. „SAP“ trifft nicht „SAPPI“.

Die Texte der Fixtures sind ausgedacht, keine kopierten Artikel.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from va_market_data.domain.news import (
    MAX_SNIPPET,
    NewsRef,
    RawNews,
    canonical_url,
    company_name,
    dedupe_key,
    merge,
    name_in_title,
    normalize,
    snippet,
    url_hash,
)

SAP = NewsRef("DE0007164600", "SAP SE", frozenset({"SAP.DE", "SAP"}), "SAP.DE", "equity")
ALV = NewsRef("DE0008404005", "Allianz SE", frozenset({"ALV.DE"}), "ALV.DE", "equity")
REFS = (SAP, ALV)
AT = datetime(2026, 11, 27, 14, 3, tzinfo=UTC)
FETCHED = datetime(2026, 11, 28, 8, 0, tzinfo=UTC)


def _raw(**values) -> RawNews:
    fields = {
        "provider_id": "a1",
        "title": "SAP Stocks Rise After Cloud Results",
        "url": "https://finance.example.com/news/sap-cloud-results.html",
        "published_at": AT,
        "source": "Example Wire",
        "summary": "A made-up summary for the test.",
        "tickers": ("SAP", "SAP"),
        "kind": "press",
        **values,
    }
    return RawNews(**fields)  # type: ignore[arg-type]


class TestUrlAndKeys:
    def test_tracking_fragment_and_slash_do_not_count(self):
        plain = "https://finance.example.com/news/a.html"
        assert canonical_url("HTTPS://Finance.Example.com/news/a.html/?utm_source=x#top") == plain
        assert canonical_url(f"{plain}?guccounter=1&id=7") == f"{plain}?id=7"
        assert url_hash(plain) == url_hash(f"{plain}?utm_medium=y")
        assert url_hash(plain) != url_hash("https://finance.example.com/news/b.html")

    def test_same_title_source_and_day(self):
        a = dedupe_key("SAP Stocks  Rise", "Example Wire", AT)
        assert a == dedupe_key("sap stocks rise", "example wire", AT.replace(hour=22))
        assert a != dedupe_key("SAP Stocks Rise", "Other Wire", AT)


class TestSnippet:
    def test_html_and_whitespace_go(self):
        assert snippet("<p>Cloud&nbsp;sales <b>grew</b>.\n\n</p>") == "Cloud sales grew."

    def test_at_most_300_characters_at_a_word(self):
        text = snippet("word " * 200)
        assert text is not None
        assert len(text) <= MAX_SNIPPET
        assert text.endswith("…")
        assert not text.removesuffix("…").endswith(" ")

    def test_empty_is_none(self):
        assert snippet("  ") is None
        assert snippet(None) is None


class TestNames:
    def test_legal_forms_go(self):
        assert company_name("SAP SE") == "SAP"
        assert company_name("Deutsche Telekom AG") == "Deutsche Telekom"
        assert company_name("Airbus SE") == "Airbus"

    def test_whole_words_only(self):
        assert name_in_title("SAP SE", "Why SAP Shares Jumped Today")
        assert not name_in_title("SAP SE", "SAPPI Reports Higher Pulp Prices")
        assert name_in_title("Deutsche Telekom AG", "deutsche telekom raises outlook")
        assert not name_in_title(None, "SAP Shares Jumped")


class TestNormalize:
    def test_fields_and_link_to_the_queried_security(self):
        entry = normalize(_raw(), provider="yahoo", query=SAP, refs=REFS, fetched_at=FETCHED)
        assert entry is not None
        item = entry.item
        assert (item.provider, item.provider_id, item.source, item.kind) == (
            "yahoo",
            "a1",
            "Example Wire",
            "press",
        )
        assert item.url_hash == url_hash(item.url)
        assert item.snippet == "A made-up summary for the test."
        assert [(link.isin, link.matched_by, link.relevance) for link in entry.links] == [
            (SAP.isin, "source_symbol", "main")
        ]

    def test_another_covered_security_named_by_the_source(self):
        raw = _raw(title="Two European Stocks To Watch", tickers=("SAP", "ALV.DE"))
        entry = normalize(raw, provider="yahoo", query=SAP, refs=REFS, fetched_at=FETCHED)
        assert entry is not None
        assert {link.isin: link.relevance for link in entry.links} == {
            SAP.isin: "main",
            ALV.isin: "main",
        }

    def test_a_comparison_of_many_titles_is_a_mention(self):
        # wie „DocuSign vs. Monday.com“ mit acht Tickern in der Live-Pruefung
        raw = _raw(
            title="Software Stocks Compared: Which One Wins?",
            tickers=("DOCU", "MNDY", "SAP", "CRM", "NOW", "ADBE", "WDAY", "INTU"),
        )
        entry = normalize(raw, provider="yahoo", query=SAP, refs=REFS, fetched_at=FETCHED)
        assert entry is not None
        [link] = entry.links
        assert link.relevance == "mention"

    def test_the_name_in_the_title_makes_it_the_main_topic(self):
        raw = _raw(title="SAP And Seven Rivals: A Deep Dive", tickers=(*tuple("ABCDEFG"), "SAP"))
        entry = normalize(raw, provider="yahoo", query=SAP, refs=REFS, fetched_at=FETCHED)
        assert entry is not None
        assert entry.links[0].relevance == "main"

    def test_about_another_title_is_a_mention(self):
        # Yahoo liefert zu SAP eine Meldung, die nur einen anderen Titel nennt
        raw = _raw(title="Datadog Beats Estimates", tickers=("DDOG",))
        entry = normalize(raw, provider="yahoo", query=SAP, refs=REFS, fetched_at=FETCHED)
        assert entry is not None
        [link] = entry.links
        assert (link.relevance, link.confidence) == ("mention", 0.5)

    def test_untagged_by_the_source_counts_less(self):
        raw = _raw(title="Markets Wrap Up The Week", tickers=())
        entry = normalize(raw, provider="yahoo", query=SAP, refs=REFS, fetched_at=FETCHED)
        assert entry is not None
        [link] = entry.links
        assert link.confidence < 1.0

    def test_a_disclosure_names_its_security_itself(self):
        """D6.7: Eine Pflichtmitteilung nennt die ISIN selbst; die Zuordnung ist sicher, die
        Meldung Hauptthema, auch wenn die Schlagzeile das Unternehmen anders nennt."""
        raw = _raw(
            title="Walldorfer Softwarehaus: Beispiel",
            tickers=(),
            kind="adhoc",
            matched_by="disclosure",
        )
        entry = normalize(raw, provider="eqs", query=SAP, refs=REFS, fetched_at=FETCHED)
        assert entry is not None
        [link] = entry.links
        assert (link.isin, link.matched_by, link.relevance, link.confidence) == (
            SAP.isin,
            "disclosure",
            "main",
            1.0,
        )

    def test_disclosures_with_the_same_headline_stay_apart(self):
        """D6.7: Jede Stimmrechtsmitteilung einer Gesellschaft heisst gleich."""
        first, second = (
            normalize(
                _raw(
                    provider_id=pid,
                    url=f"https://www.example.com/{pid}",
                    tickers=(),
                    kind="voting_rights",
                    matched_by="disclosure",
                ),
                provider="eqs",
                query=SAP,
                refs=REFS,
                fetched_at=FETCHED,
            )
            for pid in ("eqs:a", "eqs:b")
        )
        assert first is not None and second is not None
        assert first.item.dedupe_key != second.item.dedupe_key
        assert len(merge([first, second])) == 2

    def test_without_title_or_url_nothing(self):
        assert (
            normalize(_raw(title=" "), provider="yahoo", query=SAP, refs=REFS, fetched_at=FETCHED)
            is None
        )
        assert (
            normalize(_raw(url=""), provider="yahoo", query=SAP, refs=REFS, fetched_at=FETCHED)
            is None
        )

    @pytest.mark.parametrize(
        "url",
        [
            "javascript:alert(1)",
            "data:text/html,x",
            "ftp://example.com/a",
            "//example.com",
            # D6.7: Ein Browser liest den Backslash als „/“ und oeffnet evil.example
            "https://evil.example\\www.example.com/a",
            "https://www.exa mple.com/a",
            "https://www.example.com/a\x00b",
            "https:///nur-pfad",
        ],
    )
    def test_only_links_into_the_web(self, url):
        """D6.4: ``javascript:`` oder ``data:`` aus einer Quelle kaemen sonst bis ins UI."""
        raw = _raw(url=url)
        assert normalize(raw, provider="yahoo", query=SAP, refs=REFS, fetched_at=FETCHED) is None


class TestMerge:
    def test_one_item_from_two_queries_with_both_links(self):
        first = normalize(
            _raw(tickers=("SAP",)), provider="yahoo", query=SAP, refs=REFS, fetched_at=FETCHED
        )
        second = normalize(
            _raw(url="https://finance.example.com/news/sap-cloud-results.html?utm_source=feed"),
            provider="yahoo",
            query=ALV,
            refs=REFS,
            fetched_at=FETCHED,
        )
        assert first is not None
        assert second is not None
        [merged] = merge([first, second])
        assert sorted(link.isin for link in merged.links) == [SAP.isin, ALV.isin]

    def test_same_title_source_and_day_is_a_duplicate(self):
        a = normalize(_raw(), provider="yahoo", query=SAP, refs=REFS, fetched_at=FETCHED)
        b = normalize(
            _raw(provider_id="a2", url="https://mirror.example.org/sap.html"),
            provider="yahoo",
            query=SAP,
            refs=REFS,
            fetched_at=FETCHED,
        )
        assert a is not None
        assert b is not None
        assert len(merge([a, b])) == 1

    def test_the_better_relevance_wins(self):
        mention = normalize(
            _raw(title="Ten Stocks", tickers=(*tuple("ABCDEFGHI"), "SAP")),
            provider="yahoo",
            query=SAP,
            refs=REFS,
            fetched_at=FETCHED,
        )
        main = normalize(
            _raw(title="Ten Stocks", tickers=("SAP",)),
            provider="yahoo",
            query=SAP,
            refs=REFS,
            fetched_at=FETCHED,
        )
        assert mention is not None
        assert main is not None
        [merged] = merge([mention, main])
        assert [link.relevance for link in merged.links] == ["main"]
