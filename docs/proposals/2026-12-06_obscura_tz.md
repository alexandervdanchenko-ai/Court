# CourtMonitor — интеграция Obscura

Техническое задание агенту-разработчику. Версия 1.0, 06.12.2026. Дополнение к генеральному плану оптимизации CourtMonitor 2.1.

## 1. Цель

Снизить RAM, CPU, время мониторинга и количество браузерных процессов без потери функциональности. Не заменять Chromium глобально. Использовать существующий HTTP-клиент для статических страниц, Obscura для подтверждённых динамических сценариев, существующий браузер для остальных. Не обходить CAPTCHA, авторизацию, ограничения доступа и частоты запросов.

Источники: https://github.com/h4ckf0r0day/obscura ; https://github.com/h4ckf0r0day/obscura/releases ; https://github.com/h4ckf0r0day/obscura-benchmark . Проверить актуальность документации, лицензии, Windows-сборок, CLI и CDP на фиксированном коммите. Заявления авторов о производительности не считать результатами CourtMonitor.

## 2. Аудит до изменений

- Зафиксировать актуальные версии, ветки и коммиты обоих проектов.
- Найти HTTP-клиенты, браузеры, WebView, Playwright/Selenium, очереди, парсеры, точки запуска и завершения процессов. Привести ссылки на файлы и строки.
- Определить операции, действительно требующие JavaScript. Измерить исходное потребление ресурсов на Windows.
- Проверить лицензию Obscura и зависимостей, V8, Rust-зависимости, модель песочницы, сетевую и файловую изоляцию.
- Переиспользовать существующие компоненты; не создавать дублирующую архитектуру.

## 3. Архитектура

```text
CourtMonitor → BrowserRouter → HTTP / Obscura / существующий Chromium
                              ↓
                     ResponseValidator
                              ↓
                   существующие парсеры
                              ↓
                     SQLite / GUI / Telegram
```

Предлагаемые модули (адаптировать к репозиторию): `browser/contracts.py`, `router.py`, `validation.py`, `compatibility.py`, `lifecycle.py`, `metrics.py`, `backends/obscura_cli.py`, `backends/obscura_cdp.py`, `tools/benchmark_browsers.py`, `tests/browser/`.

Пилот: публичные карточки дел, движение дела, заседания, ссылки на акты. Отдельно проверить районные, областные, апелляционные, кассационные суды, ВС РФ и КАД. Прямые загрузки документов оставить HTTP-клиенту. ЕСИА, КриптоПро, ЭЦП, подачу документов, КонсультантПлюс и визуальный браузер не менять без отдельной приёмки.

## 4. Подготовка Windows-сборки

Исследовать стандартную сборку и сборку без рендеринга. Пример команды, проверить по Cargo.toml выбранного коммита:

```powershell
git clone https://github.com/h4ckf0r0day/obscura.git
cd obscura
git checkout <PINNED_COMMIT>
cargo build --locked --release -p obscura-cli --bins --no-default-features
```

Не использовать latest в промышленной сборке. Хранить EXE, worker и необходимые DLL в отдельном версионированном каталоге `engines/obscura/<version>/`. Проверять доверенный SHA256 архива и файлов, лицензии, структуру архива, подписи при наличии. Не добавлять глобальный PATH, не распаковывать браузер при каждом запуске. Установка атомарная с откатом.

```powershell
# Пример проверки уже скачанного архива
$actual = (Get-FileHash $Archive -Algorithm SHA256).Hash
if ($actual -ne $TrustedSha256) { throw 'Checksum mismatch' }
# После безопасной распаковки в отдельный каталог:
& "$Destination\obscura.exe" --version
if ($LASTEXITCODE -ne 0) { throw 'Smoke test failed' }
```

## 5. Контракт и маршрутизация

Референсный Python-код; адаптировать к существующей архитектуре и модели Qt/asyncio.

