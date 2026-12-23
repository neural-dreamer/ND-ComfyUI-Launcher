// SPDX-License-Identifier: GPL-3.0-or-later
import test from "node:test";
import assert from "node:assert/strict";
import {applyLora,loraOperations} from "../docs/apply_lora.mjs";
const info={item:{kind:"loras",path:"demo.safetensors"},card:{base_model:"Krea 2 Turbo",triggers:["word","other"]}};
const choice={title:"With LoRA",source:1,out:0,target:2,slot:0,id:4,prompt:3,pos:[300,100],
  weight:0.75,base:"Krea 2 Turbo",triggers:["word"],text:"a tree"};
test("use native loader name instead of portable display path",()=>{
  const name="Group\\demo.safetensors";
  const item={...info.item,path:"Group/demo.safetensors",loader_name:name};
  assert.equal(loraOperations({...info,item},choice)[1].widgets[0],name);
});
test("refuse other base and unsolicited triggers",()=>{
  assert.throws(()=>loraOperations(info,{...choice,base:"XL"}));
  assert.throws(()=>loraOperations(info,{...choice,triggers:["unknown"]}));
});
test("copy only, selected trigger and validation before open",async()=>{
  for(const compatible of [false,true]){
    const calls=[];
    await applyLora(async(op,p)=>{
      calls.push(p.edit?.mode??op);
      if(p.edit?.mode==="save"){
        assert.equal(p.edit.operations[1].widgets[1],0.75);
        assert.equal(p.edit.operations.at(-1).value,"word, a tree");
      }
      return {status:"ok",data:{path:"copy.json",version:"v",compatible,summary:{active_models:{found:1}}}};
    },{path:"source.json",version:"v"},info,choice,{preview:1,save:2,open:3},true);
    assert.deepEqual(calls,["preview","save","workflow_validate","workflow_dependencies",...(compatible?["open"]:[])]);
  }
});
