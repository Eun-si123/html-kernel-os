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
let sourceMismatch = false;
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
function bootError(error) {
  if (error instanceof TypeError) return '파일을 읽을 수 없습니다. 연결 상태와 선택한 파일을 확인하세요.';
  if (error instanceof SyntaxError) return '빌드 명세를 읽을 수 없습니다. 페이지를 새로고침하세요.';
  return String(error?.message || error);
}
async function fetchBytes(url) {
  const response = await fetch(url, { cache: 'no-store', credentials: 'omit' });
  if (!response.ok) throw Error(url + ': HTTP ' + response.status);
  return response.arrayBuffer();
}
async function loadEvidence() {
  const epoch = ++evidenceEpoch;
  const response = await fetch('../html-kernel-live.json',
                               {cache:'no-store', credentials:'omit'});
  if (!response.ok) throw Error('빌드 명세 요청 실패 (HTTP ' + response.status + ')');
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
    throw Error('지원하지 않는 빌드 명세입니다. 페이지를 새로고침하세요.');
  }
  const bytes = await fetchBytes('../examples/user-programs/html-u64-report.html');
  if (await digest(bytes) !== manifest.user_source_sha256)
    throw Error('HTMLK 소스 해시가 배포 명세와 다릅니다.');
  if (bytes.byteLength !== manifest.embedded_source_bytes)
    throw Error('HTMLK 소스 크기가 배포 명세와 다릅니다.');
  if (epoch !== evidenceEpoch) return null; // local-file selection superseded this fetch
  // Actual UART output exposes byte values directly; preserve exact original
  // bytes even if source contains UTF-8 multibyte characters.
  expectedSourceBytes = Array.from(new Uint8Array(bytes),
                                   char => String.fromCharCode(char)).join('');
  ui.source.textContent = new TextDecoder('utf-8', {fatal:true}).decode(bytes);
  ui['source-hash'].textContent = '소스 SHA-256: ' + manifest.user_source_sha256;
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
  if (sourceMismatch) return;
  const completed = /M5_C_RING3_EXIT_OK\nM5_C_USER_FRAMES_RECLAIMED\nM5_RUN_EXIT_CODE=(\d+)\nM5_PROMPT> $/.exec(serial);
  status(completed ? '실행 완료' : '셸 준비 완료', completed ?
    'Ring 3 실행 완료 · 종료 코드 ' +
      completed[1] + ' · 메모리 회수 확인' :
    '셸에서 명령을 실행할 수 있습니다.');
}

function onSerial(byte) {
  if (!Number.isInteger(byte) || byte < 0 || byte > 255) return;
  bootJournal.uartByte(byte);
  if (serial.length >= 60000) {
    allowCommands(false);
    status('기록 한도 초과', 'COM1 기록이 60,000바이트를 넘어 검증을 중단했습니다. 다시 부팅하세요.');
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
        ui['romfs-match'].textContent = '대조할 HTMLK 소스를 선택하지 않았습니다.';
      } else if (expectedSourceBytes !== null && actual === expectedSourceBytes) {
        ui['romfs-match'].textContent = 'ROMFS 원본과 바이트 일치';
      } else {
        ui['romfs-match'].textContent = 'ROMFS 원본과 불일치';
        sourceMismatch = true;
        status('소스 불일치', 'ROMFS의 /source.html과 선택한 파일이 다릅니다. 빌드에 사용한 소스인지 확인하세요.');
      }
    }
  }
  if (serial.endsWith('M5_PROMPT> ')) {
    promptReady = true;
    if (guestRun && guestRun.phase === 'booting') {
      /* The kernel's own prompt, read from real COM1: send the run command now. */
      guestRun.phase = 'running';
      runUi.status.textContent = '셸 준비 완료 · ' + GENERATED_COMMAND + ' 전송 중…';
      void sendCommand(GENERATED_COMMAND);
      return;
    }
    /* The emulated CPU can finish and print its prompt inside the last 10 ms
     * pacing sleep of sendCommand(), so `sending` is not a valid gate here: the
     * first prompt after the command ends the attempt. Check its markers. */
    if (guestRun && guestRun.phase === 'running') {
      finishGeneratedRun();
      allowCommands(true);
      return;
    }
    reportPrompt();
  }
  if (serial.endsWith('Native code, not a browser.\n')) {
    userFinished = true;
    allowCommands(false);
    status('셸 종료', '커널의 마지막 COM1 출력을 받았습니다.');
  }
}

