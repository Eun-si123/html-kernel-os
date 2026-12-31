/* M2-UX7-A + M2-UX7-C1 + M2-UX7-D experimental, REAL canonical HTMLK -> C and
 * x86-64 HKEX, plus the canonical formatter and error catalog.
 * The actual Python compiler sources are copied byte-for-byte by Pages CI.
 * The typed IR is exported by the SAME Python front end and lowered to real
 * x86-64 machine code by ./x86.mjs inside this Worker. `format` and the
 * diagnosis guidance run the repository's own scripts/htmlk_fmt.py and
 * scripts/htmlk_explain.py, published unchanged, so the page never carries a
 * second parser, formatter or hand-written error explanation.
 * Only start a new worker when the user explicitly asks to compile or format.
 * Pyodide comes from a PINNED versioned CDN (network/trust limitation).
 */
import { compileIrToHkex, validateHkex, MAX_CODE_BYTES } from './x86.mjs';

const CDN = 'https://cdn.jsdelivr.net/pyodide/v0.29.5/full/';
const MAX_EDITOR_BYTES = 4096;
const MAX_OUTPUT_BYTES = 131072;
const MAX_IR_BYTES = 262144;
/* Mirrors scripts/build_public_browser_compiler.py's MAX_COMPILER_FILE: one
 * published compiler module is bounded by the 128 KiB source bound
 * (language.MAX_SOURCE_BYTES), not by an unrelated round number. */
const MAX_COMPILER_FILE_BYTES = 131072;
const SCHEMA_VERSION = 2;
/* M2-UX22: this list must equal scripts/build_public_browser_compiler.py's
 * COMPILER_FILES. `compiler.diagnostics` imports `compiler.modules` (M2-UX19)
 * and `compiler.target_matrix` (PR-M2b), so a bundle without either file cannot
 * even be imported, and the manifest's exact file count is checked below.
 * tests/test_target_parity.py fails if the two lists ever differ again. */
const FILES = ['__init__.py','numeric_types.py','value_types.py','parser_core.py',
               'language.py','function_codegen.py','htmlk.py','modules.py',
               'target_matrix.py','hint_rules.py','diagnostics.py'];
/* Exported front end + IR serialiser: the same canonical bytes the offline
 * proof uses, so the browser cannot diverge from `scripts/build_browser_hkex.py`. */
const SUPPLEMENTAL = {'compiler/ir.py':'ir.py','compiler/ir_expr.py':'ir_expr.py',
  'scripts/ir_export.py':'ir_export.py',
  /* M2-UX7-D: the canonical formatter, its shared report layer and the error
   * catalog are published unchanged and imported flat from /htmlk/scripts. */
  'scripts/htmlk_fmt.py':'htmlk_fmt.py','scripts/htmlk_check.py':'htmlk_check.py',
  'scripts/htmlk_report.py':'htmlk_report.py','scripts/htmlk_explain.py':'htmlk_explain.py'};
const hex = bytes => Array.from(bytes, n => n.toString(16).padStart(2,'0')).join('');
async function digest(bytes) { return hex(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))); }
function report(requestId, stage) { self.postMessage({type:'progress',requestId,stage}); }

// Enforce bounded network downloads BEFORE a large response is held in memory.
// This matters especially on low-RAM phones and for malformed same-origin files.
export async function boundedResponseBytes(response, limit) {
  if (!Number.isInteger(limit) || limit < 0 || limit > MAX_COMPILER_FILE_BYTES)
    throw Error('잘못된 브라우저 컴파일러 다운로드 제한');
  const sizeHeader = response.headers?.get('content-length');
  if (sizeHeader !== null && sizeHeader !== undefined) {
    if (!/^[0-9]+$/.test(sizeHeader) || Number(sizeHeader) > limit)
      throw Error('컴파일러 네트워크 응답 크기 제한 초과');
  }
  if (!response.body?.getReader) throw Error('브라우저 응답 스트리밍 미지원');
  const reader = response.body.getReader();
  let total = 0;
  const parts = [];
  try {
    while (true) {
      const {done,value} = await reader.read();
      if (done) break;
      if (!(value instanceof Uint8Array)) throw Error('잘못된 다운로드 바이트');
      total += value.byteLength;
      if (total > limit) {
        await reader.cancel();
        throw Error('컴파일러 네트워크 응답 크기 제한 초과');
      }
      parts.push(value);
    }
  } finally { reader.releaseLock(); }
  const all = new Uint8Array(total);
  let offset = 0;
  for (const part of parts) { all.set(part, offset); offset += part.byteLength; }
  return all;
}

