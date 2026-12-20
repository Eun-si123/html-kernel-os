/* M2-UX7-C1: real x86-64 user-image code generation from the canonical typed IR.
 *
 * This module contains NO language parser and NO sample-specific output. It
 * consumes the bounded JSON exported by `scripts/ir_export.py` from the actual
 * Python front end (`compiler.ir`) and emits genuine x86-64 machine code plus
 * the existing 32-byte HKEX container used by the M5-C1 loader.
 *
 * Verified scope (see docs/M2_BROWSER_HKEX.md):
 *  - one flat position-independent code page (no absolute addresses),
 *  - the kernel's register-only `int 0x80` ABI: 0 stack probe, 1 exit,
 *    2 unsigned report, 4 signed report, 3 bounded text report,
 *  - typed u32/u64/i32/i64 arithmetic with wrapping, checked division/shift,
 *    checked stack arrays, if/else, repeat/for, while, break/continue,
 *    bounded function calls and halt status.
 *
 * It is NOT a secure sandbox, does NOT validate arbitrary machine code and does
 * NOT load its output into the browser guest. Anything outside the schema or
 * outside the code-size limit fails closed instead of emitting a guess.
 */

export const HEADER_BYTES = 32;
export const MAX_CODE_BYTES = 4096 - HEADER_BYTES;
export const MAX_TEXT_BYTES = 96;
export const MAX_PARAMS = 4;
export const SCHEMA_VERSION = 2;
export const MAX_FUNCTIONS = 64;
export const MAX_FRAME_BYTES = 3072;
/* One struct declaration carries at most this many 8-byte field slots, the same
 * bound compiler/language.py enforces for every other backend. */
export const MAX_STRUCT_FIELDS = 8;
/* One document declares at most this many value structs, the same bound
 * compiler/language.py enforces. */
export const MAX_STRUCTS = 16;
/* M2-UX7-C2: bounded layout metadata (function/data/statement ranges) that lets
 * `site/live/inspect.mjs` decode these exact bytes into a readable listing.
 * The layout never changes the emitted machine code; it is a debug side table. */
export const LAYOUT_SCHEMA_VERSION = 1;
export const MAX_LAYOUT_SPANS = 4096;

export class BackendError extends Error {
  constructor(code, message) {
    super(message);
    this.name = 'BackendError';
    this.code = code;
  }
}

const fail = (code, message) => { throw new BackendError(code, message); };
const require = (condition, code, message) => { if (!condition) fail(code, message); };

/* ------------------------------------------------------------------ */
/* Register-only x86-64 encoder                                        */
/* ------------------------------------------------------------------ */

const RAX = 0, RCX = 1, RDX = 2, RBP = 5, RSP = 4, RSI = 6, RDI = 7;
/* R11 is the private aggregate-return pointer: a struct-returning call hands
 * the callee the address of the caller's block there, exactly as the direct
 * machine-code backend does. */
const R11 = 11;

const rex = (w, r, x, b) => 0x40 | (w ? 8 : 0) | (r ? 4 : 0) | (x ? 2 : 0) | (b ? 1 : 0);
/* Helpers accept either a bit width (32/64) or a boolean "wide" flag. */
const wide = bits => bits === 64 || bits === true;
const modrm = (mode, reg, rm) => (mode << 6) | ((reg & 7) << 3) | (rm & 7);

class Encoder {
  constructor() {
    this.buf = [];
    this.labels = new Map();
    this.fixups = [];
  }

  get length() { return this.buf.length; }

  u8(value) { this.buf.push(value & 0xff); }
  u32(value) {
    const v = value >>> 0;
    for (let index = 0; index < 4; index++) this.u8(v >>> (8 * index));
  }
  u64(value) {
    const v = BigInt.asUintN(64, BigInt(value));
    for (let index = 0; index < 8; index++) this.u8(Number((v >> BigInt(8 * index)) & 0xffn));
  }

  label(name) {
    if (this.labels.has(name)) fail('HKX_LABEL', 'duplicate code label');
    this.labels.set(name, this.length);
  }

  rel32(name) {
    this.fixups.push({ at: this.length, end: this.length + 4, name });
    this.u32(0);
  }

  resolve() {
    for (const fixup of this.fixups) {
      if (!this.labels.has(fixup.name)) fail('HKX_LABEL', 'unresolved code label');
      const displacement = this.labels.get(fixup.name) - fixup.end;
      if (displacement < -0x80000000 || displacement > 0x7fffffff) {
        fail('HKX_RANGE', 'relative displacement out of range');
      }
      const value = displacement >>> 0;
      this.buf[fixup.at] = value & 0xff;
      this.buf[fixup.at + 1] = (value >>> 8) & 0xff;
      this.buf[fixup.at + 2] = (value >>> 16) & 0xff;
      this.buf[fixup.at + 3] = (value >>> 24) & 0xff;
    }
    return Uint8Array.from(this.buf);
  }
}

function rexPrefix(enc, w, reg, base, index) {
  const value = rex(w ? 1 : 0, reg >= 8, index !== undefined && index >= 8, base >= 8);
  if (value !== 0x40) enc.u8(value);
}

function movRR(enc, dst, src, bits = 64) {
  rexPrefix(enc, wide(bits), src, dst);
  enc.u8(0x89);
  enc.u8(modrm(3, src, dst));
}

function aluRR(enc, opcode, dst, src, bits = 64) {
  rexPrefix(enc, wide(bits), src, dst);
  enc.u8(opcode);
  enc.u8(modrm(3, src, dst));
}

function aluImm8(enc, ext, dst, imm, bits = 64) {
  rexPrefix(enc, wide(bits), 0, dst);
  enc.u8(0x83);
  enc.u8(modrm(3, ext, dst));
  enc.u8(imm & 0xff);
}

function aluImm32(enc, ext, dst, imm, bits = 64) {
  rexPrefix(enc, wide(bits), 0, dst);
  enc.u8(0x81);
  enc.u8(modrm(3, ext, dst));
  enc.u32(imm);
}

function movRI(enc, dst, value) {
  const v = BigInt.asUintN(64, BigInt(value));
  if (v === 0n) {
    rexPrefix(enc, false, 0, dst);
    enc.u8(0x31);
    enc.u8(modrm(3, dst, dst));
  } else if (v <= 0xffffffffn) {
    rexPrefix(enc, false, 0, dst);
    enc.u8(0xb8 + (dst & 7));
    enc.u32(Number(v));
  } else {
    enc.u8(rex(1, 0, 0, dst >= 8));
    enc.u8(0xb8 + (dst & 7));
    enc.u64(v);
  }
}

/* [rbp + disp32] without an index register. */
function movRFromSlot(enc, dst, disp, bits = 64) {
  rexPrefix(enc, wide(bits), dst, 0);
  enc.u8(0x8b);
  enc.u8(modrm(2, dst, 4));
  enc.u8(0x25);
  enc.u32(disp);
}

function movSlotFromR(enc, src, disp, bits = 64) {
  rexPrefix(enc, wide(bits), src, 0);
  enc.u8(0x89);
  enc.u8(modrm(2, src, 4));
  enc.u8(0x25);
  enc.u32(disp);
}

const SCALE = new Map([[1, 0], [2, 1], [4, 2], [8, 3]]);

/* [rbp + index*scale + disp32]. */
function movRFromIndexed(enc, dst, index, scale, disp, bits = 64) {
  require(SCALE.has(scale), 'HKX_ENCODING', 'unsupported array element scale');
  rexPrefix(enc, wide(bits), dst, 0, index);
  enc.u8(0x8b);
  enc.u8(modrm(2, dst, 4));
  enc.u8((SCALE.get(scale) << 6) | ((index & 7) << 3) | 5);
  enc.u32(disp);
}

function movIndexedFromR(enc, index, scale, disp, src, bits = 64) {
  require(SCALE.has(scale), 'HKX_ENCODING', 'unsupported array element scale');
  rexPrefix(enc, wide(bits), src, 0, index);
  enc.u8(0x89);
  enc.u8(modrm(2, src, 4));
  enc.u8((SCALE.get(scale) << 6) | ((index & 7) << 3) | 5);
  enc.u32(disp);
}

function movIndexedZero(enc, index, scale, disp, bits = 64) {
  require(SCALE.has(scale), 'HKX_ENCODING', 'unsupported array element scale');
  rexPrefix(enc, wide(bits), 0, 0, index);
  enc.u8(0xc7);
  enc.u8(modrm(2, 0, 4));
  enc.u8((SCALE.get(scale) << 6) | ((index & 7) << 3) | 5);
  enc.u32(disp);
  enc.u32(0);
}

