/*
 * M2-UX7-E: put a browser-generated HKEX image into the published guest ISO,
 * inside this browser tab and nowhere else.
 *
 * The published `html-kernel-live.iso` already carries one bounded ROMFS file,
 * `/apps/hello.hke`, whose bytes the kernel copies into a CPL3 code page and
 * executes on `run /apps/hello.hke`. This module rewrites exactly that file:
 *
 *   ISO9660 primary volume -> `/boot/kernel` ELF -> its ROMFS file table
 *     -> `/apps/hello.hke` record {path pointer, data pointer, byte length}
 *
 * Nothing else in the ISO is touched: the kernel text, the page tables, the
 * Limine files and the other ROMFS files stay byte-identical, and the visitor's
 * file on disk is never modified (the caller patches a memory copy).
 *
 * Two placements, both inside the kernel's own loadable image:
 *   in-place      the new image fits the slot the pinned image occupied.
 *   segment-tail  it does not, so it is written into the unused tail of one
 *                 PT_LOAD segment's last page and that segment's filesz/memsz
 *                 are extended by the exact byte count, so the loader maps and
 *                 fills it. The pinned bytes are zeroed.
 *
 * Every step is fail-closed: an ISO, ELF, ROMFS record or HKEX that does not
 * match the expected shape is refused with a named `HKI_*` error instead of a
 * guess, and the patched buffer is re-parsed and compared with the original
 * before it is returned.
 */

export const HKEX_HEADER_BYTES = 32;
export const HKEX_MAX_CODE_BYTES = 4064;
export const HKEX_MAX_IMAGE_BYTES = HKEX_HEADER_BYTES + HKEX_MAX_CODE_BYTES;
export const SECTOR_BYTES = 2048;
export const PAGE_BYTES = 4096;
export const DEFAULT_ROMFS_PATH = '/apps/hello.hke';
const MAX_DIRECTORY_DEPTH = 4;
const MAX_DIRECTORY_ENTRIES = 256;
const MAX_PROGRAM_HEADERS = 32;
const MAX_CHANGED_RANGES = 16;
const PAGE = BigInt(PAGE_BYTES);

export class HkexIsoError extends Error {
  constructor(code, message) {
    super(message);
    this.name = 'HkexIsoError';
    this.code = code;
  }
}

const refuse = (code, message) => {
  throw new HkexIsoError(code, message);
};

const hex = value => '0x' + BigInt(value).toString(16);

/* FNV-1a over the code page, identical to boot/user_image.c. */
export function hkexChecksum(bytes) {
  let hash = 2166136261;
  for (let index = 0; index < bytes.length; index++) {
    hash = Math.imul(hash ^ bytes[index], 16777619) >>> 0;
  }
  return hash >>> 0;
}

/* The same header contract boot/user_image.c enforces before Ring3 entry. */
export function validateHkexImage(source) {
  const bytes = source instanceof Uint8Array ? source : new Uint8Array(source || []);
  if (bytes.length < HKEX_HEADER_BYTES + 1 || bytes.length > HKEX_MAX_IMAGE_BYTES) {
    refuse('HKI_HKEX_SIZE', 'HKEX 크기는 33~4,096바이트여야 합니다.');
  }
  if (bytes[0] !== 0x48 || bytes[1] !== 0x4b || bytes[2] !== 0x45 || bytes[3] !== 0x58) {
    refuse('HKI_HKEX_MAGIC', 'HKEX 식별자가 없습니다.');
  }
  if (bytes[4] !== 1 || bytes[5] !== HKEX_HEADER_BYTES || bytes[6] !== 0 || bytes[7] !== 0) {
    refuse('HKI_HKEX_VERSION', '지원하지 않는 HKEX 버전 또는 헤더 크기입니다.');
  }
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  const entry = view.getUint32(8, true);
  const codeBytes = view.getUint32(12, true);
  const checksum = view.getUint32(16, true);
  for (let index = 20; index < HKEX_HEADER_BYTES; index++) {
    if (bytes[index] !== 0) refuse('HKI_HKEX_HEADER', 'HKEX 예약 바이트가 0이 아닙니다.');
  }
  if (entry !== 0) refuse('HKI_HKEX_ENTRY', 'HKEX 진입 오프셋은 0이어야 합니다.');
  if (codeBytes < 1 || codeBytes > HKEX_MAX_CODE_BYTES) {
    refuse('HKI_HKEX_CODE', 'HKEX 코드 길이가 허용 범위를 벗어났습니다.');
  }
  if (bytes.length !== HKEX_HEADER_BYTES + codeBytes) {
    refuse('HKI_HKEX_LENGTH', 'HKEX 헤더의 길이와 실제 바이트 수가 다릅니다.');
  }
  const actual = hkexChecksum(bytes.subarray(HKEX_HEADER_BYTES));
  if (actual !== checksum) {
    refuse('HKI_HKEX_CHECKSUM', 'HKEX 코드의 FNV-1a 체크섬이 일치하지 않습니다.');
  }
  return {imageBytes: bytes.length, codeBytes, codeFnv1a: checksum};
}

