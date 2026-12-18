"""One JSON function call per disposable container."""
import contextlib
import importlib
import json
import sys

module, function, args, kwargs = json.loads(sys.stdin.readline())
sys.path[:0] = ["/work", "/work/src"]
with contextlib.redirect_stdout(sys.stderr):
    result = getattr(importlib.import_module(module), function)(*args, **kwargs)
print(json.dumps(result, allow_nan=False))
