# 잇던 (it-done)

프로젝트 폴더의 `STATUS.md` 하나로 "어디까지 했지?"를 바로 이어받는 AI 코딩 도구용 스킬입니다.
Claude Code(`/it-done`)와 Codex(`$it-done`)가 같은 파일을 읽고 써서, 어느 도구로 일하든 마지막 완료와 다음 할 일이 이어집니다.
빠른 메모, 완료 표시와 자동 작업 기록, 3초마다 갱신되는 HTML 대시보드와 플로팅 위젯을 제공합니다.

**데모 화면:** https://kanghwakyung.github.io/it-done/

| 시작: 터미널 카드와 대시보드 (3/5) | 검산 후 완료 표시: 바뀐 항목이 핑크로 강조 (4/5) |
|---|---|
| ![잇던 시작 화면: Claude Code의 작업 카드와 브라우저 대시보드](docs/img/shot1-start.png) | ![완료 표시 직후: 대시보드의 진행률 4/5와 핑크 강조](docs/img/shot3-done.png) |

## 설치

저장소를 받은 뒤, 스킬 폴더(`skills/it-done`)를 각 도구의 사용자 스킬 폴더에 연결합니다.
연결(junction/심볼릭 링크)로 두면 `git pull`만으로 두 도구가 함께 업데이트됩니다.

```
git clone https://github.com/kanghwakyung/it-done.git
cd it-done
```

### Claude Code (`~/.claude/skills`)

Windows (PowerShell):

```powershell
New-Item -ItemType Directory -Force "$env:USERPROFILE\.claude\skills" | Out-Null
New-Item -ItemType Junction -Path "$env:USERPROFILE\.claude\skills\it-done" -Target "$PWD\skills\it-done"
```

macOS / Linux:

```bash
mkdir -p ~/.claude/skills
ln -s "$PWD/skills/it-done" ~/.claude/skills/it-done
```

### Codex (`~/.agents/skills`)

Windows (PowerShell):

```powershell
New-Item -ItemType Directory -Force "$env:USERPROFILE\.agents\skills" | Out-Null
New-Item -ItemType Junction -Path "$env:USERPROFILE\.agents\skills\it-done" -Target "$PWD\skills\it-done"
```

macOS / Linux:

```bash
mkdir -p ~/.agents/skills
ln -s "$PWD/skills/it-done" ~/.agents/skills/it-done
```

설치 후 도구를 새로 시작하면 스킬이 보입니다.

## 사용법

프로젝트 폴더에서 Claude Code나 Codex를 열고 다음처럼 말합니다.

| 입력 | 하는 일 |
|---|---|
| `/it-done` (Claude Code), `$it-done` (Codex) | 작업 카드 보기: 작업별 진행률, 마지막 완료, 다음 할 일. STATUS.md가 없으면 만들지 묻습니다 |
| `잇던 메모: 내용` | 메모함에 빠른 메모 (넣은 시각과 도구가 함께 기록됨). 다음 `/it-done`에서 어느 작업으로 옮길지 제안합니다 |
| `잇던 메모 [작업이름]: 내용` | 메모함을 거치지 않고 그 작업의 할 일로 바로 추가 |
| `잇던 대시보드 열어줘` | `.itdone/dashboard.html`을 브라우저로 열기 (3초마다 자동 새로 고침) |
| `잇던 위젯 띄워줘` | 축소판 위젯을 화면 오른쪽 아래 작은 창으로 띄우기 (Windows는 Edge 앱 창, 그 밖에는 기본 브라우저) |
| "○○ 끝났어" | 그 항목을 완료로 표시하고 작업 기록에 `[claude-code]`/`[codex]` 태그와 함께 한 줄 남김 |

AI가 작업 중에 항목이 끝났다고 판단하면 표시하기 전에 "완료로 표시할까요?"라고 먼저 묻습니다.
스크립트를 직접 쓸 수도 있습니다: `python skills/it-done/scripts/itdone.py --help`

### STATUS.md 형식

```markdown
# 잇던 STATUS — 모델 비교 실험

## 실험 결과 정리
기한: 2026-12-10

- [x] 결과 파일 취합본 만들기 → results/merged.csv (완료 12-03)
- [ ] 모델별 점수 검산
- [ ] 비교표 갱신

## 메모함

- [ ] 지도교수 미팅 전에 질문 3개 정리 (추가 12-03 22:05 codex)

## 작업 기록

- 12-03 21:30 [claude-code] 실험 결과 정리: 결과 파일 취합본 만들기 완료 (results/merged.csv)
```

`## 제목` 하나가 작업 하나이고, 손으로 고쳐도 됩니다. 전체 예시는 [`STATUS.example.md`](STATUS.example.md)에 있습니다.

### (선택) Claude Code 상태 줄

`~/.claude/settings.json`에 넣으면 현재 폴더에 STATUS.md가 있을 때 상태 줄에 진행 상황이 한 줄로 나옵니다.

```json
{
  "statusLine": {
    "type": "command",
    "command": "python ~/.claude/skills/it-done/scripts/itdone.py statusline"
  }
}
```

Windows에서는 `~` 대신 전체 경로를 쓰세요. 예: `"python C:/Users/<사용자>/.claude/skills/it-done/scripts/itdone.py statusline"`

## 개발 기록: 도구가 틀린 사례와 잡은 방법

만들고 시험하면서 도구가 틀렸던 사례 5개와 각각 어떻게 알아채고 고쳤는지, 남은 위험은 무엇인지 [`LOG.md`](LOG.md)에 적었습니다.
데모 데이터에 일부러 넣은 합계 오타(model-C 321)를 도구가 어떻게 잡는지도 함께 설명합니다.

## 요구 사항

- Python 3.8 이상 (표준 라이브러리만 사용, 추가 설치 없음)
- Claude Code 또는 Codex
- Windows, macOS, Linux (위젯의 앱 창 모드는 Windows + Edge)

## 데모 따라 하기

`STATUS.example.md`를 빈 폴더에 `STATUS.md`로, `demo/merged.csv`를 `results/merged.csv`로 복사한 뒤 그 폴더에서 `/it-done`을 실행해 보세요.
`merged.csv`에는 합계가 일부러 틀린 행이 하나 있어서 "모델별 점수 검산해줘"로 검산 흐름을 시험할 수 있습니다.
Windows에서는 `reset-demo.ps1`이 이 과정을 대신합니다 (`powershell -ExecutionPolicy Bypass -File .\reset-demo.ps1`, 기본 대상 `%USERPROFILE%\itdone-test`).
