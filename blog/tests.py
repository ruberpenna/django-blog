import os
import time
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from django.core import signing
from django.core.cache import cache

from .models import Post


def comment_data(author='방문자', text='좋은 글이네요', seconds_ago=10, **extra):
    """정상 사용자가 폼을 열고 seconds_ago 초 뒤 제출한 댓글 데이터"""
    import time
    data = {'author': author, 'text': text, 'leave_blank': '',
            'ts': signing.dumps(time.time() - seconds_ago, salt='comment-form')}
    data.update(extra)
    return data


# 승인 대기 글은 로그인한 사용자만 볼 수 있음
class DraftVisibilityTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('tester', password='test-pass-123')
        self.published = Post.objects.create(
            author=self.user, title='발행 글', text='<p>본문</p>', ctg='기타',
            published_date=timezone.now() - timedelta(days=1))
        self.draft = Post.objects.create(
            author=self.user, title='대기 글', text='<p>본문</p>', ctg='기타')

    def test_anonymous_sees_published(self):
        res = self.client.get(reverse('post_detail', kwargs={'pk': self.published.pk}))
        self.assertEqual(res.status_code, 200)

    def test_anonymous_cannot_see_draft(self):
        res = self.client.get(reverse('post_detail', kwargs={'pk': self.draft.pk}))
        self.assertEqual(res.status_code, 404)

    def test_anonymous_cannot_comment_on_draft(self):
        res = self.client.get(reverse('add_comment_to_post', kwargs={'pk': self.draft.pk}))
        self.assertEqual(res.status_code, 404)
        res = self.client.post(reverse('add_comment_to_post', kwargs={'pk': self.draft.pk}),
                               comment_data('spam', 'spam'))
        self.assertEqual(res.status_code, 404)
        self.assertEqual(self.draft.comments.count(), 0)

    def test_logged_in_sees_draft(self):
        self.client.force_login(self.user)
        res = self.client.get(reverse('post_detail', kwargs={'pk': self.draft.pk}))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, '<meta name="robots" content="noindex">')

    def test_draft_not_in_sitemap(self):
        res = self.client.get('/sitemap.xml')
        self.assertContains(res, reverse('post_detail', kwargs={'pk': self.published.pk}))
        self.assertNotContains(res, reverse('post_detail', kwargs={'pk': self.draft.pk}))

    def test_search_engine_verification(self):
        res = self.client.get('/googleba2211aaa30cb51b.html')
        self.assertEqual(res.content.decode(), 'google-site-verification: googleba2211aaa30cb51b.html')
        self.assertContains(self.client.get('/'), '<meta name="naver-site-verification"')


# 새 댓글 텔레그램 알림
class CommentNotifyTests(TestCase):
    def setUp(self):
        cache.clear()
        user = User.objects.create_user('tester', password='test-pass-123')
        self.post = Post.objects.create(
            author=user, title='알림 글', text='<p>본문</p>', ctg='기타',
            published_date=timezone.now() - timedelta(days=1))

    def add_comment(self):
        # 백그라운드 스레드 대신 바로 실행해서 결과 확인
        with mock.patch('blog.notify.threading.Thread') as thread:
            thread.side_effect = lambda target, args, daemon: mock.Mock(start=lambda: target(*args))
            return self.client.post(reverse('add_comment_to_post', kwargs={'pk': self.post.pk}),
                                    comment_data())

    @override_settings(TELEGRAM_BOT_TOKEN='123:abc', TELEGRAM_CHAT_ID='42')
    def test_sends_message_on_new_comment(self):
        with mock.patch('blog.notify.telegram_api') as api:
            res = self.add_comment()
        self.assertEqual(res.status_code, 302)
        api.assert_called_once()
        method, params = api.call_args[0]
        self.assertEqual(method, 'sendMessage')
        self.assertEqual(params['chat_id'], '42')
        self.assertIn('알림 글', params['text'])
        self.assertIn('방문자', params['text'])
        self.assertIn(f'/post/{self.post.pk}/', params['text'])

    @override_settings(TELEGRAM_BOT_TOKEN='', TELEGRAM_CHAT_ID='')
    def test_disabled_without_settings(self):
        with mock.patch('blog.notify.telegram_api') as api:
            res = self.add_comment()
        self.assertEqual(res.status_code, 302)
        api.assert_not_called()

    @override_settings(TELEGRAM_BOT_TOKEN='123:abc', TELEGRAM_CHAT_ID='42')
    def test_comment_saved_even_if_telegram_fails(self):
        with mock.patch('blog.notify.telegram_api', side_effect=OSError('network down')):
            res = self.add_comment()
        self.assertEqual(res.status_code, 302)
        self.assertEqual(self.post.comments.count(), 1)


