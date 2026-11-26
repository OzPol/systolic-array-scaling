# Monte Carlo ablation of systolic GEMM

The study asks when small FPGA GEMMs benefit from wider internal result readout or earlier release under a bounded external output link. The array computes complete signed INT16 products with 36-bit accumulators. The primary response is clocks from product start to the last accepted output beat. The PE grid, workload, input grants, memory organization, internal lanes, release schedule, link, packing, and FIFO are explicit factors.

## Run

```bash
make monte-carlo
```

Use Python 3.12 with the repository plotting requirements, GHDL, a C++17 compiler, and Make. The batch writes to a new directory under `results/raw/`. Vivado is used automatically when activated on PATH. `HARDWARE=off` selects the portable batch; `HARDWARE=required` requires Vivado at startup. `SIM=questa` selects the Questa cross-check path. The verified simulator is GHDL.

On GitHub, select **Actions → CI → Run workflow → future-research**. The Monte Carlo job uploads the full portable batch, including raw arrays and the Markdown report and figures.

## Crossed factors

| Factor | Levels |
|---|---|
| PE grid side, matrix order | $P\in\{2,4,8\}$ and $N\in\{8,16\}$ |
| Nominal combined input budget | 4, 8, 16 16-bit operand words per enabled-service clock |
| Input allocation | Shared A-first pool, equal split, 1:3 A:B, 3:1 A:B |
| Result storage | Register result store or synchronous row banks with a block-memory inference hint |
| Internal result lanes | 1, 2, 4, 8 when the lane count divides $P$ |
| Release policy | Wait for the whole result or release each completed $P\times N$ row block |
| Output link | 64, 128, 256 bits per accepted beat |
| Result representation | Dense 36-bit words or signed 64-bit slots |
| Packing FIFO | 512 or 1,024 total bits at every lane width and link width |
| Readiness | Always ready, independent per-clock stalls, or bursty stalls |
| Where traffic contention applies | Input only, output only, or both at 75% service. Both ends at 50% service provide a heavier case. |

The nine profiles are `ready`, `iid-input75`, `burst-input75`, `iid-output75`, `burst-output75`, `iid-both75`, `burst-both75`, `iid-both50`, and `burst-both50`. The fixed control runs once. Each stochastic profile uses two 16-seed rounds. This produces **10,368 configurations × 257 traces = 2,664,576 cycle-model observations**. The 864 structural layouts each get three full RTL trials. Those trials cover an always-ready control and two sampled traffic traces, with rotated input-credit settings and canonical matrix cases. Each measured RTL field is checked against the corresponding replay.

A trace starts at the first compute clock and advances in physical time. All configurations use the same input and sink signals for a given trace ID. Input service controls whether the nominal credits are offered that clock. The sink gates accepted wire beats. Both sides draw independent streams. Burst profiles use stationary two-state chains with mean off run of four clocks. Input-only and both-side profiles use the same input sequence at a matched rate and process. Likewise, output-only and both-side profiles reuse the matching sink sequence. Published trace readiness is over the saved trace horizon; observed readiness during a product is recorded separately.

The output uses a ready/valid stream. The bit packer preserves row-major order and the full signed result. The sink accepts at most one link beat per clock. With a lane group of $G$ bits and link width $W$, the FIFO can absorb a group behind any untransmittable residue when its capacity is at least $G+W-\gcd(G,W)$ bits. Both capacities satisfy this constraint. Early release starts after the last tile of each row block is captured. The last-bit handshake completes the product.

## Captured metrics

