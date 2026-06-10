"""MAS Lab REST API — re-export from mas-lab-controller (cisco-eti/mas-lab PR #5).

Run:
    uv run uvicorn api_server:app --reload --port 9000

Or use the integrated controller:
    mas-lab control start
    mas-lab serve
"""
from mas.lab.controller.fastapi_app import app

__all__ = ["app"]
