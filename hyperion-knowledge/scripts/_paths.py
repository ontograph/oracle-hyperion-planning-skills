"""Import once at the top of a module: puts the connection manager and the Hyperion API clients on sys.path."""
import os
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
SKILLS = os.path.dirname(os.path.dirname(HERE))                                    # <_wrk>/skills
sys.path.insert(0, os.path.join(SKILLS, "hyperion-connections", "scripts"))
import hyperion_conn                                                               # noqa: E402

API = hyperion_conn.API
if API not in sys.path:
    sys.path.insert(0, API)
