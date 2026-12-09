"""EQS-Mail-Alarme per IMAP (D6.7, NEWS-09; docs/architecture/depot/news.md).

- **Nur lesen:** ``ReadOnlyImap`` schickt nur ``ALLOWED_COMMANDS`` (Ordner per ``EXAMINE``, Mails
  per ``BODY.PEEK[]``), TLS mit Pruefung des Zertifikats; nach jedem Abruf ``LOGOUT``.
- **Nur echte Mails von EQS:** Der oberste Kopf ``Authentication-Results`` stammt vom eigenen
  Mail-Anbieter und meldet DMARC oder DKIM ``pass`` fuer eine Domain von EQS; der Absender ist
  eine Domain von EQS. Tiefere Koepfe und Doppelgaenger-Domains zaehlen nicht.
- **Mitteilung:** Art aus dem Praefix der Schlagzeile, ISIN aus dem Text (nur mit gueltiger
  Pruefziffer, ``matched_by = disclosure``, Hauptthema, volle Konfidenz), Link nur per https zu
  EQS auf eine Mitteilung (``/news/<Art>/<Name>/<Kennung>``), neu gebaut aus Host und Pfad.
  Ohne Art, ISIN, Link oder Datum keine Meldung.
- **Nie im Log:** Passwort, Nutzer, Antworten des Servers, Texte der Mails.

Die Mails sind ausgedacht, nach dem oeffentlichen Aufbau der Mitteilungen von EQS (Praefix,
Fuss mit Sprache, ISIN und EQS News ID); ein echtes Postfach gab es am 09.12.2026 noch nicht.
"""

from __future__ import annotations

import imaplib
import logging
import ssl
from collections.abc import Sequence
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import format_datetime
from typing import Any

import pytest
from pydantic import SecretStr

from va_market_data.adapters import eqs
from va_market_data.adapters.eqs import (
    ALLOWED_COMMANDS,
    EQS_SOURCE,
    MAX_MESSAGE_BYTES,
    EqsNews,
    ForbiddenCommand,
    ImapAccess,
    ImapFailed,
    ReadOnlyImap,
    authenticated,
    check_command,
    imap_context,
    imap_date,
    parse_alert,
    parse_message,
    read_messages,
)
from va_market_data.application.news import NewsBatch, StoredNews, collect_news
from va_market_data.domain.news import NewsRef

SAP = NewsRef("DE0007164600", "SAP SE", frozenset({"SAP.DE", "SAP"}), "SAP.DE", "equity")
ALLIANZ = NewsRef("DE0008404005", "Allianz SE", frozenset({"ALV.DE"}), "ALV.DE", "equity")
SINCE = datetime(2026, 12, 2, 8, 0, tzinfo=UTC)
SENT = datetime(2026, 12, 9, 7, 15, tzinfo=UTC)
PASSWORD = "postfach-passwort-1234"
USER = "eqs-alarme@example.net"
AUTHSERV = "mx.example.net"
ACCESS = ImapAccess(
    host="imap.example.net", user=USER, password=SecretStr(PASSWORD), authserv_id=AUTHSERV
)
LINK = (
    "https://www.eqs-news.com/news/ad-hoc/sap-se-beispielmeldung-zur-prognose/"
    "0f3c2a9e-5b1d-4c7e-9a2b-1d2e3f4a5b6c_de"
)
DD_ID = "7d1e9c40-2b3a-4f5e-8c6d-0a1b2c3d4e5f_en"
PVR_ID = "c2a4e6f8-1b3d-4a5c-9e7f-2d4b6a8c0e1f_de"
UNSUBSCRIBE = "https://www.eqs-news.com/unsubscribe?token=abc123"
SENDER = "EQS News <alerts@eqs-news.com>"
AUTH_OK = (
    f"{AUTHSERV}; dkim=pass header.d=eqs-news.com header.s=s1; spf=pass smtp.mailfrom=eqs-news.com"
)

ADHOC_TEXT = f"""EQS-Ad-hoc: SAP SE / Schlagwort(e): Prognose
SAP SE: Beispielmeldung zur Prognose

09.12.2026 / 08:15 CET/CEST
Veroeffentlichung einer Insiderinformation nach Artikel 17 der Verordnung (EU) Nr. 596/2014.
Die Emittentin ist fuer den Inhalt der Mitteilung verantwortlich.

Ausgedachter Text der Mitteilung.

Mitteilung lesen: {LINK}

Sprache:     Deutsch
Unternehmen: SAP SE
ISIN:        DE0007164600
WKN:         716460
EQS News ID: 2412345

Ende der Mitteilung    EQS News-Service
Alarme abbestellen: {UNSUBSCRIBE}
"""

