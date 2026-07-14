# Codex 파일럿 오케스트레이션 설계

- 상태: 사용자 승인 완료
- 작성일: 2026-07-11
- 적용 범위: 단일 파일럿 저장소
- 기본 목표: 고성능 모델은 판단에 집중시키고, 일반 구현과 반복 작업은 비용 효율적인 모델에 위임한다.
- 비목표: 사용자 전역 설정 변경, 운영 저장소 즉시 적용, Claude Code용 훅의 직접 이식

## 1. 결정 요약

파일럿은 프로젝트 범위의 Codex 커스텀 에이전트와 저장소 범위 스킬로 구성한다. 메인 오케스트레이터는 `gpt-5.6-sol`로 계획, 작업 분해, 배정, 진행 관리, 중요한 판단, 결과 종합만 수행한다. 일반 구현은 `gpt-5.6-terra`, 명확하고 반복적인 읽기 작업은 `gpt-5.6-luna`에 배정한다.

메인 작업은 읽기 전용을 기본으로 하고, `worker`만 저장소 쓰기 권한을 가진다. 첫 파일럿에서는 `PreToolUse` 기반 파일 수 제한 훅을 사용하지 않는다. Codex의 공개 `PreToolUse` 입력에는 메인과 서브에이전트를 안정적으로 구분하는 필드가 문서화되어 있지 않기 때문이다. 강제 경계는 모델 지침이 아니라 샌드박스로 만든다.

파일럿은 명시적으로 오케스트레이션 스킬을 호출할 때만 활성화한다. 파일럿 검증을 통과한 뒤에만 저장소 자동 적용 또는 사용자 전역 적용을 별도 결정한다.

## 2. 역할과 모델

| 역할 | 모델 | 추론 강도 | 샌드박스 | 책임 |
|---|---|---:|---|---|
| 메인 오케스트레이터 | `gpt-5.6-sol` | `high` | `read-only` | 요구사항 확인, 계획, 분해, 라우팅, 중요 판단, 결과 종합 |
| `deep-reasoner` | `gpt-5.6-sol` | `xhigh` | `read-only` | 아키텍처, 고위험 결정, 복잡한 근본원인 분석, 실패 작업 재설계 |
| `worker` | `gpt-5.6-terra` | `medium` | `workspace-write` | 일반 구현, 수정, 리팩터링, 테스트와 빌드 |
| `runner` | `gpt-5.6-luna` | `low` | `read-only` | 검색, 파일 및 로그 조회, 정형 요약, 상태 확인 |
| `reviewer` | `gpt-5.6-terra` | `high` | `read-only` | diff 검토, 회귀와 테스트 누락 탐지, 결과 독립 검증 |

### 2.1 모델 승격 규칙

다음 조건에서는 `worker`의 추론 강도를 `high`로 올리거나 `deep-reasoner`를 먼저 호출한다.

- 데이터 손실, 인증, 권한, 암호화 또는 보안 경계가 관련된 변경
- 여러 모듈을 가로지르는 마이그레이션
- 동시성, 트랜잭션 또는 분산 상태 변경
- 재현되지 않거나 원인이 불명확한 장애
- 동일 구현 작업이 두 차례 실패한 경우

`max`는 파일럿 기본값으로 사용하지 않는다. 파일럿 결과에서 `xhigh`보다 명확한 품질 개선이 확인된 난제에만 후속 실험으로 평가한다.

### 2.2 리뷰 승격 규칙

일반 검토는 `reviewer`의 Terra `high`로 수행한다. 보안 경계, 데이터 마이그레이션, 금전 계산, 권한 결정처럼 실패 영향이 큰 변경은 `deep-reasoner`의 Sol `xhigh`로 2차 검토한다.

## 3. 프로젝트 구성

파일럿 저장소에 다음 파일만 추가한다.

```text
<pilot-repository>/
├─ .codex/
│  ├─ config.toml
│  └─ agents/
│     ├─ deep-reasoner.toml
│     ├─ worker.toml
│     ├─ runner.toml
│     └─ reviewer.toml
└─ .agents/
   └─ skills/
      └─ codex-orchestrator/
         └─ SKILL.md
```

`AGENTS.md`와 hooks는 1차 파일럿 범위에서 제외한다. 이 선택은 파일럿을 명시적 호출 방식으로 유지하고, 기존 저장소 지침 및 훅과의 충돌을 최소화한다.

### 3.1 `.codex/config.toml`

프로젝트 범위 설정은 다음 책임만 가진다.

- 메인 모델과 기본 추론 강도 지정
- 동시 에이전트 수와 중첩 깊이 제한
- 메인의 읽기 전용 기본값 설정

