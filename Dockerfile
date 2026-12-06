# Runs the Botsket MCP server over stdio, for MCP directories (such as Glama) that build the
# server from source, start it and list its tools. The image starts with an empty index; fill
# it with `botsket crawl data/stores-us.txt`, or use the hosted server at https://botsket.com/mcp.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY pyproject.toml constraints.txt README.md LICENSE ./
COPY botsket ./botsket
COPY data ./data
RUN pip install -c constraints.txt . \
    && useradd --create-home --uid 1000 botsket \
    && mkdir /data \
    && chown botsket /data

USER botsket
ENV BOTSKET_DB=/data/botsket.db
ENTRYPOINT ["botsket"]
CMD ["stdio"]
