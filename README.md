# Codex.Orchestration

Codex의 고성능 모델은 계획과 중요한 판단에 집중시키고, 일반 구현과 반복 작업은 역할별 하위 모델에 위임하는 프로젝트 범위 파일럿입니다.

## Pilot boundaries

- 저장소 범위 설정만 사용합니다.
- 사용자 전역 `~/.codex`는 변경하지 않습니다.
- `$codex-orchestrator`를 명시적으로 호출할 때만 활성화됩니다.
- 메인은 읽기 전용이며 `worker`만 소스 파일을 수정합니다.
- 1차 파일럿은 hooks와 `AGENTS.md`를 사용하지 않습니다.

## Model routing

| Role | Model | Reasoning | Sandbox |
|---|---|---|---|
| Main orchestrator | `gpt-5.6-sol` | `high` | `read-only` |
| `deep-reasoner` | `gpt-5.6-sol` | `xhigh` | `read-only` |
| `worker` | `gpt-5.6-terra` | `medium` | `workspace-write` |
| `runner` | `gpt-5.6-luna` | `low` | `read-only` |
| `reviewer` | `gpt-5.6-terra` | `high` | `read-only` |

설치와 검증 절차는 이후 작업에서 추가합니다.
