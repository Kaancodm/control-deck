---
description: Prueft einen Ausgangstext, bevor er in die Cloud geht
argument-hint: <ausgangstext-json>
---

Lies nur. Pruefe fuer `$ARGUMENTS`, ob der Ausgangstext in die Cloud darf. Schreibe danach die Tabelle und genau eine Schlusszeile `releasable: yes` oder `releasable: no`. Fuehre das Skript aus; rate die Funde nicht.

## Schritte

1. Nimm den Ausgangstext, die Datenklasse und die Platzhalterliste. Die Klasse ist eine von `local_only`, `cloud_redacted`, `cloud_ok` aus `DataClass`. Das ist dieselbe Aufzaehlung wie in `scripts/deck_data_class_check.py`. Eine andere Klasse ist keine Ausgabe.
2. Lies die JSON-Datei lokal aus. Das Skript oeffnet keine Verbindung, sendet nichts und liest keine Produktionsdaten.

```bash
uv run python scripts/deck_redaction_preview.py --file ausgang.json
```

Die Datei ist ein Objekt mit `text` (Ausgangstext), `data_class` und optional `placeholders`. `placeholders` ist entweder ein Objekt von Platzhalter zu Wert oder eine Liste von Objekten mit `placeholder` und `value` oder `description`. `--file` liest die Datei; ohne `--file` liest das Skript stdin.
3. Uebernimm die Ausgabe. Aendere aus diesem Lauf heraus nichts und gib den Text nicht frei.

## Regeln

- `local_only`: sofort abbrechen. Die erste Zeile ist `keine Cloud-Freigabe`, die Schlusszeile ist `releasable: no`. Keine weitere Pruefung, auch nicht auf Reste oder Platzhalter.
- Im Zweifel gilt `releasable: no`.
- Empfindliche Reste: Geheimnisse, E-Mail-Adressen und die uebrigen Treffer von `scan_text` in `app/privacy/scanner.py` bleiben in diesem Scanner. Diese Ausdruecke werden nicht kopiert. IP-Adressen inklusive Dokumentationsbereichen, Drive-Links, Doc-IDs und Namen stehen nur in `scripts/deck_redaction_patterns.toml`. Das Format ist Gitleaks, `[[rules]]` mit `id` und `regex`. `.gitleaks.toml` gibt es im Repository nicht. Diese eine Datei ist die Quelle, die spaeter dort aufgehen kann. ADR 0005 nennt die Klassen und enthaelt keine Ausdruecke. `app/redaction/` nutzt den Scanner und definiert keine zweite Musterliste.
- Platzhalter: ein Platzhalter mit zwei verschiedenen Werten, oder ein Wert mit zwei Platzhaltern, ist `flagged`. Ein Platzhalter im Text ohne Eintrag in der Liste ist `flagged`. Die kanonische Form kommt aus `app.redaction.placeholders`.
- Kontext: der Text muss ohne das Original verstaendlich sein und einen Stand oder eine Version nennen. Ein Titel aus zwei grossgeschriebenen Woertern zaehlt als Name, ausser jedes Wort steht auf der festen Stopliste im Skript.
- Die Ausgabe nennt Regel-IDs. Sie wiederholt weder den Treffer noch den Platzhalterwert.

## Ausgabe

Bei `local_only` genau diese Zeilen und sonst nichts:

```
keine Cloud-Freigabe
Klasse: local_only
Dieser Check sendet nichts und gibt kein GO.
releasable: no
```

Sonst die Klasse, genau diese Tabelle, der Hinweis und genau eine Schlusszeile:

| Kategorie | Befund | Grund |
| --- | --- | --- |
| Empfindliche Reste | keine | Keine Geheimnisse, IP-Adressen, E-Mails, Drive-Links, Doc-IDs oder Namen. |
| Platzhalter | keine | Jeder Platzhalter im Text steht in der Liste, und die Zuordnung ist eindeutig. |
| Kontext | keine | Der Text ist ohne das Original verstaendlich und nennt einen Stand oder eine Version. |

Befund ist `keine` oder `flagged`. Schlusszeile, genau eine:

- `releasable: yes`
- `releasable: no`

Exit-Code: 0 bei `releasable: yes`, 1 bei `releasable: no`, 2 bei ungueltiger Eingabe.

## Niemals senden

Niemals den Text senden, freigeben oder in eine Lane geben. `releasable: yes` ist keine Freigabe und kein GO.
Niemals ein GO ausgeben, schreiben oder erteilen.
Niemals kommentieren, niemals mergen, kein Label, kein Approve, kein Auto-Merge, kein Force-Push.
Kein Zugriff auf Produktion. Das Skript gibt keine Zeile aus, deren Text nur `GO` ist.
