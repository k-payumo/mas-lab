"""Trip-planner tools package."""
# Eager imports removed: the runtime builder loads each tool file independently.
# Concurrent parallel runs caused a sys.modules race condition when __init__
# imported all submodules eagerly. Import directly from submodules instead:
#   from tools.lookup_schedule import LookupScheduleTool
