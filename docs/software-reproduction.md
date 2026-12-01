# 软件隔离复现

`scripts/reproduce_software.py` 将当前软件白名单复制到独立目录，安装锁定依赖，运行完整软件测试、构建和虚构 fixture HTTP 检查，最后核对源码、归档、证据和服务清理。只有所有门禁通过才写入 `passed: true` 并退出 0。报告不预设测试数量。

本工具开发时已在当前 macOS 主机验证目标测试、真实独立 HTTP fixture 和 Relate 关闭重开。每次完整的新环境复现以对应的独立报告为准，公开发布范围与验证说明见 [发布说明](publication.md)。开发测试不代表整套安装复现，不更新旧复现报告。

## 运行

需要 Python 3.11、可从 PATH 调用的 uv、Node.js 22+ 和 npm。工具自身仅依赖 Python 标准库。请在源码稳定、没有并发编辑时运行：

```sh
.venv/bin/python scripts/reproduce_software.py --help
.venv/bin/python scripts/reproduce_software.py
```

默认源码根从 `__file__` 推导，与当前工作目录无关。默认工作父目录遵循 Python `tempfile`，包括有效的 `TMPDIR`；默认证据父目录是 `SOURCE/artifacts`。没有写死用户目录。也可显式指定三个父路径，支持空格：

```sh
python3.11 scripts/reproduce_software.py \
  --source "/path/to/Fintrace" \
  --work-dir "/path/with spaces/reproduction work" \
  --output-dir "/path/with spaces/reproduction evidence" \
  --timeout 300
```

`--work-dir` 和 `--output-dir` 是**父目录**。每次调用都用 `mkdtemp` 创建新的唯一子目录，既有报告不会覆盖；工作目录与证据目录都会保留。父目录不得位于源码白名单子树内，避免递归复制。结束后可根据报告中的绝对路径自行归档或删除该次工作目录；保留证据目录即可检查日志和原始软件字节。

每条外部命令默认最多 300 秒，可通过 `--timeout` 调整为有限正数。HTTP 单次请求最多 5 秒、启动和每题轮询分别最多 30 秒，并受更小的 `--timeout` 限制；进程终止有独立的短时等待和强制退出上限。端口由系统动态分配，不使用固定的 8000。端口竞争或启动失败直接保留失败报告，不换端口重试来掩盖失败。

## 复制与环境边界

目录白名单为 `backend/`、`tests/`、`scripts/`、`fixtures/`、`frontend/`。额外只复制 `pyproject.toml`、`uv.lock`、README、许可及复用说明、本说明，以及 `evaluation/fixture-questions.jsonl`、`evaluation/model-fixture-20.jsonl`、`evaluation/README.md`。候选题集不复制。

遍历前排除 `.env*`、常见凭证文件及目录（例如 `.npmrc`、`.netrc`、credentials/secrets、SSH 私钥、PEM/key/keystore）、`data/`、既有 `artifacts/`、`runtime/`、`.venv`、`node_modules`、`dist`、构建目录和缓存。排除项不打开、不哈希、不复制。选中的文件、目录和额外文件的祖先出现符号链接时拒绝运行；复核复制后的源码时同样检查符号链接。文件名过滤不能替代对受信任软件源代码的管理：不要将凭证嵌入普通源文件。工具不读取真实 candidate 输入，也不读取历史评测产物或审核页。

子进程只继承 `PATH`、`LANG`、`LC_ALL`、`SYSTEMROOT` 这些非秘密设置，使用新建的 HOME 和临时目录；不枚举、打印或继承模型凭证、`PYTHONPATH`、代理、用户应用配置。设置 `PYTHON_DOTENV_DISABLED=1`。uv 禁用配置文件，npm 用户/全局配置分别指向新 HOME 内两个独立的空文件（不能共用 `/dev/null`，npm 会拒绝重复加载），原项目 `.npmrc` 不复制。网络 HTTP 探针显式禁用代理，仅访问自己的 loopback 服务。

允许同机 uv/npm 包缓存复用，并在报告中明确标记；不复制已安装环境。uv 使用启动工具的 Python 3.11 实际路径创建**新 `.venv`**，避免隔离 HOME 后无法发现用户管理的 Python。启动解释器可以来自已有 venv，已安装项目依赖仍在新环境中由锁文件重新安装。npm 创建新 `node_modules`。不读取原有运行数据库。

安装命令为 `uv sync --extra dev --locked --no-config --python <启动解释器实际路径>` 和 `npm ci`。uv/npm 下载重试设置为 0，没有在线失败后偷偷追加离线安装，也没有自动整步重试；需要重试时应重新启动工具，得到独立的新报告。允许缓存不等于冷缓存、断网或完全可重复构建认证。

## 实际执行与门禁

