# Use a lightweight python base
FROM python:3.11-slim

WORKDIR /app

# Install uv for fast dependency management
RUN pip install uv

# Copy the workspace configuration
COPY pyproject.toml .
# Copy the relevant packages
COPY agent-runtime/ agent-runtime/
COPY aether-agent-mas/ aether-agent-mas/
# Copy dependencies if needed (stubbed for now, usually you'd copy the whole needed tree or use a build stage)

# Install the package
# We use --system to install into the container's python environment directly
RUN uv pip install --system -e ./aether-agent-mas

# Set the runner as entrypoint
CMD ["python", "aether-agent-mas/runner.py"]