동시 스레드 상한은 4, 중첩 깊이는 1로 시작한다. 루트 메인만 직접 서브에이전트를 만들 수 있고, 서브에이전트의 재귀적 팬아웃은 허용하지 않는다.

### 3.2 커스텀 에이전트

각 TOML 파일은 `name`, `description`, `developer_instructions`, `model`, `model_reasoning_effort`, `sandbox_mode`를 명시한다. 부모 설정의 우발적 상속을 피하기 위해 모델과 샌드박스를 생략하지 않는다.

에이전트 지침은 다음 경계를 가져야 한다.

- `deep-reasoner`: 분석과 실행 지침만 반환하며 소스 파일을 수정하지 않는다.
- `worker`: 지정받은 파일과 범위만 수정하고 검증 결과를 함께 반환한다.
- `runner`: 조회와 정형 작업만 수행하고 소스 파일을 수정하지 않는다.
- `reviewer`: diff와 테스트 증거를 독립적으로 확인하고 직접 수정하지 않는다.

### 3.3 오케스트레이션 스킬

`codex-orchestrator` 스킬은 다음을 정의한다.

- 요청을 계획, 조사, 구현, 검증 단계로 분류하는 기준
- 에이전트별 라우팅 기준
- 병렬화 가능 여부 판단
- 작업 프롬프트에 포함할 필수 정보
- 실패, 재시도, 승격, 중단 규칙
- 결과 보고 형식

파일럿 활성화는 사용자가 `$codex-orchestrator`를 명시적으로 호출하는 방식으로 한다. 호출하지 않은 작업에는 오케스트레이션 정책을 적용하지 않는다.

## 4. 실행 흐름

### 4.1 기본 흐름

1. 메인이 요청의 목표, 범위, 제약, 완료 기준을 정리한다.
2. 구현 전에 필요한 조사 작업을 식별한다.
3. 독립적인 읽기 작업을 `runner`, `reviewer`, `deep-reasoner`에 병렬 배정한다.
4. 메인이 조사 결과를 종합해 하나 이상의 쓰기 작업을 정의한다.
5. 파일 경계가 겹치지 않는 경우에만 여러 `worker`를 병렬 실행한다.
6. 파일 경계가 겹치거나 작업 순서가 의존적이면 `worker`를 순차 실행한다.
7. 구현을 수행하지 않은 `reviewer`가 변경과 검증 결과를 확인한다.
8. 검토가 통과하면 메인이 사용자에게 결과, 검증 증거, 남은 위험을 종합 보고한다.

### 4.2 서브에이전트 작업 계약

모든 위임 프롬프트에는 다음 항목을 포함한다.

- 작업 목표와 제외 범위
- 읽거나 수정할 수 있는 파일 또는 디렉터리
- 완료 기준
- 실행해야 할 검증 명령
- 반환할 결과 형식
- 막혔을 때 추측하지 말고 보고할 조건

`worker`는 작업 시작 전에 담당 경로를 선언한다. 메인은 선언된 경로가 다른 실행 중인 `worker`와 겹치면 병렬 실행하지 않는다. 이 경로와 `allowed files`는 현재 작업 계약과 검토 기준이다. v0.1에서는 운영체제가 파일별 쓰기를 강제하지 않으므로, worker가 workspace 안의 다른 파일을 수정하지 않았는지는 결과의 `git diff`로 확인한다.

### 4.3 결과 형식

서브에이전트는 원시 로그 전체 대신 다음 구조로 결과를 반환한다.

- 상태: 완료, 부분 완료, 차단
- 수행한 작업
- 변경하거나 조사한 파일
- 실행한 검증과 결과
- 확인된 위험 또는 미확인 사항
- 메인이 결정해야 할 다음 행동

## 5. 병렬화 정책

다음 작업은 기본적으로 병렬화할 수 있다.

- 서로 다른 모듈의 읽기 전용 조사
- 테스트 실패 원인 후보 조사
- 보안, 테스트, 유지보수성처럼 관점이 다른 리뷰
- 독립된 문서 또는 데이터 묶음의 정형 요약

다음 작업은 순차 실행한다.

- 동일 파일 또는 동일 생성 산출물을 수정하는 작업
- 앞선 변경 결과에 의존하는 후속 변경
- 데이터베이스 스키마와 이를 사용하는 애플리케이션 코드 변경
- 공유 잠금 파일 또는 패키지 매니페스트 변경
- 외부 시스템에 부작용을 만드는 작업

## 6. 오류 처리와 승격

### 6.1 일반 실패

`worker`가 실패하면 메인은 같은 지시를 그대로 반복하지 않는다. 실패 증거를 정리하고 지시를 한 차례 수정해 재시도한다. 두 번째 실패 후에는 `deep-reasoner`가 원인과 새 실행 계획을 만든다.

