"""Nachgebildete FinTS-Bank für die Tests des FinTS-Adapters (D9.2), ohne Netz.

``FakeBank`` steht an der Stelle von ``requests.Session``: Der Adapter schickt seine Nachrichten
mit ``post`` wie an eine echte Bank (Base64, FinTS 3.0), python-fints liest die Antworten wie
echte. Die Bank versteht genau, was der Abruf braucht: Dialog mit System-ID, TAN-Verfahren
(entkoppelt in der App, chipTAN mit Text oder Bild), Konten (UPD), Depotaufstellung (HKWPD mit
Aufsetzpunkt), Dialogende. Sie merkt sich, was ankam (``messages``, ``bodies``).
"""

from __future__ import annotations

import base64
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, ClassVar

import pytest
from fints.formals import (
    KTZ1,
    AccountInformation,
    AllowedTransaction,
    BankIdentifier,
    ChallengeValidUntil,
    GetSEPAAccountParameter1,
    Language2,
    ParameterPinTan,
    ParameterTwostepTAN7,
    Response,
    SupportedHBCIVersions2,
    SupportedLanguages2,
    TransactionTanRequired,
    TwoStepParameters7,
)
from fints.segments.accounts import HISPA1, HISPAS1
from fints.segments.auth import HIPINS1, HITAN7, HITANS7
from fints.segments.bank import HIBPA3, HIUPA4, HIUPD6
from fints.segments.depot import HIWPD5, HIWPD6
from fints.segments.dialog import HIRMG2, HIRMS2, HISYN4
from fints.segments.message import HNHBK3, HNHBS1
from fints.types import SegmentSequence

if TYPE_CHECKING:
    from fints.segments.base import FinTS3Segment

BLZ = "12030000"
LOGIN = "alice.depot"
PIN = "Geheim-4711"
TAN = "918273"
GIRO = "1234567890"
DEPOT = "987654321"
CARD = "4930123412341234"  # Kreditkarte, Kontoart 50: kein Depot
SYSTEM_ID = "SYS4711"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 300  # nur die Signatur zählt

MT535 = (
    "\r\n:16R:GENL\r\n:98A::STAT//20251205\r\n:97A::SAFE//12030000/987654321\r\n:16S:GENL\r\n"
    ":16R:FIN\r\n:35B:ISIN DE0005140008\r\n/DE/514000\r\nDEUTSCHE BANK AG NA O.N.\r\n"
    ":90B::MRKT//ACTU/EUR12,5\r\n:98A::PRIC//20251204\r\n:93B::AGGR//UNIT/10,\r\n"
    ":19A::HOLD//EUR125,\r\n:70E::HOLD//1STK++++20250818\r\n2210,5551139+EUR\r\n:16S:FIN\r\n-"
)
MT535_SECOND = (
    "\r\n:16R:GENL\r\n:98A::STAT//20251205\r\n:16S:GENL\r\n"
    ":16R:FIN\r\n:35B:ISIN LU0635178014\r\n/DE/ETF127\r\nCOMS.-MSCI EM.M.T.U.ETF I\r\n"
    ":90B::MRKT//ACTU/EUR38,82\r\n:93B::AGGR//UNIT/16,8211\r\n:16S:FIN\r\n-"
)


def _tan_parameters(
    function: str,
    *,
    decoupled: bool,
    optical: bool = False,
    media: bool = False,
    pace: tuple[int | None, int | None, int | None] = (2, 2, 999),
) -> TwoStepParameters7:
    """``optical``: chipTAN mit Flackercode; ``media``: verlangt den Namen eines TAN-Mediums;
    ``pace``: erste und folgende Statusabfrage in Sekunden, hoechstens so viele (D9.3a)."""
    first, every, limit = pace
    if decoupled:
        tech_id, zka_id, zka_version, name = "Decoupled", "Decoupled", "", "DKB App"
    elif optical:
        tech_id, zka_id, zka_version, name = "HHD1.4OPT", "HHDOPT1", "1.4", "chipTAN optisch"
    else:
        tech_id, zka_id, zka_version, name = "HHD1.5QR", "HHD", "1.5", "chipTAN QR"
    return TwoStepParameters7(
        security_function=function,
        tan_process="2",
        tech_id=tech_id,
        zka_id=zka_id,
        zka_version=zka_version,
        name=name,
        max_length_input=0 if decoupled else 6,
        allowed_format="2" if decoupled else "1",
        text_return_value="DKB-App" if decoupled else "TAN",
        max_length_return_value=2048,
        multiple_tans_allowed=False,
        tan_time_dialog_association="2",
        cancel_allowed=False,
        sms_charge_account_required="0",
        principal_account_required="0",
        challenge_class_required=False,
        challenge_structured=True,
        initialization_mode="00",
        description_required="2" if media else "0",
        response_hhd_uc_required=False,
        supported_media_number=2 if media else None,
        decoupled_max_poll_number=limit if decoupled else None,
        wait_before_first_poll=first if decoupled else None,
        wait_before_next_poll=every if decoupled else None,
        manual_confirmation_allowed=False if decoupled else None,
        automated_polling_allowed=True if decoupled else None,
    )


