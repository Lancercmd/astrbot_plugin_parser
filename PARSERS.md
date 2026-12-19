# 解析器索引

各节记录平台支持的内容、解析流程中的特殊行为和维护入口。功能矩阵见 [README.md](README.md)。链接样例统一维护在 [cases.toml](tests/parsers/cases.toml)，由 [test_cases.py](tests/parsers/test_cases.py) 覆盖。

新增解析器时，单独添加一个二级标题，写明支持范围、实现入口和相关测试。平台行为变化时，同步更新对应章节及受影响的用户说明。

## B站

视频、分 P、番剧、直播、动态、专栏、图文和稍后再看。裸 BV/AV 号可解析，裸 BV 默认选第 1 P。分 P 只从目标链接读取，避免误用同一消息另一条链接的参数。部分高清画质需登录。支持视频搜索。

实现见 [bilibili/](core/parsers/bilibili/)。测试见 [解析](tests/parsers/test_bilibili.py)、[登录](tests/parsers/test_bilibili_login.py)、[搜索](tests/parsers/test_bilibili_search.py)。

## 抖音

视频、普通笔记、图集和直播间。视频探测失败时可回退到页面播放地址。多张实况照片可共用配乐。搜索需要抖音登录态。评论正文的普通表情从公开目录读取，`[图片表情]` 使用对应评论返回的贴纸地址，在原位置独立成行。WebUI 支持点击放大和播放动图，表情不可用时保留原标记。

实现见 [douyin/](core/parsers/douyin/)。测试见 [解析](tests/parsers/test_douyin.py)、[搜索](tests/parsers/test_douyin_search.py)。

## 快手

视频、图文和实况照片。覆盖移动分享域名、Gifshow 链接及实况照片图集，图集保留原始顺序。搜索需要快手网页版 Cookie。评论和楼中楼的表情通过免登录表情目录解析，找不到贴纸或图片加载失败时显示原标记。

实现见 [kuaishou/](core/parsers/kuaishou/)。测试见 [解析](tests/parsers/test_kuaishou.py)、[搜索](tests/parsers/test_kuaishou_search.py)。

## 小红书

视频笔记、图文笔记和实况照片。覆盖分享短链及 `.cn` 短链，登录通过扫码流程接入。

实现见 [xiaohongshu/](core/parsers/xiaohongshu/)。测试见 [解析](tests/parsers/test_xiaohongshu.py)。

## 小黑盒

社区帖子与游戏页，正文可混排图片、实况照片和视频。登录态由平台模块处理。

实现见 [xiaoheihe/](core/parsers/xiaoheihe/)。测试见 [解析](tests/parsers/test_xiaoheihe.py)。

## 微博

微博、转发、长文、文章、视频和实况照片。游客会话可搜索首页，后续搜索页需要登录。微博文章在 WebUI 和聊天消息中按原文顺序展示文字与图片。评论和回复保留官方表情在原 HTML 中的位置，文章评论的纯文本表情标记通过公开表情目录解析。图片不可用时显示替代文字。评论会显示接口提供的属地和博主点赞，头像优先使用高清图。

实现见 [weibo/](core/parsers/weibo/)。测试见 [解析](tests/parsers/test_weibo.py)、[搜索](tests/parsers/test_weibo_search.py)。

## 知乎

问题、回答、专栏和想法。页面截断或访问失败时，部分内容会回退到 API。文章和评论可能需要登录，也容易触发风控。

实现见 [zhihu/](core/parsers/zhihu/)。测试见 [解析](tests/parsers/test_zhihu.py)。

## QQ空间

公开说说正文、图片、视频和评论。图片与视频按来源顺序展示。链接提取、分享页、API 和媒体处理分模块实现。评论可使用 OneBot 自动获取的登录态补充。评论和楼中楼中的站内表情从腾讯 CDN 免登录加载，图片不可用时保留原标记。

实现见 [qzone/](core/parsers/qzone/)。测试见 [解析](tests/parsers/test_qzone.py)、[API](tests/parsers/test_qzone_api.py)、[链接](tests/parsers/test_qzone_link.py)。

## 微信视频号

视频和图片帖。分享短链先获取预览参数再读作品数据。短链访问需要腾讯元宝登录态，扫码登录流程由该平台模块提供。