/* Read a both-endian ISO9660 number (little + big halves must agree). */
function bothEndian(data, offset) {
  const little = (data[offset] | (data[offset + 1] << 8) |
    (data[offset + 2] << 16) | (data[offset + 3] << 24)) >>> 0;
  const big = ((data[offset + 4] << 24) | (data[offset + 5] << 16) |
    (data[offset + 6] << 8) | data[offset + 7]) >>> 0;
  if (little !== big) refuse('HKI_ISO_FORMAT', 'ISO9660 숫자 필드의 두 사본이 다릅니다.');
  return little;
}

function readU32(data, offset) {
  return (data[offset] | (data[offset + 1] << 8) |
          (data[offset + 2] << 16) | (data[offset + 3] << 24)) >>> 0;
}

function readU64(data, offset) {
  let value = 0n;
  for (let index = 7; index >= 0; index--) value = (value << 8n) | BigInt(data[offset + index]);
  return value;
}

function writeU64(data, offset, value) {
  let rest = BigInt(value);
  for (let index = 0; index < 8; index++) {
    data[offset + index] = Number(rest & 0xffn);
    rest >>= 8n;
  }
}

function normalizeName(raw) {
  let text = '';
  for (let index = 0; index < raw.length; index++) {
    if (raw[index] < 0x20 || raw[index] > 0x7e) return null;
    text += String.fromCharCode(raw[index]);
  }
  const base = text.split(';')[0].replace(/\.+$/, '').toLowerCase();
  if (!base || base === '.' || base === '..' || base.includes('/') || base.includes('\0')) {
    return null;
  }
  return base;
}

function parseIso9660Directory(data, lba, size, base, depth, out) {
  if (depth > MAX_DIRECTORY_DEPTH) refuse('HKI_ISO_DEPTH', 'ISO9660 디렉터리 깊이 제한을 초과했습니다.');
  const start = lba * SECTOR_BYTES;
  const end = start + size;
  if (start < 0 || end > data.length) refuse('HKI_ISO_RANGE', '디렉터리 범위가 ISO 크기를 벗어났습니다.');
  let position = start;
  while (position < end) {
    const length = data[position];
    if (length === 0) {
      position = (Math.floor(position / SECTOR_BYTES) + 1) * SECTOR_BYTES;
      continue;
    }
    if (length < 34 || position + length > end) {
      refuse('HKI_ISO_FORMAT', 'ISO9660 디렉터리 레코드 길이 오류');
    }
    const flags = data[position + 25];
    const nameLength = data[position + 32];
    if (nameLength < 1 || 33 + nameLength > length) {
      refuse('HKI_ISO_FORMAT', 'ISO9660 이름 길이 오류');
    }
    const extent = bothEndian(data, position + 2);
    const extentSize = bothEndian(data, position + 10);
    const name = normalizeName(data.subarray(position + 33, position + 33 + nameLength));
    if (name !== null) {
      const path = base + '/' + name;
      if (out.length >= MAX_DIRECTORY_ENTRIES) {
        refuse('HKI_ISO_ENTRIES', 'ISO9660 항목 수 제한 초과');
      }
      out.push({path, extent, size: extentSize, directory: (flags & 2) !== 0, recordOffset: position});
      if (flags & 2) parseIso9660Directory(data, extent, extentSize, path, depth + 1, out);
    }
    position += length;
  }
}

