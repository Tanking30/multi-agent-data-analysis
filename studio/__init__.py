"""Local data analysis workbench."""

import os

# Disable automatic framework telemetry even if a different project enabled tracing.
for _flag in ("LANGCHAIN_TRACING_V2", "LANGSMITH_TRACING", "LANGCHAIN_TRACING"):
    os.environ[_flag] = "false"
