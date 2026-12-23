// SPDX-License-Identifier: GPL-3.0-or-later
import {test} from "node:test";
import assert from "node:assert/strict";
import {previewCopy, runCopy, statusCopy, readCopy} from "../docs/run_copy.mjs";

test("preview never submits, loss of response never retries", async () => {
  const log = [];
  const prepare = {id:"a".repeat(32), path:"Demo.json", output:"2/4", version:"b".repeat(64)};
  const call = async (name, args) => {
    log.push([name, args]);
    if (name === "comfyui_check") return {status:"ok", temporary:true, ticket:"id",
      contract:{version:prepare.version, output:"2:4", graph_sha256:"c".repeat(64)}};
    if (name === "comfyui_run") throw new Error("offline");
  };
  const plan = await previewCopy(call, prepare);
  assert.deepEqual(log, [["comfyui_check", {prepare}]]);
  await assert.rejects(runCopy(call, plan), /offline/);
  await statusCopy(call, plan.ticket);
  await readCopy(call, plan.ticket);
  assert.deepEqual(log.slice(1).map(x=>x[0]), ["comfyui_run","comfyui_status","comfyui_result"]);
  assert.equal(log[1][1].iteration, 1);
  assert.deepEqual(log[3][1], {ticket:"id",stage:"first",index:1});
});
test("reject stale or non-temporary responses", async () => {
  await assert.rejects(previewCopy(async()=>({status:"ok",ticket:"other"}), {}), /plan_mismatch/);
  assert.throws(()=>runCopy(null,{}), /missing_plan/);
});