// Both boot paths share the same PC. Keep the selected source and image
// paired until the VM stops, including during asynchronous downloads.
function lockBoot(locked) {
  ui.start.disabled = locked;
  localIsoInput.disabled = locked;
  localHtmlInput.disabled = locked;
  $('clear-files').disabled = locked;
  syncRunControls();
}

async function start() {
  /* A second boot used to reload the page, which also discarded the visitor's
   * edited source. Dropping the machine is enough and keeps the editor. */
  if (machine || ui.start.disabled) return;
  inThreadRetry = false;
  bootToken += 1;
  guestRun = null;
  lockBoot(true);
  status('검사 중', localIsoFile ? 'ISO 형식과 크기 확인 중…' : '기본 ISO와 소스의 해시 확인 중…');
  try {
    let data;
    if (localHtmlFile && !localIsoFile) {
      throw Error('소스와 함께 부팅할 ISO를 선택하세요.');
    }
    if (localIsoFile) {
      if (localIsoFile.size < 65536 || localIsoFile.size > MAX_LOCAL_ISO_BYTES)
        throw Error('64 KiB~16 MiB 크기의 ISO 파일을 선택하세요.');
      data = await localIsoFile.arrayBuffer();
      // ISO9660 primary volume descriptor; this is a format sanity check,
      // NOT a signature, malware scan or promise that the kernel will boot.
      if (new TextDecoder('ascii').decode(data.slice(32769, 32774)) !== 'CD001')
        throw Error('ISO9660 식별자(CD001)가 없습니다. 파일 형식을 확인하세요.');
      ui['iso-hash'].textContent = '로컬 ISO SHA-256 · ' + await digest(data);
      localImportState.textContent = '로컬 ISO 선택됨';
    } else {
      if (!sourceVerified || !metadata) await loadEvidence();
      data = await fetchBytes('../html-kernel-live.iso');
      if (data.byteLength !== metadata.image_bytes ||
          await digest(data) !== metadata.image_sha256) {
        throw Error('ISO 해시 또는 크기가 배포 명세와 다릅니다.');
      }
      ui['iso-hash'].textContent = 'ISO SHA-256: ' + metadata.image_sha256;
    }
    await startMachine(data, localIsoFile ? '로컬 ISO' : '기본 ISO');
  } catch (error) {
    status('부팅 실패', bootError(error));
    await releaseMachine();
    lockBoot(false);
  }
}
/* The guest CPU runs in its own Worker (v64's `cpu_worker`) so a boot no longer
 * competes with the page that renders the VGA frame and appends the journal.
 * See docs/WEBSITE_DESIGN.md for the pinned worker build and its measurements.
 * A browser without Worker support makes the pinned build run in-thread by
 * itself; when the worker script cannot start at all, this page retries once
 * in-thread instead of leaving the visitor with a dead machine. */
const CPU_WORKER_URL = '../vendor/cpu-worker.js';
let inThreadRetry = false;
/* Bumped by every boot, stop and generated run: a fallback that is still
 * awaiting teardown must not launch a machine the visitor already stopped. */
let bootToken = 0;

