#!/usr/bin/env bash
# Feasibility test (issue #692, classification wiring_proof): can the emission-events tool write its
# output into a named pipe, so that a reader keeps only the emission events and the copy of the
# run's events is never stored? Same inputs as pass B of events_tool_wiring.py (sample-derived
# wiring tables: every emission number is meaningless; none is read here).
set -euo pipefail
W=~/felix_emissions/events_tool_wiring_1pct
V=~/felix_emissions/chain_wiring_1pct/pass_b_all_links_on_fallback/braunschweig.emissions.inputs/view
T=$W/wiring_tables
D=$W/pass_c_named_pipe
ARCHIVE_EVENTS=~/eqasim-bs/eqasim-data/output_bs_1pct_pv3_v3/matsim_output/output_events.xml.gz
JAR=~/eqasim-bs/eqasim-data/output_bs_1pct_pv3_v3/braunschweig_1pct_pv3_v3_run.jar
[ -e "$D" ] && { echo "refusing: $D exists"; exit 2; }
mkdir -p "$D"
ln -s "$ARCHIVE_EVENTS" "$D/output_events.xml.gz"
mkfifo "$D/output_emissions_events.xml.gz"
# Reader: decompress the pipe, keep the XML head/foot and the two emission event types, recompress.
( gzip -dc < "$D/output_emissions_events.xml.gz" \
    | tee >(wc -l > "$D/lines_through_pipe.txt") \
    | awk '/<\?xml|<events|<\/events>|type="warmEmissionEvent"|type="coldEmissionEvent"/' \
    | gzip > "$D/emission_events_only.xml.gz"; echo "reader_exit=${PIPESTATUS[*]}" > "$D/reader_status.txt" ) &
READER=$!
start=$(date +%s)
set +e
~/tools/jdk-25.0.3+9/bin/java -Xmx8g -cp "$JAR" org.eqasim.core.components.emissions.RunComputeEmissionsEvents \
  --config-path "$V/output_config.xml" \
  --hbefa-cold-avg "$T/wiring_sample_41_EFA_ColdStart_vehcat_2020average.csv" \
  --hbefa-hot-avg "$T/wiring_sample_41_EFA_HOT_vehcat_2020average.csv" \
  --hbefa-cold-detailed "$T/wiring_sample_41_EFA_ColdStart_SubSegm_2020detailed.csv" \
  --hbefa-hot-detailed "$T/wiring_sample_41_EFA_HOT_SubSegm_2020detailed.csv" \
  "--config:controller.outputDirectory=$D" \
  "--config:network.inputNetworkFile=$V/output_network.xml.gz" \
  "--config:vehicles.vehiclesFile=$V/output_vehicles.xml.gz" \
  "--config:transit.transitScheduleFile=$V/output_transitSchedule.xml.gz" \
  "--config:transit.vehiclesFile=$V/output_transitVehicles.xml.gz" \
  "--config:plans.inputPlansFile=null" \
  "--config:facilities.inputFacilitiesFile=null" > "$D/tool.log" 2>&1
echo "tool_exit=$?" > "$D/tool_status.txt"
# If the tool died before opening the pipe, the reader is still blocked in open(): release it with
# an empty writer (a no-op for a reader that already saw EOF, since nobody reads the pipe then:
# guard with a timeout so this line can never hang the script).
timeout 5 bash -c ": > '$D/output_emissions_events.xml.gz'" || true
wait $READER
echo "reader_wait_exit=$?" >> "$D/tool_status.txt"
echo "seconds=$(( $(date +%s) - start ))" >> "$D/tool_status.txt"
set -e
ls -la "$D" > "$D/listing.txt"
gzip -dc "$D/emission_events_only.xml.gz" | awk '
  /type="warmEmissionEvent"/{w++} /type="coldEmissionEvent"/{c++} /<events/{h++} /<\/events>/{f++}
  END{printf "warm=%d cold=%d events_open=%d events_close=%d\n", w, c, h, f}' > "$D/filtered_counts.txt"
gzip -t "$D/emission_events_only.xml.gz" && echo gzip_ok >> "$D/filtered_counts.txt"
echo DONE > "$D/DONE"
