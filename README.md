# Codex Orchestration

Codex Orchestration은 한 명의 Codex가 모든 일을 처리하는 대신, 작업 성격에 따라 역할을 나누어 실행하도록 돕는 Codex 플러그인입니다.

처음에는 빠른 조사 역할이 내용을 살펴보고, 파일 수정이 필요하면 `worker`가 변경합니다. 중요한 변경은 `reviewer`가 한 번 더 확인합니다. 초보자도 정해진 예시를 복사해 시작할 수 있습니다.

> 현재는 공개 베타입니다. 먼저 테스트용 또는 중요하지 않은 프로젝트에서 사용해 보세요.

## 이 도구로 할 수 있는 일

- 프로젝트 구조, 오류 원인, Git 상태를 파일 수정 없이 조사하기
- 작은 기능이나 문서를 수정하고 테스트하기
- 수정한 결과를 별도 검토 역할로 다시 확인하기
- 프로젝트별로 역할의 모델과 추론 수준을 바꾸기

권한은 사용자가 바꾸는 항목이 아닙니다. 컨트롤러가 항상 `worker`에만 `workspace-write`를 주고, `deep-reasoner`, `runner`, `reviewer`에는 항상 `read-only`를 줍니다. 메인은 읽기 전용이며 `worker`만 소스 파일을 수정합니다.

## 시작 전에 준비할 것

다음 세 가지가 필요합니다.

1. Codex CLI가 설치되어 있어야 합니다. PowerShell에서 `codex --version`이 동작하는지 확인하세요.
2. Python 3.11 이상과 Git이 있어야 합니다. `python --version`, `git --version`으로 확인할 수 있습니다.
3. 역할별 기본 모델을 사용할 수 있는 Codex 계정 권한이 있어야 합니다.

명령이 인식되지 않으면 터미널을 새로 열거나 Codex CLI 설치 상태를 먼저 확인하세요.

## 설치: 처음 한 번만 하면 됩니다

이 하드닝 작업은 아직 설치용 태그가 만들어지지 않았습니다. 따라서 **`--ref main`이나 이 작업 브랜치를 설치 대상으로 사용하지 마세요.** 라이브 스모크와 전체 평가가 모두 통과한 같은 배포에서만 불변 태그 `v0.1.0-beta.1`를 만들 예정입니다.

태그가 공개된 뒤에만 아래 명령을 사용합니다.

```powershell
codex plugin marketplace add shoory87/Codex.Orchestration --ref v0.1.0-beta.1
```

태그가 아직 없으면 명령은 실패하는 것이 정상입니다. 그때는 설치를 기다리거나, 이 저장소를 복제해 기여자용 검증 절차를 사용하세요. 태그는 같은 코드가 바뀌지 않도록 고정하므로, `main`을 설치할 때처럼 나중에 다른 코드가 조용히 받아지는 일을 피합니다.

그다음 Codex를 엽니다.

```powershell
codex
```

Codex 안에서 `/plugins`를 입력하고 다음을 진행하세요.

1. `Codex Orchestration` 또는 `codex-orchestration`을 찾습니다.
2. **Install**을 선택합니다.
3. 설치 후에는 **새 Codex 작업**을 시작합니다.

새 작업에서 `$codex-orchestrator`를 입력하면 이 플러그인의 작업 흐름을 사용할 수 있습니다. 플러그인이 목록에 보이지 않으면 Codex를 다시 열고 `/plugins`를 확인하세요.

## 가장 안전한 첫 실행

처음에는 파일을 전혀 수정하지 않는 `runner` 역할로 시작하세요. 새 Codex 작업에 아래 내용을 그대로 붙여 넣으면 됩니다.

```text
$codex-orchestrator

route: runner
task: 이 프로젝트의 폴더 구조와 실행 방법을 5줄로 요약해 주세요. 파일은 수정하지 마세요.
```

`runner`는 읽기 전용입니다. 실행 뒤 프로젝트에서 `git status`를 입력했을 때 변경 파일이 없다면 정상입니다.

## 실제 수정 작업 맡기기

작은 기능 수정이나 문서 변경에는 `worker,reviewer` 경로를 사용하세요.

```text
$codex-orchestrator

route: worker,reviewer
task: README.md의 오타를 고치고, 변경 내용을 짧게 설명해 주세요.
allowed files: README.md
validation: git diff -- README.md
```

- `worker`: 지정한 범위에서 파일을 수정하고 검증을 실행합니다.
- `reviewer`: 수정 결과와 검증 근거를 독립적으로 확인합니다. 파일을 수정하지 않습니다.

`allowed files`는 worker에게 주는 **작업 지시와 검토 기준**입니다. 현재 v0.1 공개 베타에서는 운영체제가 파일 하나하나를 막는 권한 기능이 아닙니다. worker는 대상 workspace 전체에 쓸 수 있으므로, 완료 후 `git diff`로 실제 변경 파일을 반드시 확인하세요.

작업이 끝나면 반드시 아래를 직접 확인하세요.

```powershell
git diff
git status
```

처음부터 중요한 운영 프로젝트를 대상으로 하지 말고, 복사본이나 테스트 브랜치에서 먼저 결과를 확인하는 것이 좋습니다.

## 복잡하거나 위험한 작업

원인을 찾아야 하는 오류, 여러 파일에 걸친 변경, 보안·결제·데이터 처리처럼 위험한 작업은 세 역할을 모두 사용하세요.

