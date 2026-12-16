#!/bin/sh
# Store Policy Book: regenerate the fictional data, rebuild the catalog, run the evaluation and the tests.
# Exits non-zero if the catalog is out of date, a measurable target is not met, or a test fails.
set -e
cd "$(dirname "$0")/../.."
"${PYTHON:-python3}" eval/policybook/gen.py
"${PYTHON:-python3}" -m decisionkit.policybook build
"${PYTHON:-python3}" eval/policybook/run.py
"${PYTHON:-python3}" eval/policybook/run.py --verify
"${PYTHON:-python3}" -m unittest discover -s tests -p 'test_policybook_*.py'
