# Koordination

Stand: 01.12.2026.

If anything conflicts, AGENTS.md wins. Diese Datei ist nur die Standliste für GitHub und den deck-server. Regeln: siehe `AGENTS.md`.

Provenance der Rollen und Gates: Quelle Owner-Auftrag vom 12.11.2026, Methode Auftrag, Status proven als festgehaltener Ablauf in `AGENTS.md`. Provenance der PR-Zeilen: Quelle GitHub API am 24.11. und 25.11.2026, Methode `gh pr view` (Felder `state`, `isDraft`, `mergedAt`, `closedAt`, `mergeCommit`, `mergedBy`), Status proven für diese Felder. PR #56 ist seither gemergt (siehe Tabelle). Angaben zum deck-server bleiben der Owner-Auftrag vom 11.11.2026, Methode Angabe des Owners, Status im Repository unproven, ausser den Entscheiden vom 24.11.2026 (`alle em`) in der Dienstliste und im Abschnitt Weitblick.

## Regeln

Regeln: siehe `AGENTS.md`.

1. Diese Datei vor dem Beanspruchen einer Aufgabe lesen.
2. Eine Aufgabe mit einer Zeile beanspruchen, bevor ein Branch oder ein Serverdienst angefasst wird.
3. Nie an einem Branch oder Dienst arbeiten, den jemand anders beansprucht hat.
4. Die Zeile aktualisieren, wenn die Arbeit erledigt ist.
5. Keine Geheimnisse in diese Datei schreiben.

## GitHub

