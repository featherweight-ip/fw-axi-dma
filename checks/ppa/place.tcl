# One netlist to a placed, clocked, timing-repaired and globally routed design. Called by place.py, which sets the environment:
# PDK (sky130hd folder), NET (netlist), TOP, PERIOD (target, ns), UTIL (core utilization, %), OUT (prefix of the results),
# DETAIL (1: also route in detail and time the wires extracted from that, instead of the global route's estimate).
set pdk $::env(PDK)
foreach {k v} {MIN_ROUTING_LAYER met1 MIN_CLK_ROUTING_LAYER met3 MAX_ROUTING_LAYER met5 TAP_CELL_NAME sky130_fd_sc_hd__tapvpwrvgnd_1} {
  set ::env($k) $v
}
read_lef $pdk/lef/sky130_fd_sc_hd.tlef
read_lef $pdk/lef/sky130_fd_sc_hd_merged.lef
read_liberty $pdk/lib/sky130_fd_sc_hd__tt_025C_1v80.lib
read_verilog $::env(NET)
link_design $::env(TOP)
set_dont_use {*probe* *lpflow*}

create_clock -name clk -period $::env(PERIOD) [get_ports clk]
set_input_delay 0 -clock clk [all_inputs -no_clocks]
set_output_delay 0 -clock clk [all_outputs]
set_driving_cell -lib_cell sky130_fd_sc_hd__buf_1 [all_inputs]
set_load 0.009 [all_outputs]

initialize_floorplan -utilization $::env(UTIL) -aspect_ratio 1 -core_space 5 -site unithd
source $pdk/make_tracks.tcl
source $pdk/tapcell.tcl
source $pdk/pdn.tcl
pdngen
source $pdk/setRC.tcl
source $pdk/fastroute.tcl
insert_tiecells sky130_fd_sc_hd__conb_1/HI
insert_tiecells sky130_fd_sc_hd__conb_1/LO

place_pins -hor_layers met3 -ver_layers met2
global_placement -timing_driven -density [expr {$::env(UTIL) / 100.0 + 0.15}]
buffer_ports
estimate_parasitics -placement
repair_design
detailed_placement

clock_tree_synthesis -root_buf sky130_fd_sc_hd__clkbuf_16 -buf_list {sky130_fd_sc_hd__clkbuf_4 sky130_fd_sc_hd__clkbuf_8} \
  -sink_clustering_enable
set_propagated_clock [all_clocks]
detailed_placement
estimate_parasitics -placement

# The ports belong to flops outside that sit on the same clock tree: move their edge by the tree's mean delay.
set sum 0.0
set n 0
foreach p [all_registers -clock_pins] {
  incr n
  set sum [expr {$sum + [get_property $p arrival_max_rise]}]
}
set lat [expr {$sum / $n}]
set_input_delay $lat -clock clk [all_inputs -no_clocks]
set_output_delay [expr {-$lat}] -clock clk [all_outputs]

repair_timing -setup
repair_timing -hold
detailed_placement
check_placement -verbose
global_route
estimate_parasitics -global_routing
if {$::env(DETAIL)} {
  puts "RESULT estimated [worst_slack -max]"
  detailed_route -output_drc $::env(OUT).drc -verbose 0
  define_process_corner -ext_model_index 0 X
  extract_parasitics -ext_model_file $pdk/rcx_patterns.rules
  write_spef $::env(OUT).spef
  read_spef $::env(OUT).spef
}
write_def $::env(OUT).def
write_verilog $::env(OUT).v

puts "RESULT latency $lat"
puts "RESULT slack [worst_slack -max]"
puts "RESULT hold [worst_slack -min]"
puts "RESULT area [expr {[rsz::design_area] * 1e12}]"
puts "RESULT util [expr {100 * [rsz::utilization]}]"
report_checks -path_delay max
report_check_types -max_slew -max_cap -max_fanout -violators
exit