# Eigengeschaeft: die ISIN nur in der Tabelle des Geschaefts, im Fuss keine EQS News ID
DD_TEXT = f"""EQS-DD: Allianz SE: Max Muster, buy

Notification and public disclosure of transactions by persons discharging managerial
responsibilities

4. Details of the transaction(s)
a) Description of the financial instrument, type of instrument, identification code
Type: Share
ISIN: DE0008404005
b) Nature of the transaction
Buy

https://www.eqs-news.com/news/directors-dealings/allianz-se-max-muster-buy/{DD_ID}

Language:    English
Company:     Allianz SE
Internet:    www.allianz.com

End of News    EQS News Service
102980  09.12.2026 CET/CEST
"""

# Stimmrechte: Abschnitt 1 nur mit LEI, die ISINs nur als Spalte in Abschnitt 7
PVR_TEXT = f"""EQS Stimmrechtsmitteilung: Siemens Aktiengesellschaft
Siemens Aktiengesellschaft: Veroeffentlichung gemaess Paragraf 40 Abs. 1 WpHG

1. Angaben zum Emittenten
Siemens Aktiengesellschaft
LEI: W38RGI023J3WT1HWRP32

7. Einzelheiten zu den Stimmrechtsbestaenden
ISIN            absolut     in %
DE0007236101    1234567     0,16 %
US8261975010    12345       0,00 %

https://www.eqs-news.com/news/voting-rights/siemens-ag-veroeffentlichung/{PVR_ID}

Sprache:     Deutsch
Unternehmen: Siemens Aktiengesellschaft
"""


def mail(
    subject: str = "EQS-Adhoc: SAP SE: Beispielmeldung zur Prognose",
    *,
    text: str | None = ADHOC_TEXT,
    html: str | None = None,
    sender: str | None = SENDER,
    auth: Sequence[str] = (AUTH_OK,),
    sent: datetime | None = SENT,
    message_id: str = "<a1@eqs-news.com>",
) -> EmailMessage:
    message = EmailMessage()
    message["Subject"] = subject
    if sender is not None:
        message["From"] = sender
    message["To"] = USER
    if sent is not None:
        message["Date"] = format_datetime(sent)
    message["Message-ID"] = message_id
    for header in auth:
        message["Authentication-Results"] = header
    if text is not None:
        message.set_content(text)
    if html is not None:
        if text is None:
            message.set_content(html, subtype="html")
        else:
            message.add_alternative(html, subtype="html")
    return message


def raw(message: EmailMessage) -> bytes:
    return message.as_bytes()


def received(message: EmailMessage, *lines: str) -> EmailMessage:
    """Die Mail, wie sie aus dem Postfach kommt: ``lines`` als oberste Koepfe, roh, wie sie der
    eigene Anbieter schreibt (ohne Kodieren durch ``email``)."""
    head = "".join(f"{line}\r\n" for line in lines).encode("ascii")
    parsed = parse_message(head + raw(message))
    assert parsed is not None
    return parsed


