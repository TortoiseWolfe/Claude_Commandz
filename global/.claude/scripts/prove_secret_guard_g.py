#!/usr/bin/env python3
"""Prove the installed rule G matcher allows a state-cache read and refuses the actual token folder."""
import importlib.util
import os
import sys

here = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("install_secret_guard_g", os.path.join(here, "install_secret_guard_g.py"))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
home = os.path.expanduser("~/.claude")
failure = module.prove(home)
if failure:
    print(f"FAIL {failure}")
    sys.exit(1)
print("PASS state-cache read allowed; mail-token read refused")
