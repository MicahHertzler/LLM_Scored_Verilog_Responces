set topModule $::env(TOP_MODULE)
set partName $::env(PART_NAME)
set reportsDir [file normalize $::env(REPORTS_DIR)]

file mkdir $reportsDir

set fileListHandle [open "rtlFiles.txt" r]
set rtlFileData [read $fileListHandle]
close $fileListHandle

foreach rtlFile [split $rtlFileData "\n"] {
    set rtlFile [string trim $rtlFile]

    if {$rtlFile eq ""} {
        continue
    }

    set extension [string tolower [file extension $rtlFile]]

    if {$extension eq ".sv"} {
        read_verilog -sv $rtlFile
    } else {
        read_verilog $rtlFile
    }
}

if {[file exists "constraints.xdc"]} {
    read_xdc "constraints.xdc"
}

synth_design -top $topModule -part $partName
write_checkpoint -force [file join $reportsDir "postSynth.dcp"]
report_utilization -file [file join $reportsDir "postSynthUtilization.rpt"]
report_timing_summary -file [file join $reportsDir "postSynthTiming.rpt"]

opt_design
place_design
phys_opt_design
route_design

write_checkpoint -force [file join $reportsDir "postRoute.dcp"]
report_utilization -file [file join $reportsDir "postRouteUtilization.rpt"]
report_timing_summary -file [file join $reportsDir "postRouteTiming.rpt"]
report_drc -file [file join $reportsDir "drc.rpt"]

set timingPaths [get_timing_paths -max_paths 1 -nworst 1]
set worstNegativeSlackNs 0.0

if {[llength $timingPaths] > 0} {
    set worstNegativeSlackNs [get_property SLACK [lindex $timingPaths 0]]
}

set timingMet [expr {$worstNegativeSlackNs >= 0.0}]

if {$timingMet} {
    set timingMetJson "true"
} else {
    set timingMetJson "false"
}

set lutCount [llength [get_cells -hier -filter {REF_NAME =~ LUT*}]]
set flipFlopCount [llength [get_cells -hier -filter {REF_NAME =~ FD*}]]
set dspCount [llength [get_cells -hier -filter {REF_NAME =~ DSP*}]]
set bramCount [llength [get_cells -hier -filter {REF_NAME =~ RAMB*}]]

set resultsPath [file join $reportsDir "synthesisResults.json"]
set resultsHandle [open $resultsPath w]
puts $resultsHandle "{"
puts $resultsHandle "  \"timingMet\": $timingMetJson,"
puts $resultsHandle "  \"worstNegativeSlackNs\": $worstNegativeSlackNs,"
puts $resultsHandle "  \"lutCount\": $lutCount,"
puts $resultsHandle "  \"flipFlopCount\": $flipFlopCount,"
puts $resultsHandle "  \"dspCount\": $dspCount,"
puts $resultsHandle "  \"bramCount\": $bramCount"
puts $resultsHandle "}"
close $resultsHandle
