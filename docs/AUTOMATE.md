# Galaxy S23 Automate 설정

- 웹페이지는 [My Daily Briefing](https://jyun-1-1.github.io/my-daily-briefing/)에서 연다.
- 입력 URL은 [상태 JSON](https://jyun-1-1.github.io/my-daily-briefing/data/status.json)이다.
- 매일 한국시간 07:30과 18:30에 확인한다. 07:00 또는 18:00 이후에 성공한 갱신이 아직 없으면 해당 회차는 조용히 종료한다.

## 스케줄 연결

1. `Flow beginning` → `Fork A`.
2. `Fork A`의 OK(기존 fiber) → `Time await 07:30` → `Fork Morning`. `Fork Morning`의 OK를 다시 아침 `Time await`로 연결하고, NEW(새 fiber)는 `Variable set`에서 `slot`에 `25200`을 넣고 공용 `HTTP request`로 연결한다.
3. `Fork A`의 NEW → `Time await 18:30` → `Fork Evening`. `Fork Evening`의 OK를 저녁 `Time await`로 연결하고, NEW는 별개의 `Variable set`에서 `slot`에 `64800`을 넣고 같은 `HTTP request`로 연결한다.

두 `Time await`에 각각 07:30과 18:30을 넣고 시간대는 `Asia/Seoul`을 선택한다. Proceed는 `Inexact`로 두고 날짜 제한은 비운다. 기기가 절전 중이면 실행이 늦을 수 있다.

## 공용 알림 경로

숫자, 변수 또는 수식은 입력 필드의 **fx** 모드에서 넣는다. 아래 분기에서 NO는 모두 같은 `Fiber stop`에 연결한다.

| 순서 | 블록 | 설정 및 연결 |
| --- | --- | --- |
| 1 | HTTP request | GET, URL `https://jyun-1-1.github.io/my-daily-briefing/data/status.json`, Timeout 20초, Save response `Variable`, 상태 코드 `code`, 응답 본문 `body`. 요청 헤더에 `{"Cache-Control": "no-cache"}` 입력 가능. |
| 2 | Expression true | `code = 200`. YES는 3번. |
| 3 | Variable set | 변수 `s`, 값 `jsonDecode(body)`. |
| 4 | Variable set | 변수 `published`, 값 `dateParse(s["generated_at"], "yyyy-MM-dd'T'HH:mm:ss'Z'", "UTC")`. |
| 5 | Atomic load | 변수 `lastSent`. |
| 6 | Expression true | `s["successful_sources"] > 0 && published >= timeMerge(Now, slot, "Asia/Seoul") && published > lastSent`. YES는 7번. |
| 7 | Variable set | 변수 `lastSent`, 값 `published`. |
| 8 | Atomic store | 변수 `lastSent`. |
| 9 | Notification show | Proceed `When clicked`, 제목 `MY DAILY BRIEFING`, 아래 메시지 수식 사용. YES는 10번. |
| 10 | Content view | URI `https://jyun-1-1.github.io/my-daily-briefing/`. MIME type을 비우고 `Fiber stop`으로 연결. |

알림 메시지 수식

```text
"경제 새 기사 " ++ s["economy_new_count"] ++ "건 · Texans " ++ s["texans_new_count"] ++ "건 · " ++ dateFormat(published, "HH:mm", "Asia/Seoul") ++ " KST 갱신"
```

총 19개 블록이다. 마지막 성공 시각을 저장해 같은 데이터나 오래된 캐시가 다시 도착했을 때 중복 알림을 막는다. 갱신이 성공했으나 추가 기사가 0건이면 알림에 0건으로 표시한다. 예약 수집이 30분 이상 지연되면 해당 회차를 건너뛸 수 있다. 흐름을 편집하면 Automate의 원자 변수 값이 초기화될 수 있다.

## 실기기 확인

1. Galaxy S23에서 Automate 알림을 허용한다. 절전으로 누락될 경우 설정 → 앱 → Automate → 배터리에서 `제한 없음`을 선택한다.
2. 테스트에서는 `Time await` 중 하나를 몇 분 뒤로 설정하고 해당 `slot`을 그날 마지막 성공 갱신 시각 이전으로 임시 설정한다. 알림을 눌러 브라우저가 위 URL을 여는지 확인한다.
3. 같은 `status.json` 버전을 한 번 더 읽어 알림이 반복되지 않는지 확인한다. 테스트가 끝나면 시간과 `slot`을 위 설정으로 복원한다.

이 흐름은 공식 블록 문서를 기준으로 작성했다. Galaxy S23에서 가져오기 파일과 알림 실행을 검증할 수 있는 환경이 확보되면 Automate 앱에서 흐름을 직접 내보낼 수 있다. [Automate 공식 블록 문서](https://llamalab.com/automate/doc/block/index.html)