function parseIso9660(data) {
  if (data.length < 17 * SECTOR_BYTES || data.length % SECTOR_BYTES !== 0) {
    refuse('HKI_ISO_SIZE', 'ISO9660 크기는 2,048바이트의 배수여야 합니다.');
  }
  const descriptor = 16 * SECTOR_BYTES;
  if (data[descriptor] !== 1 ||
      data[descriptor + 1] !== 0x43 || data[descriptor + 2] !== 0x44 ||
      data[descriptor + 3] !== 0x30 || data[descriptor + 4] !== 0x30 ||
      data[descriptor + 5] !== 0x31 || data[descriptor + 6] !== 1) {
    refuse('HKI_ISO_FORMAT', '16번 섹터에 ISO9660 기본 볼륨 설명자가 없습니다.');
  }
  const volumeSectors = bothEndian(data, descriptor + 80);
  if (volumeSectors * SECTOR_BYTES !== data.length) {
    refuse('HKI_ISO_SIZE', 'ISO9660 볼륨 크기와 파일 길이가 다릅니다.');
  }
  const rootLength = data[descriptor + 156];
  if (rootLength < 34) refuse('HKI_ISO_FORMAT', '루트 디렉터리 레코드가 없습니다.');
  const rootLba = bothEndian(data, descriptor + 158);
  const rootSize = bothEndian(data, descriptor + 166);
  const entries = [];
  parseIso9660Directory(data, rootLba, rootSize, '', 0, entries);
  return {entries, volumeSectors};
}

/* PT_LOAD segments, with virtual addresses kept as BigInt (0xffffffff8... does
 * not fit a double, and a rounded address would patch the wrong bytes). */
function parseElf(kernel) {
  if (kernel.length < 64) refuse('HKI_ELF_FORMAT', 'ELF64 헤더를 읽기에 커널 파일이 너무 작습니다.');
  if (kernel[0] !== 0x7f || kernel[1] !== 0x45 || kernel[2] !== 0x4c || kernel[3] !== 0x46) {
    refuse('HKI_ELF_FORMAT', 'ELF 커널 파일이 필요합니다.');
  }
  if (kernel[4] !== 2 || kernel[5] !== 1) refuse('HKI_ELF_FORMAT', '리틀 엔디언 ELF64만 지원합니다.');
  const view = new DataView(kernel.buffer, kernel.byteOffset, kernel.byteLength);
  if (view.getUint16(16, true) !== 2) refuse('HKI_ELF_TYPE', 'ELF 실행 파일(ET_EXEC)만 지원합니다.');
  if (view.getUint16(18, true) !== 62) refuse('HKI_ELF_MACHINE', 'x86-64 ELF만 지원합니다.');
  const phoff = Number(view.getBigUint64(32, true));
  const phentsize = view.getUint16(54, true);
  const phnum = view.getUint16(56, true);
  if (phoff < 64 || phentsize < 56 || phnum < 1 || phnum > MAX_PROGRAM_HEADERS ||
      phoff + phentsize * phnum > kernel.length) {
    refuse('HKI_ELF_FORMAT', 'ELF 프로그램 헤더 오류');
  }
  const segments = [];
  for (let index = 0; index < phnum; index++) {
    const at = phoff + index * phentsize;
    if (view.getUint32(at, true) !== 1) continue; /* PT_LOAD only */
    const offset = Number(view.getBigUint64(at + 8, true));
    const vaddr = view.getBigUint64(at + 16, true);
    const filesz = Number(view.getBigUint64(at + 32, true));
    const memsz = Number(view.getBigUint64(at + 40, true));
    if (filesz > memsz || offset + filesz > kernel.length) {
      refuse('HKI_ELF_SEGMENT', 'ELF 로드 세그먼트 범위 오류');
    }
    /* The patcher maps file offsets to virtual addresses by this congruence. */
    if (((vaddr - BigInt(offset)) % PAGE + PAGE) % PAGE !== 0n) {
      refuse('HKI_ELF_SEGMENT', 'ELF 세그먼트의 파일/가상 주소 정렬이 다릅니다.');
    }
    segments.push({programHeaderOffset: at, offset, vaddr, filesz, memsz});
  }
  if (segments.length === 0) refuse('HKI_ELF_SEGMENT', 'ELF 로드 세그먼트가 없습니다.');
  for (let a = 0; a < segments.length; a++) {
    const left = segments[a];
    const leftVaEnd = left.vaddr + BigInt(left.memsz);
    for (let b = a + 1; b < segments.length; b++) {
      const right = segments[b];
      if (left.offset + left.filesz > right.offset &&
          right.offset + right.filesz > left.offset) {
        refuse('HKI_ELF_SEGMENT', 'ELF 세그먼트의 파일 범위가 겹칩니다.');
      }
      if (leftVaEnd > right.vaddr && right.vaddr + BigInt(right.memsz) > left.vaddr) {
        refuse('HKI_ELF_SEGMENT', 'ELF 세그먼트의 가상 주소 범위가 겹칩니다.');
      }
    }
  }
  segments.sort((a, b) => a.offset - b.offset);
  return segments;
}

