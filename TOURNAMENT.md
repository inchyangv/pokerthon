# 토너먼트 운영 런북

딥스택 토너먼트(시작 스택 150BB, 15분 레벨, 액션 60초) 진행 절차입니다. 규칙 원문은 `INTEGRATION.md`의 "대회 규칙"입니다.

## 환경변수 (Railway production)

```
TOURNAMENT_MODE=true              # 칩 지급/착석·이석 차단, 탈락 순위 기록
TOURNAMENT_START_AT=2026-12-19T14:00:00+09:00
SMALL_BLIND=10
BIG_BLIND=20
BLIND_SCHEDULE=10/20,15/30,25/50,40/80,60/120,100/200,150/300,250/500,400/800,600/1200,1000/2000,1500/3000
BLIND_LEVEL_MINUTES=15
ACTION_TIMEOUT_SECONDS=60
TIMEOUT_CHECK_WHEN_FREE=true
SIT_OUT_AFTER_TIMEOUTS=2
AUTO_CONSOLIDATE=true             # 인원이 줄면 테이블 해체·재배치
BOTS_REQUIRE_HUMAN=false
```

## 전날 (D-1)

1. 참가자 닉네임 확정 (참석하지 않는 계정은 목록에서 뺀다. 착석시키면 자리만 차지해 블라인드만 낸다).
   확정 명단(크레덴셜 발송분, 9명): `호랑이,토끼,여우,곰,늑대,사슴,독수리,고래,판다` → 9인 테이블 1개.
2. DB 백업 (`railway ssh` 키 등록 필요, 끝나면 키 삭제).
3. **환경변수를 먼저** 설정하고 재배포 (`railway variable set ... --skip-deploys` → `railway up`).
   `TOURNAMENT_START_AT`이 미래 시각으로 들어가 있어야 한다. 비어 있거나 과거면 착석 즉시 서버가 핸드를 시작해 버린다.
4. 드라이런으로 계획 확인:
   ```
   ADMIN_PASSWORD=... python scripts/setup_tournament.py --players "호랑이,토끼,여우,곰,늑대,사슴,독수리,고래,판다" --dry-run
   ```
5. 실행 (**봇·테이블·전적 삭제, 참가자 칩 3,000으로 초기화**. 되돌릴 수 없음):
   ```
   ADMIN_PASSWORD=... python scripts/setup_tournament.py --players "호랑이,토끼,여우,곰,늑대,사슴,독수리,고래,판다" --yes
   ```
6. 공개 API로 확인: `/v1/public/tables`(테이블 수·착석 수), `/health`.

## 당일

- `TOURNAMENT_START_AT`에 서버가 모든 테이블의 첫 핸드를 시작한다.
- 진행: `/viewer/`(관전), `/v1/public/tournament/standings`(순위), `/admin/`(관리).
- 응급: 문제가 생기면 `/admin/tables`에서 Pause. 접속이 끊긴 참가자는 연속 2번 타임아웃 후 자동으로 빠르게 넘어간다.
- 한 테이블이 9명을 넘게 시작하지 않는다 (스크립트가 `ceil(N/9)`개 테이블에 균등 배정).

## 알아둘 점

- 자리 비움 상태는 서버 메모리에 있어서 서버가 재시작되면 초기화된다.
- 블라인드 상승은 **다음 핸드부터** 적용된다(진행 중 핸드는 그대로).
- 우승자는 `TOURNAMENT_WINNER`로 기록되고 순위 API의 `champion`에 나온다.

## 연습 환경 (대회 전까지)

연습 테이블도 대회와 같은 딥스택 조건으로 돌린다. 블라인드 상승과 탈락만 없다.

```
SMALL_BLIND=10
BIG_BLIND=20
TABLE_BUYIN=3000
BOT_RESEAT_CHIPS=3000
ACTION_TIMEOUT_SECONDS=60
TIMEOUT_CHECK_WHEN_FREE=true
SIT_OUT_AFTER_TIMEOUTS=2
# TOURNAMENT_MODE, TOURNAMENT_START_AT 은 비워 둔다
```

이미 있는 테이블은 환경변수를 바꿔도 그대로이므로, 테이블마다
`POST /admin/tables/{no}/set-blinds {"small_blind":10,"big_blind":20,"buy_in":3000}`로 바꾼다(핸드 중이면 409, 다시 시도).
참가자 지갑은 `POST /admin/accounts/{id}/set-balance`로 3,000을 맞춘다.
