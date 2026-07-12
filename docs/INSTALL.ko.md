# Codex Orchestration 설치

필수 조건: Codex CLI, Python 3.11 이상, Git, 그리고 역할별로 선택한 모델을 사용할 수 있는 계정 권한입니다.

```powershell
codex plugin marketplace add shoory87/Codex.Orchestration --ref main
```

플러그인 목록에서 `codex-orchestration`을 설치한 뒤 새 Codex 작업을 열고 `$codex-orchestrator`를 호출합니다.

기본값에서는 `worker`만 쓰기 권한을 갖습니다. 프로젝트별 모델을 바꾸려면 해당 프로젝트에 `.codex-orchestration.toml` 파일을 만듭니다.

```toml
[roles.worker]
model = "your-write-capable-model"
reasoning_effort = "medium"
sandbox = "workspace-write"
```

바꾸는 값은 모두 명시합니다. 플러그인은 전역 Codex 설정을 수정하지 않으며 `worker` 이외 역할의 쓰기 권한은 거부합니다.
