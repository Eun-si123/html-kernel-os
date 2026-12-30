import V86 from './vendor/libv86.mjs';

(() => {
  'use strict';
  const start = document.getElementById('boot-start');
  const stop = document.getElementById('boot-stop');
  const replay = document.getElementById('boot-replay');
  const replaySpeed = document.getElementById('replay-speed');
  const fullscreen = document.getElementById('display-fullscreen');
  const status = document.getElementById('boot-status');
  const output = document.getElementById('boot-output');
  const selection = document.getElementById('kernel-demo');
  const download = document.getElementById('iso-download');
  const screen = document.getElementById('screen_container');
  const paceChoice = document.getElementById('vm-pace');
  const pauseButton = document.getElementById('vm-pause');
  const events = document.getElementById('boot-events');
  const latestEvent = document.getElementById('boot-latest');
  const sourceView = document.getElementById('boot-source');
  const sourcePath = document.getElementById('boot-source-path');
  const sourceNote = document.getElementById('boot-source-note');
  const liveTag = document.getElementById('live-tag');
  const demos = Object.freeze({
    video: {
      iso: 'html-kernel-video.iso',
      source: 'framebuffer-kernel.html',
      expected: 'HTML KERNEL ON-SCREEN\nTHE DISPLAY IS DRAWN BY THE BOOTED CPU\n42\nVIDEO PASS\n'
    },
    basic: {
      iso: 'html-kernel.iso',
      source: 'kernel.html',
      expected: 'Hello from HTML Kernel!\nNative code, not a browser.\n'
    },
    math: {
      iso: 'html-kernel-math.iso',
      source: 'math-kernel.html',
      expected: 'Arithmetic in HTML Kernel!\n14\n16\n18\ncondition PASS\n18446744073709551615\n'
    },
    functions: {
      iso: 'html-kernel-functions.iso',
      source: 'functions-kernel.html',
      expected: 'Functions in HTML Kernel!\n13\n17\nfunction PASS\n10\n12\n'
    },
    scoped: {
      iso: 'html-kernel-scoped.iso',
      source: 'scoped-functions-kernel.html',
      expected: 'Scoped functions in HTML Kernel!\n25\n10\nscoped function PASS\n'
    },
    branches: {
      iso: 'html-kernel-else.iso',
      source: 'else-kernel.html',
      expected: 'HTML if/else native!\nelse branch PASS\n8\n17\n222\nnested PASS\nnested PASS\n'
    },
    u32: {
      iso: 'html-kernel-u32.iso',
      source: 'u32-kernel.html',
      expected: 'Native u32 types in HTML Kernel!\n4294967295\n0\n1\n4294967295\n4294967296\ntyped PASS\n'
    },
    signed: {
      iso: 'html-kernel-signed.iso',
      source: 'signed-bits-kernel.html',
      expected: 'Typed signed integers and bitwise kernel!\n-2147483648\n2147483647\n1\n2\n-9223372036854775808\n9223372036854775807\n-1\n18446744073709551615\n43\n0\n4294967295\n1\n3\ntyped signed and loop PASS\n'
    }
  });

  let machine = null;
  let workerRetryUsed = false;
  let bootStartedAt = 0;
  let serial = '';
  let serialVerified = false;
  let serialMismatch = false;
  let playbackTimer = null;
  let playbackPosition = 0;
  let sourceLines = [];
  let sourceNodes = [];
  let sourceRequest = 0;
  let currentDemo = null;
  let lastSourceLine = -1;
  let firstByteSeen = false;
  let replaying = false;
  let userPaused = false;
  let userStopped = false;
  let paceStopPending = false;
  let paceTimer = null;
  let vgaTimer = null;
  const vgaRows = Array.from({ length: 50 }, () => Array(120).fill(' '));
  const vgaSeen = new Set();
  let firstEmulatorStart = false;
  const setStatus = message => { status.textContent = message; };

  function stamp() {
    return (Math.max(0, performance.now() - bootStartedAt) / 1000).toFixed(2) + 's';
  }

  function logEvent(kind, detail) {
    const li = document.createElement('li');
    const time = document.createElement('time');
    time.textContent = stamp();
    const topic = document.createElement('strong');
    topic.textContent = kind;
    const message = document.createElement('span');
    message.textContent = detail;
    li.append(time, topic, message);
    if (events.children.length >= 60) events.firstElementChild.remove();
    events.append(li);
    events.scrollTop = events.scrollHeight;
    // Keep the newest genuine event visible above the large VGA viewport.
    latestEvent.textContent = kind + ' · ' + detail;
  }

  function resetVga() {
    vgaSeen.clear();
    for (const row of vgaRows) row.fill(' ');
    if (vgaTimer !== null) clearTimeout(vgaTimer);
    vgaTimer = null;
  }

  function flushVga() {
    vgaTimer = null;
    const lines = vgaRows.map(row => row.join('').trim()).filter(Boolean);
    for (const line of lines) {
      // Actual VGA text-cell writes from SeaBIOS. These are NOT COM1 bytes.
      const complete = (line.startsWith('SeaBIOS') && line.includes(')')) ||
        (line.startsWith('Booting from') && line.includes('...'));
      if (complete && !vgaSeen.has(line)) {
        vgaSeen.add(line);
        logEvent('BIOS VGA', line.slice(0, 110));
      }
    }
  }

  function recordVgaCell(cell) {
    if (!Array.isArray(cell) || cell.length < 3) return;
    const [row, col, ch] = cell;
    if (!Number.isInteger(row) || !Number.isInteger(col) ||
        row < 0 || row >= vgaRows.length || col < 0 || col >= 120) return;
    vgaRows[row][col] = Number.isInteger(ch) && ch >= 32 && ch <= 126 ?
      String.fromCharCode(ch) : ' ';
    if (vgaTimer === null && vgaSeen.size < 12) {
      vgaTimer = setTimeout(flushVga, 90);
    }
  }

  function clearPlayback() {
    if (playbackTimer !== null) clearTimeout(playbackTimer);
    playbackTimer = null;
    replaying = false;
  }

  function clearPaceTimer() {
    if (paceTimer !== null) clearTimeout(paceTimer);
    paceTimer = null;
  }

  function sourceLineForLiteral(text) {
    for (let i = 0; i < sourceLines.length; i++) {
      const literal = sourceLines[i].match(/<print>(.*?)<\/print>/);
      if (literal && literal[1] === text) return i;
    }
    return -1;
  }

  function highlightLiteral(line) {
    const found = sourceLineForLiteral(line);
    if (found === -1) {
      sourceNote.textContent = '계산 결과는 소스의 문자열과 직접 대조할 수 없습니다.';
      return;
    }
    if (lastSourceLine >= 0 && sourceNodes[lastSourceLine]) {
      sourceNodes[lastSourceLine].classList.remove('source-active');
      sourceNodes[lastSourceLine].removeAttribute('aria-current');
    }
    lastSourceLine = found;
    const row = sourceNodes[found];
    row.classList.add('source-active');
    row.setAttribute('aria-current', 'true');
    // Keep the VGA screen in view; only scroll the source subpanel.
    sourceView.scrollTop = Math.max(0, row.offsetTop - sourceView.clientHeight / 2);
    sourceNote.textContent = 'COM1 출력과 일치한 <print> 문자열을 강조했습니다.';
  }

  function drawSource(sourceText) {
    sourceLines = sourceText.replace(/\r\n/g, '\n').split('\n');
    sourceNodes = [];
    lastSourceLine = -1;
    sourceView.replaceChildren();
    for (let i = 0; i < sourceLines.length; i++) {
      if (i === sourceLines.length - 1 && !sourceLines[i]) continue;
      const row = document.createElement('div');
      row.className = 'source-row';
      const number = document.createElement('span');
      number.className = 'source-line-number';
      number.textContent = String(i + 1);
      const code = document.createElement('span');
      code.className = 'source-code';
      code.textContent = sourceLines[i];
      row.append(number, code);
      sourceView.append(row);
      sourceNodes.push(row);
    }
  }

  async function loadSource(demo) {
    const request = ++sourceRequest;
    sourceView.textContent = '소스 불러오는 중…';
    sourcePath.textContent = 'examples/' + demo.source;
    sourceNote.textContent = '부팅 후 출력과 일치하는 문자열을 강조합니다.';
    sourceLines = [];
    sourceNodes = [];
    try {
      const response = await fetch('./examples/' + demo.source, {
        cache: 'no-store',
        credentials: 'omit'
      });
      if (!response.ok) throw Error('HTTP ' + response.status);
      const text = await response.text();
      if (request !== sourceRequest) return;
      drawSource(text);
      // The guest can finish before the source fetch; reconcile only with
      // already received real COM1 lines, not a guessed instruction pointer.
      const lines = serial.trimEnd().split('\n');
      for (let i = lines.length - 1; i >= 0; i--) {
        if (sourceLineForLiteral(lines[i]) !== -1) {
          highlightLiteral(lines[i]);
          break;
        }
      }
    } catch (error) {
      if (request !== sourceRequest) return;
      sourceView.textContent = 'HTMLK 소스 요청 실패 · ' + String(error?.message || error);
      sourceNote.textContent = '소스를 불러오지 못했습니다. 이미지 목록에서 같은 항목을 다시 선택하세요.';
    }
  }

  function useDemo() {
    if (!Object.prototype.hasOwnProperty.call(demos, selection.value)) return;
    if (userStopped) {
      clearPlayback();
      resetVga();
      serialVerified = false;
      serial = '';
      replay.disabled = true;
      events.replaceChildren();
      latestEvent.textContent = '이벤트 대기 중';
      output.textContent = 'COM1 출력 대기 중';
      liveTag.textContent = '대기 중';
      start.textContent = '부팅 시작';
      setStatus('새 이미지를 선택했습니다. 부팅 시작을 누르세요.');
    }
    currentDemo = demos[selection.value];
    download.href = './' + currentDemo.iso;
    void loadSource(currentDemo);
  }

  function onSerialByte(byte) {
    if (serial.length >= 12000) {
      if (!serialMismatch) {
        serialMismatch = true;
        setStatus('COM1 출력이 12,000바이트를 넘어 검증을 중단했습니다.');
        logEvent('COM1 제한', '12,000바이트 수신 한도 도달');
      }
      return;
    }
    if (!firstByteSeen) {
      firstByteSeen = true;
      liveTag.textContent = '수신 중';
      if (sourceNodes.length) sourceNote.textContent = '커널에서 첫 바이트를 받았습니다.';
      logEvent('커널 출력', 'COM1 첫 바이트 수신');
      setStatus('커널 실행 중 · COM1 수신 중…');
    }
    if (replaying) clearPlayback();
    serial += String.fromCharCode(byte);
    output.textContent = serial;
    output.scrollTop = output.scrollHeight;
    if (sourceNodes.length && serial.endsWith('\n')) {
      const lines = serial.trimEnd().split('\n');
      highlightLiteral(lines[lines.length - 1]);
    }
    if (serial !== currentDemo.expected && !currentDemo.expected.startsWith(serial)) {
      if (!serialMismatch) logEvent('출력 불일치', '예상 출력과 다른 바이트 수신');
      serialVerified = false;
      liveTag.textContent = '출력 불일치';
      serialMismatch = true;
      replay.disabled = true;
      setStatus('예상 출력과 다릅니다. 커널 출력에서 받은 내용을 확인하세요.');
    } else if (!serialMismatch && serial === currentDemo.expected) {
      serialVerified = true;
      clearPaceTimer();
      liveTag.textContent = '출력 일치';
      replay.disabled = false;
      logEvent('출력 일치', '예제의 예상 출력과 COM1 전체 기록 일치');
      setStatus('출력 일치 · 수신한 COM1 기록을 재생할 수 있습니다.');
    }
  }

  function replayTick() {
    if (!replaying || !serialVerified) return;
    playbackPosition = Math.min(serial.length, playbackPosition + 1);
    output.textContent = serial.slice(0, playbackPosition);
    output.scrollTop = output.scrollHeight;
    if (playbackPosition < serial.length) {
      playbackTimer = setTimeout(replayTick, Number(replaySpeed.value));
    } else {
      clearPlayback();
      replay.disabled = false;
      liveTag.textContent = '출력 일치';
      setStatus('COM1 기록 재생 완료');
    }
  }

  function playRecordedSerial() {
    if (!serialVerified) return;
    clearPlayback();
    replaying = true;
    playbackPosition = 0;
    output.textContent = '';
    liveTag.textContent = '재생 중';
    replay.disabled = true;
    setStatus('COM1 기록 재생 중 · 가상 CPU의 실행 속도는 바뀌지 않습니다.');
    replayTick();
  }

  function schedulePacedStop() {
    if (paceChoice.value !== 'slow' || !machine || userPaused || userStopped ||
        serialVerified || paceStopPending || paceTimer !== null) return;
    paceTimer = setTimeout(async () => {
      paceTimer = null;
      if (!machine || userPaused || userStopped || serialVerified) return;
      paceStopPending = true;
      try {
        await machine.stop();
      } catch (error) {
        paceStopPending = false;
        setStatus('관찰 모드 전환 실패 · ' + String(error?.message || error));
      }
    }, 65);
  }

  selection.addEventListener('change', useDemo);
  useDemo();

  // Visible image catalog: the eight published ISOs are also listed as rows in
  // the page. Those rows drive the same <select>, so the dropdown stays the
  // single source of truth and no second copy of the demo table exists.
  const catalogPicks = Array.from(document.querySelectorAll('[data-demo]'));
  const catalogRows = catalogPicks.map(button => button.closest('.catalog-item'));
  function syncCatalog() {
    catalogPicks.forEach((button, index) => {
      const active = button.dataset.demo === selection.value;
      button.setAttribute('aria-pressed', String(active));
      button.disabled = selection.disabled;
      button.textContent = active ? '선택됨' : '선택';
      const row = catalogRows[index];
      if (row) row.setAttribute('aria-current', String(active));
    });
  }
  for (const button of catalogPicks) {
    button.addEventListener('click', () => {
      if (selection.disabled) return;
      selection.value = button.dataset.demo;
      selection.dispatchEvent(new Event('change'));
      selection.focus({preventScroll: true});
      document.getElementById('session').scrollIntoView();
    });
  }
  selection.addEventListener('change', syncCatalog);
  syncCatalog();
  replay.addEventListener('click', playRecordedSerial);
  fullscreen.hidden = !document.fullscreenEnabled;
  fullscreen.addEventListener('click', async () => {
    try {
      if (document.fullscreenElement === screen) await document.exitFullscreen();
      else await screen.requestFullscreen();
    } catch (error) {
      setStatus('전체 화면 전환 실패 · ' + String(error?.message || error));
    }
  });
  document.addEventListener('fullscreenchange', () => {
    fullscreen.textContent = document.fullscreenElement === screen ? '전체 화면 종료' : '전체 화면';
  });

  // The guest CPU runs in v64's CPU Worker so a boot does not compete with the
  // page that draws the VGA frames and appends the event list. A browser with no
  // Worker support falls back inside the pinned build itself; a worker script
  // that cannot start is retried once in this thread (machineFailure).
  function machineOptions(buffer, useWorker) {
    const options = {
      cpu_type: 'x86_64',
      graphics_adapter: 'bochs_vga',
      wasm_path: './vendor/v86.wasm',
      memory_size: 128 * 1024 * 1024,
      vram_size: 4 * 1024 * 1024,
      screen_container: screen,
      bios: { url: './vendor/seabios.bin' },
      vga_bios: { url: './vendor/vgabios.bin' },
      cdrom: { buffer },
      acpi: true,
      net_device: { type: 'none' },
      audio_device: 'none',
      autostart: true
    };
    if (useWorker) {
      options.cpu_worker = true;
      options.cpu_worker_url = './vendor/cpu-worker.js';
    }
    return options;
  }

  function mount(buffer, demo, useWorker) {
    let created;
    try {
      created = new V86(machineOptions(buffer, useWorker));
    } catch (error) {
      // A Worker construction that throws synchronously never reaches the
      // emulator-error listener, so the retry has to start here.
      logEvent('에뮬레이터 오류', String(error?.message || error));
      if (!useWorker || workerRetryUsed) throw error;
      workerRetryUsed = true;
      setStatus('CPU Worker를 시작할 수 없어 페이지 스레드에서 다시 부팅합니다.');
      return mount(buffer, demo, false);
    }
    machine = created;
    const current = created;
    created.add_listener('emulator-ready', () => {
      if (current !== machine) return;
      logEvent('v86 준비', '가상 PC 초기화 완료');
      if (!firstByteSeen) setStatus('가상 PC 준비 완료 · BIOS 출력 대기 중');
    });
    created.add_listener('screen-put-char', cell => { if (current === machine) recordVgaCell(cell); });
    created.add_listener('emulator-started', () => {
      if (current !== machine) return;
      if (!firstEmulatorStart) {
        firstEmulatorStart = true;
        logEvent('CPU 실행', paceChoice.value === 'slow' ?
          '관찰 모드 · 65ms 실행과 450ms 정지 반복' :
          '가상 CPU 실행 시작');
      }
      stop.disabled = false;
      pauseButton.disabled = false;
      pauseButton.textContent = '일시 정지';
      if (!firstByteSeen) setStatus('부팅 중 · 커널의 첫 COM1 출력 대기 중');
      schedulePacedStop();
    });
    created.add_listener('serial0-output-byte', byte => { if (current === machine) onSerialByte(byte); });
    created.add_listener('emulator-stopped', () => {
      if (current !== machine) return;
      if (userStopped) {
        pauseButton.disabled = true;
        stop.disabled = true;
        return;
      }
      if (userPaused) {
        pauseButton.textContent = '계속 실행';
        setStatus('가상 CPU 일시 정지');
        return;
      }
      if (paceStopPending) {
        paceStopPending = false;
        if (!userStopped) {
          // After validation, resume without further pacing. During boot,
          // genuine v86 CPU pauses separate brief execution windows.
          paceTimer = setTimeout(async () => {
            paceTimer = null;
            if (!machine || userPaused || userStopped) return;
            try { await machine.run(); }
            catch (error) { setStatus('관찰 모드 재개 실패 · ' + String(error?.message || error)); }
          }, serialVerified ? 0 : 450);
        }
        return;
      }
      pauseButton.disabled = true;
      if (!serialVerified) setStatus('가상 CPU가 멈췄습니다. 부팅 기록을 확인하세요.');
    });
    created.add_listener('emulator-error', error => {
      if (current !== machine) return;
      void machineFailure(current, buffer, demo, useWorker, error);
    });
    return created;
  }

  function releaseFailedMachine() {
    machine = null;
    start.disabled = false;
    selection.disabled = false;
    syncCatalog();
    paceChoice.disabled = false;
  }

  async function machineFailure(failed, buffer, demo, useWorker, error) {
    const detail = String(error?.message || error);
    logEvent('에뮬레이터 오류', detail);
    // Only a machine that never produced a guest byte was a startup failure; an
    // error after that is a real runtime failure and rebooting would hide it.
    const startup = serial === '' && !firstByteSeen;
    if (useWorker && !workerRetryUsed && startup) {
      workerRetryUsed = true;
      setStatus('CPU Worker를 시작할 수 없어 페이지 스레드에서 다시 부팅합니다.');
      try { await failed.destroy(); } catch (ignored) { void ignored; }
      if (machine !== failed) return; // the visitor stopped or replaced it
      machine = null;
      try {
        resetSession();
        mount(buffer, demo, false);
        logEvent('CPU 실행', '페이지 스레드에서 가상 CPU 실행');
        return;
      } catch (retry) {
        releaseFailedMachine();
        liveTag.textContent = '부팅 실패';
        setStatus('부팅 실패 · ' + String(retry?.message || retry));
        logEvent('시작 실패', String(retry?.message || retry));
        return;
      }
    }
    releaseFailedMachine();
    liveTag.textContent = '부팅 실패';
    setStatus('부팅 실패 · ' + detail);
  }

  /* Per-boot state, shared by a visitor's boot and an in-thread retry: a
   * retried machine must not compare its COM1 bytes with a dead one's. */
  function resetSession() {
    clearPlayback();
    clearPaceTimer();
    resetVga();
    events.replaceChildren();
    latestEvent.textContent = '부팅 이벤트 대기 중';
    bootStartedAt = performance.now();
    serial = '';
    serialVerified = false;
    serialMismatch = false;
    firstByteSeen = false;
    firstEmulatorStart = false;
    userStopped = false;
    userPaused = false;
    paceStopPending = false;
    playbackPosition = 0;
    replay.disabled = true;
    output.textContent = '';
    liveTag.textContent = '대기 중';
  }

  start.addEventListener('click', async () => {
    if (machine) return;
    workerRetryUsed = false;
    resetSession();
    start.disabled = true;
    selection.disabled = true;
    syncCatalog();
    paceChoice.disabled = true;
    pauseButton.disabled = true;
    pauseButton.textContent = '일시 정지';
    const demo = currentDemo;
    logEvent('브라우저', '선택한 ISO와 BIOS 파일 요청');
    setStatus('ISO와 BIOS 불러오는 중…');
    try {
      const response = await fetch('./' + demo.iso);
      if (!response.ok) throw Error('ISO 요청 실패 (HTTP ' + response.status + '). 다시 시도하세요.');
      const buffer = await response.arrayBuffer();
      mount(buffer, demo, true);
    } catch (error) {
      machine = null;
      start.disabled = false;
      selection.disabled = false;
      syncCatalog();
      paceChoice.disabled = false;
      liveTag.textContent = '부팅 실패';
      setStatus('부팅 실패 · ' + (error instanceof TypeError ?
        '연결 상태를 확인하고 다시 시도하세요.' : String(error?.message || error)));
      logEvent('시작 실패', String(error?.message || error));
    }
  });

  pauseButton.addEventListener('click', async () => {
    if (!machine || userStopped) return;
    clearPaceTimer();
    if (!userPaused) {
      userPaused = true;
      pauseButton.disabled = true;
      try {
        await machine.stop();
        paceStopPending = false;
        logEvent('일시 정지', '가상 CPU 일시 정지');
        pauseButton.textContent = '계속 실행';
      } catch (error) {
        userPaused = false;
        setStatus('일시 정지 실패: ' + String(error?.message || error));
      } finally { pauseButton.disabled = false; }
    } else {
      userPaused = false;
      pauseButton.disabled = true;
      try {
        await machine.run();
        logEvent('실행 재개', '가상 CPU 실행 재개');
        pauseButton.textContent = '일시 정지';
        setStatus(serialVerified ?
          '가상 CPU 실행 재개 · COM1 출력 일치' :
          '가상 CPU 실행 재개 · COM1 수신 중');
      } catch (error) {
        userPaused = true;
        setStatus('CPU 실행 재개 실패: ' + String(error?.message || error));
      } finally { pauseButton.disabled = false; }
    }
  });

  stop.addEventListener('click', async () => {
    if (!machine || userStopped) return;
    userStopped = true;
    clearPaceTimer();
    clearPlayback();
    if (serialVerified) liveTag.textContent = '출력 일치';
    stop.disabled = true;
    pauseButton.disabled = true;
    try {
      await machine.stop();
      logEvent('정지', '사용자 요청으로 가상 PC 정지');
      const previous = machine;
      machine = null;
      try { await previous.destroy(); }
      catch (error) { logEvent('자원 해제 실패', String(error?.message || error)); }
      selection.disabled = false;
      paceChoice.disabled = false;
      syncCatalog();
      output.textContent = serial;
      if (!serialVerified && !serialMismatch) liveTag.textContent = '정지';
      start.disabled = false;
      start.textContent = '다시 부팅';
      setStatus(serialVerified ?
        '가상 PC 정지 · COM1 출력 일치. 기록을 재생하거나 다른 이미지를 선택하세요.' :
        '가상 PC 정지 · 다른 이미지를 선택하면 이전 기록이 지워집니다.');
      replay.disabled = !serialVerified;
    } catch (error) {
      userStopped = false;
      setStatus('가상 PC 정지 실패: ' + String(error?.message || error));
      stop.disabled = false;
      pauseButton.disabled = false;
    }
  });
})();
