# 学习通自动提交作业桌面端项目：合并版分步骤实施计划

> 设计目标：把「脚本化自动提交」与「Windows 桌面端程序」两条路线合并为一份可执行的路线图，最终交付一个可后台运行、带扁平化 UI、支持 LLM 配置、可扩展的 exe 程序。
>
> 设计原则：
> 1. **积木式开发**：每个功能拆成独立模块，每步有明确输入、输出、验收测试。
> 2. **前后端分离**：Qt UI 与自动化引擎解耦，便于单独测试和后期迭代。
> 3. **后台运行友好**：最小化到托盘、低资源占用、不阻塞用户做其他事。
> 4. **可扩展**：预留插件接口，方便后续加功能。

---

## 一、总体架构

```
┌────────────────────────────────────────────────────────────────┐
│                      桌面 UI 层（PySide6）                    │
│  总览 | 课程选择 | 作业选择 | LLM 配置 | 定时 | 日志 | 扩展    │
└───────────────────────┬────────────────────────────────────────┘
                        │  Qt 信号/槽 / 事件总线
┌───────────────────────▼────────────────────────────────────────┐
│                     自动化引擎（QThread）                       │
│  登录 → 课程发现 → 作业发现 → 题目抓取 → 答案生成 → 回填 → 提交 │
│  状态机：IDLE / LOGINNING / FETCHING / ANSWERING / SUBMITTING    │
└───────────────────────┬────────────────────────────────────────┘
                        │
┌───────────────────────▼────────────────────────────────────────┐
│                    LLM 服务层（可插拔）                         │
│       DeepSeek / OpenAI / 本地模型 / 后续可扩展                    │
└────────────────────────────────────────────────────────────────┘
```

---

## 二、技术栈

| 模块 | 技术 | 说明 |
|------|------|------|
| 语言 | Python 3.11+ | 爬虫与 UI 统一技术栈 |
| 浏览器自动化 | Playwright | 反爬强，支持 headless |
| UI | PySide6 | Qt 原生控件，LGPL 友好 |
| 后台运行 | QThread + 状态机 | 不阻塞 UI |
| 打包 exe | PyInstaller | 单文件或文件夹分发 |
| 配置/数据 | SQLite + Pydantic | 课程、作业、答案、配置持久化 |
| 日志 | loguru | 文件 + UI 实时显示 |
| 通知 | Win Toast | 原生托盘通知 |
| 扩展 | 插件基类 + 管理器 | 预留 hook |

---

## 三、项目目录

```
chaoxing-auto-gui/
├── main.py                          # 程序入口
├── src/
│   ├── app.py                       # Qt 应用启动
│   ├── config/
│   │   ├── manager.py               # 配置读写
│   │   └── models.py                # Pydantic 配置类
│   ├── core/
│   │   ├── engine.py                  # 自动化引擎（QThread + 状态机）
│   │   ├── state.py                   # 状态枚举
│   │   ├── signals.py                 # 全局信号
│   │   ├── auth.py                    # 登录
│   │   ├── course.py                  # 课程发现
│   │   ├── fetcher.py                 # 题目抓取
│   │   ├── answerer.py                # 答案生成
│   │   └── submitter.py               # 提交
│   ├── ui/
│   │   ├── main_window.py            # 主窗口
│   │   ├── tray.py                   # 系统托盘
│   │   ├── theme.py                  # 扁平化 QSS 主题
│   │   ├── widgets/                  # 通用组件
│   │   └── tabs/                     # 各功能页
│   │       ├── dashboard_tab.py      # 总览/控制
│   │       ├── courses_tab.py        # 课程选择
│   │       ├── assignments_tab.py    # 作业选择
│   │       ├── llm_tab.py            # LLM 配置
│   │       ├── schedule_tab.py       # 定时任务
│   │       ├── logs_tab.py           # 日志
│   │       └── plugins_tab.py        # 扩展
│   ├── llm/
│   │   ├── base.py                   # LLM 基类
│   │   ├── factory.py                # 工厂
│   │   ├── deepseek_provider.py
│   │   ├── openai_provider.py
│   │   └── local_provider.py
│   ├── plugins/
│   │   ├── base.py                   # 插件基类
│   │   ├── manager.py                # 插件管理器
│   │   └── __init__.py
│   ├── db/
│   │   └── db.py                     # SQLite 数据模型与操作
│   ├── utils/
│   │   ├── logger.py                 # 日志
│   │   └── constants.py              # 常量
│   └── resources/
│       ├── icons/
│       └── styles/                   # QSS 文件
├── build/
│   ├── build.py                      # 打包脚本
│   └── chaoxing_auto.spec            # PyInstaller 配置
├── tests/                            # 单元/集成测试
├── requirements.txt
├── README.md
└── .gitignore
```