/* A published compiler module may legitimately be empty (`__init__.py` is
 * 0 bytes), so the bound is 0..MAX and the SHA-256 still has to match. */
export async function fetchVerified(url, info, name) {
  if (!Number.isInteger(info?.bytes) || info.bytes < 0 ||
      info.bytes > MAX_COMPILER_FILE_BYTES || !/^[a-f0-9]{64}$/.test(info.sha256 || ''))
    throw Error('부정확한 컴파일러 소스 명세: ' + name);
  const response = await fetch(url, {credentials:'omit', cache:'no-store'});
  if (!response.ok) throw Error('컴파일러 소스 누락: ' + name);
  const bytes = await boundedResponseBytes(response, info.bytes);
  if (bytes.byteLength !== info.bytes || await digest(bytes) !== info.sha256)
    throw Error('컴파일러 소스 해시/길이가 일치하지 않음: ' + name);
  return bytes;
}

async function actualCompiler(py, requestId) {
  const manifestUrl = new URL('../compiler/manifest.json', import.meta.url);
  const response = await fetch(manifestUrl, {credentials:'omit', cache:'no-store'});
  if (!response.ok) throw Error('컴파일러 파일 명세를 불러올 수 없음 (HTTP '+response.status+')');
  const rawManifest = await boundedResponseBytes(response, 16384);
  const meta = JSON.parse(new TextDecoder('utf-8', {fatal:true}).decode(rawManifest));
  if (meta.schema_version !== SCHEMA_VERSION || meta.target !== 'user' ||
      meta.pyodide_version !== '0.29.5' ||
      Object.keys(meta.files||{}).length !== FILES.length ||
      FILES.some(name => !meta.files[name]) ||
      Object.keys(meta.supplemental||{}).length !== Object.keys(SUPPLEMENTAL).length ||
      Object.keys(SUPPLEMENTAL).some(path => !meta.supplemental[path])) {
    throw Error('지원하지 않는 네이티브 컴파일러 소스 명세');
  }
  py.FS.mkdirTree('/htmlk/compiler');
  py.FS.mkdirTree('/htmlk/scripts');
  for (const name of FILES) {
    const info = meta.files[name];
    const bytes = await fetchVerified(new URL('../compiler/' + name, import.meta.url), info, name);
    py.FS.writeFile('/htmlk/compiler/' + name, bytes);
  }
  for (const [path, relative] of Object.entries(SUPPLEMENTAL)) {
    const info = meta.supplemental[path];
    const url = new URL('../compiler/' + relative, import.meta.url);
    const bytes = await fetchVerified(url, info, path);
    py.FS.writeFile('/htmlk/' + path, bytes);
  }
  // This is fixed Python glue code; user-provided input is passed via globals
  // as a DATA STRING. Never interpolate visitor HTML into executed Python.
  py.runPython(PYTHON_BOOTSTRAP);
  report(requestId,'authoritative-compiler-loaded');
}

