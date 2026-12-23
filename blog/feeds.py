from django.contrib.auth.models import AnonymousUser
from django.contrib.syndication.views import Feed
from django.urls import reverse_lazy
from django.utils.html import format_html

from .models import Post

FEED_ITEMS = 20


# 최근 공개 글 RSS (/feed/)
class PostFeed(Feed):
    title = 'Pennatic Blog'
    link = reverse_lazy('post_list')
    description = 'Pennatic Blog 최근 글'
    language = 'ko'

    def get_object(self, request):
        return request  # 사진 주소를 절대 주소로 만들 때 사용

    def items(self, request):
        # 로그인한 상태로 열어도 공개 글만 (구독 프로그램에 비공개 글이 남지 않게)
        posts = Post.objects.visible_to(AnonymousUser()).order_by('-published_date')[:FEED_ITEMS]
        for post in posts:
            post.feed_image = post.first_image() and request.build_absolute_uri(post.first_image())
        return posts

    def item_title(self, post):
        return post.title

    # 대표 사진(유튜브 썸네일) + 요약
    def item_description(self, post):
        if post.feed_image:
            return format_html('<p><img src="{}" alt=""></p><p>{}</p>', post.feed_image, post.summary(300))
        return format_html('<p>{}</p>', post.summary(300))

    def item_pubdate(self, post):
        return post.published_date

    def item_categories(self, post):
        return [post.ctg] if post.ctg else []