/* [base + disp8]: one 8-byte slot of a struct block named by an address. */
function movRFromBaseDisp(enc, dst, base, disp) {
  require(disp >= 0 && disp <= 127, 'HKX_ENCODING', 'struct slot displacement out of range');
  rexPrefix(enc, true, dst, base);
  enc.u8(0x8b);
  if ((base & 7) === (RSP & 7)) {
    enc.u8(modrm(1, dst, 4));
    enc.u8(0x20 | (base & 7));
  } else {
    enc.u8(modrm(1, dst, base));
  }
  enc.u8(disp);
}

function movBaseDispFromR(enc, base, disp, src) {
  require(disp >= 0 && disp <= 127, 'HKX_ENCODING', 'struct slot displacement out of range');
  rexPrefix(enc, true, src, base);
  enc.u8(0x89);
  if ((base & 7) === (RSP & 7)) {
    enc.u8(modrm(1, src, 4));
    enc.u8(0x20 | (base & 7));
  } else {
    enc.u8(modrm(1, src, base));
  }
  enc.u8(disp);
}

/* LEA reg, [rbp + disp32]. */
function leaDisp(enc, dst, disp) {
  rexPrefix(enc, true, dst, 0);
  enc.u8(0x8d);
  enc.u8(modrm(2, dst, 4));
  enc.u8(0x25);
  enc.u32(disp);
}

/* LEA reg, [base + index*scale + disp32]. */
function leaScaled(enc, dst, base, index, scale, disp) {
  require(SCALE.has(scale), 'HKX_ENCODING', 'unsupported address scale');
  rexPrefix(enc, true, dst, index, base);
  enc.u8(0x8d);
  enc.u8(modrm(2, dst, 4));
  enc.u8((SCALE.get(scale) << 6) | ((index & 7) << 3) | (base & 7));
  enc.u32(disp);
}

function leaRip(enc, dst, name) {
  rexPrefix(enc, true, dst, 0);
  enc.u8(0x8d);
  enc.u8(modrm(0, dst, 5));
  enc.rel32(name);
}

function imulRR(enc, dst, src, bits = 64) {
  rexPrefix(enc, wide(bits), dst, 0, src);
  enc.u8(0x0f);
  enc.u8(0xaf);
  enc.u8(modrm(3, dst, src));
}

function groupF7(enc, ext, reg, bits = 64) {
  rexPrefix(enc, wide(bits), 0, reg);
  enc.u8(0xf7);
  enc.u8(modrm(3, ext, reg));
}

function shiftCl(enc, ext, reg, bits = 64) {
  rexPrefix(enc, wide(bits), 0, reg);
  enc.u8(0xd3);
  enc.u8(modrm(3, ext, reg));
}

function incR(enc, reg, bits = 64) {
  rexPrefix(enc, wide(bits), 0, reg);
  enc.u8(0xff);
  enc.u8(modrm(3, 0, reg));
}

function movsxd(enc, dst, src) {
  rexPrefix(enc, true, dst, src);
  enc.u8(0x63);
  enc.u8(modrm(3, dst, src));
}

function movzxAlEax(enc) {
  enc.u8(0x0f);
  enc.u8(0xb6);
  enc.u8(modrm(3, RAX, RAX));
}

function pushR(enc, reg) {
  if (reg >= 8) enc.u8(0x41);
  enc.u8(0x50 + (reg & 7));
}

function popR(enc, reg) {
  if (reg >= 8) enc.u8(0x41);
  enc.u8(0x58 + (reg & 7));
}

function subRspImm(enc, value) {
  if (value <= 127) aluImm8(enc, 5, RSP, value);
  else aluImm32(enc, 5, RSP, value);
}

const CC = { o: 0, no: 1, b: 2, ae: 3, e: 4, ne: 5, be: 6, a: 7, s: 8, ns: 9,
             l: 12, ge: 13, le: 14, g: 15 };

function jcc(enc, condition, name) {
  enc.u8(0x0f);
  enc.u8(0x80 + CC[condition]);
  enc.rel32(name);
}

const jmp = (enc, name) => { enc.u8(0xe9); enc.rel32(name); };
const call = (enc, name) => { enc.u8(0xe8); enc.rel32(name); };
const ret = enc => enc.u8(0xc3);
const ud2 = enc => { enc.u8(0x0f); enc.u8(0x0b); };
const int80 = enc => { enc.u8(0xcd); enc.u8(0x80); };

/* ------------------------------------------------------------------ */
/* Layout metadata (display only; never part of the emitted bytes)     */
/* ------------------------------------------------------------------ */

const payloadBytes = hex => hex.match(/../g).map(pair => parseInt(pair, 16));

/* Printable, bounded preview of one text payload for the listing. */
export function textPreview(bytes, limit = 24) {
  let out = '';
  const shown = Math.min(bytes.length, limit);
  for (let index = 0; index < shown; index++) {
    const byte = bytes[index];
    if (byte === 10) out += '\\n';
    else if (byte === 9) out += '\\t';
    else if (byte >= 32 && byte <= 126) out += String.fromCharCode(byte);
    else out += '\\x' + byte.toString(16).padStart(2, '0');
  }
  return out + (bytes.length > shown ? '...' : '');
}

/* One short human label per statement kind, for source-linked listings. */
function statementSummary(stmt) {
  switch (stmt.kind) {
    case 'print_text': return 'text "' + textPreview(payloadBytes(stmt.payload_hex)) + '"';
    case 'print_value': return stmt.signed_output ? 'signed report' : 'unsigned report';
    case 'let': return 'let #' + stmt.binding.id;
    case 'set': return 'set #' + stmt.binding;
    case 'array_decl': {
      const type = stmt.binding.type;
      return 'array[' + (type && type.kind === 'array' ? type.length : '?') + '] = 0';
    }
    case 'struct_decl': {
      const type = stmt.binding.type;
      const count = type && type.kind === 'struct' ? type.fields.length : '?';
      return 'struct ' + (type && type.name ? type.name : '?') + ' (' + count + ' fields) = 0';
    }
    case 'set_field': return 'field write ' + String(stmt.field);
    case 'store': return 'array store';
    case 'if': return 'condition';
    case 'repeat': return stmt.source_form === 'for' ? 'for (' + stmt.count + ')' : 'repeat ' + stmt.count;
    case 'while': return 'while (max ' + stmt.max_iterations + ')';
    case 'break': return 'break';
    case 'continue': return 'continue';
    case 'return': return 'return';
    case 'call': return 'call';
    case 'halt': return 'exit ' + (stmt.code === null ? 0 : stmt.code);
    default: return String(stmt.kind);
  }
}

/* ------------------------------------------------------------------ */
/* IR validation                                                       */
/* ------------------------------------------------------------------ */

const INT_TYPES = new Set(['u32', 'u64', 'i32', 'i64']);
/* A bool is a condition, not a number, but its canonical form is one 8-byte
 * slot holding 1 (true) or 0 (false) — the same slot the C and native backends
 * use — so the browser carries it as a value of its own kind and never as an
 * integer that happens to be 0/1. */
const BOOL_TYPE = 'bool';
const boolInfo = () => ({ kind: 'int', bits: 64, signed: false, bool: true,
                          element: BOOL_TYPE });
const NAME_PATTERN = /^[A-Za-z_][A-Za-z0-9_]{0,63}$/;
/* M2-UX24: a value struct may nest another value struct by value. The front end
 * flattens that to one 8-byte slot per integer field and names the slot by its
 * dotted member path (inner.x), so a struct field name is 1..4 identifier
 * components. Nothing else in this backend changes: the slot, its index and its
 * type are the same values a flat field carries. */
const STRUCT_FIELD_PATTERN = /^[A-Za-z_][A-Za-z0-9_]{0,63}(?:\.[A-Za-z_][A-Za-z0-9_]{0,63}){0,3}$/;
const SLOT_BYTES = 8;
const isSignedType = type => type === 'i32' || type === 'i64';
const bitsOf = type => {
  if (type === 'u32' || type === 'i32') return 32;
  if (type === 'u64' || type === 'i64' || type === BOOL_TYPE) return 64;
  return fail('HKX_TYPE', 'unsupported IR value type: ' + String(type));
};

function checkIntType(type) {
  require(INT_TYPES.has(type), 'HKX_TYPE', 'expected a 32/64-bit integer type');
  return { kind: 'int', bits: bitsOf(type), signed: isSignedType(type), element: type };
}