/* Fixed Python glue: bounded imports only, no visitor text is interpolated. */
const PYTHON_BOOTSTRAP = `
import sys
sys.path.insert(0, '/htmlk')
sys.path.insert(0, '/htmlk/scripts')
from compiler.diagnostics import check_with_c
import json


def _browser_guidance(codes):
    """Meaning and fix from the canonical htmlk_explain catalog.

    A code the catalog cannot resolve is simply absent: the real compiler
    diagnostic is what the page must show first, never an invented fix.
    """
    try:
        import htmlk_explain
    except Exception:
        return {}
    guidance = {}
    for code in codes:
        if not isinstance(code, str) or code in guidance:
            continue
        try:
            document = htmlk_explain.explain_document(htmlk_explain.resolve(code))
        except Exception:
            continue
        explain = document.get('explain') or {}
        guidance[code] = {'code': document.get('code'),
                          'title': document.get('title'),
                          'category': document.get('category'),
                          'meaning': explain.get('meaning'),
                          'fix': explain.get('fix'),
                          'related': list(explain.get('related') or [])}
    return guidance
`;

const PYTHON_COMPILE = `
# untimed=True: the v86 guest has no x2APIC user timer, so the bounded
# Ring3 profile (loop caps, work/output budget, 8 reports) stays here.
checked, generated_c = check_with_c(_htmlk_source, target='user', file='editor://htmlk-program.html', untimed=True)
result = {'schema_version': 1, 'target':'user', 'source_sha256': checked['source_sha256'],
          'generated_c_sha256': checked['generated_c_sha256'],
          'ok': checked['ok'], 'diagnostics': checked['diagnostics'], 'c': generated_c}
json.dumps(result, ensure_ascii=False, separators=(',', ':'))
`;

/* Canonical typed IR from the same Python front end that produced the C. */
const PYTHON_IR = `
from ir_export import export_source, to_json
_browser_ir_json = to_json(export_source(_htmlk_source))
_browser_ir_json
`;

/* Canonical `htmlk fmt`, fail-closed: htmlk_fmt.format_source either proves the
 * reformatted source means the same thing (identical statement tree and
 * generated C for every accepting target) or raises, and then the editor is
 * left exactly as the visitor wrote it. */
const PYTHON_FORMAT = `
import hashlib
import htmlk_fmt
from htmlk_report import failure_report
try:
    _fmt_formatted = htmlk_fmt.format_source(_htmlk_source, target='user')
except Exception as _fmt_error:
    _htmlk_out = json.dumps(
        failure_report(_htmlk_source, target='user',
                       file='editor://htmlk-program.html', error=_fmt_error),
        ensure_ascii=False, separators=(',', ':'))
else:
    _fmt_text = _fmt_formatted.text
    _htmlk_out = json.dumps(
        {'schema_version': 1, 'ok': True, 'file': 'editor://htmlk-program.html',
         'target': 'user', 'changed': _fmt_formatted.changed,
         'targets': list(_fmt_formatted.targets),
         'source_sha256': hashlib.sha256(_htmlk_source.encode('utf-8')).hexdigest(),
         'formatted_sha256': hashlib.sha256(_fmt_text.encode('utf-8')).hexdigest(),
         'source_bytes': len(_htmlk_source.encode('utf-8')),
         'formatted_bytes': len(_fmt_text.encode('utf-8')),
         'semantics_verified': True, 'idempotent': True,
         'formatted': _fmt_text},
        ensure_ascii=False, separators=(',', ':'))
_htmlk_out
`;

/* The same catalog, for the codes a real compile or format just reported. */
const PYTHON_EXPLAIN = `
json.dumps(_browser_guidance(json.loads(_htmlk_codes_json)),
           ensure_ascii=False, separators=(',', ':'))
`;

function explainGuidance(py, diagnostics) {
  const codes = diagnostics.slice(0, 8)
    .map(item => item && item.code)
    .filter(code => typeof code === 'string');
  if (!codes.length) return {};
  try {
    py.globals.set('_htmlk_codes_json', JSON.stringify(codes));
    try { return JSON.parse(py.runPython(PYTHON_EXPLAIN)); }
    finally { py.runPython('_htmlk_codes_json = None'); }
  } catch (error) {
    /* Guidance is an enrichment; it can never replace or hide the diagnostic. */
    return {};
  }
}

