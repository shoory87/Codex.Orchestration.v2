# Codex Orchestration 설치

필수 조건: Codex CLI, Python 3.11 이상, Git, 그리고 역할별로 선택한 모델을 사용할 수 있는 계정 권한입니다.

```powershell
codex plugin marketplace add shoory87/Codex.Orchestration.v2 --ref main
```

플러그인 목록에서 `codex-orchestration-v2`을 설치한 뒤 새 Codex 작업을 열고 `$codex-orchestrator-v2`를 호출합니다. v0.2 패키지 버전은 계속 `0.2.0`이며 감독형 `orchestrated` route를 추가합니다. v0.1은 기존 `$codex-orchestrator` 호출을 유지합니다.

marketplace 명령은 Codex configured marketplace sources를 변경합니다. `--ref main`은 불변 릴리스가 아닌 mutable beta reference입니다. 반면 플러그인 런타임 실행은 전역 Codex 구성을 수정하지 않습니다.

기본값에서는 `worker`만 쓰기 권한을 갖습니다. 프로젝트별 모델을 바꾸려면 해당 프로젝트에 `.codex-orchestration.toml` 파일을 만듭니다.

```toml
[roles.worker]
model = "your-write-capable-model"
reasoning_effort = "medium"
sandbox = "workspace-write"
```

바꾸는 값은 모두 명시합니다. 플러그인은 전역 Codex 설정을 수정하지 않으며 `worker` 이외 역할의 쓰기 권한은 거부합니다.

기존 경로는 진입점에 따라 `python-legacy` 또는 `powershell-legacy` 계약을 유지합니다. 감독형 `orchestrated-v1`에서는 UTF-8/no-BOM 작업 파일과 대상 workspace 밖의 새 증거 디렉터리를 사용합니다.

```powershell
python plugins/codex-orchestration-v2/skills/codex-orchestrator-v2/scripts/run_orchestration.py --workspace C:/repo --route orchestrated --task-file C:/tasks/task.txt --output-directory C:/orchestration-evidence/run-001 --research-scope local
```

정상 경로는 six-stage이고 one correction이 있으면 eight-stage입니다. `local`은 prompt/audit 선택이며 not network isolation입니다. `allowed files`는 soft task scope입니다. 증거에는 민감한 작업/모델 내용이 포함될 수 있고 no automatic redaction, no retention management 정책입니다.

이 버전은 public beta입니다. Windows live evidence와 macOS/Linux package evidence, feature-row success와 full acceptance gate를 각각 구분합니다. 설치는 publish, tag, deploy, merge 같은 release action을 수행하지 않습니다. 롤백은 플러그인과 필요 시 marketplace source를 제거하는 방식이며 실행 증거는 자동 삭제되지 않습니다.
