# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared, closed REST/stdio vocabulary. A preview never runs the action."""
import re

ID = dict(type="string", pattern="^[0-9a-f]{32}$")
POINT = dict(type="string", pattern="^[0-9]{8}-[0-9]{6}-[0-9a-f]{6}$")
NAME = dict(type="string", minLength=1, maxLength=180, pattern=r"^[\w][\w .()+@-]*$")
REPO = dict(type="string", maxLength=180, pattern=r"^[a-zA-Z0-9_][-a-zA-Z0-9_.]*/[a-zA-Z0-9_][-a-zA-Z0-9_.]*$")
NUM = dict(type="integer", minimum=1, maximum=9007199254740991)
KINDS = ["loras", "checkpoints", "vae", "embeddings", "controlnet", "diffusion_models", "unet",
         "text_encoders", "clip", "clip_vision", "upscale_models", "style_models", "hypernetworks"]
LABELS = {
    "node_install":"Установка из GitHub", "node_update":"Обновление пакета",
    "node_reinstall":"Переустановка", "node_dependencies":"Установка requirements.txt",
    "node_script":"Выполнение install.py", "node_enable":"Включение пакета",
    "node_disable":"Отключение пакета", "node_remove":"Перенос в корзину",
    "node_trash":"Просмотр корзины", "node_restore":"Возврат из корзины",
    "node_purge":"Удаление навсегда", "backup_compare":"Сравнение точек",
    "backup_create":"Создание точки", "backup_restore":"Откат со страховочной копией",
    "backup_delete":"Удаление точки", "download_model":"Загрузка модели",
    "download_pause":"Пауза своей загрузки", "download_resume":"Продолжение своей загрузки",
    "download_cancel":"Отмена своей загрузки", "environment_check":"Проверка Python",
    "update_check":"Проверка версии ComfyUI", "update_plan":"План обновления ComfyUI",
    "update_apply":"Применение обновления ComfyUI", "node_check":"Проверка версий нод"}
UPDATES = {"update_check", "update_plan", "update_apply"}
RIGHTS = {k:k.replace("_",".",1) for k in LABELS}
READ = {"node_check","update_check","update_plan","node_trash","backup_compare","environment_check"}
CONTROL = {"download_pause","download_resume","download_cancel"}
WRITE = set(LABELS)-READ-CONTROL
FIELDS = {op:dict(package=NAME) for op in LABELS}
FIELDS.update(update_check={}, update_plan=dict(mode=dict(type="string",enum=["core","core_dependencies","dependencies"])),
              update_apply=dict(plan_id=ID), environment_check={}, node_install=dict(repository=REPO), node_trash={}, node_restore=dict(slot=ID), node_purge=dict(slot=ID),
              backup_create={}, backup_delete=dict(point=POINT), backup_restore=dict(point=POINT),
              backup_compare=dict(point=POINT, other=POINT))
for action in CONTROL:
    FIELDS[action] = dict(download_id=ID)

HF = dict(source=dict(type="string",enum=["hf"]), repository=REPO, kind=dict(type="string",enum=KINDS),
          revision=dict(type="string",pattern=r"^[a-zA-Z0-9_][-a-zA-Z0-9_.]{0,99}$"),
          file=dict(type="string",maxLength=380,pattern=r"^[\w][\w ./()+@-]*\.(?:safetensors|gguf|onnx)$"))
CIV = dict(source=dict(type="string",enum=["civitai"]), version_id=NUM, file_id=NUM, kind=HF["kind"])


def alternatives(op):
    lm = dict(source=dict(type="string",enum=["lora_manager"]), version_id=NUM,
              kind=dict(type="string",enum=["loras","checkpoints","embeddings","diffusion_models"]))
    link = dict(source=lm["source"],kind=lm["kind"],civitai_url=dict(type="string",maxLength=512,
                pattern=r"^https://(?:www\.)?civitai\.(?:com|red)/models/[1-9][0-9]{0,15}(?:/[\w.-]+)?/?\?modelVersionId=[1-9][0-9]{0,15}$"))
    rows = [HF,CIV,lm,dict(lm,file_id=NUM),link,dict(link,file_id=NUM)] if op=="download_model" else [FIELDS[op]]
    return rows + ([dict(plan_id=ID)] if op in WRITE and op!="update_apply" else [])


def schema(op, mcp=False):
    rows = alternatives(op)
    fields = {k:v for row in rows for k,v in row.items()}
    if op=="download_model":
        fields["source"] = dict(type="string",enum=["hf","civitai","lora_manager"])
        fields["kind"] = HF["kind"]
    extra = []
    if mcp:
        fields["request_id"] = ID
        extra = ["request_id"]
    result = dict(type="object", properties=fields, required=extra, additionalProperties=False)
    if len(rows)==1:
        result["required"] = list(rows[0])+extra
    else:
        result["oneOf"] = [dict(required=list(row), maxProperties=len(row)+len(extra),
                                **({"properties":{"source":row["source"]}} if "source" in row else {})) for row in rows]
    return result


def valid(op, args, mcp=False):
    if not isinstance(args,dict):
        return False
    for row in alternatives(op):
        spec = dict(row, request_id=ID) if mcp else row
        if spec.keys()!=args.keys() or ("source" in row and args["source"] not in row["source"]["enum"]):
            continue
        for k, field in spec.items():
            v = args[k]
            if field["type"]=="integer":
                if type(v) is not int or not field["minimum"]<=v<=field["maximum"]:
                    return False
            elif (type(v) is not str or not 1<=len(v)<=field.get("maxLength",512)
                  or ("enum" in field and v not in field["enum"])
                  or ("pattern" in field and not re.fullmatch(field["pattern"],v))
                  or k!="civitai_url" and any(not part or part.endswith((" ",".")) for part in v.split("/"))
                  or "nd4_" in v):
                return False
        return True
    return False


def help_text(op):
    text = LABELS[op] + ". Use a new 32-hex request ID. Poll/retry with identical arguments and ID."
    if op=="node_check":
        text += " Compare one installed Git package to its remote branch. Read only. No plan or apply."
    if op=="environment_check":
        text += " Runs the selected build's Python, pip check and native imports. Only for trusted builds. No installation. Inspect diagnostics.status and each probe."
    if op=="update_check":
        text += " Compare the local core to the latest stable official ComfyUI tag. No changes."
    if op=="update_plan":
        text += " Prepare a single-use 10 minute plan for the official core, its requirements or both. Node packages are separate. Review risks and blockers."
    if op=="update_apply":
        text += " Stop the managed server first. Apply only a reviewed update_plan ID with a NEW request ID. Creates a full restore point and checks Python and GPU. Verify restart and workflow dependencies separately."
    elif op in WRITE:
        text += " First preview with target fields. Review risks, then use only plan_id and a NEW request ID to apply once."
    if op=="node_install":
        text += " Public GitHub owner/repo. No automatic pip, install.py or post-update commands."
    if op=="download_model":
        text += " HF: repository, revision, file, kind. Civitai: version_id, file_id, kind. lora_manager: version_id or civitai_url, kind, optional file_id. Managed ComfyUI only. Use apply request ID as download_id."
    if op in ("node_dependencies","node_script"):
        text += " Preview checks files only. Approved execution checks Python and, for requirements, pip. Inspect phase and reason on failure."
    if op=="download_model":
        text += " Check model_already_exists, model_location_unavailable, model_scan_incomplete or model_status_unknown before retrying."
    return text