1. 保存逐文件 SHA-256/长度清单和软件 tar.gz 字节快照。
2. 新环境安装依赖，保存 uv、Node、npm、Python 版本及安装包列表。
3. 执行完整 `python -m pytest -q`，保存 JUnit；执行 `npm test`，同时保留原始日志与 JSON；执行 `npm run build`。
4. 核对 JUnit 和前端 JSON 的实际明细与汇总数一致、数量非零、没有失败、错误或跳过。仅命令退出 0 不足以通过。
5. 新 runtime 上校验并重复导入虚构 fixture，确认 active generation 不变。服务启动前保存真实 Relate 统计、节点 payload 和物理关系边。
6. 独立 HTTP 检查健康、构建后的 HTML/资源、快照、实体和图；完成支持路径、冲突、同名消歧、证据不足、不支持问题、最多两段六类检查。核对 A/E 同属一个同名候选组；先证明三段正例确实存在，再证明两段限制排除它。
7. 每题 JSON 导出必须等于真实结果；Markdown 必须包含 fixture 标记及全部返回证据 ID/原文；证据接口原文必须一致。所有题均为 fixture 且模型调用为 0。拒绝 fixture 快照上的 live 请求，未配置模型时拒绝 fixture_model。
8. 关闭自己启动的服务，验证 PID 已回收、进程组消失、端口关闭，随后重新打开真实 Relate，比较统计、全部节点 payload 和物理边。正常的 0 或 SIGTERM 退出与命令失败分别记录；强制杀死的 HTTP 服务不能通过烟测。
9. 最终检查源白名单字节及文件集合未漂移、复制后的软件没有增删改、tar 成员字节与原清单一致、已绑定的日志/测试结果/HTTP 证据没有变化，生成并读回证据哈希清单。清理失败或任何复核异常均阻止通过。

每个外部命令在自己的 POSIX 进程组运行。超时、中断和失败都清理本次进程组，不按端口或进程名全局杀进程；现有主服务和其 runtime 不会被打开或停止。这是受信任软件的环境隔离工具，不是针对会主动脱离进程组的恶意安装脚本的 OS 沙箱。

## 证据与失败处理

启动时打印 `REPORT=<绝对路径>`。证据目录主要包含：

| 文件 | 内容 |
|---|---|
| `report.json` | 当前或最终状态、门禁、平台边界、命令、退出码、路径、哈希 |
| `software-manifest.json` | 原始软件每个文件的长度与 SHA-256 |
| `software-snapshot.tar.gz` | 本次实际使用的源文件字节 |
| `logs/*.log` | 每条命令原始 stdout/stderr、HTTP 服务日志、失败 traceback |
| `backend-junit.xml` | 完整后端测试结果 |
| `frontend-tests.json` | 完整前端测试结果及明细 |
| `http-smoke.json` | 实际 HTTP 请求、响应、六类检查和关闭状态 |
| `*-run.json`、`*-export.md` | 每个 fixture 调查及 Markdown 导出 |
| `relate-content-probe.py` | 本次执行的真实 Relate 内容探针 |
| `evidence-manifest.json` | 证据文件长度与 SHA-256；排除自身和持续更新的报告 |

失败时保留已经产生的文件，未到达的步骤不会虚构结果。主报告始终从 `passed: false` 开始，最后才计算全部门禁。普通失败退出 1，SIGINT/SIGTERM 中断退出 130，参数错误退出 2。SIGKILL、掉电或文件系统无法写入时无法保证完成最后报告，但已写 checkpoint 仍不会提前声明通过。报告不是签名证明；后续消费者可以按清单独立复核字节。

平台字段取自实际运行主机。本次开发验证范围为当前 macOS；其他 POSIX 主机未测，Windows 因缺少本工具要求的 POSIX 进程组清理机制明确失败。通过结果仅适用于该主机、本次软件快照和软件/虚构数据检查，不证明跨平台能力、真实模型质量、真实财报语义或人工审核通过。

## 工具自身测试

```sh
.venv/bin/python -m pytest tests/test_reproduce_software.py -q
```

测试包含文件读取拦截、排除凭证、符号链接逃逸、源码/副本/归档漂移、日志与测试报告篡改、带空格路径、脚本重定位、默认 TMPDIR、重复执行保留既有产物、实际子进程失败/超时/SIGINT/SIGTERM、清理异常及独立进程不受影响。

合成可执行程序只验证工具控制流，不算真实安装复现。独立 HTTP 测试确实运行当前产品和 Relate，但复用测试解释器依赖、使用临时合成 HTML，并显式指定复制后的 backend 导入路径；因此也不能替代整套工具的新依赖安装、完整 pytest/npm/build 验收。整套复现应在主会话集成完成、源码稳定后执行，并以该次独立报告为准。
