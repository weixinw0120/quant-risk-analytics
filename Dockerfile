# qra test/runtime image.
# Build:  docker build -t qra:dev .
# Test:   docker run --rm qra:dev
# CLI:    docker run --rm qra:dev qra --help

FROM  python:3.13-slim



WORKDIR /app

COPY   src/ src/
COPY pyproject.toml .
COPY README.md .
RUN pip install --no-cache-dir ".[dev]"


COPY tests/ tests

CMD ["pytest","-q"]