class TestParseAlert:
    def test_an_adhoc_disclosure(self):
        alert = parse_alert(mail())
        assert alert is not None
        assert alert.kind == "adhoc"
        assert alert.title == "SAP SE: Beispielmeldung zur Prognose"
        assert alert.isins == ("DE0007164600",)
        assert alert.url == LINK
        assert alert.language == "de"
        assert alert.provider_id == "eqs:2412345"
        assert alert.published_at == SENT

    def test_directors_dealings_in_english_with_the_isin_in_the_table(self):
        alert = parse_alert(mail("EQS-DD: Allianz SE: Max Muster, buy", text=DD_TEXT))
        assert alert is not None
        assert (alert.kind, alert.language, alert.isins) == (
            "directors_dealings",
            "en",
            ("DE0008404005",),
        )
        assert alert.url.endswith(DD_ID)
        assert alert.provider_id == f"eqs:{DD_ID}"  # ohne EQS News ID die Kennung im Link

    def test_voting_rights_with_the_isins_only_in_the_table(self):
        alert = parse_alert(mail("Watchlist-Alarm", text=PVR_TEXT))
        assert alert is not None
        assert (alert.kind, alert.title) == (
            "voting_rights",
            "Siemens Aktiengesellschaft: Veroeffentlichung gemaess Paragraf 40 Abs. 1 WpHG",
        )
        assert alert.isins == ("DE0007236101", "US8261975010")  # nicht die LEI
        assert alert.language == "de"

    def test_a_bare_isin_counts_only_for_voting_rights(self):
        text = ADHOC_TEXT.replace("ISIN:        DE0007164600", "Kennung:     DE0007164600")
        assert parse_alert(mail(text=text)) is None

    def test_the_language_from_the_link_without_a_footer(self):
        text = DD_TEXT.replace("Language:    English\n", "")
        alert = parse_alert(mail("EQS-DD: Allianz SE: Max Muster, buy", text=text))
        assert alert is not None
        assert alert.language == "en"

    @pytest.mark.parametrize(
        ("prefix", "kind"),
        [
            ("EQS-Adhoc", "adhoc"),
            ("EQS-Ad-hoc", "adhoc"),
            ("EQS-DD", "directors_dealings"),
            ("EQS-PVR", "voting_rights"),
            ("EQS-Stimmrechte", "voting_rights"),
            ("EQS-News", "company"),
            ("EQS-AFR", "company"),
            ("EQS-HV", "company"),
            ("EQS-CMS", "company"),
            ("EQS-WpÜG", "company"),
            ("eqs-adhoc", "adhoc"),
        ],
    )
    def test_the_kind_comes_from_the_prefix(self, prefix, kind):
        alert = parse_alert(mail(f"{prefix}: SAP SE: Beispiel"))
        assert alert is not None
        assert (alert.kind, alert.title) == (kind, "SAP SE: Beispiel")

    def test_without_a_prefix_in_the_subject_the_head_of_the_disclosure(self):
        """Erste Zeile „EQS-Ad-hoc: <Firma> / Schlagwort(e): …“, darunter die Schlagzeile."""
        alert = parse_alert(mail("Neuer Alarm aus Ihrer Watchlist"))
        assert alert is not None
        assert (alert.kind, alert.title) == ("adhoc", "SAP SE: Beispielmeldung zur Prognose")

    def test_empty_lines_of_a_layout_do_not_count(self):
        html = (
            "<table><tr><td></td></tr></table>" * 30
            + "<p>EQS-Ad-hoc: SAP SE / Schlagwort(e): Prognose</p>"
            + "<h1>SAP SE: Beispielmeldung zur Prognose</h1>"
            + f'<p><a href="{LINK}">Lesen</a></p><p>ISIN: DE0007164600</p>'
        )
        alert = parse_alert(mail("Alarm", text=None, html=html))
        assert alert is not None
        assert (alert.kind, alert.title) == ("adhoc", "SAP SE: Beispielmeldung zur Prognose")

    @pytest.mark.parametrize(
        "subject",
        [
            "EQS News: EQS-Adhoc: SAP SE: Beispielmeldung zur Prognose",
            "EQS News: Neue Meldung in Ihrer Watchlist",
        ],
    )
    def test_the_name_of_the_service_is_no_prefix(self, subject):
        alert = parse_alert(mail(subject))
        assert alert is not None
        assert (alert.kind, alert.title) == ("adhoc", "SAP SE: Beispielmeldung zur Prognose")

    def test_an_unknown_footer_language_falls_back_to_the_link(self):
        text = DD_TEXT.replace("Language:    English", "Language:    Englisch-US")
        alert = parse_alert(mail("EQS-DD: Allianz SE: Max Muster, buy", text=text))
        assert alert is not None
        assert alert.language == "en"

    def test_a_date_below_the_prefix_is_no_headline(self):
        text = ADHOC_TEXT.replace("SAP SE: Beispielmeldung zur Prognose\n\n", "")
        alert = parse_alert(mail("Alarm", text=text))
        assert alert is not None
        assert alert.title == "SAP SE / Schlagwort(e): Prognose"

    @pytest.mark.parametrize(
        "subject", ["SAP SE: Beispielmeldung", "EQS-Unbekannt: SAP SE: Beispiel", "EQS-Adhoc:   "]
    )
    def test_no_alert_without_a_known_prefix_or_title(self, subject):
        text = ADHOC_TEXT.replace("EQS-Ad-hoc: SAP SE / Schlagwort(e): Prognose\n", "")
        assert parse_alert(mail(subject, text=text)) is None

    def test_an_html_mail_with_the_link_behind_a_text(self):
        html = f"""<html><head><style>.x {{ color: red }}</style>
        <script>var isin = "DE0008404005";</script></head><body>
        <p>EQS-Ad-hoc: SAP SE / Schlagwort(e): Prognose</p>
        <h1>SAP SE: Beispielmeldung zur Prognose</h1>
        <p><a href="{UNSUBSCRIBE}">Abmelden</a> <a href="{LINK}">Zur Mitteilung</a></p>
        <table><tr><td>Sprache:</td><td>Deutsch</td></tr>
        <tr><td>ISIN:</td><td>DE0007164600</td></tr></table></body></html>"""
        alert = parse_alert(mail("Alarm", text=None, html=html))
        assert alert is not None
        assert alert.url == LINK
        assert alert.isins == ("DE0007164600",)  # nichts aus dem Skript

    def test_an_isin_needs_a_valid_check_digit(self):
        text = ADHOC_TEXT.replace("DE0007164600", "DE0007164601")
        assert parse_alert(mail(text=text)) is None

    def test_several_share_classes_each_once(self):
        text = ADHOC_TEXT.replace(
            "ISIN:        DE0007164600",
            "ISIN: DE0007164600, ISIN: DE0008404005\nISIN: DE0007164600",
        )
        alert = parse_alert(mail(text=text))
        assert alert is not None
        assert alert.isins == ("DE0007164600", "DE0008404005")

    @pytest.mark.parametrize(
        "link",
        [
            "http://www.eqs-news.com/news/adhoc/beispiel/2412345",  # ohne TLS
            "https://www.eqs-news.com.evil.example/news/adhoc/beispiel/2412345",
            "https://evil-eqs-news.com/news/adhoc/beispiel/2412345",
            "https://user:pw@www.eqs-news.com/news/adhoc/beispiel/2412345",
            "javascript:alert(1)",
            "https://www.eqs-news.com/watchlist/",  # keine Mitteilung
            # Umleitung ueber einen Zaehldienst
            "https://t.hubspotlinks.example/Ctc/x?u=https%3A%2F%2Fwww.eqs-news.com%2Fnews%2F",
            # Ein Browser liest den Backslash als „/“ und oeffnet evil.example
            "https://evil.example\\www.eqs-news.com/news/ad-hoc/beispiel/abc_de",
            "https://www.eqs-news.com:8443/news/ad-hoc/beispiel/abc_de",
            "https://www.eqs-news.com/news/ad-hoc/<script>/abc_de",
        ],
    )
    def test_only_links_to_eqs_over_https(self, link):
        text = ADHOC_TEXT.replace(LINK, link).replace(UNSUBSCRIBE, "")
        assert parse_alert(mail(text=text)) is None

    @pytest.mark.parametrize(
        "slug",
        ["sap-se-annual-accounts-2026", "xyz-ag-neues-risikoprofil", "hamburger-kontor-ag-login"],
    )
    def test_any_headline_in_the_link(self, slug):
        link = LINK.replace("sap-se-beispielmeldung-zur-prognose", slug)
        alert = parse_alert(mail(text=ADHOC_TEXT.replace(LINK, link)))
        assert alert is not None
        assert alert.url == link

    def test_a_link_at_the_end_of_a_sentence(self):
        text = ADHOC_TEXT.replace(f"Mitteilung lesen: {LINK}", f"Zur Mitteilung: {LINK}. Weiter")
        alert = parse_alert(mail(text=text))
        assert alert is not None
        assert (alert.url, alert.language) == (LINK, "de")

    def test_the_link_without_query_and_anchor(self):
        text = ADHOC_TEXT.replace(LINK, f"{LINK}?utm_source=alert#top")
        alert = parse_alert(mail(text=text))
        assert alert is not None
        assert alert.url == LINK

    def test_without_a_date_no_alert(self):
        assert parse_alert(mail(sent=None)) is None

    def test_encoded_subject_and_body(self):
        message = mail("EQS-Adhoc: Müller AG: Übernahme geprüft", text=None)
        message.set_content(ADHOC_TEXT.replace("SAP SE", "Müller AG"), cte="base64")
        decoded = parse_message(message.as_bytes())
        assert decoded is not None
        alert = parse_alert(decoded)
        assert alert is not None
        assert alert.title == "Müller AG: Übernahme geprüft"


