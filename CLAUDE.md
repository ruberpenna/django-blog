# Pennatic Blog (django_blog)

개인 블로그 https://blog.pennatic.info/ — 이 PC(Windows 11)가 운영 서버입니다.
사용자와는 **한국어로** 대화합니다. 커밋은 작업 보고 후 사용자가 승인("ㅇㅇ")하면 `master`에 바로 커밋하고 `origin`(github.com/ruberpenna/django-blog)으로 push 합니다.

## 구성

- Django 5.2 LTS, Python 3.12, 가상환경 `myvenv\` (패키지: `requirements.txt`)
- 에디터: django-summernote 0.8.20 (iframe 모드), 사진 처리: Pillow
- 앱은 `blog\` 하나, 설정은 `mysite\settings.py` (값은 `.env` 에서 읽음, `.env` 는 git 관리 밖)
  - `.env` 키: `DJANGO_SECRET_KEY`, `DJANGO_DEBUG`, `DJANGO_HTTPS`, `DJANGO_ALLOWED_HOSTS`, `DB_HOST/PORT/NAME/USER/PASSWORD`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`
  - `DJANGO_HTTPS` 가 켜져 있으면 `CSRF_TRUSTED_ORIGINS` 가 `ALLOWED_HOSTS` 로부터 만들어짐 → 도메인을 바꾸면 `.env` 의 `DJANGO_ALLOWED_HOSTS` 도 바꿔야 함 (안 바꾸면 Bad Request 400)

### 요청 경로

```
인터넷 → Cloudflare 프록시 (HTTPS) → NPM (192.168.0.33) → Caddy :8123 (서비스 blog-caddy, /static /media 직접 제공)
       → Waitress 127.0.0.1:8000 (서비스 blog-waitress, NSSM)
```

- Cloudflare: `blog.pennatic.info` 는 `pennatic.info` 로 가는 CNAME, 프록시 켜짐(주황 구름). 2026-11-08 `django.` → `blog.` 로 변경
  - SSL 모드가 Flexible 이라 NPM 까지는 http 로 들어옴 → Caddy 가 `X-Forwarded-Proto https` 를 넣어 줌 (sitemap/RSS/canonical 주소용)
  - SSL 모드 등 영역 전체 설정은 같은 도메인의 다른 서비스 50여 개에도 적용되므로 사용자에게 묻지 않고 바꾸지 말 것
- Caddy 는 NPM(192.168.0.33)과 Cloudflare IP 대역만 신뢰하고 `X-Real-IP` 로 실제 방문자 IP 를 넘김 (`views.get_client_ip`). Cloudflare 대역이 바뀌면 `deploy\Caddyfile` 도 수정
- NPM 과 Cloudflare 가 정적 파일을 캐시하므로 CSS 를 바꾸면 `base.html` 의 `blog.css?v=N` 숫자를 올릴 것

### DB

- PostgreSQL 15 @ 192.168.0.27, 블로그 전용 계정 `blog_app` / DB `blog`
- 같은 서버의 `guacamole` DB 는 건드리지 말 것
- 5432 포트는 외부에 닫혀 있음. 외부에서는 Tailscale 로 접속 (이 PC가 192.168.0.0/24 서브넷 라우터)

## 자주 쓰는 명령

```bat
myvenv\Scripts\python.exe manage.py test blog        :: 테스트 (약 2분, 66개)
myvenv\Scripts\python.exe manage.py collectstatic --noinput
nssm restart blog-waitress                            :: 코드 변경 반영 (mr_ku 계정도 가능)
myvenv\Scripts\python.exe manage.py healthcheck --dry-run
myvenv\Scripts\python.exe manage.py telegram_setup --test
```

- `nssm` 은 PATH 에 없을 수 있음: `C:\Users\mr_ku\AppData\Local\Microsoft\WinGet\Packages\NSSM.NSSM_Microsoft.Winget.Source_8wekyb3d8bbwe\nssm-2.24-101-g897c7ad\win64\nssm.exe`
- 전체 업데이트: `deploy\update.bat` (git pull → pip → collectstatic → migrate → 서비스 재시작)
- DB 구조를 바꾸기 전에는 `deploy\backup_db.ps1` 로 백업
- 서비스 설정 변경, 작업 스케줄러 등록 등 관리자 권한이 필요한 일은 스크립트를 만들어 사용자에게 실행을 부탁함
- 로그(`logs\*.log`)는 한글이 시스템 코드페이지로 저장됨 → PowerShell 에서 `Get-Content -Encoding Default`

## 코드 규칙

