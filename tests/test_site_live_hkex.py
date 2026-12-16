"""M2-UX7-E: the in-memory HKEX→ROMFS patch and its page wiring.

These are unit tests of one pure ES module with a synthetic but structurally
identical ISO9660 + ELF64 + ROMFS fixture, plus static checks of the page that
uses it. They do NOT boot a guest: real CPU execution is evidenced by
`docs/M2_BROWSER_HKEX.md` (local Chromium + v86) and, on the published site, by
the page's own COM1 markers.
"""
from __future__ import annotations

import json
import os
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / 'site'
MODULE = SITE / 'live' / 'hkex-iso.mjs'
LIVE_JS = SITE / 'live' / 'live.js'
LIVE_HTML = SITE / 'live' / 'index.html'

PAGE = 4096
SECTOR = 2048
KERNEL_LBA = 30
KERNEL_SECTORS = 6
TOTAL_SECTORS = 64
KERNEL_OFFSET = 0x1000
SEG1_VA = 0xFFFFFFFF80000000
SEG2_OFFSET = 0x2000
SEG2_VA = 0xFFFFFFFF80001000
PATH = b'/apps/hello.hke\0'


def fnv1a(code: bytes) -> int:
    value = 2166136261
    for byte in code:
        value = ((value ^ byte) * 16777619) & 0xFFFFFFFF
    return value


def make_hkex(code: bytes) -> bytes:
    header = bytearray(32)
    header[0:4] = b'HKEX'
    header[4] = 1
    header[5] = 32
    struct.pack_into('<I', header, 8, 0)
    struct.pack_into('<I', header, 12, len(code))
    struct.pack_into('<I', header, 16, fnv1a(code))
    return bytes(header) + code


def both_endian32(value: int) -> bytes:
    return struct.pack('<I', value) + struct.pack('>I', value)


def both_endian16(value: int) -> bytes:
    return struct.pack('<H', value) + struct.pack('>H', value)


def dir_record(name: bytes, extent: int, size: int, flags: int) -> bytes:
    body = bytearray()
    body += b'\x00'                                  # record length, patched later
    body += b'\x00'                                  # extended attribute length
    body += both_endian32(extent)
    body += both_endian32(size)
    body += bytes(7)                                 # date
    body += bytes([flags])
    body += bytes(1)                                 # unit size
    body += bytes(1)                                 # interleave gap
    body += both_endian16(1)                         # volume sequence
    body += bytes([len(name)])
    body += name
    if len(body) % 2:
        body += b'\x00'
    body[0] = len(body)
    return bytes(body)


