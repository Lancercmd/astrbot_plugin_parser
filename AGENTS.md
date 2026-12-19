# 插件开发规则

本文适用于 `data/plugins/astrbot_plugin_parser/`。若与 AstrBot 根目录的 `AGENTS.md` 冲突，遵循根目录规则。详细开发说明见 [DEVELOPMENT.md](DEVELOPMENT.md)，各平台特有行为见 [PARSERS.md](PARSERS.md)。修改解析器时先查阅对应条目，并随行为变化更新说明。

## 实现边界

- 禁止在通用逻辑中引入或承载单个平台的特化逻辑。平台专属的请求、凭据、状态判断和提示文案只能放在对应的平台模块，并通过共享接口接入通用流程。
- 现有共享接口无法满足需求时，先向维护者说明缺口，再讨论接口扩展方案。
- 优先复用 `core/models/`、`core/downloaders/`、`core/utils/` 和 `BaseParser` 的已有能力。

## 平台接入

- 在 `core/parsers/` 实现并注册解析器。在 `core/config.py` 和 `_conf_schema.json` 同步声明平台配置与初始条目，配置键、`__template_key` 和 `Platform.name` 保持一致。
- 新增平台的初始配置使用 `enable: false`。新增配置字段时，同步更新 `ParserItem` 和对应的 schema 模板。
- 链接处理复用 `@handle`、`BaseParser` 和现有结果模型。搜索候选提供可被现有解析规则处理的 URL。
- 新增或修改解析行为时，优先使用现有测试 fixtures，并为新增行为或回归风险补充离线测试。只有明确运行在线冒烟测试时，才访问真实平台。

## 搜索、WebUI 与说明

- 搜索是解析器的可选能力。覆盖 `BaseParser.search()` 并返回 `SearchResult`，不新增全局搜索开关。只在确有平台专属需求时新增平台配置。
- 搜索封面按需加载。使用 `search_thumbnail()` 和解析器下载器。WebUI 需要服务端提供封面时，按现有 `thumbnail_via_server` 流程接入。
- WebUI 变更同步更新 `core/web_controller.py`、`views/parser/` 及对应测试。新增用户可见的平台或搜索能力时，同步更新 README 适配矩阵和 `CHANGELOG.md`。
- README 适配矩阵的「备注」只简短补充左侧各列和图例未表达的范围、限制或前置条件。没有补充信息时留空。