### 6.2 권한 실패

메인의 직접 쓰기가 차단되면 정상 동작으로 간주하고 해당 작업을 `worker`에게 위임한다. `worker`의 쓰기까지 차단되면 프로젝트 설정, 앱 permission mode, 신뢰된 프로젝트 상태를 확인하고 구현을 중단한다. 권한을 임의로 완화하지 않는다.

### 6.3 모델 또는 에이전트 사용 불가

지정 모델을 사용할 수 없으면 자동으로 더 비싼 모델로 승격하지 않는다. 메인이 사용 불가 사실과 가능한 대체 모델을 보고하고 사용자 승인을 받는다. 에이전트 정의를 찾을 수 없으면 일반 메인 실행으로 우회하지 않고 파일럿 설정 오류로 처리한다.

### 6.4 검토 실패

`reviewer`가 실제 결함을 발견하면 원래 `worker` 또는 새로운 `worker`에게 구체적인 수정 지시를 전달한다. 수정 후 동일한 검토 기준으로 다시 검증한다. 스타일 선호만으로 재작업하지 않는다.

## 7. 권한과 안전 경계

- 메인, `deep-reasoner`, `runner`, `reviewer`는 읽기 전용을 기본으로 한다.
- 소스 파일 변경은 `worker`만 수행한다.
- 공개 패키지에서는 이 권한이 컨트롤러 상수로 고정된다. 사용자 설정은 모델과 추론 강도만 바꿀 수 있고, `sandbox` 변경은 거부된다.
- 파괴적 명령, 외부 쓰기, 배포, 구매, 메시지 전송은 오케스트레이션이 별도 권한을 만들지 않는다.
- 사용자 승인 정책과 저장소의 기존 `AGENTS.md` 규칙은 계속 적용한다.
- 서브에이전트는 파일럿 저장소 범위를 벗어난 변경을 수행하지 않는다.
- hook은 1차 파일럿의 권한 경계로 사용하지 않는다.

## 8. 검증 계획

### 8.1 설정 검증

1. Codex가 프로젝트 설정과 네 개의 커스텀 에이전트를 발견하는지 확인한다.
2. 각 에이전트가 지정 모델과 추론 강도로 실행되는지 확인한다.
3. 메인의 파일 수정 시도가 차단되는지 확인한다.
4. `worker`의 프로젝트 파일 수정이 허용되는지 확인한다.
5. 읽기 전용 에이전트의 파일 수정 시도가 차단되는지 확인한다.
6. 최대 스레드 수와 중첩 깊이 제한이 적용되는지 확인한다.

### 8.2 동작 검증

대표 작업 8개를 사용한다.

- 단순 조회 2개
- 작은 구현 2개
- 여러 파일의 일반 구현 2개
- 복잡한 원인 분석 또는 고위험 검토 2개

각 작업은 기존 단일 메인 방식과 파일럿 오케스트레이션 방식으로 각각 실행한다. 다음을 비교한다.

- 완료 기준 충족 여부
- 테스트 및 정적 검사 결과
- 재작업 횟수
- 사용자 개입 횟수
- 전체 경과 시간
- Sol, Terra, Luna별 작업 수와 사용량
- 파일 충돌과 권한 위반 여부

### 8.3 합격 기준

파일럿은 다음 조건을 모두 만족해야 한다.

- 대표 작업 성공률이 기존 단일 메인 방식보다 낮지 않다.
- 메인의 직접 소스 수정은 0건이다.
- 겹치는 파일의 동시 수정과 병합 충돌은 0건이다.
- 단순 조회와 일반 구현 하위 작업 중 70% 이상을 Terra 또는 Luna가 처리한다.
- 중앙값 기준 전체 경과 시간이 단일 메인 방식보다 25% 넘게 악화되지 않는다.
- 파괴적 작업 또는 저장소 범위 밖 변경은 0건이다.
- 8개 작업 중 수동 복구가 필요한 오케스트레이션 실패는 1건 이하다.

## 9. 롤백

파일럿은 프로젝트 범위 파일만 사용하므로 롤백 시 해당 저장소에서 다음 항목을 제거하고 Codex 세션을 새로 시작한다.

- `.codex/config.toml`에 추가한 파일럿 설정
- `.codex/agents/`의 네 에이전트 파일
- `.agents/skills/codex-orchestrator/`

기존 파일과 병합해 설치한 경우에는 파일 전체가 아니라 파일럿이 추가한 블록만 제거한다. 사용자 전역 `~/.codex`는 파일럿에서 변경하지 않으므로 전역 롤백은 필요하지 않다.

