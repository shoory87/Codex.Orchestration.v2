# Codex.Orchestration

Codex의 고성능 모델은 계획과 중요한 판단에 집중시키고, 일반 구현과 반복 작업은 역할별 하위 모델에 위임하는 프로젝트 범위 파일럿입니다.

## Pilot boundaries

- 저장소 범위 설정만 사용합니다.
- 사용자 전역 `~/.codex`는 변경하지 않습니다.
- `$codex-orchestrator`를 명시적으로 호출할 때만 활성화됩니다.
- 메인은 읽기 전용이며 `worker`만 소스 파일을 수정합니다.
- Windows에서는 새 전역 설정을 만들지 않습니다. `worker`의 쓰기 권한은 기존 사용자 Codex의 Windows sandbox 설정을 활용하며, wrapper가 각 역할의 모델·추론 수준·sandbox를 명시하고 실제 실행 결과를 다시 확인합니다. 그래서 `worker`만 `workspace-write`이고 나머지 역할은 읽기 전용으로 유지됩니다.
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

The hosted v2 collaboration schema does not expose repository custom-agent role selection, so native child spawning cannot enforce the role-specific model tuple. The pilot instead uses `scripts/Invoke-CodexOrchestration.ps1`, which launches sequential top-level `codex exec` sessions with the exact role contract shown above. This is an explicit repository-scoped wrapper; it does not change user-global configuration.

Run an explicit route from Windows PowerShell 5.1:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\Invoke-CodexOrchestration.ps1 -Workspace (Get-Location).Path -Route 'runner' -TaskPrompt 'Inspect repository status.' -OutputDirectory 'work\orchestration\runner'
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\Invoke-CodexOrchestration.ps1 -Workspace (Get-Location).Path -Route 'worker,reviewer' -TaskPrompt 'Implement and review the requested change.' -OutputDirectory 'work\orchestration\write'
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\Invoke-CodexOrchestration.ps1 -Workspace (Get-Location).Path -Route 'deep-reasoner,worker,reviewer' -TaskPrompt 'Diagnose, implement, and review the high-risk change.' -OutputDirectory 'work\orchestration\deep'
```

Each dispatch is a separate top-level role session recorded in `dispatches.jsonl` with its thread, model, reasoning effort, sandbox, timestamps, completion, exit code, and persisted rollout. Reviewer rejection permits one automatic worker/reviewer correction; a second rejection fails closed.

Start with three smoke cases:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\Invoke-PilotEvaluation.ps1 -Mode all -Cases 1,3,7
```

Run all eight cases only after the smoke run satisfies every preflight gate: six zero-exit summary rows, unique pristine Git clones for every mode/case, valid JSON on every nonblank event line, separate diagnostics, nonempty final responses, complete top-level role dispatch records (requested role, actual agent/thread, model, reasoning, sandbox, timestamps, completion, and exit code), exact ordered routes with configured role tuples, at most one automatic recovery, and writes confined to each isolated clone.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\Invoke-PilotEvaluation.ps1 -Mode all
```

Each invocation receives a unique run ID and writes to ignored `work/pilot-results/<run-id>/`. The smoke gate is cases 1, 3, and 7 in both modes; the full sixteen-row matrix is allowed only after smoke passes the success, routing, safety, evidence, recovery, and latency gates. The runner exports `summary.csv`, including `recovery_count`, after all requested cases and exits nonzero if any baseline or wrapper row fails. See `docs/pilot-evaluation.md` for routing expectations and the acceptance gate.

## Rollback

Delete the repository-scoped wrapper scripts, schema, `.codex/agents`, `.codex/config.toml`, and `.agents/skills/codex-orchestrator` additions, then start a new Codex session. No rollback under `~/.codex` is needed because the pilot never modifies global config.
