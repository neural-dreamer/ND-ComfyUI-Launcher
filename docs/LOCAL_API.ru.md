# Локальный REST API 1.18.0

[ND Launcher 1.4.0](../README.ru.md) · [English](LOCAL_API.md) · [Русский](LOCAL_API.ru.md) · [中文](LOCAL_API.zh-CN.md)

<a id="локальный-api-nd-comfyui-launcher--190"></a>
## Первый сеанс

1. Включите API в настройках и создайте клиента для этой сборки. Возьмите порт из окна. Адрес по умолчанию `http://127.0.0.1:17864/api/v1`. Порт 17863 занят расширением браузера. Подключайтесь напрямую без прокси и перенаправлений. Браузерные запросы с Origin отклоняются.
2. Перед отправкой `Authorization: Bearer <key>` проверьте владельца порта. Вызовите `GET /info` и сверьте `api_version`, `build_id` и `instance_id` с ожидаемой целью. Повторите обнаружение после перезапуска. Схема доступна через `GET /openapi.json`. [Локальная копия](openapi.json).
3. Для остальных маршрутов укажите `X-Build-ID` и `X-Instance-ID`. На каждый новый POST нужен `X-Request-ID`, новый UUID из 32 строчных шестнадцатеричных цифр. Для JSON передавайте `Content-Type: application/json`. Обычный лимит 2048 байт, для запуска генерации до 61440 байт. Для опроса или восстановления после потери ответа повторите тот же ID, метод, путь и тело.

<a id="permissions"></a>
<a id="подтверждения-и-звук"></a>
<a id="подтверждения-и-повторы"></a>
<a id="удаление-клиентов-и-очистка-журнала"></a>
<a id="хранение-и-границы"></a>
## Пресеты прав

Дважды нажмите на клиента в «Клиенты и журнал». Выберите пресет, проверьте количество прав и отдельные вкладки. Сохраните форму для применения. Для знакомства выберите базовые права или чтение. Доступны управление ComfyUI, обслуживание с подтверждением, запрос каждого действия, запрет всего и полный доступ. Полный доступ включает удаление пакетов и бэкапов и запуск стороннего кода. Свой пресет сохраните под именем. Новые права, отсутствующие в старых пресетах, запрещены.

При `403 approval_required` у владельца 120 секунд на решение во вкладке «Подтверждения». О запросе сообщает панель или настраиваемый звук. После согласия повторите вызов. При отказе или истечении срока остановитесь. Отзыв клиента аннулирует ключ. Удаление записи и очистка журнала независимы. Очистка сохраняет решения и защиту от повторов.

<a id="чтение-и-диагностика-api-12"></a>
<a id="управление-запуском"></a>
<a id="дополнительные-поля-диагностики"></a>
<a id="прогресс-и-восстановление"></a>
<a id="инвентаризация-файлов-и-зависимости-одного-графа"></a>
<a id="диагностика-корней-с-версии-151"></a>
## Состояния и ошибки

`202` означает принятую операцию. Опросите её примерно через секунду. Проверяйте `state`, `phase`, `reason` и `diagnostics` даже при HTTP 200. Для `partial` читайте `reasons`. `401` означает проблему ключа, `403` решение о доступе, `404` недоступный маршрут или задачу, `409` конфликт. Проверьте `error.code` и `request_id`. Обрыв соединения не отменяет операцию.

## Диагностика управления ComfyUI