---

## 四、分阶段步骤清单

### Phase 1 环境与项目骨架（2~3 小时）

| 步骤 | 任务 | 输出 | 验收测试 |
|------|------|------|----------|
| 1.1 | 创建项目目录、安装依赖 | 目录结构、requirements.txt | PySide6/Playwright 可导入 |
| 1.2 | 编写配置文件类（Pydantic）和 config.yaml 模板 | config/manager.py、models.py | 配置读写正确，字段校验通过 |
| 1.3 | 封装统一日志模块 | logger.py | 同时输出到文件和 UI 接收端 |
| 1.4 | 最小 PySide6 窗口 | main.py、app.py | 运行后弹出窗口，可关闭 |
| 1.5 | 配置 PyInstaller，打包第一个 exe | build/、dist/*.exe | 双击 exe 弹出窗口，内存 < 150 MB |

### Phase 2 自动化引擎与状态机（3~4 小时）

| 步骤 | 任务 | 输出 | 验收测试 |
|------|------|------|----------|
| 2.1 | 设计状态机与信号系统 | state.py、signals.py | 状态切换信号可被外部接收 |
| 2.2 | 实现 AutomationEngine（QThread） | engine.py | start/pause/stop 响应正确 |
| 2.3 | 集成登录模块 | auth.py | 登录成功/失败发送信号 |
| 2.4 | 集成课程/作业发现 | course.py | 返回课程/作业列表 |
| 2.5 | 集成题目抓取 | fetcher.py | 单选/多选/判断/填空/简答可解析 |
| 2.6 | 集成答案生成 | answerer.py | 本地题库 + LLM 答题 |
| 2.7 | 集成提交模块 | submitter.py | 回填 + 保存 + 提交 |
| 2.8 | 端到端流程验证 | engine 完整链路 | 一门课程作业从登录到提交跑通 |

### Phase 3 数据持久化（2~3 小时）

| 步骤 | 任务 | 输出 | 验收测试 |
|------|------|------|----------|
| 3.1 | 设计 SQLite 表结构 | db.py | questions、answers、courses、assignments、logs 表可用 |
| 3.2 | 实现题目缓存与去重 | db.py | 重复抓取不新增重复记录 |
| 3.3 | 实现答案库增删改查 | answer_db 模块 | 按 hash 查询命中 |
| 3.4 | 实现配置持久化 | config/manager.py | 重启后配置保留 |

### Phase 4 LLM 服务层（2~3 小时）

| 步骤 | 任务 | 输出 | 验收测试 |
|------|------|------|----------|
| 4.1 | 定义 LLM 基类与工厂 | llm/base.py、factory.py | 根据配置创建对应 provider |
| 4.2 | 接入 DeepSeek | deepseek_provider.py | API 调用返回标准格式答案 |
| 4.3 | 接入 OpenAI | openai_provider.py | API 调用返回标准格式答案 |
| 4.4 | 预留本地模型接口 | local_provider.py | 基类实现，可后续扩展 |
| 4.5 | 答案缓存与复核 | review_answer.py | 提交前可预览答案 |

### Phase 5 扁平化 UI 主框架（3~4 小时）

| 步骤 | 任务 | 输出 | 验收测试 |
|------|------|------|----------|
| 5.1 | 设计扁平化 QSS 主题 | theme.py、resources/styles/flat.qss | 界面风格统一，无复杂动画 |
| 5.2 | 主窗口 + 左侧导航 | main_window.py | 标签页切换正常，可最大化/最小化 |
| 5.3 | 系统托盘 | tray.py | 最小化到托盘，右键菜单可用 |
| 5.4 | 通用组件封装 | widgets/ | 按钮、卡片、开关等组件复用 |

### Phase 6 各功能标签页（4~6 小时）

| 步骤 | 任务 | 输出 | 验收测试 |
|------|------|------|----------|
| 6.1 | 总览页：状态显示 + 开始/暂停/停止 | dashboard_tab.py | 按钮控制引擎状态 |
| 6.2 | 课程选择页：列表 + 全选/反选/筛选 | courses_tab.py | 选择状态持久化 |
| 6.3 | 作业选择页：按课程分组显示 + 勾选 | assignments_tab.py | 分组正确，选择同步 |
| 6.4 | LLM 配置页：Provider/API Key/temperature/max_tokens/思考强度 | llm_tab.py | 配置保存，测试连接成功 |
| 6.5 | 定时任务页：启用/间隔/启动自动运行 | schedule_tab.py | 配置持久化 |
| 6.6 | 日志页：实时滚动 + 筛选 + 导出 | logs_tab.py | 日志实时显示，导出成功 |
| 6.7 | 扩展页：显示已加载插件 | plugins_tab.py | 插件列表正确显示 |

### Phase 7 后台运行与资源控制（2~3 小时）

| 步骤 | 任务 | 输出 | 验收测试 |
|------|------|------|----------|
| 7.1 | 引擎在 QThread 中运行，不阻塞 UI | engine.py | 自动化运行时 UI 可交互 |
| 7.2 | 最小化到托盘继续运行 | tray.py | 托盘显示运行中状态 |
| 7.3 | 控制并发和资源占用 | engine.py | 单浏览器实例，CPU < 20%，内存 < 300 MB |
| 7.4 | 随机延时和限速 | throttle.py | 操作间隔符合配置 |
| 7.5 | 反检测增强 | stealth.py | navigator.webdriver 隐藏，UA 真实 |

### Phase 8 插件与扩展接口（2~3 小时）

| 步骤 | 任务 | 输出 | 验收测试 |
|------|------|------|----------|
| 8.1 | 设计插件基类 | plugins/base.py | 包含 on_init/on_start/on_stop/on_event |
| 8.2 | 实现插件管理器 | plugins/manager.py | 自动扫描加载 plugins 目录 |
| 8.3 | 在引擎中预留 hook | engine.py | pre_login/post_fetch/pre_submit/post_submit |
| 8.4 | 示例插件 | plugins/example.py | 示例插件可加载并响应 hook |

### Phase 9 构建与发布（2~3 小时）

| 步骤 | 任务 | 输出 | 验收测试 |
|------|------|------|----------|
| 9.1 | 完善 PyInstaller spec | build/chaoxing_auto.spec | 资源文件正确打包 |
| 9.2 | 单文件 exe 打包 | dist/chaoxing_auto_gui.exe | 独立运行，无需额外安装 |
| 9.3 | 安装程序（可选） | setup.exe / NSIS | 可安装卸载 |
| 9.4 | 编写 README 和使用说明 | README.md | 用户可独立使用 |

### Phase 10 测试与优化（贯穿全程）

| 步骤 | 任务 | 输出 | 验收测试 |
|------|------|------|----------|
| 10.1 | 单元测试 | tests/ | pytest 通过 |
| 10.2 | 集成测试 | 端到端脚本 | 一门课程作业跑通 |
| 10.3 | 反检测测试 | bot.sannysoft.com | 关键检测项通过 |
| 10.4 | 性能测试 | 任务管理器 | 后台运行时资源占用达标 |

---

## 五、实施顺序

```
Phase 1 项目骨架与打包
    ↓
Phase 2 自动化引擎核心
    ↓
Phase 3 数据持久化
    ↓
Phase 4 LLM 服务层
    ↓
Phase 5 UI 主框架
    ↓
Phase 6 各功能页面
    ↓
Phase 7 后台运行与资源控制
    ↓
Phase 8 插件扩展接口
    ↓
Phase 9 构建发布
    ↓
Phase 10 测试优化
```

---

## 六、验收总标准

| 模块 | 通过标准 |
|------|----------|
| exe 可运行 | 双击独立运行，无需 Python 环境 |
| UI | 扁平化风格，标签页切换流畅，无复杂动画 |
| 课程/作业选择 | 从学习通导入的课程和作业可正常显示并选择 |
| LLM 配置 | 至少 DeepSeek/OpenAI 可切换、可测试连接 |
| 自动化流程 | 登录 → 抓取 → 答题 → 提交 跑通 |
| 后台运行 | 最小化到托盘，不干扰用户其他操作 |
| 资源占用 | 后台运行时 CPU < 20%，内存 < 300 MB |
| 扩展性 | 插件目录新增插件后，管理器可识别加载 |

---

## 七、交付物

1. `chaoxing-auto-gui/dist/chaoxing_auto_gui.exe`：可执行程序
2. `chaoxing-auto-gui/`：完整源码
3. `README.md`：使用说明
4. 测试用例与报告

---

## 八、下一步建议

确认本合并计划后，我将从 **Phase 1 第 1 步** 开始，先搭建项目骨架并完成最小 exe 打包。
