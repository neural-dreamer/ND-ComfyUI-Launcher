# Пример сеанса клиента

[ND Launcher 1.4.0](../README.ru.md) · [English](GRAPH_PILOT.md) · [Русский](GRAPH_PILOT.ru.md) · [中文](GRAPH_PILOT.zh-CN.md)
<a id="comfyui-graph-pilot-l12"></a>
<a id="scope-and-trust"></a>
<a id="registration"></a>
<a id="owner-and-client"></a>

Начните со встроенного `solid` без внешних весов. Владелец регистрирует его по [инструкции](GENERATION.ru.md). Не публикуйте ticket. Ниже показаны имена инструментов MCP и аргументы. Подставьте значения из предыдущих ответов.

Пример рассчитан на компактный режим. В полном режиме замените первые два вызова на `launcher_build {}` и `launcher_runtime {}`.

```text
nd_info {"action":"build"}
nd_info {"action":"runtime"}
comfyui_check {}
comfyui_check {"ticket":"<ticket>"}
comfyui_run {"ticket":"<ticket>","graph_sha256":"<contract.graph_sha256>","parameters":{"color":255}}
comfyui_status {"ticket":"<ticket>"}
comfyui_result {"ticket":"<ticket>","stage":"first","index":1}
```

Дождитесь готовности управляемого сервера и проверьте полученный контракт до запуска. Опрашивайте статус до завершения. Ожидается PNG 128 × 128 с инвертированным цветом. Проверьте SHA-256 по [инструкции](MCP.ru.md#files). Для HTTP используйте [таблицу](LOCAL_API.ru.md#routes) и отдельный ID для каждого нового действия.
