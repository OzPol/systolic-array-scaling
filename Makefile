PYTHON ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,python3)
SIM ?= ghdl

.PHONY: setup vectors unit rtl sweep analysis visualization check study publish research research-quick research-model
setup:
	bash scripts/bootstrap.sh
vectors:
	$(PYTHON) scripts/gen_vectors.py --check
unit:
	$(PYTHON) -m unittest discover -s tests -v
rtl:
	$(PYTHON) scripts/test_rtl.py --sim $(SIM)
sweep:
	$(PYTHON) scripts/sim.py --sim $(SIM) --sweep
analysis:
	$(PYTHON) scripts/experiment.py
visualization:
	$(PYTHON) scripts/experiment.py
check:
	$(PYTHON) scripts/check.py
study:
	$(PYTHON) scripts/experiment.py --measure
publish:
	$(PYTHON) scripts/experiment.py --publish

research:
	$(PYTHON) -m research.run --sim $(SIM)
research-quick:
	$(PYTHON) -m research.run --sim $(SIM) --quick
research-model:
	$(PYTHON) -m research.run --model-only

.PHONY: research-paper
research-paper:
	mkdir -p build/research-paper
	cd deliverables/report && latexmk -pdf -interaction=nonstopmode -halt-on-error -outdir=../../build/research-paper research-paper.tex

HARDWARE ?= auto
SEED ?=

.PHONY: monte-carlo
monte-carlo:
	$(PYTHON) -m research.monte_carlo.run run --sim $(SIM) --hardware $(HARDWARE) $(if $(SEED),--seed $(SEED))