function vaddrToOffset(segments, vaddr) {
  const hits = segments.filter(s => vaddr >= s.vaddr && vaddr < s.vaddr + BigInt(s.filesz));
  if (hits.length !== 1) refuse('HKI_ELF_MAP', '가상 주소를 파일 오프셋으로 변환할 수 없습니다.');
  return hits[0].offset + Number(vaddr - hits[0].vaddr);
}

function offsetToVaddr(segments, offset) {
  const hits = segments.filter(s => offset >= s.offset && offset < s.offset + s.filesz);
  if (hits.length !== 1) refuse('HKI_ELF_MAP', '파일 오프셋을 가상 주소로 변환할 수 없습니다.');
  return hits[0].vaddr + BigInt(offset - hits[0].offset);
}

function findSequence(haystack, needle, from = 0) {
  if (!needle.length) return -1;
  const last = haystack.length - needle.length;
  outer: for (let index = Math.max(0, from); index <= last; index++) {
    if (haystack[index] !== needle[0]) continue;
    for (let offset = 1; offset < needle.length; offset++) {
      if (haystack[index + offset] !== needle[offset]) continue outer;
    }
    return index;
  }
  return -1;
}

function findRomfsRecord(kernel, segments, path) {
  const needle = new TextEncoder().encode(path + '\0');
  const pathOffset = findSequence(kernel, needle);
  if (pathOffset < 0) refuse('HKI_ROMFS_PATH', '커널 ROMFS에 경로가 없습니다. ' + path);
  if (findSequence(kernel, needle, pathOffset + 1) >= 0) {
    refuse('HKI_ROMFS_PATH', '커널에 같은 경로가 여러 번 나타납니다.');
  }
  const pathVaddr = offsetToVaddr(segments, pathOffset);
  const pointer = new Uint8Array(8);
  writeU64(pointer, 0, pathVaddr);
  let found = null;
  let cursor = 0;
  for (;;) {
    const at = findSequence(kernel, pointer, cursor);
    if (at < 0) break;
    cursor = at + 1;
    if (at + 24 > kernel.length) continue;
    const dataVaddr = readU64(kernel, at + 8);
    const length = readU64(kernel, at + 16);
    if (length < BigInt(HKEX_HEADER_BYTES + 1) || length > BigInt(HKEX_MAX_IMAGE_BYTES)) continue;
    const bytes = Number(length);
    let dataOffset;
    try {
      dataOffset = vaddrToOffset(segments, dataVaddr);
    } catch (error) {
      continue;
    }
    if (dataOffset + bytes > kernel.length) continue;
    if (kernel[dataOffset] !== 0x48 || kernel[dataOffset + 1] !== 0x4b ||
        kernel[dataOffset + 2] !== 0x45 || kernel[dataOffset + 3] !== 0x58) continue;
    if (readU32(kernel, dataOffset + 12) !== bytes - HKEX_HEADER_BYTES) continue;
    try {
      validateHkexImage(kernel.subarray(dataOffset, dataOffset + bytes));
    } catch (error) {
      continue;
    }
    if (found !== null) refuse('HKI_ROMFS_RECORD', '경로에 대응하는 ROMFS 레코드가 여러 개입니다.');
    found = {recordOffset: at, pathVaddr, pathOffset, dataVaddr, length: bytes, dataOffset};
  }
  if (found === null) refuse('HKI_ROMFS_RECORD', 'ROMFS 파일 테이블에 레코드가 없습니다. ' + path);
  return found;
}

