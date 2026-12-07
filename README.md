# My Daily Briefing

한국·미국 통화정책과 Houston Texans 정보를 한 화면에 모으는 모바일 우선 개인용 뉴스 포털이다. Python 수집기가 정적 JSON을 만들고, 프레임워크 없는 HTML/CSS/JavaScript PWA가 이를 표시한다. 서버, 데이터베이스, 유료 API, PAT, AI 번역·요약을 사용하지 않는다.

[공개 브리핑](https://jyun-1-1.github.io/my-daily-briefing/) · [GitHub 저장소](https://github.com/JYun-1-1/my-daily-briefing) · [갱신 상태 JSON](https://jyun-1-1.github.io/my-daily-briefing/data/status.json)

## 구현 기능

- 한국은행 현재 기준금리, 최근 결정, 공식 연간 금통위 일정
- Federal Reserve 목표금리 범위, 최근 결정, 공식 FOMC 일정
- 태극기와 성조기를 적용한 같은 높이의 금리 카드, 한 줄 목표 범위
- 국가별 금리 전망 기본 2건과 더 보기, 공식 전망 발표일 및 대상 시점
- 공식 RSS와 Google News 검색 RSS 기반 경제 뉴스
- nflverse 기반 Texans 시즌 성적, 직전 경기, 다음 경기, 한국시간 변환
- 모바일 나란히 보기, 한 줄 스코어, 경기 날짜와 한국시간의 독립 표기
- 공식 구단 쿼리와 일반 Texans 쿼리를 분리한 뉴스 수집
- URL·제목·유사도·게시 시각 기반 중복 제거와 키워드 우선순위
- 첫 화면 영역별 8건, 같은 화면에서 더 보기
- localStorage 읽음/숨김/북마크/NEW 상태
- network-first 데이터 갱신과 오프라인 캐시를 포함한 PWA
- 출처별 실패 격리, 직전 정상 데이터 보존, 상태 기록
- KST 07:00·12:00·18:00·23:00 수집 및 공식 GitHub Pages 배포 워크플로
- Automate 07:30·18:30 알림용 `status.json`

## 구조

```text
my-daily-briefing/
├─ .github/workflows/       # 수집·배포와 소스 배포 워크플로
├─ collector/               # 정책, RSS, NFL 수집 및 통합
├─ config/settings.json     # 중앙 설정과 활성 출처
├─ data/                    # 최신 정상 JSON 원본
├─ docs/                    # 출처, Automate, 운영 매뉴얼
├─ public/                  # GitHub Pages에 배포할 정적 PWA
│  ├─ assets/               # CSS와 JavaScript
│  ├─ data/                 # 브라우저가 읽는 JSON
│  └─ icons/                # PWA 아이콘
├─ scripts/                 # 데이터 검증과 아이콘 생성
└─ tests/                   # 네트워크 비의존 단위 테스트
```

## 빠른 시작

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m collector
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe scripts\validate_data.py
node scripts\check_responsive.mjs
python -m http.server 8000 --directory public
```

반응형 검증 스크립트는 설치된 Edge 또는 Chrome을 사용해 자체 임시 서버를 열고 5개 뷰포트와 핵심 상호작용을 검사한다. `http://localhost:8000`에서 수동으로도 확인할 수 있다. 자세한 내용은 [운영 매뉴얼](docs/OPERATIONS.md)을 참고한다.

## GitHub 배포

배포 소스는 저장소 `Settings → Pages → Build and deployment → Source`의 `GitHub Actions`다. 운영 중 수동 갱신은 [Collect data and deploy Pages](https://github.com/JYun-1-1/my-daily-briefing/actions/workflows/collect-and-deploy.yml)에서 `Run workflow`를 눌러 `main`으로 실행한다. 소스를 수정한 뒤 `main`에 push하면 소스 배포 워크플로가 실행된다. 두 워크플로는 같은 대기열에서 한 번에 하나씩 실행된다.

두 워크플로 모두 GitHub의 공식 Pages artifact/deploy action을 사용한다. 별도 PAT와 저장소 Secret은 필요 없다. 예약 수집이 만든 커밋에 의존하지 않고 같은 실행에서 Pages를 직접 배포한다.

## 데이터와 출처

활성/제외 출처와 이유는 [데이터 출처 검토 기록](docs/SOURCES.md)에 정리했다. 현재 활성 핵심 출처는 한국은행 공식 HTML·RSS, Federal Reserve 공식 calendar·statement·RSS, Google News 검색 RSS, nflverse 공개 CSV다.

금리 전망은 한국은행 조건부 전망, 연준 SEP, 전문가 설문, 기관 분석 및 인터뷰를 원문 제목과 링크로 제공한다. 원문의 대상 회의를 공식 일정에서 확인할 수 있을 때만 ‘다음 회의’로 표시한다. 기사와 키워드를 근거로 확률을 계산하지 않는다. 국가별 기본 표시 수와 보관 상한은 설정 파일의 forecasts 항목에서 바꿀 수 있다.

## Automate

[Automate 설정 매뉴얼](docs/AUTOMATE.md)의 19개 블록으로 한국시간 07:30과 18:30에 확인한다. 마지막 알림의 갱신 시각을 원자 변수에 저장하고, 해당 회차의 기준 시각보다 오래된 응답은 건너뛴다.

## 무료 운영 범위와 제한

공개 저장소의 GitHub Actions·Pages 무료 할당량과 외부 공개 피드가 유지되는 범위에서 월 운영비 0원 구성이 가능하다. 다음은 보장하지 않는다.

- GitHub Actions 예약 시각의 정각 실행
- 외부 RSS·HTML 구조와 Google News 중계 링크의 영구 안정성
- Android 절전 정책 하의 정확한 알림 시각
- 기기 간 읽음/북마크 동기화
- 공식 발표 전 다음 연도 금리 일정 또는 확정 전 NFL 경기 시각
- nflverse 일정 CSV는 실시간 경기 피드가 아니다. 시작 시각이 지났지만 결과가 제공되지 않은 경기는 잠시 ‘결과 확인 중’으로 표시된다.

## 테스트

- Python 구문 검사와 네트워크 비의존 단위 테스트
- 실제 정책·경기·뉴스 출처 수집 및 전체 실패 시 데이터 보존
- 생성 JSON과 공개 JSON 동일성, URL, 금리 형식, XSS 문자열 검증
- JavaScript와 서비스 워커 구문 검사
- 360, 390, 412, 768, 1280px에서 카드 넘침과 줄바꿈, 긴 금리 범위, 플레이오프, 연장전, 무승부, 시간 미정, 오프시즌, 진행 중 표시를 검사한다. 이와 함께 뉴스 확장, 북마크, 읽음 상태, 일정 열기, 오프라인 PWA를 검사한다.

