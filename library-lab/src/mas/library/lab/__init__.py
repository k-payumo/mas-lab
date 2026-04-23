"""mas.library.lab package."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("mas-library-lab")
except PackageNotFoundError:
    __version__ = "0.0.0"

from mas.library.lab.plots import execution_chain_graph

__all__ = ["execution_chain_graph"]