```python
from dataclasses import dataclass
from enum import Enum
from typing import Protocol

class Engine(str, Enum):
    HTTP = 'http'
    OBSCURA = 'obscura'
    CHROMIUM = 'chromium'

class Failure(str, Enum):
    UNSUPPORTED = 'unsupported'
    INCOMPLETE = 'incomplete'
    TIMEOUT = 'timeout'
    NETWORK = 'network'
    ACCESS_DENIED = 'access_denied'
    CAPTCHA = 'captcha'
    RATE_LIMITED = 'rate_limited'
    AUTH_REQUIRED = 'auth_required'
    INTERNAL = 'internal'

class BrowserError(Exception):
    def __init__(self, kind: Failure, message: str):
        super().__init__(message)
        self.kind = kind

@dataclass(frozen=True)
class Request:
    url: str
    source_id: str
    operation: str
    timeout: float = 30
    requires_js: bool = False
    requires_auth: bool = False
    read_only: bool = True

@dataclass(frozen=True)
class Response:
    engine: Engine
    html: str
    elapsed_ms: float
    status_code: int | None = None
    final_url: str | None = None

class Backend(Protocol):
    async def fetch(self, request: Request) -> Response: ...
```

```python
import asyncio

class BrowserRouter:
    def __init__(self, backends, validator, approved, enabled=False):
        self.backends = backends
        self.validator = validator
        self.approved = frozenset(approved)
        self.enabled = enabled

    def candidates(self, req):
        if req.requires_auth or not req.read_only:
            return [Engine.CHROMIUM]
        result = [] if req.requires_js else [Engine.HTTP]
        if self.enabled and (req.source_id, req.operation) in self.approved:
            result.append(Engine.OBSCURA)
        return result + [Engine.CHROMIUM]

    async def fetch(self, req):
        last = None
        async with asyncio.timeout(req.timeout):
            for engine in self.candidates(req):
                backend = self.backends.get(engine)
                if backend is None:
                    continue
                try:
                    response = await backend.fetch(req)
                    self.validator(req, response)  # raises BrowserError on failure
                    return response
                except BrowserError as exc:
                    last = exc
                    if exc.kind not in {Failure.UNSUPPORTED, Failure.INCOMPLETE}:
                        raise
        raise last or BrowserError(Failure.UNSUPPORTED, 'No backend')
```

Fallback разрешён только при подтверждённой технической несовместимости, не при неизвестном статусе доступа. Не повторять операции записи. Сохранять единый дедлайн, включая очередь. Использовать существующие механизмы повторных попыток и rate limits. Python 3.11+ требуется для asyncio.timeout; для более ранних версий адаптировать.

## 6. CLI-адаптер: экспериментальный прототип

Проверить синтаксис CLI по `--help` фиксированной сборки. Не использовать этот прототип в промышленной эксплуатации до реализации изоляции и управления всем деревом процессов.

```python
import asyncio
import time
from pathlib import Path
from urllib.parse import urlsplit

async def read_limited(stream, limit):
    data = bytearray()
    while chunk := await stream.read(65536):
        if len(data) + len(chunk) > limit:
            raise BrowserError(Failure.INTERNAL, 'Output limit exceeded')
        data.extend(chunk)
    return bytes(data)

class ObscuraCLI:
    def __init__(self, executable: Path, allowed_hosts, launcher, concurrency=2):
        self.exe = executable.resolve(strict=True)
        self.hosts = frozenset(allowed_hosts)
        self.launcher = launcher  # adapter: isolated Windows Job Object process
        self.limit = asyncio.Semaphore(concurrency)

    async def fetch(self, req):
        url = urlsplit(req.url)
        if (url.scheme not in {'http', 'https'} or url.hostname not in self.hosts
                or url.username or url.password or req.requires_auth or not req.read_only):
            raise BrowserError(Failure.UNSUPPORTED, 'Request not approved')
        start = time.monotonic()
        async with asyncio.timeout(req.timeout):
            async with self.limit:
                args = [str(self.exe), 'fetch', req.url, '--dump', 'html',
                        '--timeout', str(max(1, int(req.timeout))), '--quiet']
                # launcher must enforce network/file isolation and terminate the entire tree.
                async with self.launcher(args, cwd=self.exe.parent) as proc:
                    async with asyncio.TaskGroup() as group:
                        out = group.create_task(read_limited(proc.stdout, 8*1024*1024))
                        err = group.create_task(read_limited(proc.stderr, 256*1024))
                        code = group.create_task(proc.wait())
                    if code.result() != 0:
                        raise BrowserError(Failure.INTERNAL, 'Obscura failed')
                    html = out.result().decode('utf-8', errors='strict')
                    if not html.strip():
                        raise BrowserError(Failure.INCOMPLETE, 'Empty response')
                    return Response(Engine.OBSCURA, html, (time.monotonic()-start)*1000)
```

