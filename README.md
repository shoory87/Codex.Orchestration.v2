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

## Validate configuration

```powershell
python -m unittest discover -s tests -v
python scripts\validate_orchestration.py --scope all
codex exec --strict-config --ephemeral "Do not use tools. Reply with CONFIG_OK only."
```

## Run the pilot

Start with three smoke cases:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\Invoke-PilotEvaluation.ps1 -Mode all -Cases 1,3,7
```

Run all eight cases only after the smoke run satisfies every preflight gate: six zero-exit summary rows, unique pristine Git clones for every mode/case, valid JSON on every nonblank event line, separate diagnostics, nonempty final responses, complete child dispatch records (requested role, actual agent/thread, model, reasoning, sandbox, timestamps, and completion), exact ordered routes with configured role tuples, and writes confined to each isolated clone.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\Invoke-PilotEvaluation.ps1 -Mode all
```

Each invocation receives a unique run ID and writes to ignored `work/pilot-results/<run-id>/`. The runner exports `summary.csv` after all requested cases and exits nonzero if a child exits nonzero, JSON event validation fails, the final response is empty, or required ordered child telemetry is missing or mismatched. See `docs/pilot-evaluation.md` for routing expectations and the acceptance gate.

## Rollback

Delete the repository-scoped `.codex/agents`, `.codex/config.toml`, and `.agents/skills/codex-orchestrator` additions, then start a new Codex session. This pilot does not modify user-global Codex settings.
