import { Errors } from './errors.js'
import { Parameter, infer } from './types.js'

export const isQuery = Symbol('query')

class NotTagged {
  then() { notTagged() }
  catch() { notTagged() }
  finally() { notTagged() }
}

export class Identifier extends NotTagged {
  constructor(value) {
    super()
    this.value = value
  }
}

export class Join {
  constructor(separator, items) {
    this.separator = separator
    this.items = items
  }
}

export const joinStrings = Object.assign(['', ''], { raw: ['', ''] })

export class Builder extends NotTagged {
  constructor(first, rest) {
    super()
    this.first = first
    this.rest = rest
  }
}

export function build(query, options) {
  const values = []
      , oids = []
      , o = { transform: options.transform, infer: options.infer !== false, resolve: options.resolve, values, oids, dynamic: !query.tagged }

  const text = query.tagged
    ? stringify(query, o)
    : (query.args.forEach(x => value(x, o)), '' + query.strings[0])

  if (values.length >= 65534)
    throw Errors.generic('MAX_PARAMETERS_EXCEEDED', 'Max number of parameters (65534) exceeded')

  return { strings: query.strings, dynamic: o.dynamic, text, values, oids }
}

function stringify(q, o) {
  let string = q.strings[0]

  for (let i = 1; i < q.strings.length; i++)
    string += part(string, q.args[i - 1], o, q.strings[i]) + q.strings[i]

  return string
}

function par --- TRUNCATED --- 8,646 chars