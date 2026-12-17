/* M2-UX7-A + C1 + C2 + D + E: real canonical Python→C and real x86-64 HKEX in
 * the browser, the canonical formatter and error catalog, and (E) the verified
 * image handed to the page so it can be patched into the published guest ISO's
 * ROMFS slot. Shows diagnostics with their catalog meaning/fix, downloads and a
 * decoded listing of actual bytes, NEVER simulated native output. This module
 * still executes nothing itself; whether the image runs is decided by the page
 * and proven only by the guest's own COM1 bytes.
 */
import {sourceState, SOURCE_LIMIT, EXPORT_FILENAME} from './editor.mjs';
import {validateHkex, MAX_CODE_BYTES} from './x86.mjs';
import {buildListing, diagnosticFrame, formatDiagnosticFrame} from './inspect.mjs';
export const COMPILER_TIMEOUT_MS = 90000;
export const C_FILENAME = 'htmlk-generated-user.c';
export const HKEX_FILENAME = 'htmlk-generated-user.hke';
export const LISTING_FILENAME = 'htmlk-generated-machine-code.txt';
export const LISTING_LIMIT = 400;
export const WORKER_URL = new URL('./compiler-worker.mjs', import.meta.url);

/* The page (M2-UX7-E) subscribes to the one verified image this panel produces,
 * so a guest run can only ever use bytes that passed the checks below. */
const imageListeners = new Set();
export function subscribeCompiledImage(listener) {
  if (typeof listener !== 'function') return () => {};
  imageListeners.add(listener);
  return () => imageListeners.delete(listener);
}
function publishCompiledImage(image) {
  for (const listener of [...imageListeners]) {
    try {
      listener(image);
    } catch (error) {
      void error;
    }
  }
}

export function formatDiagnostics(issues) {
  if (!Array.isArray(issues) || !issues.length) return '알 수 없는 컴파일 오류';
  return issues.slice(0,8).map(item => {
    const location = Number.isInteger(item.line) && Number.isInteger(item.column) ?
      `줄 ${item.line}, 열 ${item.column}: ` : '문서 전체: ';
    return location + String(item.code || 'HK100') + ' · ' +
      String(item.message || '컴파일 오류').slice(0,260) +
      (item.hint ? '\n도움말: ' + String(item.hint).slice(0,200) : '');
  }).join('\n');
}

export function formatMachineImage(outcome) {
  if (!outcome?.hkex) {
    return 'HKEX 생성 실패' +
      (outcome?.hkex_error ? ': ' + String(outcome.hkex_error).slice(0,240) : '.');
  }
  return 'x86-64 HKEX · 이미지 ' + outcome.hkex_image_bytes + '바이트 · ' +
    '코드 ' + outcome.hkex_code_bytes + '바이트 · FNV-1a ' + String(outcome.hkex_code_fnv1a) +
    ' · SHA-256 ' + String(outcome.hkex_sha256);
}

/* The exact offline command that reproduces this image from the saved source.
 * Nothing here runs it; it is the reproducibility path for a download. */
export function reproduceCommand(sourceName) {
  return 'python3 scripts/build_browser_hkex.py --source ' + String(sourceName) +
    ' --out build/browser-image.hke';
}

const DOWNLOAD_TYPES = {
  [C_FILENAME]: 'text/x-c;charset=utf-8',
  [HKEX_FILENAME]: 'application/octet-stream',
  [LISTING_FILENAME]: 'text/plain;charset=utf-8',
};

function browserDigest(bytes) {
  return crypto.subtle.digest('SHA-256', bytes).then(buffer =>
    Array.from(new Uint8Array(buffer), n => n.toString(16).padStart(2,'0')).join(''));
}

