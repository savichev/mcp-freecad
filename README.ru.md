# FreeCAD MCP — руководство пользователя

[English](README.md) · **Русский**

Управляйте FreeCAD из Claude Desktop и других MCP-клиентов: создавайте и
редактируйте модели, выполняйте Python-скрипты, проверяйте документы,
запускайте FEM-анализы, стройте чертежи TechDraw, измеряйте детали,
обменивайтесь CAD-файлами и ведите параметрические проекты через таблицы и
выражения. Этот проект основан на
[neka-nat/freecad-mcp](https://github.com/neka-nat/freecad-mcp) (MIT) и
расширяет его протоколом 7: страницы TechDraw и экспорт в DXF/SVG/PDF,
масс-инерционные характеристики с проверкой пересечений, импорт/экспорт
файлов, сохранение/закрытие документов, чтение/запись Spreadsheet и привязка
выражений.

## Как это устроено

У проекта два компонента:

1. **Аддон FreeCAD** (`addon/FreeCADMCP`) — запускается внутри FreeCAD и
   поднимает XML-RPC сервер (по умолчанию `localhost:9875`). Все операции с
   документом выполняются в главном потоке GUI.
2. **MCP-сервер** (`freecad-mcp`) — процесс, который запускает ваш MCP-клиент
   (Claude Desktop, Claude Code и т.п.). Он превращает вызовы инструментов MCP
   в RPC-вызовы к аддону. Соединение устанавлиается при первом вызове
   инструмента, так что FreeCAD может быть ещё не запущен на старте сервера.

Файлы, которые читают и пишет `import_file`/`export_objects`/сохранение
документа, живут на машине, где запущен **FreeCAD**, а не на машине MCP-клиента.

## Быстрый старт

Нужны FreeCAD и [uv / uvx](https://docs.astral.sh/uv/guides/tools/).

> **Предпочитаете Docker?** MCP-сервер также работает как готовый образ для
> нескольких архитектур в GitHub Container Registry — заберите его вместо сборки
> из исходников:
>
> ```bash
> docker pull ghcr.io/savichev/mcp-freecad:latest
> ```
>
> Параметры запуска — в руководстве по Docker [docs/ru/docker.md](docs/ru/docker.md)
> (host-сеть, Claude Desktop через stdio, bridge-сеть).

### 1. Установите и запустите аддон

```bash
git clone https://github.com/savichev/mcp-freecad.git
cd mcp-freecad
python3 scripts/install_addon.py
```

`scripts/install_addon.py` устанавливает `addon/FreeCADMCP` в [каталог аддонов FreeCAD](docs/ru/installation.md#каталог-аддонов)
(по умолчанию — симлинк; на Linux это `~/.local/share/FreeCAD/Mod`). Для настоящей копии
используйте `--copy`, для другого каталога — `--mod-dir`, а `--check` сверит версию
репозитория с работающим сервером. Затем перезапустите FreeCAD, выберите верстак
**MCP Addon** и нажмите **Start RPC Server** на панели инструментов **FreeCAD MCP**.

Платформозависимые команды и скриншоты — в руководстве по установке
[docs/ru/installation.md](docs/ru/installation.md).

### 2. Подключите Claude Desktop

Добавьте запись в `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "freecad": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/savichev/mcp-freecad.git", "freecad-mcp"]
    }
  }
}
```

Форма `--from git+...` устанавливает сервер из этого репозитория. Имя
`freecad-mcp` на PyPI — это пакет апстрима, а не данного форка, поэтому обычный
`uvx freecad-mcp` установил бы чужой код.

Перезапустите Claude Desktop, держите FreeCAD открытым с запущенным RPC-сервером
и попросите модель создать что-нибудь. По умолчанию используется `localhost`.

## Новые возможности (протокол 7)

- **TechDraw**: `create_drawing_page` создаёт лист чертежа с видами, спроецированными
  из существующих объектов; `export_drawing` выгружает лист в DXF (работает и
  headless), SVG или PDF.
- **Измерения**: `get_mass_properties` возвращает объём, площадь, центр масс,
  bounding box, матрицу инерции и флаги валидности; `check_interference` находит
  пересечения объектов попарно.
- **Файлы**: `import_file` (STEP/IGES/BREP/STL/OBJ/3MF/PLY) и `export_objects`
  (STEP/IGES/BREP/STL/OBJ/3MF); `save_document`, `save_document_as`,
  `close_document` — жизненный цикл документа.
- **Параметрика**: `get_spreadsheet`/`set_spreadsheet` — чтение и запись ячеек
  Spreadsheet (значения и формулы `=...`); `set_expression` привязывает свойство
  объекта к выражению FreeCAD (например, к алиасу ячейки таблицы).

Полный список инструментов — в [docs/ru/tools.md](docs/ru/tools.md).

## Инструменты

| Группа | Инструменты |
| --- | --- |
| Документы | `create_document`, `list_documents`, `reload_document`, `save_document`, `save_document_as`, `close_document` |
| Объекты | `create_object`, `edit_object`, `delete_object`, `get_objects`, `get_object` |
| Измерения | `get_mass_properties` |
| Чертежи | `create_drawing_page`, `export_drawing` |
| Файлы | `import_file`, `export_objects` |
| Таблицы и выражения | `get_spreadsheet`, `set_spreadsheet`, `set_expression` |
| Выполнение кода | `execute_code`, `execute_code_async`, `get_async_status`, `execute_code_headless` |
| Библиотека деталей | `insert_part_from_library`, `get_parts_list` |
| FEM | `run_fem_analysis` |
| Диагностика | `get_rpc_status`, `get_view` |

Большинство инструментов, меняющих модель, возвращают скриншот (управляется
параметрами `include_screenshot`/`view_name` или ключом `--only-text-feedback`).

### Пример: чертёж и экспорт в DXF

```json
{
  "doc_name": "MyDocument",
  "page_name": "Outline",
  "template": "A3_Landscape_blank.svg",
  "views": [
    {"object_name": "Box", "direction": {"x": 0, "y": 0, "z": 1}},
    {"object_name": "Box", "direction": {"x": 0, "y": -1, "z": 0}, "scale": 0.5}
  ]
}
```

Затем `export_drawing` с `format: "dxf"` — и на машине FreeCAD появится файл.

### Пример: параметрическая таблица

```json
{
  "doc_name": "MyDocument",
  "sheet_name": "Parameters",
  "cells": {"width": 40, "area": "=width * 10"}
}
```

`set_expression` с `{"obj_name": "Cylinder", "property_path": "Radius",
"expression": "Sheet.width / 2"}` свяжет радиус с алиасом `width` таблицы.

## Настройка

### Автозапуск RPC-сервера

В верстаке **MCP Addon** → меню **FreeCAD MCP** → **Auto-Start Server**.
Настройка хранится в `freecad_mcp_settings.json` и переживает перезапуски.

### Удалённые подключения

По умолчанию аддон слушает только `localhost`. Чтобы управлять FreeCAD с другой
машины: включите **Remote Connections**, задайте **Allowed IPs** (список IP или
подсетей IPv4 через запятую) и перезапустите сервер. MCP-серверу передайте
`--host <адрес>` и токен через `FREECAD_MCP_TOKEN`. Подробности и вариант с SSH-
туннелем — в [docs/ru/configuration.md](docs/ru/configuration.md).

**Важно**: без токена любой, кто дотянется до порта, получит выполнение
произвольного Python в вашем FreeCAD от имени вашего пользователя. Всегда
задавайте токен при удалённом доступе.

### HTTP-транспорты

```bash
freecad-mcp --transport streamable-http   # http://127.0.0.1:8000/mcp
freecad-mcp --transport sse               # устаревший вариант
```

Слушает `127.0.0.1:8000` по умолчанию. Нелокальный адрес требует токен
(`FREECAD_MCP_LISTEN_TOKEN` или `--listen-token`); защита от DNS-rebinding
включена всегда, дополнительные имена — `--allowed-host`.

### Ключи командной строки и переменные окружения

| Ключ | Переменная | Назначение |
| --- | --- | --- |
| `--host` | — | Адрес RPC-сервера FreeCAD (по умолчанию `localhost`) |
| `--rpc-port` | `FREECAD_MCP_RPC_PORT` | Порт RPC-сервера FreeCAD (по умолчанию `9875`) |
| `--auth-token` | `FREECAD_MCP_TOKEN` | Токен аддона (предпочтительнее переменная) |
| `--freecadcmd` | — | Команда headless FreeCAD для `execute_code_headless` |
| `--only-text-feedback` | — | Не возвращать скриншоты |
| `--restricted` | `FREECAD_MCP_RESTRICTED` | Ограниченный режим (см. ниже) |
| `--transport` | — | `stdio` / `streamable-http` / `sse` |
| `--listen-host`, `--listen-port` | — | Адрес HTTP-слушателя |
| `--listen-token` | `FREECAD_MCP_LISTEN_TOKEN` | Bearer-токен HTTP-клиентов |
| `--allowed-host` | — | Дополнительные Host-имена (можно повторять) |
| `--allow-insecure-remote` | `FREECAD_MCP_ALLOW_INSECURE_REMOTE` | Разрешить нелокальный адрес без токена |

## Ограниченный режим (restricted mode)

Отказ от Python/FEM/файлов в пользу типизированных CAD-операций с областью
действия по каталогам проекта. Включается на обеих сторонах
(`--restricted` + `restricted_mode` в настройках аддона). Подробно —
[docs/ru/restricted-mode.md](docs/ru/restricted-mode.md).

В ограниченном режиме доступны создание/редактирование примитивов
(`Part::Box`, `Cylinder`, `Cone`, `Sphere`, `Torus`), измерения, сохранение и
закрытие документов в области действия. Чертежи, импорт/экспорт файлов,
сохранение под новым именем, таблицы и выражения отключены.

## Docker

Контейнер содержит только MCP-сервер; FreeCAD и аддон остаются на хосте.

Готовый многоархитектурный образ публикуется в GitHub Container Registry —
заберите его вместо сборки из исходников:

```bash
docker pull ghcr.io/savichev/mcp-freecad:latest
docker run --rm --init --network host ghcr.io/savichev/mcp-freecad:latest
```

С `--network host` контейнер видит аддон на `localhost:9875` и отдаёт MCP на
`http://localhost:8000/mcp` — без токенов и дополнительной настройки (только
Linux). Вариант со сборкой из клонированного репозитория — `docker build -t
freecad-mcp .`, затем тот же запуск с тегом `freecad-mcp`. Мостовую сеть,
Claude Desktop через stdio и вариант без токенов —
[docs/ru/docker.md](docs/ru/docker.md).

`execute_code_headless` в образе недоступен (внутри нет FreeCADCmd).

## Безопасность

- RPC-аддон по умолчанию слушает только loopback; токен не светится в
  параметрах процесса, если передавать его через `FREECAD_MCP_TOKEN`.
- HTTP-слушатель MCP-сервера по умолчанию loopback; нелокальный адрес требует
  bearer-токена.
- Ограниченный режим сужает RPC-интерфейс, но это **не** песочница ОС: FreeCAD
  и его аддоны сохраняют права пользователя.

## Документация

| Руководство | О чём |
| --- | --- |
| [Установка](docs/ru/installation.md) | Каталог аддонов, установка по платформам |
| [Настройка](docs/ru/configuration.md) | Автозапуск, скриншоты, удалённый доступ, HTTP |
| [Ограниченный режим](docs/ru/restricted-mode.md) | Типизированные CAD-операции и область действия |
| [Docker](docs/ru/docker.md) | Запуск в контейнере |
| [Инструменты](docs/ru/tools.md) | Все инструменты, чертежи, измерения, файлы, таблицы |
| [Пул нод](docs/ru/node-pool.md) | Несколько нод FreeCAD с одного сервера: маршрутизация, бенчмарки, асинхронные задачи |
| [Выполнение кода](docs/ru/execution.md) | Режимы выполнения кода и таймауты |
| [Демо и примеры](docs/ru/examples.md) | Демо и интеграции |

## Лицензия

MIT — см. [LICENSE](LICENSE). Основано на
[neka-nat/freecad-mcp](https://github.com/neka-nat/freecad-mcp).