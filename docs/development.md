# 开发、离线验证与 GitHub 发布

## 离线验证

在项目根目录运行。无需真实密钥、个人画像或历史数据库。

```console
python -B -X utf8 -m unittest discover -s tests -v
python -B -X utf8 examples/render_demo.py
```

离线测试在临时目录写入合成条目和 SQLite。RSS 与模型响应由测试替代，跨阶段脚本通过同一进程调用命令行函数，HTTP 只绑定本机回环地址和临时端口。演示使用 `examples/dashboard.example.json`，生成 `demo-output/dashboard.png`，可在本地打开。演示目录由 Git 忽略。

测试覆盖冷启动、精确去重、模拟 401、保留旧发布快照、恢复 pending、分类报告导入、事件归并、两级缓存复用、PNG 尺寸及灰度、HTTP 200/404/503、忽略旧终端的密钥环境变量。实际新闻源、付费 API、设备兼容性和真实后台长时间运行需要各自验收。

## 修改与调试

- 调整新闻源只需编辑 `news_sources.json`，采集配置包含 `name`、`category`、`type`、`url`、`language` 和 `enabled`。
- 修改分类 Prompt、画像或批大小会生成新的分类配置身份。先预览 cache miss，用新输出文件运行测试。修改事件 Prompt 也会让相关事件判别重新进入待处理队列。
- 保留 `dashboard.png` 与精选 JSON 的原子替换。`main.py`、`auto_update.py`、`ai_pipeline.py` 的调用路径应随模块变更一起检查。历史快照回放需要保留原文章 ID 对应关系。
- 正式采集与 AI 表以 [架构文档](architecture.md#sqlite-表) 为准。旧分类器、早期渲染器、评估脚本和 starter 压缩包属于原项目的开发历史。

## 发布前检查

- 在新发布目录运行离线测试，确认工作目录和待发布清单。
- 检查暂存文件只含源码、文档、公共源配置、模板、测试和合成示例。`.env`、`user_profile.json`、SQLite 文件及 WAL、日志、快照、任务目录、编辑器配置和 Wi-Fi 设置留在本地。
- 查看 `git diff --cached --check`、`git diff --cached --stat`、`git ls-files`。逐一复核文档示例和配置，确认示例中的值可公开。
- 由项目所有者确认发布许可、公开范围以及第三方内容的使用方式。源配置列出外部订阅地址，采集内容及设备配置独立存放。
- 记录真实测试的时间和所用部署环境。离线通过与在线验收分别记录。

## 手动发布到 GitHub

在 GitHub 创建空仓库，暂不在网页生成初始提交。若本地目录已经初始化，可跳过 `git init -b main`。暂存后阅读差异，再提交。

```console
git init -b main
git add -- .gitignore .env.example user_profile.example.json requirements.txt README.md news_sources.json "*.py" docs examples tests
git status --short
git diff --cached --check
git diff --cached --stat
git ls-files
git commit -m "Prepare Kindle AI News for release"
```

将命令里的 `YOUR-ACCOUNT` 和仓库名改成自己的地址。确认已用 GitHub 支持的凭据登录，再运行以下命令。

```console
git remote add origin https://github.com/YOUR-ACCOUNT/kindle-ai-news.git
git remote -v
git push -u origin main
```

如果已有 `origin`，先核对 `git remote -v`，再根据实际地址处理。推送后在 GitHub 检查 README、链接、文件列表和仓库可见性。[GitHub 官方推送流程](https://docs.github.com/en/migrations/importing-source-code/using-the-command-line-to-import-source-code/adding-locally-hosted-code-to-github)