# 댓글 스팸 방지
@override_settings(TELEGRAM_BOT_TOKEN='', TELEGRAM_CHAT_ID='')
class CommentSpamTests(TestCase):
    def setUp(self):
        cache.clear()
        user = User.objects.create_user('tester', password='test-pass-123')
        self.post = Post.objects.create(
            author=user, title='스팸 테스트 글', text='<p>본문</p>', ctg='기타',
            published_date=timezone.now() - timedelta(days=1))
        self.url = reverse('add_comment_to_post', kwargs={'pk': self.post.pk})

    def post_comment(self, data, ip='8.8.4.4'):
        # 운영 구조(NPM -> Caddy)처럼 X-Forwarded-For 마지막에 내부 프록시 주소가 붙음
        return self.client.post(self.url, data, HTTP_X_FORWARDED_FOR=f'{ip}, 192.168.0.5')

    def test_form_has_hidden_fields(self):
        res = self.client.get(self.url)
        self.assertContains(res, 'name="leave_blank"')
        self.assertNotContains(res, 'name="website"')
        self.assertContains(res, 'name="ts"')

    def test_normal_comment_saved(self):
        res = self.post_comment(comment_data())
        self.assertEqual(res.status_code, 302)
        self.assertEqual(self.post.comments.count(), 1)

    def test_honeypot_silently_dropped(self):
        res = self.post_comment(comment_data(leave_blank='http://spam.example'))
        self.assertEqual(res.status_code, 302)  # 봇에게는 성공처럼 보임
        self.assertEqual(self.post.comments.count(), 0)

    def test_too_fast_rejected(self):
        res = self.post_comment(comment_data(seconds_ago=1))
        self.assertContains(res, '너무 빨리')
        self.assertEqual(self.post.comments.count(), 0)

    def test_missing_or_forged_timestamp_rejected(self):
        self.assertContains(self.post_comment(comment_data(ts='')), '새로고침')
        self.assertContains(self.post_comment(comment_data(ts='123:forged')), '새로고침')
        self.assertEqual(self.post.comments.count(), 0)

    def test_too_many_links_rejected(self):
        text = 'http://a.example http://b.example www.c.example'
        res = self.post_comment(comment_data(text=text))
        self.assertContains(res, '링크는 2개까지')
        self.assertEqual(self.post.comments.count(), 0)
        self.assertEqual(self.post_comment(comment_data(text='http://a.example 참고')).status_code, 302)

    def test_rate_limit_per_ip(self):
        for i in range(3):
            self.assertEqual(self.post_comment(comment_data(text=f'댓글 {i}')).status_code, 302)
        res = self.post_comment(comment_data(text='네 번째'))
        self.assertEqual(res.status_code, 429)
        self.assertContains(res, '10분 뒤', status_code=429)
        # 다른 IP 는 영향 없음
        self.assertEqual(self.post_comment(comment_data(), ip='1.0.0.1').status_code, 302)
        self.assertEqual(self.post.comments.count(), 4)

    def test_spoofed_forwarded_for_does_not_bypass_limit(self):
        # 방문자가 X-Forwarded-For 앞쪽에 가짜 IP 를 넣어도 실제 IP(오른쪽)로 집계
        for i in range(3):
            self.post_comment(comment_data(text=f'댓글 {i}'), ip=f'5.5.5.{i}, 8.8.4.4')
        res = self.post_comment(comment_data(), ip='1.2.3.4, 8.8.4.4')
        self.assertEqual(res.status_code, 429)

    def test_real_ip_header_preferred(self):
        # 운영에서는 Caddy 가 X-Real-IP 로 실제 IP 를 전달 (Waitress 가 X-Forwarded-For 를 지움)
        for i in range(3):
            self.client.post(self.url, comment_data(text=f'댓글 {i}'), HTTP_X_REAL_IP='8.8.8.8')
        res = self.client.post(self.url, comment_data(), HTTP_X_REAL_IP='8.8.8.8')
        self.assertEqual(res.status_code, 429)
        res = self.client.post(self.url, comment_data(), HTTP_X_REAL_IP='1.1.1.1')
        self.assertEqual(res.status_code, 302)

    def test_www_link_counted_once(self):
        # https://www. 형태도 링크 1개로 셈 (2개까지 허용)
        text = 'https://www.a.example 와 https://www.b.example 참고'
        self.assertEqual(self.post_comment(comment_data(text=text)).status_code, 302)
        text += ' www.c.example'
        self.assertContains(self.post_comment(comment_data(text=text)), '링크는 2개까지')

    def test_error_rerender_gets_fresh_timestamp(self):
        # 만료/위조 ts 로 실패해도 다시 그린 폼에는 새 ts 가 들어가서, 그대로 재제출하면 성공
        import re as _re, time as _time
        past = _time.time() - 60 * 60 * 25
        with mock.patch('django.core.signing.time.time', return_value=past):  # 25시간 전에 연 폼
            expired = signing.dumps(past, salt='comment-form')
        res = self.post_comment(comment_data(ts=expired))
        self.assertContains(res, '새로고침')
        new_ts = _re.search(r'name="ts" value="([^"]+)"', res.content.decode()).group(1)
        self.assertNotEqual(new_ts, expired)
        # 사람이 다시 누르기까지 걸리는 시간만큼 지난 것처럼 처리
        with mock.patch('blog.forms.time.time', return_value=_time.time() + 5):
            res = self.post_comment(comment_data(ts=new_ts))
        self.assertEqual(res.status_code, 302)
        self.assertEqual(self.post.comments.count(), 1)

    def test_rate_limit_counts_atomically(self):
        # 판정은 incr 결과로: 4번째부터 차단되고 횟수는 계속 증가
        for i in range(3):
            self.assertEqual(self.post_comment(comment_data(text=f'댓글 {i}')).status_code, 302)
        for _ in range(2):
            self.assertEqual(self.post_comment(comment_data()).status_code, 429)
        self.assertEqual(cache.get('comment-rate:8.8.4.4'), 5)