class Reply:
    def __init__(self, status_code: int, content: bytes) -> None:
        self.status_code = status_code
        self.content = content


@dataclass
class FakeBank:
    """Eine Bank mit FinTS 3.0 PIN/TAN. ``tan_mode``: ``decoupled`` (App, ``pending`` mal „noch
    nicht freigegeben“), ``chiptan`` (TAN ``tan``, mit ``image`` als Bild) oder ``none`` (keine
    Freigabe nötig). ``mechanisms``: angebotene Verfahren (Standard je nach ``tan_mode``).
    ``holdings``: Teile der Depotaufstellung, mehr als einer mit Aufsetzpunkt, leer: „keine
    Einträge“ (3010) ohne Aufstellung. ``fail``: Segment → Fehlercode der Bank (bei HKIDN auf das
    Segment, sonst auch). ``wpd_needs_tan``: Der Abruf des Depots braucht eine eigene Freigabe.
    ``depots`` Wertpapierdepots (Kontoart 30), ``fund_depots`` Fondsdepots (60), dazu immer ein
    Girokonto und eine Kreditkarte. ``bootstrap_notice``: Code für die ganze Nachricht im
    Vorgespräch (dem ersten Dialog), den python-fints dort duldet. Verfahren: 940 entkoppelt,
    972 chipTAN QR, 973 chipTAN optisch, 941 entkoppelt mit TAN-Medium. ``pace``: Takt der
    Statusabfragen von 940 (erste, folgende in Sekunden, Hoechstzahl).
    """

    LOGIN: ClassVar[str] = LOGIN
    PIN: ClassVar[str] = PIN
    TAN: ClassVar[str] = TAN
    DEPOT: ClassVar[str] = DEPOT
    CARD: ClassVar[str] = CARD
    GIRO: ClassVar[str] = GIRO
    SYSTEM_ID: ClassVar[str] = SYSTEM_ID
    PNG: ClassVar[bytes] = PNG
    FIRST_PART: ClassVar[str] = MT535
    SECOND_PART: ClassVar[str] = MT535_SECOND

    pin: str = PIN
    tan_mode: str = "decoupled"
    pending: int = 1
    tan: str = TAN
    image: bool = False
    mechanisms: Sequence[str] | None = None
    holdings: Sequence[str] = (MT535,)
    depots: Sequence[str] = (DEPOT,)
    fund_depots: Sequence[str] = ()
    bootstrap_notice: str | None = None
    wpd_version: int = 6
    wpd_needs_tan: bool = False
    valid_until: datetime | None = None
    pace: tuple[int | None, int | None, int | None] = (2, 2, 999)
    fail: dict[str, str] = field(default_factory=dict)
    status_code: int = 200
    on_post: Callable[[], None] | None = None
    messages: list[list[str]] = field(default_factory=list)
    bodies: list[bytes] = field(default_factory=list)
    timeouts: list[Any] = field(default_factory=list)
    redirects: list[Any] = field(default_factory=list)
    functions: list[str] = field(default_factory=list)  # Sicherheitsfunktion je Nachricht
    dialogs: int = 0
    ended: int = 0
    _pending_wpd: tuple[int, str | None] | None = None
    _parts_sent: int = 0

    # --- requests.Session -----------------------------------------------------------------
    def post(self, url: str, data: bytes | None = None, **kwargs: Any) -> Reply:
        del url
        if self.on_post is not None:
            self.on_post()
        self.timeouts.append(kwargs.get("timeout"))
        self.redirects.append(kwargs.get("allow_redirects", True))
        body = base64.b64decode(data or b"")
        self.bodies.append(body)
        message = SegmentSequence(body)
        self.messages.append(
            [s.header.type for s in message.find_segments(callback=lambda _s: True)]
        )
        if self.status_code != 200:
            return Reply(self.status_code, b"")
        return Reply(200, base64.b64encode(self._answer(message)))

    # --- Inhalt --------------------------------------------------------------------------
    @property
    def offered(self) -> list[str]:
        if self.mechanisms is not None:
            return list(self.mechanisms)
        return {"decoupled": ["940", "972"], "chiptan": ["972"], "none": ["940"]}[self.tan_mode]

    def _bpd(self) -> list[FinTS3Segment]:
        parameters = [
            _tan_parameters("940", decoupled=True, pace=self.pace),
            _tan_parameters("941", decoupled=True, media=True),
            _tan_parameters("972", decoupled=False),
            _tan_parameters("973", decoupled=False, optical=True),
        ]
        tans = [
            TransactionTanRequired("HKSPA", False),
            TransactionTanRequired("HKWPD", self.wpd_needs_tan),
            TransactionTanRequired("HKSAL", False),
            TransactionTanRequired("HKCCS", True),
            TransactionTanRequired("HKTAN", False),
        ]
        return [
            HIBPA3(
                bpd_version=7,
                bank_identifier=BankIdentifier("280", BLZ),
                bank_name="Testbank",
                number_tasks=1,
                supported_languages=SupportedLanguages2([Language2.DE]),  # pyright: ignore[reportAttributeAccessIssue] - Enum von python-fints
                supported_hbci_version=SupportedHBCIVersions2(["300"]),
            ),
            HITANS7(
                max_number_tasks=1,
                min_number_signatures=1,
                security_class=1,
                parameter=ParameterTwostepTAN7(
                    onestep_method_allowed=False,
                    multiple_tasks_allowed=False,
                    task_hash_algorithm="0",
                    twostep_parameters=parameters,
                ),
            ),
            HIPINS1(
                max_number_tasks=1,
                min_number_signatures=1,
                security_class=1,
                parameter=ParameterPinTan(
                    min_pin_length=5,
                    max_pin_length=38,
                    max_tan_length=6,
                    user_id_field_text="Anmeldename",
                    customer_id_field_text="Kunden-ID",
                    transaction_tans_required=tans,
                ),
            ),
            HISPAS1(
                max_number_tasks=1,
                min_number_signatures=1,
                security_class=1,
                parameter=GetSEPAAccountParameter1(
                    single_account_query_allowed=True,
                    national_account_allowed=False,
                    structured_purpose_allowed=False,
                    supported_sepa_formats=["urn:iso:std:iso:20022:tech:xsd:pain.001.001.03"],
                ),
            ),
        ]

    def _raw_bpd(self) -> list[bytes]:
        """Parametersegmente ohne Klasse in python-fints, als Text."""
        return [
            f"HIWPDS:{{n}}:{self.wpd_version}:4+1+1+0+J:J'".encode(),
            b"HICCSS:{n}:1:4+1+1+0'",  # Ueberweisung: fuer den Test der Erlaubnisliste
            b"HITABS:{n}:4:4+1+1+0'",  # TAN-Medien: ebenso
        ]

    def _upd(self) -> list[FinTS3Segment]:
        bank = BankIdentifier("280", BLZ)
        accounts = [
            HIUPD6(
                account_information=AccountInformation(GIRO, "", bank),
                iban="DE02120300001234567890",
                customer_id=LOGIN,
                account_type=1,
                account_currency="EUR",
                name_account_owner_1="Alice Muster",
                allowed_transactions=[
                    AllowedTransaction("HKSPA", 1),
                    AllowedTransaction("HKSAL", 1),
                ],
            )
        ]
        accounts.append(
            HIUPD6(
                account_information=AccountInformation(CARD, "", bank),
                iban="",
                customer_id=LOGIN,
                account_type=50,
                account_currency="EUR",
                name_account_owner_1="Alice Muster",
                allowed_transactions=[AllowedTransaction("HKKKU", 1)],
            )
        )
        accounts += [
            HIUPD6(
                account_information=AccountInformation(depot, "", bank),
                iban="",
                customer_id=LOGIN,
                account_type=kind,
                account_currency="EUR",
                name_account_owner_1="Alice Muster",
                allowed_transactions=[AllowedTransaction("HKWPD", 1)],
            )
            for depot, kind in [
                *((d, 30) for d in self.depots),
                *((d, 60) for d in self.fund_depots),
            ]
        ]
        return [HIUPA4(user_identifier=LOGIN, upd_version=3, upd_usage="0"), *accounts]

    def _challenge(self, process: str) -> FinTS3Segment:
        valid = None
        if self.valid_until is not None:
            valid = ChallengeValidUntil(date=self.valid_until.date(), time=self.valid_until.time())
        if self.tan_mode == "decoupled":
            return HITAN7(
                tan_process=process,
                task_reference="TASK-1",
                challenge="Bitte bestätigen Sie den Vorgang in Ihrer <b>DKB-App</b>.",
                challenge_valid_until=valid,
            )
        hhduc = None
        if self.image:
            kind = b"image/png"
            hhduc = len(kind).to_bytes(2, "big") + kind + len(PNG).to_bytes(2, "big") + PNG
        return HITAN7(
            tan_process=process,
            task_reference="TASK-1",
            challenge="Bitte geben Sie die TAN aus Ihrem TAN-Generator ein.",
            challenge_hhduc=hhduc,
        )

    def _answer(self, message: SegmentSequence) -> bytes:
        head: Any = message.find_segment_first("HNHBK")
        dialog_id = head.dialog_id
        if dialog_id == "0":
            self.dialogs += 1
            dialog_id = f"DIALOG-{self.dialogs}"
        segments: list[FinTS3Segment] = []
        raw: list[bytes] = []
        answers: list[tuple[int, list[Response]]] = []
        overall = [Response("0010", "", "Nachricht entgegengenommen.")]

        signature: Any = message.find_segment_first("HNSHA")
        head_of_signature: Any = message.find_segment_first("HNSHK")
        if head_of_signature is not None:
            self.functions.append(str(head_of_signature.security_function))
        idn = message.find_segment_first("HKIDN")
        tan = message.find_segment_first("HKTAN")
        if idn is not None and signature.user_defined_signature.pin != self.pin:
            overall = [Response("9800", "", "Dialog abgebrochen.")]
            answers.append((idn.header.number, [Response("9931", "", "PIN ungültig.")]))
            return self._render(head.message_number, dialog_id, overall, answers, [], [])
        if idn is not None:
            if "HKIDN" in self.fail:
                overall = [Response("9050", "", "Teilweise fehlerhaft.")]
                answers.append((idn.header.number, [Response(self.fail["HKIDN"], "", "Fehler.")]))
            if self.bootstrap_notice is not None and self.dialogs == 1:
                overall.append(Response(self.bootstrap_notice, "", "Hinweis zum Vorgespräch."))
            segments += self._bpd() + self._upd()
            raw += self._raw_bpd()
            vvb: Any = message.find_segment_first("HKVVB")
            answers.append(
                (
                    vvb.header.number,
                    [
                        Response("3920", "", "Zugelassene Verfahren.", self.offered),
                        Response("0020", "", "Information fehlerfrei entgegengenommen."),
                    ],
                )
            )
        syn = message.find_segment_first("HKSYN")
        if syn is not None:
            segments.append(HISYN4(system_id=SYSTEM_ID))
            answers.append((syn.header.number, [Response("0020", "", "System-ID vergeben.")]))
        wpd = message.find_segment_first("HKWPD")
        if tan is not None and tan.tan_process == "4":
            if self.tan_mode == "none" and wpd is None:
                answers.append((tan.header.number, [Response("3076", "", "Keine SCA nötig.")]))
            else:
                code = "3955" if self.tan_mode == "decoupled" else "0030"
                segments.append(self._challenge("4"))
                answers.append((tan.header.number, [Response(code, "", "Freigabe nötig.")]))
                if wpd is not None:
                    self._pending_wpd = (wpd.header.number, wpd.touchdown_point)
                    wpd = None
        elif tan is not None and tan.tan_process == "S":
            segments.append(HITAN7(tan_process="S", task_reference="TASK-1"))
            if self.pending > 0:
                self.pending -= 1
                answers.append((tan.header.number, [Response("3956", "", "Noch offen.")]))
            else:
                answers.append((tan.header.number, [Response("0020", "", "Freigegeben.")]))
                self._release_wpd(segments, answers)
        elif tan is not None and tan.tan_process == "2":
            if signature.user_defined_signature.tan != self.tan:
                overall = [Response("9050", "", "Teilweise fehlerhaft.")]
                answers.append((tan.header.number, [Response("9941", "", "TAN ungültig.")]))
            else:
                segments.append(HITAN7(tan_process="2", task_reference="TASK-1"))
                answers.append((tan.header.number, [Response("0020", "", "Freigegeben.")]))
                self._release_wpd(segments, answers)
        spa = message.find_segment_first("HKSPA")
        if spa is not None:
            bank = BankIdentifier("280", BLZ)
            segments.append(
                HISPA1(
                    accounts=[
                        KTZ1(True, "DE02120300001234567890", "BYLADEM1001", GIRO, "", bank),
                    ]
                )
            )
            answers.append((spa.header.number, [Response("0020", "", "ok")]))
        if wpd is not None:
            self._holdings(wpd.header.number, wpd.touchdown_point, segments, answers)
        if message.find_segment_first("HKEND") is not None:
            self.ended += 1
            overall = [Response("0100", "", "Dialog beendet.")]
        for kind, code in self.fail.items():
            seg = message.find_segment_first(kind)
            if seg is not None and kind != "HKIDN":
                overall = [Response("9050", "", "Teilweise fehlerhaft.")]
                answers.append((seg.header.number, [Response(code, "", "Fehler.")]))
                segments = [s for s in segments if s.header.reference != seg.header.number]
        return self._render(head.message_number, dialog_id, overall, answers, segments, raw)

    def _release_wpd(self, segments: list[FinTS3Segment], answers: list[Any]) -> None:
        if self._pending_wpd is not None:
            number, touchdown = self._pending_wpd
            self._pending_wpd = None
            self._holdings(number, touchdown, segments, answers)

    def _holdings(
        self,
        number: int,
        touchdown: str | None,
        segments: list[FinTS3Segment],
        answers: list[tuple[int, list[Response]]],
    ) -> None:
        if not self.holdings:
            answers.append((number, [Response("3010", "", "Es liegen keine Einträge vor.")]))
            return
        part = int(touchdown[2:]) if touchdown else 0
        segment_class = HIWPD6 if self.wpd_version == 6 else HIWPD5
        seg = segment_class(holdings=self.holdings[part].encode("iso-8859-1"))
        seg.header.reference = number
        segments.append(seg)
        self._parts_sent += 1
        if part + 1 < len(self.holdings):
            answers.append(
                (number, [Response("3040", "", "Weitere Daten folgen.", [f"TD{part + 1}"])])
            )
        else:
            answers.append((number, [Response("0020", "", "ok")]))

    @staticmethod
    def _render(
        number: int,
        dialog_id: str,
        overall: list[Response],
        answers: list[tuple[int, list[Response]]],
        segments: list[FinTS3Segment],
        raw: list[bytes],
    ) -> bytes:
        out: list[FinTS3Segment] = [HNHBK3(0, 300, dialog_id, number), HIRMG2(overall)]
        for reference, responses in answers:
            seg = HIRMS2(responses)
            seg.header.reference = reference
            out.append(seg)
        out += segments
        rendered: list[bytes] = []
        for index, seg in enumerate(out, start=1):
            seg.header.number = index
            rendered.append(SegmentSequence([seg]).render_bytes())
        n = len(out)
        for text in raw:
            n += 1
            rendered.append(text.replace(b"{n}", str(n).encode()))
        tail = HNHBS1(number)
        tail.header.number = n + 1
        rendered.append(SegmentSequence([tail]).render_bytes())
        out[0].message_size = len(b"".join(rendered))  # pyright: ignore[reportAttributeAccessIssue] - HNHBK3
        rendered[0] = SegmentSequence([out[0]]).render_bytes()
        return b"".join(rendered)


@pytest.fixture
def bank() -> FakeBank:
    return FakeBank()


@pytest.fixture
def make_bank() -> Callable[..., FakeBank]:
    """Eine Bank mit anderen Einstellungen: ``make_bank(tan_mode="chiptan", image=True)``."""
    return FakeBank
