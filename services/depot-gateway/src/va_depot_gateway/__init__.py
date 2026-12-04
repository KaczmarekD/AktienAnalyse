"""Service depot-gateway (D8, ADR-0014): liest Depotbestaende aus Dateien und spaeter Banken.

Nur lesend: Der Port ``DepotSource`` hat keine schreibende Operation (BANK-01). PIN und TAN
stecken in ``Secret``, werden nie gespeichert und erscheinen in keinem Log (BANK-04). Der Dienst
laeuft in einem eigenen Container, nicht im Batch und nicht im Worker.
"""
