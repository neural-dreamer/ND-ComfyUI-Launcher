// SPDX-License-Identifier: GPL-3.0-or-later
import {test} from "node:test";
import assert from "node:assert/strict";
import vm from "node:vm";
import {readFileSync} from "node:fs";
const source=readFileSync(new URL("../editor_bridge/web/nd_editor.js",import.meta.url),"utf8")
  .replace(/^import .*$/gm,"");

async function capture(edit) {
  let handler, body;
  const nodes=[{id:1,order:1,widgets:[{name:"number",value:42}]},{id:2,order:0}];
  const rootGraph={nodes,serialize:()=>({nodes})};
  const app={rootGraph,registerExtension:x=>x.setup(),async graphToPrompt(){
    nodes[0].order=0;
    nodes[1].order=1;
    if(edit) nodes[0].widgets[0].value=55;
    return {output:{"1":{class_type:"Example"}}};
  }};
  vm.runInNewContext(source,{app,Blob,location:{hostname:"127.0.0.1",protocol:"http:"},
    document:{visibilityState:"visible"},api:{addEventListener:(_,h)=>{handler=h;}},
    fetch:async (_,options)=>{body=JSON.parse(options.body);}});
  await handler({detail:{nonce:"a".repeat(48),parameters:true}});
  return {nodes,body};
}
test("native order recalculation leaves the original unchanged",async()=>{
  const {nodes,body}=await capture(false);
  assert.deepEqual(nodes.map(n=>n.order),[1,0]);
  assert.deepEqual(body.workflow.nodes,nodes);
  assert.equal(body.output["1"].class_type,"Example");
});
test("real edit invalidates conversion and survives in the editor",async()=>{
  const {nodes,body}=await capture(true);
  assert.deepEqual(body,{error:"version_changed"});
  assert.equal(nodes[0].widgets[0].value,55);
});
