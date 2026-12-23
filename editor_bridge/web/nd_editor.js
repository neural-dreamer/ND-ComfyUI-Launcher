// SPDX-License-Identifier: GPL-3.0-or-later
import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

app.registerExtension({
  name: "ND.Launcher.GraphReader",
  setup() {
    if (location.hostname !== "127.0.0.1" || location.protocol !== "http:") return;
    let binding = null, opening = false;
    async function openCopy(graph, nonce) {
      const target = binding;
      if (!target || graph !== target.graph) return;
      if (opening) return "busy";
      opening = true;
      try {
        const response = await fetch("/nd-editor/copy", {
          method:"POST", credentials:"omit", cache:"no-store", redirect:"error",
          headers:{"X-ND-Request":nonce, "X-ND-Tab":target.id}
        });
        if (!response.ok) return;
        const {workflow,title} = await response.json();
        const same = () => document.visibilityState==="visible" && binding===target &&
            graph===(app.rootGraph??app.graph) && JSON.stringify(graph.serialize())===target.body;
        if (!same()) return "version_changed";
        // Frontends without a distinct owned graph would replace the current canvas.
        if (typeof app.rootGraphForLoad!=="function" || app.rootGraphForLoad(null,true)===graph)
          return "unsupported_frontend";
        workflow.id=crypto.randomUUID();
        const loaded = await app.loadGraphData(workflow,true,true,title,{
          isReady:same, skipAssetScans:true, deferWarnings:true
        });
        if (loaded===false || graph===(app.rootGraph??app.graph)) return "open_failed";
        return "opened";
      } catch { return "open_failed"; }
      finally { opening=false; }
    }
    api.addEventListener("nd-launcher.snapshot", async ({ detail }) => {
      if (document.visibilityState !== "visible" || !/^[a-f0-9]{48}$/.test(detail?.nonce)) return;
      const graph = app.rootGraph ?? app.graph;
      if (!graph || typeof graph.serialize !== "function") return;
      let body;
      try {
        body = JSON.stringify(graph.serialize());
        if (detail.open) {
          const state=await openCopy(graph,detail.nonce);
          if (!state) return;
          body=JSON.stringify({state});
        } else if (detail.bind) {
          if (!binding || binding.graph!==graph || binding.body!==body)
            binding={graph,body,id:crypto.randomUUID()};
          body=JSON.stringify({tab:binding.id,workflow:JSON.parse(body)});
        } else if (detail.parameters) {
          const widgets = {};
          for (const node of graph.nodes ?? graph._nodes ?? []) {
            widgets[node.id] = (node.widgets ?? []).filter(w => w.options?.serialize !== false).map(w => ({
              name: w.name, type: w.type, hidden: Boolean(w.hidden || w.type === "hidden"),
              value: ["string","number","boolean"].includes(typeof w.value) ? w.value : null
            }));
          }
          let output = null;
          try {
            // Native serializer only. Never queue a prompt or change widget values.
            // LiteGraph recalculates node.order on the first conversion of a
            // branched graph. Restore only that cache, only on identical nodes,
            // and only when every other serialized property is unchanged.
            const order = new Map(Array.from(graph.nodes ?? graph._nodes ?? [], n => [n, n.order]));
            let prompt;
            try {
              prompt = await app.graphToPrompt();
            } finally {
              const after = JSON.stringify(graph.serialize());
              if (after !== body && graph === (app.rootGraph ?? app.graph)) {
                const before = JSON.parse(body), current = JSON.parse(after);
                const nodes = Array.from(graph.nodes ?? graph._nodes ?? []);
                if (current.nodes.length === before.nodes.length &&
                    nodes.length === order.size && nodes.every(n => order.has(n))) {
                  current.nodes.forEach((n,i) => { n.order = before.nodes[i].order; });
                  if (JSON.stringify(current) === body) {
                    for (const n of nodes) if (n.order !== order.get(n)) n.order = order.get(n);
                  }
                }
              }
            }
            if (JSON.stringify(graph.serialize()) !== body) {
              body = '{"error":"version_changed"}';
            } else {
              output = prompt?.output ?? null;
            }
          } catch { /* Python can still use the saved bindings and report opaque widgets. */ }
          if (body !== '{"error":"version_changed"}') {
            body = JSON.stringify({workflow: JSON.parse(body), widgets, output});
          }
        }
        if (new Blob([body]).size > 16 * 1024 * 1024) body = '{"error":"graph_too_large"}';
      } catch {
        body = '{"error":"unsupported_graph"}';
      }
      if (!detail.open && (document.visibilityState !== "visible" || graph !== (app.rootGraph ?? app.graph))) return;
      try {
        await fetch("/nd-editor/reply", {
          method: "POST", headers: { "Content-Type":"application/json", "X-ND-Request":detail.nonce },
          body, credentials:"omit", cache:"no-store", redirect:"error", referrerPolicy:"no-referrer"
        });
      } catch { /* The original request expires. Never retry a snapshot. */ }
    });
  }
});