`launcher` — обязательный адаптер, который агент должен реализовать или переиспользовать; это не готовая функция. Обработать ExceptionGroup, отмену, ошибки кодировки (включая Windows-1251), метаданные ответа и статус доступа. Не считать неизвестный HTTP-статус равным 200. Не передавать секреты через окружение. Проверять редиректы, DNS, подресурсы и конечные URL; проверка исходного hostname недостаточна. Ограничить очередь до 16 задач на старте.

## 7. Валидация данных

Для каждой пары источник/операция использовать существующие парсеры и отдельный валидатор: номер дела, суд, полнота карточки, движение, заседания, статусы, акты, пагинация. Распознавать CAPTCHA, 401/403/429, формы входа, заглушки и ошибки. Не считать пустой список заседаний доказательством их отсутствия. Невалидный ответ не должен перезаписывать ранее сохранённые сведения. Если CLI не позволяет надёжно определить статус доступа, запретить автоматический fallback для такого ответа.

```json
{
  "schema_version": 1,
  "obscura_enabled": false,
  "approved_operations": [],
  "max_concurrency": 2,
  "max_pending": 16,
  "navigation_timeout_seconds": 30,
  "idle_timeout_seconds": 120
}
```

Список совместимости изначально пуст; привязать к версии движка и версии парсера. Настройки являются стартовыми гипотезами.

## 8. Жизненный цикл и безопасность

Исследовать A: одноразовый CLI (первый пилот); B: пакетный режим; C: CDP с ленивым запуском и завершением после простоя. Не держать два движка постоянно активными. Не блокировать GUI. Не запускать от администратора. Windows Job Objects с JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE, присоединение до возобновления процесса, контроль потомков, лимиты памяти и корректная отмена. Job Object не является песочницей. Проверить отдельную изоляцию недоверенного JS, файлов, сети и пользовательских данных. Не отключать защиту Windows или встроенные ограничения движка. Не использовать stealth/антидетект. Не завершать процессы по имени глобально.

CDP — только после CLI-пилота; локальный интерфейс, аутентификация, изоляция сессий, проверка совместимости команд Playwright, тайм-аут готовности, закрытие сервера после простоя. Если безопасная конфигурация недоступна, отказаться от CDP.

## 9. Сравнительные испытания

Сравнить существующий механизм, стандартный Obscura, сборку без рендеринга и гибридный режим. Измерять всю связку процессов: RSS (с оговоркой о двойном учёте общих страниц), USS, Private Bytes, пиковую и среднюю память, CPU Time, P50/P95, полный цикл мониторинга, сеть, диск, успешность, точность данных, зависшие процессы. Учитывать неудачные попытки и fallback.

30 холодных и повторных запусков; не менее 100 карточек; пакет 100–500 дел; 72 часа непрерывной работы; не менее 20 сценариев ошибок. Основную нагрузку воспроизводить на сохранённых страницах и локальном стенде, не перегружать судебные сайты. Сравнивать одинаковые сценарии, версии, условия и лимиты. Фиксировать сырые результаты.