export function setupBrowserCompiler(doc = document) {
  const editor = doc.getElementById('html-editor');
  const compile = doc.getElementById('browser-compile');
  const saveC = doc.getElementById('browser-save-c');
  const saveHkex = doc.getElementById('browser-save-hkex');
  const status = doc.getElementById('browser-compile-status');
  const output = doc.getElementById('browser-compiler-output');
  const imageStatus = doc.getElementById('browser-hkex-status');
  if (!editor || !compile || !saveC || !status || !output || !saveHkex || !imageStatus) return;
  /* M2-UX7-C2 panel: optional so an older cached page still compiles. */
  const listingStatus = doc.getElementById('browser-listing-status');
  const listingView = doc.getElementById('browser-listing');
  const saveListing = doc.getElementById('browser-save-listing');
  const diagnostics = doc.getElementById('browser-diagnostics');
  const reproduce = doc.getElementById('browser-reproduce');
  const reproduceCommandView = doc.getElementById('browser-reproduce-command');

  /* M2-UX7-D panel: optional so an older cached page still compiles. */
  const format = doc.getElementById('browser-format');
  const formatStatus = doc.getElementById('browser-format-status');
  const formatUndo = doc.getElementById('browser-format-undo');

  const formatHint = formatStatus?.textContent;
  let worker = null;
  let timeout = null;
  let currentId = 0;
  let compiledC = null;
  let compiledHkex = null;
  let compiledListing = null;
  let compiledImageSha = null;
  let snapshot = null;
  /* The exact source replaced by the last successful format, so the visitor
   * can take it back instead of losing what they wrote. */
  let lastFormatSource = null;
  let appliedFormatText = null;
  let applyingFormat = false;

  const clearPanel = () => {
    compiledListing = null;
    compiledImageSha = null;
    if (saveListing) saveListing.disabled = true;
    if (listingView) listingView.textContent = '';
    if (listingStatus) listingStatus.textContent = 'HKEX 생성 대기 중';
    if (diagnostics) diagnostics.replaceChildren();
    output.hidden = false;
    if (reproduceCommandView) reproduceCommandView.textContent = '';
    if (reproduce) reproduce.disabled = true;
  };

  /* Click one diagnostic to put the caret on its exact source position. */
  const selectInEditor = (line, column) => {
    const lines = editor.value.split('\n');
    if (!Number.isInteger(line) || line < 1 || line > lines.length) return;
    let start = 0;
    for (let index = 0; index < line - 1; index++) start += lines[index].length + 1;
    const offset = start + Math.max(0, Math.min(column - 1, lines[line - 1].length));
    editor.focus();
    editor.setSelectionRange(offset, offset);
  };

  const renderDiagnostics = (issues, guidance) => {
    if (!diagnostics) return;
    diagnostics.replaceChildren();
    if (!Array.isArray(issues) || !issues.length) return;
    for (const issue of issues.slice(0, 8)) {
      const frame = diagnosticFrame(snapshot || editor.value, issue);
      const item = doc.createElement('li');
      if (frame.ok) {
        const button = doc.createElement('button');
        button.type = 'button';
        button.className = 'diagnostic-jump';
        button.textContent = '줄 ' + frame.line + ', 열 ' + frame.column + ' · ' + frame.code +
          ' · 위치로 이동';
        button.addEventListener('click', () => selectInEditor(frame.line, frame.column));
        item.append(button);
      }
      /* M2-UX7-D: meaning and fix come from the published canonical
       * scripts/htmlk_explain.py catalog, not from text written here. A code the
       * catalog does not hold shows only the compiler's own diagnostic. */
      const explain = guidance && typeof guidance === 'object' && issue && issue.code ?
        guidance[String(issue.code)] : null;
      if (explain) {
        const box = doc.createElement('details');
        box.className = 'diagnostic-explain';
        const summary = doc.createElement('summary');
        summary.textContent = '오류 원인과 해결 방법 (영문)';
        box.append(summary);
        const head = doc.createElement('p');
        head.className = 'diagnostic-explain-head';
        head.lang = 'en';
        head.textContent = String(explain.title || explain.code || '');
        box.append(head);
        if (explain.meaning) {
          const meaning = doc.createElement('p');
          meaning.className = 'diagnostic-explain-meaning';
          meaning.lang = 'en';
          meaning.textContent = String(explain.meaning);
          box.append(meaning);
        }
        if (explain.fix) {
          const fix = doc.createElement('p');
          fix.className = 'diagnostic-explain-fix';
          fix.lang = 'en';
          fix.textContent = String(explain.fix);
          box.append(fix);
        }
        if (Array.isArray(explain.related) && explain.related.length) {
          const related = doc.createElement('p');
          related.className = 'diagnostic-explain-related';
          related.textContent = '관련 코드: ' + explain.related.map(String).join(', ');
          box.append(related);
        }
        item.append(box);
      }
      const body = doc.createElement('pre');
      body.className = 'diagnostic-frame';
      body.textContent = frame.ok ? formatDiagnosticFrame(frame) : formatDiagnostics([issue]);
      item.append(body);
      diagnostics.append(item);
    }
  };

  /* Decode the validated code page into a listing. The bytes are exactly the
   * ones the Worker returned and the layout is the emitter's own side table, so
   * a failure is reported as a failure instead of an approximate listing. */
  const showListing = (code, layout, imageSha) => {
    if (!listingView) return;
    const decoded = buildListing(code, layout, LISTING_LIMIT);
    if (!decoded.ok) {
      compiledListing = null;
      compiledImageSha = null;
      if (saveListing) saveListing.disabled = true;
      listingView.textContent = '; 기계어 해독 실패 · ' + decoded.reason +
        '\n; 명령어를 모두 해독할 수 없어 목록을 생략했습니다.';
      if (listingStatus) listingStatus.textContent = '해독 실패 · HKEX 파일은 저장할 수 있습니다.';
      return;
    }
    const header = [
      '; x86-64 HKEX 명령어 목록',
      '; 이미지 SHA-256: ' + String(imageSha || '알 수 없음'),
      '; 생성된 코드의 정적 분석 결과입니다.',
    ].join('\n');
    compiledListing = header + '\n' + decoded.text;
    compiledImageSha = String(imageSha || '');
    listingView.textContent = compiledListing;
    if (saveListing) saveListing.disabled = false;
    if (reproduce) reproduce.disabled = false;
    if (reproduceCommandView) {
      reproduceCommandView.textContent = reproduceCommand(EXPORT_FILENAME) +
        '\n# 로컬에서 생성한 이미지의 SHA-256과 비교하세요. ' + (compiledImageSha || '');
    }
    if (listingStatus) {
      listingStatus.textContent = '해독 완료 · 명령어 ' + decoded.instructions +
        '개 · 코드 ' + decoded.code_bytes + '바이트 · 텍스트 데이터 ' + decoded.data_bytes +
        '바이트 · 분기 및 호출 대상 ' + decoded.targets.length + '곳 · int 0x80 호출 ' +
        decoded.syscalls.length + '건';
    }
  };

  const cleanup = () => {
    if (timeout !== null) clearTimeout(timeout);
    timeout = null;
    if (worker) worker.terminate();
    worker = null;
    compile.disabled = false;
    if (format) format.disabled = false;
  };
  const invalidate = () => {
    if (formatStatus) formatStatus.textContent = formatHint;
    const active = !!worker;
    currentId++;
    cleanup();
    compiledC = null;
    compiledHkex = null;
    snapshot = null;
    publishCompiledImage(null);
    saveC.disabled = true;
    saveHkex.disabled = true;
    output.textContent = '';
    clearPanel();
    imageStatus.textContent = '';
    if (active) status.textContent = '소스가 바뀌어 진행 중인 작업을 취소했습니다.';
    else status.textContent = '소스가 바뀌었습니다. 다시 컴파일하세요.';
    /* The saved pre-format text stays available until the visitor really
     * changes the text it was replaced with; a compile press is not an edit. */
    if (!applyingFormat && lastFormatSource !== null && editor.value !== appliedFormatText) {
      lastFormatSource = null;
      appliedFormatText = null;
      if (formatUndo) formatUndo.disabled = true;
    }
  };
  editor.addEventListener('input',invalidate);

  const download = (bytes, name) => {
    const url = URL.createObjectURL(new Blob([bytes], {type: DOWNLOAD_TYPES[name]}));
    try {
      const a = doc.createElement('a');
      a.href = url;
      a.download = name;
      doc.body.appendChild(a);
      a.click();
      a.remove();
    } finally { setTimeout(() => URL.revokeObjectURL(url), 1000); }
  };

  /* One opt-in Worker run per explicit action: a Worker is never reused across
   * a source edit, and `format` never writes the editor on its own. */
  const startAction = action => {
    const formatting = action === 'format';
    invalidate();
    const state = sourceState(editor.value);
    if (!state.valid || state.bytes > SOURCE_LIMIT) {
      status.textContent = 'HTMLK 소스는 UTF-8 기준 1~4,096바이트여야 합니다.';
      if (formatting && formatStatus) formatStatus.textContent = '';
      return;
    }
    if (!window.Worker || !window.crypto?.subtle) {
      status.textContent = 'Web Worker와 SHA-256을 사용할 수 있는 브라우저에서 HTTPS로 접속하세요.';
      return;
    }
    snapshot = editor.value;
    const id = ++currentId;
    compile.disabled = true;
    if (format) format.disabled = true;
    status.textContent = formatting ?
      '서식 정리 준비 중…' :
      '컴파일러 준비 중…';
    imageStatus.textContent = '';
    if (formatting && formatStatus)
      formatStatus.textContent = '서식 변경 전후의 구문 트리와 C 코드를 비교하는 중…';
    try {
      worker = new Worker(WORKER_URL, {type:'module',
        name: formatting ? 'htmlk-canonical-formatter' : 'htmlk-typed-compiler'});
    } catch (error) {
      cleanup();
      if (formatting && formatStatus) formatStatus.textContent = formatHint;
      status.textContent = '컴파일러 시작 실패 · ' + String(error?.message || error).slice(0,180);
      return;
    }
    const fail = message => {
      if (id !== currentId) return;
      cleanup();
      if (formatting && formatStatus) formatStatus.textContent = formatHint;
      status.textContent = message;
    };
    timeout = setTimeout(() => fail('90초가 지나 작업을 중단했습니다. 연결 상태를 확인한 뒤 다시 시도하세요.'),
                         COMPILER_TIMEOUT_MS);
    worker.onerror = () => fail('Pyodide를 불러오지 못했습니다. 인터넷 연결과 CDN 접근 권한을 확인하세요.');
    worker.onmessageerror = () => fail('컴파일러 응답을 읽지 못했습니다. 다시 시도하세요.');
    worker.onmessage = async event => {
      const message = event.data || {};
      if (id !== currentId || message.requestId !== id || editor.value !== snapshot) return;
      if (message.action && message.action !== action) return;
      if (message.type === 'progress') {
        const known = {
          'pyodide-loading':'Pyodide 불러오는 중…',
          'compiler-source-verifying':'컴파일러 소스의 해시 확인 중…',
          'authoritative-compiler-loaded':'사용자 프로그램용 C 코드 생성 중…',
          'native-image-building':'x86-64 기계어 생성 중…',
          'formatter-running':'서식 정리 결과 확인 중…',
        };
        if (known[message.stage]) status.textContent = known[message.stage];
      } else if (message.type === 'error') {
        fail((formatting ? '서식 정리 실패 · ' : '컴파일 실패 · ') +
             String(message.message || '알 수 없음').slice(0,350));
      } else if (message.type === 'result') {
        if (formatting) applyFormatResult(message);
        else await applyCompileResult(message);
      }
    };
    worker.postMessage({requestId:id,source:snapshot,action});
  };

  /* Canonical `htmlk fmt` finished: replace the editor only with verified text,
   * refuse everything else and say why, exactly as the CLI does. */
  const applyFormatResult = message => {
    cleanup();
    if (!message.ok) {
      output.textContent = formatDiagnostics(message.diagnostics);
      renderDiagnostics(message.diagnostics, message.explain);
      output.hidden = Boolean(diagnostics && message.diagnostics?.length);
      status.textContent = '서식을 적용하지 않았습니다. 아래 오류를 확인하세요.';
      imageStatus.textContent = '';
      if (listingStatus) listingStatus.textContent = 'HKEX 생성 대기 중';
      if (formatStatus)
        formatStatus.textContent = '서식 검사 실패 · 원본을 유지했습니다.';
      return;
    }
    const formatted = message.formatted;
    const state = typeof formatted === 'string' ? sourceState(formatted) : {valid:false,bytes:0};
    if (!state.valid) {
      status.textContent = '서식 적용 실패';
      if (formatStatus)
        formatStatus.textContent = '정리된 소스가 ' + SOURCE_LIMIT +
          '바이트를 넘거나 비어 있어 원본을 유지했습니다.';
      return;
    }
    if (formatted === snapshot) {
      status.textContent = '';
      if (formatStatus)
        formatStatus.textContent = '이미 표준 서식입니다 (' + state.bytes + '바이트).';
      return;
    }
    lastFormatSource = snapshot;
    appliedFormatText = formatted;
    if (formatUndo) formatUndo.disabled = false;
    applyingFormat = true;
    try {
      editor.value = formatted;
      /* Same path as typing: the byte counter and every stale artifact follow. */
      editor.dispatchEvent(new Event('input', {bubbles:true}));
    } finally { applyingFormat = false; }
    status.textContent = '컴파일 대기 중';
    if (formatStatus) {
      const targets = Array.isArray(message.targets) && message.targets.length ?
        ' · 검증 타깃 ' + message.targets.join('·') : '';
      formatStatus.textContent = '서식 적용 완료 · ' + message.source_bytes + ' → ' +
        message.formatted_bytes + '바이트 · 구문 트리와 C 코드 해시 일치' +
        targets;
    }
  };

  const applyCompileResult = async message => {
    const id = currentId;
    cleanup();
    if (!message.ok) {
      output.textContent = formatDiagnostics(message.diagnostics);
      renderDiagnostics(message.diagnostics, message.explain);
      output.hidden = Boolean(diagnostics && message.diagnostics?.length);
      status.textContent = '컴파일 실패 · 아래 진단을 확인하세요.';
      imageStatus.textContent = '';
      if (listingStatus) listingStatus.textContent = '소스를 수정하고 다시 컴파일하세요.';
      return;
    }
    if (typeof message.c !== 'string' || message.c.length > 131072 ||
        !/^[a-f0-9]{64}$/.test(message.generated_c_sha256 || '')) {
      status.textContent = '컴파일 결과의 형식이 올바르지 않습니다. 다시 시도하세요.';
      return;
    }
    compiledC = message.c;
    output.textContent = compiledC;
    renderDiagnostics(null);
    saveC.disabled = false;
    status.textContent = 'C 코드 생성 완료 · SHA-256 ' +
      message.generated_c_sha256;
    const image = message.hkex;
    if (image instanceof Uint8Array) {
      const checked = validateHkex(image);
      const expected = String(message.hkex_sha256 || '');
      if (!checked.ok || image.length > MAX_CODE_BYTES + 32 ||
          !/^[a-f0-9]{64}$/.test(expected) ||
          await browserDigest(image) !== expected) {
        if (id !== currentId) return;
        compiledHkex = null;
        saveHkex.disabled = true;
        imageStatus.textContent = 'HKEX 무결성 검사에 실패했습니다. 다시 컴파일하세요.';
        return;
      }
      // A source edit or a new compile can supersede the asynchronous digest.
      if (id !== currentId) return;
      compiledHkex = image;
      saveHkex.disabled = false;
      imageStatus.textContent = formatMachineImage(message);
      showListing(checked.code, message.layout, message.hkex_sha256);
      publishCompiledImage({bytes:image, sha256:expected, source:snapshot});
    } else {
      compiledHkex = null;
      saveHkex.disabled = true;
      imageStatus.textContent = formatMachineImage(message);
      publishCompiledImage(null);
    }
  };

  compile.addEventListener('click', () => startAction('compile'));
  if (format) format.addEventListener('click', () => startAction('format'));
  if (formatUndo) {
    formatUndo.addEventListener('click', () => {
      if (lastFormatSource === null) return;
      const restored = lastFormatSource;
      lastFormatSource = null;
      appliedFormatText = null;
      formatUndo.disabled = true;
      applyingFormat = true;
      try {
        editor.value = restored;
        editor.dispatchEvent(new Event('input', {bubbles:true}));
      } finally { applyingFormat = false; }
      status.textContent = '컴파일 대기 중';
      if (formatStatus) formatStatus.textContent = '서식 정리를 되돌렸습니다.';
    });
  }

  saveC.addEventListener('click', () => {
    if (!compiledC || editor.value !== snapshot) return;
    download(new TextEncoder().encode(compiledC), C_FILENAME);
  });
  saveHkex.addEventListener('click', () => {
    if (!compiledHkex || editor.value !== snapshot) return;
    download(compiledHkex, HKEX_FILENAME);
  });
  if (saveListing) {
    saveListing.addEventListener('click', () => {
      if (!compiledListing || editor.value !== snapshot) return;
      download(new TextEncoder().encode(compiledListing), LISTING_FILENAME);
    });
  }
  if (reproduce) {
    reproduce.addEventListener('click', async () => {
      if (!reproduceCommandView) return;
      try {
        if (!navigator.clipboard || !window.isSecureContext)
          throw Error('클립보드를 사용할 수 없습니다. 아래 명령을 직접 복사하세요.');
        await navigator.clipboard.writeText(reproduceCommandView.textContent);
        if (listingStatus) listingStatus.textContent = compiledImageSha ?
          '명령을 복사했습니다. 로컬에서 실행한 뒤 이미지의 SHA-256을 비교하세요.' :
          '로컬 재현 명령을 복사했습니다.';
      } catch {
        if (listingStatus) listingStatus.textContent = '복사할 수 없습니다. 아래 명령을 직접 복사하세요.';
      }
    });
  }

  window.addEventListener('pagehide',cleanup,{once:true});
  status.textContent = '컴파일 대기 중';
  imageStatus.textContent = '';
  clearPanel();
}
if (typeof document !== 'undefined') setupBrowserCompiler(document);
