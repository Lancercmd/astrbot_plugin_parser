"""Define posts, authors, and comments."""

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from .content import (
    Content,
    ImageContent,
    PostReferenceContent,
    StickerContent,
    TextContent,
)
from .media import MediaSource


@dataclass(slots=True)
class Platform:
    """平台信息"""

    name: str
    """平台标识"""
    display_name: str
    """平台显示名称"""


@dataclass(repr=False, slots=True)
class Author:
    """作者信息"""

    name: str
    """作者显示名称"""
    avatar: MediaSource | None = None
    """作者头像的媒体来源"""
    description: str = ""
    """作者简介或个性签名"""
    source_id: str | None = None
    """平台内的作者标识"""
    profile_url: str | None = None
    """作者公开主页"""

    def __repr__(self) -> str:
        repr = f"Author(name={self.name}"
        if self.avatar:
            repr += f", avatar={self.avatar!r}"
        if self.description:
            repr += f", description={self.description}"
        return repr + ")"


@dataclass(frozen=True, slots=True)
class Comment:
    """内容下的评论或回复"""

    author: str
    """评论者显示名称"""
    avatar: MediaSource | None = None
    """评论者头像的媒体来源"""
    contents: tuple[Content, ...] = ()
    """按原顺序排列的正文组件"""
    source_id: str | None = None
    """平台内的评论标识"""
    reply_id: str | None = None
    """被回复评论的标识"""
    reply_name: str = ""
    """被回复者的显示名称"""
    replies: tuple["Comment", ...] = ()
    """一级评论的楼中楼回复，按原顺序排列"""
    pinned: bool = False
    """评论是否置顶"""
    timestamp: int | None = None
    """评论发布时间，单位为秒"""
    reply_count: int | None = None
    """平台返回的回复总数"""
    like_count: int | None = None
    """平台返回的点赞数"""
    location: str = ""
    """平台展示的评论者属地"""
    author_liked: bool = False
    """原内容作者是否点过赞"""
    device: str = ""
    """平台展示的评论设备名称"""

    @property
    def text(self) -> str:
        """Return comment text with stickers represented by their alternative text."""
        return "".join(
            part.alt if isinstance(part, StickerContent) else part.text
            for part in self.contents
            if isinstance(part, (TextContent, StickerContent))
        )


@dataclass(slots=True, kw_only=True)
class Post:
    """A post with its metadata and ordered content."""

    platform: Platform = field(kw_only=False)
    """来源平台"""
    source_id: str | None = None
    """平台内的帖子标识"""
    url: str | None = None
    """原帖链接"""
    title: str = ""
    """帖子标题"""
    summary: str = ""
    """帖子摘要或简短说明"""
    author: Author | None = None
    """作者信息"""
    timestamp: int | None = None
    """发布时间的 Unix 时间戳，单位为秒"""
    updated_at: int | None = None
    """最近更新时间的 Unix 时间戳，单位为秒"""
    tags: tuple[str, ...] = ()
    """平台提供的作品标签，按来源顺序排列"""
    cover: ImageContent | None = None
    """原帖封面"""
    contents: list[Content] | None = field(default_factory=list, repr=False)
    """按原顺序排列的正文，None 表示尚未加载"""
    duration: int | None = None
    """整帖时长，单位为秒"""
    view_count: int | None = None
    """平台报告的整帖观看量，可对应浏览、阅读或播放量"""
    comment_count: int | None = None
    """平台报告的评论总数，缺失时为 None。"""
    like_count: int | None = None
    """平台返回的点赞量"""
    favorite_count: int | None = None
    """平台返回的收藏量"""
    share_count: int | None = None
    """平台返回的分享或转发量"""
    approximate_counts: dict[str, str] = field(default_factory=dict)
    """互动量的原始近似值，按 Post 字段名索引"""
    comments: list[Comment] = field(default_factory=list, repr=False)
    """按原顺序排列的一级评论"""
    extra: dict[str, Any] = field(default_factory=dict, repr=False)
    """解析器保留的备用信息"""

    def iter_referenced_posts(
        self, *, include_reference: bool = True
    ) -> Iterator["Post"]:
        """Yield visible references in content order.

        Args:
            include_reference: Whether a quote or repost may be expanded.

        Yields:
            Referenced posts, including embedded works within a direct reference.
        """
        for content in self.contents or ():
            if isinstance(content, PostReferenceContent) and (
                include_reference or content.is_embedded
            ):
                yield content.post
                yield from content.post.iter_referenced_posts(
                    include_reference=include_reference and content.is_embedded
                )
