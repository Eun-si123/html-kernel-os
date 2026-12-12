/* M2-UX7-C2 — read back the REAL machine code the browser backend emitted.
 *
 * `site/live/x86.mjs` produces genuine x86-64 bytes plus a bounded layout side
 * table (function ranges, text-payload ranges, statement spans). This module
 * decodes those exact bytes into an instruction listing and links diagnostics
 * back to the editor line. It is a decoder, not an emulator: it never executes
 * anything, never prints guest output and never guesses an unknown encoding.
 *
 * Fail closed: only the instruction forms `x86.mjs` actually emits are decoded.
 * Any other byte pattern, an out-of-range layout range or a control-flow target
 * that does not land on an instruction boundary rejects the whole listing
 * instead of describing bytes the generator cannot produce.
 *
 * Pure module: no DOM, no fetch, no eval. Tested from Node under
 * `tests/test_public_browser_compiler.py`, including a differential check of
 * instruction boundaries against GNU objdump.
 */

export const LISTING_SCHEMA_VERSION = 1;
export const MAX_CODE_PAGE_BYTES = 4096 - 32;
export const MAX_INSTRUCTIONS = 2048;
export const MAX_DIAGNOSTIC_LINE_CHARS = 160;
/* Widest instruction this generator emits is 11 bytes (`c7` with SIB, disp32
 * and imm32). The listing pads the byte column to that width. */
const BYTE_COLUMN_BYTES = 11;

const REG64 = ['rax', 'rcx', 'rdx', 'rbx', 'rsp', 'rbp', 'rsi', 'rdi'];
const REG32 = ['eax', 'ecx', 'edx', 'ebx', 'esp', 'ebp', 'esi', 'edi'];
const REG8 = ['al', 'cl', 'dl', 'bl', 'spl', 'bpl', 'sil', 'dil'];
const EXT64 = ['r8', 'r9', 'r10', 'r11', 'r12', 'r13', 'r14', 'r15'];
const EXT32 = ['r8d', 'r9d', 'r10d', 'r11d', 'r12d', 'r13d', 'r14d', 'r15d'];
const EXT8 = ['r8b', 'r9b', 'r10b', 'r11b', 'r12b', 'r13b', 'r14b', 'r15b'];

function registerName(index, size) {
  if (index < 8) return size === 8 ? REG8[index] : size === 32 ? REG32[index] : REG64[index];
  const extended = index - 8;
  return size === 8 ? EXT8[extended] : size === 32 ? EXT32[extended] : EXT64[extended];
}

class ListingError extends Error {
  constructor(message) {
    super(message);
    this.name = 'ListingError';
  }
}
const reject = message => { throw new ListingError(message); };

const ALU_BY_OPCODE = new Map([
  [0x01, 'add'], [0x09, 'or'], [0x21, 'and'], [0x29, 'sub'],
  [0x31, 'xor'], [0x39, 'cmp'], [0x85, 'test'],
]);
const ALU_BY_EXT = ['add', 'or', 'adc', 'sbb', 'and', 'sub', 'xor', 'cmp'];
/* Full 0x80..0x8f / 0x90..0x9f tables, in hardware order: the parity rows are
 * never emitted by the generator, but a missing entry would silently rename a
 * later condition (a real defect this differential test caught). */
const JCC = ['jo', 'jno', 'jb', 'jae', 'je', 'jne', 'jbe', 'ja',
             'js', 'jns', 'jp', 'jnp', 'jl', 'jge', 'jle', 'jg'];
const SETCC = ['seto', 'setno', 'setb', 'setae', 'sete', 'setne', 'setbe', 'seta',
               'sets', 'setns', 'setp', 'setnp', 'setl', 'setge', 'setle', 'setg'];
/* Kernel ABI ids documented in docs/M2_BROWSER_HKEX.md and boot/user_probe.c. */
export const SYSCALL_NAMES = new Map([
  [0, 'stack probe'], [1, 'exit status'], [2, 'unsigned report'],
  [3, 'text report'], [4, 'signed report'], [99, 'protocol abort'],
]);

const hex = (value, width = 4) => '0x' + (value >>> 0).toString(16).padStart(width, '0');
const signedHex = value => value < 0 ? '-0x' + (-value).toString(16) : '+0x' + value.toString(16);
const dispSuffix = value => value === 0 ? '' : signedHex(value);

