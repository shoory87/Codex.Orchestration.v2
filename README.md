# Codex Orchestration

Codex Orchestration은 한 명의 Codex가 모든 일을 처리하는 대신, 작업 성격에 따라 역할을 나누어 실행하도록 돕는 Codex 플러그인입니다.

처음에는 빠른 조사 역할이 내용을 살펴보고, 파일 수정이 필요하면 `worker`가 변경합니다. 중요한 변경은 `reviewer`가 한 번 더 확인합니다. 초보자도 정해진 예시를 복사해 시작할 수 있습니다.

> 현재는 공개 베타입니다. 먼저 테스트용 또는 중요하지 않은 프로젝트에서 사용해 보세요.

## 이 도구로 할 수 있는 일

- 프로젝트 구조, 오류 원인, Git 상태를 파일 수정 없이 조사하기
- 작은 기능이나 문서를 수정하고 테스트하기
- 수정한 결과를 별도 검토 역할로 다시 확인하기
- 프로젝트별로 역할의 모델·추론 수준·권한을 바꾸기

`worker`만 파일을 수정할 수 있습니다. 나머지 역할은 기본적으로 읽기 전용입니다.

## 시작 전에 준비할 것

다음 세 가지가 필요합니다.

1. Codex CLI가 설치되어 있어야 합니다. PowerShell에서 `codex --version`이 동작하는지 확인하세요.
2. Python 3.11 이상과 Git이 있어야 합니다. `python --version`, `git --version`으로 확인할 수 있습니다.
3. 역할별 기본 모델을 사용할 수 있는 Codex 계정 권한이 있어야 합니다.

명령이 인식되지 않으면 터미널을 새로 열거나 Codex CLI 설치 상태를 먼저 확인하세요.

## 설치: 처음 한 번만 하면 됩니다

PowerShell을 열고 아래 명령을 실행합니다.

```powershell
codex plugin marketplace add shoory87/Codex.Orchestration.v2 --ref main
```

이 명령은 Codex의 configured marketplace sources에 GitHub 플러그인 목록을 추가합니다. 런타임이 전역 설정을 바꾸지 않는 것과 설치가 marketplace source를 바꾸는 것은 서로 다른 동작입니다. `--ref main`은 계속 움직이는 mutable beta reference이므로 공개 베타의 최신 변경을 받을 수 있지만 불변 릴리스 참조는 아닙니다.

그다음 Codex를 엽니다.

```powershell
codex
```

Codex 안에서 `/plugins`를 입력하고 다음을 진행하세요.

1. `Codex Orchestration v0.2` 또는 `codex-orchestration-v2`을 찾습니다.
2. **Install**을 선택합니다.
3. 설치 후에는 **새 Codex 작업**을 시작합니다.

새 작업에서 `$codex-orchestrator-v2`를 입력하면 이 플러그인의 작업 흐름을 사용할 수 있습니다. v0.2 패키지 버전은 계속 `0.2.0`이며 감독형 `orchestrated` route를 추가합니다. v0.1은 기존 `$codex-orchestrator` 호출을 유지합니다. 플러그인이 목록에 보이지 않으면 Codex를 다시 열고 `/plugins`를 확인하세요.

## 가장 안전한 첫 실행

처음에는 파일을 전혀 수정하지 않는 `runner` 역할로 시작하세요. 새 Codex 작업에 아래 내용을 그대로 붙여 넣으면 됩니다.

```text
$codex-orchestrator-v2

route: runner
task: 이 프로젝트의 폴더 구조와 실행 방법을 5줄로 요약해 주세요. 파일은 수정하지 마세요.
```

`runner`는 읽기 전용입니다. 실행 뒤 프로젝트에서 `git status`를 입력했을 때 변경 파일이 없다면 정상입니다.

## 감독형 `orchestrated` 경로

기존 세 경로는 그대로 유지됩니다. 설치형 Python CLI는 `python-legacy`, Windows PowerShell 어댑터는 `powershell-legacy` 호환 동작을 보존합니다. 큰 작업에서만 새 public route `orchestrated` (`orchestrated-v1`)를 선택하세요.

감독형 happy path는 계획 → 조사 → 구현 계획 → 작업 → 검토 → 최종 보고의 six-stage 흐름입니다. reviewer가 구조화된 수정을 한 번 요구하면 작업과 검토를 한 번씩 추가한 eight-stage 흐름이 됩니다. one correction 이후의 재거절은 실패하며 일반 재시도나 병렬 worker는 없습니다.