function machineOptions(data, useWorker) {
  const options = {
    cpu_type:'x86_64', graphics_adapter:'bochs_vga',
    wasm_path:'../vendor/v86.wasm',
    bios:{url:'../vendor/seabios.bin'}, vga_bios:{url:'../vendor/vgabios.bin'},
    cdrom:{buffer:data},
    screen_container:ui.screen_container, memory_size:128*1024*1024,
    vram_size:4*1024*1024, acpi:true,
    net_device:{type:'none'}, audio_device:'none', autostart:false
  };
  if (useWorker) {
    options.cpu_worker = true;
    options.cpu_worker_url = CPU_WORKER_URL;
  }
  return options;
}

/* One real emulated PC per boot. The published-ISO path and the generated-image
 * path share this function so every visitor-visible UART byte comes from the
 * same real COM1 listener; nothing here reconstructs guest output. The `self`
 * guards keep a previous machine's late events from touching a newer one. */
async function startMachine(data, label, useWorker = true) {
  bootJournal.reset();
  // Say where the guest CPU actually runs: a fallback boot is still a real
  // boot, but it shares this page's thread.
  if (!useWorker) bootJournal.host('CPU Worker 없이 페이지 스레드에서 실행');
  clearTimeout(vgaFlush);
  vgaFlush = null;
  vgaReported.clear();
  for (const row of vga) row.fill(' ');
  ui['boot-event'].textContent = 'BIOS 대기 중';
  ui['romfs-match'].textContent = 'ROMFS 원본 대조 전';
  serial = '';
  sourceMismatch = false;
  ui.terminal.textContent = '';
  promptReady = false;
  stopped = false;
  running = false;
  userFinished = false;
  if (guestRun && guestRun.phase === 'patching') guestRun.phase = 'booting';
  status('준비 중', label + ' 불러오는 중…');
  if (guestRun) runUi.status.textContent = '부팅 중 · COM1 셸 대기 중…';
  try {
    machine = new V86(machineOptions(data, useWorker));
  } catch (error) {
    // A Worker construction that throws synchronously never reaches the
    // emulator-error listener, so the retry has to start here.
    bootJournal.host('emulator-error · ' + String(error?.message || error));
    if (!useWorker || inThreadRetry) throw error;
    inThreadRetry = true;
    status('다시 시작', 'CPU Worker를 시작할 수 없어 페이지 스레드에서 다시 부팅합니다.');
    return startMachine(data, label, false);
  }
  const self = machine;
  ui.stop.disabled = false;
  syncRunControls();
  self.add_listener('screen-put-char', cell => { if (machine === self) recordVga(cell); });
  self.add_listener('serial0-output-byte', byte => { if (machine === self) onSerial(byte); });
  self.add_listener('emulator-ready', () => {
    if (machine !== self || stopped) return;
    bootJournal.host('emulator-ready · 초기화 완료');
    status('준비 완료', '가상 PC 준비 완료 · BIOS 시작 대기 중');
    // Attach real VGA and UART listeners BEFORE the first virtual CPU
    // instruction. Autostart=false prevents losing the earliest BIOS events.
    /* `machine === self` was just checked, so this is the same emulator. */
    void machine.run().catch(error =>
      status('실행 오류', String(error?.message || error)));
  });
  self.add_listener('emulator-started', () => {
    if (machine !== self) return;
    bootJournal.host('emulator-started · 가상 CPU 실행');
    running = true;
    ui.stop.disabled = false;
    if (!promptReady) status('실행 중', '부팅 중 · COM1 셸 대기 중…');
  });
  self.add_listener('emulator-error', error => {
    if (machine !== self) return;
    void machineFailed(self, error, data, label, useWorker);
  });
  self.add_listener('emulator-stopped', () => {
    if (machine !== self) return;
    bootJournal.captureFrame();
    bootJournal.host('emulator-stopped · 가상 CPU 정지');
    running = false;
    allowCommands(false);
    if (!stopped) status('실행 중단', '가상 CPU가 멈췄습니다. 부팅 기록을 확인하세요.');
  });
  return self;
}

/* One retry in the page's own thread if the CPU Worker could not start. The
 * pinned build already falls back when the browser has no Worker at all; this
 * covers a worker script that is unreachable or blocked, which would otherwise
 * leave the page with no machine and no explanation. */