def build_fixture() -> tuple[bytes, bytes, bytes]:
    """Return (iso, small_hkex, big_hkex) with the pinned image in the ROMFS."""
    pinned_code = bytes(range(1, 89))                 # 88 code bytes -> 120 total
    pinned = make_hkex(pinned_code)

    kernel = bytearray(0x3000)
    kernel[0:4] = b'\x7fELF'
    kernel[4] = 2                                     # ELF64
    kernel[5] = 1                                     # little endian
    kernel[6] = 1
    struct.pack_into('<H', kernel, 16, 2)             # ET_EXEC
    struct.pack_into('<H', kernel, 18, 62)            # EM_X86_64
    struct.pack_into('<I', kernel, 20, 1)
    struct.pack_into('<Q', kernel, 32, 64)            # e_phoff
    struct.pack_into('<H', kernel, 52, 64)            # e_ehsize
    struct.pack_into('<H', kernel, 54, 56)            # e_phentsize
    struct.pack_into('<H', kernel, 56, 2)             # e_phnum
    for index, (offset, vaddr) in enumerate(((KERNEL_OFFSET, SEG1_VA),
                                             (SEG2_OFFSET, SEG2_VA))):
        at = 64 + index * 56
        struct.pack_into('<I', kernel, at, 1)         # PT_LOAD
        struct.pack_into('<I', kernel, at + 4, 5)     # R+X
        struct.pack_into('<Q', kernel, at + 8, offset)
        struct.pack_into('<Q', kernel, at + 16, vaddr)
        struct.pack_into('<Q', kernel, at + 24, vaddr)
        struct.pack_into('<Q', kernel, at + 32, 0x100)  # p_filesz
        struct.pack_into('<Q', kernel, at + 40, 0x100)  # p_memsz
        struct.pack_into('<Q', kernel, at + 48, PAGE)

    path_offset = KERNEL_OFFSET + 0x20
    kernel[path_offset:path_offset + len(PATH)] = PATH
    record_offset = KERNEL_OFFSET + 0x60
    image_offset = KERNEL_OFFSET + 0x80
    struct.pack_into('<Q', kernel, record_offset, SEG1_VA + 0x20)
    struct.pack_into('<Q', kernel, record_offset + 8, SEG1_VA + 0x80)
    struct.pack_into('<Q', kernel, record_offset + 16, len(pinned))
    kernel[image_offset:image_offset + len(pinned)] = pinned
    assert image_offset + len(pinned) < KERNEL_OFFSET + 0x100

    iso = bytearray(TOTAL_SECTORS * SECTOR)
    pvd = 16 * SECTOR
    iso[pvd] = 1
    iso[pvd + 1:pvd + 6] = b'CD001'
    iso[pvd + 6] = 1
    iso[pvd + 80:pvd + 88] = both_endian32(TOTAL_SECTORS)
    iso[pvd + 120:pvd + 124] = both_endian16(1)
    iso[pvd + 124:pvd + 128] = both_endian16(1)
    iso[pvd + 128:pvd + 132] = both_endian16(SECTOR)
    root = 20 * SECTOR
    iso[pvd + 156:pvd + 156 + 34] = dir_record(b'\x00', 20, SECTOR, 2)
    root_dir = (dir_record(b'\x00', 20, SECTOR, 2) +
                dir_record(b'\x01', 20, SECTOR, 2) +
                dir_record(b'BOOT', 21, SECTOR, 2))
    iso[root:root + len(root_dir)] = root_dir
    boot = 21 * SECTOR
    boot_dir = (dir_record(b'\x00', 21, SECTOR, 2) +
                dir_record(b'\x01', 20, SECTOR, 2) +
                dir_record(b'KERNEL.;1', KERNEL_LBA, len(kernel), 0))
    iso[boot:boot + len(boot_dir)] = boot_dir
    iso[KERNEL_LBA * SECTOR:KERNEL_LBA * SECTOR + len(kernel)] = kernel

    small = make_hkex(bytes(range(1, 69)))           # 100 bytes, fits in place
    big = make_hkex(bytes((index * 7 + 3) & 0xFF for index in range(268)))
    return bytes(iso), small, big


NODE_HARNESS = r'''
import {readFileSync} from 'node:fs';
const [moduleUrl, dir] = process.argv.slice(2);
const mod = await import(moduleUrl);
const read = name => new Uint8Array(readFileSync(dir + '/' + name));
const cases = {};
function run(name, fn) {
  try { cases[name] = {ok: true, value: fn()}; }
  catch (error) { cases[name] = {ok: false, code: error.code || null, message: String(error.message)}; }
}
const iso = read('fixture.iso');
const small = read('small.hke');
const big = read('big.hke');
let smallReport = null, bigReport = null;
run('small', () => {
  const before = iso.slice();
  const report = mod.patchIsoWithHkex(iso, small);
  smallReport = report;
  if (report.placement !== 'in-place') throw Error('expected in-place');
  if (before.length !== iso.length) throw Error('input length changed');
  for (let i = 0; i < iso.length; i++) if (iso[i] !== before[i]) throw Error('input buffer mutated');
  return {
    placement: report.placement,
    previousImageBytes: report.previousImageBytes,
    imageBytes: report.imageBytes,
    destinationVaddr: report.destinationVaddr,
    romfsRecordIsoOffset: report.romfsRecordIsoOffset,
    changedBytes: report.changedRanges.reduce((total, [a, b]) => total + (b - a), 0),
    changedRanges: report.changedRanges,
    patchedLength: report.patchedBytes.length,
  };
});
run('big', () => {
  const report = mod.patchIsoWithHkex(iso, big);
  bigReport = report;
  if (report.placement !== 'segment-tail') throw Error('expected segment-tail');
  return {
    placement: report.placement,
    previousImageBytes: report.previousImageBytes,
    imageBytes: report.imageBytes,
    destinationVaddr: report.destinationVaddr,
    segmentExtension: report.segmentExtension,
    changedBytes: report.changedRanges.reduce((total, [a, b]) => total + (b - a), 0),
    patchedLength: report.patchedBytes.length,
  };
});
run('roundtrip', () => {
  /* The patched buffer must itself be patchable again with the same image. */
  const again = mod.patchIsoWithHkex(bigReport.patchedBytes, big);
  return {placement: again.placement, imageBytes: again.imageBytes,
          idempotentBytes: again.changedRanges.reduce((t, [a, b]) => t + (b - a), 0)};
});
run('oversize', () => {
  const code = new Uint8Array(4064).map((_, index) => index & 0xFF);
  const huge = new Uint8Array(32 + code.length);
  huge.set([0x48, 0x4b, 0x45, 0x58, 1, 32, 0, 0], 0);
  const view = new DataView(huge.buffer);
  view.setUint32(8, 0, true);
  view.setUint32(12, code.length, true);
  view.setUint32(16, mod.hkexChecksum(code), true);
  huge.set(code, 32);
  return mod.patchIsoWithHkex(iso, huge);
});
run('badChecksum', () => {
  const broken = small.slice();
  broken[40] ^= 0xff;
  return mod.patchIsoWithHkex(iso, broken);
});
run('badMagic', () => {
  const broken = small.slice();
  broken[0] = 0x47;
  return mod.patchIsoWithHkex(iso, broken);
});
run('missingPath', () => mod.patchIsoWithHkex(iso, small, {path: '/apps/missing.hke'}));
run('badIso', () => {
  const broken = iso.slice();
  broken[16 * 2048 + 1] = 0x58;
  return mod.patchIsoWithHkex(broken, small);
});
run('badElf', () => {
  const broken = iso.slice();
  broken[30 * 2048] = 0x00;  /* ELF magic of the kernel file */
  return mod.patchIsoWithHkex(broken, small);
});
run('removedPath', () => {
  const broken = iso.slice();
  const view = Buffer.from(broken.buffer, broken.byteOffset, broken.byteLength);
  const at = view.indexOf('/apps/hello.hke');
  if (at < 0) throw Error('fixture path not found');
  broken[at + 7] = 0x78;  /* '/apps/xello.hke': the record's path is gone */
  return mod.patchIsoWithHkex(broken, small);
});
console.log(JSON.stringify(cases));
'''


