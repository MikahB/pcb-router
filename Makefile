# pcb-router -- BGA escapes, buses and pin swaps for KiCad boards.
#
# `make detect BOARD=...` shows what a board needs, `make plan` writes a starter config,
# `make run CONFIG=...` routes end to end. Your board is never written: results go to the config's out folder.

PY      ?= python3
BOARD   ?=
CONFIG  ?= route.json
JOBS    ?= 8

.DEFAULT_GOAL := help

.PHONY: help venv test detect plan run images regress regress-quick regress-update
help:
	@echo "pcb-router"
	@echo
	@echo "  make venv                    .venv with the dependencies"
	@echo "  make test                    unit tests (no KiCad needed)"
	@echo "  make detect BOARD=x.kicad_pcb    BGAs, buses and banks on a board"
	@echo "  make plan BOARD=x.kicad_pcb      write route.json (a starter config)"
	@echo "  make run CONFIG=route.json       stages, apply, KiCad DRC, finish rounds, report"
	@echo "  make images                  route the example and the bench board, redraw docs/images/"
	@echo "  make regress                 route the real boards in regress/ and compare with the baseline (KiCad needed)"
	@echo "  make regress-quick           the small subset only (what the GitHub workflow runs)"
	@echo "  make regress-update          route them and accept the result as the new baseline"

venv:
	$(PY) -m venv .venv && .venv/bin/pip install -q -e '.[test]'

test:
	$(PY) -m pytest -q tests

detect:
	$(PY) -m pcbroute detect $(BOARD)

plan:
	$(PY) -m pcbroute plan $(BOARD) -o route.json

run:
	$(PY) -m pcbroute run $(CONFIG) --jobs $(JOBS)

# README pictures: routes examples/fpga-adc and the bench's `base` board when they have no result yet
# (KiCad needed, about 20 minutes), then draws docs/images/. FRESH=1 routes again.
BENCH_OUT ?= bench-out
images:
	@if [ -n "$(FRESH)" ] || [ ! -f examples/fpga-adc/route-out/report.json ]; then \
	  cd examples/fpga-adc && $(PY) -m pcbroute run route.json --jobs $(JOBS); fi
	@if [ -n "$(FRESH)" ] || [ ! -f $(BENCH_OUT)/base/route-out/report.json ]; then \
	  $(PY) bench/run.py $(BENCH_OUT) --only base --jobs $(JOBS); fi
	$(PY) scripts/make_images.py examples/fpga-adc/route-out example --svg
	$(PY) scripts/make_images.py $(BENCH_OUT)/base/route-out bench-base

# Regression suite of real boards with their routing stripped (regress/README.md). ONLY=a,b picks cases,
# TIER=quick|full|large (default full: every case but the large ones), CASES=dir adds a folder of private cases.
ONLY  ?=
TIER  ?=
CASES ?= $(PCB_ROUTER_REGRESS_CASES)
REGRESS_ARGS = --jobs $(JOBS) $(if $(ONLY),--only $(ONLY)) $(if $(TIER),--tier $(TIER)) $(if $(CASES),--cases $(CASES))
regress:
	$(PY) regress/regress.py run $(REGRESS_ARGS)

regress-quick:
	$(PY) regress/regress.py run --tier quick --jobs $(JOBS) $(if $(ONLY),--only $(ONLY))

regress-update:
	$(PY) regress/regress.py run $(REGRESS_ARGS) --update-baseline