function checkTypeRef(type) {
  require(type && typeof type === 'object', 'HKX_TYPE', 'missing type reference');
  if (type.kind === 'bool') return boolInfo();
  if (type.kind === 'int') return checkIntType(type.name);
  if (type.kind === 'struct') {
    /* M2-UX22: a value struct crosses into the browser as its declared field
     * list, because every field is one 8-byte slot with a canonical value.
     * An unknown field or a non-integer field type fails closed: the backend
     * never guesses a width or a layout. */
    require(typeof type.name === 'string' && NAME_PATTERN.test(type.name),
            'HKX_TYPE', 'bad struct name');
    require(Array.isArray(type.fields) && type.fields.length >= 1 &&
            type.fields.length <= MAX_STRUCT_FIELDS, 'HKX_TYPE',
            'a struct declares 1..' + MAX_STRUCT_FIELDS + ' fields');
    const names = new Set();
    const fields = [];
    for (const field of type.fields) {
      require(field && typeof field.name === 'string' &&
              STRUCT_FIELD_PATTERN.test(field.name),
              'HKX_TYPE', 'bad struct field name');
      require(!names.has(field.name), 'HKX_TYPE', 'duplicate struct field');
      names.add(field.name);
      /* A bool field keeps the same 8-byte slot and is read as a 0/1 value;
       * every other field is one of the four integer types. */
      const info = field.type && field.type.kind === 'bool' ? boolInfo()
        : checkIntType(field.type && field.type.name);
      fields.push({name: field.name, bits: info.bits, signed: info.signed,
                   type: info.element});
    }
    return {kind: 'struct', name: type.name, fields, size: SLOT_BYTES * fields.length};
  }
  require(type.kind === 'array', 'HKX_TYPE', 'unknown type reference kind');
  require(Number.isInteger(type.length) && type.length >= 1 && type.length <= 64,
          'HKX_TYPE', 'array length must be 1..64');
  if (type.element && typeof type.element === 'object') {
    /* M2-UX28: an array of value structs. One element is a whole block of
     * 8-byte slots, so the row stride is its field count and every access is
     * still one bounds-checked row plus one field slot. */
    const element = checkTypeRef(type.element);
    require(element.kind === 'struct' && element.fields.length >= 1,
            'HKX_TYPE', 'a struct array needs a declared struct element');
    return {kind: 'array', element, words: element.fields.length, bytes: SLOT_BYTES,
            bits: 64, length: type.length, struct: element};
  }
  const element = checkIntType(type.element);
  return { kind: 'array', element: type.element, bits: element.bits,
           signed: element.signed, bytes: element.bits / 8, length: type.length,
           words: 1, struct: null };
}

/* A whole struct value's type is published as ``struct:Name``; the slot table
 * itself is the document's ``structs`` list, resolved by the backend. */
const structTypeName = type =>
  (typeof type === 'string' && type.startsWith('struct:') ? type.slice(7) : null);

function validateBinding(binding, expectedKind) {
  require(binding && typeof binding === 'object', 'HKX_IR', 'missing binding');
  require(Number.isInteger(binding.id) && binding.id >= 0, 'HKX_IR', 'bad binding id');
  require(typeof binding.name === 'string' && binding.name.length <= 64,
          'HKX_IR', 'bad binding name');
  if (expectedKind) require(binding.kind === expectedKind, 'HKX_IR', 'unexpected binding kind');
  return { id: binding.id, name: binding.name, info: checkTypeRef(binding.type) };
}

function validateExpr(expr, depth = 0) {
  require(depth <= 64, 'HKX_IR', 'expression nesting exceeds the bounded limit');
  require(expr && typeof expr === 'object', 'HKX_IR', 'missing expression');
  const booleanResult = expr.kind === 'compare' || expr.kind === 'bool_op' || expr.kind === 'not';
  const structName = structTypeName(expr.type);
  if (structName !== null) {
    /* A whole struct value: its slots are addressed through the node, never a
     * register, so only the place kinds below can carry it. */
    require(/^[A-Za-z_][A-Za-z0-9_]{0,63}$/.test(structName), 'HKX_TYPE',
            'bad struct value type');
  } else if (booleanResult) require(expr.type === 'bool', 'HKX_TYPE', 'boolean operator must produce a bool');
  /* A stored bool is a value of the bool type, read from its 0/1 slot. */
  else if (expr.type === 'void') {
    require(expr.kind === 'call', 'HKX_TYPE', 'void is only a call result');
  } else if (expr.type !== BOOL_TYPE) checkIntType(expr.type);
  switch (expr.kind) {
    case 'literal': {
      require(typeof expr.value === 'string' && /^-?[0-9]{1,20}$/.test(expr.value),
              'HKX_IR', 'literal must be a bounded decimal string');
      const value = BigInt(expr.value);
      const bits = BigInt(bitsOf(expr.type));
      const limit = isSignedType(expr.type) ? (1n << (bits - 1n)) : (1n << bits);
      const low = isSignedType(expr.type) ? -limit : 0n;
      require(value >= low && value < limit, 'HKX_IR', 'literal outside its type range');
      return;
    }
    case 'var':
      require(Number.isInteger(expr.binding), 'HKX_IR', 'bad variable reference');
      return;
    case 'array_load':
      require(Number.isInteger(expr.array), 'HKX_IR', 'bad array reference');
      validateExpr(expr.index, depth + 1);
      return;
    case 'array_field':
      require(Number.isInteger(expr.array), 'HKX_IR', 'bad array reference');
      require(typeof expr.field === 'string' &&
              STRUCT_FIELD_PATTERN.test(expr.field),
              'HKX_IR', 'bad struct field name');
      require(Number.isInteger(expr.field_index) && expr.field_index >= 0 &&
              expr.field_index < MAX_STRUCT_FIELDS, 'HKX_IR', 'struct field index out of range');
      validateExpr(expr.index, depth + 1);
      return;
    case 'struct_field':
      require(Number.isInteger(expr.binding), 'HKX_IR', 'bad struct reference');
      require(typeof expr.field === 'string' &&
              STRUCT_FIELD_PATTERN.test(expr.field),
              'HKX_IR', 'bad struct field name');
      require(Number.isInteger(expr.index) && expr.index >= 0 &&
              expr.index < MAX_STRUCT_FIELDS, 'HKX_IR', 'struct field index out of range');
      return;
    case 'call':
      require(typeof expr.name === 'string', 'HKX_IR', 'bad call name');
      require(Array.isArray(expr.args) && expr.args.length <= MAX_PARAMS,
              'HKX_IR', 'calls are limited to four arguments');
      expr.args.forEach(arg => validateExpr(arg, depth + 1));
      return;
    case 'convert':
      validateExpr(expr.argument, depth + 1);
      return;
    case 'unary':
    case 'not':
      validateExpr(expr.operand, depth + 1);
      return;
    case 'binary':
    case 'compare':
      validateExpr(expr.left, depth + 1);
      validateExpr(expr.right, depth + 1);
      return;
    case 'bool_op':
      require(Array.isArray(expr.operands) && expr.operands.length >= 1 && expr.operands.length <= 8,
              'HKX_IR', 'boolean operation needs 1..8 operands');
      expr.operands.forEach(operand => validateExpr(operand, depth + 1));
      return;
    default:
      fail('HKX_IR', 'unsupported IR expression kind: ' + String(expr.kind));
  }
}

function validateStmt(stmt, depth = 0) {
  require(depth <= 64, 'HKX_IR', 'statement nesting exceeds the bounded limit');
  require(stmt && typeof stmt === 'object', 'HKX_IR', 'missing statement');
  const block = nodes => {
    require(Array.isArray(nodes), 'HKX_IR', 'missing statement block');
    nodes.forEach(node => validateStmt(node, depth + 1));
  };
  switch (stmt.kind) {
    case 'print_text':
      require(typeof stmt.payload_hex === 'string' && /^([0-9a-f]{2})*$/.test(stmt.payload_hex),
              'HKX_IR', 'bad text payload');
      require(stmt.payload_hex.length / 2 >= 1 &&
              stmt.payload_hex.length / 2 <= MAX_TEXT_BYTES, 'HKX_IR', 'text payload out of range');
      return;
    case 'print_value': validateExpr(stmt.value); return;
    case 'let': validateBinding(stmt.binding); validateExpr(stmt.value); return;
    case 'set':
      require(Number.isInteger(stmt.binding), 'HKX_IR', 'bad set target');
      validateExpr(stmt.value);
      return;
    case 'array_decl':
      require(validateBinding(stmt.binding).info.kind === 'array', 'HKX_IR', 'not an array');
      return;
    case 'struct_decl':
      require(validateBinding(stmt.binding).info.kind === 'struct', 'HKX_IR', 'not a struct');
      return;
    case 'set_field':
      require(Number.isInteger(stmt.binding), 'HKX_IR', 'bad struct target');
      require(typeof stmt.field === 'string' &&
              STRUCT_FIELD_PATTERN.test(stmt.field),
              'HKX_IR', 'bad struct field name');
      require(Number.isInteger(stmt.index) && stmt.index >= 0 &&
              stmt.index < MAX_STRUCT_FIELDS, 'HKX_IR', 'struct field index out of range');
      validateExpr(stmt.value);
      return;
    case 'store':
      require(Number.isInteger(stmt.array), 'HKX_IR', 'bad array reference');
      validateExpr(stmt.index);
      validateExpr(stmt.value);
      return;
    case 'array_set_field':
      require(Number.isInteger(stmt.array), 'HKX_IR', 'bad array reference');
      require(typeof stmt.field === 'string' &&
              STRUCT_FIELD_PATTERN.test(stmt.field),
              'HKX_IR', 'bad struct field name');
      require(Number.isInteger(stmt.field_index) && stmt.field_index >= 0 &&
              stmt.field_index < MAX_STRUCT_FIELDS, 'HKX_IR', 'struct field index out of range');
      validateExpr(stmt.index);
      validateExpr(stmt.value);
      return;
    case 'if': validateExpr(stmt.test); block(stmt.body); block(stmt.alternative); return;
    case 'repeat':
      require(Number.isInteger(stmt.count) && stmt.count >= 0 && stmt.count <= 4096,
              'HKX_IR', 'repeat count out of range');
      if (stmt.index) validateBinding(stmt.index);
      block(stmt.body);
      return;
    case 'while':
      require(Number.isInteger(stmt.max_iterations) && stmt.max_iterations >= 0 &&
              stmt.max_iterations <= 4096, 'HKX_IR', 'while cap out of range');
      validateExpr(stmt.test);
      block(stmt.body);
      return;
    case 'break':
    case 'continue':
      return;
    case 'return':
      /* A bare <return/> (value null) is the void function early return. */
      if (stmt.value !== null) validateExpr(stmt.value);
      return;
    case 'call':
      require(stmt.value && stmt.value.kind === 'call', 'HKX_IR', 'call statement needs a call');
      validateExpr(stmt.value);
      return;
    case 'halt':
      require(stmt.code === null || (Number.isInteger(stmt.code) && stmt.code >= 0 &&
              stmt.code <= 255), 'HKX_IR', 'halt status must be 0..255');
      return;
    default:
      fail('HKX_IR', 'unsupported IR statement kind: ' + String(stmt.kind));
  }
}

