# Запуск MCP-сервера в Docker

[English](../docker.md) · **Русский** · [Назад к README](../../README.ru.md) · [Настройка](configuration.md)

Если не хочется ставить Python или uv на хост, MCP-сервер можно крутить в
Docker. FreeCAD и аддон по-прежнему работают на хосте; контейнер содержит
только MCP-сервер и его Python-зависимости.

`execute_code_headless` исполняется внутри контейнера и требует FreeCADCmd
там же. В этом образе его нет; используйте нативную установку MCP или
расширьте образ, если инструмент нужен. Файлы, используемые инструментами на
стороне контейнера, тоже должны быть смонтированы в контейнер.

## Готовый образ из GitHub Container Registry

Каждый тег версии публикует в GHCR образ для нескольких архитектур
(`linux/amd64`, `linux/arm64`). Вместо сборки из исходников его можно просто
забрать — образ публичный, вход не нужен:

```bash
docker pull ghcr.io/savichev/mcp-freecad:latest
```

Дальше используйте `ghcr.io/savichev/mcp-freecad:latest` вместо локально
собранного тега `freecad-mcp` во всех командах ниже — либо один раз перетегните
его, чтобы остальное работало без изменений:

```bash
docker tag ghcr.io/savichev/mcp-freecad:latest freecad-mcp
```

Чтобы закрепить конкретный выпуск, берите `ghcr.io/savichev/mcp-freecad:0.5.0`
(или `:0.5` для минорной линейки); `latest` следует за последним выпуском.

## Linux: host-сеть (рекомендуется)

```bash
docker build -t freecad-mcp .
docker run --rm --init --network host freecad-mcp
```

С `--network host` контейнер разделяет loopback вашей машины, поэтому
достигает аддона на `localhost:9875` и отдаёт MCP на `http://localhost:8000/mcp`.
Больше ничего настраивать не нужно: аддон сохраняет настройку по умолчанию
«только loopback», а сервер слушает только `127.0.0.1`, поэтому токен не
требуется. Работает только на Linux; на Docker Desktop (Mac, Windows)
используйте bridge-схему ниже.

Параметры приложения ставятся после имени образа и заменяют аргументы по
умолчанию, поэтому при кастомизации сервиса повторяйте `--transport streamable-http`:

```bash
docker run --rm --init --network host freecad-mcp \
  --transport streamable-http --listen-port 9000
```

Чтобы потребовать токен, экспортируйте `FREECAD_MCP_LISTEN_TOKEN` и передайте
окружение Docker опцией **до** имени образа:

```bash
docker run --rm --init --network host -e FREECAD_MCP_LISTEN_TOKEN freecad-mcp
```

Либо допишите `--transport streamable-http --listen-token <token>` после имени
образа; переменная окружения предпочтительнее — токен не светится в аргументах.

## Запуск FreeCAD GUI по требованию (необязательный лаунчер)

**Зачем это нужно:** в схеме с host-сетью MCP-сервер контейнера достигает
аддона на `localhost:9875` — но только когда FreeCAD GUI уже открыт. Контейнер
не может запускать процессы хоста, поэтому сам он не может открыть FreeCAD.
Лаунчер снимает это ограничение: он живёт на хосте, слушает
`127.0.0.1:9876`, по первому запросу поднимает FreeCAD GUI и проксирует RPC к
аддону, поэтому контейнеризованный сервер работает даже когда FreeCAD закрыт.
GUI работает в собственном `freecad-gui.scope`, поэтому перезапуск лаунчера
никогда не закрывает ваши документы; если GUI жив, но его RPC остановлен
вручную, лаунчер проксирует без перезапуска (снова — без потери документов).