def node_binary() -> str | None:
    for candidate in (os.environ.get('HTMLK_NODE'), 'node', 'nodejs'):
        if not candidate:
            continue
        found = shutil.which(candidate)
        if found:
            return found
        if Path(candidate).is_file():
            return str(Path(candidate).resolve())
    return None


class PageWiringTests(unittest.TestCase):
    """The page only offers what the module can actually do, and says so."""

    def setUp(self):
        self.html = LIVE_HTML.read_text(encoding='utf-8')
        self.js = LIVE_JS.read_text(encoding='utf-8')
        self.module = MODULE.read_text(encoding='utf-8')

    def test_guest_run_panel_exists_with_live_status(self):
        for element in ('id="browser-run-guest"', 'id="browser-run-stop"',
                        'id="browser-run-status"', 'id="browser-run-evidence"'):
            self.assertIn(element, self.html)
        self.assertIn('aria-live="polite"', self.html)
        self.assertIn('run /apps/hello.hke', self.html)
        self.assertIn('메모리', self.html)

    def test_page_uses_the_patch_module_and_real_uart(self):
        self.assertTrue(MODULE.is_file())
        self.assertIn("from './hkex-iso.mjs'", self.js)
        self.assertIn('patchIsoWithHkex', self.js)
        self.assertIn("machine.serial0_send", self.js)
        self.assertIn("cdrom:{buffer:data}", self.js)
        self.assertIn('subscribeCompiledImage', self.js)
        # The generated path must keep the real COM1 listeners, not a shortcut.
        self.assertIn("add_listener('serial0-output-byte'", self.js)
        self.assertIn('M5_C_ROMFS_PROGRAM_LOADED', self.js)
        self.assertIn('M5_C_USER_FRAMES_RECLAIMED', self.js)
        # No marker may be printed by the page itself.
        for marker in ('M5_C_USER_VALUE=', 'M5_RUN_EXIT_CODE='):
            self.assertNotIn("'" + marker + "'", self.js)
            self.assertNotIn('"' + marker + '"', self.js)
            self.assertNotIn("'" + marker + "'", self.module)

    def test_wording_does_not_claim_a_new_iso(self):
        self.assertNotIn('브라우저 게스트에 넣어 실행하는 경로는 아직 없어', self.html)
        self.assertNotIn('브라우저 게스트에 넣어 실행하는 경로는 아직 없어',
                         (SITE / 'live' / 'compile.mjs').read_text(encoding='utf-8'))
        self.assertIn('원본 ISO 파일은 디스크에서 바뀌지 않습니다', self.html)

    def test_module_is_fail_closed_source(self):
        for code in ('HKI_HKEX_CHECKSUM', 'HKI_ROMFS_RECORD', 'HKI_NO_SPACE',
                     'HKI_VERIFY', 'HKI_ELF_SEGMENT'):
            self.assertIn(code, self.module)
        self.assertIn('patched', self.module)
        self.assertNotIn('eval(', self.module)


