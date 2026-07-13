# Codex Orchestration 설치 (공개 베타)

필수 조건: Codex CLI, Python 3.11 이상, Git, 그리고 역할별로 선택한 모델을 사용할 수 있는 계정 권한입니다.

## 불변 베타 태그에서만 설치하기

이 하드닝 브랜치는 설치 대상이 아닙니다. `main`이나 태그가 없는 브랜치에서 설치하지 마세요. 아래 명령은 라이브 스모크와 전체 acceptance 평가가 통과한 뒤, 같은 코드에 `v0.1.0-beta.1` 태그가 공개되었을 때만 사용합니다.

```powershell
codex plugin marketplace add shoory87/Codex.Orchestration --ref v0.1.0-beta.1
```

아직 태그가 없으면 명령이 실패하는 것이 정상입니다. 태그 공개를 기다리거나 저장소를 복제해 기여자용 검증을 실행하세요. 이후 플러그인 목록에서 `codex-orchestration`을 설치하고, 새 Codex 작업을 열어 `$codex-orchestrator`를 호출합니다.

## 역할 권한과 프로젝트별 모델 설정

공개 패키지의 표준 실행기는 Python runtime입니다. 권한은 고정입니다. `worker`는 `workspace-write`이고, `deep-reasoner`, `runner`, `reviewer`는 `read-only`입니다. 프로젝트에서는 `.codex-orchestration.toml`에서 `model`과 `reasoning_effort`만 바꿀 수 있습니다.

```toml
[roles.worker]
model = "your-write-capable-model"
reasoning_effort = "medium"
```

`sandbox` 항목을 추가하지 마세요. sandbox 변경, 알 수 없는 역할, 잘못된 설정, 링크·junction·reparse point 경로의 설정 파일, 존재하지 않는 명시적 `--role-config`는 모두 거부됩니다. 플러그인은 전역 Codex 설정을 바꾸지 않습니다.

### 기여자 전용 파일럿 프로필

저장소에 이름으로 고정된 파일럿 성능 프로필은 기여자가 측정할 때만 사용합니다. 실험용 `p2-worker-luna-reviewer-medium` 프로필은 공개 패키지의 기본값, 고정 sandbox 권한, 설치한 사용자의 설정을 바꾸지 않습니다. 공개 패키지의 `.codex-orchestration.toml`과 `--role-config`는 알려진 역할의 모델·추론 수준을 정하는 정상적인 방법으로 계속 사용할 수 있지만, 파일럿 평가 프로필이 아닙니다. 따라서 acceptance 평가의 입력이나 출시 근거로 사용할 수 없습니다. P2가 속도 기준을 통과했다는 결론도 아직 없습니다.

## 산출물 위치와 범위 한계

컨트롤러는 대상 workspace 밖의 새 빈 output directory를 요구합니다. 실행 전에 그곳에 `events.jsonl`, `diagnostics.log`, `final.txt`, `dispatches.jsonl`, `route-summary.json`을 만들고, 기존 디렉터리나 심볼릭 링크·junction·reparse point가 있는 경로는 거부합니다.

`allowed files`는 v0.1에서 작업 지시와 검토 범위일 뿐 운영체제가 파일별로 강제하는 권한은 아닙니다. worker는 대상 workspace 안에서 쓸 수 있으므로 중요한 작업은 테스트 브랜치나 복사본에서 하고, 완료 뒤 `git diff`를 확인하세요. 링크·reparse 검사와 외부 PATH 실행 파일 검사는 안전한 위치만 확인할 뿐 암호학적 신원을 보장하지 않습니다. 따라서 호스트 관리자와 그 호스트의 `codex` 실행 파일을 신뢰해야 합니다. TOCTOU 경쟁과 컨트롤러와 같은 운영체제 권한을 가진 악성 프로젝트·동시 프로세스는 공개 베타의 위협 모델 밖입니다. Windows에서 심볼릭 링크 생성 권한이 없으면 로컬 파일 심볼릭 링크 테스트는 건너뜁니다. 디렉터리 junction은 다른 reparse-point 방식이므로 파일 심볼릭 링크 검증을 대신하지 않습니다.
