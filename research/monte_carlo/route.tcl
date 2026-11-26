# Route one stream layout with the same part, clock, and directives as its controls.
if {[llength $argv] != 11} {
    error "expected output directory, FPGA part, clock, and eight layout generics"
}
lassign $argv out part period P N LANES WORD_BITS LINK_BITS FIFO_BITS BANKED_RESULTS EARLY_DRAIN
file mkdir $out
set_param general.maxThreads 1
read_vhdl -vhdl2008 [list rtl/sys_pkg.vhd rtl/pe.vhd rtl/systolic_array.vhd \
    rtl/input_stager.vhd rtl/result_banks.vhd rtl/systolic_core.vhd \
    rtl/output_packer.vhd rtl/systolic_stream_top.vhd]
set xdc [open $out/clock.xdc w]
puts $xdc [format {create_clock -name clk -period %.4f [get_ports clk]} $period]
close $xdc
read_xdc $out/clock.xdc

set generic_args [list -generic INSTR=false]
foreach generic {P N LANES WORD_BITS LINK_BITS FIFO_BITS BANKED_RESULTS EARLY_DRAIN} {
    lappend generic_args -generic $generic=[set $generic]
}
synth_design -top systolic_stream_top -part $part -mode out_of_context {*}$generic_args
report_utilization -file $out/util_synth.rpt
report_timing_summary -file $out/timing_synth.rpt

opt_design
place_design
route_design
report_utilization -file $out/util_impl.rpt
report_utilization -hierarchical -file $out/util_hierarchical_impl.rpt
report_timing_summary -file $out/timing_impl.rpt
report_timing -delay_type max -max_paths 20 -file $out/setup_paths_impl.rpt
check_timing -verbose -file $out/check_timing_impl.rpt
report_drc -file $out/drc_impl.rpt
report_methodology -file $out/methodology_impl.rpt
report_power -file $out/power_vectorless.rpt
puts "STREAM_ROUTE_DONE [version -short]"
