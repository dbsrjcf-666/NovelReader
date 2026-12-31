# NovelReader

一个 Windows 桌面小说阅读器（PySide6 / Qt6）：支持 TXT / EPUB 本地阅读，内置多个网络书源，可搜索、聚合并下载整本小说到本地书架。

![CI](https://github.com/dbsrjcf-666/NovelReader/actions/workflows/ci.yml/badge.svg)

![splash](splash.png)

## 功能特色

**阅读**
- TXT（自动编码识别，可手动指定 UTF-8 / GBK / Big5 / UTF-16 等）与 EPUB
- 大文件分段渲染（百万字级 TXT 不卡顿、内存占用低）
- 字号 / 字体 / 行距 / 段距 / 首行缩进 / 页边距 / 主题（日间、夜间、护眼）/ 文字亮度 / 背景纯度可调
- 阅读进度按字符位置记忆，换字体重开不丢进度
- 书内查找：高亮当前窗口里全部匹配 + “第 n / 共 m 个”计数（`Ctrl+F` 搜索、`F3` 下一个）
- 书签：跳转、同一位置去重、列表显示章节名 / 百分比 / 正文摘要
- 最近阅读、阅读记忆（下次启动自动回到上次的书和位置）

**书架**
- 文件夹即书架，自动解析文件名里的书名 / 作者并生成封面缓存
- 支持分类管理、拖拽排序、书籍详情页、双击继续阅读
- 删除小说：书架右键「删除小说…」或详情页「删除本书」，确认后从磁盘删除文件（不进回收站），同时清理 `.meta.json`、缺失/更新断点等附属文件，以及阅读进度、书签、分类、最近打开和书架排序记录；正在阅读的书删除后阅读区自动回到未打开状态

**网络搜书**
- 内置 14 个书源，支持单书源搜索与 **“全部书源（聚合）”** 并发搜索：结果按书名 + 作者合并去重，显示各书源耗时 / 失败原因
- 搜索历史：搜索框记住最近 20 个关键词（下拉可选、自动去重），「清空历史」一键清掉；记录保存在设置里
- 书源镜像域名自动匹配：主域名失败自动换镜像并记住可用的域名，站点换域名不必等发版
- 书源配置外置在 `%APPDATA%\MinimalReader\sources.json`，可改域名、加镜像、停用书源
- 书源直接管理：设置 → 书源 每行带「启用」勾选框（勾掉就不再参与聚合搜索 / 批量检测），选中某个书源点「编辑书源…」可增删候选域名、调整主域名 / 镜像顺序（上移 / 下移）并修改「检测关键词」，保存后**立即生效**不用重启；`sources.json` 仍是底层文件
- 单书源限速可配置：`sources.json` 里每个书源可以写 `"concurrency"`（同时抓取的章节数，1~8）与 `"request_interval"`（同一域名两次请求的间隔下限，秒，0~10），不写就沿用书源自带的限速值
- 每个书源可配「检测关键词」：`sources.json` 的 `probe_keyword`（或「编辑书源…」弹窗里改），「检测全部书源 / 诊断当前书源」就用它试搜；站点上没有 斗破苍穹 这类默认关键词时不用再被误判成“⚠ 仅连通”
- 手工改过 `sources.json` 不用重启：设置页点「重新加载配置」即可重新读入（启停、域名、限速、检测关键词一起生效，勾选框和状态列同步刷新）
- 搜索限流可见：站点返回 429 / 5xx 需要等待时，状态栏会直接显示“正在搜索：站点限流（HTTP 429），约 8 秒后重试…”，聚合搜索则按书源显示“等待：某书源（限流）”，不会只剩一个转圈不动
- 目录缓存：按「书源 + 书籍地址」把章节目录缓存到 `%APPDATA%\MinimalReader\toc_cache\`（7 天有效），重新下载 / 断点恢复不用再等慢站解析目录；目录自检判定不完整的目录不会进缓存；网络搜书里选中一本点「刷新目录」可强制重抓并显示章数（书架「清空缓存」也会清掉它）
- 整本下载：逐章抓取、断点续传、多任务队列、失败章节重试、未完成下载恢复
- 下载可靠性：目录完整性自检（空目录 / 与站点声明章数不符 / 缺章跳号 / 重复地址）、单章反复失败自动跳过并写入 `【缺失#N：标题】` 占位、生成 `<书名>.missing.json` 缺失清单，事后可一键「补下缺失章节」原地补齐
- 反爬与容错：429 按 `Retry-After` 自动等待并调整请求间隔；403 / 451 判为站点拦截时先尝试切换 IPv4 / IPv6 地址族（部分站点只对 IPv4 出口返回 403），仍失败则暂停该域名 2 分钟并如实报错；冷却对所有书源统一生效（冷却中的域名直接快速失败，不会再打网络）；5xx（500 / 502 / 503 / 504）指数退避重试；换过的地址族偏好会记在 `settings.json`（`net/host_family`），重启后首个请求直接用可用地址族，不用再撞一次 403
- GET / POST 同一条请求管线：`http_post_text`（肉书屋、云云小说网、新御宅屋、奇书网这类 POST 搜索的书源）和 `http_get` 共用同一套限速、冷却、429 按 `Retry-After` 等待重试、403/451 换地址族、5xx 退避和错误分类逻辑
- 排队等间隔后再查一次冷却：某线程在等同域名的请求间隔时，如果别的线程刚把这个域名打进冷却（403/429），这一发请求不会再发出去（自己主动等过的 429 冷却不会误判成“别人刚打的冷却”）
- 连载追更：已下载的连载书可以只补新章节 —— 详情页「更新章节」、书架右键「更新后续章节」或命令面板（`Ctrl+K`）都能触发。重新抓线上目录，和本地章节对齐后只下载新章节追加到 TXT 末尾，老章节不重下、不改；文件头 `章节：N` 自动改写。原书地址解析不出目录时按书名重新搜一次并写回新地址；目录抓取失败、403、长时间限流会直接给出原因；中途失败或取消会保留 `.update.part` + `.update.json`，再点从断点续更；全部成功前不动原书（原子替换），本地和线上对不齐时按文件头章数续接并在提示里说明
- 下载线程碰到整站 403 / 451 立刻停下并保留断点（不会把“整站拒绝访问”当成缺章节一章章跳过）；未完成下载列表会显示已跳过几章
- 镜像域名切换是请求级的：验证镜像时只在本线程内临时覆盖主域名（`source_home_override`），聚合搜索与后台下载同时用同一书源时，别的线程读到的仍是已验证的主域名；只有请求成功才在锁内一次性提交全局主域名并写进 `settings.json`，全部失败不留任何痕迹
- 镜像健康管理：每个镜像的失败时间 / 连续失败次数都会记住，刚失败过的镜像 3 分钟内排到最后（候选全在冷却里时仍会照试，不会一直恢复不了）；试镜像时把单次超时压到 8 秒（书源自带的更短就用自带的），死域名不再拖满 20~25 秒；所有域名都失败时错误信息里会列出每个域名各自的原因（403/429 仍然保留原来的语义）
- 搬山人（多镜像站点）的时间预算与失败分类：搜索总耗时上限 25 秒、目录 45 秒；候选站点并发探测（单个 8 秒超时，探测失败的域名 5 分钟内不再重复试），搜索/目录/正文直接使用上次可用站点，不必先探测首页；拿到 Cloudflare 验证/限流页时按“限流、稍后再试”处理并冷却该域名 45 秒，不再误报“站点结构可能已变化”（只有页面正常返回但缺少 `bs3-model` 才判为改版）
- 爱丽丝小说网：主域名 `alicesw.cc`（繁体）+ 镜像 `ailisi.org`（简体），同一本书 id 一致可镜像切换。**搜索约 10 秒只能一次**（超了返回 429 + Retry-After，程序会按提示秒数自动等待重试）；目录按 50 章分页自动翻页；正文约 1000 字一页（`<cid>_2.html` 续页）会自动拼接为完整一章；章节页并发压到 2、请求间隔 0.45 秒避免触发站点 403；站点标记“暂不可读”的章节（`aria-disabled`，没有链接）会跳过且不误报目录不完整
- 肉书屋：GBK 站点的手机版，搜索走 POST，目录 `/book/<书号>_<页>/` 每页 20 章自动翻页（“最新章节”与“章节列表”两块里只取后者），正文去掉站点塞进来的采集水印行；镜像 `m.rouwenwu14.com`
- 云云小说网：GBK 站点，搜索走 POST，目录 `/infos/<书号>/` 每页 100 章自动翻页，正文 `div#booktxt`，长章节的 `_2/_3` 续页自动拼接（不会跟着“下一章”串到别章）
- 新御宅屋：UTF-8 站点，搜索走 POST（“总裁”这类词一次返回上千条，只取前 100 条），全部章节在 `/novel/list/<书号>/1.html`，正文 `div#nr1`；4 个同模板镜像（`mm.xyuzhaiwu.xyz`、`m.xyuzhaiwu.xyz`、`m.xyuzhaiwu3.com`、`m.yushuwu.club`）自动切换
- 内置“检测全部书源”，一键验证每个书源的连通性和解析；单个书源可做四步诊断（首页 → 搜索 → 目录 → 正文，整本文件型书源到书籍页），失败时把当时抓到的页面存到 `logs/source_diag_*.html`
- 书源健康记录超过 7 天时，启动后在后台静默巡检一次，有不可用的书源会给出提示；聚合搜索的下拉框和失败明细里也会标注“上次检测不可用”
- 健康记录按书源逐项加锁合并写入（巡检 / 诊断 / 手动检测同时跑不会互相覆盖）；巡检结果区分“✔ 可用”（搜到结果）与“⚠ 仅连通”（能连上但没搜到内容，没验证目录/正文），仅连通的不会再显示为正常
- 健康记录还能看到“上次试搜耗时”和“连续失败次数”（状态列显示 `✔ 可用 1.2s`，鼠标悬停看详情），用来区分偶尔超时一次和连续坏了好几次；设置页「停用不可用的」按上次检测结果一键停用所有 `✘ 不可用` 的书源，随时可以在勾选框里勾回来

**桌面体验**
- 无边框窗口、置顶、自由缩放、托盘式悬浮工具栏 / 进度栏
- 老板键：`Ctrl+Shift+H` 全局隐藏 / 显示；纯净模式：`Ctrl+Shift+J` 只留正文
- “隐身”开关：鼠标移出窗口自动隐藏，移回原区域自动恢复
- 命令面板（`Ctrl+K`）、窗口标题可伪装为文档名
- 单实例运行（第二次启动会唤出已有窗口；若锁冲突无法唤出会询问「仍然启动 / 退出」，不会静默并行）、异常自动落盘日志（`%APPDATA%\MinimalReader\logs`）、首次启动引导
- 设置写入防抖：拖动字体、亮度、侧栏宽度等连续操作只写一次 `settings.json`，退出前强制落盘
- 自动更新：启动时后台查询 GitHub Releases 最新版本（可在设置里关闭），也可手动「检查更新」；检查失败时可以直接从弹窗打开 Releases 页面；发现新版本可直接在程序里下载、校验 SHA-256，再一键替换当前 exe 并重启（旧文件改名 `.old`，下次启动自动删除）；也可以照旧打开 Releases 页面手动下载
- 更新器安全：自动下载安装**只接受带 SHA-256 校验信息的 `.exe` 附件**——Release 没声明 `digest` 就直接拒绝下载，提示去 Releases 页面手动下载；`.zip`（onedir 压缩包）只能手动下载解压；文件夹版（onedir）运行时不静默用单文件便携版覆盖，会提示改用对应的 zip；替换程序时先把更新包复制到 exe 同目录的 `.new` 临时文件并校验大小与 SHA-256，再同盘 `os.replace` 原子换名，任何一步失败都恢复 `.old`（不只是 target 不存在时才回滚），下次启动清理残留 `.old` / `.new`
- 更新下载源按顺序回退，进度框会显示当前用的是哪一个：**官方**（`api.github.com` 附件端点 → `github.com` 原始链接）→ **国内镜像**（前缀 + `github.com` 下载链接，如 `https://ghproxy.net/https://github.com/...`）。镜像站换域名很勤，可在 `settings.json` 的 `update/mirrors` 里改前缀列表（JSON 数组，`[]` 表示只用官方）；所有下载源共用 Release 里的 SHA-256，镜像传坏或被篡改都会校验失败并自动换下一个源；镜像连得上但龟速（20 秒内平均低于 20 KB/s）也会自动换下一个源（该判据只对镜像，官方源不走）

```json
{
  "update/mirrors": ["https://ghproxy.net/", "https://gh.ddlc.top/"]
}
```

## 直接使用

从 [Releases](../../releases) 下载 `NovelReader-Portable.exe`（单文件便携版，双击即用，无需安装 Python）。
也可以自行打包：onedir 版本（`dist\NovelReader\NovelReader.exe`）启动更快，`NovelReader-Portable.exe` 方便单文件分发。

## 从源码运行

需要 Windows + Python 3.10 及以上。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe .\online_reader.pyw
```

> `keyboard`（全局快捷键）必须安装在运行本程序的解释器里；没装也能用，只是全局快捷键不可用。

### 运行测试与静态检查

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m ruff check novelreader tests
.\.venv\Scripts\python.exe -m pytest
```

静态检查用 ruff（`ruff.toml`：E/F/W 规则，忽略 E501），CI 里同样跑 `ruff check novelreader tests`。
测试以 Qt 离屏模式运行，用临时配置文件和临时 APPDATA，不会碰真实设置，也不需要联网。

## 打包成 exe

```powershell
.\build_exe.bat
```

产物：

| 路径 | 说明 |
|---|---|
| `dist\NovelReader\NovelReader.exe` | 推荐：onedir，启动快（约 1.6 秒），目录整体分发（Release 里打包成 `NovelReader-onedir-win64.zip`） |
| `dist\NovelReader-Portable.exe` | 单文件便携版（每次启动需解压，约 3 秒） |

构建配置见 `NovelReader.spec` / `NovelReader-Portable.spec` / `NovelReader.manifest`（DPI 感知声明）与 `splash.png`（启动闪屏）。

## 书源配置

首次启动会在 `%APPDATA%\MinimalReader\sources.json` 生成模板，也可以在「设置 → 书源 → 书源配置」里直接打开：

```json
{
  "bqg9": {
    "name": "笔趣阁（内置）",
    "enabled": true,
    "homes": ["https://www.bqg9.xyz"],
    "mobile": "https://m.bqg9.xyz"
  },
  "banshanren": {
    "enabled": true,
    "homes": ["https://www.banshanren.app/", "https://www.banshanren2.com"]
  },
  "alicesw": {
    "enabled": true,
    "homes": ["https://www.alicesw.cc", "https://www.ailisi.org"],
    "concurrency": 2,
    "request_interval": 0.6
  },
  "zxcs": {
    "enabled": true,
    "homes": ["https://zxcs.zip"],
    "probe_keyword": "诡秘之主"
  }
}
```

- `homes`：候选域名，**第一项为主域名**，其余为镜像备选；主域名连不上时自动切换镜像并记住可用的那个；
- `bqg9` 用 `mobile` 指定移动版域名；`banshanren` 的 `homes` 第一项是“回家的路”，其余是阅读站候选；
- `enabled: false` 停用该书源（不参与聚合搜索与批量检测）；
- `concurrency`（可选）：同时抓取的章节数，1~8；`request_interval`（可选）：同一域名两次请求的间隔下限（秒），0~10。不写就沿用书源自带的限速值（站点限流紧的书源默认值已经调低）；
- `probe_keyword`（可选）：这个书源在「检测全部书源 / 诊断当前书源」时用来试搜的书名，不写就用书源自带的默认值（多数是 `斗破苍穹`，知轩藏书是 `诡秘之主`）；
- 启用 / 停用、候选域名、检测关键词也可以直接「设置 → 书源」里改（勾选框 + 「编辑书源…」弹窗），保存后立即生效，不用重启；手工改本文件后点「重新加载配置」即可生效（不点则重启后生效）。

默认书源（14 个）：笔趣阁、搬山人小说网、天空书屋、知轩藏书、80小说网、云轩阁小说网、奇书网、宝书网、书库小说、天天小说库、爱丽丝小说网、肉书屋、云云小说网、新御宅屋。

## 快捷键

| 快捷键 | 功能 |
|---|---|
| `Ctrl+O` | 打开文件 |
| `Ctrl+K` | 命令面板 |
| `Ctrl+F` / `F3` | 搜索 / 查找下一个 |
| `Ctrl+B` | 添加书签 |
| `Ctrl+,` | 阅读设置 |
| `F11` | 全屏切换 |
| `Esc` | 关面板 / 关搜索 / 退全屏 / 退出纯净模式 |
| `Ctrl+Shift+H` | 全局：隐藏 / 显示窗口 |
| `Ctrl+Shift+J` | 全局：切换纯净模式 |

## 数据与配置位置

| 内容 | 位置 |
|---|---|
| 设置项（字体、主题、书源、进度等） | `%APPDATA%\MinimalReader\settings.json`（v1.3.0 起；首次启动自动从旧注册表迁移） |
| 缓存、封面、目录缓存（`toc_cache`）、日志、书源配置 | `%APPDATA%\MinimalReader` |
| 默认书架 / 下载目录 | `文档\NovelReader`（可在设置里修改） |

## 目录结构

```
online_reader.pyw          启动入口：保留“双击 .pyw 时换解释器”的引导，然后调用 novelreader.app
novelreader/               主程序包
  __init__.py              版本号、更新地址等常量
  app.py                   启动流程：单实例锁、设置迁移、主循环
  paths.py                 应用数据目录 / 默认书架 / 打包资源路径
  settings.py              设置存储（settings.json）、类型转换、旧注册表迁移
  logs.py                  异常与运行日志
  net.py                   网络抓取（限速、缓存、编码识别、HTTP、更新检查）
  htmlutil.py              HTML 切片与正文清洗
  models.py                数据对象（BookHit / Book / ChapterRef …）与书源基类
  sources/                 内置书源 + sources.json 配置与镜像域名自动匹配
    bqg9.py / banshanren.py / tkshuw.py / zxcs.py / txt80.py
    yunxuange.py / qishuxia.py / baoshubook.py / sjshuku.py / ttnovels.py / alicesw.py
    roushuwu.py / yunyunxs.py / xyuzhaiwu.py
    filedownload.py        整本文件型书源下载引擎
  config.py                阅读设置默认值与读写（cfg/*）
  themes.py                主题配色、亮度/纯净度计算与全局 QSS
  utils.py                 文件名 / 元数据 / 封面 / 编码等工具
  book.py                  Book：TXT / EPUB 解析、章节识别与渲染分段
  threads.py               后台线程（搜索 / 下载 / 连载更新 / 书源诊断 / 刷新目录 / 更新检查）与断点扫描
  book_update.py           连载书增量更新：本地章节与线上目录对齐、只追加新章节、改写章节总数
  book_delete.py           删除本地书籍：删文件 + 清理元数据、附属文件与阅读记录
  toc_cache.py             目录（TOC）持久化缓存（7 天 TTL、损坏/过期自动清理）
  update.py                更新包多下载源（官方 + 国内镜像）、强制 SHA-256 校验、原子替换可执行文件
  hotkeys.py               全局快捷键（keyboard 可选依赖）
  ui/
    main_window.py         主窗口（阅读、快捷键、纯净模式、断点/书签/进度等）
    update_mixin.py        主窗口的更新流程（检查 / 下载 / 校验替换）
    stealth_mixin.py       主窗口的隐身 / 悬停显隐 / 老板键显示切换
    shelf_mixin.py         主窗口的书架联动（扫描 / 分类 / 清缓存 / 删除书籍）
    book_update_mixin.py   主窗口的连载更新流程（检查 / 进度 / 刷新详情 / 保持阅读位置）
    widgets.py             通用控件（阅读视图、悬浮栏、搜索栏、命令面板等）
    settings_page.py       设置页
    source_dialogs.py      书源域名编辑弹窗（增删候选域名 / 调整主域名与镜像顺序）
    shelf_page.py          书架页 + 分类管理
    detail_page.py         书籍详情页 + 首次运行引导
    side_panel.py          左侧栏容器
    net_search.py          网络搜书对话框（搜索 / 聚合 / 下载队列）
NovelReader.spec           PyInstaller 配置：onedir（推荐）
NovelReader-Portable.spec  PyInstaller 配置：onefile（便携版）
NovelReader.manifest       Windows 清单：PerMonitorV2 DPI 感知 + 长路径
build_exe.bat              一键打包两个版本
app_icon.ico / splash.png  图标与启动闪屏
requirements.txt           运行依赖
requirements-dev.txt       开发依赖（pytest、ruff）
ruff.toml                  静态检查配置（E/F/W 规则，忽略 E501）
pytest.ini / tests/        回归测试（离屏 Qt，不联网、不写真实配置）
.github/workflows/         GitHub Actions：ci.yml（测试）与 release.yml（打标签自动发布）
novel_reader.pyw           早期版本（历史存档，不参与构建）
new-novel_reader.pyw       早期版本（历史存档，不参与构建）
_probe.py / _probe_home.py 开发期书源探测脚本
```

## 自动发布新版本

推一个 `v*` 标签即可，GitHub Actions 会自动跑静态检查 + 测试、打包 onedir 与单文件便携版，并创建 Release 上传附件：

```powershell
git tag -a v1.3.0 -m "NovelReader v1.3.0"
git push origin v1.3.0
```

工作流见 `.github/workflows/release.yml`（`ci.yml` 在推 main / PR 时只跑检查与测试）。

## 免责声明

- 本项目仅是一个阅读器工具，不存储、不托管任何小说内容。
- 内置网络书源均来自公开的第三方网站，内容版权归原网站及作者所有；程序只做页面解析与下载，请勿用于商业用途，并请支持正版阅读。
- 第三方站点可能改版、限流或失效，可通过 `sources.json` 自行调整域名，或使用「设置 → 检测全部书源」排查。
- 使用本软件产生的任何后果由使用者自行承担。

## License

[MIT](LICENSE)
