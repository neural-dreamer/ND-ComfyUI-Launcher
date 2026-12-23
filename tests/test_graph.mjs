// SPDX-License-Identifier: GPL-3.0-or-later
import {test} from "node:test";
import assert from "node:assert/strict";
import {readGraph} from "../docs/read_graph.mjs";

async function all(call, args) {
  const pages=[];
  for await (const page of readGraph(call,args)) pages.push(page);
  return pages;
}

const version="a".repeat(64);
const ok=(next_offset=null,v=version)=>({status:"ok",data:{version:v,items:[],next_offset}});

test("disk pins page version",async()=>{
  const calls=[];
  await all((op,args)=>{calls.push([op,args]); return ok(calls.length===1?12:null)}, {path:"A.json"});
  assert.deepEqual(calls,[["workflow_graph",{path:"A.json"}],["workflow_graph",{path:"A.json",version,offset:12}]]);
});

test("editor and private content use distinct scopes",async()=>{
  const call=(op,args)=>{assert.deepEqual([op,args],["editor_graph",{query:"A"}]);return ok()};
  await all(call,{active:true,query:"A"});
  await all((op,args)=>{
    assert.deepEqual([op,args],["workflow_text",{active:true,node:"1/4",version}]);
    return ok();
  },{active:true,text:true,node:"1/4",version});
  await assert.rejects(all(call,{active:true,text:true}),/versioned/);
  await assert.rejects(all(call,{active:true,path:"A.json"}),/one graph/);
});

test("no automatic retries on ambiguity or changed document",async()=>{
  await assert.rejects(all(()=>ok(0),{active:true}),/cursor/);
  await assert.rejects(all(()=>ok(null,"b"),{active:true,version}),/version_changed/);
  await assert.rejects(all(()=>({status:"unavailable",reasons:["multiple_visible_tabs"]}),{active:true}),/multiple_visible_tabs/);
});
