import V86 from '../vendor/libv86.mjs';
import {createBootJournal} from './journal.mjs';
import {subscribeCompiledImage} from './compile.mjs';
import {patchIsoWithHkex, HkexIsoError} from './hkex-iso.mjs';

// Every visible COM1 byte must originate from the actual emulated UART.
// Never display example output as if the guest generated it.
const $ = id => document.getElementById(id);
const ui = Object.fromEntries(
  ['start','stop','fullscreen','state','message','terminal','command','send',
   'command-form','source','source-hash','iso-hash','boot-event','romfs-match','screen_container']
    .map(id => [id, $(id)]));
/* M2-UX7-E panel: generated HKEX executed in the real guest. */
const runUi = {
  button: $('browser-run-guest'),
  stop: $('browser-run-stop'),
  status: $('browser-run-status'),
  evidence: $('browser-run-evidence'),
};
const GENERATED_COMMAND = 'run /apps/hello.hke';
const buttons = [...document.querySelectorAll('button[data-command]')];
const bootJournal = createBootJournal(document);
const localIsoInput = $('local-iso');
const localHtmlInput = $('local-html');
const localImportState = $('local-import-state');
const MAX_LOCAL_ISO_BYTES = 16 * 1024 * 1024;
let localIsoFile = null;
let localHtmlFile = null;
let evidenceEpoch = 0;
let machine = null;
let serial = '';
let running = false;
let stopped = false;
let sending = false;
let promptReady = false;
let userFinished = false;
let sourceVerified = false;
let metadata = null;
let expectedSourceBytes = null;
/* The last image that passed compile.mjs verification, and the guest run that
 * is allowed to use it. Nothing here executes without a real V86 CPU. */
let generatedImage = null;
let guestRun = null;
const SOURCE_BEGIN = 'M5_CAT_BEGIN /source.html\n';
const SOURCE_END = 'M5_CAT_END\n';
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

function status(label, message) {
  ui.state.textContent = label;
  ui.message.textContent = message;
}
function allowCommands(value) {
  const available = Boolean(value && running && !stopped && !sending && !userFinished);
  ui.command.disabled = !available;
  ui.send.disabled = !available;
  for (const button of buttons) button.disabled = !available;
}
async function digest(bytes) {
  const result = await crypto.subtle.digest('SHA-256', bytes);
  return [...new Uint8Array(result)].map(b => b.toString(16).padStart(2, '0')).join('');
}
async function fetchBytes(url) {
  const response = await fetch(url, { cache: 'no-store', credentials: 'omit' });
  if (!response.ok) throw Error(url + ': HTTP ' + response.status);
  return response.arrayBuffer();
}
async function loadEvidence() {
  const epoch = evidenceEpoch;
  const response = await fetch('../html-kernel-live.json',
                               {cache:'no-store', credentials:'omit'});
  if (!response.ok) throw Error('빌드 명세를 받지 못했어 (' + response.status + ')');
  const manifest = await response.json();
  if (manifest.kind !== 'html-kernel-os-native-boot' ||
      manifest.image !== 'html-kernel-live.iso' ||
      manifest.user_source !== 'examples/user-programs/html-u64-report.html' ||
      !/^[0-9a-f]{64}$/.test(manifest.image_sha256) ||
      !/^[0-9a-f]{64}$/.test(manifest.user_source_sha256) ||
      manifest.embedded_source_path !== '/source.html' ||
      manifest.embedded_source_sha256 !== manifest.user_source_sha256 ||
      !Number.isInteger(manifest.embedded_source_bytes) ||
      manifest.embedded_source_bytes < 0 || manifest.embedded_source_bytes > 4096 ||
      manifest.user_timer !== false) {
    throw Error('예상하지 못한 빌드 명세. 실제 부팅을 중단했어.');
  }
  const bytes = await fetchBytes('../examples/user-programs/html-u64-report.html');
  if (await digest(bytes) !== manifest.user_source_sha256)
    throw Error('HTML 소스 해시 불일치: 부팅 소스 증거가 일치하지 않아.');
  if (bytes.byteLength !== manifest.embedded_source_bytes)
    throw Error('ROMFS에 기록했다고 주장한 원본 HTML의 길이가 일치하지 않아.');
  if (epoch !== evidenceEpoch) return null; // local-file selection superseded this fetch
  // Actual UART output exposes byte values directly; preserve exact original
  // bytes even if source contains UTF-8 multibyte characters.
  expectedSourceBytes = Array.from(new Uint8Array(bytes),
                                   char => String.fromCharCode(char)).join('');
  ui.source.textContent = new TextDecoder('utf-8', {fatal:true}).decode(bytes);
  ui['source-hash'].textContent = 'HTML SHA-256: ' + manifest.user_source_sha256;
  sourceVerified = true;
  metadata = manifest;
  return manifest;
}