**В паре с автозапуском аддона.** Лаунчер поднимает GUI, но RPC-сервер всё
равно должен слушать. Если включить **Auto-Start Server** (верстак MCP Addon →
меню **FreeCAD MCP**; сохраняется в `freecad_mcp_settings.json`), RPC-сервер
стартует сам, как только GUI, поднятый лаунчером, догрузится — вся цепочка
«запрос → GUI → RPC → прокси» становится полностью автоматической. Без
автозапуска пришлось бы жать **Start RPC Server** после того, как лаунчер
поднимет GUI. См. [настройку](configuration.md#автозапуск-rpc-сервера).

Установите его вместе с аддоном (только Linux):

```bash
python3 scripts/install_addon.py --launcher
```

Лаунчер по умолчанию использует бинарий `freecad`; передайте
`--launcher-bin freecad-daily` (или свой), чтобы записать его как
`LAUNCHER_FREECAD_BIN` в юнит. Дальнейшая настройка — в окружении юнита:
`LAUNCHER_PORT` (9876), `LAUNCHER_RPC_PORT` (9875), `LAUNCHER_STARTUP_TIMEOUT`
(180 с), `LAUNCHER_SCOPE_UNIT` (`freecad-gui`).

Направьте MCP-сервер на лаунчер, а не прямо на аддон, через
`FREECAD_MCP_RPC_PORT=9876`. Самим GUI управляйте через `systemctl --user
status/stop freecad-gui.scope`.

## Подключение MCP-клиента

**Клиенты с поддержкой HTTP-серверов** (Claude Code, Cursor, VS Code и другие).
Для Claude Code:

```bash
claude mcp add --transport http freecad http://localhost:8000/mcp
```

Или в проектном `.mcp.json`; большинство клиентов принимают тот же формат,
хотя имена полей (`type`, `url`, `headers`) слегка различаются — сверьтесь с
документацией клиента:

```json
{
  "mcpServers": {
    "freecad": { "type": "http", "url": "http://localhost:8000/mcp" }
  }
}
```

Держите контейнер запущенным во время работы. Если задан listen-токен, добавьте
заголовок `Authorization: Bearer <token>` (`--header` для `claude mcp add` или
`"headers": { "Authorization": "Bearer ..." }` в JSON).

**Claude Desktop** берёт локальные серверы из `claude_desktop_config.json` как
команды, а не URL, и его поддержка удалённых серверов не рассчитана на
`localhost`. Пусть он сам запускает контейнер по stdio. Это не требует порта,
токена и запущенного контейнера — Claude Desktop поднимает его по требованию:

```json
{
  "mcpServers": {
    "freecad": {
      "command": "docker",
      "args": ["run", "-i", "--rm", "--init", "--network", "host",
               "freecad-mcp", "--transport", "stdio"]
    }
  }
}
```

Используйте `-i`, никогда `-t`: терминал портит поток протокола. Эта форма
работает с любым клиентом, умеющим запускать команды, включая Claude Code
(`claude mcp add freecad -- docker run ...`). При stdio сетевого слушателя
вовсе нет, поэтому это самый безопасный способ запустить контейнер.

FreeCAD может не быть запущен на старте сервера. Каждый вызов инструмента
подключается к аддону в момент вызова, поэтому запускайте FreeCAD и его
RPC-сервер когда угодно.

## Bridge-сеть (Docker Desktop или если избегаете host-сети)

Без host-сети контейнер достигает FreeCAD через `host.docker.internal`, что
требует открыть аддон:

```bash
export FREECAD_MCP_LISTEN_TOKEN="$(openssl rand -hex 32)"
docker run --rm --init \
  --add-host=host.docker.internal:host-gateway \
  -e FREECAD_MCP_LISTEN_TOKEN \
  -p 127.0.0.1:8000:8000 \
  freecad-mcp --transport streamable-http --listen-host 0.0.0.0 \
  --host host.docker.internal
```

- В FreeCAD включите **Remote Connections** в аддоне, перезапустите RPC-сервер
  и добавьте подсеть Docker bridge в **Allowed IPs** (см. `docker network
  inspect bridge`, часто `172.17.0.0/16`). Если у аддона задан токен, передайте
  также `-e FREECAD_MCP_TOKEN`.
- Межсетевой экран хоста может блокировать трафик от Docker bridge к порту
  9875. Если контейнер таймаутится при подключении к FreeCAD — разрешите его
  или используйте host-сеть.
- Контейнер отказывается стартовать без токена, потому что слушает все свои
  интерфейсы. Публикуйте порт как `127.0.0.1:8000:8000`, никогда `8000:8000`.
- Клиенты отправляют `Authorization: Bearer <token>`, как описано выше.
- Если публикуете другой порт хоста (например `127.0.0.1:9000:8000`), передайте
  также `--allowed-host localhost:9000 --allowed-host 127.0.0.1:9000`, чтобы
  HTTP Host-проверка приняла адрес, который использует ваш клиент.

### Запуск без токена

Если клиент не умеет отправлять заголовок Authorization, можно отказаться
добавив `--allow-insecure-remote` и убрав `-e FREECAD_MCP_LISTEN_TOKEN`:

```bash
docker run --rm --init \
  --add-host=host.docker.internal:host-gateway \
  -p 127.0.0.1:8000:8000 \
  freecad-mcp --transport streamable-http --listen-host 0.0.0.0 \
  --host host.docker.internal --allow-insecure-remote
```

> [!WARNING]
> Без токена всё, что дотянется до порта, сможет выполнять произвольный Python
> в вашей сессии FreeCAD через `execute_code`. Делайте так только когда порт
> опубликован на `127.0.0.1`. Публикация как `-p 8000:8000` или
> `-p 0.0.0.0:8000:8000` открывает вашу машину всей сети.

Полный список HTTP-настроек — в [конфигурации](configuration.md#http--sse-транспорты).