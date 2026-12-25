"""Results page of a finished run: outward pages (German and English) and modeller pages from one data package.

Post-simulation only (reads the indicator stage outputs, the run archive and committed validation
artifacts; writes nothing outside its output folder). Python makes every number decision and writes
one data package; one static page (``web/``: plain HTML, one classic script, one style sheet, shipped
fonts) draws it and opens by double-click without a server. Layout and rules:
``docs/codebase/notes/results-page.md``; decision: the ADR on the static results page.
"""
