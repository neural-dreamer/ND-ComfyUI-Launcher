# Running and diagnosing ComfyUI

[ND Launcher 1.4.0](../README.md) · [English](OPERATIONS.md) · [Русский](OPERATIONS.ru.md) · [中文](OPERATIONS.zh-CN.md)
<a id="операции-nd-comfyui-launcher"></a>
<a id="управление-сервером-в-l7"></a>
<a id="граница-l3"></a>
<a id="идентификация-и-результат"></a>
<a id="совместимость"></a>
<a id="карта-действий-и-побочных-эффектов"></a>

## Identify the server

1. Read `launcher_build` and `launcher_runtime`. Call `launcher_connect` with a fresh `request_id` to check the configured port. An external server allows inspection only. If a port is occupied, inspect its owner before changing the profile.
2. Choose an ID from `launcher_profiles`. Run `launcher_start`. Overrides apply to this run only. Poll `queued`, `checking`, `starting` or `stopping` with the same ID and arguments. Wait for `ready` before submitting work. Starting ComfyUI loads enabled third-party nodes.
3. Check `comfyui_queue`, including running jobs. For `launcher_stop` or `launcher_restart` use the current 32-character `process_id` from the launcher, never the Windows PID. Only stop an idle managed server. Restart uses the original options. Check for a new process ID or confirm `stopped`. Forced shutdown remains under owner control.

## Observe a process

Send the following JSON to `POST /jobs` with the [REST headers](LOCAL_API.md). For `launcher_observe` add `request_id`. Choose 2–61 samples at 250–5000 ms intervals, up to four active observations per client. For five minutes use 61 samples at 5000 ms.

```json
{"samples":12,"interval_ms":500}
```

Keep `job_id`. Poll `launcher_observation_status` or read `launcher_observation_events`. REST clients can use SSE on `/jobs/{job_id}/events` with Authorization and track revision. Reconnect by job ID. Cancel only your own observation with `launcher_cancel_observation`. This leaves the server running.

## Read a partial report

- Inspect `launcher_diagnostics` and `launcher_process` for launch, ready and shutdown events. Passive `launcher_environment` may lack versions for shared Python libraries. [Active checks](SERVICE.md#python-check) run code and have separate rights.
- Search with `launcher_find_models`, follow `next_offset`, then request `launcher_model_info` by `model_id`. In `launcher_model_duplicates` group by `name` or `size` and confirm by SHA-256. Hashing large files can take time. Inspect `root_issues` and `affects_query` before concluding a model is missing. Use `refresh` if the 30-second cache is stale.
- Pass the exact relative path from `launcher_find_workflows` to `launcher_workflow_dependencies`. Package and model details depend on separate grants. Review paths and disabled packages before installing anything. Restart managed ComfyUI after modifying model roots.
- Disk indicators cover the build and backup stores. Below 50 GiB is low, below 10 GiB is critical. Background checks can be disabled. Downloads still check free space at the destination.