const vga = Array.from({length:50}, () => Array(120).fill(' '));
let vgaReported = new Set();
let vgaFlush = null;
function recordVga(cell) {
  bootJournal.vgaCell(cell);
  if (!Array.isArray(cell) || cell.length < 3) return;
  const [row, col, char] = cell;
  if (!Number.isInteger(row) || !Number.isInteger(col) ||
      row < 0 || row >= 50 || col < 0 || col >= 120) return;
  vga[row][col] = Number.isInteger(char) && char >= 32 && char < 127 ?
    String.fromCharCode(char) : ' ';
  if (vgaFlush !== null) return;
  vgaFlush = setTimeout(() => {
    vgaFlush = null;
    bootJournal.captureFrame();
    for (const line of vga.map(r => r.join('').trim()).filter(Boolean)) {
      if ((line.startsWith('SeaBIOS') || line.startsWith('Booting from')) &&
          !vgaReported.has(line)) {
        vgaReported.add(line);
        ui['boot-event'].textContent = 'VGA: ' + line.slice(0,100);
      }
    }
  }, 120);
}

function reportPrompt() {
  allowCommands(true);
  const completed = /M5_C_RING3_EXIT_OK\nM5_C_USER_FRAMES_RECLAIMED\nM5_RUN_EXIT_CODE=(\d+)\nM5_PROMPT> $/.exec(serial);
  status(completed ? 'RING3 EXECUTED' : 'GUEST READY', completed ?
    '실제 CPU가 HTML 사용자 프로그램을 실행하고, 종료 코드 ' +
      completed[1] + ' 및 메모리 회수를 확인했어.' :
    '실제 커널 COM1 프롬프트를 받았어. 명령을 실행할 수 있어.');
}

