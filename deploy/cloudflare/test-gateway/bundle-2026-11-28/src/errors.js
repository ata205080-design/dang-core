export class PostgresError extends Error {
  constructor(x) {
    super(typeof x === 'string' ? x : x && x.message)
    this.name = this.constructor.name
    x && typeof x === 'object' && Object.assign(this, x)
  }

  toJSON() {
    return { ...this, message: this.message }
  }
}

export const Errors = {
  connection,
  postgres,
  generic,
  notSupported
}

function connection(code, options, host, port) {
  const address = options.path || host
      , error = Object.assign(
        new Error('write ' + code + ' ' + (options.path || host + ':' + port)),
        { code, errno: code, address },
        options.path ? {} : { port }
      )

  Error.captureStackTrace(error, connection)
  return error
}

function postgres(x) {
  const error = new PostgresError(x)
  Error.captureStackTrace(error, postgres)
  return error
}

function generic(code, message) {
  const error = Object.assign(new Error(code + ': ' + message), { code })
  Error.captureStackTrace(error, generic)
  return error
}

function notSupported(x) {
  const error = Object.assign(new Error(x + ' (B) is not supported'), { code: 'MESSAGE_NOT_SUPPORTED', name: x })
  Error.captureStackTrace(error, notSupported)
  return error
}

const places = locations()

export const ours = line => places.some(here => line.includes(here) && !line.slice(line.indexOf(here) + here.length).split(':')[0].includes('/'))

function locations() {
  try {
    --- TRUNCATED --- 2,739 chars