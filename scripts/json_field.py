#!/usr/bin/env python3
"""Print one dotted field of a JSON file: json_field.py report.json previous.tool_version"""

import json
import sys

value = json.load(open(sys.argv[1]))
for key in sys.argv[2].split("."):
    value = value[int(key)] if isinstance(value, list) else value[key]
print(json.dumps(value) if isinstance(value, (bool, int, float)) else value)
