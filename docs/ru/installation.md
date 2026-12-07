# Установка

[English](../installation.md) · **Русский** · [Назад к README](../../README.ru.md) · [Настройка](configuration.md)

Перед установкой аддона и MCP-клиента поставьте FreeCAD и
[uv / uvx](https://docs.astral.sh/uv/guides/tools/). MCP-серверу нужен Python
3.12 или новее.

Компоненты используют отдельные Python-окружения. Аддон работает внутри
FreeCAD на его встроенном Python (это может быть Python 3.11); внешний
MCP-сервер запускается на Python 3.12+, который предоставляет `uv` или
отдельная установка. Не устанавливайте пакет `freecad-mcp` во встроенный
Python FreeCAD.

## Установка аддона

```bash
git clone https://github.com/savichev/mcp-freecad.git
cd mcp-freecad
```

Установите каталог `addon/FreeCADMCP` в каталог аддонов вашей установки
FreeCAD. Итоговый каталог должен называться `Mod/FreeCADMCP`.

### Скрипт-установщик

Из клонированного репозитория `scripts/install_addon.py` устанавливает аддон
в каталог Mod вашей установки FreeCAD:

```bash
python3 scripts/install_addon.py             # симлинк (разработка: правки репозитория применяются после перезапуска)
python3 scripts/install_addon.py --copy      # настоящая копия, очищает __pycache__
python3 scripts/install_addon.py --check     # сверяет версию репозитория с работающим RPC-сервером
```

Цель по умолчанию на Linux — `~/.local/share/FreeCAD/Mod`; для других
платформ или версионированных каталогов передайте один из приведённых ниже
через `--mod-dir`. `--check` читает auth-токен аддона из `--token` или
`FREECAD_MCP_TOKEN`. Если после перезапуска с симлинковой установкой верстак
не появился, переустановите с `--copy`.

### Каталог аддонов

| Платформа / установка | Каталог |
| --- | --- |
| Windows, FreeCAD 1.1 | `%APPDATA%\FreeCAD\v1-1\Mod\` |
| Windows, старые установки без версии | `%APPDATA%\FreeCAD\Mod\` |
| macOS, FreeCAD 1.1 | `~/Library/Application Support/FreeCAD/v1-1/Mod/` |
| macOS, FreeCAD 1.0 | `~/Library/Application Support/FreeCAD/v1-0/Mod/` |
| Linux, Ubuntu | `~/.FreeCAD/Mod/` |
| Linux, Snap | `~/snap/freecad/common/Mod/` |
| Linux, Debian | `~/.local/share/FreeCAD/Mod/` |
| Linux, Arch / CachyOS (FreeCAD 1.1 из `extra/freecad`) | `~/.local/share/FreeCAD/v1-1/Mod/` |
| Linux, Flatpak | `~/.var/app/org.freecad.FreeCAD/data/FreeCAD/v1-1/Mod/` |

Пути зависят от версии FreeCAD и способа поставки. Чтобы найти каталог
пользовательских аддонов работающей установки, откройте в FreeCAD
**View → Panels → Python console** и выполните:

```python
import os
print(os.path.join(FreeCAD.getUserAppDataDir(), "Mod"))
```

На Windows каталог должен содержать `FreeCADMCP\InitGui.py` напрямую, например
`%APPDATA%\FreeCAD\v1-1\Mod\FreeCADMCP\InitGui.py`. Не копируйте весь
репозиторий в `Mod` и не добавляйте лишний уровень каталога `FreeCADMCP`.
Если верстак пропал после перезапуска FreeCAD, откройте **View → Panels →
Report view** и посмотрите ошибки импорта аддона.

### Команды копирования

Выполняйте команды для своей установки из клонированного репозитория.

Ubuntu:

```bash
mkdir -p ~/.FreeCAD/Mod/
cp -r addon/FreeCADMCP ~/.FreeCAD/Mod/
```

Debian:

```bash
mkdir -p ~/.local/share/FreeCAD/Mod/
cp -r addon/FreeCADMCP ~/.local/share/FreeCAD/Mod/
```

Arch / CachyOS, FreeCAD 1.1 из `extra/freecad`:

```bash
mkdir -p ~/.local/share/FreeCAD/v1-1/Mod/
cp -r addon/FreeCADMCP ~/.local/share/FreeCAD/v1-1/Mod/
```

Flatpak:

```bash
mkdir -p ~/.var/app/org.freecad.FreeCAD/data/FreeCAD/v1-1/Mod/
cp -r addon/FreeCADMCP ~/.var/app/org.freecad.FreeCAD/data/FreeCAD/v1-1/Mod/
```

macOS, FreeCAD 1.1:

```bash
mkdir -p ~/Library/Application\ Support/FreeCAD/v1-1/Mod/
cp -r addon/FreeCADMCP ~/Library/Application\ Support/FreeCAD/v1-1/Mod/
```

## Запуск RPC-сервера

После установки аддона перезапустите FreeCAD, затем выберите **MCP Addon** в
списке верстаков.

![MCP Addon в списке верстаков](../../assets/workbench_list.png)

Нажмите **Start RPC Server** на панели инструментов **FreeCAD MCP**.

![Кнопка Start RPC Server на панели инструментов](../../assets/start_rpc_server.png)

Команда показывает результат в строке состояния и Report View. Успешный запуск
включает адрес прослушивания, порт и PID процесса FreeCAD; по умолчанию адрес
— `127.0.0.1:9875`. Ошибки запуска содержат исключение, например «адрес уже
занят». Неудачный запуск освобождает слушатель, чтобы после устранения причины
можно было повторить.

Примеры из smoke-теста на Linux: [успешный запуск](../../assets/rpc-startup-success.png)
и [сообщённая ошибка запуска](../../assets/rpc-startup-error.png).

По умолчанию сервер запускается вручную. См.
[настройку автозапуска](configuration.md#автозапуск-rpc-сервера), чтобы
включить его при последующих запусках.

### Держите аддон и сервер синхронно

Аддон и пакет `freecad-mcp` обновляются отдельно. При первом соединении
MCP-сервер сравнивает свою версию протокола с версией аддона. Если аддон
старше, новее или ещё не умеет сообщать версию, следующий ответ инструмента
начинается с предупреждения о том, какую сторону обновить, а `get_rpc_status`
сообщает об этом в `version_check`. После обновления аддона перезапустите
FreeCAD.

### Проверка соединения на Windows

Проверьте слушающий порт в PowerShell:

```powershell
Test-NetConnection -ComputerName 127.0.0.1 -Port 9875
```

Успешная TCP-проверка показывает лишь то, что что-то слушает порт. Чтобы
убедиться, что это XML-RPC-сервер FreeCAD, выполните из внешнего Python 3.12
в PowerShell или Command Prompt:

```powershell
py -3.12 -c "import socket, xmlrpc.client; socket.setdefaulttimeout(5); s = xmlrpc.client.ServerProxy('http://127.0.0.1:9875'); print(s.ping()); print(s.get_rpc_status())"
```

`ping()` должен напечатать `True`; результат статуса включает состояние
GUI-диспетчера. Если порт закрыт — запустите сервер аддона и посмотрите
Report View. Если порт открыт, но RPC-проверка не проходит — проверьте, не
занимает ли 9875 другой процесс. Для удалённых установок дополнительно
проверьте [настройку разрешённых IP](configuration.md#удалённые-подключения).

Чтобы посмотреть слушатель прямо из Python-консоли FreeCAD:

```python
from rpc_server import rpc_server as bridge
print(bridge.rpc_server_instance.server_address if bridge.rpc_server_instance else "RPC server stopped")
```

## Подключение MCP-клиента

Используйте [конфигурацию Claude Desktop из быстрого старта](../../README.ru.md#2-подключите-claude-desktop),
чтобы запустить опубликованный пакет через `uvx`. Для удалённых установок
FreeCAD см. [удалённые подключения](configuration.md#удалённые-подключения).

### Устранение неполадок запуска клиента на Windows

Сначала убедитесь, что внешний сервер стартует:
`uvx --from git+https://github.com/savichev/mcp-freecad.git freecad-mcp --help`.
MCP-сервер обменивается с клиентом данными через стандартный ввод/вывод.
Порт 9875 — это XML-RPC эндпоинт аддона, поэтому не настраивайте HTTP/SSE
MCP-клиент на подключение напрямую к этому порту.

Некоторые клиенты Windows сообщают `EFTYPE` / `uv_spawn` при запуске
исполняемого файла Python-точки входа.
[Известный обходной путь](https://github.com/neka-nat/freecad-mcp/issues/140)
— запускать его через `cmd`:

```json
["cmd", "/c", "freecad-mcp"]
```

Если `freecad-mcp.exe` не в `PATH` клиента, используйте абсолютный путь и
адаптируйте массив команды под формат конфигурации вашего клиента. Это
обходной путь для конкретного клиента, а не требование для всех клиентов
Windows.

После подключения попросите клиента создать новый документ с небольшим
`Part::Box`. Убедитесь, что ящик появился в FreeCAD, а `list_documents` и
`get_objects` его возвращают. Аддон предоставляет CAD-инструменты; внешний
MCP-клиент по-прежнему отвечает за диалог и цикл вызовов инструментов модели.

### Запуск из исходников

Для разработки установите закреплённое окружение и проверьте CLI из
клонированного репозитория:

```bash
uv sync
uv run freecad-mcp --help
```

Настройте Claude Desktop на ваш checkout. Замените `/path/to/mcp-freecad/`
на его абсолютный путь:

```json
{
  "mcpServers": {
    "freecad": {
      "command": "uv",
      "args": [
        "--directory",
        "/path/to/mcp-freecad/",
        "run",
        "freecad-mcp"
      ]
    }
  }
}
```

После изменения конфигурации перезапустите Claude Desktop. При правке кода
аддона перезапускайте FreeCAD, чтобы изменения подхватились: симлинковая
установка, созданная `scripts/install_addon.py`, указывает прямо на
репозиторий, а установке `--copy` нужен повторный запуск скрипта (или ручная
копия) после каждой правки.

### Обновление версии релиза

`addon/FreeCADMCP/package.xml` — единственный источник версии релиза.
Python-сборка читает его через Hatchling, аддон — копию из собственного
каталога. MCP-сервер сообщает метаданные установленного пакета.

Из корня репозитория обновите версию и дату релиза вместе:

```bash
uv run --no-project python scripts/bump_version.py 0.2.1
uv run --locked python scripts/bump_version.py --check
uv run --locked pytest -q
uv build
```

Первая команда принимает растущие версии `X.Y.Z` и обновляет `package.xml`
и версии релиза/пакета в `server.json`; повторение той же версии оставляет
согласованные файлы без изменений. Замените `0.2.1` следующим номером
релиза. Версионных литералов в `pyproject.toml`, Python-модулях или `uv.lock`
нет: uv учитывает `package.xml` как кэш-вход, поэтому следующий `uv run` или
`uv sync` обновит метаданные установленного пакета.

При установке аддона копируйте весь каталог `addon/FreeCADMCP`, включая
`package.xml`. `PROTOCOL_VERSION` отделён от нумерации релизов; меняйте его
на обеих сторонах при изменении RPC-контракта, как описано в модулях версий.
Протокол 2 использует градусы для сериализованных поворотов, сохраняет типы
свойств JSON и добавляет скриншоты в области документа. Обновляйте оба
компонента вместе; протоколы 1 и 2 сериализуют повороты по-разному.

Протокол 3 добавляет диспетчеризацию по поколению, историю GUI-задач, явные
исходы мутаций и эксклюзивный допуск разделяемого скрипта. Обновляйте сервер
и аддон вместе; перекрывающиеся скрипты теперь получают `SCRIPT_BUSY` вместо
гонки.

Протокол 4 требует строковые идентификаторы задач, квалифицированные
процессом. Ревизии протокола 3 использовали и целые, и строковые ID без
различения их совместимости. Обновляйте оба компонента вместе, чтобы поздние
результаты оставались опрашиваемыми. Считайте ID задач непрозрачными строками
и передавайте их обратно без изменений.