async function machineFailed(failed, error, data, label, useWorker) {
  const detail = String(error?.message || error);
  const token = bootToken;
  bootJournal.host('emulator-error · ' + detail);
  // Only a machine that never produced a guest byte was a startup failure; an
  // error after that is a real runtime failure and rebooting would hide it.
  const startup = serial === '' && !running && !promptReady;
  if (useWorker && !inThreadRetry && startup) {
    inThreadRetry = true;
    await releaseMachine();
    if (token !== bootToken) return; // the visitor stopped or restarted meanwhile
    status('다시 시작', 'CPU Worker를 시작할 수 없어 페이지 스레드에서 다시 부팅합니다.');
    try {
      await startMachine(data, label, false);
    } catch (retry) {
      status('실행 오류', bootError(retry));
      await releaseMachine();
      lockBoot(false);
    }
    return;
  }
  status('실행 오류', detail);
  await releaseMachine();
  lockBoot(false);
}

/* Stop and drop the current emulated PC so a new ISO can be booted without a
 * page reload. The old machine's listeners are guarded out by identity. */
async function releaseMachine() {
  const old = machine;
  machine = null;
  stopped = true;
  sending = false;
  allowCommands(false);
  if (!old) return;
  try { await old.stop(); } catch (error) { void error; }
  try { if (typeof old.destroy === 'function') await old.destroy(); } catch (error) { void error; }
}

function syncRunControls() {
  if (!runUi.button) return;
  const busy = Boolean(guestRun) &&
    ['patching', 'booting', 'running'].includes(guestRun.phase);
  runUi.button.disabled = !generatedImage || busy || ui.start.disabled ||
    Boolean(localIsoFile || localHtmlFile);
  if (runUi.stop) runUi.stop.disabled = !machine || stopped || !guestRun;
  if (generatedImage && !busy && (localIsoFile || localHtmlFile || (machine && !guestRun))) {
    runUi.status.textContent = machine ?
      '먼저 가상 PC를 정지하세요.' : '기본 ISO로 실행하려면 가상 PC에서 로컬 파일 선택을 해제하세요.';
  }
}

/* compile.mjs publishes only images that passed its own verification; a null
 * means the editor changed or compilation failed, so nothing can be run. */
function setGeneratedImage(image) {
  generatedImage = image && image.bytes instanceof Uint8Array && image.bytes.length ? image : null;
  if (runUi.status) {
    if (guestRun && generatedImage?.sha256 !== guestRun.image.sha256) {
      runUi.status.textContent = '이전 HKEX의 실행 기록입니다. 새 코드를 실행하려면 가상 PC를 정지하세요.';
    } else if (!generatedImage && !guestRun) {
      renderGeneratedEvidence();
      runUi.status.textContent = 'HKEX를 생성하면 실행할 수 있습니다.';
    } else if (generatedImage && (!guestRun || guestRun.phase === 'failed')) {
      runUi.status.textContent = 'HKEX 생성 완료 (' + generatedImage.bytes.length +
        '바이트)';
    }
  }
  syncRunControls();
}

