# 타깃 간 기능 일치 (Linux · Kernel · Ring3 · Browser) — M2-UX22

같은 HTML형 언어 하나를 네 가지 산출물로 컴파일한다. 이 문서는 **각 타깃이 실제로 무엇을 받아들이고, 무엇을 어떤 코드로 거부하는지**를 한 장에 적는다. 표의 정본은 `compiler/target_matrix.py`의 `FEATURE_SUPPORT` 하나이며(기능 24개 × 타깃 4개, 거부 코드 `REFUSALS`·경계 코드 `BOUNDED_CODES`도 같은 모듈), 이 문서는 그 표를 그대로 옮기고 `tests/test_target_parity.py`가 모든 셀을 실제 컴파일러로 다시 확인한다. `compiler.diagnostics.capabilities()`도 이 표를 `target_support`로 그대로 내보내므로, `htmlk_check.py --describe --json`·`--brief`·`site/htmlk-language.json`·`site/llms.txt`와 이 문서가 같은 정본을 본다.

| 타깃 | 부르는 이름 | 진입점 · ABI | 산출물 |
| --- | --- | --- | --- |
| Linux | `target="linux"` | `int main(void)`, stdout | x86-64 ELF (생성 C 또는 N2 직접 기계어) |
| Kernel | `target="kernel"` | `kernel_main(void)`, 포트 I/O (0xe9, COM1) | freestanding 오브젝트 / Limine ISO (생성 C 또는 N4 직접 기계어) |
| Ring3 | `target="user"` | `htmlk_user_main`, 레지스터 전용 `int 0x80` | HKEX 이미지 (생성 C/tcc 또는 N3 직접 기계어) |
| Browser | `/live/` 페이지 | 위 Ring3와 **같은** 정본 Python 프런트 엔드 + `site/live/x86.mjs` | 브라우저 메모리 안의 HKEX, v86 게스트에서 실행 |

Browser 타깃은 별도의 언어 구현이 아니다. Pyodide가 `compiler/`의 정본 바이트를 그대로 실행하고, 그 프런트 엔드가 내보낸 타입 IR을 `site/live/x86.mjs`가 기계어로 낮춘다. 그래서 "브라우저에서 되는가"는 곧 "그 IR 스키마와 기계어 백엔드가 그 기능을 표현하는가"이다.

## 기능 × 타깃 매트릭스

표기: `full` = 추가 제약 없이 컴파일·실행, `bounded` = 컴파일되지만 타깃이 정한 경계(보고 예산·ASCII 텍스트·편집기 입력 크기) 때문에 일부 프로그램이 거부됨, `none` = 이름 붙은 진단 코드로 거부(조용한 축소 없음), `ring3` = Ring3 종료 상태가 있는 타깃에서만 허용.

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
| struct_values | full | full | full | full |
| struct_equality | full | full | full | full |
| bool | full | full | full | full |
| modules | full | full | full | none |
| library_bundle | full | full | full | bounded |
| text_output | full | full | bounded | bounded |
| numeric_report | full | full | bounded | bounded |
| halt_code | full | none | ring3 | ring3 |
| input | full | none | none | none |
| read | full | none | none | none |
| bytes | full | none | none | none |
| recursion | full | none | none | none |
| diagnostics | full | full | full | full |

기능 이름은 `compiler/language.py`와 `compiler/ir.py`의 실제 문법·IR 노드에서 왔다: 정수 타입 4종과 명시 변환(`int_types`), 사칙·나머지(`arithmetic`), 비트 연산·이동(`bitwise`), `and/or/not`(`logic`), `if/else`(`branches`), `<elseif>`/`<elif>` 평면 체인(`branch_chain`), `repeat`/`for`/`while`/`break`/`continue`(`loops`), 경계 검사 배열(`arrays`), 함수(`functions`: 최대 4개 인자, Linux는 6개, `returns="void"`·`<call>`), 값 구조체(`structs`), 구조체 값 전체(`struct_values`), 구조체 동등 비교(`struct_equality`), 조건 타입 `bool`(`bool`), 파일 모듈(`modules`), `htmlk bundle --library` 합성(`library_bundle`), 텍스트 보고(`text_output`), 숫자 보고(`numeric_report`), 종료 코드(`halt_code`), 프로세스 입력(`input`), 텍스트 입력(`read`), 고정 길이 바이트 버퍼(`bytes`), `HK` 진단(`diagnostics`).

## 타깃별 경계와 근거

### 공통

