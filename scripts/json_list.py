#!/usr/bin/env python3
"""Print one field of every element of a JSON array read from stdin, one per line, and nothing
when the array is empty: gh issue list --json title | json_list.py title

Like json_first.py, this keeps jq filters out of the workflows."""

import io
import json
import sys

items = json.load(io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8"))
for item in items:
    value = item[sys.argv[1]]
    print(json.dumps(value) if isinstance(value, (bool, int, float)) else value)