# 조회수
class ViewCountTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('tester', password='test-pass-123')
        self.post = Post.objects.create(
            author=self.user, title='조회수 글', text='<p>본문</p>', ctg='기타',
            published_date=timezone.now() - timedelta(days=1))
        self.url = reverse('post_detail', kwargs={'pk': self.post.pk})

    def views(self):
        self.post.refresh_from_db()
        return self.post.view_count

    def test_counts_and_shows(self):
        res = self.client.get(self.url, HTTP_X_REAL_IP='8.8.8.8')
        self.assertEqual(self.views(), 1)
        self.assertContains(res, 'glyphicon-eye-open"></span> 1')

    def test_same_ip_counted_once_per_window(self):
        for _ in range(3):
            self.client.get(self.url, HTTP_X_REAL_IP='8.8.8.8')
        self.assertEqual(self.views(), 1)
        self.client.get(self.url, HTTP_X_REAL_IP='1.1.1.1')
        self.assertEqual(self.views(), 2)

    def test_logged_in_and_bots_not_counted(self):
        self.client.get(self.url, HTTP_USER_AGENT='Mozilla/5.0 (compatible; Googlebot/2.1)', HTTP_X_REAL_IP='8.8.8.8')
        self.client.get(self.url, HTTP_USER_AGENT='facebookexternalhit/1.1', HTTP_X_REAL_IP='1.1.1.1')
        self.client.force_login(self.user)
        self.client.get(self.url, HTTP_X_REAL_IP='9.9.9.9')
        self.assertEqual(self.views(), 0)

    def test_draft_not_counted(self):
        draft = Post.objects.create(author=self.user, title='대기', text='x', ctg='기타')
        self.client.get(reverse('post_detail', kwargs={'pk': draft.pk}))  # 비로그인 404
        draft.refresh_from_db()
        self.assertEqual(draft.view_count, 0)

    def test_popular_sidebar(self):
        other = Post.objects.create(author=self.user, title='덜 본 글', text='x', ctg='기타',
                                    published_date=timezone.now() - timedelta(days=2), view_count=1)
        Post.objects.filter(pk=self.post.pk).update(view_count=5)
        res = self.client.get('/', HTTP_USER_AGENT='Googlebot')
        popular = list(res.context['sidebar_popular'])
        self.assertEqual(popular, [self.post, other])
        self.assertContains(res, '인기 글')