function hexBytes(bytes) {
  return Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join(' ');
}

/* Decode exactly one instruction at `at`; returns its length and rendering. */
function decodeInstruction(code, at) {
  const start = at;
  const need = count => {
    if (at + count > code.length) reject('truncated instruction at ' + hex(start));
  };
  const readU8 = () => { need(1); return code[at++]; };
  const readU32 = () => {
    need(4);
    const value = (code[at] | (code[at + 1] << 8) | (code[at + 2] << 16) | (code[at + 3] << 24)) >>> 0;
    at += 4;
    return value;
  };
  const readI32 = () => readU32() | 0;
  const readI8 = () => { const value = readU8(); return value < 0x80 ? value : value - 0x100; };
  const readU64 = () => {
    need(8);
    let value = 0n;
    for (let index = 7; index >= 0; index--) value = (value << 8n) | BigInt(code[at + index]);
    at += 8;
    return value;
  };

  let rex = 0;
  if ((code[at] & 0xf0) === 0x40) {
    rex = code[at];
    at += 1;
    if ((code[at] & 0xf0) === 0x40) reject('multiple REX prefixes at ' + hex(start));
  }
  const wide = (rex & 8) !== 0;
  const rexR = (rex & 4) !== 0;
  const rexX = (rex & 2) !== 0;
  const rexB = (rex & 1) !== 0;
  const size = wide ? 64 : 32;

  /* ModRM/SIB forms emitted by the generator only:
   *   mod=3 register, [rbp+disp8|disp32], [rbp+index*scale+disp32],
   *   and RIP-relative [rip+disp32] for `lea`. */
  const parseRM = (operandSize, allowRip) => {
    const modrm = readU8();
    const mode = modrm >> 6;
    const ext = (modrm >> 3) & 7;
    const rmField = modrm & 7;
    const reg = ext | (rexR ? 8 : 0);
    if (mode === 3) {
      return { ext, reg, register: registerName(rmField | (rexB ? 8 : 0), operandSize),
               memory: null, dataTarget: null };
    }
    if (rmField === 4) {
      const sib = readU8();
      const scale = 1 << (sib >> 6);
      const indexField = (sib >> 3) & 7;
      const baseField = sib & 7;
      if (baseField !== 5) reject('unsupported SIB base at ' + hex(start));
      if (mode !== 1 && mode !== 2) reject('unsupported SIB displacement at ' + hex(start));
      const index = indexField === 4 && !rexX ? null : registerName(indexField | (rexX ? 8 : 0), 64);
      const disp = mode === 1 ? readI8() : readI32();
      const memory = '[rbp' + (index === null ? '' : '+' + index + (scale === 1 ? '' : '*' + scale)) +
        dispSuffix(disp) + ']';
      return { ext, reg, register: null, memory, dataTarget: null };
    }
    if (mode === 0 && rmField === 5) {
      if (!allowRip) reject('unexpected RIP-relative operand at ' + hex(start));
      const disp = readI32();
      return { ext, reg, register: null, memory: '[rip' + dispSuffix(disp) + ']',
                dataTarget: at + disp };
    }
    reject('unsupported addressing mode at ' + hex(start));
  };

  const operandOf = rm => rm.memory === null ? rm.register : rm.memory;
  let mnemonic = '';
  let operands = '';
  let branch = null;
  let dataTarget = null;
  let eaxImm = null;

  const opcode = readU8();
  if (opcode >= 0x50 && opcode <= 0x57) {
    mnemonic = 'push';
    operands = registerName((opcode - 0x50) | (rexB ? 8 : 0), 64);
  } else if (opcode >= 0x58 && opcode <= 0x5f) {
    mnemonic = 'pop';
    operands = registerName((opcode - 0x58) | (rexB ? 8 : 0), 64);
  } else if (opcode >= 0xb8 && opcode <= 0xbf) {
    const reg = (opcode - 0xb8) | (rexB ? 8 : 0);
    /* Intel/GNU name for the 64-bit immediate form; objdump agrees. */
    mnemonic = wide ? 'movabs' : 'mov';
    if (wide) {
      const value = readU64();
      operands = registerName(reg, 64) + ', 0x' + value.toString(16);
    } else {
      const value = readU32();
      operands = registerName(reg, 32) + ', ' + hex(value);
      if (reg === 0) eaxImm = value;
    }
  } else if (ALU_BY_OPCODE.has(opcode)) {
    const rm = parseRM(size, false);
    mnemonic = ALU_BY_OPCODE.get(opcode);
    const source = registerName(rm.reg, size);
    operands = operandOf(rm) + ', ' + source;
    /* `xor eax, eax` provably sets EAX to zero; no other form is inferred. */
    if (mnemonic === 'xor' && !wide && rm.register === 'eax' && source === 'eax') eaxImm = 0;
  } else {
    switch (opcode) {
      case 0x89: {
        const rm = parseRM(size, false);
        mnemonic = 'mov';
        operands = operandOf(rm) + ', ' + registerName(rm.reg, size);
        break;
      }
      case 0x8b: {
        const rm = parseRM(size, false);
        mnemonic = 'mov';
        operands = registerName(rm.reg, size) + ', ' + operandOf(rm);
        break;
      }
      case 0x83: {
        const rm = parseRM(size, false);
        const imm = readI8();
        mnemonic = ALU_BY_EXT[rm.ext];
        operands = operandOf(rm) + ', ' + (imm < 0 ? '-0x' + (-imm).toString(16) : hex(imm, 2));
        break;
      }
      case 0x81: {
        const rm = parseRM(size, false);
        const imm = readI32();
        mnemonic = ALU_BY_EXT[rm.ext];
        operands = operandOf(rm) + ', ' + (imm < 0 ? '-0x' + (-imm).toString(16) : hex(imm));
        break;
      }
      case 0xc7: {
        const rm = parseRM(size, false);
        if (rm.ext !== 0) reject('unsupported 0xc7 group at ' + hex(start));
        const imm = readI32();
        mnemonic = 'mov';
        operands = operandOf(rm) + ', ' + (imm < 0 ? '-0x' + (-imm).toString(16) : hex(imm));
        break;
      }
      case 0x8d: {
        const rm = parseRM(64, true);
        mnemonic = 'lea';
        operands = registerName(rm.reg, 64) + ', ' + operandOf(rm);
        dataTarget = rm.dataTarget;
        break;
      }
      case 0x63: {
        if (!wide) reject('movsxd without REX.W at ' + hex(start));
        const rm = parseRM(32, false);
        mnemonic = 'movsxd';
        operands = registerName(rm.reg, 64) + ', ' + operandOf(rm);
        break;
      }
      case 0xf7: {
        const rm = parseRM(size, false);
        const names = {2: 'not', 3: 'neg', 6: 'div', 7: 'idiv'};
        mnemonic = names[rm.ext];
        if (!mnemonic) reject('unsupported 0xf7 group at ' + hex(start));
        operands = operandOf(rm);
        break;
      }
      case 0xd3: {
        const rm = parseRM(size, false);
        const names = {4: 'shl', 5: 'shr'};
        mnemonic = names[rm.ext];
        if (!mnemonic) reject('unsupported 0xd3 group at ' + hex(start));
        operands = operandOf(rm) + ', cl';
        break;
      }
      case 0xff: {
        const rm = parseRM(size, false);
        if (rm.ext !== 0) reject('unsupported 0xff group at ' + hex(start));
        mnemonic = 'inc';
        operands = operandOf(rm);
        break;
      }
      case 0xe8: {
        const disp = readI32();
        mnemonic = 'call';
        branch = at + disp;
        operands = '+0x' + branch.toString(16).padStart(4, '0');
        break;
      }
      case 0xe9: {
        const disp = readI32();
        mnemonic = 'jmp';
        branch = at + disp;
        operands = '+0x' + branch.toString(16).padStart(4, '0');
        break;
      }
      case 0xc3:
        mnemonic = 'ret';
        break;
      case 0x99:
        mnemonic = wide ? 'cqo' : 'cdq';
        break;
      case 0xcd: {
        const vector = readU8();
        if (vector !== 0x80) reject('unsupported software interrupt at ' + hex(start));
        mnemonic = 'int';
        operands = '0x80';
        break;
      }
      case 0x0f: {
        const second = readU8();
        if (second === 0x0b) {
          mnemonic = 'ud2';
        } else if (second === 0xaf) {
          const rm = parseRM(size, false);
          mnemonic = 'imul';
          operands = registerName(rm.reg, size) + ', ' + operandOf(rm);
        } else if (second === 0xb6) {
          const rm = parseRM(8, false);
          mnemonic = 'movzx';
          operands = registerName(rm.reg, size) + ', ' + operandOf(rm);
        } else if (second >= 0x80 && second <= 0x8f) {
          const disp = readI32();
          mnemonic = JCC[second - 0x80];
          branch = at + disp;
          operands = '+0x' + branch.toString(16).padStart(4, '0');
        } else if (second >= 0x90 && second <= 0x9f) {
          const rm = parseRM(8, false);
          mnemonic = SETCC[second - 0x90];
          operands = operandOf(rm);
        } else {
          reject('unsupported 0x0f opcode at ' + hex(start));
        }
        break;
      }
      default:
        reject('unsupported opcode 0x' + opcode.toString(16) +
               ' at ' + hex(start));
    }
  }
  if (at <= start) reject('zero-length instruction at ' + hex(start));
  return { offset: start, length: at - start, mnemonic,
           text: mnemonic + (operands ? ' ' + operands : ''),
           operands, branch, dataTarget, eaxImm };
}