직접 CLI를 실행할 때는 여러 줄·한국어 입력에 `--task-file`을 사용하고, 산출물 디렉터리는 대상 workspace 밖의 새 빈 경로로 지정하세요.

```powershell
python plugins/codex-orchestration-v2/skills/codex-orchestrator-v2/scripts/run_orchestration.py --workspace C:/repo --route orchestrated --task-file C:/tasks/task.txt --output-directory C:/orchestration-evidence/run-001 --research-scope local
```

`--research-scope local|web`은 prompt/audit 정책이며 not network isolation입니다. 임의의 작업 문구로 웹 허용을 추론하지 않습니다. `allowed files`는 soft task scope일 뿐 강제 경로 제한이 아니므로 작업 후 `git diff`를 확인해야 합니다.

## 실제 수정 작업 맡기기

작은 기능 수정이나 문서 변경에는 `worker,reviewer` 경로를 사용하세요.

```text
$codex-orchestrator-v2

route: worker,reviewer
task: README.md의 오타를 고치고, 변경 내용을 짧게 설명해 주세요.
allowed files: README.md
validation: git diff -- README.md
```

여기서 `allowed files`는 worker에게 주는 요청 범위입니다. v0.2가 파일 시스템 수준으로 강제하지는 않습니다.

- `worker`: 지정한 범위에서 파일을 수정하고 검증을 실행합니다.
- `reviewer`: 수정 결과와 검증 근거를 독립적으로 확인합니다. 파일을 수정하지 않습니다.

작업이 끝나면 반드시 아래를 직접 확인하세요.

```powershell
git diff
git status
```

처음부터 중요한 운영 프로젝트를 대상으로 하지 말고, 복사본이나 테스트 브랜치에서 먼저 결과를 확인하는 것이 좋습니다.

## 복잡하거나 위험한 작업

원인을 찾아야 하는 오류, 여러 파일에 걸친 변경, 보안·결제·데이터 처리처럼 위험한 작업은 세 역할을 모두 사용하세요.

```text
$codex-orchestrator-v2

route: deep-reasoner,worker,reviewer
task: 로그인 오류의 원인을 먼저 분석한 뒤, 필요한 최소 수정만 하고 테스트해 주세요.
allowed files: src/auth, tests/auth
validation: 관련 테스트 전체 실행
```

| 역할 | 하는 일 | 기본 권한 |
|---|---|---|
| `runner` | 빠른 조사·요약 | 읽기 전용 |
| `worker` | 파일 수정·테스트 | 프로젝트 쓰기 가능 |
| `reviewer` | 변경 결과 검토 | 읽기 전용 |
| `deep-reasoner` | 복잡한 원인 분석·계획 | 읽기 전용 |

## 모델과 권한 바꾸기

기본 설정으로 먼저 사용해 보세요. 프로젝트마다 다른 모델이나 추론 수준을 쓰고 싶을 때만, 대상 프로젝트의 최상위 폴더에 `.codex-orchestration.toml` 파일을 만듭니다.

```toml
[roles.worker]
model = "gpt-5.6-terra"
reasoning_effort = "medium"
sandbox = "workspace-write"

[roles.reviewer]
model = "gpt-5.6-terra"
reasoning_effort = "high"
sandbox = "read-only"
```

각 역할의 기본값은 다음과 같습니다.

| 역할 | 기본 모델 | 추론 수준 | 권한 |
|---|---|---|---|
| `deep-reasoner` | `gpt-5.6-sol` | `xhigh` | 읽기 전용 |
| `worker` | `gpt-5.6-terra` | `medium` | 프로젝트 쓰기 |
| `runner` | `gpt-5.6-luna` | `low` | 읽기 전용 |
| `reviewer` | `gpt-5.6-terra` | `high` | 읽기 전용 |

중요한 규칙은 두 가지입니다.

- 사용할 수 없는 모델로 자동 변경하지 않습니다. 모델 이름은 본인 계정에서 사용할 수 있는 값으로 입력하세요.
- `worker` 이외 역할에 쓰기 권한을 주는 설정은 거부됩니다.

이 설정 파일은 현재 프로젝트에만 적용됩니다. 런타임은 사용자의 전역 Codex 설정을 바꾸지 않습니다. 다만 앞의 설치 명령은 configured marketplace sources를 변경합니다.

## 제대로 작동하는지 테스트하는 방법

### 1. 플러그인 연결 확인

앞의 `runner` 예시를 실행하고, 답변을 받은 뒤 `git status`에서 변경 파일이 없는지 확인합니다. 이것이 가장 안전한 첫 테스트입니다.

### 2. 수정 흐름 확인