class TestAuthenticated:
    def test_dkim_of_eqs_checked_by_the_own_provider(self):
        assert authenticated(mail(), AUTHSERV)

    def test_dmarc_for_exactly_the_sender(self):
        header = f"{AUTHSERV}; dkim=none; dmarc=pass (p=REJECT) header.from=eqs-news.com"
        assert authenticated(mail(auth=[header]), AUTHSERV)

    def test_the_authserv_id_ignores_case_and_a_version(self):
        assert authenticated(mail(auth=[AUTH_OK.replace(AUTHSERV, "MX.Example.NET 1")]), AUTHSERV)

    @pytest.mark.parametrize(
        "header",
        [
            f"{AUTHSERV}; dkim=fail header.d=eqs-news.com; dmarc=fail header.from=eqs-news.com",
            f"{AUTHSERV}; dkim=pass header.d=attacker.example; spf=pass",
            f"{AUTHSERV}; dkim=pass header.d=eqs-news.com.attacker.example",
            f"{AUTHSERV}; dmarc=pass header.from=attacker.example",
            # Kommentar mit Semikolon und „pass“: zaehlt nicht
            f"{AUTHSERV}; dkim=neutral (dkim=pass; header.d=eqs-news.com) header.d=eqs-news.com",
            "other.example; dkim=pass header.d=eqs-news.com",
        ],
    )
    def test_not_checked_as_eqs(self, header):
        assert not authenticated(mail(auth=[header]), AUTHSERV)

    def test_only_the_topmost_header_counts(self):
        """Den obersten Kopf schreibt der eigene Anbieter; tiefere kann der Absender mitschicken."""
        forged = f"{AUTHSERV}; dkim=pass header.d=eqs-news.com"
        own = f"{AUTHSERV}; dkim=fail header.d=eqs-news.com"
        assert not authenticated(mail(auth=[own, forged]), AUTHSERV)

    def test_without_a_check_no_trust(self):
        assert not authenticated(mail(auth=[]), AUTHSERV)
        assert not authenticated(mail(), "")

    @pytest.mark.parametrize(
        "sender",
        [
            "EQS News <alerts@eqs-news.com.attacker.example>",
            "EQS News <alerts@evil-eqs-news.com>",
            "alerts@eqs-news.com, other@attacker.example",
            None,
        ],
    )
    def test_the_sender_is_a_domain_of_eqs(self, sender):
        assert not authenticated(mail(sender=sender), AUTHSERV)

    def test_a_second_from_header_is_refused(self):
        data = raw(mail()).replace(b"From: ", b"From: other@attacker.example\nFrom: ", 1)
        message = parse_message(data)
        assert message is not None
        assert len(message.get_all("From") or []) == 2
        assert not authenticated(message, AUTHSERV)

    def test_subdomains_of_eqs_count(self):
        header = f"{AUTHSERV}; dkim=pass header.i=@mailing.eqs.com"
        assert authenticated(mail(sender="alerts@news.eqs.com", auth=[header]), AUTHSERV)

    def test_as_received_from_the_mailbox(self):
        message = received(mail(auth=[]), f"Authentication-Results: {AUTH_OK}")
        assert authenticated(message, AUTHSERV)

    def test_reason_action_and_comments_are_fine(self):
        header = (
            f"{AUTHSERV}; spf=pass (sender IP is 192.0.2.1) smtp.mailfrom=eqs-news.com; dkim=pass "
            "(signature was verified) header.d=eqs-news.com; dmarc=pass action=none "
            'header.from=eqs-news.com; compauth=pass reason="100 (ok)"'
        )
        assert authenticated(received(mail(auth=[]), f"Authentication-Results: {header}"), AUTHSERV)

    def test_a_folded_header_counts(self):
        message = received(
            mail(auth=[]),
            f"Authentication-Results: {AUTHSERV};",
            "\tdkim=pass header.d=eqs-news.com header.s=s1;",
            "\tspf=pass smtp.mailfrom=eqs-news.com",
        )
        assert authenticated(message, AUTHSERV)

    @pytest.mark.parametrize(
        "header",
        [
            # Der Anbieter uebernimmt den Absender des Umschlags; ``policy.default`` dekodierte das
            # Wort nach RFC 2047 zu „ dkim=pass header.d=eqs-news.com “ (Security-Review D6.7)
            f"{AUTHSERV}; spf=pass smtp.mailfrom="
            "=?x?q?_dkim=3Dpass_header.d=3Deqs-news.com_?=@attacker.example",
            f'{AUTHSERV}; spf=pass smtp.mailfrom="=?x?q?_dkim=3Dpass_header.d=3Deqs-news.com_?="'
            "@attacker.example",
            # In Anfuehrungszeichen bleibt es ein Wert, auch mit Leerzeichen oder Semikolon
            f'{AUTHSERV}; spf=pass smtp.mailfrom="x dkim=pass header.d=eqs-news.com"@attacker.example',
            f'{AUTHSERV}; spf=pass smtp.mailfrom="x;dkim=pass header.d=eqs-news.com"@attacker.example',
            # Eigenschaften gelten nur fuer ihr eigenes Ergebnis
            f"{AUTHSERV}; spf=pass header.d=eqs-news.com",
            f"{AUTHSERV}; dkim=pass reason=x dkim=pass header.d=eqs-news.com",
            f"{AUTHSERV}; dkim=pass header.d=attacker.example header.d=eqs-news.com",
            f'{AUTHSERV}; dkim=pass header.d="eqs-news.com x"',
            # nicht sauber beendet
            f'{AUTHSERV}; dkim=pass header.d=eqs-news.com; spf=pass smtp.mailfrom="x',
            f"{AUTHSERV}; dkim=pass header.d=eqs-news.com (offen",
        ],
    )
    def test_values_taken_over_from_the_sender_do_not_count(self, header):
        message = received(mail(auth=[]), f"Authentication-Results: {header}")
        assert not authenticated(message, AUTHSERV)

    @pytest.mark.parametrize(
        "sender",
        [
            "=?utf-8?q?alerts=40eqs-news.com?=",
            "=?utf-8?q?alerts=40eqs-news.com?= <x@attacker.example>",
            "alerts@eqs-news.com <x@attacker.example>",
        ],
    )
    def test_the_sender_as_received_without_decoding(self, sender):
        data = raw(mail(sender=None, auth=[]))
        head = f"From: {sender}\r\nAuthentication-Results: {AUTH_OK}\r\n".encode("ascii")
        message = parse_message(head + data)
        assert message is not None
        assert not authenticated(message, AUTHSERV)

    def test_an_encoded_display_name_is_fine(self):
        data = raw(mail(sender=None, auth=[]))
        head = f"From: =?utf-8?q?EQS_News?= <alerts@eqs-news.com>\r\nAuthentication-Results: {AUTH_OK}\r\n"
        message = parse_message(head.encode("ascii") + data)
        assert message is not None
        assert authenticated(message, AUTHSERV)

    @pytest.mark.parametrize("name", ["Subject", "Date", "Sender"])
    def test_a_doubled_header_is_refused(self, name):
        """Vor eine echte Mail von EQS gesetzt, laese ``email`` den ersten, DKIM den letzten."""
        message = received(
            mail(auth=[]),
            f"Authentication-Results: {AUTH_OK}",
            f"{name}: EQS-Adhoc: SAP SE: Gefaelscht",
            f"{name}: alerts@eqs-news.com" if name == "Sender" else f"{name}: x",
        )
        assert not authenticated(message, AUTHSERV)


