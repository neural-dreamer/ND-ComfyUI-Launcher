// SPDX-License-Identifier: GPL-3.0-or-later
// call(action,args) returns the decoded report. The transport handles bearer
// authentication, target binding and request IDs for approval retries.
// MCP compact: nd_workflows({action,...args}). Full MCP: launcher_workflow_edit.
// REST: POST /api/v1/catalog/workflow_edit with args as the JSON body.
export async function editWorkflow(call,edit) {
  const reply = await call("workflow_edit",{edit});
  if (reply?.status !== "ok" || !reply.data)
    throw new Error(reply?.reasons?.[0] ?? "edit_failed");
  return reply.data;
}

export function example(id,show=false) {
  return {id,title:"Image example",show,operations:[
    {op:"add",id:1,type:"LoadImage",pos:[0,100]},
    {op:"add",id:2,type:"ImageInvert",pos:[380,100]},
    {op:"add",id:3,type:"PreviewImage",pos:[730,100]},
    {op:"connect",source:1,out:0,target:2,in:0},
    {op:"connect",source:2,out:0,target:3,in:0},
    {op:"subgraph",nodes:[2],id:4,title:"Colors"},
    {op:"group",nodes:[1,4,3],title:"Preview",color:"#225588"},
    {op:"note",id:5,text:"Select a source image",bgcolor:"#292942"}
  ]};
}

// Keep the original request unchanged after a timeout. To open a saved file
// later use a fresh id and the path/version from the receipt.
export async function* readWorkflow(call,id,{path,version}) {
  let offset=0;
  for (;;) {
    const part=await editWorkflow(call,{mode:"read",id,path,version,offset});
    const raw=Uint8Array.from(atob(part.base64),c=>c.charCodeAt(0));
    if (part.offset!==offset || part.sha256!==version || !raw.length)
      throw new Error("invalid_chunk");
    offset+=raw.length;
    if ((part.next_offset ?? part.bytes)!==offset) throw new Error("invalid_cursor");
    yield raw;
    if(part.next_offset===null) return;
  }
}

export function heart(id,show=false) {
  const rows=["..XXX...XXX..",".X...X.X...X.","X.....X.....X","X...........X",
    "X...........X",".X.........X.","..X.......X..","...X.....X...",
    "....X...X....",".....X.X.....","......X......"];
  const operations=[];
  rows.forEach((row,y)=>[...row].forEach((cell,x)=>{
    if(cell==="X") operations.push({op:"add",id:operations.length+1,type:"LoadImage",
      pos:[380*x,410*y],color:"#963151",bgcolor:"#552337"});
  }));
  return {id,title:"Heart",show,operations};
}
