# Truewise pipeline. Run targets from the repo root.
# The download step needs open network (your Mac or GitHub Actions), not the
# restricted build sandbox. The build/flags/test steps run anywhere.

# Python interpreter. macOS ships `python3`, not `python`; override with `make PYTHON=python`.
PYTHON ?= python3

.PHONY: freshness layout-check layout-check-live perf-check perf-baseline perf-check-local refresh monitor honesty-scan search-probe install components tokens tokens-check prune-check prune slug-registry slug-registry-check data spine flags value-check site careers careers-demand bls k12-source k12 package-data value test test-compare test-search test-embed test-search-gold test-components lint format all

install:
	pip install -r requirements-dev.txt

# 1) Download the current Scorecard Field-of-Study file + save a dated snapshot.
data:
	$(PYTHON) -m pipeline.download

# 2) Load the CSV into DuckDB, resolve the field mapping, write Parquet.
spine:
	$(PYTHON) -m pipeline.build_spine

# 3) Compute the Value Check earnings-premium flags.
flags value-check:
	$(PYTHON) -m pipeline.value_check

# 4) Generate the static site JSON (school index + per-state program shards).
site:
	$(PYTHON) -m pipeline.build_site

# 4a0) Copy the isolated component assets (components/) into the deployed site/ so the canonical
# profile and pilot can reference /components.css and /components/*.js.
components:
	$(PYTHON) -m pipeline.build_components

# Assemble a servable preview of the canonical-profile pilot (rendered pages + their assets) so it
# can be measured in a real browser (Lighthouse/axe). Prints the http.server command to run.
pilot-preview: tokens components
	$(PYTHON) -m pipeline.build_profile_pilot --preview

# 4a) Regenerate design tokens (CSS custom properties + Python colour constants) from
# design/tokens.json. Run after editing tokens.json; tokens-check fails if outputs are stale.
tokens:
	$(PYTHON) -m pipeline.build_tokens
tokens-check:
	$(PYTHON) -m pipeline.build_tokens --check

# 4a1) Local trees accumulate pre-rendered pages the current build no longer produces (a school's
# slug changes, or a finding is retired, and the old directory stays). Deploy builds from a clean
# checkout so production is unaffected, but `wrangler deploy` from a laptop uploads everything
# under site/, which is how a preview can serve pages that production 404s. Run prune-check before
# building one. Covers /college/ and /findings/ only: those are the trees with a published
# authority to diff against. /majors/, /lists/, /colleges/ and /updates/ are NOT checked.
prune-check:
	$(PYTHON) -m pipeline.prune_orphans --check
prune:
	$(PYTHON) -m pipeline.prune_orphans

# 4a2) The published URL contract. published/slug_registry.json freezes unitid -> slug so a college
# page cannot move between builds; slug-registry adds any genuinely new institutions, and the diff
# is meant to be reviewed and committed. slug-registry-check fails the build when a qualified
# school has no registered slug.
slug-registry:
	$(PYTHON) -m pipeline.slug_registry
slug-registry-check:
	$(PYTHON) -m pipeline.slug_registry --check

# 4b) Generate the pre-rendered HTML pages (SEO volume engine): college/state, majors, sitemap.
college-pages:
	$(PYTHON) -m pipeline.build_tokens
	$(PYTHON) -m pipeline.build_components
	$(PYTHON) -m pipeline.og_images
	$(PYTHON) -m pipeline.build_home_chart
	$(PYTHON) -m pipeline.build_college_pages
	$(PYTHON) -m pipeline.build_majors_pages
	$(PYTHON) -m pipeline.build_major_degree_pages
	$(PYTHON) -m pipeline.build_rankings
	$(PYTHON) -m pipeline.build_program_pages
	$(PYTHON) -m pipeline.build_lists
	$(PYTHON) -m pipeline.build_stats_exposure
	$(PYTHON) -m pipeline.build_fvtge
	$(PYTHON) -m pipeline.build_earnings_test
	$(PYTHON) -m pipeline.build_major_card
	$(PYTHON) -m pipeline.build_updates
	$(PYTHON) -m pipeline.build_sitemap
	$(PYTHON) -m pipeline.version_assets

# 5) Generate the Careers field-of-study data (what a major pays).
careers:
	$(PYTHON) -m pipeline.build_careers

# 5b) Download BLS/NCES sources + build the Careers demand layer (needs network).
bls:
	$(PYTHON) -m pipeline.download_bls
