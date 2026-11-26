# FPGA systolic GEMM research

The branch isolates result-store organization, result-stream width, and operand-channel allocation. The [IEEE manuscript and source](../deliverables/report/README.md) report the observed RTL measurements, the original FPGA results, and the analytical dataflow schedules. The [experiment protocol](protocol.md) defines the additional comparisons and their acceptance criteria.

## Run

On GitHub, open [Actions → CI](https://github.com/OzPol/systolic-array-scaling/actions/workflows/ci.yml), select **Run workflow**, and choose **future-research**. Download the verification artifact and open the directory under `results/raw/research_*` for this sweep.

From a Linux or WSL checkout with Git, Python 3.12, Make, and GHDL on PATH:

```bash
git clone --branch future-research https://github.com/OzPol/systolic-array-scaling.git
cd systolic-array-scaling
make research-quick
```

| Command | Scope |
|---|---|
| `make research-quick` | 208 verifications at (P=8), (N=16), (B\in\{4,16\}) |
| `make research` | 1,872 verifications across all 234 configurations |
| `make research-model` | Rectangular analytical schedules. Uses Python without GHDL. |
| `make research SIM=questa` | Full sweep using the licensed Questa executables on PATH |
| `python3 -m research.run --p 8 --n 16 --b 16` | One grid, matrix order, and budget across all 13 interface profiles |
| `make research-paper` | Compile the checked-in IEEE manuscript under `build/research-paper/` |

Local dependency setup is in the [tool setup guide](../docs/setup.md). The paired simulation uses Python's standard library. The paper build requires `latexmk`, pdfLaTeX, BibTeX, and the `IEEEtran` class and bibliography style. Figure regeneration uses the existing plotting dependencies.

Each run creates a timestamped directory with `summary.csv`, `observations.csv`, `models.csv`, `provenance.json`, and simulation logs. The [reference archive](../results/research/) contains the completed GHDL sweep. Regenerate its paper tables and plot with `python3 -m research.report results/research`.

## Route a controlled readout comparison

Source the installed Vivado environment, then run:

```bash
python3 scripts/vivado/run.py --p 8 --n 16 --research register bank-serial bank-p
```

The runner compares three modes on the same experimental top with the same K26 device, synthesis options, and 10 ns internal constraint. Add `--split-input` for the fixed-credit circuit. Read utilization, hierarchical utilization, timing summaries, and setup paths in the per-mode directories before attributing area or slack to a module. This command requires Vivado and K26 device support. Board I/O, DMA, and board power use the separate protocol.

## Monte Carlo ablation

[Experiment matrix, metrics, and reproduction guide](monte_carlo/README.md).

```bash
make monte-carlo
```

The command runs the complete factorial, repeats the eight stochastic traffic profiles in two seeded rounds, checks the cycle model against RTL, and produces distributions, paired comparisons, and plots. Vivado runs the configured hardware matrix when present on PATH. The original paired sweep remains available through `make research`.
