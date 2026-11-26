set_param general.maxThreads 1
# Usage (from repo root):
#   vivado -mode batch -nojournal -nolog -source scripts/vivado/synth.tcl -tclargs <P> [N]
# Out-of-context synth + opt/place/route of systolic_top for the KV260 SOM part, 10 ns clock.
# INSTR=false removes simulation counters. Same settings for every P.
if {[llength $argv] < 1 || [llength $argv] > 5} {
    error "Usage: synth.tcl P ?N? ?output_directory? ?readout_mode? ?split_input?"
}
set P [lindex $argv 0]
set N [expr {[llength $argv] > 1 ? [lindex $argv 1] : 16}]
set part xck26-sfvc784-2LV-c
if {$P ni {2 4 8} || $N ni {8 16}} { error "Supported P=2/4/8, N=8/16" }
set out [expr {[llength $argv] > 2 ? [lindex $argv 2] : "results/raw/vivado_p${P}_n${N}"}]
file mkdir $out

read_vhdl -vhdl2008 [list rtl/sys_pkg.vhd rtl/pe.vhd rtl/systolic_array.vhd \
                          rtl/input_stager.vhd rtl/result_banks.vhd rtl/systolic_core.vhd rtl/systolic_top.vhd]
read_xdc constraints/clk_10ns.xdc

set top systolic_top
set extra [list]
if {[llength $argv] > 3} {
    set top systolic_core
    set mode [lindex $argv 3]
    set split [expr {[llength $argv] > 4 ? [lindex $argv 4] : "false"}]
    if {$mode ni {register bank-serial bank-p} || $split ni {true false}} {
        error "Expected readout register/bank-serial/bank-p and split true/false"
    }
    set lanes [expr {$mode eq "bank-p" ? $P : 1}]
    set banked [expr {$mode eq "register" ? "false" : "true"}]
    set extra [list -generic BANKED_RESULTS=$banked -generic LANES=$lanes -generic SPLIT_INPUT=$split]
}
synth_design -top $top -part $part -mode out_of_context \
    -generic P=$P -generic N=$N -generic INSTR=false {*}$extra
report_utilization -file $out/util_synth.rpt
report_timing_summary -file $out/timing_synth.rpt

opt_design
place_design
route_design
report_utilization -file $out/util_impl.rpt
report_timing_summary -file $out/timing_impl.rpt
if {$top eq "systolic_core"} {
    report_utilization -hierarchical -file $out/util_hierarchical_impl.rpt
    report_timing -delay_type max -max_paths 20 -file $out/setup_paths_impl.rpt
}
report_drc -file $out/drc_impl.rpt
report_methodology -file $out/methodology_impl.rpt
check_timing -verbose -file $out/check_timing_impl.rpt
write_checkpoint -force $out/routed.dcp
puts "VIVADO_DONE P=$P N=$N part=$part version=[version -short]"
