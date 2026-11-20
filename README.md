# ProjetVeloISEN3

## Convention des messages de commit

Les messages de commit doivent suivre le format suivant :

```text
<type>(<portée>): <description en français>
```

- `feat` : ajouter une fonctionnalité
- `fix` : corriger un problème
- `docs` : modifier la documentation
- `chore` : effectuer une maintenance technique
- `refactor` : restructurer du code sans changer son comportement
- `test` : ajouter ou modifier des tests
- `build` : modifier le système de build ou les dépendances
- `ci` : modifier l’intégration continue

La description commence par un verbe à l’infinitif, reste concise et ne dépasse pas idéalement 72 caractères.
La portée est facultative. Exemples :

```text
feat(velo): ajouter la réservation d’un vélo
docs: documenter les conventions de commit
chore(uv): configurer le projet avec UV
```

## Contributions assistées par IA

Les outils d’IA ne doivent jamais s’ajouter comme co-auteurs dans les messages de commit.
Les commits doivent refléter uniquement l’identité de la personne qui les réalise.

## Contribution au projet

Les collaborateurs comme les outils d’IA doivent proposer leurs changements par pull request.
Ne poussez jamais directement sur `main` ni sur une autre branche partagée : créez une branche dédiée,
poussez cette branche, puis ouvrez une pull request vers `main`.
Attendez la revue et la validation de la pull request avant l’intégration des changements.