class TestReadOnly:
    @pytest.mark.parametrize(
        ("name", "args"),
        [
            ("CAPABILITY", ()),
            ("LOGIN", ("user", "pw")),
            ("EXAMINE", ("INBOX",)),
            ("SEARCH", ("SINCE", "01-Dec-2026")),
            ("FETCH", ("1,2", "(RFC822.SIZE)")),
            ("FETCH", ("2", "(BODY.PEEK[])")),
            ("NOOP", ()),
            ("LOGOUT", ()),
        ],
    )
    def test_reading_is_allowed(self, name, args):
        check_command(name, args)

    @pytest.mark.parametrize(
        ("name", "args"),
        [
            ("SELECT", ("INBOX",)),
            ("STORE", ("1", "+FLAGS", "(\\Seen)")),
            ("COPY", ("1", "Archiv")),
            ("MOVE", ("1", "Archiv")),
            ("EXPUNGE", ()),
            ("DELETE", ("INBOX",)),
            ("APPEND", ("INBOX", None, None, b"x")),
            ("CREATE", ("Neu",)),
            ("RENAME", ("INBOX", "Alt")),
            ("UID", ("STORE", "1", "+FLAGS", "(\\Deleted)")),
            ("AUTHENTICATE", ("PLAIN",)),
            ("FETCH", ("1", "(BODY[])")),
            ("FETCH", ("1", "(RFC822)")),
            ("FETCH", ("1", "(BODY.PEEK[] FLAGS)")),
            ("FETCH", ("1", "()")),
        ],
    )
    def test_anything_that_could_change_the_mailbox_is_refused(self, name, args):
        with pytest.raises(ForbiddenCommand) as caught:
            check_command(name, args)
        assert str(caught.value) == name  # nur der Befehl, keine Argumente

    def test_the_connection_refuses_before_sending(self, monkeypatch):
        sent: list[str] = []
        monkeypatch.setattr(imaplib.IMAP4, "_command", lambda self, name, *args: sent.append(name))
        connection = object.__new__(ReadOnlyImap)
        connection._command("EXAMINE", "INBOX")
        with pytest.raises(ForbiddenCommand):
            connection._command("STORE", "1", "+FLAGS", "(\\Deleted)")
        assert sent == ["EXAMINE"]
        assert {"STORE", "SELECT", "EXPUNGE"}.isdisjoint(ALLOWED_COMMANDS)

    def test_tls_checks_certificate_and_name(self, monkeypatch):
        context = imap_context()
        assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
        calls: list[dict[str, Any]] = []

        class Recording:
            def __init__(self, host: str, port: int, **kwargs: Any) -> None:
                calls.append({"host": host, "port": port, **kwargs})

        monkeypatch.setattr(eqs, "ReadOnlyImap", Recording)
        eqs.connect(ACCESS)
        [call] = calls
        assert (call["host"], call["port"]) == ("imap.example.net", 993)
        assert call["ssl_context"].verify_mode == ssl.CERT_REQUIRED
        assert call["timeout"] > 0

    def test_the_search_date_ignores_the_locale(self):
        assert imap_date(datetime(2026, 3, 5, tzinfo=UTC)) == "05-Mar-2026"
        assert imap_date(datetime(2026, 12, 31, tzinfo=UTC)) == "31-Dec-2026"


