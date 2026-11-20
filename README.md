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