function onSerial(byte) {
  if (!Number.isInteger(byte) || byte < 0 || byte > 255) return;
  bootJournal.uartByte(byte);
  if (serial.length >= 60000) {
    allowCommands(false);
    status('OVERFLOW', 'COM1 로그 상한 초과. 더 이상 결과를 검증하지 않아.');
    return;
  }
  serial += String.fromCharCode(byte);
  ui.terminal.textContent = serial;
  ui.terminal.scrollTop = ui.terminal.scrollHeight;
  // Compare ONLY actual CPU COM1 bytes read back from the guest's ROMFS,
  // never a JavaScript reconstruction of a pretend 'cat' result.
  if (serial.endsWith(SOURCE_END)) {
    const first = serial.lastIndexOf(SOURCE_BEGIN);
    if (first !== -1) {
      const actual = serial.slice(first + SOURCE_BEGIN.length,
                                  serial.length - SOURCE_END.length);
      if (expectedSourceBytes === null && localIsoFile) {
        ui['romfs-match'].textContent = '내 HTML 원본을 선택하지 않아 비교할 수 없어.';
      } else if (expectedSourceBytes !== null && actual === expectedSourceBytes) {
        ui['romfs-match'].textContent = 'ISO 내부 HTML: 실제 ROMFS 읽기 · 바이트 완전 일치';
      } else {
        ui['romfs-match'].textContent = 'ISO 내부 HTML: 실제 읽기 내용 불일치';
        status('SOURCE MISMATCH', '커널에서 읽은 HTML이 선택한 원본과 달라. 출처를 확인할 수 없어.');
      }
    }
  }
  if (serial.endsWith('M5_PROMPT> ')) {
    promptReady = true;
    if (guestRun && guestRun.phase === 'booting') {
      /* The kernel's own prompt, read from real COM1: send the run command now. */
      guestRun.phase = 'running';
      runUi.status.textContent = '실제 COM1 프롬프트 확인 · ' + GENERATED_COMMAND + ' 전송 중…';
      void sendCommand(GENERATED_COMMAND);
      return;
    }
    /* The emulated CPU can finish and print its prompt inside the last 10 ms
     * pacing sleep of sendCommand(), so `sending` is not a valid gate here: the
     * phase and the real M5_RUN_START line already prove the run started. */
    if (guestRun && guestRun.phase === 'running' &&
        serial.lastIndexOf('M5_RUN_START') >= 0) {
      finishGeneratedRun();
      return;
    }
    if (!sending) reportPrompt();
  }
  if (serial.endsWith('Native code, not a browser.\n')) {
    userFinished = true;
    allowCommands(false);
    status('GUEST EXIT', '네이티브 커널의 마지막 HTML 출력까지 실제 COM1으로 수신했어.');
  }
}

async function start() {
  /* A second boot used to reload the page, which also discarded the visitor's
   * edited source. Dropping the machine is enough and keeps the editor. */
  if (machine) await releaseMachine();
  ui.start.disabled = true;
  localIsoInput.disabled = true;
  localHtmlInput.disabled = true;
  status('VERIFYING', '선택한 실행 ISO의 형식·크기·SHA-256을 검사하고 있어…');
  try {
    let data;
    if (localHtmlFile && !localIsoFile) {
      throw Error('로컬 HTML 소스만 선택했어. 먼저 기존 컴파일러로 ISO를 빌드하고 해당 ISO도 선택해 줘.');
    }
    if (localIsoFile) {
      if (localIsoFile.size < 65536 || localIsoFile.size > MAX_LOCAL_ISO_BYTES)
        throw Error('로컬 ISO 파일은 64 KiB~16 MiB 범위여야 해.');
      data = await localIsoFile.arrayBuffer();
      // ISO9660 primary volume descriptor; this is a format sanity check,
      // NOT a signature, malware scan or promise that the kernel will boot.
      if (new TextDecoder('ascii').decode(data.slice(32769, 32774)) !== 'CD001')
        throw Error('선택한 파일에 ISO9660 CD001 볼륨 식별자가 없어.');
      ui['iso-hash'].textContent = '내 ISO SHA-256: ' + await digest(data);
      localImportState.textContent = '내 로컬 ISO 실행 · 파일은 서버에 전송하지 않아.';
    } else {
      if (!sourceVerified) await loadEvidence();
      data = await fetchBytes('../html-kernel-live.iso');
      if (data.byteLength !== metadata.image_bytes ||
          await digest(data) !== metadata.image_sha256) {
        throw Error('ISO SHA-256 또는 길이가 배포 명세와 일치하지 않아.');
      }
      ui['iso-hash'].textContent = 'ISO SHA-256: ' + metadata.image_sha256;
    }
    await startMachine(data, localIsoFile ? '내 로컬 ISO' : '공개 ISO');
  } catch (error) {
    status('BOOT BLOCKED', String(error?.message || error));
    ui.start.disabled = false;
    localIsoInput.disabled = false;
    localHtmlInput.disabled = false;
    if (machine) { try { await machine.stop(); } catch {} }
    machine = null;
  }
}
/* One real emulated PC per boot. The published-ISO path and the generated-image
 * path share this function so every visitor-visible UART byte comes from the
 * same real COM1 listener; nothing here reconstructs guest output. The `self`
 * guards keep a previous machine's late events from touching a newer one. */