- 문법·타입 검사·`HK` 진단 카탈로그는 네 타깃이 **같은 모듈**을 쓴다. 같은 잘못된 소스는 타깃과 무관하게 같은 코드를 낸다(예: 알 수 없는 태그 → `HK101_TAG`). `diagnostics.check(..., target=...)`는 진단을 타깃별로 다시 쓰지 않고, 타깃 제약만 코드로 추가한다.
- 값 구조체의 **필드**도 **값 전체**도 네 타깃이 모두 옮긴다(M2-UX28). 값 전체는 구조체를 반환하는 함수(`returns="Point"`), `<let type="Point" value="..."/>`, `<set name="a" value="b"/>`, `<set name="pts[i]" value="b"/>`, `<set name="r.tl" value="p"/>` 같은 통째 복사, `params="p:Point"` 인자, 그리고 `==`/`!=` 피연산자다. 정본 프런트 엔드는 이 형태들을 하나의 **슬롯 블록**(필드 하나당 8바이트)으로 내리고, 타입 IR은 그 블록을 가리키는 표현 노드로, 직접 기계어 백엔드와 브라우저는 `R11`이 가리키는 호출자 블록에 슬롯을 복사하는 하나의 사설 집계 규약으로 옮긴다. 그래서 스칼라로 낮추거나 추측한 ABI를 쓰지 않으며, 네 타깃의 출력이 같다(`struct_values` 행, `tests/test_struct_value_backends.py`).
- 값 구조체의 필드 타입은 다른 선언된 구조체일 수 있다(M2-UX24). 중첩은 문서 패스에서 정수 필드 하나당 8바이트 슬롯 하나로 **한 번만 펼쳐지고**, 슬롯 이름은 점으로 이어진 경로(`tl.x`)다. 그래서 `r.tl.x`는 평면 필드와 똑같은 비용이고, C·IR·직접 기계어·브라우저 네 경로가 같은 슬롯 표를 읽는다. 구조체 하나는 펼친 뒤 8슬롯, 중첩 깊이 4단계까지이며, 중첩된 **값 전체**(`r.tl`)는 그 멤버의 잎 슬롯들이 연속한 한 구간이므로 읽기·쓰기·인자·반환·비교가 모두 같은 슬롯 복사로 옮겨진다.
- 값 구조체는 여덟 바이트 슬롯 하나에 필드 하나를 두는 **한 가지 레이아웃**을 쓴다. 생성 C는 `struct htmlk_struct_X { uint64_t htmlk_f_a; ... }`를 내고, N2/N3/N4 직접 기계어 백엔드와 브라우저 `x86.mjs`도 같은 슬롯을 같은 부호 확장 규칙으로 읽고 쓴다. 그래서 `structs`는 모든 타깃에서 `full`이고, M2-UX22 이전에 브라우저 IR 스키마와 `x86.mjs`가 구조체를 거부하던 격차는 닫혔다.
- `bool`(M2-UX27)은 정수 네 종류와 나란히 선언되는 조건 타입이다. `type="bool"`, `returns="bool"`, `params="p:bool"`, `<field type="bool">`, `true`/`false`, `<set>`, `test=`/`and`/`or`/`not`, 두 플래그의 `==`/`!=` 비교까지 생성 C·타입 IR·직접 기계어·브라우저가 **같은 8바이트 슬롯(1/0)** 으로 옮기므로 네 타깃 모두 `full`이다. `compiler/native_x86.py`에는 변경이 필요 없었고, 브라우저 `site/live/x86.mjs`는 IR의 `kind:"bool"` 타입 참조를 받아들이기만 하면 됐다. bool은 숫자가 아니므로 `print value="flag"`, 산술·비트 연산, 순서 비교, `u64(flag)` 변환, bool 배열 원소 타입은 네 타깃 모두 `HK202_TYPE`으로 이름 붙여 거부한다 — 그 거부는 별도 `none` 행이 아니라 이 문단과 `tests/test_bool_type.py`가 기록한다.
- 구조체 동등 비교(M2-UX26)는 `==`/`!=` 두 값이 같은 선언 구조체 타입일 때만 정의된다. 생성 C는 구조체마다 `static inline` 헬퍼 하나로 슬롯을 비교하고 피연산자를 한 번만 평가하므로, 구조체 변수·구조체 배열 원소(경계 검사 1회)·중첩 멤버 전체(`r.tl`)·구조체를 반환하는 호출이 모두 비교 대상이다. 타입 IR은 같은 비교를 **슬롯별 비교의 논리곱**(`!=`는 논리합)으로 내리므로 새 IR 노드도, 집계 ABI도, 기계어 백엔드 수정도 없다. 그래서 `struct_equality`는 네 타깃 모두 `full`이지만, IR이 슬롯 단위로 주소를 잡을 수 있는 형태는 **구조체 변수 둘**뿐이다. M2-UX28부터는 구조체 배열 원소·호출 결과·중첩 멤버 전체도 같은 슬롯별 비교로 내려가므로 네 타깃이 모두 받는다(`tests/test_struct_equality.py`).
- `<elseif>`/`<elif>`는 중첩 `<else><if>`와 같은 트리로 내려가므로 어떤 타깃도 추가 비용이나 추가 노드를 요구하지 않는다(`branch_chain` = `full`). `<switch expr="...">`/`<case value="...">`/`<default>`(M2-UX21)도 파서가 읽는 순간 같은 `<if>/<else>` 트리로 내려가므로 네 타깃 모두 `full`이다 — 브라우저 IR 스키마와 `x86.mjs`에는 새 노드가 생기지 않는다. 구조체 매개변수와 구조체 배열도 M2-UX28부터 브라우저 IR 스키마와 `site/live/x86.mjs`가 받는다(원소 필드 읽기/쓰기·값 전체 복사 포함). `structs` 행은 값 구조체 선언·필드 읽기/쓰기만 뜻하므로 그대로 `full`이고, 값 전체는 `struct_values` 행이 따로 기록한다.

### Linux · Kernel

