import { connect } from 'cloudflare:sockets'
import { EventEmitter } from 'node:events'
import { Buffer } from 'node:buffer'
import postgres, { PostgresError } from './index.js'
import { Errors } from './errors.js'
import { secured, direct } from './socket.js'

export default function Postgres(a, b) {
  return typeof a === 'string' || !a
    ? postgres(a, { socket, ...b })
    : postgres({ socket, ...a })
}

Object.assign(Postgres, postgres)

export { PostgresError }

export async function socket(options, host, port) {
  if (direct(options))
    throw Errors.generic('SSL_NEGOTIATION_NOT_SUPPORTED', 'sslnegotiation: direct needs ALPN, which Cloudflare Workers sockets do not offer')

  const tls = secured(options)
  let raw = connect({ hostname: host, port }, { secureTransport: tls ? 'starttls' : 'off', allowHalfOpen: false })
  await raw.opened

  let secure = false
  if (tls) {
    const writer = raw.writable.getWriter()
        , reader = raw.readable.getReader()
    await writer.write(sslRequest)
    const { value, done } = await reader.read()
    writer.releaseLock()
    reader.releaseLock()

    if (done)
      throw Errors.connection('CONNECTION_CLOSED', options, host, port)

    if (value[0] === 83) {
      raw = raw.startTls()
      await raw.opened
      secure = true
    } else if (options.ssl !== 'prefer' && options.ssl !== 'allow') {
      raw.close()
      throw Errors.generic('SSL_NOT_SUPPO --- TRUNCATED --- 3,764 chars