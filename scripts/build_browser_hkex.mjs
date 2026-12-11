#!/usr/bin/env node
/* M2-UX7-C1 local/CI driver: exported canonical IR -> real x86-64 HKEX.
 *
 * Usage: node scripts/build_browser_hkex.mjs --ir build/program.ir.json --out build/program.hke
 *
 * The IR comes from the actual Python front end (`scripts/ir_export.py`), so
 * this driver and the browser Worker compile the same checked program. Nothing
 * here emulates or invents guest output: it only reports the produced bytes.
 */
import fs from 'node:fs';
import path from 'node:path';
import { compileIrToHkex, validateHkex, BackendError } from '../site/live/x86.mjs';

function usage(message) {
  if (message) process.stderr.write(message + '\n');
  process.stderr.write('usage: build_browser_hkex.mjs --ir <file.json> --out <file.hke>\n');
  process.exit(2);
}

function parseArgs(argv) {
  const options = {};
  for (let index = 0; index < argv.length; index++) {
    const key = argv[index];
    if (key !== '--ir' && key !== '--out') usage('unknown argument: ' + key);
    const value = argv[++index];
    if (!value) usage('missing value for ' + key);
    options[key.slice(2)] = value;
  }
  if (!options.ir || !options.out) usage();
  return options;
}

const options = parseArgs(process.argv.slice(2));
const source = fs.readFileSync(options.ir, 'utf8');
let document;
try {
  document = JSON.parse(source);
} catch (error) {
  process.stderr.write('invalid IR JSON: ' + error.message + '\n');
  process.exit(1);
}
try {
  const result = compileIrToHkex(document);
  const checked = validateHkex(result.image);
  if (!checked.ok) throw new BackendError('HKX_PACK', 'self-validation failed: ' + checked.reason);
  fs.mkdirSync(path.dirname(options.out), { recursive: true });
  fs.writeFileSync(options.out, result.image);
  process.stdout.write('HKEX_IMAGE_BYTES=' + result.image_bytes + '\n');
  process.stdout.write('HKEX_CODE_BYTES=' + result.code_bytes + '\n');
  process.stdout.write('HKEX_CODE_FNV1A=' + result.code_fnv1a.toString(16).padStart(8, '0') + '\n');
  const { createHash } = await import('node:crypto');
  process.stdout.write('HKEX_IMAGE_SHA256=' +
    createHash('sha256').update(result.image).digest('hex') + '\n');
  process.stdout.write('HKEX_SOURCE_SHA256=' + result.source_sha256 + '\n');
} catch (error) {
  const code = error instanceof BackendError ? error.code : 'HKX_FAILURE';
  process.stderr.write(code + ': ' + error.message + '\n');
  process.exit(1);
}