/* A value-returning function needs value= on every return; only a void
 * function may use the bare <return/> (value null) to return early. */
function checkReturnValues(nodes, returnType) {
  for (const node of nodes) {
    if (node.kind === 'return') {
      require((node.value === null) === (returnType === 'void'), 'HKX_IR',
              'return value does not match the function return type');
    } else if (node.kind === 'if') {
      checkReturnValues(node.body, returnType);
      checkReturnValues(node.alternative, returnType);
    } else if (node.kind === 'repeat' || node.kind === 'while') {
      checkReturnValues(node.body, returnType);
    }
  }
}

function validateIr(ir) {
  require(ir && typeof ir === 'object', 'HKX_IR', 'missing IR document');
  require(ir.schema_version === SCHEMA_VERSION, 'HKX_IR', 'unsupported IR schema version');
  require(ir.target === 'user', 'HKX_IR', 'only the native Ring3 user target is supported');
  require(Array.isArray(ir.entry) && Array.isArray(ir.functions),
          'HKX_IR', 'missing IR program body');
  require(ir.functions.length <= MAX_FUNCTIONS, 'HKX_IR', 'too many functions');
  require(typeof ir.source_sha256 === 'string' && /^[a-f0-9]{64}$/.test(ir.source_sha256),
          'HKX_IR', 'missing source hash');
  require(Array.isArray(ir.structs), 'HKX_IR', 'missing struct table');
  const structs = new Map();
  for (const declaration of ir.structs) {
    const info = checkTypeRef(declaration);
    require(info.kind === 'struct', 'HKX_IR', 'the struct table holds a non-struct');
    require(!structs.has(info.name), 'HKX_IR', 'duplicate struct declaration');
    structs.set(info.name, info);
  }
  require(structs.size <= MAX_STRUCTS, 'HKX_IR', 'too many struct declarations');
  ir.entry.forEach(node => validateStmt(node));
  const names = new Set();
  for (const fn of ir.functions) {
    require(fn && typeof fn.name === 'string' && /^[A-Za-z][A-Za-z0-9_]{0,63}$/.test(fn.name),
            'HKX_IR', 'bad function name');
    require(!names.has(fn.name), 'HKX_IR', 'duplicate function name');
    names.add(fn.name);
    require(Array.isArray(fn.params) && fn.params.length <= MAX_PARAMS,
            'HKX_IR', 'functions are limited to four parameters');
    fn.params.forEach(param => validateBinding(param, 'param'));
    const returnStruct = structTypeName(fn.return_type);
    if (returnStruct !== null) {
      require(structs.has(returnStruct), 'HKX_IR', 'return type is not a declared struct');
    } else if (fn.return_type !== BOOL_TYPE && fn.return_type !== 'void') checkIntType(fn.return_type);
    require(Array.isArray(fn.body), 'HKX_IR', 'missing function body');
    fn.body.forEach(node => validateStmt(node));
    checkReturnValues(fn.body, fn.return_type);
  }
  ir.structs = Array.from(structs.values());
  return ir;
}

/* ------------------------------------------------------------------ */
/* HKEX container                                                      */
/* ------------------------------------------------------------------ */

export function fnv1a(bytes) {
  let digest = 2166136261;
  /* Math.imul keeps the 32-bit multiply exact; a plain `*` loses precision
   * above 2^53 and would silently disagree with the kernel's checksum. */
  for (const byte of bytes) digest = Math.imul(digest ^ byte, 16777619) >>> 0;
  return digest >>> 0;
}

export function packHkex(code) {
  if (!(code instanceof Uint8Array)) fail('HKX_PACK', 'code must be bytes');
  if (code.length < 1 || code.length > MAX_CODE_BYTES) {
    fail('HKX_SIZE', 'code length must be 1..' + MAX_CODE_BYTES);
  }
  const image = new Uint8Array(HEADER_BYTES + code.length);
  image.set([0x48, 0x4b, 0x45, 0x58, 1, HEADER_BYTES, 0, 0], 0);
  const view = new DataView(image.buffer);
  view.setUint32(8, 0, true);
  view.setUint32(12, code.length, true);
  view.setUint32(16, fnv1a(code), true);
  image.set(code, HEADER_BYTES);
  return image;
}

/* Mirrors the kernel's HKEX checks: magic, version, header size, code offset
 * zero, single-page code length and the FNV-1a checksum. */
export function validateHkex(image) {
  const bytes = image instanceof Uint8Array ? image : new Uint8Array(image || []);
  if (bytes.length < HEADER_BYTES + 1) return { ok: false, reason: 'too short' };
  if (bytes[0] !== 0x48 || bytes[1] !== 0x4b || bytes[2] !== 0x45 || bytes[3] !== 0x58) {
    return { ok: false, reason: 'bad magic' };
  }
  if (bytes[4] !== 1) return { ok: false, reason: 'unsupported version' };
  if (bytes[5] !== HEADER_BYTES || bytes[6] !== 0 || bytes[7] !== 0) {
    return { ok: false, reason: 'unsupported header' };
  }
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  if (view.getUint32(8, true) !== 0) return { ok: false, reason: 'nonzero code offset' };
  const length = view.getUint32(12, true);
  const checksum = view.getUint32(16, true);
  if (length < 1 || length > MAX_CODE_BYTES) return { ok: false, reason: 'code length out of range' };
  if (bytes.length !== HEADER_BYTES + length) return { ok: false, reason: 'length mismatch' };
  const code = bytes.subarray(HEADER_BYTES, HEADER_BYTES + length);
  if (fnv1a(code) !== checksum) return { ok: false, reason: 'checksum mismatch' };
  return { ok: true, code, length, checksum };
}

/* ------------------------------------------------------------------ */
/* Code generation                                                     */
/* ------------------------------------------------------------------ */

let labelSerial = 0;
const newLabel = () => 'L' + (labelSerial++);
const align = (value, boundary) => Math.ceil(value / boundary) * boundary;

/* The child expressions of one expression node, for the few bounded walks this
 * backend does (scratch-block planning only). */
function expressionChildren(expr) {
  switch (expr.kind) {
    case 'array_load':
    case 'array_field':
      return [expr.index];
    case 'call':
      return expr.args || [];
    case 'convert':
      return [expr.argument];
    case 'unary':
    case 'not':
      return [expr.operand];
    case 'binary':
    case 'compare':
      return [expr.left, expr.right];
    case 'bool_op':
      return expr.operands || [];
    default:
      return [];
  }
}

class Backend {
  constructor(ir) {
    this.ir = validateIr(ir);
    this.enc = new Encoder();
    this.texts = [];
    this.functionLabels = new Map();
    this.slots = new Map();
    this.structs = new Map((ir.structs || []).map(info => [info.name, info]));
    this.functionReturn = new Map((ir.functions || []).map(fn => [fn.name, fn.return_type]));
    this.structScratch = new Map();
    this.returnSlot = null;
    this.abortLabel = newLabel();
    this.loops = [];
    this.epilogue = null;
    this.loopCursor = 0;
    this.loopLimit = 0;
    this.spans = [];
    this.functionRanges = [];
  }

  /* ---- frame layout ---- */