/* Innermost statement span covering each instruction start. */
function spanFor(spans, offset) {
  let best = null;
  for (const span of spans) {
    if (offset < span.start || offset >= span.end) continue;
    if (best === null || (span.end - span.start) < (best.end - best.start)) best = span;
  }
  return best;
}

function boundedRanges(layout, codeBytes) {
  if (!layout || typeof layout !== 'object') reject('missing layout');
  if (layout.schema !== LISTING_SCHEMA_VERSION) reject('unsupported layout schema');
  if (layout.code_bytes !== codeBytes) reject('layout code length mismatch');
  for (const key of ['functions', 'data', 'spans']) {
    if (!Array.isArray(layout[key])) reject('layout is missing ' + key);
  }
  if (layout.spans.length > 4096) reject('layout span count exceeds the bound');
  if (layout.functions.length > 65) reject('layout function count exceeds the bound');
  const integers = (value, low, high) => Number.isInteger(value) && value >= low && value <= high;
  const functions = layout.functions.map(entry => {
    if (!entry || typeof entry.name !== 'string' || entry.name.length > 64)
      reject('layout function name is invalid');
    if (!integers(entry.entry, 0, codeBytes) || !integers(entry.end, 0, codeBytes))
      reject('layout function range is out of bounds');
    if (entry.end < entry.entry) reject('layout function range is reversed');
    return { name: entry.name, entry: entry.entry, end: entry.end };
  });
  const data = layout.data.map(range => {
    if (!range || !integers(range.start, 0, codeBytes) || !integers(range.end, 0, codeBytes))
      reject('layout data range is out of bounds');
    if (range.end <= range.start) reject('layout data range is empty');
    const preview = typeof range.preview === 'string' ? range.preview.slice(0, 64) : '';
    return { start: range.start, end: range.end, preview };
  });
  const spans = layout.spans.map(span => {
    if (!span || !integers(span.start, 0, codeBytes) || !integers(span.end, 0, codeBytes))
      reject('layout statement span is out of bounds');
    if (span.end <= span.start) reject('layout statement span is empty');
    const line = integers(span.line, 0, 1e6) ? span.line : 0;
    const kind = typeof span.kind === 'string' ? span.kind.slice(0, 32) : '';
    const detail = typeof span.detail === 'string' ? span.detail.slice(0, 64) : '';
    return { start: span.start, end: span.end, line, kind, detail };
  });
  return { functions, data, spans };
}

