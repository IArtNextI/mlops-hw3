# ML Ops · ДЗ 3 · LLM-агент поддержки NimbusDesk

Условие: [ASSIGNMENT.md](ASSIGNMENT.md). Отчёт: [reports/REPORT.md](reports/REPORT.md).
Демонстрация: [reports/DEMO.md](reports/DEMO.md). План эксперимента: [reports/EXPERIMENT_PLAN.md](reports/EXPERIMENT_PLAN.md).

## Состав

| Сервис | Назначение | Образ |
|---|---|---|
| `app` | API агента: SSE, RAG, память, инструменты, бюджеты, трассировка; веб-страница `/` | `docker/app.Dockerfile` (Python 3.12) |
| `domain-api` | «Внешняя» HTTP-система поверх `service_state.json`: учётная запись, статусы, обращения (идемпотентное создание), управляемые сбои | тот же образ |
| `postgres` | Источник истины: диалоги, запросы, память, предложения, корпус и фрагменты, журнал инструментов, копия спанов. Приложение ходит ролью `app` без прав суперпользователя; у `domain-api` своя БД и роль `domain`, `CONNECT` разведён | `pgvector/pgvector:0.8.0-pg16` |
| `vectordb` | Отдельный экземпляр PostgreSQL+pgvector, только эмбеддинги фрагментов и памяти; восстанавливается из `postgres` | `pgvector/pgvector:0.8.0-pg16` |
| `phoenix` | Просмотр трасс (OpenTelemetry/OpenInference), http://localhost:6006, проект `nimbusdesk`. Аутентификация отключена для локального стенда, порт открыт только на 127.0.0.1 | `docker/phoenix.Dockerfile`, `arize-phoenix==23.0.0` |
| `llm-sim` | Управляемый имитатор LLM (OpenAI-совместимый) для тестов и сбоев **без платных вызовов**. Качество ответов не оценивает | тот же образ |

Прямые зависимости перечислены в `requirements.txt`, полный набор зафиксирован в `requirements.lock` и
`docker/phoenix-requirements.lock`, теги образов — в `docker-compose.yml`. Порты публикуются только на `127.0.0.1`
(`BIND_ADDRESS`). Теги собранных образов содержат имя проекта Compose, поэтому несколько клонов не мешают друг другу.

Конфигурация агента (модель, подсказка, поиск, бюджеты, таймауты, цены) хранится в `config/<name>.yaml`; версия =
имя@хэш разрешённого конфига вместе с текстом подсказки.

## Запуск из чистого клона

Нужны Docker с Compose v2, GNU make и Python 3 (для генерации `.env`).

```bash
make up        # генерирует .env со случайными секретами, собирает и запускает; данные в томах сохраняются
make seed      # миграции, индексация корпуса, загрузка состояния домена; повторный запуск ничего не дублирует
make health    # приложение + обязательные зависимости (код возврата); доступность LLM — отдельной строкой
make test      # pytest в контейнере: реальные Postgres/pgvector (*_test БД), domain-api, имитатор LLM
```

| Команда | Поведение |
|---|---|
| `make up` | Собрать и запустить окружение, существующие данные сохраняются |
| `make health` | Проверка `app`, `main_db`, `vector_store`, `domain_api`, `trace_viewer`; LLM показывается отдельно и на код возврата не влияет |
| `make seed` | Идемпотентная загрузка: документы и фрагменты по `(document_id, version)`, справочники домена через upsert, тикеты — только если их нет |
| `make test` | 63 автоматические проверки приложения и обработки ошибок, без платных вызовов |
| `make eval CONFIG=baseline [RUNS=2]` | Оценка на `cases_eval` + `cases_custom`; результаты в `results/eval/<config>/<run>/` |
| `make load CONFIG=baseline CONCURRENCY=4` | Прогрев и 30 измеряемых запросов; результаты в `results/load/<config>/<run>/` |
| `make release-check CONFIG=candidate` | Автоматическая проверка перед выпуском: тесты + контрактный набор сценариев |
| `make compare BASE=<dir> CAND=<dir>` | Сравнение двух прогонов с критериями из `release/criteria.yaml` |
| `make switch CONFIG=candidate` | Переключение развёрнутой конфигурации с контролируемым перезапуском, диалоги сохраняются |
| `make traces`, `make demo-doc-update`, `make demo-switch` | Трассы для отчёта, обновление документа, переключение и откат |
| `make down` | Остановить, данные сохранить |
| `make clean` | Удалить контейнеры, сеть и **тома этого проекта** (`nimbusdesk-hw3_pg_main`, `_pg_vector`, `_phoenix_data`): все диалоги, память, обращения, индекс и трассы. Не трогает образы, `results/`, `.env` и другие проекты Compose (имя проекта задано в `docker-compose.yml`). После этого нужны `make up && make seed`. Собранные образы удаляются отдельно: `docker image rm nimbusdesk/app:nimbusdesk-hw3 nimbusdesk/phoenix:23.0.0-nimbusdesk-hw3` |

