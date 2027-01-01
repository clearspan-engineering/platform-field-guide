PY      ?= python3.15
VENV    := .venv
BIN     := $(VENV)/bin
FIXTURE ?= fixtures/2026-11-06
SITE    ?= out/site
PORT    ?= 8080
IMAGE   ?= field-guide:dev
ADC     := $(HOME)/.config/gcloud/application_default_credentials.json

.PHONY: help venv install test run-fixtures run-live serve demo-diff docker-build docker-run-fixtures docker-run-live clean

help:            ## list targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | sed 's/:.*## /\t/'

venv:            ## create .venv with all extras (gcp, png, dev)
	$(PY) -m venv $(VENV)
	$(BIN)/pip install -q --upgrade pip
	$(BIN)/pip install -q -e '.[gcp,png,dev]'

install: venv

test:            ## unit tests (no GCP access needed)
	$(BIN)/pytest -q

run-fixtures:    ## build the site from saved raw data, no GCP calls
	$(BIN)/footprint run --from-dir $(FIXTURE) --dest $(SITE) --date $(notdir $(FIXTURE))

run-live:        ## build the site from live GCP (needs: gcloud auth application-default login)
	$(BIN)/footprint run --dest $(SITE) --save-raw out/raw/$$(date +%F)

serve:           ## serve the site at http://localhost:$(PORT)
	$(BIN)/footprint serve --root $(SITE) --port $(PORT)

demo-diff:       ## fake a "tomorrow" snapshot so the Changes tab has content
	$(BIN)/python scripts/demo_diff.py $(SITE)

docker-build:    ## build the container image
	docker build -t $(IMAGE) .

docker-run-fixtures: docker-build  ## run the job in the container against fixtures, then serve on :$(PORT)
	docker run --rm -v $(PWD)/fixtures:/fixtures:ro -v $(PWD)/out:/out $(IMAGE) run --from-dir /$(FIXTURE) --dest /out/site --date $(notdir $(FIXTURE))
	docker run --rm -p $(PORT):8080 -v $(PWD)/out/site:/site:ro $(IMAGE)

docker-run-live: docker-build  ## run the job in the container with your ADC credentials
	docker run --rm -v $(ADC):/adc.json:ro -e GOOGLE_APPLICATION_CREDENTIALS=/adc.json -v $(PWD)/out:/out $(IMAGE) run --dest /out/site

clean:
	rm -rf out .pytest_cache
