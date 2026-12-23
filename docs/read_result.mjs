// SPDX-License-Identifier: GPL-3.0-or-later
// const state = {}
// const bytes = await readResult(client, {ticket, stage: "first", index: 1}, state)
// After a transport failure, call again with the reconnected client and the same state.
import {createHash} from 'node:crypto'

export async function readResult(client, {ticket, stage, index}, state = {}) {
  const key = JSON.stringify([ticket, stage, index])
  if (state.key !== undefined && state.key !== key) throw Error('different result')
  while (state.offset !== null) {
    const args = {ticket, stage, index}
    if (state.offset !== undefined) args.offset = state.offset
    const reply = await client.callTool({name: 'comfyui_result', arguments: args})
    const [header, media] = reply.content
    const info = JSON.parse(header.text)
    if (reply.isError) throw Error(info.error || 'result unavailable')
    const {bytes, sha256, mime} = info.file
    if (!Number.isSafeInteger(bytes) || bytes < 1 || bytes > 32 * 1024 ** 2 ||
        !/^[a-f0-9]{64}$/.test(sha256)) throw Error('invalid file')
    if (state.key === undefined) {
      Object.assign(state, {key, bytes, sha256, mime, parts: []})
    } else if (state.sha256 !== sha256 || state.bytes !== bytes || state.mime !== mime) {
      throw Error('file changed')
    }
    if (args.offset === undefined && info.chunked) {
      if (info.next_offset !== 0) throw Error('invalid start')
      state.offset = 0
      continue
    }
    const inline = args.offset === undefined
    const data = inline ? media.data ?? media.resource.blob : info.base64
    const part = Buffer.from(data, 'base64')
    const end = (args.offset ?? 0) + part.length
    const next = inline ? null : info.next_offset
    if (!part.length || end > bytes || (!inline && info.offset !== args.offset) ||
        next !== (end === bytes ? null : end)) throw Error('invalid range')
    state.parts.push(part)
    state.offset = next
  }
  const result = Buffer.concat(state.parts)
  if (result.length !== state.bytes ||
      createHash('sha256').update(result).digest('hex') !== state.sha256) {
    throw Error('invalid content')
  }
  return result
}

// Use a private file opened with wx+ (r+ to resume the same partial file).
// Never construct local paths from remote filenames. Keep the manifest between sessions.
export async function streamResult(client, ticket, file, handle, signal) {
  const {file_id, bytes, sha256} = file
  if (!/^[a-f0-9]{32}$/.test(file_id) || !/^[a-f0-9]{64}$/.test(sha256) ||
      !Number.isSafeInteger(bytes) || bytes < 1 || bytes > 2 ** 40) throw Error('invalid manifest')
  const {size} = await handle.stat()
  if (size > bytes) throw Error('wrong partial file')
  let offset = size
  while (offset < bytes) {
    signal?.throwIfAborted()
    const args = {ticket, file_id, transfer: 'read', offset}
    const reply = await client.callTool({name: 'comfyui_result', arguments: args})
    if (reply.isError) throw Error('transfer paused')
    const part = JSON.parse(reply.content[0].text)
    const data = Buffer.from(part.base64, 'base64')
    const end = offset + data.length
    if (part.file.file_id !== file_id || part.file.bytes !== bytes || part.file.sha256 !== sha256 ||
        part.offset !== offset || data.length < 1 || data.length > 262144 || end > bytes ||
        part.next_offset !== (end === bytes ? null : end) ||
        createHash('sha256').update(data).digest('hex') !== part.chunk_sha256) throw Error('invalid chunk')
    while (offset < end) {
      const {bytesWritten} = await handle.write(data, offset - part.offset, end - offset, offset)
      if (!bytesWritten) throw Error('write failed')
      offset += bytesWritten
    }
  }
  await handle.sync()
  const hash = createHash('sha256')
  for await (const block of handle.createReadStream({start: 0, autoClose: false, signal})) hash.update(block)
  if (hash.digest('hex') !== sha256) throw Error('invalid content')
  return bytes
}