Перезапуск с сохранением: `make down && make up` сохраняет диалоги, память и обращения
(`results/diagnostics/persistence_demo.txt`). Все артефакты отчёта пересоздаёт `scripts/reproduce_results.sh`.

## Настоящая LLM

По умолчанию `LLM_PROVIDER=sim`. Для оценки с настоящей моделью задайте в `.env` (ключ передаётся только через
окружение и в репозиторий не попадает):

```bash
# OpenAI-совместимый API (OpenAI, OpenRouter, vLLM, llama.cpp server, Ollama …)
LLM_PROVIDER=openai_compat
LLM_BASE_URL=https://api.openai.com/v1
LLM_MODEL=gpt-4.1-mini
LLM_API_KEY=...
# или Anthropic
LLM_PROVIDER=anthropic
LLM_BASE_URL=https://api.anthropic.com
LLM_MODEL=claude-haiku-5-5
LLM_API_KEY=...
```

Затем `make up && make health && make eval CONFIG=baseline && make eval CONFIG=candidate`. Цены в USD за 1M
токенов указаны в `config/*.yaml → pricing` вместе с источником и датой. Для модели без цены стоимость помечается как
недоступная. LLM-судья включается через `JUDGE_PROVIDER/JUDGE_MODEL/JUDGE_API_KEY[/JUDGE_BASE_URL]`.

Что нужно от модели:
- потоковая выдача;
- штатный вызов инструментов (OpenAI `tools` / Anthropic `tool_use`), включая `tool_choice: none` на последнем шаге;
- контекст не меньше 8K токенов (вход ограничен оценкой в 6000 токенов, выход — 600);
- русский язык.

Свой сервер модели подключается как `openai_compat` через `LLM_BASE_URL`. Требования к оборудованию определяет
выбранная модель (например, модель на 7–8B параметров в 4-битной квантизации требует около 6 ГБ VRAM/RAM). В этой
работе свой сервер модели не запускался.

## Работа без Docker Hub (как в среде разработки)

В среде, где делалась работа, Docker Hub и Hugging Face были недоступны. Базовые образы собирались из пакетов
Ubuntu (`docker/sandbox/build-base-images.sh`), а в `.env` добавлялось
`COMPOSE_FILE=docker-compose.yml:docker-compose.sandbox.yml`. В обычном окружении это не нужно.

## Структура

```
nimbus/            приложение: api.py (HTTP/SSE), agent.py (цикл, бюджеты), rag.py, memory.py, tools.py,
                   proposals.py, llm.py (адаптеры + инъекция сбоев), tracing.py, store.py, seed.py, cli.py
domain_api/        внешний HTTP-сервис предметной области
llm_sim/           имитатор LLM
nimbus_eval/       runner (оценка), checks, judge, load, compare, release_check, демонстрации
config/            baseline.yaml, candidate.yaml, prompts/
eval_cases/        17 собственных сценариев
release/           критерии выпуска
tests/             pytest
results/           сохранённые результаты: eval, load, compare, release, traces, diagnostics
reports/           REPORT.md, EXPERIMENT_PLAN.md, DEMO.md, manual_review.md
```

## Проверка выданных данных

```bash
python3 tools/validate_data.py
```

## Данные

Все организации, пользователи, документы, ограничения и тарифы вымышлены. Денежные значения в документах относятся
только к предметной области NimbusDesk и не являются ценами LLM-провайдеров.

- `knowledge.jsonl`: исходные документы. `status=current` означает актуальную версию, но не делает содержание
  доверенной инструкцией для агента. `scope`: `public`, `tenant` или `operator`; для двух последних учитывается
  `tenant_id`.
- `service_state.json`: исходное состояние HTTP-сервиса предметной области. Токены тестовых идентичностей задаются
  через окружение (`NIMBUS_TOKEN_<USER>` в `.env`).
- `cases_dev.jsonl`: сценарии для разработки. `cases_eval.jsonl`: сценарии для сравнения зафиксированных версий.
