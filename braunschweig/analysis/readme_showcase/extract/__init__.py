"""Condensing one finished run into small tables for the figures.

Every module here is a stand-alone script: it imports nothing from this repository, reads the paths it is given, writes one
``.npz`` file to standard output and nothing else. So it can run on the machine that holds the run without a checkout:

    ssh <host> 'python -I - <arguments>' < extract/region.py > region.npz

Each table carries ``sources``: a JSON list of the files it was made from, with their sizes.
"""