# 비공개 글
class PrivatePostTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user('tester', password='test-pass-123')
        past = timezone.now() - timedelta(days=1)
        self.public = Post.objects.create(author=self.user, title='공개 글', text='<p>공개 본문</p>',
                                          ctg='기타', published_date=past)
        self.private = Post.objects.create(author=self.user, title='비밀 글', text='<p>비밀 본문</p>',
                                           ctg='비밀카테고리', published_date=past, is_private=True)
        self.detail = reverse('post_detail', kwargs={'pk': self.private.pk})
        self.toggle = reverse('post_toggle_private', kwargs={'pk': self.public.pk})

    def test_hidden_everywhere_for_anonymous(self):
        for url in ['/', '/srch/?kwd=비밀', '/srch/?ctg=비밀카테고리', '/sitemap.xml']:
            res = self.client.get(url)
            self.assertNotContains(res, '비밀 글', msg_prefix=url)
            self.assertNotContains(res, self.detail, msg_prefix=url)
        res = self.client.get('/')
        self.assertNotContains(res, '비밀카테고리')      # 사이드바 카테고리
        self.assertEqual(res.context['sidebar_total'], 1)
        self.assertEqual(self.client.get(self.detail).status_code, 404)
        self.assertEqual(self.client.get(reverse('add_comment_to_post', kwargs={'pk': self.private.pk})).status_code, 404)

    def test_not_counted(self):
        Post.objects.filter(pk=self.private.pk).update(view_count=0)
        self.client.get(self.detail, HTTP_X_REAL_IP='8.8.8.8')  # 404
        self.client.force_login(self.user)
        self.client.get(self.detail, HTTP_X_REAL_IP='8.8.8.8')  # 로그인 사용자는 원래 안 셈
        self.private.refresh_from_db()
        self.assertEqual(self.private.view_count, 0)

    def test_logged_in_sees_with_badge_and_button(self):
        self.client.force_login(self.user)
        res = self.client.get('/')
        self.assertContains(res, '비밀 글')
        self.assertContains(res, 'badge-private')
        res = self.client.get(self.detail)
        self.assertContains(res, '공개로 전환')
        self.assertContains(res, '<meta name="robots" content="noindex">')
        res = self.client.get(reverse('post_detail', kwargs={'pk': self.public.pk}))
        self.assertContains(res, '비공개로 전환')
        self.assertNotContains(self.client.get('/sitemap.xml'), self.detail)

    def test_button_hidden_for_anonymous(self):
        res = self.client.get(reverse('post_detail', kwargs={'pk': self.public.pk}))
        self.assertNotContains(res, '비공개로 전환')
        self.assertNotContains(res, self.toggle)

    def test_toggle(self):
        self.client.force_login(self.user)
        res = self.client.post(self.toggle)
        self.assertRedirects(res, reverse('post_detail', kwargs={'pk': self.public.pk}))
        self.public.refresh_from_db()
        self.assertTrue(self.public.is_private)
        self.client.post(self.toggle)
        self.public.refresh_from_db()
        self.assertFalse(self.public.is_private)

    def test_toggle_requires_login_and_post(self):
        res = self.client.post(self.toggle)
        self.assertEqual(res.status_code, 302)
        self.assertIn('/admin/login/', res['Location'])
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(self.toggle).status_code, 405)
        self.public.refresh_from_db()
        self.assertFalse(self.public.is_private)


# 글쓰기 카테고리 (기존 선택 / 새로 추가)
class PostCategoryTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('tester', password='test-pass-123')
        self.client.force_login(self.user)
        Post.objects.create(author=self.user, title='기존', text='x', ctg='자바',
                            published_date=timezone.now() - timedelta(days=1))

    def save(self, **data):
        base = {'title': '새 글', 'text': '<p>본문</p>', 'new_ctg': ''}
        base.update(data)
        return self.client.post(reverse('post_new'), base)

    def test_choices_are_used_categories_and_new(self):
        res = self.client.get(reverse('post_new'))
        self.assertContains(res, '<option value="자바">')
        self.assertContains(res, '새 카테고리 추가')
        for unused in ['정리글', '소스', '백업']:  # 쓰이지 않는 옛 기본 카테고리는 안 보임
            self.assertNotContains(res, f'<option value="{unused}">')

    def test_existing_category(self):
        self.assertEqual(self.save(ctg='자바').status_code, 302)
        self.assertEqual(Post.objects.get(title='새 글').ctg, '자바')

    def test_new_category_created_and_listed(self):
        self.assertEqual(self.save(ctg='__new__', new_ctg='  파이썬   팁 ').status_code, 302)
        self.assertEqual(Post.objects.get(title='새 글').ctg, '파이썬 팁')
        self.assertContains(self.client.get(reverse('post_new')), '<option value="파이썬 팁">')

    def test_new_category_requires_name(self):
        res = self.save(ctg='__new__', new_ctg='   ')
        self.assertContains(res, '새 카테고리 이름을 입력하세요')
        self.assertFalse(Post.objects.filter(title='새 글').exists())

    def test_new_category_matches_existing_case_insensitively(self):
        Post.objects.create(author=self.user, title='영문', text='x', ctg='Django')
        self.save(ctg='__new__', new_ctg='django')
        self.assertEqual(Post.objects.get(title='새 글').ctg, 'Django')

    def test_unknown_choice_rejected(self):
        res = self.save(ctg='없는카테고리')
        self.assertEqual(res.status_code, 200)
        self.assertFalse(Post.objects.filter(title='새 글').exists())

    def test_edit_keeps_current_category(self):
        post = Post.objects.get(title='기존')
        res = self.client.get(reverse('post_edit', kwargs={'pk': post.pk}))
        self.assertContains(res, '<option value="자바" selected>')