class FakeImap:
    """Ein Postfach im Speicher mit den Antworten von ``imaplib``; protokolliert die Befehle."""

    def __init__(
        self,
        messages: Sequence[bytes] = (),
        *,
        sizes: dict[int, int] | None = None,
        login_error: Exception | None = None,
        examine: str = "OK",
    ) -> None:
        self.messages = list(messages)
        self.sizes = sizes or {}
        self.login_error = login_error
        self.examine = examine
        self.calls: list[tuple[Any, ...]] = []

    def login(self, user: str, password: str):
        self.calls.append(("LOGIN", user))
        self.password = password
        if self.login_error is not None:
            raise self.login_error
        return "OK", [b"LOGIN completed"]

    def select(self, mailbox: str = "INBOX", readonly: bool = False):
        self.calls.append(("SELECT", mailbox, readonly))
        return self.examine, [str(len(self.messages)).encode()]

    def search(self, charset, *criteria):
        self.calls.append(("SEARCH", *criteria))
        return "OK", [" ".join(str(i + 1) for i in range(len(self.messages))).encode()]

    def fetch(self, message_set: str, message_parts: str):
        check_command("FETCH", (message_set, message_parts))
        self.calls.append(("FETCH", message_set, message_parts))
        numbers = [int(n) for n in message_set.split(",")]
        if message_parts == "(RFC822.SIZE)":
            return "OK", [
                f"{n} (RFC822.SIZE {self.sizes.get(n, len(self.messages[n - 1]))})".encode()
                for n in numbers
            ]
        [n] = numbers
        body = self.messages[n - 1]
        return "OK", [(f"{n} (BODY[] {{{len(body)}}}".encode(), body), b")"]

    def logout(self):
        self.calls.append(("LOGOUT",))
        return "BYE", [b"bye"]


