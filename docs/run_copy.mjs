// SPDX-License-Identifier: GPL-3.0-or-later
// call(name, args) returns the decoded result. The transport binds the target
// and handles approval retries with the same request ID and identical arguments.
export async function previewCopy(call, prepare) {
  const result = await call("comfyui_check", {prepare});
  if (result?.status !== "ok" || !result.temporary || !result.ticket ||
      result.contract?.version !== prepare.version ||
      result.contract.output !== prepare.output.replaceAll("/", ":") ||
      !result.contract.graph_sha256) {
    throw new Error(result?.reason ?? "plan_mismatch");
  }
  return result;
}

// Inspect the returned contract first. Upload missing roles before submitting.
// Persist the ticket before the call. On disconnect poll via statusCopy.
export function runCopy(call, {ticket, contract, temporary}) {
  if (!temporary || !ticket || !contract?.graph_sha256) throw new Error("missing_plan");
  return call("comfyui_run", {ticket, graph_sha256:contract.graph_sha256, iteration:1, parameters:{}});
}

export function statusCopy(call, ticket) {
  return call("comfyui_status", {ticket});
}

export function readCopy(call, ticket, index = 1) {
  return call("comfyui_result", {ticket, stage:"first", index});
}