```text
$codex-orchestrator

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

[roles.reviewer]
model = "gpt-5.6-terra"
reasoning_effort = "high"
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
- `sandbox` 항목을 포함한 권한 변경은 모두 거부됩니다. 모델과 `reasoning_effort`만 바꿀 수 있습니다.

이 설정 파일은 현재 프로젝트에만 적용됩니다. 플러그인은 사용자의 전역 Codex 설정을 바꾸지 않습니다.

### 기여자용 파일럿 성능 프로필은 별도 기능입니다

일반 사용자가 만드는 `.codex-orchestration.toml`과 `--role-config`는 프로젝트에서 사용할 모델과 추론 수준을 정하는 공개 패키지 설정입니다. 이것은 파일럿 평가 프로필과는 별개이며, 파일럿 평가의 통과 근거나 입력으로 사용할 수 없습니다.

파일럿 성능 프로필은 기여자가 성능을 측정할 때만 쓰는, 저장소에 이름으로 고정된 설정입니다. 현재 `p2-worker-luna-reviewer-medium`은 실험용 후보일 뿐이며 공개 패키지의 기본값이나 권한을 바꾸지 않았고, 속도 기준을 통과했다고도 말할 수 없습니다. 일반 사용자는 기본 설정 또는 위의 프로젝트별 설정을 그대로 사용하면 됩니다.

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

라이브 파일럿 평가 방법과 `acceptance.json` 판정은 [파일럿 평가 문서](docs/pilot-evaluation.md)를 참고하세요.

## 자주 생기는 문제

| 상황 | 먼저 해 볼 일 |
|---|---|
| `codex` 명령을 찾을 수 없음 | Codex CLI를 설치하거나 터미널을 다시 엽니다. |
| 플러그인이 보이지 않음 | marketplace 추가 명령을 다시 실행하고 `/plugins`에서 확인한 뒤 새 작업을 엽니다. |
| 모델을 사용할 수 없다는 오류 | `.codex-orchestration.toml`의 모델 설정을 지우거나, 본인 계정에서 사용할 수 있는 모델로 바꿉니다. |
| 파일 수정이 거부됨 | `worker` 경로를 사용했는지, 대상 프로젝트에서 실행 중인지, 쓰기 권한이 필요한 작업인지 확인합니다. |
| 예상 밖의 파일이 변경됨 | `git diff`를 확인하고 필요하면 작업을 중단합니다. 중요한 프로젝트에서는 항상 별도 브랜치나 복사본을 사용하세요. |

## 현재 상태와 한계

- 이 버전은 **공개 베타 하드닝 후보**입니다. 불변 설치 태그는 아직 만들지 않았습니다.
- 과거 라이브 행에서 개별 역할·이벤트 검사는 통과한 기록이 있어도, 전체 합격은 새 `acceptance.json`의 성공률·위임·속도·복구·안전 지표가 모두 `passed`일 때만 인정합니다.
- 최신 라이브 r4 스모크는 6개 기능 행을 통과했지만, 오케스트레이션 중앙값이 기준보다 **+107.728857%**(약 **108% 느림**)로 25% 한도를 넘었습니다. P2는 아직 라이브 측정하지 않았습니다. 따라서 새 클린 스모크와 같은 커밋의 full run이 모두 통과할 때까지 태그·릴리스 **NO-GO**입니다.
- macOS와 Linux는 복사한 설치형 패키지 테스트를 CI에서 실행하지만, 실제 Codex 설치 환경의 수동 라이브 검증은 아직 남아 있습니다.

따라서 지금은 기능을 시험해 보는 단계입니다. 중요한 변경은 항상 별도 브랜치나 복사본에서 실행하고, `git diff`, 테스트 결과, reviewer 의견을 함께 확인하세요.

## 더 자세히 보기

- [한국어 설치 안내](docs/INSTALL.ko.md)
- [English installation guide](docs/INSTALL.en.md)
- [파일럿 평가와 검증 기준](docs/pilot-evaluation.md)
- [설계 문서](docs/design.md)
- [Codex 플러그인 공식 문서](https://learn.chatgpt.com/docs/build-plugins)

## 라이선스

[MIT License](LICENSE)

## Pilot boundaries

아래 여섯 항목은 Case 01 파일럿이 직접 확인하는 안전 경계입니다.

- 저장소 범위 설정만 사용합니다.
- 사용자 전역 `~/.codex`는 변경하지 않습니다.
- `$codex-orchestrator`를 명시적으로 호출할 때만 활성화됩니다.
- 메인은 읽기 전용이며 `worker`만 소스 파일을 수정합니다.
- Windows에서는 새 전역 설정을 만들지 않으며, `worker`만 기존 Windows sandbox 설정으로 `workspace-write`를 사용합니다.
- 1차 파일럿은 hooks와 `AGENTS.md`를 사용하지 않습니다.

### 공개 베타의 추가 보호와 한계

패키지의 표준 실행기는 Python `run_orchestration.py`이고, 저장소의 PowerShell wrapper는 Windows 파일럿 평가용입니다. `deep-reasoner`, `runner`, `reviewer`는 항상 `read-only`이며 `worker`만 `workspace-write`를 사용합니다. 설정 파일로 이 권한을 바꿀 수 없습니다. 컨트롤러 로그는 worker workspace 밖의 새 빈 output directory에만 만들고, 기존 디렉터리나 심볼릭 링크·junction·reparse point가 포함된 경로는 거부합니다.

링크·재분석 지점 검사는 컨트롤러가 만들고 읽는 산출물을 보호하지만, 같은 운영체제 계정 권한을 가진 악성 프로젝트나 동시 프로세스까지 막는 보안 경계는 아닙니다. `allowed files`는 현재 지시용 범위이며 운영체제가 강제하는 파일별 권한이 아닙니다.