function renderGeneratedEvidence(heading) {
  if (!runUi.evidence) return;
  const run = guestRun;
  if (!run || !run.image) {
    runUi.evidence.textContent = '';
    return;
  }
  const lines = ['[' + (heading || '실행 기록') + ']'];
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
    lines.push('메모리 사본 SHA-256 · ' + run.patchedSha + '');
  }
  lines.push('HKEX 크기 · ' + run.image.bytes.length + '바이트 · SHA-256 ' + run.image.sha256);
  if (run.guest) {
    const guest = run.guest;
    lines.push('');
    lines.push('COM1 마커 · ' + (guest.markers.length ? guest.markers.join(' · ') : '없음'));
    if (guest.values.length) lines.push('출력값 · ' + guest.values.join(' · '));
    if (guest.texts.length) lines.push('출력 문자열 · ' + guest.texts.join(' / '));
    if (guest.exitCode !== null) lines.push('종료 코드: ' + guest.exitCode);
    else if (guest.done) lines.push('종료 마커: M5_RUN_DONE (종료 코드 없이 정상 완료)');
    if (guest.errors.length) lines.push('게스트 오류 마커: ' + guest.errors.join(' · '));
    lines.push('판정: ' + (guest.ok ?
      'Ring 3 프로그램 종료와 메모리 회수를 확인했습니다.' :
      '정상 종료를 확인할 수 없습니다. COM1 기록을 확인하세요.'));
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
  const ok = start >= 0 && markers.length === 5 && errors.length === 0;
  run.phase = ok ? 'done' : 'failed';
  run.guest = {values, texts, exitCode: exit ? Number(exit[1]) : null,
    done: tail.includes('M5_RUN_DONE'), markers, errors, ok};
  renderGeneratedEvidence(ok ? 'HKEX 실행 완료' : 'HKEX 실행 확인 필요');
  if (ok) {
    status('HKEX 실행 완료',
      '브라우저에서 생성한 HKEX의 Ring 3 실행과 메모리 회수를 확인했습니다.');
    runUi.status.textContent = (generatedImage?.sha256 === run.image.sha256 ? '실행 완료 · ' : '이전 HKEX 실행 완료 · ') + (values.length ? '값 ' + values.join(', ') + ' · ' : '') +
      (run.guest.exitCode !== null ? '종료 코드 ' + run.guest.exitCode :
        run.guest.done ? 'M5_RUN_DONE' : '종료 마커 없음');
  } else {
    status('실행 확인 실패',
      '정상 종료를 확인할 수 없습니다. COM1 출력을 확인하세요.');
    runUi.status.textContent = '실행 확인 실패 · ' + (errors.length ? errors.join(' · ') : '마커 ' + markers.length + '/5');
  }
  syncRunControls();
}

/* Download the pinned ISO, rewrite only the ROMFS slot in memory, then boot the
 * result. Every failure is reported as a failure; nothing is simulated. */
