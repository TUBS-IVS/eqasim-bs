#!/bin/bash
# Two 1 % simulations from one prepared scenario: generated road settings (old) against overtaking, kinematic waves, separate times (new).
cd ~/scratch/i829/small
for a in old new; do c=i846_1pct_config.xml; [ $a = new ] && c=config_new.xml
 nice ~/tools/jdk-25.0.3+9/bin/java -Xmx14g -XX:ActiveProcessorCount=8 -Dmatsim.useLocalDtds=true -cp ../new.jar org.eqasim.braunschweig.RunSimulation --config-path $c \
  --config:controler.outputDirectory out_$a --config:controler.lastIteration 15 --config:controler.writeEventsInterval 15 --config:controler.writePlansInterval 15 \
  --config:global.numberOfThreads 8 --config:qsim.numberOfThreads 4 --config:controler.compressionType gzip > $a.log 2>&1 &
done; wait; tail -n 2 old.log new.log
