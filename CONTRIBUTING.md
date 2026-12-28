# Contributing to Pocket Nutrition Knowledge

This repository is a **data-only** Git repository: a curated YAML knowledge base of canonical
food ingredients, cooking-transformation relationships, and mappings to public nutritional
databases. There is no application to build — contributions are almost always new or edited
YAML files.

## Repository layout

```
ingredients/                     one YAML file per canonical ingredient
cooking_relationships/           raw -> cooked yield_factor pairs
recipes/                         multi-ingredient dishes composed of existing ingredients
source_mappings/
  ciqual/                        Ciqual (ANSES, France) alim_code -> canonical ingredient_id
  mccance/                       McCance & Widdowson (UK) food_code -> canonical ingredient_id
  usda/                          USDA FNDDS rows, never linked: computed recipes, not measured foods
  usda_foundation/                USDA Foundation Foods fdc_id -> canonical ingredient_id
  usda_sr/                        USDA SR Legacy fdc_id -> canonical ingredient_id
  bls/                            BLS (Germany) code -> canonical ingredient_id
  nevo/ matvaretabellen/ livsmedelsverket/ frida/ fineli/ isgem/ crea/
                                  national tables from the EFSA database -> canonical ingredient_id
review/                          verdicts still missing on links, and open decisions
schemas/                         JSON Schema definitions for every YAML type above
scripts/                         validation and gap-analysis tools
```

Every file under `ingredients/`, `cooking_relationships/`, `recipes/`, and `source_mappings/*/`
is validated against a corresponding schema in `schemas/` — see `scripts/validate.py`.

## Adding or editing an entry

Each contribution is a single new (or edited) YAML file. Do not batch unrelated ingredients or
mappings into one file — one canonical entity per file, one file per PR is the norm for small
contributions.

### Add an ingredient, a link or a cooking relationship

The README shows one complete file of each kind, all about the chicken breast:

- [an ingredient](README.md#add-a-new-ingredient), with its names per language, aliases and states;
- [a link to a row of a food table](README.md#link-an-external-source-entry), with its `review`;
- [a cooking relationship](README.md#add-a-cooking-relationship), with its measured weight change.

`raw` is the default `cooking_method` of a link. When the row describes a cooked food (its label contains "cuit",
"cooked", "boiled"…), set it: `boiled`, `steamed`, `grilled`, `roasted`, `fried`, `cooked`, or `dry` for a dried food.
`python scripts/validate.py --warn-cooked` lists the ones that look wrong.

### Add a recipe

Create `recipes/{id}.yaml`. Every `ingredient_id` referenced in `components` must already
exist as `ingredients/{ingredient_id}.yaml` — `scripts/validate.py` checks this cross-reference:

```yaml
id: sweet_potato_mash
names:
  en:
    name: sweet potato mash
  fr:
    name: purée de patate douce
components:
- ingredient_id: sweet_potato
  weight_g: 200
  cooking_method: boiled
- ingredient_id: butter
  weight_g: 15
  cooking_method: raw
```

## Validating before submitting a PR

Install dependencies once:

```bash
pip install -r scripts/requirements.txt
```

Then run the schema validator (offline, reads local YAML only):

```bash
python scripts/validate.py
# OK — 31924 files validated successfully.
```

`scripts/validate.py` fails the build (non-zero exit code) if any YAML file does not match its
schema, or if a recipe references an ingredient that doesn't exist. Optionally, add
`--warn-cooked` to also surface source mappings whose label looks cooked but are tagged `raw`:

```bash
python scripts/validate.py --warn-cooked
```

**Every PR must pass `scripts/validate.py` with zero errors.**

`scripts/gap_analysis.py` reports which ingredients are missing a source mapping or cooking
relationship (offline, reads local YAML only) — useful for finding where to focus contribution
effort, but not required to submit a PR.

## Pull request process

1. Fork the repository and create a branch (`git checkout -b add-sweet-potato`).
2. Add or edit the relevant YAML file(s) — see above.
3. Run `python scripts/validate.py` and confirm it reports zero errors.
4. Commit with a descriptive message, e.g.:
   ```
   git commit -m "feat: add sweet_potato with Ciqual mapping and boiled relationship"
   ```
5. Push your branch and open a pull request describing what was added or changed and why
   (cite the source database and entry, e.g. "Ciqual alim_code 20001").
6. A maintainer reviews the diff and schema validation result before merging.

## Data quality expectations

- Prefer authoritative sources (Ciqual, USDA, McCance) over guesses for `yield_factor`,
  `density_g_ml`, and `portion_g` values; cite the source in `notes` when it isn't obvious.
- Keep `confidence` honest: `1.0` only for a verified, unambiguous match.
- Don't invent `canonical_ingredient_id` values that don't have a corresponding
  `ingredients/{id}.yaml` file — `source_mappings/` entries may point to `null` for
  "not yet mapped."

## Reporting issues

Use the issue templates under `.github/ISSUE_TEMPLATE/`:
- **Bug report** — wrong, missing, or inconsistent ingredient/mapping/relationship data.
- **Feature request** — propose a new ingredient, source mapping, or recipe to add.

## CI and releases

- Every pull request runs `.github/workflows/ci.yml`. The `ci-success` check must be green before a pull
  request can be merged, the branch must be up to date with `main`, and pull requests are squash-merged
  so history stays linear.
- If you contribute from a fork, the workflow waits for a maintainer to approve it. It runs with a
  read-only token and no secrets.
- This repository ships data and is not versioned automatically: CI only validates it, so there are no tags or
  releases to produce.
