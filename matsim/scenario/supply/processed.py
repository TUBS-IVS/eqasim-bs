import os.path

import matsim.runtime.pt2matsim as pt2matsim

from braunschweig import synpp_tokens

# Helpers whose code this stage runs (ADR-0194): ``pt2matsim`` is a declared stage it runs as a library
# (``pt2matsim.run``), so the DAG edge covers its output, not this code. The rest is what ``pt2matsim``
# imports and runs (the Git, Java and Maven launchers and the JVM watchdog), hashed by name.
_HELPER_MODULES = (pt2matsim,)
_DEFERRED_HELPER_MODULE_NAMES = (
    "matsim.runtime.git",
    "matsim.runtime.java",
    "matsim.runtime.maven",
    "matsim.runtime.process_watchdog",
)

def configure(context):
    context.stage("matsim.runtime.java")
    context.stage("matsim.runtime.pt2matsim")

    context.stage("matsim.scenario.supply.osm")
    context.stage("matsim.scenario.supply.gtfs")

    context.config("data_path")
    # Execution detail, not scientific config: changing it must not devalidate cached stages (upstream eqasim-france #438)
    context.config("processes", volatile = True)
    # MATSim CPU thread budget for the pt2matsim PublicTransitMapper. The PT
    # mapping is CPU-bound, so it should use the (potentially higher) MATSim
    # thread budget rather than the memory-bound synthesis worker count. Defaults
    # to None -> fall back to "processes", so existing configs are unchanged.
    # Declared here because the two-arg default form is only allowed in
    # configure(); execute() reads it with the one-arg form. pt2matsim mapping is
    # deterministic w.r.t. thread count, so the output network/schedule is
    # unchanged regardless of the value.
    context.config("matsim_threads", None)
    context.config("osm_road_enrichment", True)

    # synpp scopes config per stage (issue #229): this stage's execute() calls
    # pt2matsim.run(), which reads pt2matsim_version and the java.run options from
    # THIS stage's context. Delegate to the helper's own configure() so the
    # declares cannot drift from what it actually reads -- without this the run
    # raises 'Config option pt2matsim_version is not requested' as soon as this
    # stage's cache is devalidated (2026-08-20 night run, eqasim-java 2.3.0 bump).
    pt2matsim.configure(context)

def validate(context):
    """Hash the helper modules this stage runs into the stage token (ADR-0194)."""
    return synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
        stage_label=__name__ + ".validate()")

def execute(context):
    # Prepare input paths
    network_path = "%s/%s" % (
        context.path("matsim.scenario.supply.osm"),
        context.stage("matsim.scenario.supply.osm")
    )

    schedule_path = "%s/%s" % (
        context.path("matsim.scenario.supply.gtfs"),
        context.stage("matsim.scenario.supply.gtfs")["schedule_path"]
    )

    # Create and modify config file
    pt2matsim.run(context, "org.matsim.pt2matsim.run.CreateDefaultPTMapperConfig", [
        "config_template.xml"
    ])

    with open("%s/config_template.xml" % context.path()) as f_read:
        content = f_read.read()

        content = content.replace(
            '<param name="inputNetworkFile" value="" />',
            '<param name="inputNetworkFile" value="%s" />' % network_path
        )
        content = content.replace(
            '<param name="inputScheduleFile" value="" />',
            '<param name="inputScheduleFile" value="%s" />' % schedule_path
        )
        content = content.replace(
            '<param name="numOfThreads" value="2" />',
            '<param name="numOfThreads" value="%d" />'
            % (context.config("matsim_threads") or context.config("processes"))
        )
        content = content.replace(
            '<param name="outputNetworkFile" value="" />',
            '<param name="outputNetworkFile" value="network.xml.gz" />'
        )
        content = content.replace(
            '<param name="outputScheduleFile" value="" />',
            '<param name="outputScheduleFile" value="schedule.xml.gz" />'
        )
        content = content.replace(
            '<param name="outputStreetNetworkFile" value="" />',
            '<param name="outputStreetNetworkFile" value="road_network.xml.gz" />'
        )
        keep_modes = "car,car_passenger,truck"
        if context.config("osm_road_enrichment"):
            # The enriched importer supplies bus access explicitly, including on shared roads.
            keep_modes += ",bus"
            content = content.replace(
                '<param name="networkModes" value="car,bus" />',
                '<param name="networkModes" value="bus" />',
            )
        content = content.replace(
            '<param name="modesToKeepOnCleanUp" value="car" />',
            f'<param name="modesToKeepOnCleanUp" value="{keep_modes}" />',
        )

        with open("%s/config.xml" % context.path(), "w+") as f_write:
            f_write.write(content)

    # Run mapping process
    pt2matsim.run(context, "org.matsim.pt2matsim.run.PublicTransitMapper", [
        "config.xml"
    ])

    assert(os.path.exists("%s/network.xml.gz" % context.path()))
    assert(os.path.exists("%s/schedule.xml.gz" % context.path()))

    return dict(
        network_path = "network.xml.gz",
        schedule_path = "schedule.xml.gz",
        #plausibility_path = "allPlausibilityWarnings.xml.gz"
    )
