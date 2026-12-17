/* M2-UX6: show exact static grammar emitted by the real typed compiler.
 * Metadata only; no browser parser, compiler or eval of user-supplied source.
 */
export const SCHEMA_URL = '../htmlk-language.json';
export const MAX_SCHEMA_BYTES = 16384;
const NAME = /^[a-z][a-z0-9_-]{0,40}$/;

export function verifyGrammar(schema) {
  if (!schema || schema.schema_version !== 1 ||
      schema.dialect !== 'HTML Kernel Language' ||
      !schema.tags || typeof schema.tags !== 'object' ||
      Array.isArray(schema.tags)) return false;
  const entries = Object.entries(schema.tags);
  if (entries.length < 2 || entries.length > 64 ||
      !Object.hasOwn(schema.tags,'program') ||
      !Object.hasOwn(schema.tags,'main')) return false;
  for (const [tag, spec] of entries) {
    if (!NAME.test(tag) || !spec || typeof spec !== 'object') return false;
    for (const key of ['attributes','required_attributes','parents']) {
      const items = spec[key];
      if (!Array.isArray(items) || items.length > 32 ||
          items.some(item => typeof item !== 'string' || item.length > 50)) return false;
    }
  }
  return Array.isArray(schema.types) && schema.types.length < 32 &&
    typeof schema.limits === 'object';
}

export function matchingTags(schema, query) {
  if (!verifyGrammar(schema)) return [];
  const q = String(query).trim().toLowerCase().slice(0,64);
  return Object.entries(schema.tags).filter(([tag, spec]) =>
    !q || tag.includes(q) || spec.attributes.some(name => name.includes(q)) ||
    spec.parents.some(name => name.includes(q))
  ).sort(([a],[b]) => a.localeCompare(b));
}

export async function loadGrammar(fetchFn = fetch) {
  const response = await fetchFn(SCHEMA_URL, {cache:'no-store',credentials:'omit'});
  if (!response.ok) throw Error(`문법 목록 요청 실패 (HTTP ${response.status})`);
  const source = await response.text();
  if (new TextEncoder().encode(source).byteLength > MAX_SCHEMA_BYTES)
    throw Error('문법 목록 크기 제한(16 KiB) 초과');
  const grammar = JSON.parse(source);
  if (!verifyGrammar(grammar)) throw Error('지원하지 않는 문법 형식');
  return grammar;
}

export function setupGrammar(doc = document, fetchFn = fetch) {
  const list = doc.getElementById('grammar-list');
  const input = doc.getElementById('grammar-search');
  const status = doc.getElementById('grammar-status');
  const details = doc.getElementById('grammar-guide');
  if (!list || !input || !status || !details) return;
  let schema = null;
  function render() {
    if (!schema) return;
    const tags = matchingTags(schema, input.value);
    const nodes = doc.createDocumentFragment();
    for (const [tag, metadata] of tags) {
      const entry = doc.createElement('li');
      const heading = doc.createElement('strong');
      heading.textContent = `<${tag}>`;
      const parents = doc.createElement('span');
      parents.textContent = '허용 위치: ' + metadata.parents.join(', ');
      const attributes = doc.createElement('span');
      attributes.textContent = '속성: ' + (metadata.attributes.join(', ') || '(없음)');
      const required = doc.createElement('span');
      required.textContent = '필수: ' + (metadata.required_attributes.join(', ') || '(없음)');
      entry.append(heading, parents, attributes, required);
      nodes.append(entry);
    }
    list.replaceChildren(nodes);
    status.textContent = `태그 ${tags.length}개 / 전체 ${Object.keys(schema.tags).length}개 · ` +
      (tags.length ? '컴파일러 문법 기준' : '검색어를 바꿔 보세요.');
  }
  input.addEventListener('input', render);
  // Defer first fetch until a visitor deliberately opens this reference.
  // Native code execution, ROMFS and the editor never depend on metadata.
  details.addEventListener('toggle', async () => {
    if (!details.open || schema) return;
    status.textContent = '문법 목록 불러오는 중…';
    try {
      schema = await loadGrammar(fetchFn);
      render();
    } catch (error) {
      const reason = error instanceof SyntaxError ? '문법 데이터 형식 오류' :
        error instanceof TypeError ? '문법 목록을 불러올 수 없습니다' : String(error?.message || error);
      status.textContent = reason + ' · 접었다 펼치면 다시 시도합니다.';
    }
  });
  status.textContent = '목록을 펼치면 태그와 속성을 불러옵니다.';
}
if (typeof document !== 'undefined') setupGrammar(document);