/* Decode the whole executable range; reject anything the generator cannot emit. */
export function decodeCodePage(code, layout) {
  try {
    if (!(code instanceof Uint8Array)) {
      if (!(code instanceof ArrayBuffer)) reject('code must be bytes');
      code = new Uint8Array(code);
    }
    if (code.length < 1 || code.length > MAX_CODE_PAGE_BYTES) reject('code page size out of range');
    const ranges = boundedRanges(layout, code.length);
    const dataStart = ranges.data.length ? ranges.data[0].start : code.length;
    if (dataStart < 1) reject('data range starts before the executable code');
    let cursor = dataStart;
    for (const range of ranges.data) {
      if (range.start !== cursor) reject('text payload ranges must be contiguous');
      cursor = range.end;
    }
    if (cursor !== code.length) reject('text payload ranges must end the code page');

    const rows = [];
    const offsets = new Set();
    let at = 0;
    while (at < dataStart) {
      if (rows.length >= MAX_INSTRUCTIONS) reject('instruction count exceeds the bound');
      const decoded = decodeInstruction(code, at);
      if (decoded.offset + decoded.length > dataStart) {
        reject('instruction crosses the text payload boundary at ' + hex(decoded.offset));
      }
      rows.push({ ...decoded, bytes: hexBytes(code.subarray(at, at + decoded.length)) });
      offsets.add(at);
      at += decoded.length;
    }
    const boundary = offset => offsets.has(offset) || offset === dataStart;
    for (const fn of ranges.functions) {
      if (!boundary(fn.entry) || !boundary(fn.end)) {
        reject('function range ' + fn.name + ' is not aligned to instruction boundaries');
      }
    }
    for (const span of ranges.spans) {
      if (!boundary(span.start) || !boundary(span.end)) {
        reject('statement span at ' + hex(span.start) + ' is not aligned to instruction boundaries');
      }
    }
    const targets = new Set();
    const dataTargets = new Set();
    for (const row of rows) {
      if (row.branch !== null) {
        if (row.branch < 0 || row.branch > dataStart || !boundary(row.branch)) {
          reject('branch target ' + hex(row.branch) + ' is not an instruction boundary');
        }
        targets.add(row.branch);
      }
      if (row.dataTarget !== null) {
        const inside = ranges.data.some(range => row.dataTarget >= range.start && row.dataTarget < range.end);
        if (!inside) reject('RIP-relative target ' + hex(row.dataTarget) + ' is outside the data ranges');
        dataTargets.add(row.dataTarget);
      }
    }
    const syscalls = [];
    let instructionBytes = 0;
    for (let index = 0; index < rows.length; index++) {
      const row = rows[index];
      instructionBytes += row.length;
      row.notes = [];
      if (row.mnemonic === 'int' && row.operands === '0x80') {
        const previous = index > 0 ? rows[index - 1] : null;
        if (previous && previous.eaxImm !== null && previous.eaxImm !== undefined) {
          row.syscall = previous.eaxImm;
          syscalls.push({ offset: row.offset, id: previous.eaxImm });
          const name = SYSCALL_NAMES.get(previous.eaxImm);
          row.notes.push('syscall ' + previous.eaxImm + (name ? ' · ' + name : ' (unknown id)'));
        }
      }
      if (row.dataTarget !== null && row.notes.length === 0) {
        const range = ranges.data.find(entry => row.dataTarget >= entry.start && row.dataTarget < entry.end);
        if (range && range.preview) row.notes.push('"' + range.preview + '"');
      }
      const span = spanFor(ranges.spans, row.offset);
      row.span = span ? { line: span.line, kind: span.kind, detail: span.detail } : null;
      if (span && span.start === row.offset) {
        row.notes.unshift((span.line ? '줄 ' + span.line + ' · ' : '') +
                          span.kind + (span.detail ? ' · ' + span.detail : ''));
      }
      const fn = ranges.functions.find(entry => entry.entry === row.offset);
      row.functionName = fn ? fn.name : null;
    }
    if (instructionBytes + (code.length - dataStart) !== code.length) {
      reject('decoded instruction bytes do not cover the code page');
    }
    return {
      ok: true,
      schema: LISTING_SCHEMA_VERSION,
      code_bytes: code.length,
      instruction_bytes: instructionBytes,
      data_bytes: code.length - dataStart,
      instructions: rows.length,
      rows,
      functions: ranges.functions,
      data: ranges.data,
      spans: ranges.spans,
      targets: Array.from(targets).sort((a, b) => a - b),
      syscalls,
    };
  } catch (error) {
    return { ok: false, reason: String(error?.message || error).slice(0, 200) };
  }
}