async function runGeneratedInGuest() {
  if (!generatedImage || !runUi.button || runUi.button.disabled) return;
  inThreadRetry = false;
  bootToken += 1;
  lockBoot(true);
  const image = generatedImage;
  guestRun = {phase:'patching', image};
  syncRunControls();
  runUi.button.disabled = true;
  runUi.status.textContent = '기본 ISO 다운로드 및 검증 중…';
  if (runUi.evidence) runUi.evidence.textContent = '[실행 준비] 기본 ISO와 HKEX 확인 중…';
  try {
    if (!metadata || !sourceVerified) await loadEvidence();
    const base = await fetchBytes('../html-kernel-live.iso');
    if (base.byteLength !== metadata.image_bytes || await digest(base) !== metadata.image_sha256) {
      throw Error('기본 ISO 해시 또는 크기가 배포 명세와 다릅니다.');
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
      patch.imageBytes + '바이트) · 부팅 중…';
    renderGeneratedEvidence('부팅 준비 완료');
    ui['iso-hash'].textContent = '메모리 사본 SHA-256 · ' + patchedSha;
    localImportState.textContent = '기본 ISO의 메모리 사본에 편집기에서 생성한 HKEX를 적용했습니다.';
    /* v86's CD-ROM option takes an ArrayBuffer (the published path hands it
     * fetch()'s buffer); a Uint8Array would be read as a URL and 404. */
    const view = patch.patchedBytes;
    const buffer = view.buffer.slice(view.byteOffset, view.byteOffset + view.byteLength);
    await startMachine(buffer, 'HKEX를 교체한 ISO');
  } catch (error) {
    await releaseMachine();
    guestRun = null;
    lockBoot(false);
    status('부팅 실패', bootError(error));
    runUi.status.textContent = '실행 중단 · ' + bootError(error);
    if (runUi.evidence) runUi.evidence.textContent = '';
  }
  syncRunControls();
}

async function sendCommand(value) {
  const command = value.trim();
  if (!machine || stopped || !running || !promptReady || sending || userFinished) return;
  // Keep input to one printable ASCII guest command; never inject controls.
  if (!command || command.length > 88 || !/^[\x20-\x7e]+$/.test(command)) {
    ui.message.textContent = '명령은 인쇄 가능한 ASCII 문자 1~88자로 한 줄에 입력하세요.';
    return;
  }
  const target = machine;
  sourceMismatch = false;
  sending = true;
  promptReady = false;
  allowCommands(false);
  ui.command.value = '';
  status('전송 중', 'COM1 명령 전송 중 · ' + command);
  try {
    // The emulated 16550 receive FIFO is small. Pacing prevents dropped chars.
    for (const char of command + '\r') {
      if (target !== machine || stopped) break;
      machine.serial0_send(char);
      await sleep(10);
    }
  } catch (error) {
    status('전송 실패', String(error?.message || error));
  } finally {
    if (target === machine) {
      sending = false;
      allowCommands(promptReady);
    }
  }
}
async function chooseLocalHtml() {
  evidenceEpoch += 1;
  localHtmlFile = localHtmlInput.files?.[0] || null;
  expectedSourceBytes = null;
  sourceVerified = false;
  const epoch = evidenceEpoch;
  ui['romfs-match'].textContent = 'ROMFS 원본 대조 전';
  if (!localHtmlFile) {
    localImportState.textContent = localIsoFile ? '로컬 ISO 선택됨' : '기본 ISO 선택됨';
    lockBoot(false);
    if (localIsoFile) {
      ui.source.textContent = '원본을 대조하려면 빌드에 사용한 .html 파일을 함께 선택하세요.';
      ui['source-hash'].textContent = '대조용 소스 없음';
    } else {
      showDefaultSource();
    }
    return;
  }
  lockBoot(true);
  try {
    if (localHtmlFile.size < 1 || localHtmlFile.size > 4096)
      throw Error('UTF-8 기준 1~4,096바이트의 HTMLK 소스를 선택하세요.');
    const bytes = await localHtmlFile.arrayBuffer();
    const text = new TextDecoder('utf-8', {fatal:true}).decode(bytes);
    const hash = await digest(bytes);
    if (epoch !== evidenceEpoch) return;
    expectedSourceBytes = Array.from(new Uint8Array(bytes),
      char => String.fromCharCode(char)).join('');
    ui.source.textContent = text;
    ui['source-hash'].textContent = '로컬 소스 SHA-256 · ' + hash;
    ui['romfs-match'].textContent = '원본 대조 전 · cat /source.html을 실행하세요.';
    sourceVerified = true;
    localImportState.textContent = localIsoFile ?
      '로컬 ISO와 소스 선택됨 · 부팅 후 cat /source.html로 원본을 대조하세요.' :
      '소스만 선택했습니다. 부팅할 ISO도 선택하세요.';
  } catch (error) {
    localHtmlFile = null;
    localHtmlInput.value = '';
    expectedSourceBytes = null;
    ui['source-hash'].textContent = '로컬 소스 해시 미확인';
    ui.source.textContent = '대조할 소스를 다시 선택하세요.';
    localImportState.textContent = localIsoFile ? '로컬 ISO 선택됨' : '기본 ISO 선택됨';
    status('파일 오류', error instanceof TypeError ? 'UTF-8로 저장한 소스를 선택하세요.' : bootError(error));
  } finally {
    lockBoot(false);
  }
}
async function chooseLocalIso() {
  evidenceEpoch += 1;
  localIsoFile = localIsoInput.files?.[0] || null;
  metadata = null;
  ui['romfs-match'].textContent = 'ROMFS 원본 대조 전';
  expectedSourceBytes = null;
  sourceVerified = false;
  if (!localIsoFile) {
    ui['iso-hash'].textContent = '기본 ISO · 부팅 시 SHA-256 검증';
    localImportState.textContent = localHtmlFile ?
      '소스만 선택했습니다. 부팅할 ISO도 선택하세요.' :
      '기본 ISO 선택됨';
    if (localHtmlFile) await chooseLocalHtml();
    else showDefaultSource();
    return;
  }
  ui['iso-hash'].textContent = '로컬 ISO · 부팅 시 SHA-256 계산';
  ui['romfs-match'].textContent = 'ROMFS 원본 대조 전';
  ui.source.textContent = '원본을 대조하려면 빌드에 사용한 .html 파일을 함께 선택하세요.';
  ui['source-hash'].textContent = '대조용 소스 없음';
  localImportState.textContent = '로컬 ISO 선택됨 · ' +
    'HTMLK 소스를 함께 선택하면 ROMFS 원본과 대조할 수 있습니다.';
  if (localHtmlFile) await chooseLocalHtml();
}
async function chooseFiles(select) {
  guestRun = null;
  status('대기 중', '부팅할 ISO와 소스를 확인하세요.');
  await select();
  localIsoInput.previousElementSibling.textContent = localIsoFile?.name || 'ISO 선택';
  localHtmlInput.previousElementSibling.textContent = localHtmlFile?.name || '소스 선택';
  $('clear-files').hidden = !localIsoFile && !localHtmlFile;
  setGeneratedImage(generatedImage);
}
$('clear-files').addEventListener('click', () => {
  localIsoInput.value = '';
  localHtmlInput.value = '';
  localHtmlFile = null;
  void chooseFiles(chooseLocalIso);
  localIsoInput.focus();
});
localIsoInput.addEventListener('change', () => void chooseFiles(chooseLocalIso));
localHtmlInput.addEventListener('change', () => void chooseFiles(chooseLocalHtml));
ui.start.addEventListener('click', () => void start());

async function stopMachine() {
  if (!machine || stopped) return;
  bootToken += 1;
  ui.stop.disabled = true;
  runUi.stop.disabled = true;
  await releaseMachine();
  if (guestRun) {
    const previous = guestRun;
    guestRun = null;
    if (previous.image.sha256 !== generatedImage?.sha256) renderGeneratedEvidence();
    localImportState.textContent = '기본 ISO 선택됨';
    runUi.status.textContent = '가상 PC를 정지했습니다. COM1 기록은 유지됩니다.';
  }
  lockBoot(false);
  ui.start.textContent = '다시 부팅';
  if (!runUi.evidence.textContent) setGeneratedImage(generatedImage);
  status('정지', '가상 PC를 정지했습니다. 다른 ISO를 선택할 수 있습니다.');
}
ui.stop.addEventListener('click', stopMachine);
runUi.stop.addEventListener('click', stopMachine);
ui.fullscreen.hidden = !document.fullscreenEnabled;
ui.fullscreen.addEventListener('click', () => {
  if (document.fullscreenElement === ui.screen_container) {
    void document.exitFullscreen();
  } else {
    void ui.screen_container.requestFullscreen().catch(error =>
      status('화면 전환 실패', String(error?.message || error)));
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
subscribeCompiledImage(image => setGeneratedImage(image));

function showDefaultSource() {
  ui.source.textContent = '기본 소스 불러오는 중…';
  ui['source-hash'].textContent = '기본 소스 SHA-256 확인 중…';
  const request = loadEvidence();
  const epoch = evidenceEpoch;
  void request.catch(error => {
    if (epoch !== evidenceEpoch) return;
    ui.source.textContent = '기본 소스 확인 실패 · 부팅할 때 다시 시도합니다.';
    ui['source-hash'].textContent = '기본 소스 해시 미확인';
    status('소스 오류', bootError(error));
  });
}
showDefaultSource();
