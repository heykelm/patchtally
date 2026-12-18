# PatchTally Synthetic Benchmark (Demo)

> **Note :** Toutes les données de ce dossier sont **100 % synthétiques** (modèles fictifs `economy-model` et `premium-model`, seed fixe `42`, horodatage déterministe). Elles ne représentent pas les performances réelles de fournisseurs existants.

## Contenu

- `generate.py` : générateur déterministe (30 tâches × 4 stratégies = 120 runs, 368 événements `LedgerEvent`).
  - 10 corrections de bugs (`bug-01`..`bug-10`), 10 fonctionnalités (`feat-01`..`feat-10`), 5 refactorisations (`refac-01`..`refac-05`), 5 corrections de tests (`test-01`..`test-05`).
  - 4 stratégies : `economy_only`, `premium_only`, `economy_then_premium`, `economy_with_premium_review`.
  - Inclut réussites au 1er essai, reprises multi-tentatives, `FALSE_DONE`, `REGRESSION`, `PARTIAL`, `UNVERIFIABLE`, échecs définitifs, coûts `actual` / `estimated` / `unknown` (`null`), tokens `input`, `cached_input` et `output`, et plusieurs événements par tentative (`implementation`, `review`, `fix`, `verification`).
- `events.jsonl` : journal d'événements généré au format `LedgerEvent`.
- `expected_results.json` : valeurs de référence calculées indépendamment de `metrics.py`, ainsi que le manifeste des tâches.

## Reproduire sans clé API ni internet

1. Régénérer les fichiers :

```bash
python -m examples.benchmark.generate
```

2. Importer dans un journal local avec `patchtally import` :

```bash
patchtally import examples/benchmark/events.jsonl --strict --ledger /tmp/bench-ledger.jsonl
```

3. Réimporter pour vérifier l'idempotence (0 nouvel événement, 368 doublons) :

```bash
patchtally import examples/benchmark/events.jsonl --ledger /tmp/bench-ledger.jsonl
```

## Limites de schéma documentées

- `LedgerEvent` (`StrictModel`, `extra="forbid"`) ne comporte pas de champ `strategy` ni `category`. La stratégie est encodée de manière déterministe dans `run_id` (`<task_id>__<strategy>`) et le manifeste des tâches figure dans `expected_results.json`.
- `metrics.Attempt` ne distingue pas `cached_input_tokens` séparément de `input_tokens` ; lors de la conversion vers `metrics.Run`, la somme `input_tokens + cached_input_tokens` est utilisée pour correspondre au total d'entrée.

## Lire les résultats synthétiques

Sur 120 exécutions, 111 ont abouti en 168 tentatives. La première tentative est évaluable pour 119 exécutions, dont 77 réussites. Le cas UNVERIFIABLE reste dans le bilan final.

| Stratégie | Premier essai | Réussite finale | Coût API simulé par réussite (USD) |
|---|---:|---:|---:|
| Économique | 13/30 | 24/30 | 0,008720 |
| Premium | 25/29 | 29/30 | 0,031932 |
| Économique puis premium | 11/30 | 30/30 | 0,020982 |
| Économique avec revue premium | 28/30 | 28/30 | Inconnu |

La colonne de coût utilise `api_cost_per_verified_readme_usd`. Elle inclut les dépenses des échecs et combine des montants simulés déclarés et estimés. Trois événements de la stratégie avec revue premium ont un coût inconnu. Le coût global reste donc indéterminé. Le champ `api_cost_per_verified_runs_only_usd` permet de mesurer l’écart si on exclut les échecs.