| Group | Captured fields |
|---|---|
| Latency and phases | Total, compute, advancing, capture, first release, first accepted output, post-compute tail |
| Input supply | Budget-only and service-outage holds, A/B pending clocks, accepted A/B words, offered input slots, input-ready compute clocks, utilization of offered slots |
| Array work | Useful MAC count, compute and complete-product MACs/clock, PE utilization, fraction of compute time held |
| Result store | Result words, accepted lane groups, synchronous bank reads, priming clocks, lane stalls |
| Output link | Accepted beats, output-ready clocks, ready-idle clocks before/after first release, valid overlap with compute, transferred overlap beats, link backpressure, link utilization |
| Packing and FIFO | Peak occupancy, occupancy integral and mean, wire payload, slot padding, beat padding, useful payload efficiency |
| Numerical and protocol checks | Exact packed bits including padding, row-major order, final beat, data stability under stalls, accepted word count, MAC conservation, and 33 model-to-RTL counter checks |
| Routed implementation | Synthesis and routed LUT/FF/DSP/BRAM, routed URAM when available, setup and hold slack, unconstrained endpoint counts, hierarchy, setup paths, DRC/methodology reports, and vectorless power report |
| Timing-qualified rates | Median/tail product latency, products/s, GMAC/s, GMAC/s/DSP and GMAC/s/kLUT, at the common clock for routes with constrained internal timing closure |
| Reproduction | Source revision and hashes, tool versions, input-vector hashes, seeds and rounds, realized readiness, longest outages, trace bits, raw observation and output checksums |

The Vivado matrix contains 96 layouts. It crosses all grids, orders, supported lanes, storage modes, and release schedules at the 128-bit link, 36-bit packing, and 512-bit FIFO. It also varies each link, packing, and capacity level in separate contrasts for the banked early-release maximum-lane layout across all grid sizes and orders. Budget and input allocation are runtime settings. Vivado runs are out of context. Timing-qualified rates use modeled cycles and internal clock closure. Board DRAM and DMA traffic, board latency, and energy require physical measurements.

## Analysis

Open `report.md` in the run directory. Each result has a stable configuration ID and a profile/seed trace ID. `observations.npz` stores the full model tensor. Its axes are configuration, trace, and named metric. `traffic.npz` stores both exogenous traces with NumPy big-endian bit packing. The first clock is bit 7 of byte zero. `rtl-validation.csv` carries numerical RTL observations at their sampled keys. `hardware.csv` records each intended route and its status even on hosts without Vivado.

- `summary.csv` and `statistics.npz` give per-profile summaries. The arrays include all 33 cycle-model counters and 12 derived metrics with mean, standard deviation, minimum, maximum, and p05/p25/p50/p75/p95.
- `round-summary.csv.gz` exposes the separate rounds. Always-ready has one deterministic observation. The default p95 uses 32 stochastic traces per profile and is descriptive.
- `contrasts.csv` identifies matched pairs. `paired-effects.csv.gz` reports baseline minus variant on the same trace. The extended `paired-effects.npz` includes queue and backpressure effects. Positive cycles saved favor the variant. The lane-by-release interaction is the early-release benefit at the larger lane width minus that at the smaller width.
- `traffic-effects.csv.gz` reports the variant profile minus the reference on matched seeds for each configuration. The always-ready control serves as the fixed reference when paired with a stochastic profile.
- `plots/` shows empirical latency distributions and paired early-drain effects across all six grid/workload combinations under the stated common link and traffic conditions.

To add an independent batch, choose a non-overlapping seed block:

```bash
make monte-carlo SEED=5796
```

Pool completed batches and recompute their distributions. Identical profile/seed pairs are deduplicated after their traces and metrics are checked:

```bash
python3 -m research.monte_carlo.run combine RUN_DIRECTORY_1 RUN_DIRECTORY_2
```

Export observations to tidy CSV. Omit the ID filter to export every configuration:

```bash
python3 -m research.monte_carlo.run export RUN_DIRECTORY trials.csv --config-id 0
```

[plan.json](plan.json) defines the axes, seed count, trace process, and route selection. The model count and RTL check scope remain explicit in each batch. The experiment compares synthetic service conditions. A publication claim about a particular board traffic distribution requires traces recorded from that traffic.