async function startMachine(data, label) {
  bootJournal.reset();
  serial = '';
  ui.terminal.textContent = '';
  promptReady = false;
  stopped = false;
  running = false;
  userFinished = false;
  if (guestRun && guestRun.phase === 'patching') guestRun.phase = 'booting';
  status('LOADING BIOS', label + '를 실제 64비트 가상머신에 넣는 중…');
  if (guestRun) runUi.status.textContent = '실제 게스트 부팅 중 · SeaBIOS→Limine→커널 COM1을 기다리는 중…';
  machine = new V86({
    cpu_type:'x86_64', graphics_adapter:'bochs_vga',
    wasm_path:'../vendor/v86.wasm',
    bios:{url:'../vendor/seabios.bin'}, vga_bios:{url:'../vendor/vgabios.bin'},
    cdrom:{buffer:data},
    screen_container:ui.screen_container, memory_size:128*1024*1024,
    vram_size:4*1024*1024, acpi:true,
    net_device:{type:'none'}, audio_device:'none', autostart:false
  });
  const self = machine;
  self.add_listener('screen-put-char', cell => { if (machine === self) recordVga(cell); });
  self.add_listener('serial0-output-byte', byte => { if (machine === self) onSerial(byte); });
  self.add_listener('emulator-ready', () => {
    if (machine !== self || stopped) return;
    bootJournal.host('emulator-ready · BIOS execution can start');
    status('BIOS READY', '실제 SeaBIOS·Limine 부팅 단계. COM1 출력을 기다리는 중…');
    // Attach real VGA and UART listeners BEFORE the first virtual CPU
    // instruction. Autostart=false prevents losing the earliest BIOS events.
    /* `machine === self` was just checked, so this is the same emulator. */
    void machine.run().catch(error =>
      status('CPU ERROR', String(error?.message || error)));
  });
  self.add_listener('emulator-started', () => {
    if (machine !== self) return;
    bootJournal.host('emulator-started · actual CPU execution');
    running = true;
    ui.stop.disabled = false;
    if (!promptReady) status('CPU RUNNING', '실제 x86-64 가상 CPU가 실행 중. BIOS→커널 부팅을 기다리는 중…');
  });
  self.add_listener('emulator-stopped', () => {
    if (machine !== self) return;
    bootJournal.captureFrame();
    bootJournal.host('emulator-stopped · CPU execution stopped');
    running = false;
    allowCommands(false);
    if (!stopped) status('CPU STOPPED', '가상 CPU가 멈췄어. 현재 COM1 기록은 실제 수신한 내용이야.');
  });
  return self;
}

/* Stop and drop the current emulated PC so a new ISO can be booted without a
 * page reload. The old machine's listeners are guarded out by identity. */
async function releaseMachine() {
  const old = machine;
  machine = null;
  stopped = true;
  allowCommands(false);
  if (!old) return;
  try { await old.stop(); } catch (error) { void error; }
  try { if (typeof old.destroy === 'function') await old.destroy(); } catch (error) { void error; }
}

function syncRunControls() {
  if (!runUi.button) return;
  const busy = Boolean(guestRun) &&
    ['patching', 'booting', 'running'].includes(guestRun.phase);
  runUi.button.disabled = !generatedImage || busy;
  if (runUi.stop) runUi.stop.disabled = !machine || stopped;
}

/* compile.mjs publishes only images that passed its own verification; a null
 * means the editor changed or compilation failed, so nothing can be run. */