- 두 타깃에는 Ring3 권한 경계가 없으므로 보고 횟수·텍스트 문자 제한이 없다. 다만 64회 루프 상한, 20,000-step 정적 작업 한도(`MAX_RUNTIME_STEPS`), 16384바이트 정적 출력 한도(`MAX_OUTPUT_BYTES`)는 2026-12-31부터 Linux와 timed Ring3에서 해제된다: Linux에서는 `<while test="...">`의 `max=`가 선택이며, `<repeat>`·`<for>`·`<while max>`는 최대 2,147,483,647회까지 허용되고, `<print>`가 든 루프나 무한 `<while>`도 컴파일되어 실행되는 만큼 stdout에 출력한다(`examples/primes-list.html`). Kernel은 기존처럼 `max=` 필수, 64회 상한, 20,000-step 예산, 정적 출력 한도를 그대로 강제한다. Ring3는 아래 'Ring3 HKEX · Browser' 절처럼 x2APIC CPU 시간 한도 아래에서 같은 세 한도가 해제되고, timed가 아닌 `--user-untimed-bounded` 이미지와 Browser `/live/`만 기존 한도를 다시 적용한다.
- `<input name="n" type="u32|u64|i32|i64|bool"/>`는 stdin에서 공백으로 구분된 정수 토큰 하나를 읽고, `arg="k"`(1 이상의 양의 10진 리터럴)를 주면 `argv[k]`에서 읽는다. Linux에서만 `full`이며 Kernel·Ring3·Browser는 `HK211_TARGET`으로 이름 붙여 거부한다. 문법·범위 오류는 생성 C와 N2 직접 백엔드 모두 같은 stderr 표식(`HTMLK_INPUT_ERROR: EOF|MISSING_ARG|INVALID_TOKEN|OUT_OF_RANGE`)과 종료 코드 67을 낸다. `bool`은 `0` 또는 `1`을 읽는다. 선택 `ok="flag"`(먼저 선언된 `bool` 변수)를 주면 성공 시 토큰 값을 저장하고 `flag=true`, 실패 시 종료 67·stderr 없이 값을 `0`(`bool`은 `false`)으로, `flag=false`로 두고 계속 실행한다(미선언·비`bool` 대상은 `HK202_TYPE`, 비Linux 타깃은 `HK211_TARGET`; `examples/input-ok-flag.html`, `tests/test_input_ok.py`).
- `<let name="s" type="bytes" length="N"/>`는 Linux 전용 고정 길이 스택 바이트 버퍼다(`N`은 1..65536의 10진 리터럴, 프로그램당 최대 65,536개(2026-12-31 이전 16개), 선언 시 0으로 초기화). `value=` 대신 `<let name="s" type="bytes" length="N" text="..."/>`로 UTF-8 리터럴을 초기화할 수 있으며, 지원 이스케이프는 `\n`, `\t`, `\\`, `\"` 네 가지뿐이다(그 밖의 이스케이프·끝의 홑 `\`·`value=`와 `text=` 동시 지정은 컴파일 오류). 용량 검사는 문자 수가 아니라 **인코딩된 UTF-8 바이트 수**로 하며(`"가"`=3바이트, `"합계: "`=8바이트), 초과하면 `HK301_BOUNDS`, 채우지 않은 꼬리는 0으로 남는다. `text="..."`에 선택 `count="n"`을 쓰면 먼저 선언한 `u64` 변수 `n`에 리터럴의 **인코딩된 UTF-8 바이트 수**(`""`=0, `"a\nb"`=3, `"합계: "`=8)를 저장한다(`<read count="n"/>`와 같은 대상 규칙: 선언 전·비`u64`·잘못된 식별자·버퍼 자신의 이름은 `HK202_TYPE`, `text=` 없는 `count=`·비`bytes` `<let>`의 `count=`는 `HK102_ATTRS`, 비Linux 타깃은 `HK211_TARGET`). `s[i]`는 부호 없는 바이트 0..255를 `u64`로 읽고, `<store name="s" index="i" value="v"/>`는 런타임 `u64` 값·식의 하위 8비트(`v mod 256`)를 저장하며, `<print value="s" length="n"/>`는 `n`(0..N)바이트를 그대로 stdout에 쓰고 기본으로 뒤에 LF를 붙인다(`newline="false"`면 생략). 선택 `offset="k"`는 `s[k .. k+n)` 구간을 쓰며 `k`는 `length`와 같은 `u32`/`u64` 값 또는 비음수 리터럴이고 `k + n <= N`이다(상수 초과는 컴파일 시 `HK301_BOUNDS`, 런타임 초과는 종료 66·`HTMLK_ARRAY_BOUNDS`; `length=` 없는 `offset=`이나 텍스트 `<print>`의 `offset=`는 `HK102_ATTRS`). `offset=`을 생략하면 기존과 바이트 단위로 같은 출력을 낸다. `<store>`의 `value=`가 리터럴 상수이면 0..255만 허용하고 256·-1 같은 값은 컴파일 시 거부한다(런타임 값만 하위 8비트를 유지). 인덱스가 N 이상이거나(`i32`/`i64`처럼 부호 있는 런타임 값이 음수인 경우도 포함) 길이가 N을 넘으면 생성 C와 N2 직접 백엔드 모두 stderr에 `HTMLK_ARRAY_BOUNDS\n`을 쓰고 종료 코드 66으로 끝난다(리터럴 범위 초과는 컴파일 시 거부). Kernel·Ring3·Browser는 bytes 버퍼·`text=` 리터럴·bytes 출력을 `HK211_TARGET`으로 이름 붙여 거부한다(`examples/bytes-buffer.html`, `examples/korean-label.html`).
- Linux 전용 숫자 배열 확장(1단계): `<main>`(또는 문장이 바로 오는 짧은 `<program>` 암시적 진입점)의 **최상위 숫자 `<array>`**는 Linux에서 **1..134,217,728개 원소**, 프로그램당 **최대 65,536개 선언**을 허용하되 최상위 배열 전체가 **1 GiB 정적 예산**(원소당 8바이트) 안에 들어가야 한다(2026-12-31 이전 65,536개·64개 선언)(길이·`bytes` 길이·`max_depth`의 10진 리터럴은 앞자리 0을 허용하고 값으로 판정한다). 64개를 넘는 배열은 생성 C에서는 `static` 지역 배열, N2 직접 ELF에서는 기존 64 KiB I/O 버퍼 뒤의 RW `.bss` `PT_LOAD`(`p_filesz=0`)에 놓여 스택과 실행 파일 크기가 늘지 않는다. 함수·중첩 블록·구조체 원소 배열은 스택에 남으므로 **1..65,536개**이며 아래의 2 MiB 정적 프레임 경로 검사를 받고(2026-12-31 이전 1..64개), Kernel·Ring3는 길이 64·선언 16·참조 매개변수 거부를 그대로 유지한다(`HK301_BOUNDS`, `HK211_TARGET`). Linux 함수는 `params="a:u64[]"`(또는 `u32[]`·`i32[]`·`i64[]`)로 숫자 배열을 **참조로** 받아 호출자의 배열을 제로카피로 변경하고, 호출자 용량이 함께 전달되어 함수 안의 모든 읽기·`<store>`가 호출자와 같은 경계 검사(위반 시 종료 66·`HTMLK_ARRAY_BOUNDS`)를 받는다. 중첩 전달(`outer(a) -> inner(a)`)과 서로 다른 용량의 호출자 배열이 같은 함수에서 동작하며 생성 C와 N2 출력은 바이트 단위로 같다. 증거: `examples/sort-input.html`(stdin N=50000 힙소트), `tests/test_large_arrays_ref.py`. 배열·구조체 배열·`bytes` 인덱스는 `u32`/`u64`뿐 아니라 `i32`/`i64`와 정수 리터럴을 받으며(PR #314), 상수 범위 초과는 컴파일 오류이고 런타임 부호 있는 값이 음수이거나 길이 이상이면 생성 C와 N2 모두 종료 66 · `HTMLK_ARRAY_BOUNDS`다.
- 함수 매개변수 상한과 호출 문: Linux `<function>`은 최대 **6개** 매개변수(System V 정수 인자 레지스터 `rdi, rsi, rdx, rcx, r8, r9`)를 받고, Kernel·Ring3는 기존 **4개** 한도를 유지한다(초과 시 `function parameters exceed limit of 6` / `... of 4`, `HK301_BOUNDS`). `returns="void"` 함수는 값을 반환하지 않고 `<call value="fn(a, b)"/>` 문으로만 호출하며, 스칼라 반환 함수도 `<call>`로 값을 버릴 수 있고 구조체 반환 호출은 `<let name="p" type="StructName" value="make(...)"/>`로 바인딩해야 한다(`HK202_TYPE`). `returns="void"` 함수는 값 없는 `<return/>`으로 조기 반환할 수 있으며 생성 C·N2 직접 백엔드·브라우저 `x86.mjs`가 모두 받는다. `returns="void"` 안의 `<return value="..."/>`와 값을 반환하는 함수의 `<return/>`은 모두 `HK202_TYPE`으로 거부된다(PR #314, `tests/test_dx_features.py`).
- `<read into="buf" count="n" mode="line|word|bytes" eof="done"/>`는 Linux 전용 텍스트·원시 바이트 입력이다. `into=`는 먼저 선언된 `bytes` 버퍼, `count=`는 먼저 선언된 `u64` 변수, `mode="line"`은 한 줄(끝의 LF 또는 CRLF 제거, 빈 줄은 `count=0`의 정상 성공), `mode="word"`는 ASCII 공백(`0x20`, `0x09..0x0D`)을 건너뛰고 공백 없는 단어 하나를 읽고, `mode="bytes"`는 `want=`(먼저 선언된 `u64`, 생략 시 버퍼 용량)까지 원시 stdin 바이트를 변형 없이(`0x00`, LF, CR, `0x80..0xFF` 포함) 복사한다(`want > cap`은 stdin을 소비하지 않고 `OUT_OF_RANGE`, `want=0`은 `count=0,eof=false`, EOF 전 부분 읽기는 `count<want,eof=false` 뒤 다음 read가 EOF). 선택 `eof=`는 먼저 선언된 `bool` 변수로, 내용 바이트 전에 EOF를 만나면 `done=true`, `count=0`으로 계속하고 그 밖에는 `done=false`가 된다. `mode="line"`은 선택 `truncated=`(먼저 선언된 `bool`)로 용량 초과 줄을 실패 대신 `cap`에서 자르고 `truncated=true`로 표시한 뒤 줄 끝(LF/CRLF/EOF)까지 버려 다음 read가 다음 줄에서 시작하게 한다(정확히 `cap`인 줄은 잘림 아님, 속성이 없으면 기존처럼 `OUT_OF_RANGE` exit 67). `eof=`가 없으면 시작 EOF는 stderr `HTMLK_INPUT_ERROR: EOF\n`과 종료 코드 67, 버퍼 용량을 넘는 입력은 `HTMLK_INPUT_ERROR: OUT_OF_RANGE\n`과 종료 코드 67로 끝난다. `mode=`/`eof=` 대신 `arg="k"`(1..2147483647의 양의 10진 리터럴, `<input arg="k"/>`와 같은 규칙)를 주면 `argv[k]`의 원시 바이트(끝 NUL 제외)를 버퍼에 복사하고 그 길이를 `count=`에 저장하며, `argv[k]`가 없으면 `HTMLK_INPUT_ERROR: MISSING_ARG\n`, 버퍼 용량보다 길면 `HTMLK_INPUT_ERROR: OUT_OF_RANGE\n`과 종료 코드 67로 끝나고 `arg=`는 `mode=`/`eof=`/`want=`/`truncated=`와 함께 쓸 수 없다(지역 `bytes` 버퍼와 `bytes` 참조 매개변수 모두 동일). 생성 C와 N2 직접 백엔드가 바이트 단위로 같다. Kernel·Ring3·Browser는 `HK211_TARGET`으로 이름 붙여 거부한다(`examples/read-arg-upper.html`, `examples/read-line-words-upper.html`, `examples/read-lines-count.html`).
- 모든 `<print>` 형태는 기본으로 뒤에 LF를 붙인다(`newline="true"`): 숫자 `<print value="expr"/>`, 텍스트 본문 `<print>hello</print>`, 원시 바이트 `<print value="s" length="n"/>` 모두 같다. `newline="false"`는 Linux·Kernel에서 LF를 생략하며(`<print newline="false">words: </print><print value="words"/>`, `<print value="buf" length="n" newline="false"/>`), `newline=` 값은 `"true"`/`"false"`만 허용한다(다른 값은 `HK102_ATTRS`). Ring3·Browser는 줄 단위 보고 syscall 때문에 `newline="false"`를 `HK211_TARGET`으로 거부한다. `<print>`에는 `text=` 속성이 없다: `<print text="..."/>`는 `<print>...</print>`(또는 `<print newline="false">...</print>`)를 쓰라는 힌트와 함께 `HK102_ATTRS`로 거부한다. Linux·Kernel에서 `<print>` 본문의 UTF-8 텍스트는 UTF-8 바이트 그대로 출력되고(`examples/korean-label.html`), Ring3·Browser의 인쇄 가능 ASCII 제한(95바이트 이하)은 그대로 유지된다.
- Linux 전용 `<print stream="stdout|stderr">`(기본 `"stdout"`): 텍스트·숫자·원시 바이트 `<print>` 모두에 쓸 수 있다. `stream="stderr"`는 버퍼의 stdout을 먼저 flush한 뒤 그 출력을 stderr(fd 2)로 보내므로, 생성 C(`fflush(stdout)` 후 `stderr` 쓰기)와 N2 직접 백엔드(fd 2 `write`)의 stdout/stderr 바이트 순서가 같다. `stream="stdout"`은 기본값이라 모든 타깃에서 허용되고, Kernel·Ring3·Browser는 `stream="stderr"`를 `HK211_TARGET`으로 거부한다.
- Linux 전용 경계식 재귀(3단계): Linux에서만 `<function>`이 직접·상호 재귀할 수 있고, 호출 그래프에 사이클이 있는 함수는 모두 깊이 제한을 받는다. Kernel·Ring3·Browser는 사이클을 기존의 `recursive function calls` 오류로, `max_depth=` 속성을 `HK211_TARGET`으로 거부한다. 링크 예산은 **4 MiB(4,194,304바이트)** 이고 생성 C와 N2 직접 백엔드가 같은 보수적 `frame_size` 추정치를 공유한다(호출 오버헤드 64바이트 + 스칼라/bool/`<input>` 매개변수·지역 변수 8바이트, `bytes`/배열 참조 매개변수 16바이트, 구조체는 필드 슬롯당 8바이트, 지역 `bytes`는 `8*ceil(length/8)`, 지역 배열은 `8*slots*length`, 상한 있는 루프 8바이트·`<for>`는 인덱스 슬롯까지 16바이트, 구조체 반환 함수의 반환 슬롯 8바이트, 구조체 반환 호출 사이트마다 필드 슬롯당 8바이트(숨은 지역 변수로 내려가는 중첩 호출은 2배), 16배수로 올림). 한 호출 스택에 함께 겹칠 수 있는 재귀 함수(상호 도달 또는 헬퍼를 거쳐 서로 호출)는 하나의 재귀 그룹을 이루고 그룹에서 가장 큰 `frame_size`를 무게로 공유한다. 속성를 생략하면 `max_depth = min(16384, 4194304 // weight)`이고, `max_depth="N"`을 명시하면(앞자리 0 허용) 컴파일 시 `N * weight <= 4194304`를 검사해 초과하면 4 MiB 예산·프레임 크기·요청한 `max_depth`·최대 허용 깊이를 이름으로 적은 컴파일 오류를 낸다. 런타임에는 두 백엔드 모두 공유 깊이 카운터(생성 C는 `static uint64_t`, N2는 `.bss` 쿼드워드)를 진입 시 증가·자기 `max_depth`와 비교·반환 시 감소시키며(공유 카운터라 상호 재귀와 체인도 제한), 초과하면 먼저 버퍼의 stdout을 비우고 stderr에 `HTMLK_STACK_OVERFLOW\n`을 쓰고 종료 코드 **68**로 끝난다 — 생성 C와 N2 출력이 바이트 단위로 같다(`examples/recursion-fib.html`, `tests/test_recursion.py`). 함수 인자·연산자 피연산자·배열 인덱스·`<store>` 인덱스와 값은 두 백엔드 모두 왼쪽에서 오른쪽으로 평가하며, `bytes`/배열 참조 매개변수를 가진 함수 호출이 식에 있으면 생성 C도 순서를 강제하는 임시 식을 사용해 N2와 관찰 가능한 순서가 같다. 생성 C는 `<input>`·`<read>` 대기 전에 stdout을 비우며, `/dev/full`처럼 stdout 쓰기가 실패하면 두 백엔드 모두 종료 코드 1로 끝난다.
- `halt_code`는 Kernel에서만 종료 상태 채널이 없어 `none`이며 `HK211_TARGET`으로 이름 붙여 거부한다. Linux에서는 선택 `<halt code="N"/>`(N은 0..255 십진 리터럴)을 받아 생성 C와 N2 모두 버퍼의 stdout을 flush한 뒤 종료 코드 N으로 끝나며(stdout 쓰기 실패 시 기존 일반 종료와 같이 1), 오류 표식과 버퍼 flush 순서가 바이트 단위로 같다. Linux 전용으로 블록(`<if>`/`<else>`/`<while>`/`<repeat>`/`<for>`/`<switch>` case)과 `<function>` 안의 조기 `<halt>`도 허용하고, 비리터럴 `code="expr"`은 정본 u64 식으로 평가해 하위 8비트(`v mod 256`)를 종료 코드로 쓴다(상수 리터럴 식이 0..255 밖이면 컴파일 오류). 기존 최상위 최종 `<halt/>`/`<halt code="N"/>`만 쓰는 프로그램의 생성 C·N2 바이너리는 바이트 동일하며, Ring3·Browser·Kernel은 기존 최상위 리터럴 규칙과 거부 메시지를 유지한다. Kernel 루트 대신 `<program><main>`을 주면 역시 컴파일 오류다.
- Linux 일반 목적 한도(소유자 결정 2026-12-31, [DECISIONS.md](DECISIONS.md)): Linux 타깃은 일반 프로세스이므로 Kernel·Ring3의 작은 개수 한도를 적용하지 않는다. Kernel·Ring3·Browser는 아래 왼쪽 값을 그대로 유지한다. 각 상한 초과는 위치가 붙은 `HK301_BOUNDS`(또는 해당 구문 자체의 코드)다. 정본 값은 `python3 scripts/htmlk_check.py --describe --json`의 `limits`이며 전체 표는 [M2_SYNTAX_BOUNDARY.md](M2_SYNTAX_BOUNDARY.md#limits)에 있다.

  | 한도 | Kernel · Ring3 · Browser | Linux 이전 | Linux 현재 |
  | --- | --- | --- | --- |
  | 소스 크기 | 128 KiB | 128 KiB | 8 MiB |
  | 요소(노드) 수 | 1,024 | 1,024 | 1,000,000 |
  | 요소 중첩 | 16 | 16 | 64 |
  | `<print>` 텍스트 | 4,096 B | 4,096 B | 1 MiB |
  | 루프 반복 · 정적 출력 · 정적 작업 | 64 · 16 KiB · 20,000 (timed Ring3는 2026-12-31부터 해제, 위 Ring3 절) | 2,147,483,647 · 해제 · 해제 | 2,147,483,647 · 해제 · 해제 |
  | 배열 선언 | 16 | 64 | 65,536 |
  | 최상위 배열 길이 | 64 | 65,536 | 134,217,728 (전체 1 GiB 정적) |
  | 함수·중첩 블록 배열 길이 | 64 | 64 | 65,536 (스택) |
  | `bytes` 버퍼 수 | — | 16 | 65,536 |
  | 구조체 정의 · 슬롯 · 중첩 | 16 · 8 · 4 | 16 · 8 · 4 | 65,536 · 4,096 · 32 |
  | `<switch>` case | 64 | 64 | 4,096 |
  | 함수 수 · 비재귀 호출 깊이 | 32 · 8 | 32 · 8 | 65,536 · 4,096 |
  | 정적 프레임 경로(비재귀) | — | — | 2 MiB |
  | 재귀 스택 예산 | 재귀 거부 | 4 MiB | 4 MiB (프레임 하나가 4 MiB를 넘는 재귀 함수는 거부) |
  | 모듈 파일 · 깊이 · 경로 | 256 · 32 · 1,024 B (이전 16 · 4 · 200 B) | 16 · 4 · 200 B | 256 · 32 · 1,024 B |
  | 식 바이트 · 식 노드 | 256 · 64 | 256 · 64 | 256 · 64 (변경 없음) |

  증거: `tests/test_linux_general_limits.py`(상한 경계 수용·초과 거부, 큰 정적 배열과 깊은 체인의 생성 C·N2 출력 일치).
- 프레임버퍼 콘솔(`--video-console`)은 Kernel 전용 빌드 플래그이고 언어 기능이 아니므로 이 표에 넣지 않았다.

### Ring3 HKEX · Browser

두 타깃은 같은 `target="user"` 프런트 엔드를 지나지만, 소유자 결정(2026-12-31, [DECISIONS.md](DECISIONS.md))에 따라 실행 시간 경계가 다르다.

- **Ring3(기본, timed):** `build_boot.py --user-app-html` 이미지는 `--user-untimed-bounded`를 명시하지 않는 한 x2APIC 사용자 타이머(`--user-fault-recover --user-timeout`)를 켠다. 그래서 컴파일러는 `target="user"`에서 64회 루프 상한·20,000-step 작업 한도·16 KiB 정적 출력 한도·8회 보고 한도를 적용하지 않는다(`<while>`의 `max=` 선택, 루프 최대 2,147,483,647회, 보고는 개수 제한 없이 스트리밍). 폭주 프로그램은 커널의 4-tick 타이머 한도가 끝내고 커널은 살아남는다(`scripts/test_m5_ring3_timed_runtime.py`). 배열·구조체·함수 개수와 4 KiB 코드·스택 페이지 같은 구조 한도는 그대로다.
- **Browser `/live/`(v86, x2APIC 없음)와 `--user-untimed-bounded` 이미지:** 사용자 타이머가 없으므로 `numeric_types.check_untimed_user`가 기존 bounded 프로필(`max=` 필수, 64회, 20,000-step, 16 KiB, 보고 최대 8회)을 다시 적용하고, untimed 커널은 8회 보고 상한을 독립적으로 지킨다. 브라우저 타이머 대체 수단이 생기기 전까지 유지한다.

- `text_output`·`numeric_report` = `bounded`: 텍스트는 인쇄 가능 ASCII 95바이트 이하, 보고는 Browser에서만 최대 8회(Ring3는 타이머 아래 스트리밍), 마지막 최상위 보고 뒤에 `<halt/>`가 필요하다. Browser의 보고 예산 초과와 마지막 보고 계약 위반은 `HK210_USER_TARGET`, 인쇄 가능 ASCII·95바이트 제한을 넘는 텍스트 보고는 `HK214_USER_TEXT`로 이름 붙여 거부한다(생성 C와 타입 IR 두 프런트 절반이 같은 메시지·힌트를 낸다). 이 경계는 커널이 지키는 실제 권한 경계(timed Ring3는 CPU 시간 한도, untimed 이미지는 syscall 예산)이지 언어의 축소가 아니다. `newline="false"`는 이 줄 단위 보고와 맞지 않으므로 `HK211_TARGET`으로 이름 붙여 거부하고, 텍스트 보고는 줄 끝 LF를 포함한 인쇄 가능 ASCII만 받는다.
- `halt_code` = `ring3`: `<halt code="0..255">`는 Ring3 커널이 `M5_RUN_EXIT_CODE`로 보고한다. Browser 타깃도 같은 IR의 `halt.code`를 그대로 HKEX 종료 syscall로 낮춘다. Linux는 같은 문법을 프로세스 종료 코드로 받는다(`halt_code` linux = `full`). 중첩·조기 `<halt>`와 런타임 `code="u64 식"`(하위 8비트)는 Linux에만 있으며 Ring3·Browser·Kernel은 각각 HK101_TAG/HK211_TARGET으로 거부한다.
- `modules` = `none`(browser만): `<import>`는 **파싱 전 파일 해석 단계**다. 편집기는 파일이 하나뿐인 메모리 문서를 컴파일하므로 해석할 파일 시스템이 없고, `HK230_IMPORT`로 선언 자체를 거부한다. Linux/Kernel/Ring3는 `htmlk check/build`가 실제 경로 기준으로 모듈을 먼저 합성한 뒤 한 번만 파싱한다. 공용 표준 라이브러리는 `examples/stdlib/`의 `bits.html`(u64 워드 비트 연산)과 `numeric.html`(클램프·정수 유틸)이고, 데모는 `<import>`를 쓰는 `prime-flags.html`과 번들을 쓰는 `library-app.html`이다 — 같은 디렉터리 트리 안의 프로그램은 `<import>`로, 트리 밖 프로그램과 브라우저는 아래 `library_bundle`로 쓴다.
- `library_bundle` = `bounded`(browser만): `htmlk bundle <app> --library <lib>`는 앱과 라이브러리 조각을 **하나의 자기완결 문서**로 다시 써서 컴파일하므로, 파일 시스템이 없는 곳에서도 재사용 함수를 쓸 수 있는 유일한 경로다 — Linux·Kernel·Ring3는 물론 브라우저 워크벤치까지 같은 함수를 받는다. 브라우저 쪽 경계는 언어나 해석 단계가 아니라 **입력 크기**다: `/live/` 편집기는 `site/live/editor.mjs`의 `SOURCE_LIMIT`(4096 UTF-8 바이트, `site/live/compiler-worker.mjs`가 같은 수를 강제) 한 문서만 받으므로, 그보다 큰 번들은 그 페이지에서 거부된다. 라이브러리가 그 예산을 차지하므로 브라우저용으로는 필요한 조각만 묶는다. `bundle`은 라이브러리 안의 `<import>`를 `HK230_IMPORT`로 거부한다 — 한 파일로 합치는 경로와 파일 해석 경로는 겹치지 않는다.

## 브라우저 배포물 자체의 일치

- `scripts/build_public_browser_compiler.py`의 `COMPILER_FILES`와 `site/live/compiler-worker.mjs`의 `FILES`는 **같은 목록**이어야 한다. `compiler.diagnostics`가 `compiler.modules`와 `compiler.target_matrix`(PR-M2b)를 import하므로 둘 중 하나라도 빠진 번들은 import 자체가 실패하고, 매니페스트 파일 수 검사도 어긋나 `/live/` 페이지가 "지원하지 않는 컴파일러 소스 명세"로 멈춘다(2026-12-13에 실제로 이 상태였다). 회귀 방지: `tests/test_target_parity.py`의 `BrowserBundleTests`.
- `compiler.diagnostics.capabilities()["target_support"]`는 `compiler.target_matrix.target_support()`가 돌려주는 표(`targets`, `aliases`, `states`, `features`, `refusals`, `bounded_codes`)를 그대로 싣는다. `scripts/build_llms_txt.py`는 이 블록에서 타깃별 상태 개수와 `none`·`bounded` 셀의 코드를 세어 `site/llms.txt`에 3줄 요약으로 적는다.
- 브라우저 IR 스키마는 구조체를 **선언된 필드 목록과 필드 인덱스**로만 표현한다. 값 전체는 `struct:Name` 타입을 가진 자리 노드(변수·배열 원소·중첩 멤버·호출 결과)로 내려가고, 문서의 `structs` 표가 그 슬롯 이름을 정한다. 알 수 없는 필드 이름·범위 밖 인덱스·타입 불일치는 `HKX_IR`/`HKX_TYPE`으로 실패하고, 추측한 폭이나 오프셋을 내보내지 않는다.

## 자동 검증

```sh
python3 -m unittest tests.test_target_parity -v
python3 scripts/test_browser_hkex_cpu.py      # Unicorn이 있으면 브라우저 바이트를 실제 실행
```

`tests/test_target_parity.py`는 (1) 문서 표가 `compiler/target_matrix.py`의 `FEATURE_SUPPORT`와 같은지, (2) 모든 셀을 실제 프런트 엔드로 컴파일해 `full`/`bounded`/`ring3`/`none`을 확인하는지, (3) 거부 셀이 문서에 적힌 코드(`HK230_IMPORT`, `HK211_TARGET`, `HK210_USER_TARGET`)로 거부되는지, (4) 게시 번들이 정본 모듈 전체인지, (5) 구조체 프로그램이 브라우저 백엔드에서 실제 HKEX가 되는지, (6) N2/N3/N4 직접 백엔드가 같은 부분집합을 받는지(값 전체를 포함해), (7) `library_bundle` 행이 세 파일 타깃에서 실제 번들을 컴파일하고(직접 ELF로 실행해 출력까지 확인) 브라우저 셀에서는 `site/live/editor.mjs`의 `SOURCE_LIMIT`과 워커의 같은 상수, 편집기 한도 안의 번들이 IR로 내려가는지를 확인한다. 또 `capabilities()["target_support"]`가 `compiler/target_matrix.py`의 표와 같고, 게시 번들만으로 격리된 인터프리터에서 `compiler.diagnostics`를 import해 같은 표를 낼 수 있는지도 확인한다.

런타임 근거는 두 겹이다. `scripts/test_browser_hkex_cpu.py`는 브라우저가 만든 바이트를 커널과 같은 두 페이지 배치에서 Unicorn으로 실행해 `examples/user-programs/html-struct-report.html`의 보고 값(`-21`, `4294967295`, `-1`, `0`, `6`)과 텍스트를 확인한다. CI의 실제 CPL3 증명은 `scripts/test_browser_hkex_qemu.py`의 `struct` 모드가 맡아, 같은 소스의 브라우저 이미지와 GCC 이미지가 **바이트는 다르지만 게스트 출력은 같아야** 한다고 요구한다.

## 설계 근거 (외부 사례)

- **"지원"은 점수가 아니라 이름 붙은 거부다.** Lamina의 [Targets and Backends](https://lamina.sh/docs/targets)는 타깃별로 실행/조립/미검증 증거 등급을 나누고, 지원하지 않는 기능은 조용히 낮추지 않고 이름을 대어 거부한다. 이 문서도 `full`/`bounded`/`none`/`ring3`과 증거 종류를 분리해 적는다.
- **웹 타깃은 호스트와 같은 환경이 아니다.** [Emscripten portability guidelines](https://emscripten.org/docs/porting/guidelines/portability_guidelines.html)와 CPython의 [WebAssembly 플랫폼 문서](https://github.com/python/cpython/blob/main/Platforms/emscripten/README.md)는 파일 시스템·프로세스·스레드처럼 브라우저 샌드박스에 없는 기능을 명시적으로 목록화하고, 불가능한 코드와 "컴파일은 되지만 느린" 코드를 구분한다. `modules` = `none`(browser)도 같은 이유(파일 시스템 없음)에서 온 것이며, 언어의 다른 축소가 아니다.
- **손으로 관리하는 매트릭스는 반드시 낡는다.** LLVM은 [자체 타깃 기능 매트릭스를 유지보수 불가로 삭제](https://github.com/llvm/llvm-project/commit/86c4242976f7d3da52d33558ddc372537fa85b0b)했다. 그래서 이 표는 문서에만 두지 않고, 표를 실제 emitter에 대조하는 테스트(`MatrixDocumentTests`)로 고정한다.

## 남은 것

- 모듈을 브라우저에서도 쓰려면 편집기 여러 파일 UX와 메모리 파일 시스템이 먼저 필요하다(이번 범위 아님, 현재는 `HK230_IMPORT`로 정직하게 거부). 그때까지 브라우저는 `library_bundle` 행으로 재사용 함수를 받는다.
- 포인터와 구조체 리터럴, 구조체 필드 순서 비교는 언어 자체에 아직 없으므로 타깃 격차가 아니라 공통 미구현이다. 구조체 인자·반환·통째 복사·배열 원소·중첩 멤버·동등 비교는 M2-UX28에서 네 타깃 모두 구현되어 `struct_values`·`struct_equality` 두 행이 `full`이다.
- `bounded` 셀 거부 중 사용자 타깃 텍스트 한도와 배열 이름을 스칼라 자리(스칼라 매개변수 포함)에 넘기는 거부는 이제 전용 코드(`HK214_USER_TEXT`, `HK203_ARRAY_SCALAR`)와 `htmlk explain` 항목·힌트를 갖는다. 앞선 조사 노트(2026-12-31)가 `HK100_COMPILE` 기본값으로 적어 둔 두 곳이 바로 이 두 거부이며, 거동 변경 없이 진단 이름만 붙었다.