- 주석, 커밋 메시지, 화면 문구는 한국어
- 글 공개 범위는 `Post.objects.visible_to(user)` 한 곳에서 판단 (발행된 글, 비공개 글은 로그인 사용자만). 목록/검색/사이드바/sitemap 모두 이걸 사용
- 카테고리 이름 정리는 `resolve_category()`, 사용 중인 카테고리 목록은 `category_names()`
- 업로드 테스트는 임시 `MEDIA_ROOT` 를 써서 실제 `media\` 를 더럽히지 않게 할 것
- `media\` 는 git 관리 밖 (백업 스크립트가 따로 복사)

## 완료된 작업 (2026-10 ~ 2026-12)

- 운영 배포: Waitress + Caddy + NSSM 서비스, NPM 연동, 파비콘
- Django 2.0 → 5.2 LTS, Python 3.9 → 3.12 업그레이드
- 카테고리: 필터, 모바일 카테고리 바, 글쓰기 중 새 카테고리 추가, 이름 변경/합치기(`/categories/`)
- SEO: 메타 태그, Open Graph(첫 사진 또는 유튜브 썸네일), sitemap.xml, robots.txt
- 승인 대기 글/비공개 글은 로그인 사용자만 보임, 비공개 전환 버튼
- 다크 모드 (시스템 설정 연동 + 전환 버튼)
- 댓글: 텔레그램 알림(@pennatic_blog_bot), 스팸 방지(숨김 입력칸, 작성 시간 검사, IP별 횟수 제한, 링크 제한)
- 조회수(로그인 사용자·중복 제외), 인기 글 사이드바
- 사진 업로드 20MB 허용, 긴 변 1920px 자동 축소, EXIF(GPS) 제거
- 유튜브 공유 링크 넣기 지원(`blog/static/js/summernote-video.js`), 재생 오류 153 수정(Referrer-Policy)
- 글 목록 썸네일: 본문 첫 사진/유튜브 영상, 사진은 `media\thumbs\` 에 400px 썸네일 생성
- DB 자동 백업: 매일 04:00 (작업 `blog-db-backup`) → `G:\blog_backups` + `D:\OneDrive\DEV\django_blog_backup\auto`
- 상태 감시: 5분마다 + 부팅 3분 뒤 (작업 `blog-healthcheck`, SYSTEM) → 멈춘 서비스 재시작, 텔레그램 알림(🚨 장애 / ✅ 복구 / 🔧 자동 재시작 / 🔄 재부팅)
- 서비스 2개: 지연된 자동 시작 + 실패 시 1분 뒤 재시작 (G: 가 외장 디스크라 부팅 직후 실패했던 문제 대응)
- 보안: DB 전용 계정, 5432 외부 차단, Tailscale, SSH 키 인증만 + 방화벽 범위 제한 + 공유기 22번 포워딩 제거, Guest 계정 끔
- 본컴(192.168.0.30)에서 VS Code Remote-SSH 접속 (별칭 `blog-server`, Tailscale 경유 `blog-server-ts`)
- DHCP 고정 할당: .24(이 PC) / .27(DB) / .33(NPM)
- RSS 피드 `/feed/` (공개 글 최근 20개, `blog/feeds.py`)
- 구글 서치 콘솔, 네이버 서치어드바이저 소유확인 (구글: `/googleba2211aaa30cb51b.html`, 네이버: `base.html` 메타 태그. 지우면 소유확인이 풀림)
- 이 서버의 DNS 를 Pi-hole 에서 공유기(192.168.0.1)/KT(168.126.63.1)로 변경 (2026-12-23)
- Cloudflare 프록시 뒤에서 방문자 IP 가 Cloudflare IP 로 잡히던 문제 수정 (2026-12-23, 댓글 횟수 제한·조회수 중복 제외용)

## 남은 작업

- [ ] **이 서버 → Pi-hole(192.168.0.39) 연결 안 됨** (2026-11-08 확인): DNS 를 바꿔서 급하지는 않음. 다른 기기에서는 접속되는데 이 서버에서만 ping/53/80/22 모두 응답 없음, ARP 는 정상. 파이 쪽 방화벽/fail2ban 이 0.24 를 차단했을 가능성 → 파이에서 `iptables -S`, `nft list ruleset`, `fail2ban-client status`, `ip route` 확인 필요
- [ ] 공유기에서 Pi-hole(MAC `B8:27:EB:61:42:A3`)도 192.168.0.39 로 DHCP 고정 할당
- [ ] (선택) 상태 감시에 Pi-hole DNS 응답 확인 추가 (Uptime Kuma 가 같은 파이에 있어 파이 장애는 스스로 알릴 수 없음)
- [ ] (선택) 예전 주소 `django.pennatic.info` → `blog.pennatic.info` 리다이렉트 (Cloudflare 레코드 + NPM 설정)
- [ ] 구글/네이버에 `sitemap.xml` 제출, 네이버에 RSS(`/feed/`) 제출했는지 확인 (소유확인은 완료)
- [ ] (선택) 글에서 빠진 업로드 사진 정리 도구
- [ ] `postgres` DB 에 남은 옛 블로그 테이블 13개 정리: postgres 슈퍼유저 비밀번호를 찾으면 진행 (사용자가 보류 결정)
- [ ] 휴지통 비우기 (옛 가상환경 `myvenv39`, 압축본은 OneDrive 에 백업됨)
