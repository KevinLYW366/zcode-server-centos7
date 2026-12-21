#!/usr/bin/env python3
"""Print one field of the first element of a JSON array read from stdin, and nothing when the
array is empty: gh pr list --json number | json_first.py number

gh with --jq '.[0].number' prints null for an empty array, which reads like a found item."""

import io
import json
import sys

items = json.load(io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8"))
if items:
    value = items[0][sys.argv[1]]
    print(json.dumps(value) if isinstance(value, (bool, int, float)) else value)