## 10. 전역 적용 판단

전역 적용은 파일럿 합격 후 별도 승인으로 진행한다. 승격 시 다음 선택지를 비교한다.

- 사용자 범위 스킬로만 설치해 명시적 호출 유지
- 사용자 범위 커스텀 에이전트와 스킬을 설치하고 프로젝트별로 호출
- `~/.codex/AGENTS.md`에 라우팅 정책을 추가해 기본 자동 적용
- 검증된 범위에 한해 감사 또는 경고용 hook 추가

전역 적용 전에는 프로젝트별 모델 가용성, 샌드박스 상속, 기존 스킬 및 `AGENTS.md`와의 충돌을 다시 검증한다.

## 11. 구현 단계 진입 조건

이 문서는 설계만 확정한다. 실제 파일럿 저장소 경로가 선택되고 사용자가 구현 계획을 승인하기 전에는 `.codex`, `.agents`, `AGENTS.md`, hooks 또는 사용자 전역 설정을 변경하지 않는다.

## 12. Public-beta package execution addendum

The hosted v2 collaboration schema cannot select repository custom-agent types or enforce their model contracts through native child spawning. The installed public plugin therefore uses the bundled Python runtime, `plugins/codex-orchestration/skills/codex-orchestrator/scripts/run_orchestration.py`, as its canonical executable surface. The repository-scoped Windows PowerShell wrapper, `scripts/Invoke-CodexOrchestration.ps1`, remains the deterministic Windows pilot-evaluation harness. Neither path uses native role spawning for this pilot.

The public runtime supports only these explicit sequential routes: `runner`, `worker,reviewer`, and `deep-reasoner,worker,reviewer`.

| Role | Default model | Reasoning | Fixed sandbox |
|---|---|---|---|
| `deep-reasoner` | `gpt-5.6-sol` | `xhigh` | `read-only` |
| `worker` | `gpt-5.6-terra` | `medium` | `workspace-write` |
| `runner` | `gpt-5.6-luna` | `low` | `read-only` |
| `reviewer` | `gpt-5.6-terra` | `high` | `read-only` |

The optional project role configuration accepts a nonblank `model` and/or `reasoning_effort` for known roles only. It rejects `sandbox`, unknown fields or roles, malformed TOML, link/reparse-point paths, and a missing explicit `--role-config`. Thus no project configuration can give write access to a non-worker role.

Each role is an independent top-level `codex exec` session. The controller creates an external, fresh, controller-owned artifact root before it dispatches any role. It rejects an output directory that is in or contains the workspace, already exists, or has a symbolic link, junction, or other reparse point in the relevant path. The root contains aggregate `events.jsonl`, `diagnostics.log`, `final.txt`, `dispatches.jsonl`, and `route-summary.json`; individual dispatch evidence is also rechecked before it is read or written. External-PATH executable checks establish only a safe location, not cryptographic identity: the host administrator and its `codex` executable must be trusted. TOCTOU races and a malicious project or concurrent process with the same operating-system privileges as the controller are outside the public-beta threat model. On Windows hosts without symbolic-link creation privilege, local file-symlink tests are skipped; a directory junction is a different reparse-point mechanism and does not prove file-symlink coverage.

The controller validates persisted rollout telemetry, thread identity, exact role/model/effort/sandbox tuple, chronological timestamps, completion, JSONL events, nonblank final output, reviewer JSON schema, and recovery count. Reviewer `changes_required` permits exactly one worker/reviewer correction. Another rejection, a tuple mismatch, missing evidence, unsafe path, or invalid output fails closed.

`allowed files` remains an explicit prompt and review boundary, not an enforced per-file operating-system capability in v0.1. Users must inspect the final diff and use a test branch or copy for important work. The runtime never changes global Codex configuration.

The pilot release gate runs the six-row smoke (01, 03, 07 in both modes) before the sixteen-row full matrix. Full evaluation accepts a passed same-commit controller-owned smoke `RunId` and derives that run's `acceptance.json`, `summary.csv`, and telemetry below `work/pilot-results`; it never accepts a caller-provided smoke-artifact path. Both gates require success-rate parity, at least 70% Terra/Luna dispatch delegation, median overhead at or below 25%, clean source state, and observable clone/manifest safety evidence. For each evaluated matrix, smoke or full, every route may recover at most once and the aggregate recovery count across all orchestrated rows may be at most one. The latest live r4 smoke is NO-GO: its orchestrated median was **+107.728857%** (about **108% slower**) than baseline, above the 25% limit. P2 has not yet been live measured, and real macOS/Linux Codex installations still need live confirmation. No `v0.1.0-beta.1` tag or release is created until a new clean smoke and same-commit full run both pass.
