"""J4125-Pruefung des Image von depot-gateway (D9.2, ADR-0008), unter QEMU ohne AVX.

depot-gateway bringt Pakete mit, die nicht im App-Image stehen (python-fints, cryptography). Die
Pruefung des App-Image (check_imports.py) deckt sie deshalb nicht ab. Ablauf wie dort, aber ohne
numpy (steht nicht in diesem Image):

1. Sicherstellen, dass die Emulation greift: CPUID ohne AVX/AVX2, mit SSE4.2. Die Gegenprobe in
   run.sh (eine AVX2-Instruktion endet mit SIGILL) lief vorher.
2. Jede native Erweiterung im Image importieren, dann den Dienst.
3. Rechnen wie im Dienst: Zustand mit Fernet ver- und entschluesseln (cryptography, Rust und
   OpenSSL), eine FinTS-Nachricht lesen und schreiben, eine Depotaufstellung (MT535) lesen.

Aufruf: make check-j4125 (Stufe j4125-check-depot-gateway im Dockerfile)
"""

from __future__ import annotations

import ctypes
import importlib
import mmap
import sys
import sysconfig
from pathlib import Path
from typing import NoReturn


def fail(message: str) -> NoReturn:
    sys.exit(f"FEHLER: {message}")


def cpuid(leaf: int, register: str) -> int:
    """CPUID(leaf, 0) als Maschinencode wie avx2_probe.py; Rueckgabe ``ebx`` oder ``ecx``."""
    move = {"ebx": b"\x89\xd8", "ecx": b"\x89\xc8"}[register]  # mov eax, ebx | mov eax, ecx
    # push rbx ; mov eax, edi ; xor ecx, ecx ; cpuid ; mov eax, <reg> ; pop rbx ; ret
    code = b"\x53\x89\xf8\x31\xc9\x0f\xa2" + move + b"\x5b\xc3"
    page = mmap.mmap(-1, mmap.PAGESIZE, prot=mmap.PROT_READ | mmap.PROT_WRITE | mmap.PROT_EXEC)
    page.write(code)
    address = ctypes.addressof(ctypes.c_char.from_buffer(page))
    return ctypes.CFUNCTYPE(ctypes.c_uint32, ctypes.c_uint32)(address)(leaf)


def native_extension_modules(site_packages: Path) -> list[str]:
    """Alle kompilierten Python-Erweiterungen (.so) unter site-packages als Modulnamen."""
    names = []
    for path in sorted(site_packages.rglob("*.so")):
        if ".cpython-" not in path.name and ".abi3." not in path.name:
            continue
        rel = path.relative_to(site_packages)
        names.append(".".join((*rel.parts[:-1], rel.name.split(".", 1)[0])))
    return names


# 1. Emulation greift? (Bits nach Intel SDM: CPUID 1 ECX 20 SSE4.2, 28 AVX; CPUID 7 EBX 5 AVX2)
features = cpuid(1, "ecx")
if features >> 28 & 1 or cpuid(7, "ebx") >> 5 & 1:
    fail("CPU zeigt AVX/AVX2 - laeuft die Pruefung wirklich unter QEMU (-cpu Denverton)?")
if not features >> 20 & 1:
    fail("SSE4.2 fehlt - das CPU-Modell ist schwaecher als der J4125")
print("CPU-Modell ok: SSE4.2 ja, AVX nein, AVX2 nein")

# 2. Alle nativen Erweiterungen und den Dienst laden
import psycopg  # noqa: E402

if psycopg.pq.__impl__ != "binary":
    fail(f"psycopg laeuft als {psycopg.pq.__impl__!r} statt 'binary' - psycopg[binary] im Lock?")

site_packages = Path(sysconfig.get_paths()["platlib"])
modules = native_extension_modules(site_packages)
if not any(name.startswith("cryptography.") for name in modules):
    fail("cryptography ohne native Erweiterung gefunden - Suche nach .so kaputt?")
failed: list[str] = []
for name in modules:
    try:
        importlib.import_module(name)
    except Exception as exc:  # jeder Fehler zaehlt
        failed.append(f"{name}: {type(exc).__name__}: {exc}")
if failed:
    fail("Import fehlgeschlagen:\n  " + "\n  ".join(failed))
print(f"Native Erweiterungen: alle {len(modules)} geladen, psycopg binary")

service = importlib.import_module("va_depot_gateway.entrypoints.service")
print("depot-gateway geladen")

# 3. Rechnen wie im Dienst
from cryptography.fernet import Fernet  # noqa: E402
from fints.parser import FinTS3Parser  # noqa: E402
from fints.types import SegmentSequence  # noqa: E402

from va_depot_gateway.adapters.fints import FintsDepotSource  # noqa: E402
from va_depot_gateway.adapters.state import StateCipher  # noqa: E402
from va_depot_gateway.domain.mt535 import parse_mt535  # noqa: E402
from va_depot_gateway.entrypoints.settings import DepotGatewaySettings  # noqa: E402

settings = DepotGatewaySettings.model_validate(
    {
        "bank_rpc_key": "j4125-" + "0" * 40,
        "database_url": "postgresql+psycopg://va_bank:x@db:5432/value_analyzer",
        "depot_gateway_fints_product_id": "J4125CHECK",
        "depot_gateway_state_key": Fernet.generate_key().decode(),
    }
)
sources = service.default_sources(settings)
if not any(isinstance(source, FintsDepotSource) for source in sources):
    fail("Mit Produktnummer und Schluessel fehlt die Bank in den Quellen")

cipher = StateCipher(Fernet.generate_key().decode())
state = b"\x00\x01" * 2048
if cipher.open(cipher.seal(state)) != state:
    fail("Fernet-Rundlauf fehlerhaft")

message = b"HNHBK:1:3+000000000120+300+0+1'HIRMG:2:2+0010::Nachricht entgegengenommen.'HNHBS:3:1+1'"
segments = FinTS3Parser().parse_message(message)
if SegmentSequence(segments.segments).render_bytes() != message:
    fail("FinTS-Nachricht nicht verlustfrei gelesen und geschrieben")

statement = parse_mt535(
    "\r\n:16R:GENL\r\n:98A::STAT//20251205\r\n:16S:GENL\r\n"
    ":16R:FIN\r\n:35B:ISIN DE0005140008\r\n:93B::AGGR//UNIT/10,\r\n"
    ":90B::MRKT//ACTU/EUR12,5\r\n:70E::HOLD//1STK\r\n2210,5+EUR\r\n:16S:FIN\r\n-",
    source="j4125",
)
if [holding.isin for holding in statement.holdings] != ["DE0005140008"]:
    fail("MT535 nicht gelesen")

print(f"J4125-Pruefung depot-gateway bestanden (Python {sys.version.split()[0]})")
