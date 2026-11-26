# Final report

[final-report.pdf](final-report.pdf) is the EEL5764 submission version. It has five pages of report content in 10-point, two-column IEEE format and one references-only page. The [editable LaTeX source](final-report.tex) uses the saved course measurements. The [activity atlases and replay](../../results/visualization/) accompany the report.

## Announcement cross-check

| Requirement | Evidence in the report |
|---|---|
| Five report pages, bibliography excluded | Pages 1–5 contain the report. Page 6 contains the references. |
| Architectural problem and importance | The introduction explains why more PEs can yield diminishing gains when operand delivery, finite-size scheduling, and serial result delivery limit the complete product. |
| Approach, implementation, and conclusion | The array schematic, tile matrix, controller pseudocode, cycle derivation, and conclusion describe the method and what the results support. |
| Depth, quality of analysis, and clarity | The report compares complete products under matched inputs, checks all 18 configurations against an independent cycle model, and interprets the differences using measured stalls, PE utilization, readout, and routed resource cost. |
| Scope relative to the proposal | The report states the full simulation scope and the narrower $N=16$ hardware scope. It explains why the hardware comparison holds matrix order and result-store depth constant. |
| Implementation sharing is optional | The architecture, measurement boundaries, test cases, timing scope, and conclusions are stated in the report. The repository provides the code and evidence for reproduction. |

## Proposal cross-check

The [proposal transcription](../proposal/Proposal.md) matches the technical commitments in the repository's submitted PDF.

| Commitment | Result |
|---|---|
| Common output-stationary VHDL, $2\times2$, $4\times4$, and $8\times8$ grids, signed 16-bit inputs | Implemented with a 36-bit accumulator and a common PE. The report explains the numerical bound and the operand arrival schedule. |
| Complete order-8 and order-16 products at 4, 8, and 16 combined input words per clock | All 18 configurations cover tiling and stalls. The $B=8$ worked example tests the proposal's hypothesis directly. |
| QuestaSim tests, directed cases and seeded random inputs, independent software reference | The archived QuestaSim sweep passes 144 cases. The independent GHDL sweep reproduces the counters across the same configurations and validates the saved activity traces. |
| Comparable Vivado implementation for all three arrays | All three grids have $N=16$ post-route reports on the same K26 part and 10 ns constraint. The hardware scope covers one of the two simulated matrix orders. |
| Required performance and cost metrics | Reported compute and total cycles, throughput, utilization, speedup, scaling efficiency, LUT/FF/DSP/BRAM, setup/hold slack, and throughput per DSP. The report includes the proposed latency, utilization, and throughput-versus-DSP plots. |
| Repeatable source, vectors, testbench, settings, and results | Archived simulation and routed results drive the manuscript tables. The [measurement archive](../../results/) contains run records, the configuration sweep, and figures. |

The proposal specifies synthesis of three grid sizes and also uses the broader phrase “synthesize each configuration.” Full hardware coverage of both matrix orders requires three additional $N=8$ builds, since $N$ changes the implemented result store. The input budget is a runtime setting. The announcement adds report requirements and leaves experiment scope tied to the proposal.

From the repository root:

```bash
make publish
```

This validates the archived study, regenerates its analysis, compiles the final report in a staging directory, and packages the reviewed native presentation. A failed document build leaves the current published analysis and report intact.

To compile against existing generated results:

```bash
python scripts/build_documents.py
```

Outputs are `build/documents/final-report.pdf`, `presentation.pptx`, and `presentation.pdf`. The source can also be compiled directly from this directory. Compilation requires Tectonic or a complete pdfLaTeX installation with IEEEtran, TikZ, booktabs, and the report's font packages.
