#!/bin/bash
cd ~/felix_emissions/renderer_trial
CP=src/target/renderer-1.0.0.jar:m2/io/humble/humble-video-arch-x86_64-pc-linux-gnu6/0.3.0/humble-video-arch-x86_64-pc-linux-gnu6-0.3.0.jar
/usr/bin/time -v java -Xmx28g -cp $CP ch.ethzm.matsim.renderer.RunVisualization $1.json > $1.log 2>&1
echo "exit $?" >> $1.log
