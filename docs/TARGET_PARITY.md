# 타깃 간 기능 일치 (Linux · Kernel · Ring3 · Browser) — M2-UX22

같은 HTML형 언어 하나를 네 가지 산출물로 컴파일한다. 이 문서는 **각 타깃이 실제로 무엇을 받아들이고, 무엇을 어떤 코드로 거부하는지**를 한 장에 적고, 그 표를 `tests/test_target_parity.py`가 실제 컴파일러로 다시 확인한다.

| 타깃 | 부르는 이름 | 진입점 · ABI | 산출물 |
| --- | --- | --- | --- |
| Linux | `target="linux"` | `int main(void)`, stdout | x86-64 ELF (생성 C 또는 N2 직접 기계어) |
| Kernel | `target="kernel"` | `kernel_main(void)`, 포트 I/O (0xe9, COM1) | freestanding 오브젝트 / Limine ISO (생성 C 또는 N4 직접 기계어) |
| Ring3 | `target="user"` | `htmlk_user_main`, 레지스터 전용 `int 0x80` | HKEX 이미지 (생성 C/tcc 또는 N3 직접 기계어) |
| Browser | `/live/` 페이지 | 위 Ring3와 **같은** 정본 Python 프런트 엔드 + `site/live/x86.mjs` | 브라우저 메모리 안의 HKEX, v86 게스트에서 실행 |

Browser 타깃은 별도의 언어 구현이 아니다. Pyodide가 `compiler/`의 정본 바이트를 그대로 실행하고, 그 프런트 엔드가 내보낸 타입 IR을 `site/live/x86.mjs`가 기계어로 낮춘다. 그래서 "브라우저에서 되는가"는 곧 "그 IR 스키마와 기계어 백엔드가 그 기능을 표현하는가"이다.

## 기능 × 타깃 매트릭스

표기: `full` = 추가 제약 없이 컴파일·실행, `bounded` = 컴파일되지만 권한 경계 때문에 일부 프로그램이 거부됨, `none` = 이름 붙은 진단 코드로 거부(조용한 축소 없음), `ring3` = Ring3 종료 상태가 있는 타깃에서만 허용.

| 기능 | linux | kernel | ring3 | browser |
| --- | --- | --- | --- | --- |
| int_types | full | full | full | full |
| arithmetic | full | full | full | full |
| bitwise | full | full | full | full |
| logic | full | full | full | full |
| branches | full | full | full | full |
| branch_chain | full | full | full | full |
| switch | full | full | full | full |
| loops | full | full | full | full |
| arrays | full | full | full | full |
| functions | full | full | full | full |
| structs | full | full | full | full |
| struct_equality | full | full | full | full |
| modules | full | full | full | none |
| text_output | full | full | bounded | bounded |
| numeric_report | full | full | bounded | bounded |
| halt_code | none | none | ring3 | ring3 |
| diagnostics | full | full | full | full |

기능 이름은 `compiler/language.py`와 `compiler/ir.py`의 실제 문법·IR 노드에서 왔다: 정수 타입 4종과 명시 변환(`int_types`), 사칙·나머지(`arithmetic`), 비트 연산·이동(`bitwise`), `and/or/not`(`logic`), `if/else`(`branches`), `<elseif>`/`<elif>` 평면 체인(`branch_chain`), `repeat`/`for`/`while`/`break`/`continue`(`loops`), 경계 검사 배열(`arrays`), 최대 4개 인자 함수(`functions`), 값 구조체(`structs`), 구조체 동등 비교(`struct_equality`), 파일 모듈(`modules`), 텍스트 보고(`text_output`), 숫자 보고(`numeric_report`), 종료 코드(`halt_code`), `HK` 진단(`diagnostics`).

## 타깃별 경계와 근거

### 공통