  layout(bindings, loopCount, structSlots = [], structReturn = false) {
    this.slots = new Map();
    this.structScratch = new Map();
    this.returnSlot = null;
    let cursor = 8;                       // [rbp-8, rbp) is the entry stack probe slot
    for (const binding of bindings) {
      const info = binding.info;
      const size = info.kind === 'array' ? align(info.length * info.words * SLOT_BYTES, 8) :
                   info.kind === 'struct' ? align(info.size, 8) : 8;
      cursor += size;
      this.slots.set(binding.id, { disp: -cursor, info });
    }
    for (const site of structSlots) {
      cursor += SLOT_BYTES * site.slots;
      this.structScratch.set(site.call, -cursor);
    }
    if (structReturn) {
      cursor += SLOT_BYTES;
      this.returnSlot = -cursor;
    }
    this.loopCursor = cursor;
    this.loopLimit = cursor + loopCount * 8;
    const frame = align(this.loopLimit + 8, 16);
    if (frame > MAX_FRAME_BYTES) fail('HKX_FRAME', 'stack frame exceeds the bounded stack page');
    return frame;
  }

  counterSlot() {
    this.loopCursor += 8;
    if (this.loopCursor > this.loopLimit) fail('HKX_FRAME', 'loop counters exceed the reserved frame');
    return -this.loopCursor;
  }

  slotOf(id) {
    const slot = this.slots.get(id);
    if (!slot) fail('HKX_IR', 'reference to an unknown binding');
    return slot;
  }

  /* One declared field of one struct binding. The index and the name must
   * agree with the exported type; a mismatch is an IR defect, not a guess. */
  structField(slot, index, name) {
    if (!slot.info || slot.info.kind !== 'struct') {
      fail('HKX_IR', 'field access on a non-struct binding');
    }
    if (!Number.isInteger(index) || index < 0 || index >= slot.info.fields.length) {
      fail('HKX_IR', 'struct field index outside the declared fields');
    }
    const field = slot.info.fields[index];
    /* A leaf names itself; a whole nested member such as ``r.tl`` names the run
     * of leaves that starts at this slot. */
    if (field.name !== name && !field.name.startsWith(name + '.')) {
      fail('HKX_IR', 'struct field index and name disagree');
    }
    return field;
  }

  /* Displacement of one 8-byte field slot inside its struct binding. */
  fieldDisp(slot, index) {
    return slot.disp + SLOT_BYTES * index;
  }

  /* One field of one element of a struct array: validated against the element
   * type the binding declares, never a guessed index. */
  arrayField(slot, index, name) {
    if (slot.info.kind !== 'array' || !slot.info.struct) {
      fail('HKX_IR', 'struct field access on a non-struct array');
    }
    const fields = slot.info.struct.fields;
    if (!Number.isInteger(index) || index < 0 || index >= fields.length) {
      fail('HKX_IR', 'struct field index outside the declared fields');
    }
    const field = fields[index];
    if (field.name !== name && !field.name.startsWith(name + '.')) {
      fail('HKX_IR', 'struct field index and name disagree');
    }
    return field;
  }

  /* One checked struct array row: leaves index*words in RAX. */
  elementIndex(expr, bounds, slot) {
    const enc = this.enc;
    if (slot.info.kind !== 'array' || !slot.info.struct) {
      fail('HKX_IR', 'struct element access on a non-struct array');
    }
    this.emitExpr(expr);
    if (bounds !== 'proven_by_literal') this.boundsCheck(slot.info.length);
    if (slot.info.words !== 1) {
      movRI(enc, RCX, slot.info.words);
      imulRR(enc, RAX, RCX);
    }
  }

  /* ---- whole struct values (M2-UX28) ---- */

  /* The declared slot table one ``struct:Name`` type names. */
  structInfo(type) {
    const name = structTypeName(type);
    if (name === null) fail('HKX_TYPE', 'expected a whole struct value type');
    const info = this.structs.get(name);
    if (!info) fail('HKX_TYPE', 'unknown struct value type: ' + name);
    return info;
  }

  /* The declared name of one struct value's type must name a declared struct
   * and agree with the place it reads; anything else fails closed. */
  structTypeName(expr) {
    return this.structInfo(expr.type).name;
  }

  /* Leave the address of one whole struct value in RAX. */
  emitStructAddress(expr) {
    const enc = this.enc;
    if (expr.kind === 'call') {
      const scratch = this.structScratch.get(expr);
      if (!Number.isInteger(scratch)) fail('HKX_IR', 'struct call site has no scratch block');
      const declared = this.functionReturn.get(expr.name);
      require(declared === expr.type, 'HKX_TYPE',
              'struct call result type disagrees with the function signature');
      this.emitCall(expr, scratch);
      leaDisp(enc, RAX, scratch);
      return;
    }
    if (expr.kind === 'var') {
      const slot = this.slotOf(expr.binding);
      require(slot.info.kind === 'struct' && slot.info.name === this.structTypeName(expr),
              'HKX_TYPE', 'struct value type disagrees with its binding');
      leaDisp(enc, RAX, slot.disp);
      return;
    }
    if (expr.kind === 'struct_field') {
      const slot = this.slotOf(expr.binding);
      require(slot.info.kind === 'struct', 'HKX_IR', 'field access on a non-struct binding');
      this.structField(slot, expr.index, expr.field);
      const slots = this.structInfo(expr.type).fields.length;
      require(expr.index + slots <= slot.info.fields.length, 'HKX_IR',
              'whole nested member runs past the declared slots');
      leaDisp(enc, RAX, this.fieldDisp(slot, expr.index));
      return;
    }
    if (expr.kind === 'array_load' || expr.kind === 'array_field') {
      const slot = this.slotOf(expr.array);
      this.elementIndex(expr.index, expr.bounds, slot);
      const offset = expr.kind === 'array_field' ? SLOT_BYTES * expr.field_index : 0;
      if (expr.kind === 'array_field') this.arrayField(slot, expr.field_index, expr.field);
      leaScaled(enc, RAX, RBP, RAX, SLOT_BYTES, slot.disp + offset);
      return;
    }
    fail('HKX_IR', 'expression does not denote a whole struct value: ' + String(expr.kind));
  }

  /* Copy one whole struct value slot by slot into a frame block (``disp``) or
   * into the address RAX already holds (``disp`` null). */
  emitStructCopy(source, disp, slots) {
    const enc = this.enc;
    if (disp === null) {
      pushR(enc, RAX);
      this.emitStructAddress(source);
      popR(enc, RCX);
      for (let slot = 0; slot < slots; slot++) {
        movRFromBaseDisp(enc, RDX, RAX, SLOT_BYTES * slot);
        movBaseDispFromR(enc, RCX, SLOT_BYTES * slot, RDX);
      }
      return;
    }
    this.emitStructAddress(source);
    for (let slot = 0; slot < slots; slot++) {
      movRFromBaseDisp(enc, RDX, RAX, SLOT_BYTES * slot);
      movSlotFromR(enc, RDX, disp + SLOT_BYTES * slot);
    }
  }

  /* ---- helpers ---- */

  normalize(type) {
    if (bitsOf(type) === 64) return;
    if (isSignedType(type)) movsxd(this.enc, RAX, RAX);
    else movRR(this.enc, RAX, RAX, 32);
  }

  trap() {
    call(this.enc, this.abortLabel);
    ud2(this.enc);
  }

  boundsCheck(length) {
    const enc = this.enc;
    const inside = newLabel();
    movRI(enc, RCX, length);
    aluRR(enc, 0x39, RAX, RCX);           // cmp rax, length
    jcc(enc, 'b', inside);                // unsigned below -> in range
    this.trap();
    enc.label(inside);
  }

  /* ---- expressions: result in RAX ---- */

