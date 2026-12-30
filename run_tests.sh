#!/bin/sh
# NVDA_SOURCE must point to the "source" folder of an NVDA checkout for the window tests.
exec xvfb-run -a "${PYTHON:-python3}" -m pytest -q tests "$@"
