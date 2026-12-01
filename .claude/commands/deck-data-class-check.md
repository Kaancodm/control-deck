---
description: Begruendet vor der Freigabe die Datenklasse eines Auftrags
argument-hint: <auftrag-json>
---

Lies nur. Begruende fuer `$ARGUMENTS` die Datenklasse, bevor jemand den Auftrag freigibt. Schreibe danach die Tabelle, die Klasse, die erlaubten Lanes und genau eine Folgefrage. Fuehre das Skript aus; rate die Klasse nicht und kopiere keine Lane-Liste.

## Schritte

1. Nimm den Auftragstext und die betroffenen Dateien oder Datenarten. Eine Lane darf nur geprueft werden, wenn der Auftrag sie nennt.
2. Lies die JSON-Datei lokal aus. Das Skript oeffnet die genannten Pfade nicht, ruft keine Lane auf und oeffnet keine Verbindung.

```bash
uv run python scripts/deck_data_class_check.py --file auftrag.json
```

Die Datei ist ein Objekt mit `order` (Text), `files` (Pfade), `data_types` (Datenarten) und optional `lanes` (angefragte Worker). `--file` liest die Datei; ohne `--file` liest das Skript stdin.
3. Uebernimm die Ausgabe. Aendere aus diesem Lauf heraus nichts, sende nichts, gib den Auftrag nicht frei.

## Regeln

- Klassen, genau diese drei, aus ADR 0005 und `DataClass` in `app/core/schemas.py`: `local_only`, `cloud_redacted`, `cloud_ok`. Eine andere Klasse ist keine Ausgabe.
- `local_only`: Geheimnisse oder Zugangsdaten. Sie bleiben auf dem Host.
- `cloud_redacted`: Personennamen, Logs oder andere Angaben, die erst nach Pseudonymisierung eine Cloud-Lane sehen duerfen.
- `cloud_ok`: nur oeffentlicher Code, ohne Personen, Logs oder Geheimnisse.
- Im Zweifel gilt immer die strengere Klasse, und die Ausgabe enthaelt eine Folgefrage. Strenger heisst `local_only` vor `cloud_redacted` vor `cloud_ok`. Widerspruch zwischen Datenarten ist ein Zweifel.
- Lanes kommen nur aus dem Gate. Der Code hat keine Lane-Tabelle. `scripts/deck_data_class_check.py` leitet sie ab, indem es `app.redaction.payload._check_lane` fuer jeden Wert von `Worker` mit neutraler Policy aufruft. Eine unbekannte Lane oder eine Lane, die dieser Aufruf fuer die Klasse ablehnt, ist ein Fehler.
- Der Check bewertet den Text, die Pfade und die Datenarten. Er liest die Dateien nicht.

## Ausgabe

Genau diese Tabelle, danach die Klasse, die Lanes, genau eine Folgefrage, die Freigabezeile und die Herkunft der Zuordnung:

| Datenart | Klasse | Grund |
| --- | --- | --- |
| public code | cloud_ok | Oeffentlicher Code ohne Personen, Logs oder Geheimnisse darf als cloud_ok gelten. |

Klasse: `cloud_ok`, `cloud_redacted` oder `local_only`

Erlaubte Lanes: die vom Gate abgeleitete Liste

Folgefrage, genau eine Zeile:

- `Folgefrage: keine`
- `Folgefrage: <Frage mit Fragezeichen>`

Danach immer:

`Freigabe: keine. Dieser Check gibt kein GO und sendet nichts.`

Eine Lane ausserhalb der Zuordnung beginnt mit `Fehler: Lane "<name>" ist nicht in der Zuordnung.` Exit-Code: 0 bei einem Bericht ohne Lane-Fehler, 1 bei diesem Fehler, 2 bei ungueltiger Eingabe.

## Niemals freigeben

Niemals einen Auftrag freigeben, senden oder in eine Lane geben. Die Klasse ist keine Freigabe.
Niemals ein GO ausgeben, schreiben oder erteilen.
Niemals kommentieren, niemals mergen, kein Label, kein Approve, kein Auto-Merge, kein Force-Push.
Das Skript gibt keine Zeile aus, deren Text nur `GO` ist.