  emitExpr(expr) {
    const enc = this.enc;
    if (structTypeName(expr.type) !== null) {
      fail('HKX_IR', 'a whole struct value has no scalar form: ' + expr.kind);
    }
    switch (expr.kind) {
      case 'literal':
        movRI(enc, RAX, expr.value);
        this.normalize(expr.type);
        return;
      case 'var': {
        const slot = this.slotOf(expr.binding);
        if (slot.info.kind === 'array') fail('HKX_IR', 'arrays must be indexed');
        if (slot.info.kind === 'struct') fail('HKX_IR', 'struct values have no scalar value');
        movRFromSlot(enc, RAX, slot.disp);
        this.normalize(expr.type);
        return;
      }
      case 'struct_field': {
        const slot = this.slotOf(expr.binding);
        const field = this.structField(slot, expr.index, expr.field);
        require(field.type === expr.type, 'HKX_TYPE', 'struct field type mismatch');
        movRFromSlot(enc, RAX, this.fieldDisp(slot, expr.index));
        this.normalize(expr.type);
        return;
      }
      case 'array_load': {
        const slot = this.slotOf(expr.array);
        if (slot.info.kind !== 'array') fail('HKX_IR', 'index applied to a non-array binding');
        if (slot.info.struct) fail('HKX_IR', 'a struct array element is not a scalar');
        this.emitExpr(expr.index);
        if (expr.bounds !== 'proven_by_literal') this.boundsCheck(slot.info.length);
        movRFromIndexed(enc, RAX, RAX, slot.info.bytes, slot.disp, slot.info.bits);
        this.normalize(expr.type);
        return;
      }
      case 'array_field': {
        const slot = this.slotOf(expr.array);
        const field = this.arrayField(slot, expr.field_index, expr.field);
        require(field.type === expr.type, 'HKX_TYPE', 'struct field type mismatch');
        this.elementIndex(expr.index, expr.bounds, slot);
        movRFromIndexed(enc, RAX, RAX, SLOT_BYTES,
                        slot.disp + SLOT_BYTES * expr.field_index);
        this.normalize(expr.type);
        return;
      }
      case 'call':
        this.emitCall(expr);
        return;
      case 'convert':
        this.emitExpr(expr.argument);
        this.normalize(expr.type);
        return;
      case 'unary': {
        this.emitExpr(expr.operand);
        if (expr.op === 'neg') {
          groupF7(enc, 3, RAX, bitsOf(expr.type));
        } else if (expr.op === 'invert') {
          require(!isSignedType(expr.type), 'HKX_UNSUPPORTED', 'bitwise not requires unsigned');
          groupF7(enc, 2, RAX, bitsOf(expr.type));
        } else if (expr.op !== 'pos') {
          fail('HKX_UNSUPPORTED', 'unknown unary operator: ' + String(expr.op));
        }
        this.normalize(expr.type);
        return;
      }
      case 'binary':
        return this.emitBinary(expr);
      case 'compare': {
        this.emitExpr(expr.left);
        pushR(enc, RAX);
        this.emitExpr(expr.right);
        movRR(enc, RCX, RAX);
        popR(enc, RAX);
        aluRR(enc, 0x39, RAX, RCX);
        const signed = isSignedType(expr.operand_type);
        const conditions = {
          '==': 'e', '!=': 'ne',
          '<': signed ? 'l' : 'b', '<=': signed ? 'le' : 'be',
          '>': signed ? 'g' : 'a', '>=': signed ? 'ge' : 'ae',
        };
        const condition = conditions[expr.op];
        if (!condition) fail('HKX_UNSUPPORTED', 'unknown comparison operator: ' + String(expr.op));
        enc.u8(0x0f);
        enc.u8(0x90 + CC[condition]);
        enc.u8(modrm(3, 0, RAX));
        movzxAlEax(enc);
        return;
      }
      case 'bool_op':
        return this.emitBool(expr);
      case 'not':
        this.emitExpr(expr.operand);
        aluImm8(enc, 6, RAX, 1);
        return;
      default:
        fail('HKX_UNSUPPORTED', 'unsupported IR expression kind: ' + String(expr.kind));
    }
  }

  emitBool(expr) {    const enc = this.enc;
    const isAnd = expr.op === 'and';
    if (!isAnd && expr.op !== 'or') fail('HKX_UNSUPPORTED', 'unknown boolean operator');
    const short = newLabel();
    const end = newLabel();
    for (const operand of expr.operands) {
      this.emitExpr(operand);
      aluRR(enc, 0x85, RAX, RAX);
      jcc(enc, isAnd ? 'e' : 'ne', short);
    }
    movRI(enc, RAX, isAnd ? 1 : 0);
    jmp(enc, end);
    enc.label(short);
    movRI(enc, RAX, isAnd ? 0 : 1);
    enc.label(end);
  }

  /* One private HTMLK call. A struct argument is the address of the caller's
   * slot block; a struct result is written through R11 into the caller's
   * scratch block, so no aggregate value ever lives in a register. */
  emitCall(expr, structReturn = null) {
    const enc = this.enc;
    require(this.functionLabels.has(expr.name), 'HKX_IR', 'call to an unknown function');
    const registers = [RDI, RSI, RDX, RCX];
    require(expr.args.length <= registers.length, 'HKX_IR', 'too many call arguments');
    for (const arg of expr.args) {
      if (structTypeName(arg.type) !== null) this.emitStructAddress(arg);
      else this.emitExpr(arg);
      pushR(enc, RAX);
    }
    for (let index = expr.args.length - 1; index >= 0; index--) popR(enc, registers[index]);
    if (structReturn !== null) leaDisp(enc, R11, structReturn);
    call(enc, this.functionLabels.get(expr.name));
    if (structTypeName(expr.type) === null && expr.type !== 'void') this.normalize(expr.type);
  }

  emitBinary(expr) {
    const enc = this.enc;
    const bits = bitsOf(expr.type);
    const w64 = bits === 64;
    const signed = isSignedType(expr.type);
    this.emitExpr(expr.left);
    pushR(enc, RAX);
    this.emitExpr(expr.right);
    movRR(enc, RCX, RAX);
    popR(enc, RAX);
    if (expr.op === '/' || expr.op === '%') {
      this.emitDivMod(expr, bits, signed);
      return;
    }
    if (expr.op === '<<' || expr.op === '>>') {
      require(!signed, 'HKX_UNSUPPORTED', 'shifts are defined for unsigned types only');
      const overshift = newLabel();
      const done = newLabel();
      aluImm32(enc, 7, RCX, bits);        // cmp rcx, width
      jcc(enc, 'ae', overshift);
      shiftCl(enc, expr.op === '<<' ? 4 : 5, RAX, w64);
      jmp(enc, done);
      enc.label(overshift);
      movRI(enc, RAX, 0);
      enc.label(done);
      this.normalize(expr.type);
      return;
    }
    if (expr.op === '*') {
      imulRR(enc, RAX, RCX, w64);
      this.normalize(expr.type);
      return;
    }
    const opcodes = { '+': 0x01, '-': 0x29, '&': 0x21, '|': 0x09, '^': 0x31 };
    if (!(expr.op in opcodes)) fail('HKX_UNSUPPORTED', 'unknown binary operator: ' + String(expr.op));
    if (expr.op === '&' || expr.op === '|' || expr.op === '^') {
      require(!signed, 'HKX_UNSUPPORTED', 'bitwise operations require unsigned types');
    }
    aluRR(enc, opcodes[expr.op], RAX, RCX, w64);
    this.normalize(expr.type);
  }

  emitDivMod(expr, bits, signed) {
    const enc = this.enc;
    const w64 = bits === 64;
    const isMod = expr.op === '%';
    aluRR(enc, 0x85, RCX, RCX);           // test rcx, rcx
    const nonzero = newLabel();
    jcc(enc, 'ne', nonzero);
    this.trap();
    enc.label(nonzero);
    const done = newLabel();
    if (signed) {
      const minusOne = newLabel();
      aluImm8(enc, 7, RCX, 0xff);         // cmp rcx, -1
      jcc(enc, 'e', minusOne);
      if (w64) enc.u8(0x48);
      enc.u8(0x99);                        // cqo / cdq
      groupF7(enc, 7, RCX, w64);           // idiv
      if (isMod) movRR(enc, RAX, RDX, bits);
      jmp(enc, done);
      enc.label(minusOne);
      if (isMod) movRI(enc, RAX, 0);
      else groupF7(enc, 3, RAX, w64);      // INT_MIN / -1 wraps to INT_MIN
    } else {
      movRI(enc, RDX, 0);                  // xor edx,edx clears all of RDX
      groupF7(enc, 6, RCX, w64);           // div rcx / ecx
      if (isMod) movRR(enc, RAX, RDX, bits);
    }
    enc.label(done);
    this.normalize(expr.type);
  }

  /* ---- statements ---- */

  emitStatements(nodes) {
    for (const node of nodes) this.emitStatement(node);
  }

  emitStatement(stmt) {
    const start = this.enc.length;
    this.emitStatementBody(stmt);
    const end = this.enc.length;
    if (end <= start) return;
    if (this.spans.length >= MAX_LAYOUT_SPANS) {
      fail('HKX_SIZE', 'statement trace exceeds the bounded layout limit');
    }
    this.spans.push({start, end,
                     line: Number.isInteger(stmt.pos?.line) ? stmt.pos.line : 0,
                     column: Number.isInteger(stmt.pos?.column) ? stmt.pos.column : 0,
                     kind: stmt.kind, detail: statementSummary(stmt)});
  }

