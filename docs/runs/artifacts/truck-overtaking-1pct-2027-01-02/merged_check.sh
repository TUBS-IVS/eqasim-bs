#!/bin/bash
# Short run of the corrected Java version. config_merged.xml is the new config plus model_parameters.apply (ADR-0318), final.jar the jar.
cd ~/scratch/i829/small
nice ~/tools/jdk-25.0.3+9/bin/java -Xmx14g -XX:ActiveProcessorCount=8 -Dmatsim.useLocalDtds=true -cp ../final.jar org.eqasim.braunschweig.RunSimulation --config-path config_merged.xml \
  --config:controler.outputDirectory out_final --config:controler.lastIteration 2 --config:controler.writeEventsInterval 2 \
  --config:global.numberOfThreads 8 --config:qsim.numberOfThreads 4 --config:controler.compressionType gzip > final.log 2>&1