function setGeneratedImage(image) {
  generatedImage = image && image.bytes instanceof Uint8Array && image.bytes.length ? image : null;
  if (runUi.status) {
    if (!generatedImage && !(guestRun && ['patching','booting','running'].includes(guestRun.phase))) {
      runUi.status.textContent = '컴파일을 먼저 하면 실행 버튼이 켜져.';
    } else if (generatedImage && !guestRun) {
      runUi.status.textContent = '이미지 준비됨 (' + generatedImage.bytes.length +
        '바이트) · 실행하면 공개 ISO의 ROMFS 슬롯만 메모리에서 바꿔 실제 게스트에서 실행해.';
    }
  }
  syncRunControls();
}

function renderGeneratedEvidence(heading) {
  if (!runUi.evidence) return;
  const run = guestRun;
  if (!run || !run.image) {
    runUi.evidence.textContent = '게스트를 실행하면 ISO 패치 위치·해시·실제 COM1 마커를 여기에 남겨.';
    return;
  }
  const lines = ['[' + (heading || '게스트 실행 근거') + ']'];
  const patch = run.patch;
  if (patch) {
    lines.push('원본 ISO SHA-256: ' + run.baseSha + ' · ' + patch.isoBytes + '바이트 (배포 명세와 일치)');
    lines.push('커널 파일: ISO 오프셋 ' + patch.kernelIsoOffset + ' · ' + patch.kernelBytes + '바이트');
    lines.push('ROMFS 레코드: ISO 오프셋 ' + patch.romfsRecordIsoOffset + ' · ' +
      patch.previousImageBytes + ' → ' + patch.imageBytes + '바이트 · 배치 ' + patch.placement);
    lines.push('데이터 위치: ISO 오프셋 ' + patch.destinationIsoOffset + ' · VA ' + patch.destinationVaddr);
    if (patch.segmentExtension) {
      lines.push('세그먼트 확장: p_filesz/p_memsz ' + patch.segmentExtension.fileszBytes +
        ' · 프로그램 헤더 오프셋 ' + patch.segmentExtension.programHeaderIsoOffset);
    }
    lines.push('패치된 ISO SHA-256: ' + run.patchedSha + ' (메모리 사본만 · 디스크 파일 불변)');
  }
  lines.push('게스트에 넣은 이미지: ' + run.image.bytes.length + '바이트 · SHA-256 ' + run.image.sha256);
  if (run.guest) {
    const guest = run.guest;
    lines.push('');
    lines.push('실제 COM1 마커: ' + (guest.markers.length ? guest.markers.join(' · ') : '없음'));
    if (guest.values.length) lines.push('실제 CPU 출력 값: ' + guest.values.join(' · '));
    if (guest.texts.length) lines.push('실제 CPU 출력 텍스트: ' + guest.texts.join(' / '));
    if (guest.exitCode !== null) lines.push('종료 코드: ' + guest.exitCode);
    else if (guest.done) lines.push('종료 마커: M5_RUN_DONE (종료 코드 없이 정상 완료)');
    if (guest.errors.length) lines.push('게스트 오류 마커: ' + guest.errors.join(' · '));
    lines.push('판정: ' + (guest.ok ?
      '실제 CPU가 이 페이지가 만든 이미지를 ROMFS에서 로드해 Ring3에서 실행하고 프레임을 회수했어.' :
      '게스트가 이 이미지를 정상 실행했다는 근거가 부족해. 위 마커를 그대로 읽어.'));
  }
  runUi.evidence.textContent = lines.join('\n');
}