careers-demand:
	$(PYTHON) -m pipeline.build_careers_demand

# 5c) K-12 advanced-course access from the CRDC (needs the CRDC School CSVs locally).
k12-source:
	$(PYTHON) -m pipeline.build_k12_source
k12:
	$(PYTHON) -m pipeline.build_k12

# 6) Refresh the data bundled inside the truewise-data pip package.
package-data:
	$(PYTHON) -m pipeline.build_package_data

# Full local build (assumes `make data` already ran on a networked machine).
value: spine flags site careers package-data

test:
	pytest

# Headless check of the /compare/ page against the generated schools.json (needs `make site` first).
test-compare:
	node tests/compare_smoke.js

# Headless check of the college search ranking against the generated schools.json (needs `make site`).
test-search:
	node tests/search_smoke.js

# Headless check of the /embed/ widget card against the generated schools.json (needs `make site`).
test-embed:
	node tests/embed_smoke.js

# Gold-set gate for search ranking. Run BEFORE and AFTER any change to the matcher: four smoke
# queries cannot approve a ranking change, because ranking regressions are silent.
# Report, not a gate: derives candidate search gaps from the data so none has to be
# learned by logging what visitors type. Triage its output into the gold set.
# Every placeholder that reaches a reader as if it were a fact breaks the one thing this
# site sells. Written after 461 pages spent months saying "a typical ZZ high-school
# graduate". Reports by default; --strict for a gate.
# The manual data refresh, end to end. Download is only step one of seven; doing it alone leaves the
# parquets, the published package, the checksums and the dated snapshot all describing the previous
# release. Needs open network, so not a GitHub runner.
refresh:
	./refresh.sh

# Has ED published something newer than the site uses? Needs open network, so not on a runner.
freshness:
	$(PYTHON) -m pipeline.source_freshness

# The offline integrity + freshness check the monthly job runs. No network.
monitor:
	$(PYTHON) -m pipeline.monitor_check

honesty-scan:
	$(PYTHON) -m pipeline.honesty_scan

search-probe:
	node tests/search_probe.js

test-search-gold:
	node tests/search_gold.js

# Behavioural smokes for the Stage 3 components. Run `npm install` first, with NO package named:
# dependencies are declared in package.json, and `npm install <one-package>` prunes the others.
test-components:
	node tests/components_smoke.js
	node tests/table_smoke.js
	node tests/ui_smoke.js
	node tests/integration_smoke.js
	node tests/profile_smoke.js

# Decision B: layout and interaction, six routes at 320/390/768/desktop, in a real browser.
#
# Deliberately NOT part of `make test` and NOT in CI. It needs a 170 MB browser download and takes
# minutes, and the failures it catches come from CSS and interaction changes rather than from every
# commit. Run it before a release, and after any change to styles.css, components/ or a template.
#
# First run on a machine:
#   npm install
#   npx playwright install chromium firefox
#
# It checks what is in site/, so build first. Against production instead: make layout-check-live.
layout-check:
	node tests/layout_check.js

layout-check-live:
	node tests/layout_check.js --live

# Timing: LCP, CLS, TBT and transfer size, 5 cold runs per route under fixed mobile throttling.
#
# RECORDED, NOT GRADED. Nothing here is compared to the 2.5s Core Web Vitals threshold. That
# threshold does its work where Google has field data, and the Chrome UX Report has none for this
# origin on either device type, so it currently decides nothing. The margin it was meant to settle
# was 3ms; ordinary run-to-run spread is tens of times that, and a threshold inside its own noise
# reports coin flips as verdicts.
#
# What IS caught is a large move against a recorded baseline: the day a hero image, a third font or
# a tag manager turns 2.5s into 6s. Record the baseline deliberately, never as a side effect.
perf-check:
	node tests/layout_check.js --live --perf

perf-baseline:
	node tests/layout_check.js --live --perf --record-baseline

# Against the LOCAL build, for checking a layout or CLS fix BEFORE it is deployed.
# Needs ./preview-build.sh first. Its numbers are not comparable to the live baseline,
# because a local server has no CDN in front of it; read the CLS, not the LCP.
perf-check-local:
	node tests/layout_check.js --perf

lint:
	ruff check . && ruff format --check .

format:
	ruff format . && ruff check --fix .

# End-to-end on a networked machine.
all: data spine flags test