- 문법·타입 검사·`HK` 진단 카탈로그는 네 타깃이 **같은 모듈**을 쓴다. 같은 잘못된 소스는 타깃과 무관하게 같은 코드를 낸다(예: 알 수 없는 태그 → `HK101_TAG`). `diagnostics.check(..., target=...)`는 진단을 타깃별로 다시 쓰지 않고, 타깃 제약만 코드로 추가한다.
- 값 구조체의 **필드**는 네 타깃이 모두 옮긴다. 반면 **하나의 구조체 값 전체**(구조체를 반환하는 함수, `let type="Point" value="..."`, `<set name="a" value="b"/>`, `<set name="pts[i]" value="b"/>`)는 생성 C 경로만 옮긴다. 정본 프런트 엔드는 이 형태를 받아들이고(`htmlk check` 통과), 타입 IR과 N2/N3/N4 직접 기계어 백엔드, 그리고 그 IR을 그대로 받는 브라우저 백엔드는 `HK213_STRUCT_VALUE`로 이름 붙여 거부한다 — 구조체 값을 스칼라 하나로 낮추거나 추측한 집계 ABI를 쓰지 않는다. 표의 `linux`/`kernel`/`ring3` 칸은 타깃별 문법·타입 계약을 뜻하고, 그 계약은 두 경로가 같다. 그래서 이 차이는 새 행이 아니라 이 문단과 `tests/test_struct_values.py`가 기록한다.
- 값 구조체의 필드 타입은 다른 선언된 구조체일 수 있다(M2-UX24). 중첩은 문서 패스에서 정수 필드 하나당 8바이트 슬롯 하나로 **한 번만 펼쳐지고**, 슬롯 이름은 점으로 이어진 경로(`tl.x`)다. 그래서 `r.tl.x`는 평면 필드와 똑같은 비용이고, C·IR·직접 기계어·브라우저 네 경로가 같은 슬롯 표를 읽는다. 구조체 하나는 펼친 뒤 8슬롯, 중첩 깊이 4단계까지이며, 중첩된 **값 전체**(`r.tl`)는 정수 필드 하나가 아니므로 읽기/쓰기가 거부된다(생성 C만 값 전체를 옮기고, 그마저 변수·배열 원소·호출에서만).
- 값 구조체는 여덟 바이트 슬롯 하나에 필드 하나를 두는 **한 가지 레이아웃**을 쓴다. 생성 C는 `struct htmlk_struct_X { uint64_t htmlk_f_a; ... }`를 내고, N2/N3/N4 직접 기계어 백엔드와 브라우저 `x86.mjs`도 같은 슬롯을 같은 부호 확장 규칙으로 읽고 쓴다. 그래서 `structs`는 모든 타깃에서 `full`이고, M2-UX22 이전에 브라우저 IR 스키마와 `x86.mjs`가 구조체를 거부하던 격차는 닫혔다.
- 구조체 동등 비교(M2-UX26)는 `==`/`!=` 두 값이 같은 선언 구조체 타입일 때만 정의된다. 생성 C는 구조체마다 `static inline` 헬퍼 하나로 슬롯을 비교하고 피연산자를 한 번만 평가하므로, 구조체 변수·구조체 배열 원소(경계 검사 1회)·중첩 멤버 전체(`r.tl`)·구조체를 반환하는 호출이 모두 비교 대상이다. 타입 IR은 같은 비교를 **슬롯별 비교의 논리곱**(`!=`는 논리합)으로 내리므로 새 IR 노드도, 집계 ABI도, 기계어 백엔드 수정도 없다. 그래서 `struct_equality`는 네 타깃 모두 `full`이지만, IR이 슬롯 단위로 주소를 잡을 수 있는 형태는 **구조체 변수 둘**뿐이다. 구조체 배열 원소·호출 결과·중첩 멤버 전체를 비교하는 형태는 생성 C만 옮기고 IR/직접 기계어/브라우저는 `HK213_STRUCT_VALUE`로 이름 붙여 거부한다(`tests/test_struct_equality.py`).
- `<elseif>`/`<elif>`는 중첩 `<else><if>`와 같은 트리로 내려가므로 어떤 타깃도 추가 비용이나 추가 노드를 요구하지 않는다(`branch_chain` = `full`). `<switch expr="...">`/`<case value="...">`/`<default>`(M2-UX21)도 파서가 읽는 순간 같은 `<if>/<else>` 트리로 내려가므로 네 타깃 모두 `full`이다 — 브라우저 IR 스키마와 `x86.mjs`에는 새 노드가 생기지 않는다. 구조체 매개변수와 구조체 배열은 Linux·커널·Ring3의 생성 C 및 직접 기계어 경로에서 지원한다. 브라우저 IR 스키마는 아직 두 형태를 `ExportError`로 거부한다. `structs` 행은 값 구조체 선언·필드 읽기/쓰기만 뜻하므로 그대로 `full`이다.

