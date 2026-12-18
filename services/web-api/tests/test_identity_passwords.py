"""Woerterbuch und einfache Muster fuer Passwoerter (S13, NUT-05): ``identity.passwords``.

Die Liste liegt im Paket (aus SecLists, MIT-Lizenz), zur Laufzeit laedt nichts aus dem Netz.
"""

from __future__ import annotations

from importlib.resources import files

import pytest

from va_web_api.identity import passwords
from va_web_api.identity.passwords import (
    EXTRA_WORDS,
    MIN_CORE,
    MIN_LENGTH,
    build,
    common_words,
    core,
    entries,
    is_common,
    is_simple,
    main,
    unit,
    variety,
)


class TestCore:
    @pytest.mark.parametrize(
        ("password", "expected"),
        [
            ("Dezember2026!", "dezember"),
            ("P@ssw0rd2026!", "password"),
            ("!!Sommer!!", "sommer"),
            ("1985-03-17-Anna", "anna"),
            ("Kiefer-Wolke-Rhein-42", "kiefer-wolke-rhein"),
            ("123456789012", ""),
        ],
    )
    def test_without_edges_and_leetspeak(self, password, expected):
        assert core(password) == expected


class TestUnit:
    @pytest.mark.parametrize(
        ("password", "expected"),
        [
            ("Schalke04Schalke04", "schalke04"),
            ("abcabcabcabc", "abc"),
            ("aaaa", "a"),
            ("Kiefer-Wolke", "kiefer-wolke"),
            ("abcabcab", "abcabcab"),  # keine ganze Wiederholung
        ],
    )
    def test_smallest_repeated_part(self, password, expected):
        assert unit(password) == expected


class TestVariety:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("aaaaaaaaaaab", 1),  # gleich, dann Nachbar im Alphabet
            ("qwertzuiop12", 2),  # Tastaturreihe, dann 1 und 2
            ("1q2w3e4r5t6z", 1),  # schraeg ueber die Tastatur
            ("zyxwvu", 1),  # rueckwaerts
            ("9876543210", 1),  # 1 und 0 sind Nachbarn auf der Tastatur
            ("asdfghjklöä", 1),  # deutsche Reihe mit Umlauten
        ],
    )
    def test_counts_what_does_not_follow_from_the_previous(self, text, expected):
        assert variety(text) == expected

    def test_random_has_enough(self):
        assert variety("h7Kmq-2xRtc") >= passwords.MIN_VARIETY


class TestRules:
    def test_common_by_core_unit_or_whole(self):
        assert is_common("Dezember2026")
        assert is_common("Schalke04Schalke04")
        assert is_common("123456789012")
        assert not is_common("Kiefer-Wolke-Rhein-42")

    def test_short_cores_do_not_count(self):
        """``abc`` oder ``ich`` waeren zu oft Teil guter Passwoerter."""
        assert len(core("ich-123456789")) < MIN_CORE
        assert not is_common("ich-123456789")

    def test_simple(self):
        assert is_simple("aaaaaaaaaaab")
        assert is_simple("abcabcabcabc")
        assert not is_simple("Pferdebatterie")


class TestShippedList:
    def test_has_source_and_license_in_the_head(self):
        text = files("va_web_api.identity").joinpath(passwords.DATA_FILE).read_text("utf-8")
        head = text[:3000]
        assert "https://github.com/danielmiessler/SecLists" in head
        assert "MIT License" in head
        assert "Copyright (c) 2018 Daniel Miessler" in head
        assert "Permission is hereby granted" in head

    def test_is_large_and_holds_german_words(self):
        words = common_words()
        assert len(words) > 30_000
        assert {"dezember", "passwort", "schalke", "sonnenblume", "hallo"} <= words
        assert words >= EXTRA_WORDS

    def test_every_entry_is_a_core_or_long(self):
        for word in common_words() - EXTRA_WORDS:
            assert not word.startswith("#")
            assert (len(word) >= MIN_CORE and word.isalpha()) or len(word) >= MIN_LENGTH, word


class TestBuild:
    def test_entries(self):
        found = entries(
            ["Dezember2026", "abc123", "1q2w3e4r5t6y", "#hashtag-1234", "kurz1", "", "x" * 80]
        )
        assert found == {"dezember", "1q2w3e4r5t6y", "hashtag", "kurz"}

    def test_takes_the_first_lines_of_each_source(self, tmp_path):
        first = tmp_path / "eins.txt"
        first.write_text("sommer2026\nwinter\nfruehling\n", encoding="utf-8")
        second = tmp_path / "zwei.txt"
        second.write_text("herbst\n", encoding="utf-8")
        assert build([str(first), str(second)], top=2) == ["herbst", "sommer", "winter"]

    def test_main_writes_head_and_entries(self, tmp_path):
        source = tmp_path / "liste.txt"
        source.write_text("Geheimnis2026\n", encoding="utf-8")
        target = tmp_path / "common-passwords.txt"
        assert main([str(target), str(source)]) == 0
        text = target.read_text(encoding="utf-8")
        assert "#   liste.txt" in text
        assert "MIT License" in text
        assert text.endswith("geheimnis\n")

    def test_main_needs_target_and_source(self, capsys):
        assert main([]) == 2
        assert "python -m va_web_api.identity.passwords" in capsys.readouterr().err
