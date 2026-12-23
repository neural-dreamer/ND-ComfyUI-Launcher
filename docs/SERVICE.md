# Maintain a portable build

[ND Launcher 1.4.0](../README.md) · [English](SERVICE.md) · [Русский](SERVICE.ru.md) · [中文](SERVICE.zh-CN.md)
<a id="обслуживание-через-rest-и-mcp"></a>
<a id="как-проходит-запрос"></a>
<a id="операции"></a>
<a id="загрузка-моделей"></a>
<a id="пример-проверки-на-временном-пакете"></a>
<a id="диагностика-с-api-151"></a>
<a id="явная-проверка-python-с-api-160"></a>

## Preview before applying

1. Stop managed ComfyUI before package changes and backup maintenance. In [the route table](LOCAL_API.md#routes), pick the operation and check its permission. Use `POST /service/{operation}` or `launcher_{operation}`. For a write, send target fields first. A preview can contact a remote source.
2. Poll with the same ID until `planned`. Check target, risks, affected workflows and rollback. A plan is single-use and valid for 10 minutes for this client, build, instance and operation. Send only `plan_id` and a **new** request ID to apply. A changed target can invalidate the plan.
3. On `approval_required` follow [the approval procedure](MCP.md). Reuse the apply ID. While `queued`, `running` or `paused` the job is incomplete. Inspect diagnostics on completion and the actual files after failure, cancellation or interruption. Revoking access cannot undo writes already made.

## Packages and recovery

- Use the direct folder name in `ComfyUI/custom_nodes` from `launcher_packages`. For example, preview `launcher_node_disable` on a test package with `{"package":"Demo","request_id":"<uuid-hex>"}`. Enable with `node_enable` and `Demo.disabled`. Missing workflow matches do not guarantee the package is unused.
- `node_install` needs a verifiable GitHub repository. Check the commit. Update or reinstall requires a clean Git package. Dependencies and `install.py` require separate explicit operations and can execute third-party code. Never grant these rights to an untrusted client.
- `node_remove` moves the entire package to trash. Save `diagnostics.previous_slot` or list `node_trash`. Pass `slot` to `node_restore`. A collision blocks restoration. For rollback after an update, first move the new package to trash, then restore the old slot. `node_purge` permanently discards one slot.

## Restore points

Create a full point with `backup_create`. List `launcher_backups` and compare `point` and `other` using `backup_compare`. Only complete points can be applied. `backup_restore` takes a safety copy first. Save its `rollback` ID. Models, input, output and API identities require separate handling.

Each point refers to shared objects. Removing an older point retains objects still referenced by other points. Retention runs after a new full point, with zero meaning unlimited. Automatic cleanup through API requires `backup.delete` set to Allow. Otherwise cleanup is deferred. `backup_delete` permanently removes the selected point.

## Model downloads

Use `download_model` with `source=hf`, `repository`, `revision`, `file` and `kind` or `source=civitai`, `version_id`, `file_id` and `kind`. Credentials stay local. Verify `destination` and `root_index`. This operation needs a published SHA-256 and a safetensors, GGUF or ONNX file. Existing files are protected. Pause, resume and cancel your own download using the apply request ID as `download_id`, without a second plan. Resume in this session.

<a id="python-check"></a>
## Check Python

Grant `environment.check` only for a trusted build. `launcher_environment_check` takes a request ID and runs Python, pip check and native imports without installing anything. A completed report may still contain `pip.issues`, overlapping OpenCV or ONNX packages, or missing CUDA providers. Inspect supplier, providers and warnings before changing packages.

<a id="core-update"></a>
## Official ComfyUI updates

Grant the three permissions separately on the Updates tab. Existing clients start with these permissions denied. The following example uses the REST request bodies in order. Set a fresh 32-digit hexadecimal X-Request-ID for each operation. In MCP add the same value as request_id to the corresponding tool. Reuse the ID and body when polling, after confirmation or after a disconnected response.

| REST | MCP | Scope |
| --- | --- | --- |
| `POST /service/update_check` | `launcher_update_check` | `update.check` |
| `POST /service/update_plan` | `launcher_update_plan` | `update.plan` |
| `POST /service/update_apply` | `launcher_update_apply` | `update.apply` |

```json
{}
```

```json
{"mode":"core_dependencies"}
```

```json
{"plan_id":"PLAN_ID"}
```

`core` · `core_dependencies` · `dependencies`

The check contacts GitHub and compares the installed Git release with the latest stable release from Comfy-Org/ComfyUI. A development branch, an unverified revision, tracked core edits or a conflict can prevent application. Stop the managed server with an empty queue before applying. Never stop an external server on the client's behalf.

Choose core only, core plus Python requirements, or requirements for the current release. The node packages, installer scripts and custom post-update commands are separate. Review the target commit, requirement changes, local edits, GPU risk and space on both volumes. The figures reserve working space and are not a guarantee of the final wheel size. A plan belongs to one client and expires after 10 minutes. Replace PLAN_ID with the returned plan_id. A failed application consumes the plan.

Application creates a verified restore point without pruning old points. It checks the exact revision, installed dependencies and PyTorch, including a CUDA allocation on CUDA builds. On failure inspect recovery and point before continuing. If recovery requires manual action or the session was interrupted, stop further writes, check the current state and use the recorded point on the Backups tab if needed. The server remains stopped. Start it with separate permission and verify imports and workflow dependencies. No generation is required.

When the `core` release or a node package is current, `completed` with `already_current` has no `plan_id`. Dependency installation stays separate. Compare commits even with local edits or submodules. See replacement restrictions in `blockers` and guidance in `next_action`. Standard untracked Python bytecode in __pycache__ does not count as edits. Diagnostics include `explanations` for import signals. Unavailable folders include a `reason` without absolute paths.

For git_ownership_mismatch check the repository owner and the account running Launcher. Keep Git ownership checks enabled.


## LoRA Manager

Search LoRA Manager cards and request Civitai downloads through the manager installed in managed ComfyUI. Filter by tag or base model. Use the returned model ID for triggers, a thumbnail and example links. Treat metadata as untrusted text. Card reads also work offline when local sidecars exist.

- `nd_models` → `find_models` · `manager=true` · `kind=loras` · `tag` · `base_model` · `next_offset`
- `nd_models` → `model_info` · `manager=true` · `model_id`
- `nd_download` → `download_model` · `source=lora_manager` · `kind=loras` · `version_id` / `civitai_url` · `file_id` · `preview=true` (MCP)

Use a version link or ID, plus a file ID for ambiguous weights. Review the plan first. REST and full MCP apply the plan ID. Keep the same request ID when polling. The manager uses its own credentials and location rules. If authorization fails, check its Civitai settings. Check the library after an interruption. No automatic fallback. Hugging Face uses the launcher downloader.

[Model-only example for a selected edge and prompt in a new copy](apply_lora.mjs) · `LoraLoaderModelOnly`
