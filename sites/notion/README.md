# Notion

在仓库根目录的 Python 环境中运行。应用依赖 Flask，浏览器测试还需要 Playwright 和 Chromium。

```sh
cd sites/notion
PORT=5213 python3 -B app.py
```

打开 `http://127.0.0.1:5213/`。新工作区采用虚构的 Atlas Search 工程项目，启动时不访问上游服务。

| 入口 | 功能 |
| --- | --- |
| `/`、`/p/1` | 当前空间的首页、工程计划、内嵌任务表 |
| `/p/2` | 入门清单和折叠区块 |
| `/p/3`、`/p/7` | 全页看板和日历，各自可切换表格、看板、日历和画廊 |
| `/search`、`/inbox` | 页面和任务查找、通知已读状态 |
| `/templates`、`/settings`、`/trash` | 模板创建、账户外观与工作空间、页面恢复 |
| `/published/<id>` | 发布后的只读页面，撤回后返回 404 |
| `/zh-cn/help`、`/academy`、`/zh-cn` | 帮助中心、课程路径、产品及客户文章 |

按 ⌘K 或 Ctrl+K 搜索。在文本区块输入 / 打开区块菜单，选中文字可设置行内格式。拖动区块左侧手柄或点击手柄移动、复制或删除。拖动看板卡片可改变状态。右上角的更多菜单可查看和恢复版本。

## 数据和验证

运行时使用 `instance/app.db`。缺少文件时从 `instance_seed/seed.db` 初始化。`python3 -B tools/build_seed.py` 只重建种子。GET 或 POST `/_reset` 将原子覆盖运行库并清空改动。服务仅面向回环地址的单进程使用。每次保存会保留页面版本，冲突写入返回 409。

`python3 -B tests/workflows.py` 使用临时库和随机端口执行浏览器回归、SQLite 检查和重置验证。检查前将 REPORT_DIR 指向可写的报告目录。两种检查均会写入运行库，应在种子状态下分开运行。

```sh
python3 -B ../../tools/coupled-pipeline/preflight_browser.py "$PWD" "$REPORT_DIR/preflight-browser.json" --all-routes --evidence-dir ../../evidence
python3 -B ../../tools/coupled-pipeline/anti_laziness_gate.py \
  --site-dir "$PWD" --base-url http://127.0.0.1:5213 \
  --db-path "$PWD/instance/app.db" --table items --title-column title \
  --routes /,/p/2,/p/3,/search,/inbox,/settings,/templates,/trash,/academy,/zh-cn/help/category/databases,/zh-cn/help/dashboards \
  --probes probes.json
```

## 素材与范围

`static/captured/` 包含采集的字体、品牌标志、Academy 图像和从界面提取的 SVG 路径。`library.json` 仅包含公开页面中的标题和正文。私人页面使用路径摘要映射到工程示例，页面树、成员、评论与任务由 `db.py` 构造。

共享权限保存在当前工作区，不发送邀请，发布地址只在当前服务内生效。没有接入多人实时同步或在线账号服务。公开页面使用 static/official 中的资源及 _icons.html 图标。目录、帮助文章和报价数据来自 seeds 中的压缩目录和种子脚本。开发者提问、销售表单、顾问预订和反馈保存在 web_events 内。重置会清除这些记录。

外部认证和安装包下载不可用。第三方视频仅保留封面与弹窗。公开模板会创建包含标题和作者的本地页面。未采集的外链可能转到站内搜索。