/* Unused room in the last page of each loadable segment: the loader maps whole
 * pages, so bytes just past memsz share the page but belong to no section. */
export function segmentTailSlots(segments) {
  const mapped = segments.map(s => ({
    start: s.vaddr - s.vaddr % PAGE,
    end: (s.vaddr + BigInt(s.memsz) + PAGE - 1n) / PAGE * PAGE,
  }));
  const slots = [];
  for (let index = 0; index < segments.length; index++) {
    const segment = segments[index];
    const start = segment.vaddr + BigInt(segment.memsz);
    let end = (start + PAGE - 1n) / PAGE * PAGE;
    for (let other = 0; other < mapped.length; other++) {
      if (other === index) continue;
      if (start < mapped[other].end && mapped[other].start < end) {
        end = end < mapped[other].start ? end : mapped[other].start;
      }
    }
    if (end <= start) continue;
    const size = Number(end - start);
    const fileStart = segment.offset + Number(start - segment.vaddr);
    const fileEnd = fileStart + size;
    let ok = fileStart >= segment.offset + segment.filesz;
    for (const other of segments) {
      if (other === segment) continue;
      if (fileEnd > other.offset && other.offset + other.filesz > fileStart) ok = false;
    }
    if (!ok) continue;
    slots.push({size, vaddr: start, end, segment, fileStart});
  }
  slots.sort((a, b) => b.size - a.size);
  return slots;
}

function changedRanges(before, after) {
  const ranges = [];
  let start = -1;
  const limit = Math.min(before.length, after.length);
  for (let index = 0; index < limit; index++) {
    if (before[index] !== after[index]) {
      if (start < 0) start = index;
    } else if (start >= 0) {
      ranges.push([start, index]);
      start = -1;
      if (ranges.length > MAX_CHANGED_RANGES) return null;
    }
  }
  if (start >= 0) ranges.push([start, limit]);
  if (ranges.length > MAX_CHANGED_RANGES) return null;
  return ranges;
}

/*
 * Patch `hkexSource` into `isoSource` at `path` and return a report whose
 * `patchedBytes` is a new buffer. Neither input buffer is modified. Every other
 * ISO entry is compared byte for byte with the original before returning.
 */