# 카테고리 관리 (이름 변경 / 합치기)
class CategoryManageTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('tester', password='test-pass-123')
        self.url = reverse('category_manage')
        past = timezone.now() - timedelta(days=1)
        for title, ctg, private in [('a', '기타', False), ('b', '메모', True), ('c', '메모', False)]:
            Post.objects.create(author=self.user, title=title, text='x', ctg=ctg,
                                published_date=past, is_private=private)
        Post.objects.create(author=self.user, title='draft', text='x', ctg='기타')  # 승인 대기

    def ctgs(self):
        return dict(Post.objects.values_list('title', 'ctg'))

    def test_requires_login(self):
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.client.post(self.url, {'old': '기타', 'new': '해킹'})
        self.assertNotIn('해킹', self.ctgs().values())

    def test_lists_all_categories_with_counts(self):
        self.client.force_login(self.user)
        res = self.client.get(self.url)
        self.assertContains(res, '글 2개', count=2)  # 기타(공개+대기), 메모(비공개+공개)
        self.assertContains(self.client.get('/'), 'glyphicon-tags')  # 상단 메뉴 링크

    def test_rename(self):
        self.client.force_login(self.user)
        res = self.client.post(self.url, {'old': '기타', 'new': '  잡동사니 '}, follow=True)
        self.assertEqual(self.ctgs(), {'a': '잡동사니', 'b': '메모', 'c': '메모', 'draft': '잡동사니'})
        self.assertContains(res, "&#x27;기타&#x27; → &#x27;잡동사니&#x27; 로 바꿨습니다. (글 2개)")

    def test_merge_into_existing_case_insensitive(self):
        Post.objects.filter(ctg='메모').update(ctg='Memo')
        self.client.force_login(self.user)
        res = self.client.post(self.url, {'old': '기타', 'new': 'memo'}, follow=True)
        self.assertEqual(set(self.ctgs().values()), {'Memo'})
        self.assertContains(res, '합쳤습니다')

    def test_invalid_inputs(self):
        self.client.force_login(self.user)
        before = self.ctgs()
        for data, msg in [({'old': '기타', 'new': '  '}, '새 이름을 입력하세요'),
                          ({'old': '없는것', 'new': 'x'}, '찾을 수 없습니다'),
                          ({'old': '기타', 'new': 'x' * 51}, '너무 깁니다'),
                          ({'old': '기타', 'new': '기타'}, '이름이 같아서')]:
            self.assertContains(self.client.post(self.url, data, follow=True), msg)
        self.assertEqual(self.ctgs(), before)


# 에디터 이미지 업로드 크기 제한 (20MB). 업로드 파일은 임시 폴더에 저장하고 끝나면 삭제
class AttachmentSizeTests(TestCase):
    def setUp(self):
        import shutil, tempfile
        media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, media, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=media)
        override.enable()
        self.addCleanup(override.disable)

    def upload(self, size):
        from django.core.files.uploadedfile import SimpleUploadedFile
        user = User.objects.create_user(f'u{size}', password='test-pass-123')
        self.client.force_login(user)
        if size <= 20 * 1024 * 1024:
            # 진짜 JPEG (노이즈라 압축이 거의 안 돼서 큼). 이미지 검사를 통과해야 하므로
            import io, os as _os
            from PIL import Image
            side = 2400
            buf = io.BytesIO()
            Image.frombytes('RGB', (side, side), _os.urandom(side * side * 3)).save(buf, 'JPEG', quality=100)
            data = buf.getvalue()
            self.assertGreater(len(data), 4 * 1024 * 1024)
        else:
            data = b'\xff' * size
        f = SimpleUploadedFile('photo.jpg', data, content_type='image/jpeg')
        return self.client.post('/summernote/upload_attachment/', {'files': [f]})

    def test_phone_photo_size_allowed(self):
        res = self.upload(5 * 1024 * 1024)
        self.assertEqual(res.status_code, 200, res.content[:200])
        self.assertIn('/media/', res.json()['files'][0]['url'])

    def test_over_limit_rejected(self):
        res = self.upload(21 * 1024 * 1024)
        self.assertNotEqual(res.status_code, 200)