self.onmessage = async event => {
  const {requestId,source,action = 'compile'} = event.data || {};
  if (!Number.isSafeInteger(requestId) || requestId < 1 || typeof source !== 'string' ||
      (action !== 'compile' && action !== 'format')) return;
  const bytes = new TextEncoder().encode(source);
  if (!bytes.length || bytes.length > MAX_EDITOR_BYTES) {
    self.postMessage({type:'error',requestId,message:'소스 크기 제한 초과 또는 빈 파일 (UTF-8 기준 1~4,096바이트)'});
    return;
  }
  try {
    report(requestId,'pyodide-loading');
    const {loadPyodide} = await import(CDN + 'pyodide.mjs');
    const py = await loadPyodide({indexURL:CDN});
    report(requestId,'compiler-source-verifying');
    await actualCompiler(py,requestId);
    py.globals.set('_htmlk_source',source);
    let text;
    let irText = null;
    try {
      if (action === 'format') {
        report(requestId,'formatter-running');
        text = py.runPython(PYTHON_FORMAT);
      } else {
        text = py.runPython(PYTHON_COMPILE);
        if (JSON.parse(text).ok) {
          report(requestId,'native-image-building');
          irText = py.runPython(PYTHON_IR);
        }
      }
    } finally { py.runPython('_htmlk_source = None'); }
    const outcome = JSON.parse(text);
    if (!outcome.ok) {
      if (!Array.isArray(outcome.diagnostics)) throw Error('컴파일러 진단 형식 오류');
      outcome.explain = explainGuidance(py,outcome.diagnostics);
    } else if (action === 'format') {
      const formatted = outcome.formatted;
      if (typeof formatted !== 'string' || !formatted ||
          new TextEncoder().encode(formatted).byteLength > MAX_EDITOR_BYTES ||
          !/^[a-f0-9]{64}$/.test(outcome.formatted_sha256 || '') ||
          await digest(new TextEncoder().encode(formatted)) !== outcome.formatted_sha256) {
        throw Error('포매터 결과 길이/해시 검증 실패');
      }
    } else {
      if (typeof outcome.c !== 'string' ||
          new TextEncoder().encode(outcome.c).byteLength > MAX_OUTPUT_BYTES ||
          await digest(new TextEncoder().encode(outcome.c)) !== outcome.generated_c_sha256) {
        throw Error('컴파일러 결과 길이/해시 검증 실패');
      }
      try {
        if (typeof irText !== 'string' || irText.length > MAX_IR_BYTES) {
          throw Error('IR 크기 제한 초과');
        }
        const ir = JSON.parse(irText);
        if (ir.source_sha256 !== outcome.source_sha256)
          throw Error('IR 원본 해시 불일치');
        const image = compileIrToHkex(ir);
        if (image.image.length > MAX_CODE_BYTES + 32) throw Error('HKEX 이미지 크기 제한 초과');
        const checked = validateHkex(image.image);
        if (!checked.ok) throw Error('생성된 HKEX 자체 검증 실패: ' + checked.reason);
        outcome.hkex = image.image;
        /* Bounded debug side table for the page's machine-code listing. It is
         * produced from the same emission pass as the bytes, never re-derived
         * from the source, and it cannot change the image. */
        outcome.layout = image.layout;
        outcome.hkex_sha256 = await digest(image.image);
        outcome.hkex_image_bytes = image.image_bytes;
        outcome.hkex_code_bytes = image.code_bytes;
        outcome.hkex_code_fnv1a = image.code_fnv1a.toString(16).padStart(8, '0');
      } catch (backend) {
        outcome.hkex = null;
        outcome.hkex_error = String(backend?.message || backend).slice(0, 300);
      }
    }
    self.postMessage({type:'result',requestId,action,...outcome});
  } catch (error) {
    const message = error instanceof TypeError ?
      '컴파일러를 불러오지 못했습니다. 연결 상태와 CDN 접근 권한을 확인하세요.' :
      String(error?.message || error).slice(0,350);
    self.postMessage({type:'error',requestId,message});
  }
};
