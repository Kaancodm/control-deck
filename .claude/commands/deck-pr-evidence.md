---
description: Prueft vor einer GO-Anfrage, ob der gepruefte Commit der PR-Head ist und alle Belege vorliegen
argument-hint: <pr-number> <reviewed-sha>
---

Lies nur. Pruefe fuer `$ARGUMENTS`, ob der gepruefte Commit der aktuelle PR-Head ist und ob CI, Code-Pruefer, Gemini-Gegencheck und GO als Belege vorliegen. Schreibe danach die Tabelle und genau eine Schlusszeile. Fuehre das Skript aus; rate die Belege nicht.

## Schritte

1. Nimm die PR-Nummer und den geprueften SHA aus dem OK des Code-Pruefers. Der SHA ist der Commit, den dieses OK nennt.
2. Lies den Pull Request per GraphQL und werte das JSON lokal aus. `gh pr view --json comments` liefert kein `updatedAt`, und die Timeline fehlt dort. `PullRequestCommit` hat keine Serverzeit.

```bash
gh api graphql -F owner='<owner>' -F name='<repo>' -F number=<pr-nummer> -f query='
query($owner:String!, $name:String!, $number:Int!) {
  repository(owner:$owner, name:$name) {
    pullRequest(number:$number) {
      headRefOid
      body
      statusCheckRollup { contexts(last:20) { nodes {
        ... on CheckRun { name conclusion status }
        ... on StatusContext { context state }
      } } }
      comments(last:100) { nodes { id databaseId author { login } body createdAt updatedAt url } }
      timelineItems(last:100, itemTypes:[HEAD_REF_FORCE_PUSHED_EVENT, PULL_REQUEST_COMMIT]) {
        nodes {
          __typename
          ... on HeadRefForcePushedEvent { createdAt afterCommit { oid } }
          ... on PullRequestCommit { commit { oid committedDate } }
        }
      }
    }
  }
}' | uv run python scripts/deck_pr_evidence.py --reviewed-sha <gepruefter-sha>
```

`--file` liest dieselbe JSON-Datei statt stdin. Das Skript ruft `gh` nicht auf und oeffnet keine Verbindung.
3. Uebernimm die Tabelle und die eine Schlusszeile. Aendere aus diesem Lauf heraus nichts auf GitHub.

## Regeln

- Head-Commit: Zwei SHAs meinen denselben Commit, wenn sie gleich sind oder der kuerzere ein Praefix des laengeren ist und mindestens 7 Zeichen hat. Ein anderer Commit ist immer `veraltet`, und die Schlusszeile ist `nicht bereit`, auch wenn die uebrigen Belege `da` sind.
- CI: Der Pflicht-Check `quality` muss auf dem Head-SHA gruen sein (`SUCCESS`). `rule-gate` muss gruen sein, wenn der Check im Rollup vorkommt. Fehlt `rule-gate`, gilt nur `quality`. Rot oder ausstehend (pending) ist `fehlt` und nicht bereit.
- Code-Pruefer: Das OK muss den geprueften SHA nennen. Der Beleg ist dieser SHA. Er ist `da`, wenn er den Head meint, `veraltet`, wenn er einen anderen Commit nennt, und `fehlt`, wenn er leer ist. Ein Kommentar ersetzt diesen SHA nicht. Ein Label ersetzt ihn nicht.
- Gemini-Gegencheck: Ein unbearbeiteter PR-Kommentar, dessen Text mit `Gemini-Gegencheck OK` beginnt und den geprueften SHA enthaelt (voll oder Praefix von mindestens 7 Zeichen). Die Kommentar-ID muss zusaetzlich im PR-Text stehen, wie seit #108 (`PR-Kommentar <id>`). Fehlt die ID im Text, ist die Zeile `Gemini-Kommentar-ID` `fehlt`. Wer den Kommentar schreiben darf, bleibt die bisherige Regel.
- GO: Ein eigener PR-Kommentar, dessen ganzer Text nach dem Trimmen genau `GO` ist. Gross- und Kleinschreibung zaehlt. `kein GO`, `GOOD` und `GO bitte` zaehlen nicht. Autor ist das Konto `Kaancodm`. Ein Label zaehlt nie. Ein GO von einem anderen Autor zaehlt nie.
  Das Commit-Datum zaehlt nicht (`committedDate`, Autor-Datum, `PullRequestCommit`, REST-Ereignis `committed`). Es kann bei einem Rebase alt bleiben. Es gilt die serverseitige Ankunft des Head-SHA auf dem PR: `HeadRefForcePushedEvent.createdAt`, wenn `afterCommit.oid` der Head ist, oder das REST-Ereignis `head_ref_force_pushed` mit `created_at` und `commit_id`. Ein GO vor oder genau auf dieser Ankunft ist `veraltet`.
  Fehlt dieses Ereignis, zaehlt ein GO nur, wenn es strikt nach dem juengsten unbearbeiteten Review-Kommentar liegt, der mit `Code-Pruefer OK` oder `Gemini-Gegencheck OK` beginnt und den vollen Head-SHA nennt.
  Ein Kommentar mit `updatedAt` nach `createdAt` ist bearbeitet und zaehlt nicht, weder als GO noch als Gemini-Gegencheck. Die Zeile nennt den Grund `Kommentar bearbeitet`.

## Ausgabe

Genau diese Tabelle, danach genau eine Schlusszeile und sonst nichts:

| Beleg | Status (da / fehlt / veraltet) | Quelle |
| --- | --- | --- |
| Head-Commit | da | head <sha> |
| CI | da | quality SUCCESS |
| Code-Pruefer | da | OK nennt <sha> |
| Gemini-Gegencheck | da | Kommentar <id> |
| Gemini-Kommentar-ID | da | PR-Text nennt <id> |
| GO | da | Kommentar <id>, Kaancodm |

Schlusszeile, genau eine:

- `bereit fuer GO-Anfrage`
- `nicht bereit: <Grund>`

Jeder fehlende oder veraltete Beleg steht im Grund mit seinem Namen. Exit-Code des Skripts: 0 bei bereit, 1 bei nicht bereit, 2 bei ungueltiger Eingabe.

## Niemals ein GO

Niemals ein GO ausgeben, schreiben oder erteilen. Die Schlusszeile `bereit fuer GO-Anfrage` ist keine GO-Erteilung.
Niemals kommentieren, niemals mergen, kein Label, kein Approve, kein Auto-Merge, kein Force-Push.
Das Skript gibt keine Zeile aus, deren Text nur `GO` ist.
