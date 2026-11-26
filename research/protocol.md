# Experimental protocol

## Research question

Identify the workload and sustainable system bandwidth at which array scaling stops improving latency, and determine whether the binding resource is operand service, wavefront occupancy, partial-sum traffic, or result delivery. Compare equal complete products under matched precision, device, timing constraints, and byte budgets. Apply each architectural change to a measured reference before combining changes.

## Controls established by the paired sweep

- The register, banked serial, and banked parallel modes use one compute controller. The serial bank is the storage control. The parallel bank isolates wider output service with the same stored rows.
- An even balanced split has the same step cost as a pooled channel for the synchronous symmetric requests. The 1:3 and 3:1 experiments show the cost of stranded credits. Fixed versus pooled credits at equal clocks is distinct from physically independent AXI channels with different bandwidth and arbitration.
- The order-16 (P=4) and (P=8) cases have 16 and 4 output tiles. Archived total LUT counts and setup slack motivate hierarchical and path measurements. They provide evidence at the design level.
- The ideal two-context schedule retains terminal skew and predicts 81.0% useful PE utilization at (P=8,N=16,B=16). The comparison charges input holds as overlapped wavefronts change request density.

## Experiments and acceptance criteria

| Comparison | Workload and controls | Acceptance evidence |
|---|---|---|
| **FPGA result storage** | Register serial, synchronous banked serial, and banked (P)-lane. Add a narrow-port scratchpad with measured capture cycles to test write-port cost and fragmentation. | Report LUT/FF and BRAM/URAM by hierarchy, depth and width used per primitive, routed setup paths, and complete-product cycles. Match part and clock. |
| **Array control and overlapping tiles** | Hold the output interface fixed. Compare global hold, tagged two-context OS, and elastic per-row or per-column streams. Compare full and fringe tiles under the same accepted arrival trace. | Check tag agreement at each MAC, context reuse after capture, no drops or duplicates, bounded progress with a fair sink, hold attribution, and congestion or timing differences. |
| **Stationary operands** | Compare OS, WS and IS on the square-16 crossover and one-token versus batched projections. Vary operand persistence, preload, and 36-bit or wider partial-store service. Treat row-stationary direct convolution and configurable mappings as separate comparators. | Trace preloads and partial reads/writes and preserve identical numerical work. Match the analytical schedule to RTL clocks and report DSP, interconnect, and store cost. |
| **PS–PL and DRAM** | Use a KV260 AXI DMA loopback first. Add the OS core and reuse the same host buffers for each candidate. Compare 4/16/64-beat bursts, single and double buffering, packing, aligned and misaligned strides, competing traffic, and constrained I/O at 100/200/250 MHz. | Log accepted beats and bytes, AXI stalls, queue depth, compute and drain clocks, and host monotonic timestamps. Measure cold single-product latency and warmed sustained initiation interval. Validate hardware counters against a known-length transaction. |
| **Arithmetic and DSP use** | Compare INT16, INT8, and INT4 using declared accumulator widths and signed-extreme tests. Compare fabric and cascade placement independently. Test FP16, BF16 and block formats with format-specific accuracy contracts. | Report exact packed lane results through their supported accumulation length, separate operand traffic from arithmetic packing gains, and extract routed DSP, LUT and timing. |
| **Sparsity and energy** | Compare dense, gated, and skipping schedules on identical values plus 2:4, checkerboard, and seeded random masks. Include bank-conflict strides and burst arrivals. | Count dense-equivalent and executed MACs, metadata and payload bytes, decoder stalls, toggle coverage, dynamic and static power, and repeated board energy over a declared interval. |

The [manifest](experiment.json) captures reproducible matrix shapes. Retain the square sizes through 512, decode/prefill, convolution and attention projections, and fringe tiles in each model revision. Use a direct or grouped mapping for depthwise convolution. Account for data transformations and copies at the interface where they occur.

## Measurement conventions

| Counter or metric | Definition |
|---|---|
| Compute clocks | First enabled compute phase clock through the last tile capture, including input holds. |
| Complete-product RTL clocks | Compute plus synchronous priming, accepted readout beats, and blocked sink clocks. |
| Input attribution | Count A and B pending clocks after grants. Their sum can exceed the joint hold count. |
| Hardware counters | Capture launch, compute-active, A/B starvation, tile changes, readout stalls, bytes and accepted result counts at the sampled interfaces. Record software setup and data movement in a separate elapsed interval. |
| Throughput and area | Report useful GMAC/s, products/s, GMAC/s per DSP and kLUT, block-memory occupancy, and area-delay product with the area unit named. |
| Arithmetic intensity | Use two operations per useful MAC and measured bytes at each interface, including partial sums, packing overhead and metadata. Pair each point with its sustainable measured interface rate. |
| Energy | Report dynamic and static power and energy per useful MAC over a declared interval. Label SAIF-based estimates and board measurements. |

Keep routed, analytical, and physical-board evidence in distinct datasets. Record exact tool versions, manifests, source and vector hashes, workload seeds, clock constraints, and output checksums. Compare Pareto points within a fixed workload and evidence class, and report variability over repeated hardware measurements.
