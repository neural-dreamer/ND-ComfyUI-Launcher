// call(tool, arguments) returns the decoded launcher response (without MCP framing).
export async function previewWorkflow(call, ticket, parameters = {}) {
  const status = await call("comfyui_check", { ticket });
  const controls = status?.contract?.controls;
  if (!controls) return status;
  for (const key of Object.keys(parameters)) {
    if (!Object.hasOwn(controls, key)) throw new Error("Field unavailable: " + key);
  }
  return call("comfyui_check", { ticket, parameters });
}
