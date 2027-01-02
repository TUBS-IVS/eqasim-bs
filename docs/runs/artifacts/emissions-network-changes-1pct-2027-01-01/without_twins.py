"""Counter-check: the chain of emission_chain.py without twin links, so the tool sees the free speeds of the day only.

Usage: python without_twins.py emission_chain.py CODE <the other arguments of emission_chain.py>
"""
import runpy
import sys

sys.path.insert(0, sys.argv[2])
from braunschweig.emissions import run_speeds  # noqa: E402


def add_link_without_twins(self, link_id, length_meters, freespeed_meters_per_second):
    self.links[link_id.encode("utf-8")] = (length_meters, freespeed_meters_per_second)
    return []


run_speeds.RunSpeeds.add_link = add_link_without_twins
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