export function formatListing(decoded, limit = 400) {
  if (!decoded || !decoded.ok) {
    return '; 기계어 목록을 만들 수 없어: ' + String(decoded?.reason || '알 수 없는 형식');
  }
  const lines = [];
  lines.push('; 실제 x86-64 HKEX 코드 페이지 · 코드 ' + decoded.code_bytes + '바이트 · 명령 ' +
             decoded.instructions + '개 · 텍스트 데이터 ' + decoded.data_bytes + '바이트');
  lines.push('; 위치 독립 코드 · 커널 전용 int 0x80 ABI · 주소는 코드 페이지 시작 기준');
  const targets = new Set(decoded.targets);
  let emitted = 0;
  for (const row of decoded.rows) {
    if (emitted >= limit) {
      lines.push('; ... (목록 상한 ' + limit + '줄에서 잘림)');
      break;
    }
    if (targets.has(row.offset)) lines.push(String(row.offset.toString(16).padStart(4, '0')) + ':');
    const address = row.offset.toString(16).padStart(4, '0');
    const bytes = row.bytes.padEnd(BYTE_COLUMN_BYTES * 3 - 1, ' ');
    let line = address + '  ' + bytes + '  ' + row.text;
    const notes = row.notes && row.notes.length ? row.notes.join(' | ') : '';
    if (notes) line += '   ; ' + notes;
    lines.push(line);
    emitted += 1;
  }
  for (const range of decoded.data) {
    const length = range.end - range.start;
    lines.push('; 텍스트 데이터 ' + range.start.toString(16).padStart(4, '0') + '..' +
               range.end.toString(16).padStart(4, '0') + ' (' + length + '바이트): "' +
               range.preview + '"');
  }
  return lines.join('\n');
}

