import util from 'util'
import { build, isQuery, Join, joinStrings } from './build.js'
import { ours, Errors, queryError } from './errors.js'
import { channels, active, start, finish, now, userName } from './diagnostics.js'
import { statement } from './result.js'

const origins = new WeakMap()
    , noop = () => {}

export const CLOSE = {}

export class Query extends Promise {
  constructor(strings, args, handler, options = {}) {
    let resolve
      , reject

    super((a, b) => {
      resolve = a
      reject = b
    })

    this.fulfil = resolve
    this.fail = reject

    this[isQuery] = true
    this.tagged = Array.isArray(strings.raw)
    this.strings = strings
    this.args = args
    this.handler = handler
    this.options = options

    this.state = null
    this.source = null
    this.active = false
    this.executed = false
    this.settled = false
    this.built = null
    this.trace = null
    this.aborts = null
    this.timer = null
    this.timedOut = false
    this.alone = undefined
    this.cost = undefined
    this.wire = undefined
    this.connection = undefined
    this.onwrite = undefined
    this.parts = undefined
    this.isRaw = undefined
    this.cursorFn = undefined
    this.cursorRows = undefined
    this.forEachFn = undefined
    this.streaming = undefined
    this.onlyDescribe = undefined
    this.ownParsers = undefined
    this.cancelled = undefined
    this --- TRUNCATED --- 7,606 chars