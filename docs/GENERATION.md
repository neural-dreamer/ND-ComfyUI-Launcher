# Workflows and generation

[ND Launcher 1.4.0](../README.md) · [English](GENERATION.md) · [Русский](GENERATION.ru.md) · [中文](GENERATION.zh-CN.md)

For recurring tasks, register a workflow and select the parameters the client can change. For a one-off run, a client with separate permission can check a temporary copy, select an output and run it without registration. Inspect the contract before submitting. Reuse the same intent ID on retries. Running custom code needs a separate permission.

To edit without generating, use `workflow_edit`. Save a new JSON by default or open a separate tab with the editor module. Overwriting an existing file requires explicit permission. See [editing](edit_workflow.mjs) and [temporary runs](run_copy.mjs).

<a id="воркфлоу-и-генерация"></a>
<a id="действия-владельца"></a>
<a id="режимы"></a>
## Register a task

API generation requires ComfyUI 0.48.0 or later. Development and local builds are supported when their API is compatible. Tested with ComfyUI 0.48.0 and 0.49.3.

For RC, dev, nightly and Git builds, the launcher checks the base version when available. If the server reports a label such as `master` without a version number, the launcher checks the queue via `GET /prompt` before validating the workflow. If this check fails, the job is not submitted. Both update buttons still finish on the stable channel. The launcher checks the node schemas on the running server. If the server cannot cancel a specific job, the launcher keeps monitoring it and leaves the rest of the queue alone.

1. Start portable ComfyUI from this launcher on 127.0.0.1 with LAN disabled. Open Clients and activity, double-click the client and grant only the necessary workflow permissions. Select the client and open Workflows and generation. Choose Add from catalog… and select a reviewed JSON.
2. Choose whether to confirm each action, generate with owner selection, or let the client choose a preview. The client cannot override Deny or Ask. Enter positive whole numbers for hours and runs. The defaults are 24 hours and one run. Select Unlimited independently for either field or both. Up to 32 assignments can be active per client and build. Revocation removes access and local task cache. ComfyUI input and output remain.

For a built-in test, open Build diagnostics → Test assignments, choose the client, test and mode, then register. This creates a 24-hour ticket without starting generation. Existing assignments remain in the client list.

A `null` value for `expires` means no expiry. For `budget` and `remaining` it means unlimited runs. The `used` field counts reservations. Client permissions, approvals and previous result verification still apply. Revoke persistent assignments to release their cache. Monitor free disk space.

<a id="шаблоны"></a>
## Templates

Each template grants one run. For reference and variants select one 512 × 512 PNG up to 4 MiB. Variants also allows one final upscale using the verified RealESRGAN ×2 weights. Weights are separate.

| JSON | Input | Parameter | Output |
|---|---|---|---|
| [solid](../examples/automation/solid.json) | — | color 0–16777215 | PNG 128 × 128 |
| [reference](../examples/automation/reference.json) | PNG | colors 4–128 | PNG 256 × 256 |
| [variants](../examples/automation/variants.json) | PNG | seed 0–2147483644 | 4 × PNG 224 × 224 → PNG 448 × 448 |
| [media](../examples/automation/media.json) | WAV | seed 0–2147483644 | MP4 + FLAC 1 s |

`ComfyUI/models/upscale_models/RealESRGAN_x2.pth` · SHA-256 `c830d067d54fc767b9543a8432f36d91bc2de313584e8bbfe4ac26a47339e899`

<a id="пользовательские-воркфлоу"></a>
<a id="границы-совместимости"></a>
## User workflows

Place trusted files under `ComfyUI/user/default/workflows`. Check the graph, output nodes, permitted models, SHA-256 and **all** controls. ND UI marks direct bindings. For simple workflows this indicator does not change permissions. Review [ND UI](../examples/automation/reference.workflow.json) as an example. Re-register changed graphs and restart ComfyUI after editing model paths.

- For simple workflows use API export or UI 0.4 up to 4 MiB, at most 32 supported executable nodes, 1–4 outputs and up to eight reference inputs. Avoid cycles and unused branches. Supported nested inputs and repeated names have distinct parameter keys. Set the run limit and explicitly decide who approves continuation.
- Use only parameters returned by `contract.controls`. Direct positive and negative text fields accept up to 4096 characters each. Dimensions 64–4096 in steps of 8, or 16 for EmptyFlux2LatentImage. Upscale input up to 2048 per side.