В `GET /diagnostics` проверьте события последнего управляемого запуска и остановки. [Процессы, наблюдения и каталог](OPERATIONS.ru.md) · [Обслуживание](SERVICE.ru.md). В REST `POST /generation/result` по умолчанию возвращает весь Base64. Укажите `offset=0` для порций. Автоматическая выдача описания крупного файла действует только в [адаптере MCP](MCP.ru.md#files).

<a id="маршруты-относительно-apiv1"></a>
<a id="routes"></a>
## Маршруты, инструменты и права

Пути указаны относительно `/api/v1`. Последний столбец содержит имена аргументов MCP. Обязательные поля, варианты и пределы смотрите в `tools/list`. В HTTP ID запроса передаётся в заголовке, ID наблюдения — в URL.

| REST | MCP | Право | Аргументы инструмента |
|---|---|---|---|
| GET /backups | launcher_backups | backups.read | offset, limit |
| GET /build | launcher_build | build.read | — |
| POST /catalog/find_models | launcher_find_models | model_files.read | refresh, query, kind, offset, limit, manager, tag, base_model |
| POST /catalog/model_duplicates | launcher_model_duplicates | model_files.read | refresh, query, kind, offset, limit, by, sha256 |
| POST /catalog/model_info | launcher_model_info | model_files.read | refresh, model_id, sha256, manager |
| POST /catalog/template_search | launcher_template_search | workflows.read | offset, limit, query |
| POST /catalog/template_read | launcher_template_read | graph.text | offset, limit, template, version |
| POST /catalog/node_search | launcher_node_search | packages.read | offset, limit, query |
| POST /catalog/node_schema | launcher_node_schema | packages.read | offset, limit, node |
| POST /catalog/editor_status | launcher_editor_status | editor.read | — |
| POST /catalog/workflow_validate | launcher_workflow_validate | graph.read | offset, limit, path, version |
| POST /catalog/model_metadata | launcher_model_metadata | model_files.read | model_id, refresh |
| POST /catalog/model_sources | launcher_model_sources | model_files.read | model_id, refresh |
| POST /catalog/workflow_edit | launcher_workflow_edit | graph.edit | edit |
| POST /catalog/workflow_graph | launcher_workflow_graph | graph.read | offset, limit, version, node, parameters, parameter, path, query, group |
| POST /catalog/editor_graph | launcher_editor_graph | editor.read | offset, limit, version, node, parameters, parameter, query, group |
| POST /catalog/workflow_text | launcher_workflow_text | graph.text | offset, limit, version, node, parameters, parameter, proposed, path, active |
| POST /catalog/workflow_dependencies | launcher_workflow_dependencies | workflows.read | path |
| GET /diagnostics | launcher_diagnostics | diagnostics.read | — |
| GET /downloads | launcher_downloads | downloads.read | offset, limit |
| GET /environment | launcher_environment | environment.read | — |
| POST /generation/cancel | comfyui_cancel | generation.cancel | ticket, stage |
| POST /generation/check | comfyui_check | generation.check | ticket, parameters, prepare |
| POST /generation/choose | comfyui_choose | generation.choose | ticket, index, set_id |
| POST /generation/free | comfyui_free | generation.free | ticket |
| POST /generation/input | comfyui_input | generation.input | ticket, offset, file_id, transfer, role, bytes, sha256, chunk_sha256, base64 |
| POST /generation/result | comfyui_result | generation.result | ticket, stage, index, offset, file_id, transfer, length, link_id |
| POST /generation/run | comfyui_run | generation.run | ticket, graph_sha256, parameters, iteration, previous_sha256, reuse_image |
| POST /generation/status | comfyui_status | generation.status | ticket |
| GET /hardware | launcher_hardware | hardware.read | — |
| GET /info | — | — | — |
| POST /jobs | launcher_observe | monitor.read | samples, interval_ms, request_id |
| GET /jobs/{job_id} | launcher_observation_status | monitor.read | job_id |
| POST /jobs/{job_id}/cancel | launcher_cancel_observation | monitor.cancel | job_id |
| GET /jobs/{job_id}/events | launcher_observation_events | monitor.read | job_id, after_revision |
| GET /models | launcher_models | models.read | offset, limit |
| GET /openapi.json | — | — | — |
| GET /packages | launcher_packages | packages.read | offset, limit, query |
| GET /process | launcher_process | process.read | — |
| GET /profiles | launcher_profiles | profiles.read | — |
| GET /queue | comfyui_queue | queue.read | — |
| GET /runtime | launcher_runtime | runtime.read | — |
| POST /runtime/connect | launcher_connect | runtime.connect | request_id |
| POST /runtime/restart | launcher_restart | runtime.restart | process_id, request_id |
| POST /runtime/start | launcher_start | runtime.start | profile, preview, reserve_vram_mib, request_id |
| POST /runtime/stop | launcher_stop | runtime.stop | process_id, request_id |
| POST /service/backup_compare | launcher_backup_compare | backup.compare | point, other, request_id |
| POST /service/backup_create | launcher_backup_create | backup.create | plan_id, request_id |
| POST /service/backup_delete | launcher_backup_delete | backup.delete | point, plan_id, request_id |
| POST /service/backup_restore | launcher_backup_restore | backup.restore | point, plan_id, request_id |
| POST /service/download_cancel | launcher_download_cancel | download.cancel | download_id, request_id |
| POST /service/download_model | launcher_download_model | download.model | source, repository, kind, revision, file, version_id, file_id, civitai_url, plan_id, request_id |
| POST /service/download_pause | launcher_download_pause | download.pause | download_id, request_id |
| POST /service/download_resume | launcher_download_resume | download.resume | download_id, request_id |
| POST /service/environment_check | launcher_environment_check | environment.check | request_id |
| POST /service/update_check | launcher_update_check | update.check | request_id |
| POST /service/update_plan | launcher_update_plan | update.plan | mode, request_id |
| POST /service/update_apply | launcher_update_apply | update.apply | plan_id, request_id |
| POST /service/node_dependencies | launcher_node_dependencies | node.dependencies | package, plan_id, request_id |
| POST /service/node_disable | launcher_node_disable | node.disable | package, plan_id, request_id |
| POST /service/node_enable | launcher_node_enable | node.enable | package, plan_id, request_id |
| POST /service/node_install | launcher_node_install | node.install | repository, plan_id, request_id |
| POST /service/node_purge | launcher_node_purge | node.purge | slot, plan_id, request_id |
| POST /service/node_reinstall | launcher_node_reinstall | node.reinstall | package, plan_id, request_id |
| POST /service/node_remove | launcher_node_remove | node.remove | package, plan_id, request_id |
| POST /service/node_restore | launcher_node_restore | node.restore | slot, plan_id, request_id |
| POST /service/node_script | launcher_node_script | node.script | package, plan_id, request_id |
| POST /service/node_trash | launcher_node_trash | node.trash | request_id |
| POST /service/node_check | launcher_node_check | node.check | package, request_id |
| POST /service/node_update | launcher_node_update | node.update | package, plan_id, request_id |
| GET /workflows | launcher_find_workflows | workflows.read | offset, limit, query |

## Обмен файлами

Роль совпадает с ID входной ноды. Для начала укажите размер в байтах и SHA-256. Отправляйте до 32768 байт за раз с offset, base64 и chunk_sha256. После обрыва запросите progress и продолжите с next_offset. Finish проверяет общий хеш до установки. Cancel удаляет незавершённую загрузку. После суток простоя она очищается при следующем обращении к хранилищу. Для reuse требуется право чтения и совместимый результат этого задания. Сначала получите результаты по этапу и индексу. Затем запросите список проверенных файлов и читайте по ID. Проверяйте хеш порции и SHA-256 всего файла. Для крупных файлов используйте бинарные диапазоны или разрешённую локальную копию.

- `comfyui_input` · `begin / chunk / progress / finish / cancel / reuse` · `ticket, role, file_id`
- `comfyui_result` · `list / read / link` · `ticket, file_id, offset, length`
- `GET /api/v1/generation/files/{ticket}/{file_id}/{link_id}` · `Authorization` · `X-Build-ID` · `X-Instance-ID` · `Range: bytes=0-262143` · `206` · `X-Chunk-SHA256`

## Доступ к воркфлоу

Для зарегистрированного задания используйте [пример проверки](preview_workflow.mjs). Сначала передайте только ticket и прочтите contract.controls. Добавьте parameters, хотя бы пустой объект, чтобы посмотреть изменения без очереди и расхода запусков. Используйте доступные ключи и ID из каталога. Если доступен, параметр multi_variant переключает один и четыре выхода. В массиве loras укажите по порядку применения name (ID или имя из списка), on (логическое значение), sm и sc (веса). Проверка схемы и файлов не гарантирует совместимость весов и наличие свободной видеопамяти. Для запуска по-прежнему нужны хеш графа и предусмотренные подтверждения.

`comfyui_check({ticket, parameters})` · `POST /api/v1/generation/check`

[Как изучить воркфлоу без запуска](MCP.ru.md) · [read_graph.mjs](read_graph.mjs)

## Запуск копии воркфлоу

Для доверенного клиента выберите «Свободная генерация». У подключённых ранее клиентов права сохранятся. Пресет спрашивает разрешение на запуск сторонних нод. Код нод работает с системными правами ComfyUI. Копирование защищает исходный граф, но не изолирует Python. Для точечных ограничений доступны прежние задания.

Прочитайте граф из каталога или видимой вкладки и выберите поддерживаемую выходную ноду. Для фонового запуска передайте path и version сохранённого графа. Вложенные сабграфы с явными связями и поддерживаемыми параметрами работают без открытой вкладки. При editor_conversion_required откройте граф в редакторе управляемой ComfyUI и прочитайте версию вкладки. В [примере клиента](run_copy.mjs) первый вызов даёт предпросмотр активной ветки. Сверьте изменения, действия и входные файлы. Второй вызов запускает копию. При повторе сохраните ID намерения и тело запроса. Новый ID нужен только для отдельного запуска.

`comfyui_check` → `comfyui_input` → `comfyui_run` → `comfyui_status` → `comfyui_result` → `comfyui_choose`

```json
{"prepare":{"id":"0123456789abcdef0123456789abcdef","path":"Demo.json","version":"0000000000000000000000000000000000000000000000000000000000000000","output":"2","changes":[{"node":"1","parameter":"color","value":2263244}],"wait_for_choice":true}}
```

Временный ID задания действует до 24 часов на одну отправку в том же сеансе лаунчера и сервера. Запишите его до отправки. При обрыве проверьте статус. Выбор фиксирует один из четырёх или меньшего числа результатов без повторной генерации. PreviewImage сохраняется в PNG. Также поддерживаются SaveImage, SaveImageAdvanced (EXR), SaveAudio (FLAC), SaveVideo (MP4) и совместимые превью NDVariantPreviewSelector. При неизвестном типе выхода или неоднозначной связи запуск блокируется.

Замените ID и версию в примере своими. Для редактора замените `path` на `active: true`. Загрузка входа и выбор варианта нужны только по ситуации. Роль файла берите из `references[].node`. Читайте `first` с индекса 1. При `waiting_choice` передайте `set_id` и индекс. Для крупных файлов используйте `transfer=list` и `transfer=read`.

При выдаче доступа к чтению или открытию вкладок лаунчер сам устанавливает или обновляет `ND_Launcher_Editor`. Если ComfyUI уже работает, изменения вступят в силу при следующем запуске из лаунчера. Для файла в формате API модуль не нужен.

## Редактирование без запуска

Пресет «Полный доступ к графам» разрешает создание копий, открытие вкладок и получение локальных ссылок. Перезапись, отмена и исполнение стороннего кода требуют подтверждения. Права подключённых клиентов сохраняются. Оставьте одну видимую вкладку браузера. Для работы с файлами браузер не нужен.

В [примере клиента](edit_workflow.mjs) создаётся граф интерфейса ComfyUI. Для каждого нового действия задайте уникальный ID, а при повторе сохраните все аргументы. По умолчанию создаётся новый файл. Для копии с диска или видимой вкладки нужна версия из инструмента чтения. При явной перезаписи рядом сохраняется исходный файл с расширением .undo. Для отмены передайте ID исходного действия. Если файл после этого менялся, отмена заблокируется. Отмена создания убирает копию из списка JSON. Чтобы вернуться к исходной вкладке, закройте новую обычным способом. Если браузер недоступен, путь к сохранённой копии остаётся действительным. Позже её можно открыть отдельным запросом.

Номера портов и индексы виджетов начинаются с нуля. Для незнакомых типов нод задайте порты и значения виджетов явно. Перед подключением занятого входа отсоедините старую связь. Подграф объединяет выбранные ноды верхнего уровня и сохраняет внешние связи. Изменение связей с точками перенаправления требует ручной проверки. Разбивайте на части запросы свыше 500 операций или 64 000 байт UTF-8. Чтение возвращает нормализованный JSON частями в base64. Сверьте SHA-256 с версией.

REST `POST /api/v1/catalog/workflow_edit` · MCP `launcher_workflow_edit` · `nd_workflows` + `action=workflow_edit`

```json
{"edit":{"id":"0123456789abcdef0123456789abcdef","title":"Example","show":true,"local":true,"operations":[{"op":"add","id":1,"type":"LoadImage","pos":[0,0]},{"op":"note","id":2,"text":"Source"}]}}
```

- `mode` → `preview`, `save`, `open`, `replace`, `undo` + `previous`, `read` + `offset`
- `path` + `version` / `active=true` + `version`
- `op` → `add`, `note`, `move`, `style`, `set`, `connect`, `disconnect`, `remove`, `group`, `subgraph`
- `graph.edit`, `graph.overwrite`, `editor.open`, `graph.local`, `graph.text`, `graph.read`, `editor.read`


## LoRA Manager

Поиск по карточкам LoRA Manager и загрузка с Civitai через менеджер, установленный в управляемой ComfyUI. Фильтры учитывают тег и базовую модель. По ID модели доступны триггеры, миниатюра и ссылки на примеры. Содержимое карточек считайте недоверенным текстом. Локальные карточки читаются и при выключенной ComfyUI.

- `nd_models` → `find_models` · `manager=true` · `kind=loras` · `tag` · `base_model` · `next_offset`
- `nd_models` → `model_info` · `manager=true` · `model_id`
- `nd_download` → `download_model` · `source=lora_manager` · `kind=loras` · `version_id` / `civitai_url` · `file_id` · `preview=true` (MCP)

Укажите ссылку на версию или её ID. При нескольких файлах весов добавьте ID файла. Сначала проверьте план. В REST и полном MCP применяйте ID плана. При опросе сохраняйте ID запроса. Менеджер использует собственные настройки авторизации и размещения. При отказе проверьте настройки Civitai в менеджере. После обрыва сверьте библиотеку. Автоматического перехода на другой загрузчик нет. Hugging Face обслуживает загрузчик лаунчера.

[Пример для выбранной связи MODEL и промпта в новой копии графа](apply_lora.mjs) · `LoraLoaderModelOnly`

Для модели из подпапки передавайте в ноду `loader_name`. Для отображения используйте `path`. Если клиенту разрешено чтение моделей и пакетов, лаунчер сверяет значения известных загрузчиков с работающей управляемой ComfyUI. При выключенном сервере используются системные разделители пути. Файлы остаются на месте.

Перед отправкой лаунчер приводит целые значения входов `FLOAT` к типу с плавающей точкой. Если получена ошибка `ambiguous_owner`, `prompt_id_mismatch` или `prompt_payload_mismatch`, сохраните исходный идентификатор задания и проверьте его состояние в ComfyUI. Не запускайте генерацию повторно.