  emitStatementBody(stmt) {
    const enc = this.enc;
    switch (stmt.kind) {
      case 'print_text': {
        const name = newLabel();
        const bytes = stmt.payload_hex.match(/../g).map(pair => parseInt(pair, 16));
        this.texts.push({ name, bytes });
        leaRip(enc, RDI, name);
        movRI(enc, RSI, bytes.length);
        movRI(enc, RAX, 3);
        int80(enc);
        return;
      }
      case 'print_value':
        this.emitExpr(stmt.value);
        movRR(enc, RDI, RAX);
        movRI(enc, RAX, stmt.signed_output ? 4 : 2);
        int80(enc);
        return;
      case 'let':
      case 'set': {
        const id = stmt.kind === 'let' ? stmt.binding.id : stmt.binding;
        const slot = this.slotOf(id);
        if (slot.info.kind === 'array') fail('HKX_IR', 'arrays cannot be assigned');
        if (slot.info.kind === 'struct') {
          this.emitStructCopy(stmt.value, slot.disp, slot.info.fields.length);
          return;
        }
        this.emitExpr(stmt.value);
        movSlotFromR(enc, RAX, slot.disp);
        return;
      }
      case 'struct_decl': {
        const slot = this.slotOf(stmt.binding.id);
        if (slot.info.kind !== 'struct') fail('HKX_IR', 'struct declaration without a struct type');
        /* Every field starts zero, exactly like the generated C's explicit
         * per-field stores and the native backend's zeroed slots. */
        movRI(enc, RAX, 0);
        for (let index = 0; index < slot.info.fields.length; index++) {
          movSlotFromR(enc, RAX, this.fieldDisp(slot, index));
        }
        return;
      }
      case 'set_field': {
        const slot = this.slotOf(stmt.binding);
        const field = this.structField(slot, stmt.index, stmt.field);
        if (structTypeName(stmt.value.type) !== null) {
          /* A whole nested member is one run of slots starting at its first
           * leaf, so a value copy is the same slot-by-slot move. */
          this.emitStructCopy(stmt.value, this.fieldDisp(slot, stmt.index),
                              this.structInfo(stmt.value.type).fields.length);
          return;
        }
        require(stmt.value.type === field.type, 'HKX_TYPE',
                'struct field write type mismatch');
        /* emitExpr already leaves the checked value in its canonical 64-bit
         * form (unsigned zero-extended, signed sign-extended), which is exactly
         * the form the C backend stores into the same slot. */
        this.emitExpr(stmt.value);
        movSlotFromR(enc, RAX, this.fieldDisp(slot, stmt.index));
        return;
      }
      case 'array_set_field': {
        const slot = this.slotOf(stmt.array);
        const field = this.arrayField(slot, stmt.field_index, stmt.field);
        if (structTypeName(stmt.value.type) !== null) {
          this.elementIndex(stmt.index, stmt.bounds, slot);
          leaScaled(enc, RAX, RBP, RAX, SLOT_BYTES,
                    slot.disp + SLOT_BYTES * stmt.field_index);
          this.emitStructCopy(stmt.value, null,
                              this.structInfo(stmt.value.type).fields.length);
          return;
        }
        require(stmt.value.type === field.type, 'HKX_TYPE',
                'struct field write type mismatch');
        this.elementIndex(stmt.index, stmt.bounds, slot);
        pushR(enc, RAX);
        this.emitExpr(stmt.value);
        movRR(enc, RDX, RAX);
        popR(enc, RAX);
        movIndexedFromR(enc, RAX, SLOT_BYTES,
                        slot.disp + SLOT_BYTES * stmt.field_index, RDX);
        return;
      }
      case 'array_decl': {
        const slot = this.slotOf(stmt.binding.id);
        if (slot.info.kind !== 'array') fail('HKX_IR', 'array declaration without an array type');
        const loop = newLabel();
        const done = newLabel();
        /* One element is one word, or one struct's whole slot run; the loop
         * zeroes every word, exactly like the C path's per-element stores. */
        const scale = slot.info.struct ? SLOT_BYTES : slot.info.bytes;
        const count = slot.info.length * slot.info.words;
        movRI(enc, RCX, 0);
        enc.label(loop);
        aluImm32(enc, 7, RCX, count);
        jcc(enc, 'ae', done);
        movIndexedZero(enc, RCX, scale, slot.disp, slot.info.struct ? 64 : slot.info.bits);
        incR(enc, RCX);
        jmp(enc, loop);
        enc.label(done);
        return;
      }
      case 'store': {
        const slot = this.slotOf(stmt.array);
        if (slot.info.kind !== 'array') fail('HKX_IR', 'store to a non-array binding');
        if (structTypeName(stmt.value.type) !== null) {
          /* One whole struct array element: checked row, then a slot copy. */
          this.elementIndex(stmt.index, stmt.bounds, slot);
          leaScaled(enc, RAX, RBP, RAX, SLOT_BYTES, slot.disp);
          this.emitStructCopy(stmt.value, null,
                              this.structInfo(stmt.value.type).fields.length);
          return;
        }
        if (slot.info.struct) fail('HKX_IR', 'store a whole struct value or one field');
        this.emitExpr(stmt.index);
        pushR(enc, RAX);
        this.emitExpr(stmt.value);
        movRR(enc, RDX, RAX);              // value (bounds check only clobbers RCX)
        popR(enc, RAX);                    // index
        if (stmt.bounds !== 'proven_by_literal') this.boundsCheck(slot.info.length);
        movIndexedFromR(enc, RAX, slot.info.bytes, slot.disp, RDX, slot.info.bits);
        return;
      }
      case 'if': {
        const alternative = newLabel();
        const done = newLabel();
        this.emitExpr(stmt.test);
        aluRR(enc, 0x85, RAX, RAX);
        jcc(enc, 'e', alternative);
        this.emitStatements(stmt.body);
        jmp(enc, done);
        enc.label(alternative);
        this.emitStatements(stmt.alternative);
        enc.label(done);
        return;
      }
      case 'repeat':
        return this.emitRepeat(stmt);
      case 'while':
        return this.emitWhile(stmt);
      case 'break': {
        const loop = this.loops[this.loops.length - 1];
        if (!loop) fail('HKX_IR', 'break outside a loop');
        jmp(enc, loop.breakLabel);
        return;
      }
      case 'continue': {
        const loop = this.loops[this.loops.length - 1];
        if (!loop) fail('HKX_IR', 'continue outside a loop');
        jmp(enc, loop.continueLabel);
        return;
      }
      case 'return':
        if (stmt.value === null) {
          /* Bare <return/> in a void function: jump straight to the epilogue. */
          if (!this.epilogue) fail('HKX_IR', 'return outside a function');
          jmp(enc, this.epilogue);
          return;
        }
        if (structTypeName(stmt.value.type) !== null) {
          if (this.returnSlot === null) fail('HKX_IR', 'struct return without a destination');
          movRFromSlot(enc, RAX, this.returnSlot);
          this.emitStructCopy(stmt.value, null,
                              this.structInfo(stmt.value.type).fields.length);
          if (!this.epilogue) fail('HKX_IR', 'return outside a function');
          jmp(enc, this.epilogue);
          return;
        }
        this.emitExpr(stmt.value);
        if (!this.epilogue) fail('HKX_IR', 'return outside a function');
        jmp(enc, this.epilogue);
        return;
      case 'call':
        this.emitExpr(stmt.value);
        return;
      case 'halt':
        movRI(enc, RDI, stmt.code === null ? 0 : stmt.code);
        movRI(enc, RAX, 1);
        int80(enc);
        ud2(enc);
        return;
      default:
        fail('HKX_UNSUPPORTED', 'unsupported IR statement kind: ' + String(stmt.kind));
    }
  }

  emitRepeat(stmt) {
    const enc = this.enc;
    const counter = this.counterSlot();
    const top = newLabel();
    const continueLabel = newLabel();
    const done = newLabel();
    movRI(enc, RAX, 0);
    movSlotFromR(enc, RAX, counter);
    enc.label(top);
    movRFromSlot(enc, RCX, counter);
    movRI(enc, RAX, stmt.count);
    aluRR(enc, 0x39, RCX, RAX);           // cmp counter, count
    jcc(enc, 'ae', done);
    if (stmt.index) {
      const slot = this.slotOf(stmt.index.id);
      const first = stmt.source_form === 'for' && Number.isInteger(stmt.first) ? stmt.first : 0;
      movRFromSlot(enc, RAX, counter);
      if (first !== 0) {
        movRI(enc, RCX, first);
        aluRR(enc, 0x01, RAX, RCX);
      }
      movSlotFromR(enc, RAX, slot.disp);
    }
    this.loops.push({ breakLabel: done, continueLabel });
    this.emitStatements(stmt.body);
    this.loops.pop();
    enc.label(continueLabel);
    movRFromSlot(enc, RAX, counter);
    movRI(enc, RCX, 1);
    aluRR(enc, 0x01, RAX, RCX);
    movSlotFromR(enc, RAX, counter);
    jmp(enc, top);
    enc.label(done);
  }