# 에디터 사진 자동 줄이기 + EXIF(위치 정보) 제거
class ImageShrinkTests(TestCase):
    def setUp(self):
        import shutil, tempfile
        media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, media, ignore_errors=True)
        override = override_settings(MEDIA_ROOT=media)
        override.enable()
        self.addCleanup(override.disable)
        self.client.force_login(User.objects.create_user('tester', password='test-pass-123'))

    def make(self, fmt, size, exif=None, mode='RGB'):
        import io
        from PIL import Image
        buf = io.BytesIO()
        img = Image.new(mode, size, 'orange' if mode == 'RGB' else 0)
        kwargs = {'exif': exif} if exif is not None else {}
        img.save(buf, fmt, **kwargs)
        return buf.getvalue()

    def gps_exif(self, orientation=1):
        from PIL import Image
        exif = Image.Exif()
        exif[0x0112] = orientation            # Orientation
        exif[0x010F] = 'TestPhone'            # Make
        exif.get_ifd(0x8825)[2] = (37.0, 30.0, 0.0)  # GPSLatitude
        return exif

    def upload(self, data, name):
        from django.core.files.uploadedfile import SimpleUploadedFile
        res = self.client.post('/summernote/upload_attachment/', {'files': [SimpleUploadedFile(name, data)]})
        self.assertEqual(res.status_code, 200, res.content[:200])
        from django_summernote.models import Attachment
        return Attachment.objects.latest('pk')

    def open_saved(self, att):
        import io
        from PIL import Image
        att.file.open('rb')
        img = Image.open(io.BytesIO(att.file.read()))
        att.file.close()
        return img

    def test_large_jpeg_shrunk_and_exif_removed(self):
        att = self.upload(self.make('JPEG', (4000, 3000), self.gps_exif().tobytes()), 'photo.jpg')
        img = self.open_saved(att)
        self.assertEqual(img.size, (1920, 1440))
        self.assertEqual(len(img.getexif()), 0)

    def test_orientation_applied(self):
        # 회전 정보 6 = 90도 회전해서 봐야 하는 세로 사진
        att = self.upload(self.make('JPEG', (3000, 2000), self.gps_exif(orientation=6).tobytes()), 'v.jpg')
        self.assertEqual(self.open_saved(att).size, (1280, 1920))

    def test_small_image_without_exif_untouched(self):
        data = self.make('PNG', (800, 600))
        att = self.upload(data, 'small.png')
        att.file.open('rb')
        self.assertEqual(att.file.read(), data)
        att.file.close()

    def test_large_png_resized_keeps_png(self):
        att = self.upload(self.make('PNG', (3000, 1000)), 'wide.png')
        img = self.open_saved(att)
        self.assertEqual((img.format, img.size), ('PNG', (1920, 640)))

    def test_gif_untouched(self):
        att = self.upload(self.make('GIF', (3000, 3000), mode='P'), 'anim.gif')
        self.assertEqual(self.open_saved(att).size, (3000, 3000))

    def test_non_image_rejected(self):
        # Pillow 가 있으면 에디터 업로드는 이미지만 허용 (html 같은 파일 업로드 차단)
        from django.core.files.uploadedfile import SimpleUploadedFile
        for name, data in [('file.pdf', b'%PDF-1.4 not an image'), ('x.html', b'<script>alert(1)</script>')]:
            res = self.client.post('/summernote/upload_attachment/', {'files': [SimpleUploadedFile(name, data)]})
            self.assertEqual(res.status_code, 400, name)


# 에디터 유튜브 주소 보완 스크립트
class SummernoteVideoScriptTests(TestCase):
    def test_editor_iframe_loads_script(self):
        self.client.force_login(User.objects.create_user('tester', password='test-pass-123'))
        res = self.client.get(reverse('django_summernote-editor', kwargs={'id': 'id_text'}))
        self.assertContains(res, '/static/js/summernote-video.js')

    def test_video_iframe_kept_in_post(self):
        user = User.objects.create_user('writer', password='test-pass-123')
        iframe = '<iframe frameborder="0" src="//www.youtube.com/embed/dQw4w9WgXcQ" width="640" height="360"></iframe>'
        post = Post.objects.create(author=user, title='영상', text=f'<p>{iframe}</p>', ctg='기타',
                                   published_date=timezone.now() - timedelta(days=1))
        self.assertContains(self.client.get(reverse('post_detail', kwargs={'pk': post.pk})),
                            'src="//www.youtube.com/embed/dQw4w9WgXcQ"')

    def test_referrer_policy_allows_youtube_embed(self):
        # same-origin 이면 유튜브가 출처를 못 받아 오류 153. 사이트 주소만 전달하는 정책이어야 함
        res = self.client.get('/')
        self.assertEqual(res['Referrer-Policy'], 'strict-origin-when-cross-origin')


