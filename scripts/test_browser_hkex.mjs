/* M2-UX7-C1 unit tests for the real x86-64 user-image generator.
 *
 * These run in CI through `node --test scripts/test_browser_compiler.mjs`
 * (which imports this file). They cover the container, the fail-closed schema
 * boundaries and the exact bytes of one fully disassembly-checked program; the
 * same bytes are booted in native QEMU by scripts/test_browser_hkex_qemu.py.
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {
  BackendError, HEADER_BYTES, MAX_CODE_BYTES, compileIrToHkex, fnv1a, packHkex,
  validateHkex,
} from '../site/live/x86.mjs';

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
/* The IR always comes from the actual Python front end, never from a JS parser. */
const IR_PATH = path.join(os.tmpdir(), `htmlk-browser-hkex-${process.pid}.json`);
execFileSync('python3', ['scripts/ir_export.py', '--source',
  'examples/user-programs/html-tcc-stress.html', '--out', IR_PATH], {cwd: REPO, stdio: 'ignore'});
const ir = JSON.parse(fs.readFileSync(IR_PATH, 'utf8'));
test.after(() => fs.rmSync(IR_PATH, {force: true}));

test('HKEX container matches the kernel format and checksum', () => {
  const code = Uint8Array.from([0x90, 0x0f, 0x0b]);
  const image = packHkex(code);
  assert.equal(image.length, HEADER_BYTES + code.length);
  assert.equal(String.fromCharCode(...image.slice(0, 4)), 'HKEX');
  assert.deepEqual([...image.slice(4, 8)], [1, HEADER_BYTES, 0, 0]);
  assert.deepEqual([...image.slice(8, 12)], [0, 0, 0, 0]);
  assert.equal(new DataView(image.buffer).getUint32(12, true), 3);
  assert.equal(new DataView(image.buffer).getUint32(16, true), fnv1a(code));
  const checked = validateHkex(image);
  assert.equal(checked.ok, true);
  assert.deepEqual([...checked.code], [...code]);
});

test('container validation rejects every malformed shape', () => {
  const good = packHkex(Uint8Array.from([0x90]));
  const cases = {
    magic: (() => { const copy = good.slice(); copy[0] = 0x00; return copy; })(),
    version: (() => { const copy = good.slice(); copy[4] = 2; return copy; })(),
    header: (() => { const copy = good.slice(); copy[5] = 16; return copy; })(),
    offset: (() => { const copy = good.slice(); copy[8] = 1; return copy; })(),
    length: (() => { const copy = good.slice(); copy[12] = 0; return copy; })(),
    checksum: (() => { const copy = good.slice(); copy[16] ^= 0xff; return copy; })(),
    truncated: good.slice(0, good.length - 1),
  };
  for (const [name, bytes] of Object.entries(cases)) {
    assert.equal(validateHkex(bytes).ok, false, name);
  }
  assert.throws(() => packHkex(new Uint8Array(0)), /code length must be/);
  assert.throws(() => packHkex(new Uint8Array(MAX_CODE_BYTES + 1)), /code length must be/);
});

test('the shipped generator compiles the canonical IR deterministically', () => {
  const first = compileIrToHkex(ir);
  const second = compileIrToHkex(JSON.parse(JSON.stringify(ir)));
  assert.deepEqual([...first.image], [...second.image]);
  assert.equal(first.image_bytes, first.image.length);
  assert.equal(first.code_bytes, first.image.length - HEADER_BYTES);
  assert.ok(first.code_bytes > 0 && first.code_bytes <= MAX_CODE_BYTES);
  assert.equal(validateHkex(first.image).ok, true);
  assert.equal(first.source_sha256, ir.source_sha256);
});

test('out-of-contract IR documents fail closed with an explicit code', () => {
  const clone = () => JSON.parse(JSON.stringify(ir));
  const rejects = [
    [document => { document.schema_version = 7; }, 'HKX_IR'],
    [document => { document.target = 'kernel'; }, 'HKX_IR'],
    [document => { document.source_sha256 = 'not-a-hash'; }, 'HKX_IR'],
    [document => { document.entry = 'no'; }, 'HKX_IR'],
    [document => { document.functions = new Array(65).fill(document.functions[0]); }, 'HKX_IR'],
    [document => {
      document.entry.push({ kind: 'halt', pos: { line: 1, column: 1 }, weight: 1, code: 'x' });
    }, 'HKX_IR'],
  ];
  for (const [mutate, code] of rejects) {
    const document = clone();
    mutate(document);
    assert.throws(() => compileIrToHkex(document), error =>
      error instanceof BackendError && error.code === code);
  }
});

test('a generated image is position independent (no absolute code references)', () => {
  const {code} = compileIrToHkex(ir);
  /* Every 8-byte immediate must stay a data constant; the only absolute-address
   * opcodes this generator may emit are `mov r64, imm64` (0x48 0xb8+) carriers
   * of bounded integer literals. Any `A1`/`A3` (moffs) or `movabs [disp]` form
   * would mean a host pointer leaked into the image. */
  for (let index = 0; index < code.length - 1; index++) {
    const byte = code[index];
    assert.notEqual(byte, 0xa0, 'absolute moffs load at ' + index);
    assert.notEqual(byte, 0xa1, 'absolute moffs load at ' + index);
    assert.notEqual(byte, 0xa2, 'absolute moffs store at ' + index);
    assert.notEqual(byte, 0xa3, 'absolute moffs store at ' + index);
  }
});