function finishGeneratedRun() {
  const run = guestRun;
  if (!run || run.phase !== 'running') return;
  const start = serial.lastIndexOf('M5_RUN_START');
  const tail = start >= 0 ? serial.slice(start) : serial;
  const values = [...tail.matchAll(/M5_C_USER_VALUE=(\d+)/g)].map(match => match[1]);
  const texts = [...tail.matchAll(/M5_F2_USER_TEXT=([^\n]*)/g)].map(match => match[1]);
  const exit = /M5_RUN_EXIT_CODE=(\d+)/.exec(tail);
  const markers = ['M5_C_ROMFS_PROGRAM_LOADED', 'M5_C_USER_PAGES_READY',
    'M5_C_RING3_STACK_OK', 'M5_C_RING3_EXIT_OK', 'M5_C_USER_FRAMES_RECLAIMED']
    .filter(marker => tail.includes(marker));
  const errors = [...new Set([...tail.matchAll(/M5_ERR_[A-Z_]+/g)].map(match => match[0]))];
  const ok = markers.length === 5 && errors.length === 0;
  run.phase = ok ? 'done' : 'failed';
  run.guest = {values, texts, exitCode: exit ? Number(exit[1]) : null,
    done: tail.includes('M5_RUN_DONE'), markers, errors, ok};
  renderGeneratedEvidence(ok ? '게스트 실행 근거 · 실제 CPU' : '게스트 실행 근거 · 확인 필요');
  if (ok) {
    status('GENERATED BINARY EXECUTED',
      '실제 에뮬레이트 CPU가 이 페이지가 만든 HKEX를 ROMFS에서 로드해 Ring3에서 실행했어. ' +
      '출력은 위 실제 COM1 바이트 그대로야.');
    runUi.status.textContent = '실제 CPU 실행 확인 · ' + (values.length ? '값 ' + values.join(', ') + ' · ' : '') +
      (run.guest.exitCode !== null ? '종료 코드 ' + run.guest.exitCode :
        run.guest.done ? 'M5_RUN_DONE' : '종료 마커 없음');
  } else {
    status('GENERATED RUN FAILED',
      '게스트가 이미지를 실행했다는 근거가 부족해. 아래 실제 COM1 마커와 터미널 출력을 그대로 확인해.');
    runUi.status.textContent = '실행 근거 부족 · ' + (errors.length ? errors.join(' · ') : '마커 ' + markers.length + '/5');
  }
  syncRunControls();
}

/* Download the pinned ISO, rewrite only the ROMFS slot in memory, then boot the
 * result. Every failure is reported as a failure; nothing is simulated. */
async function runGeneratedInGuest() {
  if (!generatedImage || !runUi.button) return;
  const image = generatedImage;
  guestRun = {phase:'patching', image};
  syncRunControls();
  runUi.button.disabled = true;
  runUi.status.textContent = '공개 ISO 내려받기·검증 중…';
  if (runUi.evidence) runUi.evidence.textContent = '[게스트 준비]\n원본 ISO를 검증하고 ROMFS 슬롯을 메모리에서 패치하는 중…';
  try {
    if (!metadata) await loadEvidence();
    const base = await fetchBytes('../html-kernel-live.iso');
    if (base.byteLength !== metadata.image_bytes || await digest(base) !== metadata.image_sha256) {
      throw Error('공개 ISO SHA-256 또는 길이가 배포 명세와 일치하지 않아.');
    }
    let patch;
    try {
      patch = patchIsoWithHkex(new Uint8Array(base), image.bytes);
    } catch (error) {
      if (error instanceof HkexIsoError) {
        throw Error('ISO 패치 거부 (' + error.code + '): ' + error.message);
      }
      throw error;
    }
    const patchedSha = await digest(patch.patchedBytes);
    guestRun = {phase:'booting', image, patch, patchedSha, baseSha: metadata.image_sha256};
    runUi.status.textContent = 'ROMFS 슬롯 패치 완료 (' + patch.previousImageBytes + ' → ' +
      patch.imageBytes + '바이트, ' + patch.placement + ') · 실제 게스트 부팅 중…';
    renderGeneratedEvidence('게스트 준비 · 부팅 전');
    ui['iso-hash'].textContent = '게스트 ISO SHA-256(메모리 패치): ' + patchedSha;
    localImportState.textContent = '브라우저가 만든 HKEX로 ROMFS 슬롯을 메모리에서 패치한 ISO · 서버 전송 없음.';
    await releaseMachine();
    /* v86's CD-ROM option takes an ArrayBuffer (the published path hands it
     * fetch()'s buffer); a Uint8Array would be read as a URL and 404. */
    const view = patch.patchedBytes;
    const buffer = view.buffer.slice(view.byteOffset, view.byteOffset + view.byteLength);
    await startMachine(buffer, '브라우저가 만든 HKEX를 넣은 ISO');
  } catch (error) {
    guestRun = {phase:'failed', image, guest:null, error:String(error?.message || error)};
    status('GENERATED BOOT BLOCKED', String(error?.message || error));
    runUi.status.textContent = '실행 중단: ' + String(error?.message || error);
    if (runUi.evidence) runUi.evidence.textContent = '[게스트 실행 중단]\n' + String(error?.message || error);
  }
  syncRunControls();
}