实现见 [shipinhao/](core/parsers/shipinhao/)。测试见 [解析与登录](tests/parsers/test_shipinhao.py)。

## 微信公众号

公众号文章、图片帖和含视频的帖子。图片和正文按原始顺序解析，验证跳转会报告访问验证要求。

实现见 [wechat_article.py](core/parsers/wechat_article.py)。测试见 [迁移平台测试](tests/parsers/test_migrated_platforms.py)。

## 腾讯频道

频道公开帖子和分享卡片，帖子内容可包含视频。作者头像随公开帖子详情加载。

使用游客会话读取公开帖的首批一级评论、评论总数和同批返回的楼中楼回复。一级评论展示数量沿用全局「评论展示数量」设置，设为 `0` 时跳过评论请求。评论接口不可用时仍可解析帖子。

评论和回复中的 QQ 系统表情按编号从腾讯 CDN 加载，在 WebUI 中行内显示。图片不可用时显示 `[表情]`。

支持免登录按关键词搜索全站公开帖子。聊天可使用 `腾讯频道找片 <关键词>`，WebUI 可选择腾讯频道搜索。选中候选后通过公开帖子链接解析，封面按需加载。

实现见 [qqchannel/](core/parsers/qqchannel/)。测试见 [腾讯频道测试](tests/parsers/test_qqchannel.py) 和 [迁移平台测试](tests/parsers/test_migrated_platforms.py)。

## 微视

微视分享短链和分享页中的视频。

通过分享页的评论接口免登录读取首批一级评论、评论总数和评论者头像。展示数量沿用「评论展示数量」设置，接口不可用时仍可解析视频。

实现见 [weishi.py](core/parsers/weishi.py)。测试见 [解析](tests/parsers/test_weishi.py)。

## 贴吧

主题首帖、图片和视频，登录相关逻辑独立放在 `login.py`。

实现见 [tieba/](core/parsers/tieba/)。测试见 [解析](tests/parsers/test_migrated_platforms.py)、[登录](tests/parsers/test_tieba_login.py)。

## 番茄小说

公开作品页展示简介、封面、作者头像、分类、完结状态、字数和章节数，并附首章与最新章链接。公开章节页展示章节标题、所属作品、作者、字数及发布日期。

可在「平台管理」手填番茄小说网页版 Cookie。作品和章节预览通过公开页面获取。

实现见 [fanqie/](core/parsers/fanqie/)。测试见 [迁移平台测试](tests/parsers/test_migrated_platforms.py)。

## 今日头条

公开文章、分享短链和视频。视频解析从页面数据中读取播放地址。

通过网页 `/article/v2/tab_comments/` 接口免登录获取公开文章、微头条和视频的首批一级评论及评论者头像。展示数量沿用「评论展示数量」设置，接口不可用时继续展示正文和媒体。

WebUI 通过头条移动网页的公开表情目录将 `[捂脸]` 等评论标记还原为行内图片。未识别或加载失败时显示原标记。

实现见 [toutiao.py](core/parsers/toutiao.py)。测试见 [迁移平台测试](tests/parsers/test_migrated_platforms.py)。

## 豆瓣

支持电影和图书条目、公开小组帖。小组帖保留正文与内嵌图片的顺序，横排相册补在正文后。

搜索分别请求电影和图书的免登录 `subject_suggest` 接口。两类候选交替排列，再按页码和数量截取。一个接口失败时仍可返回另一类候选，选中后复用条目解析。

实现见 [douban.py](core/parsers/douban.py)。测试见 [解析与搜索](tests/parsers/test_douban.py)。

## Acfun

视频稿件和社区动态，支持关键词搜索。稿件页可提供视频播放列表，动态重复图片只保留一份。启用评论预览后，通过网页接口免登录读取首批一级评论、评论总数和评论者头像，请求失败时仍可解析正文。评论者头像优先读取 `headUrl`，其次尝试 `userHeadImgInfo` 中的缩略图。接口返回 `deviceModel` 时，评论预览会显示设备型号。评论中的 AcFun 表情使用免登录表情包目录解析，找不到图片或图片加载失败时显示原标记。

实现见 [acfun.py](core/parsers/acfun.py)。测试见 [解析](tests/parsers/test_acfun.py)。

## CPP

展品和作品页，支持 `icp.red` 短链。试阅接口拒绝访问时回退到展品封面，未登录时仅返回公开可用内容。

