// SPDX-License-Identifier: GPL-3.0-or-later
import {test} from 'node:test'
import {randomBytes, createHash} from 'node:crypto'
import {open, mkdtemp, unlink, rmdir} from 'node:fs/promises'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import assert from 'node:assert/strict'
import {streamResult} from '../docs/read_result.mjs'

const sha = data => createHash('sha256').update(data).digest('hex')
test('verify partial download and reconnect after interruption', async () => {
  const bytes = randomBytes(1024 * 1024 + 33)
  const file = {file_id: 'a'.repeat(32), bytes: bytes.length, sha256: sha(bytes)}
  const tmp = await mkdtemp(join(tmpdir(), 'stream-'))
  const path = join(tmp, 'asset.part')
  let handle = await open(path, 'wx+')
  let mode = 'pause'
  const client = {
    async callTool({arguments: {offset}}) {
      const data = bytes.subarray(offset, offset + 262144)
      if (mode === 'pause' && offset) return {isError: true}
      const info = {file, offset, base64: data.toString('base64'),
        chunk_sha256: mode === 'corrupt' ? '0'.repeat(64) : sha(data),
        next_offset: offset + data.length === bytes.length ? null : offset + data.length}
      return {content: [{text: JSON.stringify(info)}]}
    }
  }
  const read = () => streamResult(client, 'b'.repeat(32), file, handle)
  try {
    await assert.rejects(read(), /paused/)
    await handle.close()
    handle = await open(path, 'r+')
    mode = 'corrupt'
    await assert.rejects(read(), /invalid chunk/)
    assert.equal((await handle.stat()).size, 262144)
    mode = 'resume'
    assert.equal(await read(), bytes.length)
    await handle.write(Buffer.from('modified'), 0, 8, 0)
    await assert.rejects(read(), /invalid content/)
  } finally {
    await handle.close()
    await unlink(path)
    await rmdir(tmp)
  }
})