class TestReadMessages:
    def test_reads_only_with_examine_and_peek(self):
        box = FakeImap([b"eins", b"zwei"])
        messages, too_large = read_messages(box, "INBOX", SINCE)
        assert (messages, too_large) == ([b"eins", b"zwei"], 0)
        assert box.calls[0] == ("SELECT", "INBOX", True)
        assert box.calls[1] == ("SEARCH", "SINCE", "01-Dec-2026")  # ein Tag Spielraum
        assert [c[2] for c in box.calls if c[0] == "FETCH"] == [
            "(RFC822.SIZE)",
            "(BODY.PEEK[])",
            "(BODY.PEEK[])",
        ]

    def test_skips_mails_that_are_too_large(self):
        box = FakeImap([b"eins", b"zwei", b"x" * 20], sizes={1: MAX_MESSAGE_BYTES + 1})
        messages, too_large = read_messages(box, "INBOX", SINCE, max_bytes=10)
        assert (messages, too_large) == ([b"zwei"], 2)  # die dritte log bei der Groesse

    def test_only_the_newest(self):
        box = FakeImap([b"1", b"2", b"3"])
        messages, _ = read_messages(box, "INBOX", SINCE, limit=2)
        assert messages == [b"2", b"3"]

    def test_an_empty_mailbox(self):
        box = FakeImap([])
        assert read_messages(box, "INBOX", SINCE) == ([], 0)
        assert [c[0] for c in box.calls] == ["SELECT", "SEARCH"]

    def test_a_folder_that_does_not_open(self):
        with pytest.raises(ImapFailed, match="EXAMINE"):
            read_messages(FakeImap([b"1"], examine="NO"), "Alarme", SINCE)


