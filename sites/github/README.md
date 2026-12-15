# GitHub

从仓库根目录启动，浏览器访问 `http://127.0.0.1:5210/`。

```sh
cd sites/github
PORT=5210 python3 app.py
```

依赖 Flask、Pygments 和 Python 标准库。所有资源均从本站加载。浏览器回归测试另需 Playwright 和 Chromium。

## 数据

- `auth_profile.json` 定义默认虚拟维护者。基础场景由 `db.py` 生成，`seeds/*.py` 补入公开 README、目录索引、组织和文档。公开内容有节选，未采集到文件正文的目录项展示相应提交信息。工作流中的提交、评论、计数与发布记录含虚拟样例。素材哈希和来源见 `provenance.json` 与 `seeds/assets.json`。
- 运行库为 `instance/app.db`。缺失时从 `instance_seed/seed.db` 初始化。GET 和 POST `/_reset` 均会丢弃运行中的修改，使用同目录临时文件原子替换运行库。需要重建两份数据库时在停服后运行 `python3 tools/build_seed.py`。
- 代码树引用不可变文件版本。分支记录分叉点，PR 合并以文件为单位检查冲突，合并历史保留旧版本和新版本。fork 拥有独立版本，解除关联保留文件。
- `/EvolvingLMMs-Lab/lmms-eval` 有 main、dev 分支和可评审合并的 PR #2。Actions 检查 Python 源码能否解析，记录 job 日志，不运行上传代码和任意 CI 指令。Markdown 支持标题、列表、代码和站内链接等常用子集。
- Copilot 使用项目和代码检索。Codespaces 保存仓库工作区入口。没有远程推理、云主机、外部账户、计费、真实 Git 服务或完整权限系统。Marketplace 和 MCP 是可搜索和收藏的工具目录。外部服务和私人仓库内容不在离线范围。

## 验证

```sh
python3 verify.py
python3 ../../tools/coupled-pipeline/preflight_browser.py "$PWD" ../preflight_github.json --all-routes --evidence-dir ../../evidence
```

`verify.py` 使用独立临时运行库，覆盖全局检索、Star、Watch、fork、文件编辑、分支、Issue、PR、重跑、发布、通知、仓库创建、资料编辑和重置，在临时目录中检查七张 1440 × 1000 的截图，退出时自动清理。管线预检会重置实际运行库。

完整 anti-laziness 检查需要正在运行的干净实例。以下命令包含写入测试，运行后可用 POST `/_reset` 恢复。

```sh
python3 ../../tools/coupled-pipeline/anti_laziness_gate.py \
  --site-dir "$PWD" --base-url http://127.0.0.1:5210 \
  --db-path instance/app.db --table repos --title-column name --query-param q \
  --probes probes.json --json-out ../github_anti.json \
  --routes /,/explore,/issues,/pulls,/new,/notifications,/EvolvingLMMs-Lab/lmms-eval,/settings/profile,/search,/feed,/topics,/trending,/repos
```
