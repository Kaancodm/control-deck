# Fertigstellung Control Deck 1.0

Stand: 02.12.2026, `main` auf `4ae19df`. Status: Plan, nicht ausgefuehrt.
Quelle: Repo-Lesung am 02.12.2026 (`git log`, `docs/STAND.md`, `docs/ETAPPEN/`,
`docs/ABNAHME_CHECKLISTE_ENTWURF.md`, lokaler `pytest`-Lauf).

## Ziel in einem Satz

Das Deck laeuft auf dem eigenen Server, Kaan oeffnet es taeglich, und jede Kachel, jeder
Auftrag und jede Lane zeigt echte Werte statt Simulation.

## Woran man ein «solala»-Deck erkennt

| Merkmal solala | Merkmal fertig | Pruefung |
|---|---|---|
| Tests gruen nur in CI, lokal rot | `make lint`, `make test`, `make reference` lokal und in CI gruen | Befehl plus echte Ausgabe im PR |
| Lanes laufen nur als Fake-CLI | Mindestens Ollama live, Claude und Codex live oder bewusst «aus» mit Grund | Live-Canary erreicht `review` mit Profil `live` |
| Doku widerspricht sich (README, HANDOFF, AGENTS) | Eine Quelle pro Thema, Stand-Datei aktuell | Suchlauf nach «spaeter», «ueberholt», alten PR-Nummern |
| Uebersicht zeigt Platzhalter | Uebersicht zeigt echte Gesundheit von Ollama, n8n, Open WebUI, Hermes, OmniRoute, Runner, Backup | Screenshot 390 px und 1024 px |
| Backup nur als Trockenlauf | Restore-Probe in zwei leere Test-DBs bestanden | `make restore-probe` Ausgabe |
| Referenzset unvollstaendig | 14 Faelle (8 normal, 4 Fallen, 2 Grenzfaelle) auf allen aktiven Lanes | `make reference` |
| Mehr Prozess als Produkt | Pro Job: ein Branch, ein PR, ein Beleg. Keine Commits nur fuer Listenpflege | PR-Liste der letzten Woche |

## Phasen

```
P0 Wahrheit ─► P1 Verschlanken ─► P2 Live Ollama ─► P3 Cloud-Lanes ─► P4 Taeglicher Nutzen ─► P5 Abnahme 1.0
   (Repo)        (Owner-Entscheid)   (Server, GO)      (Server, GO)       (UI)                    (Tag durch Owner)
```

| Phase | Inhalt | Wer | Gate | Fertig wenn |
|---|---|---|---|---|
| P0 Wahrheit | 4 rote Unit-Tests in `tests/unit/test_loopback_probe_minimal.py` beheben. `OWNER_TODO.md` nachziehen (013, 014 existieren bereits). README-Status und `docs/STAND.md` auf `main` bringen. Widerspruch «public» in `AGENTS.md` gegen privates Repo melden. | Codex Astra, Review Grok Bot | PR-GO | lokal 0 rot, Doku ohne Widerspruch |
| P1 Verschlanken | Doppelte Schemas (`schemas/` und `app/schemas/`) auf eine Quelle. Doppelte Dev-Abhaengigkeiten in `pyproject.toml` auf eine Variante. `HANDOFF.md`, `LEADERBOARD.md` archivieren. `plugin-build/` und `weitblick/` abgrenzen. `app/memory/approval.py` und `app/ui/routes.py` aufteilen, ohne Verhalten zu aendern. | Codex Astra, Planung Gemini Carbon | Owner-Entscheid je Punkt (`em`/`2`), dann PR-GO | Tests unveraendert gruen, weniger Dateien |
| P2 Live Ollama | Runtime-Migrationen (zentrale DB und Wissens-DB), `.env` am Server, systemd-Dienste, Live-Canary mit `max_parallel=1`, Wissens-DB-Profil `runtime`. Repo-Seite: Runbook und Pruefskript. | Codex Astra (Repo), Grok Bot (Server) | GO fuer Migration, Neustart, Install | Canary `review` mit Profil `live`, Restore-Probe PASS |
| P3 Cloud-Lanes | Live-Executor Claude nach ADR 0012 (`claude -p`, Abo-Login, rootless Reinraum, Tools aus). Danach Codex (`codex exec`). Ohne Nachweis bleibt die Lane sichtbar «aus». | Codex Astra, Gegencheck Gemini Carbon | PR-GO, Owner-Login an der CLI | Referenzset gruen oder Lane begruendet aus |
| P4 Taeglicher Nutzen | Uebersicht `/ui/overview`: Gesundheitskacheln fuer die Server-Dienste (nur lesend, Loopback, keine Hostnamen im Repo, Ziele aus Umgebungsdatei). Auftrag in hoechstens 3 Klicks anlegen und freigeben. GO-Liste im Deck statt in `CLAUDE.md`. | Codex Astra, Review Claude Opus | PR-GO | Kaan nutzt es eine Woche ohne Terminal |
| P5 Abnahme 1.0 | `docs/ABNAHME_CHECKLISTE_ENTWURF.md` ausfuellen, `docs/SECURITY.md` mit Pruefmethode je Zeile, Lasttest, Version `1.0.0`. | Codex Astra, Pruefung Grok Bot, Gegencheck Gemini Carbon | Owner-GO, Tag setzt der Owner | jede Zeile mit Ergebnis, kein offenes Sicherheitskriterium |

## Rollen fuer diesen Lauf (Vorschlag E-057)

| Rolle | Wer | Rechte |
|---|---|---|
| Owner, GO | Kaan | GO je PR, Server-GO, Tag |
| Merge | Atik | nur nach GO, kein Auto-Merge, kein Force-Push |
| Entwickler | Codex Astra (Reasoning high, P3 und P5 very high) | Branch `codex/`, PRs, Tests |
| Frontier-Planer, Gegencheck | Gemini Carbon (Google AI Ultra) | Plan je Phase, Gegencheck jedes PRs |
| Agenten-Platzhalter | Grok Bots | volle Ausfuehrung in ihrem Bereich (Branch, Pruefung, Fix, Serverlesung); Schreiben am Server nur mit GO |
| Review | Claude Opus, Cursor, SuperGrok | kleine Fixes, Reviews |

## Owner-Entscheide vor dem Start

1. Rollen E-057 wie oben. `em`: uebernehmen. `Option 2`: Codex Sol bleibt. Unterschied: Codex Astra ersetzt Codex Sol als Entwickler.
2. Prozess verschlanken (Leaderboard und GO-Commits weglassen). `em`: ja. `Option 2`: alles bleibt. Unterschied: etwa ein Drittel weniger Commits ohne Produktwert.
3. Repo-Sichtbarkeit. `em`: `AGENTS.md` auf «privat» korrigieren. `Option 2`: Repo wird public. Unterschied: Regeltext stimmt wieder mit der Realitaet ueberein.
4. Cloud-Lanes. `em`: Claude in P3 live, Codex danach. `Option 2`: beide bleiben aus, 1.0 nur mit Ollama. Unterschied: Option 2 ist schneller, aber das Deck routet dann nur lokal.
