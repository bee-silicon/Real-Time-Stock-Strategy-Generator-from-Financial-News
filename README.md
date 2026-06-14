# 监控财经新闻实时生成股票自动买卖策略

从新浪财经滚动新闻 API 实时获取最新财经新闻，利用 AI（DeepSeek）进行分析，自动识别相关股票/ETF 并生成买卖策略文件。

## 系统流程

```
新浪财经滚动新闻 API → 本地缓存 (news_cache/)
    ↓
新闻去重（已分析的不重复分析）
    ↓
DeepSeek AI 分析 → 识别相关标的（股票/ETF/板块）
    ↓
生成策略文件 (news_auto_strategies/{code}.json)
    ↓
同一标的 5 分钟冷却期
    ↓
GUI 界面实时显示
```

## 功能特性

### 📡 新闻抓取
- 新浪财经滚动新闻 2 路并行获取（每页 100 条）
- 本地 JSON 缓存（按日期分文件 `news_cache/news_YYYY-MM-DD.json`）
- 增量去重（已分析标记不重复分析）
- 自动后台刷新（默认 30 秒间隔）

### 🤖 AI 策略分析
- DeepSeek 驱动，60 秒超时 + 3 次重试
- 识别多类型标的：股票、ETF、行业板块、概念股
- 支持本地映射表补充代码（40+ 板块/商品 → ETF 代码）
- 分析结果含：情感/操作/价格区间/目标价/止损价/置信度
- 同标的 5 分钟冷却期

### 📝 策略管理
- 自动生成策略 JSON（买入/卖出触发条件）
- 手动策略条件配置（关键词匹配）
- 策略文件保存在 `news_auto_strategies/`

### 🖥️ GUI 界面
- 深色主题，1600×950 布局
- 新闻列表（时间/来源/标题/分析状态）
- AI 策略面板（代码/动作/价格/状态/时间）
- 双击新闻查看详情及 AI 分析结果
- 查看分析文件、按日期查看日志
- 手动刷新、清空缓存

## 项目结构

```
├── news.py                    # 主程序（单文件）
├── config.json                # 配置文件（API Key，已 .gitignore）
├── config.example.json        # 配置模板
├── README.md                  # 本文件
├── USAGE_GUIDE.md             # 使用指南
├── CHANGELOG.md               # 更新日志
├── LICENSE                    # MIT License
├── requirements.txt           # 依赖清单
├── news_cache/                # 新闻缓存（自动生成）
├── news_auto_strategies/      # AI 生成的策略（自动生成）
├── news_ai_analysis_logs/     # AI 分析日志（自动生成）
├── news_strategy_config/      # 手动策略配置（自动生成）
└── news_strategy_log.txt      # 运行日志（自动生成）
```

## 快速开始

```bash
# 1. 安装依赖
pip install requests

# 2. 复制配置模板
cp config.example.json config.json

# 3. 编辑 config.json，填入你的 DeepSeek API Key
#    "api_key": "sk-your-key-here"

# 4. 启动
python3 news.py
```

## 数据源

- **新闻**: 新浪财经滚动新闻 API（`roll.news.sina.com.cn`）
- **实时行情**: 腾讯财经行情 API（`qt.gtimg.cn`），新浪备用
- **AI 分析**: DeepSeek Chat API（需自行配置 API Key）

## 依赖

```
requests
```

Python 标准库（tkinter/json/threading 等）无需额外安装。

## 许可证

MIT License

## 免责声明

本系统仅供学习和研究使用，不构成任何投资建议。AI 分析可能不准确，请结合个人判断。股市有风险，投资需谨慎。
