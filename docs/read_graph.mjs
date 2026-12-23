// SPDX-License-Identifier: GPL-3.0-or-later
// Inject a REST or MCP transport. It returns the decoded launcher report.
// The transport handles authentication, target binding and approval IDs.
export async function* readGraph(call, {path, active = false, text = false, ...options} = {}) {
  if (Boolean(path) === Boolean(active)) throw new Error("Select one graph source");
  if (text && (!options.node || !options.version)) throw new Error("Select a versioned node first");
  const action = text ? "workflow_text" : active ? "editor_graph" : "workflow_graph";
  const args = {...options, ...(path ? {path} : text ? {active:true} : {})};
  for (;;) {
    const page = await call(action, {...args});
    if (page?.status !== "ok" || !page.data) {
      throw new Error(page?.reasons?.[0] ?? page?.error ?? "Graph unavailable");
    }
    const {items, version, next_offset} = page.data;
    if (!version || (args.version && args.version !== version)) throw new Error("version_changed");
    args.version = version;
    yield {version, items, warnings:page.data.warnings};
    if (next_offset === null) return;
    if (!Number.isSafeInteger(next_offset) || next_offset <= (args.offset ?? 0)) throw new Error("Invalid cursor");
    args.offset = next_offset;
  }
}