class PatchModuleTests(unittest.TestCase):
    """Run the real module in Node against a synthetic ISO/ELF/ROMFS fixture."""

    @classmethod
    def setUpClass(cls):
        cls.node = node_binary()
        if cls.node is None:
            raise unittest.SkipTest('Node.js is required for the HKEX→ISO patcher tests')
        iso, small, big = build_fixture()
        cls.tmp = tempfile.TemporaryDirectory(prefix='htmlk-hkex-iso-')
        directory = Path(cls.tmp.name)
        (directory / 'fixture.iso').write_bytes(iso)
        (directory / 'small.hke').write_bytes(small)
        (directory / 'big.hke').write_bytes(big)
        (directory / 'harness.mjs').write_text(NODE_HARNESS, encoding='utf-8')
        completed = subprocess.run(
            [cls.node, str(directory / 'harness.mjs'), MODULE.as_uri(), str(directory)],
            capture_output=True, text=True, timeout=120)
        if completed.returncode != 0:
            raise AssertionError('node harness failed: ' + completed.stderr[-2000:])
        cls.cases = json.loads(completed.stdout)

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, 'tmp'):
            cls.tmp.cleanup()

    def test_in_place_patch_keeps_the_slot_and_input_untouched(self):
        case = self.cases['small']
        self.assertTrue(case['ok'], case)
        value = case['value']
        self.assertEqual(value['placement'], 'in-place')
        self.assertEqual(value['previousImageBytes'], 120)
        self.assertEqual(value['imageBytes'], 100)
        self.assertEqual(value['patchedLength'], TOTAL_SECTORS * SECTOR)
        # HKEX header + length field only: no relocation, no segment change.
        self.assertLessEqual(value['changedBytes'], 100 + 8)
        for start, end in value['changedRanges']:
            self.assertGreaterEqual(start, KERNEL_LBA * SECTOR)
            self.assertLess(end, KERNEL_LBA * SECTOR + KERNEL_SECTORS * SECTOR)

    def test_larger_image_moves_into_the_segment_tail(self):
        case = self.cases['big']
        self.assertTrue(case['ok'], case)
        value = case['value']
        self.assertEqual(value['placement'], 'segment-tail')
        self.assertEqual(value['imageBytes'], 300)
        self.assertEqual(value['destinationVaddr'], hex(SEG1_VA + 0x100))
        self.assertEqual(value['segmentExtension']['fileszBytes'], 0x100 + 300)
        self.assertEqual(value['segmentExtension']['memszBytes'], 0x100 + 300)
        self.assertLessEqual(value['changedBytes'], 300 + 120 + 32)

    def test_patching_the_patched_image_is_stable(self):
        case = self.cases['roundtrip']
        self.assertTrue(case['ok'], case)
        self.assertEqual(case['value']['placement'], 'in-place')

    def test_refusals_are_named_and_no_bytes_are_returned(self):
        expectations = {
            'oversize': 'HKI_NO_SPACE',
            'badChecksum': 'HKI_HKEX_CHECKSUM',
            'badMagic': 'HKI_HKEX_MAGIC',
            'missingPath': 'HKI_ROMFS_PATH',
            'badIso': 'HKI_ISO_FORMAT',
            'badElf': 'HKI_ELF_FORMAT',
            'removedPath': 'HKI_ROMFS_PATH',
        }
        for name, code in expectations.items():
            case = self.cases[name]
            self.assertFalse(case['ok'], name + ' should be refused')
            self.assertEqual(case['code'], code, name + ': ' + case['message'])

    def test_module_and_page_javascript_parse(self):
        for path in (MODULE, LIVE_JS, SITE / 'live' / 'compile.mjs'):
            completed = subprocess.run([self.node, '--check', str(path)],
                                       capture_output=True, text=True, timeout=60)
            self.assertEqual(completed.returncode, 0,
                             path.name + ': ' + completed.stderr[-800:])


if __name__ == '__main__':
    unittest.main()
