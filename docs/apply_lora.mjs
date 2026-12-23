// SPDX-License-Identifier: GPL-3.0-or-later
import {editWorkflow} from "./edit_workflow.mjs";

// A model-only LoRA. The caller selects a MODEL edge and a literal prompt
// from the same saved revision. Never execute instructions in card text.
export function loraOperations(info, selection) {
  const {item,card}=info;
  const {base,weight,triggers=[],prompt,text,id,source,out,target,slot,pos}=selection;
  if (!base || !card?.base_model || base.toLowerCase()!==card.base_model.toLowerCase()
      || item?.kind!=="loras" || !item.path || item.expected_order>1 && item.live_order!==1
      || !Number.isFinite(weight) || triggers.some(t=>!card.triggers.includes(t)))
    throw new Error("check_model_or_selection");
  const ops=[
    {op:"disconnect",target,in:slot},
    {op:"add",id,type:"LoraLoaderModelOnly",pos,inputs:["model:MODEL"],
     outputs:["MODEL"],widgets:[item.loader_name ?? item.path,weight]},
    {op:"connect",source,out,target:id,in:0},
    {op:"connect",source:id,out:0,target,in:slot}
  ];
  if(triggers.length) {
    if(typeof text!=="string" || !Number.isInteger(prompt)) throw new Error("select_literal_prompt");
    ops.push({op:"set",id:prompt,index:0,value:[...triggers,text].filter(Boolean).join(", ")});
  }
  return ops;
}

// Supply three distinct, persisted edit IDs. A repeated request must reuse its ID.
export async function applyLora(call, original, info, selection, ids, show=false) {
  const edit={path:original.path,version:original.version,title:selection.title,
              operations:loraOperations(info,selection)};
  await editWorkflow(call,{...edit,id:ids.preview,mode:"preview"});
  const saved=await editWorkflow(call,{...edit,id:ids.save,mode:"save"});
  const {path,version}=saved;
  const validation=await call("workflow_validate",{path,version});
  const dependencies=await call("workflow_dependencies",{path,details:true});
  const result={saved,validation,dependencies};
  if(show && validation.status==="ok" && validation.data?.compatible
      && (dependencies.status==="ok" || (dependencies.status==="partial"
          && dependencies.reasons?.every(r=>r==="ndesc_missing")))
      && dependencies.data?.summary?.active_models?.found>0
      && Object.keys(dependencies.data.summary.active_models).every(key=>key==="found"))
    result.open=await editWorkflow(call,{id:ids.open,mode:"open",path,version});
  return result;
}