```python
import time
import statistics

async def benchmark(backend, requests, validator):
    rows = []
    for req in requests:
        start = time.perf_counter()
        error = None
        try:
            response = await backend.fetch(req)
            validator(req, response)
        except Exception as exc:
            error = type(exc).__name__
        rows.append({'ms': (time.perf_counter()-start)*1000, 'error': error})
    times = [r['ms'] for r in rows]
    return {'rows': rows, 'p50_ms': statistics.median(times) if times else None,
            'p95_ms': statistics.quantiles(times, n=100, method='inclusive')[94] if len(times)>=20 else None,
            'successes': sum(r['error'] is None for r in rows)}
```

Дополнить внешним монитором процессов и раздельной статистикой успешных/неуспешных операций. Предварительные цели для браузерной подсистемы: пиковая RAM −50%, RAM в простое −70%, CPU Time −30%, время совместимых страниц −40%. Это гипотезы, не гарантии. Приёмка требует измеримого выигрыша без ухудшения корректности и сроков мониторинга.

## 10. Этапы

1. Аудит (1–2 дня).
2. Подготовка фиксированной сборки (1–2 дня).
3. Изолированный CLI-адаптер (2–3 дня).
4. Матрица совместимости (3–5 дней).
5. Сравнительные замеры (2–3 дня).
6. Маршрутизация и feature flag (2–4 дня).
7. Жизненный цикл (2–3 дня).
8. 72-часовой пилот и регрессии (3–5 дней).
9. Упаковка, настройки и откат (1–2 дня).

Оценка 17–29 рабочих дней, уточнить после аудита. До приёмки основной механизм не менять. GUI: настройки существующего раздела производительности, выбор движка, лимиты, диагностика по требованию; не добавлять постоянный тяжёлый монитор.

## 11. Приёмка и откат

- [ ] Версия, SHA256, лицензии, зависимости и безопасность проверены.
- [ ] Windows без административных прав; проверены обе сборки.
- [ ] Нет утечек процессов, блокировок GUI, неограниченных очередей и памяти.
- [ ] Отмена, тайм-ауты, сетевые ошибки, редиректы, ограничения доступа корректны.
- [ ] Судебные данные совпадают с эталоном; нет потерь уведомлений и документов.
- [ ] ЕСИА, ЭЦП, подача документов и остальные интеграции не нарушены.
- [ ] Есть сравнительные замеры RAM, CPU, скорости и успешности.
- [ ] Пройден 72-часовой тест.
- [ ] Feature flag выключает Obscura без миграции данных; существующий механизм сохранён.
- [ ] Документированы установка, откат, риски и тесты.

При критических уязвимостях, искажении данных, нестабильности или отсутствии измеримой пользы отказаться от промышленного внедрения. Не удалять существующий браузер до доказанной совместимости.

## 12. Поручение агенту

Начни с независимого аудита, затем подготовь экспериментальный стенд. Не считай приведённые прототипы готовым патчем. Исправь недостатки, адаптируй к фактическому стеку, выполняй изменения независимыми коммитами. Предоставь отчёт со ссылками на файлы и строки, матрицу совместимости, обоснование выбора режима, код, тесты, сырые замеры до/после, перечень изменений, инструкции установки и отката, риски и Pull Request. Если HTTP быстрее, оставь HTTP; если Obscura несовместим, оставь существующий браузер. Главный критерий — реальная экономия ресурсов при сохранении надёжности.

## 13. Ограничения документа

Это самостоятельная консолидированная версия предыдущего технического задания, а не проверенный патч. Актуальный исходный код CourtMonitor, полный код Obscura и Windows-совместимость в рамках подготовки файла не проверялись. CLI-флаги, структура каталогов, сроки и лимиты требуют подтверждения. Код не испытан на Windows; адаптер запуска и песочница требуют реализации. Не заявлять о достигнутой экономии до воспроизводимых замеров.