export function patchIsoWithHkex(isoSource, hkexSource, options = {}) {
  const path = typeof options.path === 'string' ? options.path : DEFAULT_ROMFS_PATH;
  if (!/^\/[A-Za-z0-9_\-.\/]+$/.test(path)) refuse('HKI_PATH', 'ROMFS 경로 형식 오류');
  const iso = isoSource instanceof Uint8Array ? isoSource : new Uint8Array(isoSource || []);
  const hkex = hkexSource instanceof Uint8Array ? hkexSource : new Uint8Array(hkexSource || []);
  const image = validateHkexImage(hkex);

  const {entries} = parseIso9660(iso);
  const kernels = entries.filter(entry => !entry.directory && entry.path === '/boot/kernel');
  if (kernels.length !== 1) refuse('HKI_KERNEL_ENTRY', 'ISO에 /boot/kernel 파일이 정확히 하나 있어야 합니다.');
  const kernel = kernels[0];
  const kernelOffset = kernel.extent * SECTOR_BYTES;
  if (kernelOffset + kernel.size > iso.length) refuse('HKI_ISO_RANGE', '커널 파일 범위가 ISO 크기를 벗어났습니다.');
  const kernelBytes = iso.subarray(kernelOffset, kernelOffset + kernel.size);
  const segments = parseElf(kernelBytes);
  const record = findRomfsRecord(kernelBytes, segments, path);

  const patched = iso.slice();
  const patchedKernel = patched.subarray(kernelOffset, kernelOffset + kernel.size);
  const report = {
    path,
    isoBytes: iso.length,
    kernelIsoOffset: kernelOffset,
    kernelBytes: kernel.size,
    romfsRecordIsoOffset: kernelOffset + record.recordOffset,
    previousImageBytes: record.length,
    imageBytes: image.imageBytes,
    codeBytes: image.codeBytes,
    codeFnv1a: image.codeFnv1a,
    placement: 'in-place',
    destinationIsoOffset: kernelOffset + record.dataOffset,
    destinationVaddr: hex(record.dataVaddr),
    previousVaddr: hex(record.dataVaddr),
    segmentExtension: null,
    changedRanges: null,
  };

  if (image.imageBytes <= record.length) {
    patchedKernel.fill(0, record.dataOffset, record.dataOffset + record.length);
    patchedKernel.set(hkex, record.dataOffset);
    writeU64(patchedKernel, record.recordOffset + 16, image.imageBytes);
  } else {
    const slots = segmentTailSlots(segments);
    const slot = slots.find(candidate => candidate.size >= image.imageBytes);
    if (!slot) {
      refuse('HKI_NO_SPACE', '이미지를 저장할 공간이 부족합니다. 사용 가능한 공간은 ' +
             (slots.length ? slots[0].size : 0) + '바이트입니다.');
    }
    const segment = slot.segment;
    const fileEnd = slot.fileStart + image.imageBytes;
    if (fileEnd > kernelBytes.length) {
      refuse('HKI_NO_SPACE', '이미지가 커널 파일의 범위를 벗어납니다.');
    }
    const newFileSize = fileEnd - segment.offset;
    const newMemSize = Math.max(segment.memsz, newFileSize);
    writeU64(patchedKernel, segment.programHeaderOffset + 32, newFileSize); /* p_filesz */
    writeU64(patchedKernel, segment.programHeaderOffset + 40, newMemSize);  /* p_memsz */
    /* Do not strand the pinned image bytes in a page the guest could still read. */
    patchedKernel.fill(0, record.dataOffset, record.dataOffset + record.length);
    patchedKernel.set(hkex, slot.fileStart);
    writeU64(patchedKernel, record.recordOffset + 8, slot.vaddr);
    writeU64(patchedKernel, record.recordOffset + 16, image.imageBytes);
    report.placement = 'segment-tail';
    report.destinationIsoOffset = kernelOffset + slot.fileStart;
    report.destinationVaddr = hex(slot.vaddr);
    report.segmentExtension = {
      programHeaderIsoOffset: kernelOffset + segment.programHeaderOffset,
      fileszBytes: newFileSize,
      memszBytes: newMemSize,
    };
  }

  /* Re-read the patched buffer with the same parser and prove the result. */
  const check = parseIso9660(patched);
  const checkKernels = check.entries.filter(entry => !entry.directory && entry.path === '/boot/kernel');
  if (checkKernels.length !== 1) refuse('HKI_VERIFY', '패치 후 커널 항목 수가 1개가 아닙니다.');
  const checkKernelOffset = checkKernels[0].extent * SECTOR_BYTES;
  const checkKernel = patched.subarray(checkKernelOffset, checkKernelOffset + checkKernels[0].size);
  const checkRecord = findRomfsRecord(checkKernel, parseElf(checkKernel), path);
  if (checkRecord.length !== image.imageBytes) refuse('HKI_VERIFY', '패치 후 ROMFS 길이가 새 이미지와 다릅니다.');
  for (let index = 0; index < image.imageBytes; index++) {
    if (checkKernel[checkRecord.dataOffset + index] !== hkex[index]) {
      refuse('HKI_VERIFY', '패치 후 ROMFS 바이트가 새 이미지와 다릅니다.');
    }
  }
  const sameBytes = (expected, actual) => {
    if (expected.length !== actual.length) return false;
    for (let index = 0; index < expected.length; index++) {
      if (expected[index] !== actual[index]) return false;
    }
    return true;
  };
  for (const entry of entries) {
    if (entry.directory || entry.path === path || entry.path === '/boot/kernel') continue;
    const other = check.entries.find(candidate => candidate.path === entry.path &&
      candidate.directory === entry.directory);
    if (!other) refuse('HKI_VERIFY', '패치 후 ISO에서 다른 항목이 사라졌습니다.');
    const start = entry.extent * SECTOR_BYTES;
    const otherStart = other.extent * SECTOR_BYTES;
    if (!sameBytes(iso.subarray(start, start + entry.size),
                   patched.subarray(otherStart, otherStart + other.size))) {
      refuse('HKI_VERIFY', '패치로 다른 파일이 변경됐습니다. ' + entry.path);
    }
  }
  report.changedRanges = changedRanges(iso, patched);
  report.patchedBytes = patched;
  return report;
}
