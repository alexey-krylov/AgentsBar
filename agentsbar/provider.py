"""JSON transport for bundled providers. External providers may use any runtime."""

import json
import sys


def run(scan, lookup, act):
    request = json.load(sys.stdin)
    try:
        handler = {"scan": scan, "lookup": lookup, "act": act}[request["op"]]
        response = handler(request)
        json.dump(response, sys.stdout, allow_nan=False)
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0
