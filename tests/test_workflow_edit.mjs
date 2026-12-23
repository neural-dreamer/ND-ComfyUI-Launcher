// SPDX-License-Identifier: GPL-3.0-or-later
import {test} from "node:test";
import assert from "node:assert/strict";
import {example,editWorkflow,readWorkflow} from "../docs/edit_workflow.mjs";

test("editor uses one action and keeps the id on failure",async()=>{
  const p=example("a".repeat(32));
  let calls=0;
  await assert.rejects(editWorkflow(async(action,{edit})=>{
    assert.equal(action,"workflow_edit");
    assert.equal(edit.id,p.id);
    assert.equal(edit.show,false);
    assert.equal(edit.operations.length,8);
    calls++;
    return {status:"unavailable",reasons:["version_changed"]};
  },p),/version_changed/);
  assert.equal(calls,1);
});
test("download canonical JSON in chunks",async()=>{
  const receive=async(_, {edit})=>({status:"ok",data:{offset:edit.offset,sha256:"v",
    bytes:2,base64:edit.offset?"fQ==":"ew==",next_offset:edit.offset?null:1}});
  const bytes=[];
  for await (const b of readWorkflow(receive,"a",{path:"demo.json",version:"v"})) bytes.push(...b);
  assert.equal(String.fromCharCode(...bytes),"{}");
});

test("heart fits each LoadImage with clearance",async()=>{
  const {heart}=await import("../docs/edit_workflow.mjs");
  const {operations,show}=heart("a".repeat(32));
  assert.equal(show,false);
  assert.equal(operations.length,28);
  for(const [i,n] of operations.entries()){
    assert.equal(n.type,"LoadImage");
    for(const m of operations.slice(i+1))
      assert.ok(Math.abs(n.pos[0]-m.pos[0])>=320 || Math.abs(n.pos[1]-m.pos[1])>=370);
  }
});