### Linux · Kernel

- 두 타깃에는 Ring3 권한 경계가 없으므로 보고 횟수·텍스트 문자 제한이 없다. 다만 정적 작업/출력 한도(`MAX_RUNTIME_STEPS`, `MAX_OUTPUT_BYTES`)는 모든 타깃 공통이다.
- `halt_code`는 종료 상태 채널이 없어 `none`이며 `HK211_TARGET`으로 이름 붙여 거부한다. Kernel 루트 대신 `<program><main>`을 주면 역시 컴파일 오류다.
- 프레임버퍼 콘솔(`--video-console`)은 Kernel 전용 빌드 플래그이고 언어 기능이 아니므로 이 표에 넣지 않았다.

### Ring3 HKEX · Browser

두 타깃은 같은 `target="user"` 게이트를 지나므로 경계가 동일하다.

- `text_output`·`numeric_report` = `bounded`: 텍스트는 인쇄 가능 ASCII 95바이트 이하, 보고는 최대 8회, 마지막 최상위 보고 뒤에 `<halt/>`가 필요하다. 예산 초과는 `HK210_USER_TARGET`, 구조적으로 불가능한 보고는 `compiler/htmlk.py`의 사용자 타깃 검사가 거부한다. 이 경계는 커널이 syscall 예산으로 지키는 실제 권한 경계이지 언어의 축소가 아니다.
- `halt_code` = `ring3`: `<halt code="0..255">`는 커널이 `M5_RUN_EXIT_CODE`로 보고한다. Browser 타깃도 같은 IR의 `halt.code`를 그대로 HKEX 종료 syscall로 낮춘다.
- `modules` = `none`(browser만): `<import>`는 **파싱 전 파일 해석 단계**다. 편집기는 파일이 하나뿐인 메모리 문서를 컴파일하므로 해석할 파일 시스템이 없고, `HK230_IMPORT`로 선언 자체를 거부한다. Linux/Kernel/Ring3는 `htmlk check/build`가 실제 경로 기준으로 모듈을 먼저 합성한 뒤 한 번만 파싱한다.

## 브라우저 배포물 자체의 일치

- `scripts/build_public_browser_compiler.py`의 `COMPILER_FILES`와 `site/live/compiler-worker.mjs`의 `FILES`는 **같은 목록**이어야 한다. `compiler.diagnostics`가 `compiler.modules`를 import하므로 `modules.py`가 빠진 번들은 import 자체가 실패하고, 매니페스트 파일 수 검사도 어긋나 `/live/` 페이지가 "지원하지 않는 컴파일러 소스 명세"로 멈춘다(2026-12-13에 실제로 이 상태였다). 회귀 방지: `tests/test_target_parity.py`의 `BrowserBundleTests`.
- 브라우저 IR 스키마는 구조체를 **선언된 필드 목록과 필드 인덱스**로만 표현한다. 알 수 없는 필드 이름·범위 밖 인덱스·타입 불일치는 `HKX_IR`/`HKX_TYPE`으로 실패하고, 추측한 폭이나 오프셋을 내보내지 않는다.

