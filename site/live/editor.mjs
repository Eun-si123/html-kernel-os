/* M2-UX4: edit and download HTMLK. Compilation lives in compile.mjs.
 * The real native ISO toolchain must run separately before importing an ISO.
 * Pure exports are tested in Node without DOM/emulation mocks. */
export const SOURCE_LIMIT = 4096;
export const EXPORT_FILENAME = 'htmlk-program.html';
export const TEMPLATE = `<!-- HTMLK - Ring 3 -->
<program>
  <main>
    <let name="value" type="u64" value="2026"/>
    <print value="value"/>
    <halt/>
  </main>
</program>
`;
export const BUILD_COMMAND = 'python3 scripts/build_live_site.py --source ' +
  EXPORT_FILENAME + ' --out-dir build/my-html-os';
export function sourceBytes(text) {
  return new TextEncoder().encode(text);
}
export function sourceState(text) {
  const bytes = sourceBytes(text);
  return { bytes: bytes.length, valid: bytes.length > 0 && bytes.length <= SOURCE_LIMIT };
}
export function setupEditor(doc = document) {
  const editor = doc.getElementById('html-editor');
  const count = doc.getElementById('editor-bytes');
  const status = doc.getElementById('editor-status');
  const save = doc.getElementById('editor-save');
  const reset = doc.getElementById('editor-reset');
  const copy = doc.getElementById('editor-copy');
  const command = doc.getElementById('editor-command');
  if (!editor || !count || !status || !save || !reset || !copy || !command) return;
  editor.value = TEMPLATE;
  command.textContent = BUILD_COMMAND;
  function refresh() {
    const state = sourceState(editor.value);
    count.textContent = `${state.bytes} / ${SOURCE_LIMIT} 바이트 (UTF-8)`;
    save.disabled = !state.valid;
    editor.setAttribute('aria-invalid', String(!state.valid));
    if (!state.valid) {
      status.textContent = `UTF-8 기준 1~${SOURCE_LIMIT}바이트로 작성하세요.`;
    } else {
      status.textContent = '';
    }
  }
  editor.addEventListener('input', refresh);
  reset.addEventListener('click', () => {
    if (editor.value !== TEMPLATE && !window.confirm('편집한 내용을 지우고 기본 예제를 복원하시겠습니까?')) return;
    editor.value = TEMPLATE;
    // Programmatic reset must invalidate any previously compiled C snapshot.
    editor.dispatchEvent(new Event('input', {bubbles:true}));
  });
  save.addEventListener('click', () => {
    if (!sourceState(editor.value).valid) return;
    const blob = new Blob([sourceBytes(editor.value)], {type:'text/html;charset=utf-8'});
    const url = URL.createObjectURL(blob);
    try {
      const anchor = doc.createElement('a');
      anchor.href = url;
      anchor.download = EXPORT_FILENAME;
      doc.body.appendChild(anchor);
      anchor.click();
      anchor.remove();
      status.textContent = 'HTMLK 소스 다운로드를 요청했습니다.';
    } finally {
      // Defer revocation until the browser has initiated the download.
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    }
  });
  const copyStatus = doc.getElementById('build-copy-status') || status;
  copy.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(BUILD_COMMAND);
      copyStatus.textContent = '빌드 명령을 복사했습니다.';
    } catch {
      copyStatus.textContent = '복사할 수 없습니다. 위 명령을 직접 선택해 복사하세요.';
    }
  });
  refresh();
}
if (typeof document !== 'undefined') setupEditor(document);