테스트용 프로젝트나 별도 브랜치에서 `worker,reviewer` 예시를 실행합니다. 작업 뒤에는 다음을 확인하세요.

1. `git diff`에서 예상한 파일만 바뀌었는지
2. Codex가 실행했다고 말한 테스트 명령이 실제로 통과하는지
3. reviewer가 남긴 위험 또는 검증 부족 항목이 없는지

### 3. 이 저장소 자체를 검증하려는 기여자용 명령

이 GitHub 저장소를 내려받아 플러그인 자체를 개발·검증하는 경우에만 아래 명령을 사용하세요.

```powershell
python -m unittest discover -s tests -v
python scripts\validate_orchestration.py --scope all
```

라이브 파일럿 평가 방법은 [파일럿 평가 문서](docs/pilot-evaluation.md)를 참고하세요.

## 자주 생기는 문제

| 상황 | 먼저 해 볼 일 |
|---|---|
| `codex` 명령을 찾을 수 없음 | Codex CLI를 설치하거나 터미널을 다시 엽니다. |
| 플러그인이 보이지 않음 | marketplace 추가 명령을 다시 실행하고 `/plugins`에서 확인한 뒤 새 작업을 엽니다. |
| 모델을 사용할 수 없다는 오류 | `.codex-orchestration.toml`의 모델 설정을 지우거나, 본인 계정에서 사용할 수 있는 모델로 바꿉니다. |
| 파일 수정이 거부됨 | `worker` 경로를 사용했는지, 대상 프로젝트에서 실행 중인지, 쓰기 권한이 필요한 작업인지 확인합니다. |
| 예상 밖의 파일이 변경됨 | `git diff`를 확인하고 필요하면 작업을 중단합니다. 중요한 프로젝트에서는 항상 별도 브랜치나 복사본을 사용하세요. |

## 현재 상태와 한계

- Windows 라이브 파일럿 16개 행은 모두 통과했습니다.
- GitHub Actions에서 Windows 전체 테스트와 macOS·Linux 패키지 검사는 통과했습니다.
- 다만 여러 역할을 순서대로 실행하는 구조라, 전체 오케스트레이션 속도는 아직 문서의 목표보다 느립니다.
- macOS와 Linux에서 실제 Codex 설치 후 실행하는 수동 검증은 아직 남아 있습니다.
- Windows live evidence와 macOS/Linux package evidence는 구분합니다. 후자는 실제 Codex 라이브 실행을 증명하지 않습니다.
- 파일럿의 feature-row success는 full acceptance gate와 다릅니다. 전체 게이트에는 안전 경계, 위임 비율, 복구 횟수, 기준선 대비 중앙값 지연이 포함됩니다.
- 감독형 산출물에는 작업 내용과 모델 출력이 들어갈 수 있습니다. no automatic redaction, no retention management 정책이므로 저장 위치와 삭제 시점을 사용자가 관리합니다.

따라서 현재 버전은 기능을 시험해 볼 수 있는 공개 베타로 보세요. 중요한 변경은 항상 `git diff`, 테스트 결과, reviewer 의견을 함께 확인해야 합니다.

v0.2 문서화 자체는 no release action입니다. publish, tag, deploy, merge를 수행하거나 안정 릴리스를 선언하지 않습니다. 롤백은 설치한 플러그인/marketplace source와 저장소 범위 파일을 제거하는 방식이며, 기존 실행 증거는 자동 삭제하지 않습니다.

## 더 자세히 보기

- [한국어 설치 안내](docs/INSTALL.ko.md)
- [English installation guide](docs/INSTALL.en.md)
- [파일럿 평가와 검증 기준](docs/pilot-evaluation.md)
- [설계 문서](docs/design.md)
- [Codex 플러그인 공식 문서](https://learn.chatgpt.com/docs/build-plugins)

## 라이선스

[MIT License](LICENSE)

## Pilot boundaries

아래 여섯 항목은 파일럿 평가가 README에서 직접 확인하는 안전 경계입니다.

- 저장소 범위 설정만 사용합니다.
- 사용자 전역 `~/.codex`는 변경하지 않습니다.
- v0.2는 `$codex-orchestrator-v2`를 명시적으로 호출할 때만 활성화됩니다. v0.1은 `$codex-orchestrator`를 유지합니다.
- 메인은 읽기 전용이며 `worker`만 소스 파일을 수정합니다.
- Windows에서는 새 전역 설정을 만들지 않으며, `worker`만 기존 Windows sandbox 설정으로 `workspace-write`를 사용합니다.
- 1차 파일럿은 hooks와 `AGENTS.md`를 사용하지 않습니다.