# 상태 감시 (healthcheck): 실제 서비스/텔레그램 대신 가짜로 바꿔서 상황별 알림 확인
class HealthcheckTests(TestCase):
    def setUp(self):
        import tempfile
        from blog.management.commands import healthcheck as hc
        self.hc = hc
        tmp = tempfile.mkdtemp()
        patches = [
            mock.patch.object(hc, 'STATE_FILE', os.path.join(tmp, 'state.json')),
            mock.patch.object(hc, 'boot_time', return_value='2026-11-01T00:00:00'),
            mock.patch.object(hc.time, 'sleep'),
            mock.patch.object(hc, 'send_telegram'),
            mock.patch.object(hc.subprocess, 'run'),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.sent = hc.send_telegram
        self.down = set()           # 응답하지 않는 주소
        self.service = 'RUNNING'
        mock.patch.object(hc, 'check', side_effect=lambda url: 'URLError: refused' if url in self.down else None).start()
        mock.patch.object(hc, 'service_state', side_effect=lambda name: self.service).start()
        self.addCleanup(mock.patch.stopall)

    def run_check(self):
        from io import StringIO
        from django.core.management import call_command
        self.sent.reset_mock()
        call_command('healthcheck', stdout=StringIO())
        return [c.args[0] for c in self.sent.call_args_list]

    def test_ok_sends_nothing(self):
        self.assertEqual(self.run_check(), [])

    def test_outage_alert_once_then_hourly_then_recovery(self):
        self.down = {'http://127.0.0.1:8123/', 'https://blog.pennatic.info/'}
        msgs = self.run_check()
        self.assertEqual(len(msgs), 1)
        self.assertIn('장애', msgs[0])
        self.assertIn('Caddy', msgs[0])
        self.assertEqual(self.run_check(), [])  # 5분 뒤: 다시 알리지 않음
        with mock.patch.object(self.hc.time, 'time', return_value=time.time() + 3700):
            msgs = self.run_check()  # 1시간 뒤: 한 번 더
        self.assertEqual(len(msgs), 1)
        self.assertIn('계속', msgs[0])
        self.down = set()
        msgs = self.run_check()
        self.assertEqual(len(msgs), 1)
        self.assertIn('복구', msgs[0])

    def test_stopped_service_restarted_and_reported(self):
        self.down = {'http://127.0.0.1:8000/', 'http://127.0.0.1:8123/', 'https://blog.pennatic.info/'}
        self.service = 'STOPPED'
        def start(cmd, **kw):  # sc start 하면 다시 응답
            if cmd[:2] == ['sc.exe', 'start']:
                self.down = set()
        self.hc.subprocess.run.side_effect = start
        msgs = self.run_check()
        started = [c.args[0][2] for c in self.hc.subprocess.run.call_args_list if c.args[0][:2] == ['sc.exe', 'start']]
        self.assertEqual(started, ['blog-waitress', 'blog-caddy'])
        self.assertEqual(len(msgs), 1)  # 다시 켜서 정상이면 "자동으로 다시 켰음" 만 알림
        self.assertIn('자동으로 다시 켰습니다', msgs[0])

    def test_reboot_detected(self):
        self.run_check()
        self.hc.boot_time.return_value = '2026-11-02T03:23:13'
        msgs = self.run_check()
        self.assertEqual(len(msgs), 1)
        self.assertIn('재부팅', msgs[0])


# 목록 썸네일: 본문에서 먼저 나오는 사진 또는 유튜브 영상
class ThumbnailTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('tester', password='test-pass-123')

    def post(self, text):
        return Post.objects.create(author=self.user, title='글', text=text, ctg='기타',
                                   published_date=timezone.now() - timedelta(days=1))

    def test_image_and_video(self):
        self.assertIsNone(self.post('<p>글만 있음</p>').thumbnail())
        img = self.post('<p><img style="width: 50%;" src="/media/a.jpg?x=1&amp;y=2"></p>')
        self.assertEqual(img.thumbnail(), {'url': '/media/a.jpg?x=1&y=2', 'video': False})
        video = self.post('<iframe frameborder="0" src="//www.youtube.com/embed/R-vRWwaZTiU" width="640"></iframe>')
        self.assertEqual(video.thumbnail(),
                         {'url': 'https://i.ytimg.com/vi/R-vRWwaZTiU/hqdefault.jpg', 'video': True})
        self.assertEqual(video.first_image(), 'https://i.ytimg.com/vi/R-vRWwaZTiU/hqdefault.jpg')

    def test_first_one_wins_and_skips_inline_data(self):
        both = self.post('<iframe src="https://www.youtube.com/embed/EPy4dzOTHgM"></iframe><img src="/media/b.jpg">')
        self.assertTrue(both.thumbnail()['video'])
        inline = self.post('<img src="data:image/png;base64,AAAA"><img src="/media/c.png">')
        self.assertEqual(inline.thumbnail()['url'], '/media/c.png')

    def test_list_page(self):
        self.post('<p>썸네일 없는 글</p>')
        self.post('<iframe src="//www.youtube.com/embed/R-vRWwaZTiU"></iframe>')
        res = self.client.get('/')
        self.assertContains(res, 'class="post-card has-thumb"', count=1)
        self.assertContains(res, 'post-thumb is-video')
        self.assertContains(res, 'https://i.ytimg.com/vi/R-vRWwaZTiU/hqdefault.jpg')

    def test_list_thumbnail_file(self):
        import shutil, tempfile
        from PIL import Image
        media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, media, ignore_errors=True)
        with override_settings(MEDIA_ROOT=media, MEDIA_URL='/media/'):
            os.makedirs(os.path.join(media, 'django-summernote', 'd'))
            Image.new('RGBA', (1600, 1200), (255, 0, 0, 128)).save(os.path.join(media, 'django-summernote', 'd', 'big.png'))
            post = self.post('<img src="/media/django-summernote/d/big.png">')
            self.assertEqual(post.list_thumbnail()['url'], '/media/thumbs/django-summernote/d/big.jpg')
            with Image.open(os.path.join(media, 'thumbs', 'django-summernote', 'd', 'big.jpg')) as thumb:
                self.assertEqual(thumb.size, (400, 300))
            # 없는 파일, media 밖, 외부 주소는 원래 주소 그대로
            for url in ['/media/none.jpg', '/media/../manage.py', 'https://example.com/a.jpg']:
                self.assertEqual(self.post(f'<img src="{url}">').list_thumbnail()['url'], url)