/* One call for callers that only want text plus a proof summary. */
export function buildListing(code, layout, limit = 400) {
  const decoded = decodeCodePage(code, layout);
  if (!decoded.ok) return decoded;
  return {
    ok: true,
    text: formatListing(decoded, limit),
    instructions: decoded.instructions,
    instruction_bytes: decoded.instruction_bytes,
    data_bytes: decoded.data_bytes,
    code_bytes: decoded.code_bytes,
    targets: decoded.targets,
    syscalls: decoded.syscalls,
  };
}

/* Link one compiler diagnostic back to the exact editor line. */
export function diagnosticFrame(source, diagnostic) {
  if (typeof source !== 'string' || source.length === 0) return { ok: false, reason: '소스가 비어 있음' };
  if (!diagnostic || !Number.isInteger(diagnostic.line)) return { ok: false, reason: '위치 없는 진단' };
  const lines = source.replace(/\r\n/g, '\n').split('\n');
  if (diagnostic.line < 1 || diagnostic.line > lines.length) return { ok: false, reason: '줄 범위 초과' };
  const raw = lines[diagnostic.line - 1];
  let text = raw.replace(/\t/g, '    ');
  const truncated = text.length > MAX_DIAGNOSTIC_LINE_CHARS;
  if (truncated) text = text.slice(0, MAX_DIAGNOSTIC_LINE_CHARS);
  const column = Number.isInteger(diagnostic.column) && diagnostic.column > 0 ? diagnostic.column : 1;
  let width = 0;
  const stop = Math.min(column - 1, raw.length);
  for (let index = 0; index < stop; index++) width += raw[index] === '\t' ? 4 : 1;
  if (width >= MAX_DIAGNOSTIC_LINE_CHARS) width = MAX_DIAGNOSTIC_LINE_CHARS - 1;
  return {
    ok: true,
    line: diagnostic.line,
    column,
    text,
    caret: ' '.repeat(width) + '^',
    truncated,
    code: String(diagnostic.code || 'HK100').slice(0, 40),
    message: String(diagnostic.message || '').slice(0, 240),
    hint: diagnostic.hint ? String(diagnostic.hint).slice(0, 200) : '',
  };
}

export function formatDiagnosticFrame(frame) {
  if (!frame || !frame.ok) {
    const fallback = String(frame?.reason || '위치를 알 수 없음');
    return '문서 전체: ' + fallback;
  }
  const header = '줄 ' + frame.line + ', 열 ' + frame.column + ' · ' + frame.code;
  const body = frame.text + '\n' + frame.caret;
  const detail = frame.message + (frame.hint ? '\n도움말: ' + frame.hint : '');
  return header + '\n' + body + '\n' + detail;
}
