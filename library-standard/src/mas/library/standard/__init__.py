"""mas-library-standard-standard — standard MAS plugins: design patterns, skills, memory, observability, LLM, transport, governance."""

from importlib.metadata import version, PackageNotFoundError

try:
    __version__ = version("mas-library-standard-standard")
except PackageNotFoundError:
    __version__ = "0.0.0"