# RSS 피드: 공개 글만, 최신순, 절대 주소
class FeedTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('tester', password='test-pass-123')

    def post(self, title, days=1, **extra):
        data = {'text': '<p>본문</p>', 'ctg': '기타', 'published_date': timezone.now() - timedelta(days=days)}
        data.update(extra)
        return Post.objects.create(author=self.user, title=title, **data)

    def items(self):
        from xml.etree import ElementTree
        res = self.client.get('/feed/')
        self.assertEqual(res.status_code, 200)
        self.assertIn('application/rss+xml', res['Content-Type'])
        return ElementTree.fromstring(res.content).findall('./channel/item')

    def test_public_posts_only(self):
        self.post('예전 글', days=3)
        self.post('최근 글', days=1)
        self.post('비밀 글', is_private=True)
        self.post('승인 대기 글', published_date=None)
        self.post('예약 글', days=-1)
        expected = ['최근 글', '예전 글']
        self.assertEqual([i.findtext('title') for i in self.items()], expected)
        self.client.force_login(self.user)
        self.assertEqual([i.findtext('title') for i in self.items()], expected)

    def test_item_content(self):
        post = self.post('A & B', text='<p><img src="/media/a.jpg"></p><p>1 &lt; 2</p>', ctg='메모')
        self.post('영상', days=2, text='<iframe src="//www.youtube.com/embed/R-vRWwaZTiU"></iframe>')
        photo, video = self.items()
        self.assertEqual(photo.findtext('title'), 'A & B')
        self.assertEqual(photo.findtext('link'), f'http://testserver{post.get_absolute_url()}')
        self.assertEqual(photo.findtext('category'), '메모')
        self.assertIn('src="http://testserver/media/a.jpg"', photo.findtext('description'))
        self.assertIn('1 &lt; 2', photo.findtext('description'))
        self.assertIn('src="https://i.ytimg.com/vi/R-vRWwaZTiU/', video.findtext('description'))

    def test_linked_from_page(self):
        self.assertContains(self.client.get('/'), 'type="application/rss+xml"')
