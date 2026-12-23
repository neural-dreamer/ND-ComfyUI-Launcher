import test from 'node:test';
import assert from 'node:assert/strict';
import {previewWorkflow} from '../docs/preview_workflow.mjs';
test('preview only uses check, even with no overrides', async () => {
  const seen = [];
  const call = async (name, args) => {
    assert.equal(name, 'comfyui_check');
    seen.push(args);
    return args.parameters ? {preview: {outputs: 1}} : {contract: {controls: {width: {}}}};
  };
  await previewWorkflow(call, 'a');
  assert.deepEqual(seen[1], {ticket:'a',parameters:{}});
  await previewWorkflow(call, 'a', {width:1024});
  assert.equal(seen[3].parameters.width,1024);
  await assert.rejects(previewWorkflow(call, 'a', {model:'x'}), /unavailable/);
  assert.equal(seen.length,5);
  assert.deepEqual(await previewWorkflow(async () => ({error:'denied'}),'a'),{error:'denied'});
});