## 자동 검증

```sh
python3 -m unittest tests.test_target_parity -v
python3 scripts/test_browser_hkex_cpu.py      # Unicorn이 있으면 브라우저 바이트를 실제 실행
```

`tests/test_target_parity.py`는 (1) 문서 표와 코드 안의 `MATRIX`가 같은지, (2) 모든 셀을 실제 프런트 엔드로 컴파일해 `full`/`bounded`/`ring3`/`none`을 확인하는지, (3) 거부 셀이 문서에 적힌 코드(`HK230_IMPORT`, `HK211_TARGET`, `HK210_USER_TARGET`)로 거부되는지, (4) 게시 번들이 정본 모듈 전체인지, (5) 구조체 프로그램이 브라우저 백엔드에서 실제 HKEX가 되는지, (6) N2/N3/N4 직접 백엔드가 같은 부분집합을 받는지 확인한다.

런타임 근거는 두 겹이다. `scripts/test_browser_hkex_cpu.py`는 브라우저가 만든 바이트를 커널과 같은 두 페이지 배치에서 Unicorn으로 실행해 `examples/user-programs/html-struct-report.html`의 보고 값(`-21`, `4294967295`, `-1`, `0`, `6`)과 텍스트를 확인한다. CI의 실제 CPL3 증명은 `scripts/test_browser_hkex_qemu.py`의 `struct` 모드가 맡아, 같은 소스의 브라우저 이미지와 GCC 이미지가 **바이트는 다르지만 게스트 출력은 같아야** 한다고 요구한다.

## 설계 근거 (외부 사례)

- **"지원"은 점수가 아니라 이름 붙은 거부다.** Lamina의 [Targets and Backends](https://lamina.sh/docs/targets)는 타깃별로 실행/조립/미검증 증거 등급을 나누고, 지원하지 않는 기능은 조용히 낮추지 않고 이름을 대어 거부한다. 이 문서도 `full`/`bounded`/`none`/`ring3`과 증거 종류를 분리해 적는다.
- **웹 타깃은 호스트와 같은 환경이 아니다.** [Emscripten portability guidelines](https://emscripten.org/docs/porting/guidelines/portability_guidelines.html)와 CPython의 [WebAssembly 플랫폼 문서](https://github.com/python/cpython/blob/main/Platforms/emscripten/README.md)는 파일 시스템·프로세스·스레드처럼 브라우저 샌드박스에 없는 기능을 명시적으로 목록화하고, 불가능한 코드와 "컴파일은 되지만 느린" 코드를 구분한다. `modules` = `none`(browser)도 같은 이유(파일 시스템 없음)에서 온 것이며, 언어의 다른 축소가 아니다.
- **손으로 관리하는 매트릭스는 반드시 낡는다.** LLVM은 [자체 타깃 기능 매트릭스를 유지보수 불가로 삭제](https://github.com/llvm/llvm-project/commit/86c4242976f7d3da52d33558ddc372537fa85b0b)했다. 그래서 이 표는 문서에만 두지 않고, 표를 실제 emitter에 대조하는 테스트(`MatrixDocumentTests`)로 고정한다.

## 남은 것

- 모듈을 브라우저에서도 쓰려면 편집기 여러 파일 UX와 메모리 파일 시스템이 먼저 필요하다(이번 범위 아님, 현재는 `HK230_IMPORT`로 정직하게 거부).
- 포인터·구조체 비교·구조체 인자/반환은 언어 자체에 아직 없으므로 타깃 격차가 아니라 공통 미구현이다.
- `bounded` 셀의 거부 메시지 일부는 전용 코드가 아니라 카탈로그 기본값 `HK100_COMPILE`로 떨어진다(예: ASCII 텍스트 제한). 코드 추가는 `compiler/diagnostics.py` 소유자의 후속 작업이다.