支持免登录搜索公开展品和后花园图文，两类候选交替展示。公开图文可预览一级评论及每层最多五条回复，一级评论数量沿用全局「评论展示数量」设置。

实现见 [allcpp.py](core/parsers/allcpp.py)。测试见 [解析与搜索](tests/parsers/test_allcpp.py)。

## Pixiv

插画、小说和标签搜索。小说正文可转换为文本文件，R18 内容受插件限制。

实现见 [pixiv.py](core/parsers/pixiv.py)。测试见 [解析与搜索](tests/parsers/test_pixiv.py)。

## NGA

公开主题支持免登录预览首帖、图片和回帖。回帖按链接的 `page` 参数读取，省略时读取第 1 页，并显示同批返回的楼中楼。回帖数量沿用「评论展示数量」，回帖接口不可用时仍展示首帖。回帖和楼中楼按需加载公开头像，匿名或无可用头像时展示占位。

使用 `NGA找片 魔兽` 或在 WebUI 选择 NGA 搜索。默认检查艾泽拉斯议事厅（`fid=7`）前 3 页的帖子标题。用 `NGA找片 fid:<版块ID> <关键词>` 切换版块，WebUI 的搜索框也支持 `fid:<版块ID> <关键词>`。

实现见 [nga.py](core/parsers/nga.py)。测试见 [解析](tests/parsers/test_nga.py)。

## TapTap

动态图文、评论和探索区视频。内嵌图片按正文顺序保留，附件补入正文中未出现的图片。接口单独提供的置顶视频可解析为 HLS。评论和回复中的站内表情随文字行内显示，图片不可用时显示表情文字，正文和附件重复返回的评论配图只展示一次。

支持免登录搜索社区动态和视频帖。搜索候选沿用 TapTap 返回的顺序，选中后预览动态正文、媒体和评论。封面按需加载。

评论和回复中以普通文字返回的 `[表情_…]` 标记使用 TapTap 网页端内置表情映射，未知标记保留原文。

实现见 [taptap.py](core/parsers/taptap.py)。测试见 [社区帖子测试](tests/parsers/test_community_posts.py)。

## 米游社

公开图文帖、视频帖、移动分享页及原神千星奇域关卡。图文帖按原文顺序展示文字和图片，省略图片遮罩上的“超链图片”提示。评论和楼中楼的文字表情通过米游社公开表情目录还原为行内图片，识别或加载失败时显示原文。

通过网页 `/post/wapi/searchPosts` 接口免登录搜索各分区的公开帖子，按平台顺序展示结果。使用 `米游社找片 <关键词>` 或在插件 WebUI 选择米游社，选中候选后即可预览帖子。

实现见 [miyoushe.py](core/parsers/miyoushe.py)。测试见 [解析与搜索](tests/parsers/test_miyoushe.py)。

## 虎扑

支持桌面、移动端和分享链接，从页面数据读取主帖和发帖作者头像。聊天发送遵循插件的「渲染信息卡」设置，头像不可用时卡片显示占位图。启用评论预览后，通过移动端接口补取首批回帖，并按评论数量配置截取。

通过移动网页的 `/api/v2/search2` 接口免登录搜索公开帖子。使用 `虎扑找片 <关键词>` 或在插件 WebUI 选择虎扑，选中候选后可预览主帖。

实现见 [hupu.py](core/parsers/hupu.py)。测试见 [主帖解析](tests/parsers/test_migrated_platforms.py)和[搜索](tests/parsers/test_hupu_search.py)。

## CSDN

支持免登录搜索公开博客文章，候选按 CSDN 的顺序展示。聊天可用 `CSDN找片 <关键词>`，WebUI 可选择 CSDN 后搜索。

适配矩阵中的视频项按 CSDN 学院下线后的内容范围标注。直播和回放归入直播内容。

公开博客文章。代码块保留网页标注的语言、缩进和换行，按正文中的原始顺序显示。

带单行表头的普通表格按正文顺序展示。WebUI 支持横向滚动，聊天消息用分隔符保留列边界。

通过网页评论接口免登录获取首批公开一级评论、评论总数和评论者头像。展示数量沿用「评论展示数量」设置，接口不可用时仍展示正文。