async function sendCommand(value) {
  const command = value.trim();
  if (!machine || stopped || !running || !promptReady || sending || userFinished) return;
  // Keep input to one printable ASCII guest command; never inject controls.
  if (!command || command.length > 88 || !/^[\x20-\x7e]+$/.test(command)) {
    ui.message.textContent = '명령은 1~88자 ASCII 한 줄로 입력해 줘.';
    return;
  }
  sending = true;
  promptReady = false;
  allowCommands(false);
  ui.command.value = '';
  status('UART INPUT', '명령을 실제 가상 COM1 RX에 전송 중: ' + command);
  try {
    // The emulated 16550 receive FIFO is small. Pacing prevents dropped chars.
    for (const char of command + '\r') {
      if (!machine || stopped) break;
      machine.serial0_send(char);
      await sleep(10);
    }
  } catch (error) {
    status('UART ERROR', String(error?.message || error));
  } finally {
    sending = false;
    allowCommands(promptReady);
    if (promptReady && !userFinished && !guestRun && ui.state.textContent === 'UART INPUT')
      reportPrompt();
  }
}
async function chooseLocalHtml() {
  evidenceEpoch += 1;
  localHtmlFile = localHtmlInput.files?.[0] || null;
  expectedSourceBytes = null;
  sourceVerified = false;
  if (!localHtmlFile) {
    if (localIsoFile) {
      ui.source.textContent = '내 ISO의 HTML 원본은 선택되지 않았어. 검증하려면 같은 .html 파일도 선택해.';
      ui['source-hash'].textContent = '내 HTML SHA-256: 선택 안 됨';
    } else {
      void loadEvidence().catch(error => status('SOURCE ERROR', String(error?.message || error)));
    }
    return;
  }
  ui.start.disabled = true;
  try {
    if (localHtmlFile.size < 1 || localHtmlFile.size > 4096)
      throw Error('HTML 파일은 1~4096바이트여야 해.');
    const bytes = await localHtmlFile.arrayBuffer();
    const text = new TextDecoder('utf-8', {fatal:true}).decode(bytes);
    expectedSourceBytes = Array.from(new Uint8Array(bytes),
      char => String.fromCharCode(char)).join('');
    const hash = await digest(bytes);
    ui.source.textContent = text;
    ui['source-hash'].textContent = '내 HTML SHA-256: ' + hash;
    ui['romfs-match'].textContent = 'ISO 내 원본 확인 전 · cat /source.html을 실행해.';
    sourceVerified = true;
    localImportState.textContent = localIsoFile ?
      '로컬 ISO·HTML 선택 완료. 실제 커널에서 원본 일치 여부를 확인할 수 있어.' :
      'HTML만 선택됨. 컴파일한 로컬 ISO도 선택해야 부팅할 수 있어.';
  } catch (error) {
    localHtmlFile = null;
    localHtmlInput.value = '';
    expectedSourceBytes = null;
    ui['source-hash'].textContent = '로컬 HTML 해시 미확인';
    status('LOCAL SOURCE ERROR', String(error?.message || error));
  } finally {
    ui.start.disabled = false;
  }
}
async function chooseLocalIso() {
  evidenceEpoch += 1;
  localIsoFile = localIsoInput.files?.[0] || null;
  metadata = null;
  expectedSourceBytes = null;
  sourceVerified = false;
  if (!localIsoFile) {
    ui['iso-hash'].textContent = '공개 ISO: 부팅 때 SHA-256 검사';
    localImportState.textContent = localHtmlFile ?
      'HTML만 선택됨. 컴파일한 ISO를 선택해야 해.' :
      '기본 모드 · 공개된 검증 ISO를 부팅해.';
    if (localHtmlFile) await chooseLocalHtml();
    else void loadEvidence().catch(error => status('SOURCE ERROR', String(error?.message || error)));
    return;
  }
  ui['iso-hash'].textContent = '내 ISO: 부팅 때 SHA-256 계산';
  ui['romfs-match'].textContent = '내 ISO: 커널 ROMFS 읽기 전';
  ui.source.textContent = '이 ISO의 HTML 원본을 확인하려면 같은 .html 파일을 선택해.';
  ui['source-hash'].textContent = '내 HTML SHA-256: 선택 안 됨';
  localImportState.textContent = '내 ISO 선택됨 · 브라우저 밖으로 전송하지 않아. ' +
    'HTML 원본을 함께 선택하면 CPU ROMFS 바이트를 대조할 수 있어.';
  if (localHtmlFile) await chooseLocalHtml();
}
localIsoInput.addEventListener('change', () => void chooseLocalIso());
localHtmlInput.addEventListener('change', () => void chooseLocalHtml());
ui.start.addEventListener('click', () => void start());
ui.stop.addEventListener('click', async () => {
  if (!machine || stopped) return;
  stopped = true;
  allowCommands(false);
  ui.stop.disabled = true;
  try { await machine.stop(); } catch (error) {
    status('STOP ERROR', String(error?.message || error));
  }
  ui.start.disabled = false;
  ui.start.textContent = '새로 부팅';
  status('STOPPED', '가상 CPU를 중단했어. 수신한 COM1 기록은 그대로 남아 있어.');
});
ui.fullscreen.addEventListener('click', () => {
  if (document.fullscreenElement === ui.screen_container) {
    void document.exitFullscreen();
  } else {
    void ui.screen_container.requestFullscreen().catch(error =>
      status('DISPLAY ERROR', String(error?.message || error)));
  }
});
ui['command-form'].addEventListener('submit', event => {
  event.preventDefault();
  void sendCommand(ui.command.value);
});
for (const button of buttons) {
  button.addEventListener('click', () => void sendCommand(button.dataset.command));
}
if (runUi.button) {
  runUi.button.addEventListener('click', () => void runGeneratedInGuest());
}
if (runUi.stop) {
  runUi.stop.addEventListener('click', async () => {
    if (!machine) return;
    await releaseMachine();
    if (guestRun && ['patching','booting','running'].includes(guestRun.phase)) {
      guestRun.phase = 'stopped';
      runUi.status.textContent = '게스트를 정지했어. 이미 받은 COM1 기록은 실제 수신한 내용 그대로야.';
    }
    ui.start.disabled = false;
    status('STOPPED', '가상 CPU를 중단했어. 수신한 COM1 기록은 그대로 남아 있어.');
    syncRunControls();
  });
}
subscribeCompiledImage(image => setGeneratedImage(image));

const originalEvidenceEpoch = evidenceEpoch;
void loadEvidence().catch(error => {
  if (originalEvidenceEpoch !== evidenceEpoch) return;
  ui.source.textContent = '소스 무결성 검사를 통과하지 못했어.';
  status('SOURCE ERROR', String(error?.message || error));
});
