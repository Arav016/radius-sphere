"""pytest plugin: swap ProcessPoolExecutor for the in-process executor (dev labeling option)."""
import os
import sys

sys.path.insert(0, os.environ.get("BR_PLUGIN_DIR", "/selector_plugin"))
import inprocess_pool  # noqa: E402

inprocess_pool.install()
