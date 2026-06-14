# 使用指南

## 环境搭建

### 1. 安装 Python 3.8+

```bash
python3 --version
```

### 2. 安装依赖

```bash
pip install requests
```

### 3. 配置 API Key

```bash
# 复制配置模板
cp config.example.json config.json

# 编辑 config.json
# 将 api_key 改为你的 DeepSeek API Key
```

`config.json` 完整配置项：

```json
{
  "api": {
    "api_key": "sk-your-api-key-here",
    "api_base": "https://api.deepseek.com/v1/chat/completions",
    "model": "deepseek-chat",
    "temperature": 0.2
  },
  "news": {
    "fetch_timeout": 10,
    "stock_cooldown_seconds": 300,
    "check_interval": 30
  }
}
```

| 配置项 | 说明 |
|--------|------|
| `api.api_key` | DeepSeek API Key（必填） |
| `api.api_base` | API 地址，可切换其他服务商 |
| `api.model` | 模型名，如 deepseek-chat |
| `api.temperature` | AI 输出温度（0-1） |
| `news.fetch_timeout` | 新闻抓取超时（秒） |
| `news.stock_cooldown_seconds` | 标的冷却时间（秒） |
| `news.check_interval` | 后台检查间隔（秒） |

### 切换其他 AI 服务商

```json
{
  "api": {
    "api_base": "https://api.siliconflow.cn/v1/chat/completions",
    "model": "deepseek-ai/DeepSeek-V3"
  }
}
```

## 运行

```bash
python3 news.py
```

## GUI 界面说明

### 主界面分区

| 区域 | 说明 |
|------|------|
| 左上新闻列表 | 显示最新 200 条新闻，已分析灰显 |
| 右上策略面板 | 显示 AI 生成的买卖策略 |
| 下方信息栏 | 状态信息、操作按钮 |

### 常用操作

- **双击新闻**：查看新闻详情及 AI 分析结果
- **查看分析文件**：选中新闻后查看对应 AI 分析内容
- **📅 查看日志**：按日期查看当天所有 AI 分析记录
- **刷新**：手动从新浪财经重新拉取新闻
- **清空缓存**：清除本地缓存目录

### 手动策略配置

通过 GUI 的"手动策略"功能可以配置关键词匹配条件：

- 设置关键词（多个用空格分隔）
- 选择操作（买入/卖出）
- 设置目标股票代码和数量
- 当新新闻匹配关键词时自动触发

## 输出文件

| 路径 | 格式 | 说明 |
|------|------|------|
| `news_cache/news_YYYY-MM-DD.json` | JSON | 每日新闻缓存 |
| `news_auto_strategies/{code}.json` | JSON | 每个标的的买卖策略文件 |
| `news_ai_analysis_logs/analysis_YYYY-MM-DD.json` | JSONL | AI 分析记录（每行一个 JSON） |
| `news_strategy_config/*.json` | JSON | 手动策略配置 |
| `news_strategy_log.txt` | Text | 运行日志 |

### 策略文件格式

```json
{
  "code": "518880",
  "market": "sh",
  "cooldown": 60,
  "conditions": [
    {
      "id": "cond_1680000000",
      "type": "stock_price",
      "action": "buy",
      "stock_code": "518880",
      "operator": "≤",
      "value": 5.32,
      "price": 5.32,
      "quantity": 100,
      "status": "pending",
      "time": null
    }
  ]
}
```

## 常见问题

**Q: 启动后新闻列表为空？**
A: 等待几秒，后台线程会自动拉取新闻。如果网络环境无法访问新浪，请检查网络。

**Q: AI 分析失败怎么办？**
A: 检查 `config.json` 中的 `api_key` 是否正确。DeepSeek API 需要注册获取 Key。

**Q: 策略文件不生成？**
A: AI 分析只有置信度 >= 70% 且情感明确的标的才会生成策略。新闻本身可能不包含明确交易信号。

**Q: 无法访问新浪财经？**
A: 国内网络环境才能访问 `roll.news.sina.com.cn`。海外网络会失败。
