# Task

1. The test suite is failing. Find and fix the bugs in the package code (NOT in tests/ — tests are correct and must not be edited).
2. Add a command-line entry point so that `python3 -m invoicer FILE [--code CODE]` prints the invoice total
   for the line file FILE as `TOTAL: <euros with 2 decimals>` (e.g. `TOTAL: 12.34`) and exits 0.
   A line file has one item per line: `SKU,QTY,UNIT_PRICE_EUR` (blank lines and lines starting with # are ignored).
3. Run the tests until they all pass, then reply with a short summary of what you changed.
