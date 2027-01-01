#!/bin/bash
# One quick pass of the mode choice without traffic simulation (free flow), as braunschweig.matsim.initial_mode_choice
# starts it, on a COPY of a prepared scenario.
# choice_pass.sh SCENARIO POPULATION OUT SHIFT THREADS
#   SCENARIO    folder with the copy of the stage directory of braunschweig.matsim.simulation.prepare
#   POPULATION  file name in SCENARIO
#   OUT         name of the output folder created in SCENARIO
#   SHIFT       utils for carConstantShift_u, or "-" for a scenario without the costs per car
# Environment: JAVA (the java program), JAR (the standalone jar of the run), PREFIX (output prefix of the run).
set -e
cd "$1"
SHIFT_ARGUMENTS=(); [ "$4" = "-" ] || SHIFT_ARGUMENTS=(--config:braunschweigDrivingCosts.carConstantShift_u "$4")
mkdir -p "tmp_$3"
"$JAVA" -cp "$JAR" -Xmx12G -Djava.io.tmpdir="$PWD/tmp_$3" -Dmatsim.useLocalDtds=true \
  org.eqasim.core.standalone_mode_choice.RunStandaloneModeChoice \
  --config-path "${PREFIX}config_initial_mode_choice.xml" --config:plans.inputPlansFile "$2" \
  --config:standaloneModeChoice.outputDirectory "$3" \
  --config:standaloneModeChoice.removePersonsWithNoValidAlternatives true \
  --config:standaloneModeChoice.excludedSubpopulations incommuter,student_incommuter,freight \
  --config:global.numberOfThreads "$5" --write-input-csv-trips true --write-output-csv-trips true --compression gzip \
  --skip-scenario-check true --eqasim-configurator org.eqasim.braunschweig.BraunschweigConfigurator \
  "${SHIFT_ARGUMENTS[@]}" > "log_$3.txt" 2>&1
grep -E "car.alpha_u|Resident households=" "log_$3.txt" | tail -2 | cut -c1-400
