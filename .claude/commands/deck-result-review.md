---
description: Prueft ein Arbeitergebnis gegen seinen Auftrag
argument-hint: <ergebnis-json>
---

Lies nur. Pruefe fuer `$ARGUMENTS`, ob das Ergebnis den Auftrag erfuellt. Das ist Erfuellung, nicht Code-Qualitaet (`/code-review`). Schreibe danach die Tabelle und genau eine Schlusszeile `erfuellt`, `teilweise` oder `nicht erfuellt`. Fuehre das Skript aus; rate die Belege nicht.

## Schritte

1. Nimm den Auftrag im Format von `/plan-ticket`. Das Ziel steht unter `## Ziel`. Die Kriterien stehen in der Tabelle unter `## Abnahme (ausfuehrbare Befehle)` mit den Spalten `Befehl` und `Erwartet`. Jede Datenzeile ist ein Kriterium, und der Befehl ist der Pruefbefehl.
2. Nimm das Ergebnis: Diff, Bericht und Testlog. Lies die JSON-Datei lokal aus. Das Skript oeffnet die genannten Pfade nicht, ruft kein Kommando aus und oeffnet keine Verbindung.

```bash
uv run python scripts/deck_result_review.py --file ergebnis.json
```

Die Datei ist ein Objekt mit `order` (Auftragstext), `diff`, `report` und `test_log`. `diff`, `report` und `test_log` duerfen leer sein. `--file` liest die Datei; ohne `--file` liest das Skript stdin.
3. Uebernimm die Ausgabe. Aendere aus diesem Lauf heraus nichts, sende nichts, gib kein GO und merge nicht.

## Regeln

- Auftrag: massgebend ist die Vorlage, auf die `.claude/commands/plan-ticket.md` zeigt (`tasks/TEMPLATE.md`). `## Ziel` ist der Zielsatz und keine Tabellenzeile. Kriterien stehen nur in der ersten Tabelle `Befehl | Erwartet` dieses Abschnitts. Spaetere Tabellen zaehlen nicht. Prosa, ein Codeblock oder eine leere Abnahme sind keine Kriterien.
- Fehlt diese Tabelle oder hat sie keine Datenzeile, endet der Lauf mit dem Fehler `zurueck an Planer`. Das Skript schickt den Auftrag nicht selbst zurueck.
- Jedes Kriterium ergibt genau eine Zeile.
- Ein Beleg ist eine Log-Zeile oder eine Datei-Zeile im Diff. Eine Behauptung ohne diesen Beleg ist eine Luecke.
  - Log: im `test_log` steht der Befehl auf einer eigenen Zeile, optional mit fuehrendem `$`. Der Block reicht bis zum naechsten Kriterium. Der Block enthaelt den erwarteten Text und keine rote Zeile. Der Beleg ist `Log:<zeile>` der Zeile mit dem erwarteten Text.
  - Datei: der Berichtsabsatz, der den Befehl enthaelt, nennt auch den erwarteten Text und eine Stelle `pfad:zeile` oder `pfad:anfang-ende`. Das gilt auch ohne Dateiendung (`Makefile:12`), fuer eine Punktdatei (`.gitignore:5`) und fuer ein langes Ende (`foo/.gitattributes:3`). Der Diff muss diese Datei und diese neuen Zeilen enthalten. Der Beleg ist diese Stelle.
- Behauptung: der Absatz nennt den Befehl und eines von `erfuellt`, `bestanden`, `passed`, `gruen`, `erfolgreich` oder `exit 0`, ohne Log-Beleg und ohne gueltige Datei-Zeile. `nicht erfuellt` und `nicht bestanden` sind keine Behauptung. Die Luecke ist `Behauptung ohne Beleg`, der Beleg ist `fehlt`.
- Eine Stelle, die der Diff nicht enthaelt, ist die Luecke `Beleg nicht im Diff`.
- Fehlt beides, ist die Luecke `kein Beleg` und der Beleg ist `fehlt`.
- Rotes Testlog: eine Zeile `FAILED`, `=== FAILURES ===`, `=== ERRORS ===`, `N failed`, `N error`, `N errors` oder `N error(s)` mit N groesser als 0, `exit 1`, `exit code: 1` (oder hoeher) oder `make: ***`. `0 failed`, `exit 0` und eine Anwendungszeile wie `Tested 1 failed login: ok` sind nicht rot. Liegt die rote Zeile im Block des Befehls, ist die Luecke `Testlog rot` und der Beleg `Log:<zeile>`. Eine rote Zeile irgendwo im Testlog macht das Gesamtergebnis `nicht erfuellt`, mit der Zeile `Testlog: rot`.
- Gesamtergebnis: `erfuellt`, wenn jede Luecke `keine` ist und das Testlog nicht rot ist; `teilweise`, wenn mindestens eine Zeile belegt ist und mindestens eine Luecke bleibt und das Testlog nicht rot ist; sonst `nicht erfuellt`.
- Der Check bewertet nur die Erfuellung. Code-Qualitaet bleibt bei `/code-review`.

## Ausgabe

Genau diese Tabelle. Davor steht `Ziel: <satz>`, wenn der Auftrag ein Ziel nennt. Bei rotem Testlog folgt `Testlog: rot`. Danach genau eine Schlusszeile und der Hinweis:

| Kriterium | Beleg (Datei/Zeile/Log) | Luecke |
| --- | --- | --- |
| `make lint` -> exit 0 | Log:2 | keine |

Schlusszeile, genau eine:

- `erfuellt`
- `teilweise`
- `nicht erfuellt`

Danach immer:

`Dieser Check merget nicht, gibt kein GO und sendet nichts.`

Exit-Code: 0 bei `erfuellt`, 1 bei `teilweise` oder `nicht erfuellt`, 2 bei ungueltiger Eingabe oder `zurueck an Planer`.

## Niemals mergen

Niemals mergen, kommentieren, labeln oder approven. `erfuellt` ist kein GO und keine Freigabe.
Niemals ein GO ausgeben, schreiben oder erteilen.
Niemals senden. Kein Zugriff auf Produktion. Das Skript gibt keine Zeile aus, deren Text nur `GO` ist.
Kein Auto-Merge, kein Force-Push.
