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
    return 'x86-64 기계어는 생성되지 않았어' +
      (outcome?.hkex_error ? ': ' + String(outcome.hkex_error).slice(0,240) : '.');
  }
  return '실제 x86-64 HKEX · 이미지 ' + outcome.hkex_image_bytes + '바이트 · ' +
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
    if (listingView) listingView.textContent = '컴파일하면 생성된 실제 바이트를 해독해 여기에 보여줘.';
    if (listingStatus) listingStatus.textContent = '기계어 목록 준비 전';
    if (diagnostics) diagnostics.replaceChildren();
    if (reproduceCommandView) reproduceCommandView.textContent = '';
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
          ' · 편집기에서 위치 보기';
        button.addEventListener('click', () => selectInEditor(frame.line, frame.column));
        item.append(button);
      }
      /* M2-UX7-D: meaning and fix come from the published canonical
       * scripts/htmlk_explain.py catalog, not from text written here. A code the
       * catalog does not hold shows only the compiler's own diagnostic. */
      const explain = guidance && typeof guidance === 'object' && issue && issue.code ?
        guidance[String(issue.code)] : null;
      if (explain) {
        const box = doc.createElement('div');
        box.className = 'diagnostic-explain';
        const head = doc.createElement('p');
        head.className = 'diagnostic-explain-head';
        head.textContent = '무슨 뜻이야: ' + String(explain.title || explain.code || '');
        box.append(head);
        if (explain.meaning) {
          const meaning = doc.createElement('p');
          meaning.className = 'diagnostic-explain-meaning';
          meaning.textContent = String(explain.meaning);
          box.append(meaning);
        }
        if (explain.fix) {
          const fix = doc.createElement('p');
          fix.className = 'diagnostic-explain-fix';
          fix.textContent = '고치는 법: ' + String(explain.fix);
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
      body.textContent = formatDiagnosticFrame(frame);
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
      listingView.textContent = '; 기계어 목록을 만들 수 없어: ' + decoded.reason +
        '\n; 바이트는 실제로 생성됐지만 해독이 검증되지 않아 목록을 보여주지 않아.';
      if (listingStatus) listingStatus.textContent = '해독 실패 · 이미지 바이트는 그대로 저장할 수 있어.';
      return;
    }
    const header = [
      '; 실제 x86-64 HKEX 기계어 해독 목록 (M2-UX7-C2)',
      '; 이미지 SHA-256: ' + String(imageSha || '알 수 없음'),
      '; 생성된 바이트를 해독한 결과야. 실행 결과나 게스트 출력이 아니야.',
    ].join('\n');
    compiledListing = header + '\n' + decoded.text;
    compiledImageSha = String(imageSha || '');
    listingView.textContent = compiledListing;
    if (saveListing) saveListing.disabled = false;
    if (reproduceCommandView) {
      reproduceCommandView.textContent = reproduceCommand(EXPORT_FILENAME) +
        '\n# 같은 명령의 이미지 SHA-256이 ' + (compiledImageSha || '위 값') + ' 와 같아야 해.';
    }
    if (listingStatus) {
      listingStatus.textContent = '실제 바이트 해독 완료 · 명령 ' + decoded.instructions +
        '개 · 코드 ' + decoded.code_bytes + '바이트 · 텍스트 데이터 ' + decoded.data_bytes +
        '바이트 · 분기/호출 대상 ' + decoded.targets.length + '곳 · int 0x80 syscall ' +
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
    imageStatus.textContent = '현재 소스는 브라우저에서 아직 기계어로 컴파일되지 않았어.';
    if (active) status.textContent = '소스가 변경되어 이전 컴파일을 취소했어.';
    else status.textContent = '현재 소스는 브라우저에서 아직 컴파일되지 않았어.';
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
      status.textContent = '1..4096바이트의 유효한 HTMLK 원본만 검사할 수 있어.';
      if (formatting && formatStatus)
        formatStatus.textContent = '소스가 비었거나 ' + SOURCE_LIMIT + '바이트를 넘어 서식을 정리하지 않았어.';
      return;
    }
    if (!window.Worker || !window.crypto?.subtle) {
      status.textContent = '이 브라우저는 필요한 Web Worker 또는 SHA-256을 지원하지 않아.';
      return;
    }
    snapshot = editor.value;
    const id = ++currentId;
    compile.disabled = true;
    if (format) format.disabled = true;
    status.textContent = formatting ?
      '실제 Python 포매터(htmlk fmt) 준비 중…' :
      '실제 Python 컴파일러 다운로드 및 실행 준비 중…';
    imageStatus.textContent = formatting ?
      '서식 정리는 기계어를 만들지 않아.' :
      '원본 컴파일이 끝난 뒤 실제 x86-64 기계어를 생성해.';
    if (formatting && formatStatus)
      formatStatus.textContent = '정식 htmlk_fmt로 서식만 정리하고, 의미가 같다는 검증을 통과한 경우에만 편집기를 바꿔.';
    try {
      worker = new Worker(WORKER_URL, {type:'module',
        name: formatting ? 'htmlk-canonical-formatter' : 'htmlk-typed-compiler'});
    } catch (error) {
      cleanup();
      status.textContent = '컴파일러 Worker 시작 실패: ' + String(error?.message || error).slice(0,180);
      return;
    }
    const fail = message => {
      if (id !== currentId) return;
      cleanup();
      status.textContent = message;
    };
    timeout = setTimeout(() => fail('90초 이내에 완료되지 않아 WebAssembly 컴파일러를 종료했어.'),
                         COMPILER_TIMEOUT_MS);
    worker.onerror = () => fail('WebAssembly Python 로딩 실패. 네트워크·브라우저 정책을 확인해.');
    worker.onmessageerror = () => fail('컴파일러 메시지 전송 실패.');
    worker.onmessage = async event => {
      const message = event.data || {};
      if (id !== currentId || message.requestId !== id || editor.value !== snapshot) return;
      if (message.action && message.action !== action) return;
      if (message.type === 'progress') {
        const known = {
          'pyodide-loading':'고정 버전 Pyodide WebAssembly 다운로드·시작 중…',
          'compiler-source-verifying':'GitHub Pages에서 실제 Python 컴파일러 소스 해시 검증 중…',
          'authoritative-compiler-loaded':'컴파일러 로딩 완료 · 같은 타깃의 C 코드 생성 중…',
          'native-image-building':'같은 원본의 실제 x86-64 기계어 생성 중…',
          'formatter-running':'정식 Python 포매터로 서식 정리·의미 보존 검증 중…',
        };
        if (known[message.stage]) status.textContent = known[message.stage];
      } else if (message.type === 'error') {
        fail((formatting ? '포매터 실패: ' : '컴파일러 실패: ') +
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
      status.textContent = '실제 Python 포매터가 소스를 거부했어. 편집기 내용은 바꾸지 않았어.';
      imageStatus.textContent = '서식이 적용되지 않아 기계어도 생성되지 않았어.';
      if (listingStatus) listingStatus.textContent = '서식 실패로 해독할 바이트가 없어.';
      if (formatStatus)
        formatStatus.textContent = '정식 htmlk fmt 검증을 통과하지 못해 편집기를 수정하지 않았어. 아래 진단과 해설을 봐.';
      return;
    }
    const formatted = message.formatted;
    const state = typeof formatted === 'string' ? sourceState(formatted) : {valid:false,bytes:0};
    if (!state.valid) {
      status.textContent = '포매터 결과를 적용하지 않았어.';
      if (formatStatus)
        formatStatus.textContent = '정리된 소스가 ' + SOURCE_LIMIT +
          '바이트 제한을 넘거나 비어 있어 편집기를 그대로 두었어.';
      return;
    }
    if (formatted === snapshot) {
      status.textContent = '실제 Python 포매터: 이미 정식 서식이야.';
      if (formatStatus)
        formatStatus.textContent = '이미 정식 서식이야. 바뀐 것이 없어 (' + state.bytes + '바이트).';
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
    status.textContent = '실제 Python 포매터로 서식을 정리했어. 이 소스는 아직 컴파일되지 않았어.';
    if (formatStatus) {
      const targets = Array.isArray(message.targets) && message.targets.length ?
        ' · 검증 타깃 ' + message.targets.join('·') : '';
      formatStatus.textContent = '정식 서식 적용: ' + message.source_bytes + ' → ' +
        message.formatted_bytes + '바이트 · 문장 트리와 생성 C 해시가 같다는 검증 통과' +
        targets + '. 되돌리려면 서식 되돌리기를 눌러.';
    }
  };

  const applyCompileResult = async message => {
    cleanup();
    if (!message.ok) {
      output.textContent = formatDiagnostics(message.diagnostics);
      renderDiagnostics(message.diagnostics, message.explain);
      status.textContent = '실제 Python 컴파일러가 HTMLK 소스를 거부했어. C/기계어는 생성되지 않았어.';
      imageStatus.textContent = '원본이 거부되어 기계어도 생성되지 않았어.';
      if (listingStatus) listingStatus.textContent = '컴파일 오류로 기계어가 없어 해독할 바이트가 없어.';
      return;
    }
    if (typeof message.c !== 'string' || message.c.length > 131072 ||
        !/^[a-f0-9]{64}$/.test(message.generated_c_sha256 || '')) {
      status.textContent = '컴파일러의 잘못된 결과를 거부했어.';
      return;
    }
    compiledC = message.c;
    output.textContent = compiledC;
    renderDiagnostics(null);
    saveC.disabled = false;
    status.textContent = '실제 HTMLK → C 컴파일 성공 · SHA-256: ' +
      message.generated_c_sha256 + ' · ISO는 아직 생성되지 않았어.';
    const image = message.hkex;
    if (image instanceof Uint8Array) {
      const checked = validateHkex(image);
      const expected = String(message.hkex_sha256 || '');
      if (!checked.ok || image.length > MAX_CODE_BYTES + 32 ||
          !/^[a-f0-9]{64}$/.test(expected) ||
          await browserDigest(image) !== expected) {
        compiledHkex = null;
        saveHkex.disabled = true;
        imageStatus.textContent = '브라우저가 만든 기계어 이미지를 자체 검증에서 거부했어.';
        return;
      }
      compiledHkex = image;
      saveHkex.disabled = false;
      imageStatus.textContent = formatMachineImage(message) +
        ' · 아래 실행 버튼으로 공개 ISO의 ROMFS 슬롯에 이 바이트를 넣어 실제 게스트에서 실행할 수 있어.';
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
      status.textContent = '서식 정리를 되돌렸어. 처음 쓰던 소스 그대로야.';
      if (formatStatus) formatStatus.textContent = '서식 정리를 되돌렸어. 컴파일 결과도 비워졌어.';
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
          throw Error('보안 컨텍스트의 클립보드 기능이 없어. 아래 명령을 직접 복사해.');
        await navigator.clipboard.writeText(reproduceCommandView.textContent);
        if (listingStatus) listingStatus.textContent = compiledImageSha ?
          '로컬 재현 명령을 복사했어. 같은 명령의 이미지 SHA-256이 위 값과 같으면 재현 성공이야.' :
          '로컬 재현 명령을 복사했어. 웹에서 실행한 건 아니야.';
      } catch (error) {
        if (listingStatus) listingStatus.textContent = String(error?.message || error);
      }
    });
  }

  window.addEventListener('pagehide',cleanup,{once:true});
  status.textContent = '선택 기능 · 실제 컴파일러는 버튼을 누르기 전까지 내려받지 않아.';
  imageStatus.textContent = '기계어 생성도 버튼을 누른 뒤에만 실행돼.';
  clearPanel();
}
if (typeof document !== 'undefined') setupBrowserCompiler(document);
