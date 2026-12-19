# Two images from one file:
#   runtime  qra and its runtime dependencies only
#   test     runtime plus the dev tools, tests/ and sql/; CI runs the suite in it (default target)
#
# docker build --target runtime -t qra:runtime .   then   docker run --rm qra:runtime qra --version
# docker build --target test -t qra:test .         then   docker run --rm qra:test

FROM python:3.13-slim AS runtime
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src/ src/
RUN pip install --no-cache-dir .
# CMD, not ENTRYPOINT: Compose and the docs call `qra <command>` explicitly.
CMD ["qra", "--help"]

FROM runtime AS test
RUN pip install --no-cache-dir ".[dev]"
COPY sql/ sql/
COPY tests/ tests/
CMD ["pytest", "-q"]
