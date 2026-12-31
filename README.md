# Pocket Nutrition Knowledge

Curated YAML knowledge base for the Pocket Nutrition nutritional prediction platform.
This repository is the single source of truth for the canonical ingredient catalogue.
[`community`](https://github.com/pocket-nutrition/community) clones it at startup and materialises it into Redis; [`ingest`](https://github.com/pocket-nutrition/ingest)
reads Redis to train the ML model and build the Elasticsearch product search index.

---

## Repository layout

```
ingredients/              one YAML per canonical ingredient
cooking_relationships/    raw→cooked: measured yield_factor and nutrient retentions
recipes/                  multi-ingredient dishes composed of existing ingredients
source_mappings/
  ciqual/                 Ciqual alim_code → canonical ingredient_id
  mccance/                McCance food_code → canonical ingredient_id
  usda_sr/ usda_foundation/  USDA fdc_id → canonical ingredient_id
  usda/                   USDA FNDDS rows, never linked: computed recipes, not measured foods
  bls/                    BLS 4.0 code (Germany) → canonical ingredient_id; name_de in meta
  nevo/ matvaretabellen/ livsmedelsverket/ frida/ fineli/ isgem/ crea/
                          food code of the Dutch, Norwegian, Swedish, Danish, Finnish, Icelandic and
                          Italian tables (EFSA EU Food Composition Database 2026) → canonical
                          ingredient_id; written by scripts/import_efsa_mappings.py
review/
  unreviewed_links.tsv    links that still wait for a verdict; this list can only shrink
schemas/                  JSON Schema definitions for all four YAML types
scripts/
  validate.py                                validate all YAML files against their schemas
  gap_analysis.py                            report ingredients missing mappings or cooking_relationships
  import_bls_mappings.py                     create + autolink source_mappings/bls/ from the BLS 4.0 xlsx
  import_fsanz_npc_yields.py                 cooking_relationships from the FSANZ NPC weight change factors (xlsx)
  import_usda_ah102_yields.py                cooking_relationships from USDA Agriculture Handbook 102 (data/usda_ah102_yields.csv)
  generate_variant_yields.py                 cooking_relationships for variant_of ingredients, from their base (run after any yield change)
```

BLS data: Max Rubner-Institut (2025): Bundeslebensmittelschlüssel (BLS), Version 4.0 — Deutsche
Nährstoffdatenbank. Karlsruhe. DOI: 10.25826/Data20251217-134202-0. CC BY 4.0.

Cooking yields with `source: fsanz_npc`: Food Standards Australia New Zealand, Nutrition Panel
Calculator 2026, weight change factors. © Commonwealth of Australia and Food Standards Australia
New Zealand; reproduced and adapted under the NPC terms of use.

Cooking yields with `source: usda_ah102`: Matthews, R. H. and Garrison, Y. J. (1975). Food Yields
Summarized by Different Stages of Preparation. Agriculture Handbook No. 102, USDA Agricultural
Research Service. Public domain. The rows used are in `data/usda_ah102_yields.csv`, each checked by
hand against the scanned page.

---

## How this knowledge base was built

The initial corpus was seeded from Mealie's bilingual food lists (French and English exports),
which produced ~2,900 canonical ingredient stubs under `ingredients/`.

Source mappings (`source_mappings/`) were then created to link each external database entry
(Ciqual alim_code, USDA fdc_id, McCance food_code) to a canonical ingredient ID.
This was done in two passes:

1. **Automated first pass** — a now-removed script matched database entries to ingredients
   via normalized French/English name similarity (exact name, name before first comma,
   leading token). This produced ~860 linked Ciqual mappings and ~70 cooking relationships
   derived from Ciqual raw/cooked kcal pairs.

2. **Manual curation** — remaining mappings are linked manually, entry by entry, using
   syntactic matching against the ingredient catalogue. This is the ongoing work.

Cooking relationships (`cooking_relationships/`) hold, for a raw ingredient and a cooking method,
the `yield_factor` (cooked weight / raw weight) when someone measured it, and the nutrient
retentions. Files with a `*_pair` source hold retentions only: when nobody measured the weight
change, [`ingest`](https://github.com/pocket-nutrition/ingest) computes it from the raw and cooked rows linked in
`source_mappings/`. To correct such a yield, correct the mappings, or mark a wrong row
with `ignored: <reason>`.

---

## Pipeline position

```
pocket-nutrition/knowledge (this repo, YAML)
        │
        └── pocket-nutrition/community  ──► Redis  (knowledge:ingredient:*, knowledge:mapping:*, ...)
                                            │
                                            └── pocket-nutrition/ingest
                                                  ├── train model  ──► model.joblib
                                                  └── index_search ──► product_search (Elasticsearch)
```

[`community`](https://github.com/pocket-nutrition/community) reloads this repo on demand via `POST /admin/reload`.
[`ingest`](https://github.com/pocket-nutrition/ingest) is a pure consumer — it never writes back to this repository or to Redis.

---

## Adding or editing knowledge

### Add a new ingredient

Create `ingredients/{id}.yaml` (id must match `^[a-z0-9_]+$`). This is the whole file of the chicken breast,
`ingredients/chicken_breast.yaml`:

```yaml
id: chicken_breast            # required, same as the file name
names:                        # required, one entry per language; `en` is required
  de:
    name: Hähnchenbrust
  en:
    name: chicken breast      # the name people see
    aliases:                  # other names the search finds
    - chicken fillet
    unit_label: breast        # one unit of it: "2 breasts"
  fr:
    name: poitrine de poulet
    aliases:
    - blanc de poulet
    - filet de poulet
    unit_label: blanc
serving_mode: item            # item (counted) | weight | volume | measure (spoon, pinch)
food_group: meat              # required, one of the values in schemas/ingredient.schema.json
foodex2: A01SP                # its code in FoodEx2, the European food classification
states:                       # required, at least one of raw | cooked | processed
  raw:
    portion_g: 150.0          # weight of a usual serving in this state
    density_g_ml: 1.039       # converts millilitres to grams
  cooked:
    density_g_ml: 0.57
can_eat_raw: false
can_eat_cooked: true
typical_state: roasted        # raw | processed | boiled | steamed | grilled | roasted | fried
display_unit: g               # g | ml
```

A searchable food with `display_unit: ml` needs a `density_g_ml` under `raw` or `processed`, or `validate.py` fails:
a volume measured raw never uses the cooked density, and without one the API answers "unavailable".

Only the fields marked `required` are mandatory, plus `unit_label` when `serving_mode` is `item`. `plural` goes next to `name` when the plural is worth
searching (`potato`, `potatoes`). In one language, a name, plural or alias belongs to one food.
`schemas/ingredient.schema.json` describes every field.

### Add a language to a food

Add its two-letter code under `names` in the food's own file, like `de` above. No schema or code change is
needed: the search index analyses each label with the analyzer of its language.

### Link a food to another food

| Field | Meaning | What it inherits |
|---|---|---|
| `extends: pasta` | the same food in another shape or variety (spaghetti) | every value it does not store: raw values, cooking, eating modes, portion |
| `variant_of: kidney_bean` | another food that cooks the same (black bean) | cooking only |
| `made_from: {ingredient: banana, process: dried}` | made from it by a process | nothing |
| `part_of: egg` | a part of it (egg yolk) | nothing |

`extends` and `variant_of` go one level deep, and `extends` stays in one food group. The name and the
density are never inherited. A food with its own source row uses that row, whatever it extends.
A food no table describes carries `unavailable: <reason>`: the API then answers that it is
unavailable instead of matching another food.

### Link an external source entry

Create `source_mappings/{source}/{source_id}.yaml`. This one, `source_mappings/nevo/1634.yaml`, links the raw
chicken fillet of the Dutch table to the chicken breast:

```yaml
source: nevo
source_id: '1634'                  # its number in that table
label: Chicken fillet raw / Kipfilet rauw
canonical_ingredient_id: chicken_breast
cooking_method: raw                # how the row was cooked: raw, boiled, grilled...
match_method: ai_review            # manual when a person made the link
confidence: 0.9
review:
  ingredient: chicken_breast       # the verdict counts only for this ingredient
  verdict: same_food
  reason: Raw fillet; values fit raw breast.
  reader: ai                       # ai | human
```

Every new or changed link needs a `review`, or `validate.py` fails:

| Verdict | Accepted when |
|---|---|
| `same_food`, `variety` | always |
| `prepared_form` (dried, canned, cooked) | `cooking_method` is not `raw`, or `ignored` is set |
| `added_fat` | `ignored` is set (see below for vegetables fried in oil) |
| `other_food`, `doubt` | never: unlink or move the row |

The values of a food before cooking come from its `raw` rows, and from its `dry` rows only when it has no `raw`
one. So all the uncooked rows of a food sold only dried (rice, flour, prunes) carry the same state, `raw` or `dry`,
and `validate.py` refuses a mix. A `dry` row next to `raw` ones is another form of a fresh food (dried basil on
basil): its verdict is `prepared_form`.

A vegetable fried in oil still says how much the vegetable weighs once fried. Its row is `ignored` with a
reason that starts with `weight only:`. ingest then reads its weight, without the oil, and nothing else.

A dried label counted as fresh, or an animal row on a plant ingredient (or the reverse), also needs
`rechecked_by`: a second reader. When a link of `review/unreviewed_links.tsv` gets its verdict by hand,
run `python scripts/validate.py --update-waiting-list`.

Most verdicts come from an AI review, which rereads the doubtful links: `reader` and `rechecked_by` say `ai`
or `human`.

`review/studies.yaml` holds what was concluded on the raw/cooked comparisons that need a look: food
groups cooked by a method only BLS describes, cooked rows compared with another table's raw row,
foods that gain weight. The offline run of ingest lists those without a conclusion.

### Add a cooking relationship

Create `cooking_relationships/{raw_id}__{cooking_method}.yaml`, with `__{source}` at the end when that pair already
has a file. This is `cooking_relationships/chicken_breast__grilled__fsanz_npc.yaml`:

```yaml
raw_id: chicken_breast
cooking_method: grilled   # boiled | steamed | grilled | roasted | fried | cooked
yield_factor: 0.73        # cooked weight / raw weight, only if someone measured it: 100 g raw give 73 g grilled
confidence: 0.8
source: fsanz_npc         # fsanz_npc | usda_ah102 | usda_yield | livsmedelsverket_yield | manual
notes: FSANZ NPC 2026 weight change factor -27 % for "Chicken" (Grilled)
```

A food that takes in water, like rice, has a `yield_factor` above 1.

### Deploy changes

```bash
git add .
git commit -m "feat: add chicken_breast with its Dutch mapping and grilled yield"
git push

# Reload Community (picks up the new YAML files)
curl -X POST https://community.your-host/admin/reload \
     -H "Authorization: Bearer $RELOAD_TOKEN"

# Rebuild the Elasticsearch product_search index (no model retrain needed)
docker compose --profile search run pocket-nutrition-ingest-search
```

---

## Scripts

Install dependencies once:
```bash
pip install -r scripts/requirements.txt
```

### `validate.py` — schema validation

Offline — reads local YAML files only. Checks all YAML files against their JSON schemas (`schemas/`). Run before committing.

```bash
python scripts/validate.py
# OK — 31924 files validated successfully.
```

### `gap_analysis.py` — coverage report

Offline — reads local YAML files only. Shows which ingredients lack source_mappings or cooking_relationships,
so manual enrichment work can be prioritised.

```bash
python scripts/gap_analysis.py
```

Output sections:

| Section | Meaning |
|---|---|
| CRITICAL | no mapping + no cooking_relationship → model returns `unknown: true` |
| HIGH | has mapping, no cooking_relationship → nutritional lookup works, no cooking prediction |
| MEDIUM | has cooking_relationship, no mapping → cooking ratio known, raw profile missing |
| LOW | source mapping exists but is not linked to any ingredient |

### Yield scripts — cooking relationships

Each script imports the weight changes one publication measured; none deduces a yield from two table
rows. Run `generate_variant_yields.py` after any of them.

```bash
python scripts/import_fsanz_npc_yields.py <npc.xlsx>
python scripts/import_usda_ah102_yields.py
python scripts/import_livsmedelsverket_yields.py
python scripts/generate_cooking_relationships_usda_yield.py --overwrite  # USDA meat and poultry; needs DATABASE_URL
python scripts/generate_variant_yields.py
```

`python scripts/yield_studies.py` lists the pairs several studies describe, and their yield.

---

## Current coverage (December 2026)

| Metric | Count |
|---|---|
| Canonical ingredients | 3,221 |
| Linked rows — Ciqual (France) | 1,907 / 3,482 |
| Linked rows — McCance (UK) | 563 / 2,886 |
| Linked rows — BLS (Germany) | 1,280 / 5,095 |
| Linked rows — USDA SR Legacy | 1,148 / 7,794 |
| Linked rows — USDA Foundation Foods | 285 / 317 |
| Linked rows — USDA FNDDS | none, on purpose (computed recipes, not measured foods) |
| Linked rows — other national tables (Netherlands, Norway, Sweden, Denmark, Finland, Iceland, Italy) | 2,356 |
| Cooking relationships | 1,337 |

**Pending work:** many McCance, BLS and USDA rows are not linked yet — see
`scripts/gap_analysis.py`'s output for what's missing, and "Adding or editing knowledge" above
for how to add a mapping or cooking relationship by hand.

After adding entries, reload Community and retrain the model:

```bash
curl -X POST https://community.your-host/admin/reload -H "Authorization: Bearer $RELOAD_TOKEN"
# then re-run pocket-nutrition/ingest
```

---

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for the directory layout, how to add a new ingredient,
source mapping, cooking relationship, or recipe, and the validation/PR process.

## License

AGPL-3.0 — see [LICENSE](LICENSE).
