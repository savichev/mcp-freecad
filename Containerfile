# Только MCP-сервер: FreeCAD и его аддон живут на хосте (или где-то ещё) и
# достаются по XML-RPC, поэтому контейнеру нужны лишь Python-зависимости
# сервера, а не сам FreeCAD.
#
# CMD поднимает streamable-http с параметрами по умолчанию: слушать
# 127.0.0.1:8000 (DEFAULT_LISTEN_HOST/PORT) и ходивать к FreeCAD на
# localhost:9875. В docker-compose.yml сервис работает с network_mode: host —
# там «localhost» это loopback хоста, и аддон достижим без доп. настройки.
# При bridge-сети так не выйдет: аддон слушает только loopback хоста
# (allowed_ips=127.0.0.1), подробности в docs/docker.md.
#
# Токен аддона в образ не зашивается: передаётся переменной окружения
# FREECAD_MCP_TOKEN (в compose — из deploy/freecad.env).

FROM docker.io/library/python:3.12-slim

# Версия берётся hatch-ем из addon/FreeCADMCP/package.xml, поэтому этот файл
# обязан попасть в контекст сборки.
COPY pyproject.toml README.md LICENSE /src/
COPY addon/FreeCADMCP/package.xml /src/addon/FreeCADMCP/package.xml
COPY src /src/src
RUN pip install --no-cache-dir /src && rm -rf /src

# Метка образа: по ней видно, из какого репозитория собран образ, когда
# контейнеров несколько.
LABEL org.opencontainers.image.title="mcp-freecad-server"

RUN useradd --create-home --uid 1000 mcp
USER mcp

EXPOSE 8000
ENTRYPOINT ["freecad-mcp"]
CMD ["--transport", "streamable-http"]