  emitWhile(stmt) {
    const enc = this.enc;
    const counter = this.counterSlot();
    const top = newLabel();
    const continueLabel = newLabel();
    const done = newLabel();
    movRI(enc, RAX, 0);
    movSlotFromR(enc, RAX, counter);
    enc.label(top);
    movRFromSlot(enc, RCX, counter);
    movRI(enc, RAX, stmt.max_iterations);
    aluRR(enc, 0x39, RCX, RAX);           // cmp counter, max
    jcc(enc, 'ae', done);
    this.emitExpr(stmt.test);
    aluRR(enc, 0x85, RAX, RAX);
    jcc(enc, 'e', done);
    this.loops.push({ breakLabel: done, continueLabel });
    this.emitStatements(stmt.body);
    this.loops.pop();
    enc.label(continueLabel);
    movRFromSlot(enc, RAX, counter);
    movRI(enc, RCX, 1);
    aluRR(enc, 0x01, RAX, RCX);
    movSlotFromR(enc, RAX, counter);
    jmp(enc, top);
    enc.label(done);
  }

  /* ---- functions ---- */

  emitFunction(label, params, body, frame, isEntry, displayName = '?') {
    const enc = this.enc;
    const entry = enc.length;
    enc.label(label);
    pushR(enc, RBP);
    movRR(enc, RBP, RSP);
    if (frame > 0) subRspImm(enc, frame);
    if (this.returnSlot !== null) {
      /* The caller's block address for a struct return arrives in R11; keep it
       * in the frame so a nested struct-returning call cannot lose it. */
      movSlotFromR(enc, R11, this.returnSlot);
    }
    if (isEntry) {
      movRI(enc, RAX, 0x1234);
      movSlotFromR(enc, RAX, -8);
      movRFromSlot(enc, RAX, -8);
      movRI(enc, RCX, 0x1234);
      aluRR(enc, 0x39, RAX, RCX);
      const probeOk = newLabel();
      jcc(enc, 'e', probeOk);
      this.trap();
      enc.label(probeOk);
      movRI(enc, RDI, 0x1234);
      movRI(enc, RAX, 0);
      int80(enc);
    }
    const registers = [RDI, RSI, RDX, RCX];
    params.forEach((param, index) => {
      const slot = this.slotOf(param.id);
      if (slot.info.kind === 'struct') {
        /* A struct parameter arrives as the address of the caller's slots; the
         * callee copies every slot into its own frame before any statement, so
         * it owns the value exactly as C copies a struct argument. */
        for (let field = 0; field < slot.info.fields.length; field++) {
          movRFromBaseDisp(enc, RAX, registers[index], SLOT_BYTES * field);
          movSlotFromR(enc, RAX, slot.disp + SLOT_BYTES * field);
        }
        return;
      }
      movSlotFromR(enc, registers[index], slot.disp);
    });
    const epilogue = newLabel();
    const savedEpilogue = this.epilogue;
    this.epilogue = epilogue;
    this.emitStatements(body);
    enc.label(epilogue);
    movRR(enc, RSP, RBP);
    popR(enc, RBP);
    ret(enc);
    this.functionRanges.push({name: displayName, label, entry, end: enc.length});
    this.epilogue = savedEpilogue;
  }

  /* ---- program ---- */

  collectBindings(nodes) {
    const list = [];
    const seen = new Set();
    const add = binding => {
      const info = validateBinding(binding);
      if (seen.has(info.id)) return;
      seen.add(info.id);
      list.push(info);
    };
    const walk = block => {
      for (const node of block) {
        if (node.kind === 'let' || node.kind === 'array_decl' || node.kind === 'struct_decl') add(node.binding);
        else if (node.kind === 'repeat' && node.index) add(node.index);
        if (node.kind === 'if') { walk(node.body); walk(node.alternative); }
        else if (node.kind === 'repeat' || node.kind === 'while') walk(node.body);
      }
    };
    walk(nodes);
    return list.sort((a, b) => a.id - b.id);
  }

  countLoops(nodes) {
    let total = 0;
    for (const node of nodes) {
      if (node.kind === 'repeat' || node.kind === 'while') {
        total += 1 + this.countLoops(node.body);
      } else if (node.kind === 'if') {
        total += this.countLoops(node.body) + this.countLoops(node.alternative);
      }
    }
    return total;
  }

  /* Every struct-returning call in one body, each with the block it needs: a
   * struct value is never a register, so the callee writes its result into the
   * caller's frame through R11. */
  structCallSites(nodes) {
    const sites = [];
    const seen = new Set();
    const note = expr => {
      if (!expr || typeof expr !== 'object') return;
      if (expr.kind === 'call' && structTypeName(expr.type) !== null && !seen.has(expr)) {
        seen.add(expr);
        sites.push({call: expr, slots: this.structInfo(expr.type).fields.length});
      }
      for (const child of expressionChildren(expr)) note(child);
    };
    const walk = block => {
      for (const node of block) {
        if (node.value) note(node.value);
        if (node.test) note(node.test);
        if (node.index && typeof node.index === 'object') note(node.index);
        if (node.kind === 'if') {
          walk(node.body);
          walk(node.alternative);
        } else if (node.kind === 'repeat' || node.kind === 'while') {
          walk(node.body);
        }
      }
    };
    walk(nodes);
    return sites;
  }

  /* ---- layout side table ---- */

  /* Ranges of the real bytes that were just emitted. `inspect.mjs` decodes only
   * `[0, dataStart)` as code and shows text payloads as data, so a listing can
   * never present payload bytes as instructions or the reverse. */
  buildLayout(codeBytes) {
    const offsetOf = name => {
      const value = this.enc.labels.get(name);
      if (!Number.isInteger(value)) fail('HKX_LAYOUT', 'missing code label ' + name);
      return value;
    };
    const functions = this.functionRanges.map(range => ({
      name: range.name, entry: range.entry, end: range.end,
    }));
    const data = this.texts.map(text => {
      const start = offsetOf(text.name);
      return {start, end: start + text.bytes.length, preview: textPreview(text.bytes)};
    });
    const dataStart = data.length ? data[0].start : codeBytes;
    let cursor = dataStart;
    for (const range of data) {
      if (range.start !== cursor || range.end <= range.start) {
        fail('HKX_LAYOUT', 'text payloads must be one contiguous tail range');
      }
      cursor = range.end;
    }
    if (cursor !== codeBytes) fail('HKX_LAYOUT', 'text payload range must end the code page');
    for (const fn of functions) {
      if (fn.entry < 0 || fn.end > dataStart || fn.end <= fn.entry) {
        fail('HKX_LAYOUT', 'function range outside the executable code');
      }
    }
    for (const span of this.spans) {
      if (span.start < 0 || span.end > dataStart || span.end <= span.start) {
        fail('HKX_LAYOUT', 'statement span outside the executable code');
      }
    }
    return {schema: LAYOUT_SCHEMA_VERSION, code_bytes: codeBytes, data_start: dataStart,
            functions, data, spans: this.spans};
  }

  compile() {
    const enc = this.enc;
    for (const fn of this.ir.functions) this.functionLabels.set(fn.name, newLabel());
    const entryLabel = newLabel();

    // Offset zero: only PC-relative entry call, exactly like user_program_entry.S.
    call(enc, entryLabel);
    ud2(enc);

    for (const fn of this.ir.functions) {
      const params = fn.params.map(param => validateBinding(param, 'param'));
      const bindings = [...params, ...this.collectBindings(fn.body)];
      const sites = this.structCallSites(fn.body);
      const structReturn = structTypeName(fn.return_type) !== null;
      const frame = this.layout(bindings, this.countLoops(fn.body), sites, structReturn);
      this.emitFunction(this.functionLabels.get(fn.name), params, fn.body, frame, false, fn.name);
    }

    const entryFrame = this.layout(this.collectBindings(this.ir.entry),
                                  this.countLoops(this.ir.entry),
                                  this.structCallSites(this.ir.entry), false);
    this.emitFunction(entryLabel, [], this.ir.entry, entryFrame, true, '<entry>');

    // Shared trap: bounded protocol-error exit status 99, then UD2.
    enc.label(this.abortLabel);
    movRI(enc, RDI, 0);
    movRI(enc, RAX, 99);
    int80(enc);
    ud2(enc);

    for (const text of this.texts) {
      enc.label(text.name);
      for (const byte of text.bytes) enc.u8(byte);
    }

    const code = enc.resolve();
    if (code.length > MAX_CODE_BYTES) {
      fail('HKX_SIZE', 'generated code exceeds the single user page (' + code.length + ' bytes)');
    }
    return code;
  }
}

/* Compile one exported IR document to a real HKEX image plus metadata. */
export function compileIrToHkex(ir) {
  const backend = new Backend(ir);
  const code = backend.compile();
  const image = packHkex(code);
  const checked = validateHkex(image);
  if (!checked.ok) fail('HKX_PACK', 'generated image failed validation: ' + checked.reason);
  return {
    schema_version: SCHEMA_VERSION,
    source_sha256: backend.ir.source_sha256,
    code_bytes: code.length,
    image_bytes: image.length,
    code_fnv1a: fnv1a(code),
    code,
    image,
    layout: backend.buildLayout(code.length),
  };
}
