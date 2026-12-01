---
description: Uebt eine Wiederherstellung nur gegen eine _test-Datenbank
argument-hint: "[--dry-run]"
---

Lies das Ziel nur aus der Umgebung. Der Drill waehlt einen Snapshot, stellt ihn in die `_test`-Datenbank zurueck und prueft sie. Der Drill legt keine echte Datenbank an und loescht keine. Aufraeumen leert nur den Drill-Port im Prozess, kein DROP. Ein echtes `_test`-Ziel muss vorher von Hand bereitstehen. Fuehre das Skript aus. `snapshots` und `ls` lesen das echte restic-Repository, aber nur lesend. Es aendert keinen Server.

## Schritte

1. Setze `DECK_DRILL_TARGET`. Der Datenbankname muss auf `_test` enden. `DECK_DATABASE_URL` und `DECK_KB_DATABASE_URL` bleiben die Produktionsziele und werden nur zum Vergleich gelesen.
2. Starte den Drill. `--dry-run` zeigt die Schritte und fuehrt sie nicht aus.

```bash
make restore-drill
```

`DECK_DRILL_RESTIC` oder `--restic-bin` setzt den Pfad des restic-Binaries. Ohne `_test`-Ziel bricht der Lauf vor jeder Aktion ab.

## Regeln

- Ziel-Waechter: fehlt das Ziel, endet der Datenbankname nicht genau auf `_test`, oder ist das Ziel gleich `DECK_DATABASE_URL` oder `DECK_KB_DATABASE_URL`, dann Abbruch. Gross- und Kleinschreibung im Suffix zaehlt. Fehlt `DECK_DATABASE_URL` oder `DECK_KB_DATABASE_URL`, laeuft der Drill weiter und der Bericht enthaelt eine Warnung.
- restic wird nur als Binary aufgerufen. Erlaubte Unterbefehle sind genau `snapshots`, `ls` und `restore`. Pro Unterbefehl nur eine feste Liste harmloser Flags. `restore` nur mit `--target`, und `--target` muss im `_test`-Ziel liegen. `--password-command`, `-o`, `--option`, unbekannte Flags und ein `--target` ausserhalb brechen vor dem Binary ab. Jeder andere Unterbefehl, inklusive `backup`, `forget`, `prune`, `unlock` und `check --repair`, wird vor dem Start des Binaries abgelehnt.
- Aufraeumen leert nur den Drill-Port im Prozess, kein DROP, und nur nach bestandenem Ziel-Waechter. Keine Datei, kein Snapshot, keine andere Datenbank. Ein echtes `_test`-Ziel muss vorher von Hand bereitstehen.
- Restore nur in dieses Testziel. Ein Pfad oder eine andere Datenbank bricht vor dem Binary ab.
- Passwoerter und URLs kommen nur aus der Umgebung. Sie stehen nicht im Log und nicht im Bericht.
- Der Bericht hat die Datenklasse `local_only`.

## Ausgabe

JSON und kurzes Markdown mit Zeit, gekuerzter Snapshot-ID, Ziel nur als Datenbankname, Schritten mit `ok` oder `rot` und Dauer, Gesamtstatus und Datenklasse `local_only`.

Exit-Code: 0 bei `ok` oder `dry_run`, 1 bei `rot`, 2 bei ungueltiger Eingabe.

## Niemals

keine Server-Aenderung. Kein Schreibzugriff auf restic oder B2. Kein echter Restore in eine Datenbank.
Niemals ein GO ausgeben, schreiben oder erteilen.
Niemals kommentieren, niemals mergen, kein Label, kein Approve, kein Auto-Merge, kein Force-Push.
Das Skript gibt keine Zeile aus, deren Text nur `GO` ist.