实现见 [csdn.py](core/parsers/csdn.py)。测试见 [迁移平台测试](tests/parsers/test_migrated_platforms.py) 和 [代码块与表格在线用例](tests/parsers/cases.toml)。

## 博客园

公开博客文章。WebUI 使用 KaTeX 渲染行内公式和独立公式，代码块保留原始缩进和换行。聊天中含公式的连续正文通过 AstrBot 文转图服务发送，服务失败时回退到 LaTeX 源码。代码块以保留缩进的文本发送。

带单行表头的普通表格按正文顺序显示，WebUI 支持横向滚动，聊天消息用分隔符保留列边界。

正文内嵌的 WebM 和 MP4 直链按原文顺序显示。支持博客园和 Gitee 的直链，下载时检查跳转目标并沿用插件的大小限制。

作者头像从公开文章列表的前三页按博客地址匹配。列表里有该作者的头像时，预览会显示头像。

实现见 [cnblogs.py](core/parsers/cnblogs.py)。测试见 [迁移平台测试](tests/parsers/test_migrated_platforms.py)。

## Linux DO

Discourse 主题首帖和随主题返回的跟帖。部分内容会报告登录或验证要求。

实现见 [linuxdo.py](core/parsers/linuxdo.py)。测试见 [社区帖子测试](tests/parsers/test_community_posts.py)。

## GitHub

公开仓库搜索和仓库主页预览。搜索结果限定为可解析的仓库主页。

实现见 [github.py](core/parsers/github.py)。测试见 [仓库解析](tests/parsers/test_migrated_platforms.py)、[搜索](tests/parsers/test_github_search.py)。

## Gitee

支持公开仓库及 Issue 预览。关键词搜索通过网页搜索接口查找仓库，遇到 HTTP 405 时重试同一查询。解析 Issue 时核对它所属的仓库。

实现见 [gitee.py](core/parsers/gitee.py)。测试见 [搜索](tests/parsers/test_git_repository_search.py)、[迁移平台测试](tests/parsers/test_migrated_platforms.py)。

## GitLab

通过免登录的 GitLab.com Projects API 搜索公开项目，结果按星标数降序排列。解析支持嵌套命名空间下的项目、公开 Issue 和 Work Item，并排除机密条目。

实现见 [gitlab.py](core/parsers/gitlab.py)。测试见 [搜索](tests/parsers/test_git_repository_search.py)、[迁移平台测试](tests/parsers/test_migrated_platforms.py)。

## TikTok

视频和照片集。照片短链落地后使用图文接口，视频优先使用 H.264 来源。

实现见 [tiktok.py](core/parsers/tiktok.py)。测试见 [解析](tests/parsers/test_tiktok.py)。

## Instagram

视频、Reels 和轮播帖，轮播媒体保留原始顺序。Stories 需要 Cookie。

实现见 [instagram.py](core/parsers/instagram.py)。测试见 [解析](tests/parsers/test_instagram.py)。

## X

X/Twitter 文字、媒体和引用帖。引用帖保留原帖配图。通过 FxTwitter 免登录解析公开帖子及首批一级评论，评论数量沿用全局「评论展示数量」设置。

实现见 [x.py](core/parsers/x.py)。测试见 [解析](tests/parsers/test_x.py)。

## YouTube

YouTube 视频链接，由 yt-dlp 负责媒体信息和来源解析。部分视频需要 Cookie，不提供关键词搜索。

实现见 [youtube.py](core/parsers/youtube.py)。测试见 [解析](tests/parsers/test_youtube.py)。

## Metube

将 YouTube 下载任务提交给独立 MeTube 服务，再轮询任务并取回文件。启用后接管 YouTube 解析入口，不提供关键词搜索。

实现见 [metube.py](core/parsers/metube.py)。测试见 [解析](tests/parsers/test_metube.py)。

## V2EX

默认使用插件配置的代理访问公开主题。通过 topics API 读取内容，响应缺少可用 HTML 时保留纯文本正文。

实现见 [v2ex.py](core/parsers/v2ex.py)。测试见 [迁移平台测试](tests/parsers/test_migrated_platforms.py)。

## Steam

商店游戏搜索、商店页、截图、预告片和玩家评测。评论接口受限时仍保留可访问的商店信息。

实现见 [steam.py](core/parsers/steam.py)。测试见 [迁移平台测试](tests/parsers/test_migrated_platforms.py)。