| Aufgabe | Wer | Branch | PR | Stand | Zuletzt aktualisiert |
| --- | --- | --- | --- | --- | --- |
| Konflikte PR #86 lösen | Grok Bot | `stage/refactor-ollama-chat` | #86 | geschlossen, nicht gemergt (closedAt 2026-11-11T22:19:02Z, mergedAt leer) | 12.11.2026 |
| Ticket 08 Teil A | Cursor Cloud Agent | `stage/08a-claude-live-decision` | #88 | erledigt (gemergt, a8bd991, mergedAt 2026-11-11T21:48:12Z) | 12.11.2026 |
| Badge + Codex raus in Docs | Cursor Cloud Agent | `cursor/workflow-docs-codefactor-b0cb` | #87 | erledigt (gemergt, 947bd27, mergedAt 2026-11-11T20:12:52Z) | 12.11.2026 |
| Koordinationsliste | Cursor Cloud Agent | `docs/coordination` | #89 | erledigt (gemergt, f459255, mergedAt 2026-11-11T21:29:25Z) | 12.11.2026 |
| Systemprompt-Entwurf | Grok Bot | `docs/systemprompt` | #56 | erledigt (gemergt, c846725, mergedAt 2026-11-24T19:07:51Z, mergedBy Kaancodm) | 24.11.2026 |
| Ollama-HTTP aufräumen | Cursor Cloud Agent | `stage/cleanup-ollama-http` | #90 | erledigt (gemergt, 190a507, mergedAt 2026-11-11T22:13:38Z) | 12.11.2026 |
| Regeln angleichen | Cursor Cloud Agent | `cursor/align-agent-rules-10a1` | #92 | erledigt (gemergt, a105245, mergedAt 2026-11-12T22:51:01Z, mergedBy Kaancodm) | 12.11.2026 |
| GO-Liste nach Merge #92 | Cursor Cloud Agent | `cursor/clear-merged-go-10a1` | #93 | erledigt (gemergt, a123d40, mergedAt 2026-11-12T23:16:19Z, mergedBy Kaancodm) | 13.11.2026 |
| GO-Liste nach Merge #93 | Cursor Cloud Agent | `cursor/clear-merged-go-93-10a1` | #94 | erledigt (gemergt, 6e12ae0, mergedAt 2026-11-12T23:32:08Z, mergedBy Kaancodm) | 24.11.2026 |
| Weitblick Stufe 1 | Kaancodm | `feat/weitblick-stufe1` | #96 | erledigt (gemergt, 8d5f9e0, mergedAt 2026-11-23T18:13:58Z, mergedBy Kaancodm) | 24.11.2026 |
| Ollama-HTTP JSON-Reader | Kaancodm | `chore/ollama-http-refactor` | #97 | erledigt (gemergt, 6123488, mergedAt 2026-11-24T11:59:18Z, mergedBy Kaancodm) | 24.11.2026 |
| Weitblick Stufe 2 | Builder | `feat/weitblick-stufe2` | #98 | erledigt (gemergt, 979b89b, mergedAt 2026-11-24T12:44:16Z, mergedBy Kaancodm) | 24.11.2026 |
| Weitblick Stufe 2 Haertung | Builder | `feat/weitblick-stufe2-haertung` | #99 | erledigt (gemergt, 75318c9, mergedAt 2026-11-24T19:32:53Z, mergedBy Kaancodm) | 24.11.2026 |
| Stand nach `alle em` | Grok Bot | `cursor/stand-docs-07b0` | #100 | geschlossen, nicht gemergt (closedAt 2026-11-24T22:55:40Z, Kaan em) | 25.11.2026 |
| Steuerdateien auf Stand von main | Builder | `docs/steuerdateien-stand-99` | #101 | erledigt (gemergt, d900b91) | 25.11.2026 |
| M1b Dialog-Thread #77 | Cursor Cloud Agent | `cursor/m1b-dialog-thread-f58e` | #102 | erledigt (gemergt, 52c690c, mergedAt 2026-11-24T22:55:31Z, mergedBy Kaancodm) | 25.11.2026 |
| Auftragsfreie Redaktion #76 | Cursor Cloud Agent | `cursor/order-free-redaction-60ba` | #104 | erledigt (gemergt, e771dc4, mergedAt 2026-11-24T23:13:40Z, mergedBy Kaancodm) | 25.11.2026 |
| Issue #80 valid_to und superseded_by leeren | Cursor Cloud Agent | `cursor/80-korrektur-leeren-0407` | #103 | erledigt (gemergt, 5d1de27, mergedAt 2026-11-25T00:24:01Z, mergedBy Kaancodm) | 25.11.2026 |
| Gedaechtnis-Inbox #78 | Cursor Cloud Agent | `cursor/78-deck-gedaechtnis-a1b0` | #105 | erledigt (gemergt, 71731c8, 25.11.2026 02:54), kein Entwurf, wartet nicht | 25.11.2026 |
| Skill S1 deck-pr-evidence | Cursor | `cursor/s1-deck-pr-evidence` | #109 | erledigt (gemergt, 0c4f947, mergedAt 2026-11-30T13:10:18Z, mergedBy Kaancodm) | 30.11.2026 |
| Skill S2 deck-data-class-check | Cursor | `cursor/s2-deck-data-class-check` | #110 | erledigt (gemergt, ebfa997, mergedAt 2026-12-01T07:27:56Z, mergedBy Kaancodm) | 01.12.2026 |
| Skill S3 deck-redaction-preview | Cursor | `cursor/s3-deck-redaction-preview` | #112 | erledigt (gemergt, 4ae19df, mergedAt 2026-12-01T09:39:26Z, mergedBy Kaancodm) | 01.12.2026 |
| Skill S4 deck-result-review | Cursor | `cursor/s4-deck-result-review` | #113 | Entwurf, liest nur | 01.12.2026 |

## deck-server

| Dienst | Wer | Stand | Nächster Schritt |
| --- | --- | --- | --- |
| OmniRoute | Grok Bot | läuft | Owner fügt restliche Gratis-Keys hinzu |
| Open WebUI | Grok Bot | läuft, Signup aus | Owner legt Admin-Konto an |
| Ollama (Version fix, kein Update) | Grok Bot | läuft, Bestand bleibt | Owner 24.11.2026, em: nichts loeschen |
| n8n | Grok Bot | läuft | Owner legt Owner-Konto an |
| Hermes Agent | Grok Bot | läuft | Kontextlänge erhöhen nach RAM-Check |
| Egress-Proxy (E2) | Grok Bot | aus | Owner 24.11.2026, em: bleibt aus. Dieser Lauf hat ihn nicht gestartet. |
| Ollama auf PC Bruder | Grok Bot | geplant | wenn Owner am PC |

## Weitblick

Owner 24.11.2026, em. Schritte 1 bis 4 in `weitblick/SERVERPRUEFUNG.md` sind die naechste lesende Pruefung. Dieser Lauf hat sie nicht ausgefuehrt. Schritt 5 (Test-Banks schreiben) und Schritt 6 (S-K80) bleiben ohne Ja. Quelle: Antwort `alle em` auf die Bewertung vom selben Tag. Methode: festgehaltener Entscheid. Status proven als Entscheid, unproven als Serverergebnis.
