# 운영 매뉴얼

[공개 사이트](https://jyun-1-1.github.io/my-daily-briefing/) · [상태 JSON](https://jyun-1-1.github.io/my-daily-briefing/data/status.json) · [GitHub Actions](https://github.com/JYun-1-1/my-daily-briefing/actions)

## 로컬 실행

PowerShell 기준:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m collector
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe scripts\validate_data.py
node scripts\check_responsive.mjs
python -m http.server 8000 --directory public
```

반응형 검증 스크립트는 GitHub Pages와 같은 하위 경로에 임시 서버를 띄우고 360·390·600·768·1024·1280·1920px 화면, 북마크, 일정, 기사 연결, 수동·자동 조회, 설치 가능 여부와 오프라인 캐시를 검사한다. Edge를 검사하려면 `CHROME_PATH`에 Edge 실행 파일을 지정한다. 수동 검수는 브라우저에서 `http://localhost:8000`을 연다. `file://`로 `index.html`을 직접 열면 JSON fetch와 서비스 워커가 동작하지 않는다.

## PC 앱 설치

- Chrome에서 공개 사이트를 열고 주소창의 설치 아이콘을 누른다. 메뉴에서는 **전송, 저장, 공유 → 페이지를 앱으로 설치**를 선택할 수 있다. [Chrome 도움말](https://support.google.com/chrome/answer/9658361)
- Edge에서 공개 사이트를 열고 주소창의 앱 아이콘을 누른다. 메뉴에서는 **추가 도구 → 앱 → 이 사이트를 앱으로 설치**를 선택할 수 있다. [Edge 도움말](https://support.microsoft.com/en-US/edge/install-manage-or-uninstall-apps-in-microsoft-edge)
- 앱은 주소창 없는 독립 창으로 열린다. 1024 CSS 픽셀 미만에서는 경제와 Texans를 위아래로 배치한다. 창이 열린 동안 브리핑을 30분 간격으로 조회하며, 브라우저 절전 상태에 따라 지연될 수 있다. 마지막으로 저장한 자료를 표시할 때는 오프라인 또는 조회 실패가 표시된다.

## 정기 갱신

`.github/workflows/collect-and-deploy.yml`은 UTC `03:00`, `09:00`, `14:00`, `22:00`에 실행되며 각각 KST `12:00`, `18:00`, `23:00`, 다음 날 `07:00`에 해당한다. GitHub Actions 예약 실행은 지연될 수 있다.

각 시간대 `:37`에 보완 실행을 예약한다. 정기·보완 실행 모두 해당 슬롯 이후 생성된 자료가 공개 `status.json`에 있으면 수집을 건너뛴다. 저장소에 커밋한 뒤 Pages 배포가 실패했거나 공개 상태를 읽을 수 없으면 수집·배포를 실행한다. 두 트리거 모두 GitHub에서 처리하므로 겹쳐 누락될 수 있다. 수동 실행은 공개 상태와 무관하게 수집한다.

워크플로는 다음을 한 실행에서 수행한다.

1. 단위 테스트
2. 실제 데이터 수집
3. JSON 검증
4. 변경된 JSON을 기본 `GITHUB_TOKEN`으로 커밋
5. 현재 작업 트리의 `public/`을 공식 Pages artifact로 업로드
6. `actions/deploy-pages`로 배포

Actions가 만든 커밋이 별도 Pages 빌드를 유발한다고 가정하지 않는다. 같은 워크플로 안에서 명시적으로 Pages 배포를 실행한다.

두 워크플로는 `briefing-pages` 대기열을 공유한다. 실행 차례에 기본 브랜치의 최신 상태를 가져오므로 이미 완료된 갱신을 오래된 실행 시점의 데이터로 덮지 않는다. 실행 중 사용자가 새 커밋을 push한 경우 수집 워크플로의 일반 Git push가 충돌로 종료된다. 이때 강제로 덮어쓰지 않으며 다음 수집이나 수동 재실행에서 최신 브랜치 기준으로 갱신한다.

수동 확인은 Actions의 **Collect data and deploy Pages → Run workflow → main**을 사용한다. 수집과 Pages 배포 단계가 성공한 뒤 공개 `data/status.json`의 `version_id`를 저장소의 최신 값과 비교한다. 예약 실행 이력은 Actions 목록에서 이벤트가 `schedule`인 실행으로 따로 확인한다.

## 실패 처리

- 각 정책/경기/뉴스 출처는 독립적으로 실행된다.
- 개별 출처가 실패하면 다른 출처 수집은 계속된다.
- 정책 또는 경기 수집이 실패하면 직전 `briefing.json`의 해당 영역을 유지한다.
- 뉴스는 성공한 새 항목과 30일 이내 기존 항목을 합친 뒤 중복을 제거한다.
- `source_status`에 출처별 성공 여부와 확인 시각을 기록한다.
- `checked_at`은 마지막 수집 시도 시각이다. `generated_at`은 적어도 한 출처가 성공한 마지막 갱신 시각이다. 모든 출처가 실패하면 기존 콘텐츠, 성공 시각과 버전을 보존하고 실패 상태를 게시한다.
- 브라우저는 데이터 요청을 network-first로 처리하고 오프라인에서는 마지막 캐시를 사용한다.
- 배포 검증은 `node scripts/check_responsive.mjs https://jyun-1-1.github.io/my-daily-briefing/`으로 실행한다. 공개 URL에서는 실제 데이터만 검사하며 예외 데이터는 인수 없는 로컬 검사에서 사용한다.
- 휴대폰 알림은 [Automate 설정](AUTOMATE.md)을 따른다.

## 설정 변경

`config/settings.json`에서 다음을 바꿀 수 있다.

- 첫 화면 기사 수와 최대 보관 기사 수
- 기사 보관 기간
- 제목 유사도 중복 제거 임계값
- HTTP timeout과 재시도 횟수
- 개별 RSS 활성화 여부

URL을 추가할 때는 브라우저에서 실제 접근과 이용 조건을 먼저 확인한다. 존재할 것으로 추측한 URL은 추가하지 않는다.

금리 전망은 forecasts.kr과 forecasts.us의 initial_count 및 max_count로 조정한다. 검색 출처의 발행처 도메인은 국가별 publishers에서 관리한다. 날짜와 대상을 확인한 원문 링크는 references에 넣을 수 있으며 일반 기사와 같은 30일 만료 및 회의 종료 규칙을 따르게 한다. 최신 공식 한국은행·연준 전망은 기사 만료 기준의 예외다. 해당 출처에 장애가 나면 보존된 자료를 ‘이전 수집 자료’로 표시한다.

## 보안 점검

- 저장소에 비밀번호, PAT, API 키를 넣지 않는다.
- RSS 소개문은 수집 시 HTML 태그를 제거하고, 화면에서는 `textContent`로만 삽입한다.
- 외부 URL은 HTTP/HTTPS만 허용하며 새 창 링크에 `noopener noreferrer`를 사용한다.
- 외부 로고는 HTTPS만 허용하고 실패하면 팀 약어로 대체한다.
- GitHub Actions의 `GITHUB_TOKEN` 외 별도 인증정보를 사용하지 않는다.

