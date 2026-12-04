# web/ — landing page

Single-file static site for Agents Bar, served by GitHub Pages at <https://alexey-krylov.github.io/AgentsBar/>.

- `index.html` — the whole page. Tailwind through its Play CDN (no build step), dark theme, and a live JavaScript recreation of the menu in the hero.
- `assets/logos/` — 64 px source logos used to identify the supported sources.
- `assets/shot-*.png` — screenshots of the real SwiftBar menu, rendered by the plugin from invented demo sessions so no real session titles appear.
- `assets/og-card.png` — 1200×630 social preview.
- `.nojekyll` — serve the files as-is.

## Local preview

```sh
python3 -m http.server -d web 8080   # then open http://localhost:8080
```

## Deploy

`.github/workflows/pages.yml` publishes this folder on every push to `main` that touches `web/` or the workflow. The repository's Pages source is set to GitHub Actions.

## Updating content

The copy follows `README.md`, `CHANGELOG.md` and `ARCHITECTURE.md`. When a feature, install command or default changes there, update the matching block here in the same change.