class TestEqsNews:
    def provider(self, box: FakeImap) -> EqsNews:
        return EqsNews(ACCESS, connect=lambda access: box)

    def test_one_raw_news_per_wanted_isin_of_a_checked_mail(self):
        text = ADHOC_TEXT.replace(
            "ISIN:        DE0007164600", "ISIN: DE0007164600 ISIN: DE0008404005"
        )
        box = FakeImap([raw(mail(text=text))])
        batch = self.provider(box).fetch([SAP], SINCE)
        assert (batch.errors, batch.asked) == ({}, 1)
        [(isin, news)] = batch.raw
        assert isin == "DE0007164600"
        assert (news.kind, news.matched_by, news.source, news.language) == (
            "adhoc",
            "disclosure",
            EQS_SOURCE,
            "de",
        )
        assert (news.url, news.summary, news.tickers) == (LINK, None, ())
        assert box.password == PASSWORD
        assert box.calls[-1] == ("LOGOUT",)

    def test_unchecked_or_unknown_mails_count_only_in_the_log(self, caplog):
        forged = mail(auth=[f"{AUTHSERV}; dkim=fail header.d=eqs-news.com"])
        unknown = mail("Ihre Watchlist", text="Nichts von Belang")
        box = FakeImap([raw(forged), raw(unknown), b"\xff\xfe kaputt", raw(mail())])
        with caplog.at_level(logging.DEBUG):
            batch = self.provider(box).fetch([SAP, ALLIANZ], SINCE)
        assert [isin for isin, _ in batch.raw] == ["DE0007164600"]
        # die kaputte Mail hat keinen Absender von EQS
        assert "2 ohne Pruefung als EQS, 1 nicht erkannt" in caplog.text
        assert "Beispielmeldung" not in caplog.text and "Watchlist" not in caplog.text

    @pytest.mark.parametrize(
        "error",
        [
            imaplib.IMAP4.error(f"b'[AUTHENTICATIONFAILED] Invalid credentials for {USER}'"),
            OSError("connection refused"),
            TimeoutError(),
        ],
    )
    def test_a_mailbox_that_cannot_be_read(self, error, caplog):
        box = FakeImap([raw(mail())], login_error=error)
        with caplog.at_level(logging.DEBUG):
            batch = self.provider(box).fetch([SAP], SINCE)
        assert batch.raw == []
        [(key, reason)] = batch.errors.items()
        assert key == "*" and reason.startswith("Postfach nicht lesbar (")
        for secret in (USER, PASSWORD, "Invalid credentials", "refused"):
            assert secret not in reason and secret not in caplog.text
        assert box.calls[-1] == ("LOGOUT",)

    def test_a_failed_connection_is_a_failed_run(self):
        def refuse(access: ImapAccess) -> Any:
            raise ConnectionRefusedError("nein")

        store = FakeStore([SAP])
        result = collect_news(
            store, [EqsNews(ACCESS, connect=refuse)], since=SINCE, now=lambda: SENT
        )
        assert result.status == {"eqs": "failed"}
        assert store.runs[0]["errors"] == {"*": "Postfach nicht lesbar (ConnectionRefusedError)"}

    def test_stored_as_disclosure_main_topic_with_full_confidence(self):
        store = FakeStore([SAP, ALLIANZ])
        box = FakeImap(
            [
                raw(mail()),
                raw(
                    mail(
                        "EQS-DD: Allianz SE: Max Muster, buy",
                        text=DD_TEXT,
                        message_id="<b2@eqs-news.com>",
                    )
                ),
            ]
        )
        result = collect_news(
            store, [EqsNews(ACCESS, connect=lambda a: box)], since=SINCE, now=lambda: SENT
        )
        assert result.status == {"eqs": "success"}
        entries = {s.entry.item.kind: s.entry for s in result.stored}
        adhoc = entries["adhoc"]
        assert (adhoc.item.provider, adhoc.item.source, adhoc.item.language) == (
            "eqs",
            EQS_SOURCE,
            "de",
        )
        [link] = adhoc.links
        assert (link.isin, link.matched_by, link.relevance, link.confidence) == (
            "DE0007164600",
            "disclosure",
            "main",
            1.0,
        )
        assert entries["directors_dealings"].links[0].isin == "DE0008404005"

    def test_two_voting_rights_with_the_same_headline(self):
        """Jede Stimmrechtsmitteilung einer Gesellschaft heisst gleich; beide zaehlen."""
        other = "d3b5f7a9-2c4e-4b6d-8f0a-3e5c7b9d1f2a_de"
        siemens = NewsRef("DE0007236101", "Siemens AG", frozenset({"SIE.DE"}), "SIE.DE", "equity")
        store = FakeStore([siemens])
        box = FakeImap(
            [
                raw(mail("Alarm", text=PVR_TEXT, message_id="<p1@eqs-news.com>")),
                raw(
                    mail(
                        "Alarm",
                        text=PVR_TEXT.replace(PVR_ID, other),
                        message_id="<p2@eqs-news.com>",
                    )
                ),
            ]
        )
        result = collect_news(
            store, [EqsNews(ACCESS, connect=lambda a: box)], since=SINCE, now=lambda: SENT
        )
        assert len(result.stored) == 2
        assert {s.entry.item.provider_id for s in result.stored} == {
            f"eqs:{PVR_ID}",
            f"eqs:{other}",
        }

    def test_older_mails_than_since_are_dropped(self):
        store = FakeStore([SAP])
        box = FakeImap([raw(mail(sent=datetime(2026, 12, 1, 9, 0, tzinfo=UTC)))])
        result = collect_news(
            store, [EqsNews(ACCESS, connect=lambda a: box)], since=SINCE, now=lambda: SENT
        )
        assert result.stored == []


class FakeStore:
    def __init__(self, refs: list[NewsRef]) -> None:
        self.refs = refs
        self.runs: list[dict[str, Any]] = []

    def news_refs(self) -> list[NewsRef]:
        return self.refs

    def write_news(self, *, provider, started_at, finished_at, status, entries, errors):
        del started_at, finished_at
        self.runs.append({"provider": provider, "status": status, "errors": dict(errors)})
        return len(self.runs), [StoredNews(i + 1, e, True, e.links) for i, e in enumerate(entries)]


def test_the_order_of_the_sources():
    """yfinance, dann die EQS-Alarme (nur mit Zugang), zuletzt GDELT als Ersatzquelle."""
    from va_market_data.entrypoints.service import news_providers

    assert [p.name for p in news_providers(gdelt=True, eqs=ACCESS)] == ["yahoo", "eqs", "gdelt"]
    assert [p.name for p in news_providers(gdelt=False, eqs=None)] == ["yahoo"]


def test_a_batch_without_mails_is_a_success():
    batch = EqsNews(ACCESS, connect=lambda a: FakeImap([])).fetch([SAP], SINCE)
    assert batch == NewsBatch([], {}, asked=1, language="de")