<a id="вызовы"></a>
<a id="лимиты-и-локальная-история"></a>
## Client sequence

1. List owned tasks using `comfyui_check({})`, then pass `ticket` to check readiness, controls and remaining budget. Use `comfyui_input` to upload the fixed reference or tone when required. Never submit a local path.
2. Call `comfyui_run` with ticket, graph_sha256 from the contract, parameters and iteration 1 for a user graph. Poll `comfyui_status` until finished or verified. Reservation consumes budget even after a lost reply. For unconfirmed, inspect the same ticket. Never submit a replacement automatically.
3. Read `comfyui_result` with stage first and index starting at 1. For media, 1 is MP4 and 2 is FLAC. [Read chunks and verify SHA-256](MCP.md#files). For variants use `comfyui_choose` with set_id and index 1–4 when delegated. Otherwise wait for owner_choice. Read the final stage after upscale.
4. For another user run send iteration 2 and `previous_sha256` from the previous verified file. Set all overrides against the original graph. `reuse_image=true` reuses the previous PNG where supported. Use roundN from the second run onward, for example round9 or round10. `comfyui_cancel` only targets your own task. `comfyui_free` affects shared model memory, so check the queue first.

## Reading dependency reports

`launcher_workflow_dependencies` reports the role of each file separately from its availability. Check `summary.active_models` for files on the current path and `summary.profile_models` for files checked at registration. A disabled branch may still be required by a fixed profile. A note alone never selects a download. Unknown switches need review. Each reason identifies the node, input and origin. A registered class can still differ in version.

## Choosing a source and checking an assignment again

The installer preselects missing active files with a single direct loader link. “All missing” selects eligible files and skips duplicate URLs. “Active only” selects the current branch. Alternatives, notes and other branches are available for manual selection. Double-click a row or use “Source and folder…” to check links, file name and destination. For a model page, choose the file on the site and supply a direct link. Replacing an existing file requires an explicit folder, permission to replace and confirmation of the destination.

“Queue selected files” works independently of JSON and node installation. After confirmation the normal queue can start downloading immediately unless paused. Rows already sent are excluded from subsequent installation in this dialog.

The launcher validates selected model names, inputs and outputs. For `schema_changed_legacy`, start ComfyUI from the launcher, open the client's workflow and generation dialog, select the older assignment and click “Check schema”. Verify the node sources before accepting the current schema. This owner action preserves ID, expiration, history, budget and permitted parameters. If the graph itself changed or a parameter is incompatible, inspect the indicated node. Checking does not submit a generation.

## Server status during an assignment check

The workflow and generation dialog shows the ComfyUI server status below the assignment list. If the server is stopped, click “Start ComfyUI”. The launcher uses the current profile and keeps the dialog open. Wait for “Ready”. The launcher never takes over an unrelated process or accepts the schema automatically.

Select the assignment. For a legacy schema, click “Check schema” and confirm the review if you trust the installed nodes. Checking does not consume a run. The button is unavailable during startup and shutdown. If the port is busy, check the running instances or choose another port. If the server changes during confirmation, wait for it to be ready and try again. Expand the warning details to view the technical code.

## File exchange

The launch tab sets the browser upload limit in MiB. Clear the checkbox for the ComfyUI default. A previous checked setting keeps 999 MiB. Restart to apply. For local catalog tasks, API settings control the file, task and cache quotas separately. Defaults are 2 / 8 / 32 GiB. Long video uses 16 / 32 / 64 GiB. Allow extra disk space for the original, working clips and the input or output copy. The launcher reserves 512 MiB free. To resolve quota errors, increase the relevant limit or remove unneeded assignments.

Choose a fixed file per input or explicitly allow client references. Supported inputs are single-frame PNG (up to 8192 per side for simple pass-through), PCM16 WAV (mono or stereo, 8–96 kHz, up to one hour) and MP4 for LoadVideo. Outputs include PNG, OpenEXR, FLAC and MP4. A long movie can use a separate JPEG contact sheet. Image-batch limits still apply. Add other files such as GLB or all glTF and OBJ sidecars using Add files on the assignment. Share trusted files only. Raw transfer preserves the bytes and grants no new graph nodes. Unknown formats have no automatic preview.

Links require a separate choice at registration. API links require authorization on every request and expire after ten minutes. Sharing local paths also reveals the cached file location to that client. Anyone with filesystem access may keep a copy. Revoking the task ends API access and clears its cache. Original ComfyUI files stay in place.

## Workflow access

Choose Allow for API on the Workflows page. Select the clients, then use a preset or search by node or parameter. Review the selection and save. Each client has a separate grant. Custom bounds are off by default. Schema and file checks still apply. Full parameter access selects every supported parameter, including those hidden by a search. Model file access is separate. After a manual edit you will see Custom selection. Use Save preset to reuse your selection, bounds and model choices. Expiry and run limits belong to each task. Existing grants stay intact. Expand Models, LoRAs and SHA-256 or Nodes and SHA-256 to review details. Pause, renew or revoke access in the task list. Expiry, total runs and daily runs are independent. The day changes at 00:00 UTC. Four variants use one run.

The UI shows MB and GB. Values still use 1024-based units, so existing settings keep their byte counts.

For a registered assignment use the [preview example](preview_workflow.mjs). Send the ticket first to read contract.controls. Include parameters (even an empty object) to preview changes without queueing or consuming a run. Use only offered keys and catalog IDs. When supported, multi_variant selects one or four outputs. Each element of loras contains name (catalog ID or offered name), on (boolean), sm and sc (weights), in application order. A schema and file check cannot guarantee model compatibility or sufficient VRAM. A run still requires the graph hash and applicable approvals.

`comfyui_check({ticket, parameters})` · `POST /api/v1/generation/check`

## Run a workflow copy

Choose **Free generation** for a trusted client. Existing clients keep their permissions. The preset requests confirmation for third-party code, which runs with ComfyUI's OS privileges. Graph isolation protects the source document. It does not isolate Python. Registered jobs remain available for restricted controls.

Read the saved graph or visible editor tab and pick a supported output node. Use path and version to run a saved graph in the background, including nested subgraphs with supported widgets and explicit connections. No tab is required. Set output=auto in prepare for one active output. If several match, choose an ID from diagnostic.outputs. For a saved file, auto_editor=true permits opening a separate copy when conversion is needed. Grant graph read, edit and text access and editor open and read permissions. Keep the copy active until submission. Use the [client example](run_copy.mjs). The first call previews the active branch. Inspect effects, changes and file roles. The second call submits once. The same intent ID must always have the same body. Use a fresh ID for a deliberate new run only.

`comfyui_check` → `comfyui_input` → `comfyui_run` → `comfyui_status` → `comfyui_result` → `comfyui_choose`

```json
{"prepare":{"id":"0123456789abcdef0123456789abcdef","path":"Demo.json","version":"0000000000000000000000000000000000000000000000000000000000000000","output":"2","changes":[{"node":"1","parameter":"color","value":2263244}],"wait_for_choice":true}}
```

Each temporary ticket covers one submission for up to 24 hours. Submit in the same launcher and managed server session. Keep the ticket before sending. If disconnected, poll status. A choice records the selected result from up to four files without submitting again. PreviewImage is saved as PNG. Other supported sinks include SaveImage, SaveImageAdvanced (EXR), SaveAudio (FLAC), SaveVideo (MP4) and compatible NDVariantPreviewSelector previews. Unknown output types and ambiguous links are rejected.

Replace the example IDs and version with real values. For the editor replace `path` with `active: true`. Inputs and selection are optional. Use `references[].node` as the upload role. Read `first` starting at index 1. For `waiting_choice` send `set_id` and index. Use `transfer=list` and `transfer=read` for large files.

The launcher installs or updates `ND_Launcher_Editor` automatically for clients allowed to read or open tabs. If ComfyUI is running, the change takes effect on the next launch from the launcher. Files in API format do not require the editor.

When a model is in a subfolder, use `loader_name` in its node and `path` for display. The editor adapter checks known loader widgets against the managed server when model and package reads are allowed. If the server is offline, the launcher uses native path separators. No files are moved.

The launcher converts integer literals on `FLOAT` inputs before submission so the recorded graph matches the request. If you see `ambiguous_owner`, `prompt_id_mismatch` or `prompt_payload_mismatch`, keep the original ticket and check the run in ComfyUI. Do not submit it again.

### Video via MCP

Select the video output in `prepare.output`. After the run, call `comfyui_result` with `transfer=list`. Check the output node and `file_id` before downloading the verified MP4.
