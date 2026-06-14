#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
财经新闻量化交易策略系统
=========================
从新浪财经滚动新闻 API 实时获取财经新闻，利用 AI（DeepSeek）进行分析，
自动识别受影响的相关股票和 ETF，生成买卖策略文件。

功能：
- 新浪财经 2 路并行抓取 + 本地缓存去重
- AI 专业分析新闻，识别多个相关标的（股票/ETF/板块）
- 自动生成标准格式策略文件到 news_auto_strategies/
- 同一标的 5 分钟冷却期，避免重复策略
- AI 分析结果按日保存（news_ai_analysis_logs/analysis_YYYY-MM-DD.json）
- 完整 GUI 界面：新闻列表、策略面板、分析记录
- 双击查看新闻详情及 AI 分析结果
- 图形化查看 AI 分析日志
- 手动策略条件配置（关键词匹配）

用法：
    python3 news.py
    # 首次运行请先复制配置模板：cp config.example.json config.json
    # 然后编辑 config.json 填入你的 DeepSeek API Key
"""

import os
import json
import time
import threading
import tkinter as tk
from tkinter import ttk, messagebox, filedialog, scrolledtext
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Any, Tuple
import urllib.request
import ssl
import subprocess
import requests
import random
import re
import hashlib
import shutil
from concurrent.futures import ThreadPoolExecutor, as_completed

# ==================== 配置 ====================
CONFIG_FILE = "config.json"

def load_config() -> dict:
    """从 config.json 加载配置（API Key、模型、参数等）"""
    default = {
        "api": {
            "api_key": "",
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
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, 'r', encoding='utf-8') as f:
                user = json.load(f)
            def deep_merge(base, override):
                for k, v in override.items():
                    if k in base and isinstance(base[k], dict) and isinstance(v, dict):
                        deep_merge(base[k], v)
                    else:
                        base[k] = v
            deep_merge(default, user)
        except Exception as e:
            print(f"[警告] 加载 {CONFIG_FILE} 失败: {e}，使用默认配置")
    return default

_CONFIG = load_config()

DEEPSEEK_API_KEY = _CONFIG["api"]["api_key"]
AI_API_BASE = _CONFIG["api"]["api_base"]
AI_MODEL = _CONFIG["api"]["model"]
AI_TEMPERATURE = _CONFIG["api"]["temperature"]
FETCH_TIMEOUT = _CONFIG["news"]["fetch_timeout"]
STOCK_COOLDOWN_SECONDS = _CONFIG["news"]["stock_cooldown_seconds"]
DEFAULT_CHECK_INTERVAL = _CONFIG["news"]["check_interval"]

CONFIG_DIR = "news_strategy_config"                # 手动策略配置目录
AI_STRATEGY_DIR = "news_auto_strategies"           # AI生成的策略保存目录
AI_ANALYSIS_LOG_DIR = "news_ai_analysis_logs"      # AI分析结果日志保存目录
SETTINGS_FILE = "news_strategy_settings.json"
LOG_FILE = "news_strategy_log.txt"
CACHE_DIR = "news_cache"                           # 新闻缓存目录

# 本地映射表（用于补充AI未返回的代码）
COMMODITY_TO_ETF = {
    '原油': '162411',
    '黄金': '518880',
    '白银': '161226',
    '铜': '159985',
    '铝': '512400',
    '煤炭': '515220',
    '钢铁': '515210',
    '新能源': '516160',
    '光伏': '515790',
    '半导体': '512480',
    '芯片': '159995',
    '医药': '512010',
    '消费': '159928',
    '军工': '512660',
    '证券': '512880',
    '银行': '512800',
    '房地产': '512200',
}

SECTOR_TO_ETF = {
    '军工': '512660',
    '半导体': '512480',
    '芯片': '159995',
    '新能源': '516160',
    '光伏': '515790',
    '医药': '512010',
    '消费': '159928',
    '证券': '512880',
    '银行': '512800',
    '房地产': '512200',
}

# 颜色定义
BG_COLOR = "#1E1E1E"
FG_COLOR = "#FFFFFF"
ENTRY_BG = "#333333"
BTN_BG = "#3C3C3C"
BTN_ACTIVE = "#4A4A4A"
HIGHLIGHT = "#2D5A8A"
UP_COLOR = "#FF3333"
DOWN_COLOR = "#33CC33"
FLAT_COLOR = "#FFFFFF"
TREE_BG = "#252525"
TREE_FG = "#CCCCCC"
HEADING_BG = "#333333"
HEADING_FG = "#FFFFFF"

FONT = ('微软雅黑', 10)
FONT_BOLD = ('微软雅黑', 10, 'bold')
FONT_SMALL = ('微软雅黑', 9)

# ==================== 数据获取函数（股票/ETF实时行情）====================
SESSION = requests.Session()
SESSION.trust_env = False
SESSION.proxies = {'http': None, 'https': None}

def fetch_from_tencent_stock(market, code):
    """腾讯财经数据源（返回完整字典，成交额单位为万）"""
    prefix = market.lower()
    url = f'http://qt.gtimg.cn/q={prefix}{code}'
    try:
        resp = SESSION.get(url, timeout=FETCH_TIMEOUT)
        resp.encoding = 'gbk'
        data = resp.text
        if data.startswith('v_'):
            parts = data.split('="')[1].split('~')
            if len(parts) > 45:
                price = float(parts[3])
                pre_close = float(parts[4])
                if pre_close != 0:
                    change = price - pre_close
                    change_percent = (change / pre_close) * 100
                    change_percent = round(change_percent, 2)
                    data_dict = {
                        'price': price,
                        'prev_close': pre_close,
                        'open': float(parts[5]) if parts[5] else 0,
                        'high': float(parts[33]) if parts[33] else 0,
                        'low': float(parts[34]) if parts[34] else 0,
                        'volume': float(parts[36]) if len(parts) > 36 else 0,
                        'amount': float(parts[37]) if len(parts) > 37 else 0,
                        'turnover': float(parts[38]) if len(parts) > 38 else 0,
                        'pe': float(parts[39]) if len(parts) > 39 else 0,
                        'pb': float(parts[46]) if len(parts) > 46 else 0,
                        'market_cap': float(parts[44]) if len(parts) > 44 else 0,
                        'amplitude': float(parts[43]) if len(parts) > 43 else 0,
                        'change_percent': change_percent,
                        'source': '腾讯财经'
                    }
                    return data_dict
    except Exception as e:
        print(f"腾讯财经数据源失败: {e}")
    return None

def fetch_from_sina_stock(market, code):
    """新浪财经数据源（返回完整字典，成交额单位为元）"""
    url = f'http://hq.sinajs.cn/list={market}{code}'
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
        'Referer': 'http://finance.sina.com.cn',
    }
    try:
        resp = SESSION.get(url, headers=headers, timeout=FETCH_TIMEOUT)
        if resp.status_code != 200:
            return None
        resp.encoding = 'gbk'
        data = resp.text.strip()
        if data.startswith('var hq_str'):
            content = data.split('="')[1].rstrip('";')
            parts = content.split(',')
            if len(parts) >= 32:
                price = float(parts[3])
                pre_close = float(parts[2])
                if pre_close != 0:
                    change = price - pre_close
                    change_percent = (change / pre_close) * 100
                    change_percent = round(change_percent, 2)
                    data_dict = {
                        'price': price,
                        'prev_close': pre_close,
                        'open': float(parts[1]) if parts[1] else 0,
                        'high': float(parts[4]) if parts[4] else 0,
                        'low': float(parts[5]) if parts[5] else 0,
                        'volume': float(parts[8]) if len(parts) > 8 else 0,
                        'amount': float(parts[9]) if len(parts) > 9 else 0,
                        'change_percent': change_percent,
                        'source': '新浪财经'
                    }
                    return data_dict
    except Exception as e:
        print(f"新浪股票解析错误: {e}")
    return None

def fetch_from_eastmoney_stock(market, code):
    """东方财富数据源（返回完整字典，成交额单位为元）"""
    secid = f"{'1' if code.startswith('6') else '0'}.{code}"
    url = f"https://push2.eastmoney.com/api/qt/stock/get?secid={secid}&fields=f43,f44,f45,f46,f47,f48,f50,f51,f52,f57,f58,f60,f162,f167,f170"
    try:
        resp = SESSION.get(url, timeout=FETCH_TIMEOUT)
        data = resp.json()
        if 'data' in data and data['data']:
            d = data['data']
            price = d.get('f43', 0) / 100
            pre_close = d.get('f60', 0) / 100
            if pre_close != 0:
                change = price - pre_close
                change_percent = (change / pre_close) * 100
                change_percent = round(change_percent, 2)
                data_dict = {
                    'price': price,
                    'prev_close': pre_close,
                    'open': d.get('f46', 0) / 100,
                    'high': d.get('f44', 0) / 100,
                    'low': d.get('f45', 0) / 100,
                    'volume': d.get('f47', 0),
                    'amount': d.get('f48', 0) / 100,
                    'turnover': d.get('f168', 0) / 100,
                    'market_cap': d.get('f20', 0) / 10000,
                    'pe': d.get('f162', 0) / 100,
                    'pb': d.get('f167', 0) / 100,
                    'change_percent': change_percent,
                    'source': '东方财富'
                }
                return data_dict
    except Exception as e:
        # 连接错误忽略，不打印过多信息
        pass
    return None

STOCK_SOURCES = [
    ('腾讯财经', fetch_from_tencent_stock),
    ('新浪财经', fetch_from_sina_stock),
    ('东方财富', fetch_from_eastmoney_stock)
]

def get_stock_realtime(stock_code: str, market: str = None) -> Optional[Dict[str, Any]]:
    """按顺序尝试各个数据源获取股票/ETF实时数据，返回完整字典"""
    if not market:
        market = 'sh' if stock_code.startswith(('5', '6', '9')) else 'sz'
    for source_name, source_func in STOCK_SOURCES:
        try:
            data_dict = source_func(market, stock_code)
            if data_dict and data_dict.get('price', 0) > 0:
                return data_dict
        except Exception as e:
            print(f"{source_name} 获取 {stock_code} 异常: {e}")
            continue
    return None

# ==================== 新闻源（新浪财经滚动新闻）====================
try:
    import akshare as ak
    AKSHARE_AVAILABLE = True
    print("AKShare 已加载（仅用于备用数据源）")
except ImportError:
    AKSHARE_AVAILABLE = False
    print("警告: akshare 未安装，无法使用该数据源，请运行: pip install akshare")

def extract_stock_codes(text: str) -> List[str]:
    """
    从文本中提取股票/ETF代码，支持多种格式，返回去重后的6位数字代码列表。
    包括：600xxx, 601xxx, 603xxx, 000xxx, 002xxx, 300xxx, 159xxx, 511xxx, 513xxx, 518xxx, 161xxx, 162xxx
    同时处理可能的前缀（如SH、SZ）或后缀（如.SH），只提取6位数字。
    """
    if not text:
        return []
    # 匹配常见的6位数字代码，可能有前缀或后缀
    pattern = r'\b(?:[Ss][Hh]?)?(?:[Ss][Zz]?)?(\d{6})(?:\.(?:SH|SZ))?\b'
    matches = re.findall(pattern, text)
    # 进一步过滤有效代码前缀（根据已有规则）
    valid_prefixes = ('600', '601', '603', '000', '002', '300', '159', '511', '513', '518', '161', '162')
    codes = set()
    for code in matches:
        if code.startswith(valid_prefixes):
            codes.add(code)
    return list(codes)

def normalize_time(time_str: str) -> str:
    """
    将各种时间格式统一为 YYYY-MM-DD HH:MM:SS
    支持格式：
    - "10:13" -> 补今天日期和秒为00
    - "10:13:31" -> 补今天日期
    - "03-04 10:13" -> 补当前年份，补秒为00
    - "03-04 10:13:31" -> 补当前年份
    - "2025-03-04 10:13" -> 补秒为00
    - "2025-03-04 10:13:31" -> 原样
    """
    if not time_str:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    
    original = time_str
    now = datetime.now()
    time_str = str(time_str).strip()
    
    # 匹配 HH:MM 或 HH:MM:SS
    m = re.match(r'^(\d{1,2}):(\d{2})(?::(\d{2}))?$', time_str)
    if m:
        h, m_, s = m.groups()
        if s is None:
            s = '00'
        return f"{now.strftime('%Y-%m-%d')} {int(h):02d}:{m_}:{s}"
    
    # 匹配 MM-DD HH:MM 或 MM-DD HH:MM:SS
    m = re.match(r'^(\d{2})-(\d{2}) (\d{1,2}):(\d{2})(?::(\d{2}))?$', time_str)
    if m:
        month, day, h, m_, s = m.groups()[:5]
        if s is None:
            s = '00'
        year = now.year
        try:
            date_this_year = datetime(year, int(month), int(day))
            if date_this_year > now:
                year -= 1
        except:
            pass
        return f"{year:04d}-{month}-{day} {int(h):02d}:{m_}:{s}"
    
    # 匹配 YYYY-MM-DD HH:MM 或 YYYY-MM-DD HH:MM:SS
    m = re.match(r'^(\d{4})-(\d{2})-(\d{2}) (\d{1,2}):(\d{2})(?::(\d{2}))?$', time_str)
    if m:
        y, mo, d, h, m_, s = m.groups()[:6]
        if s is None:
            s = '00'
        return f"{y}-{mo}-{d} {int(h):02d}:{m_}:{s}"
    
    # 其他情况，警告并返回原样
    print(f"[警告] 无法识别的时间格式: {original}，将保持原样")
    return time_str

class NewsFetcher:
    """从新浪财经获取最新财经新闻，持久化到本地缓存（异步加载）"""
    
    _instance = None
    _lock = threading.Lock()
    _last_fetch_time = 0
    _all_news = []  # 内存缓存所有新闻（按时间倒序）
    _loaded = False  # 标记是否已加载缓存
    
    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
            return cls._instance
    
    @classmethod
    def _load_cache_sync(cls):
        """同步加载缓存（可能耗时，但只执行一次）"""
        if cls._loaded:
            return
        news_dict = {}
        if os.path.exists(CACHE_DIR):
            for filename in os.listdir(CACHE_DIR):
                if not filename.startswith('news_') or not filename.endswith('.json'):
                    continue
                filepath = os.path.join(CACHE_DIR, filename)
                try:
                    with open(filepath, 'r', encoding='utf-8') as f:
                        news_list = json.load(f)
                        for news in news_list:
                            if isinstance(news, dict) and 'id' in news:
                                if 'analyzed' not in news:
                                    news['analyzed'] = False
                                # 标准化时间
                                news['time'] = normalize_time(news.get('time', ''))
                                news_dict[news['id']] = news
                except Exception as e:
                    print(f"加载缓存文件 {filename} 失败: {e}")
        cls._all_news = sorted(news_dict.values(), key=lambda x: x.get('time', ''), reverse=True)
        cls._loaded = True
        print(f"[系统] 已从缓存加载 {len(cls._all_news)} 条新闻")
    
    @classmethod
    def _save_news_batch(cls, news_list):
        """将新闻列表按日期拆分保存到文件"""
        os.makedirs(CACHE_DIR, exist_ok=True)
        news_by_date = {}
        for news in news_list:
            time_str = news.get('time', '')
            date_part = time_str.split()[0] if ' ' in time_str else datetime.now().strftime('%Y-%m-%d')
            if date_part not in news_by_date:
                news_by_date[date_part] = []
            news_by_date[date_part].append(news)
        
        for date, items in news_by_date.items():
            filepath = os.path.join(CACHE_DIR, f"news_{date}.json")
            existing = {}
            if os.path.exists(filepath):
                try:
                    with open(filepath, 'r', encoding='utf-8') as f:
                        existing_list = json.load(f)
                        for n in existing_list:
                            if isinstance(n, dict) and 'id' in n:
                                existing[n['id']] = n
                except:
                    pass
            for n in items:
                existing[n['id']] = n
            with open(filepath, 'w', encoding='utf-8') as f:
                json.dump(list(existing.values()), f, ensure_ascii=False, indent=2)
    
    @classmethod
    def clear_cache(cls):
        """清空所有缓存"""
        instance = cls()
        if os.path.exists(CACHE_DIR):
            shutil.rmtree(CACHE_DIR)
            os.makedirs(CACHE_DIR, exist_ok=True)
        instance._all_news = []
        instance._loaded = False
        instance._last_fetch_time = 0
        print("[系统] 新闻缓存已清空")
    
    @classmethod
    def _fetch_sina_finance_news(cls) -> List[Dict]:
        """
        从新浪财经滚动新闻 API 获取最新财经新闻。
        替代已失效的 AKShare 财联社接口。
        """
        new_items = []
        sina_headers = {
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36',
        }
        # 新浪财经滚动新闻：pageid=153, lid=2509 为财经快讯
        url = 'https://feed.mix.sina.com.cn/api/roll/get?pageid=153&lid=2509&k=&num=50'
        for attempt in range(3):
            try:
                resp = requests.get(url, headers=sina_headers, timeout=FETCH_TIMEOUT, proxies={'http': None, 'https': None})
                resp.raise_for_status()
                data = resp.json()
                items = data.get('result', {}).get('data', [])
                if not items:
                    print(f"[新浪财经] 返回空数据 (尝试 {attempt+1}/3)")
                    if attempt < 2:
                        time.sleep(2)
                    continue
                
                for item in items:
                    title = str(item.get('title', '')).strip()
                    if not title:
                        continue
                    intro = str(item.get('intro', ''))
                    ctime_str = str(item.get('ctime', '0'))
                    
                    # 转换时间戳
                    if ctime_str.isdigit():
                        dt = datetime.fromtimestamp(int(ctime_str))
                        normalized_time = dt.strftime('%Y-%m-%d %H:%M:%S')
                    else:
                        normalized_time = normalize_time(ctime_str)
                    
                    # 提取股票代码
                    full_text = title + " " + intro
                    stock_codes = extract_stock_codes(full_text)
                    related_stocks = [{'code': code, 'name': ''} for code in stock_codes[:5]]
                    
                    # 生成唯一ID
                    unique_str = f"{title}{intro[:200]}"
                    news_id = hashlib.md5(unique_str.encode('utf-8')).hexdigest()[:16]
                    
                    news_item = {
                        'id': f"sina_{news_id}",
                        'title': title,
                        'time': normalized_time,
                        'source': '新浪财经',
                        'summary': intro[:200],
                        'related_stocks': related_stocks,
                        'content': intro,
                        'url': str(item.get('url', '')),
                        'analyzed': False
                    }
                    new_items.append(news_item)
                
                print(f"[新浪财经] 获取到 {len(new_items)} 条新闻")
                if new_items:
                    print(f"  最新一条: {new_items[0]['title'][:50]} ({new_items[0]['time']})")
                break  # 成功获取则跳出重试循环
            except Exception as e:
                print(f"[新浪财经] 获取失败 (尝试 {attempt+1}/3): {e}")
                if attempt < 2:
                    time.sleep(2)
                else:
                    print("[新浪财经] 多次尝试失败，将使用缓存数据")
        return new_items
    
    @classmethod
    def update_news(cls, news_id: str, updates: dict):
        """更新指定新闻的字段，并保存到缓存"""
        instance = cls()
        for news in instance._all_news:
            if news['id'] == news_id:
                news.update(updates)
                cls._save_news_batch(instance._all_news)
                print(f"[更新] 新闻 {news_id} 已更新: {updates}")
                return True
        print(f"[更新] 未找到新闻 {news_id}")
        return False
    
    @classmethod
    def get_latest_news(cls, limit: int = 5000, force_refresh: bool = False) -> List[Dict]:
        """
        获取最新新闻，支持强制刷新。
        返回所有缓存的新闻（按时间倒序），最多 limit 条。
        """
        instance = cls()
        # 确保缓存已加载（如果未加载，同步加载，但不会耗时太长，因为只是读取文件）
        if not instance._loaded:
            instance._load_cache_sync()
        
        if not force_refresh:
            return instance._all_news[:limit]
        
        # 强制刷新：从新浪财经获取最新财经新闻（替代已失效的财联社 API）
        new_items = cls._fetch_sina_finance_news()
        
        # 对新获取的新闻进行去重（基于ID）
        seen = set()
        unique_new = []
        for n in new_items:
            if n['id'] not in seen:
                seen.add(n['id'])
                unique_new.append(n)
        
        # 合并新旧新闻：以旧缓存为基础，用新新闻更新/添加，保留所有旧新闻
        merged_dict = {news['id']: news for news in instance._all_news}
        for new_news in unique_new:
            if new_news['id'] in merged_dict:
                # 保留旧新闻的 analyzed 状态
                new_news['analyzed'] = merged_dict[new_news['id']].get('analyzed', False)
            merged_dict[new_news['id']] = new_news
        
        merged = list(merged_dict.values())
        # 按时间倒序排序（字符串格式已统一，可直接排序）
        merged.sort(key=lambda x: x.get('time', ''), reverse=True)
        
        # 打印前几条时间用于调试
        if merged:
            print(f"[合并后] 总新闻数: {len(merged)}, 最新3条时间: {[n['time'] for n in merged[:3]]}")
        
        # 保存到缓存文件
        cls._save_news_batch(merged)
        
        # 更新内存缓存
        instance._all_news = merged
        instance._last_fetch_time = time.time()
        
        return merged[:limit]
    
    @classmethod
    def mark_analyzed(cls, news_id: str):
        """标记一条新闻为已分析，并更新缓存文件"""
        instance = cls()
        for news in instance._all_news:
            if news['id'] == news_id:
                if not news.get('analyzed', False):
                    news['analyzed'] = True
                    cls._save_news_batch(instance._all_news)
                    print(f"[标记] 新闻 {news_id} 已标记为已分析")
                break

# ==================== DeepSeek 新闻分析函数（增强版，强制返回代码）====================
def analyze_news_with_deepseek(api_key: str, news_title: str, news_content: str, context: str = "") -> dict:
    """
    使用 DeepSeek API 进行专业、客观、严谨的新闻分析
    识别相关股票、ETF、行业板块、概念股，必须返回具体的名称和代码（若有）
    优化：增加超时时间至60秒，重试3次，指数退避
    """
    url = AI_API_BASE
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json"
    }
    prompt = f"""请以专业、客观、严谨的态度分析以下财经新闻，识别出可能受到影响的股票、ETF、行业板块、概念股。对于每个识别出的标的，请提供详细的买卖逻辑。**务必确保：如果该标的有对应的主流ETF或股票代码，必须在"code"字段中填写6位数字代码（例如黄金ETF代码518880，军工ETF代码512660，贵州茅台代码600519等）；如果没有明确代码，则填写空字符串""，但"name"字段必须具体（例如"军工板块"、"黄金ETF"、"半导体行业"）。**

新闻标题：{news_title}
新闻内容：{news_content}

请严格按照以下 JSON 格式返回分析结果：
{{
    "summary": "总体分析摘要（简要总结新闻影响）",
    "targets": [
        {{
            "type": "股票/ETF/行业/概念",
            "name": "标的名称（例如：贵州茅台、黄金ETF、军工板块）",
            "code": "标的代码（6位数字，如600519；若无则填空字符串""）",
            "sentiment": "positive/negative/neutral",
            "action": "buy/sell/hold",
            "price_range": "建议买入价格区间（如：1600-1650）",
            "target_price": "目标价（如：1800）",
            "stop_loss": "止损价（如：1550）",
            "time_horizon": "短线/波段/长线",
            "reason": "详细分析理由（结合基本面、技术面、消息面）",
            "confidence": 0.8
        }},
        ...
    ],
    "risk_factors": ["风险因素1", "风险因素2", ...]
}}

请确保返回的是有效的 JSON 格式，不要包含其他文字说明。分析要基于事实和数据，保持客观真实，避免主观臆断。
"""
    data = {
        "model": AI_MODEL,
        "messages": [
            {"role": "system", "content": "你是一位专业的A股/ETF量化分析师，擅长从新闻中提取交易信号，并能识别股票、ETF、行业板块、概念股。请返回包含多个标的详细分析的JSON格式，并务必提供代码字段。"},
            {"role": "user", "content": prompt}
        ],
        "temperature": AI_TEMPERATURE,
        "response_format": {"type": "json_object"}
    }
    
    max_retries = 3
    timeout = 60
    for attempt in range(max_retries):
        try:
            response = requests.post(url, headers=headers, json=data, timeout=timeout, proxies={'http': None, 'https': None})
            response.raise_for_status()
            result = response.json()
            analysis_content = result['choices'][0]['message']['content']
            json_result = json.loads(analysis_content)
            return {"success": True, "data": json_result}
        except requests.exceptions.Timeout:
            if attempt < max_retries - 1:
                wait = 2 ** attempt
                print(f"[API] 请求超时，{wait}秒后重试 ({attempt+1}/{max_retries})")
                time.sleep(wait)
            else:
                return {"success": False, "error": "请求超时", "error_type": "timeout"}
        except Exception as e:
            if attempt < max_retries - 1:
                wait = 2 ** attempt
                print(f"[API] 请求异常: {e}，{wait}秒后重试 ({attempt+1}/{max_retries})")
                time.sleep(wait)
            else:
                return {"success": False, "error": str(e)}

# ==================== 策略条件类 ====================
class StrategyCondition:
    def __init__(self,
                 name: str = "",
                 enabled: bool = True,
                 keywords: str = "",
                 source: str = "",
                 sentiment: str = "any",
                 related_stock: str = "",
                 action: str = "buy",
                 stock_code: str = "",
                 quantity: int = 100,
                 price: float = 0.0,
                 note: str = ""):
        self.name = name
        self.enabled = enabled
        self.keywords = keywords
        self.source = source
        self.sentiment = sentiment
        self.related_stock = related_stock
        self.action = action
        self.stock_code = stock_code
        self.quantity = quantity
        self.price = price
        self.note = note
        self.triggered = False

    def check(self, news: Dict) -> bool:
        if not self.enabled:
            return False
        if self.source and news.get('source') != self.source:
            return False
        if self.keywords:
            keyword_list = [k.strip() for k in self.keywords.split()]
            text = f"{news.get('title', '')} {news.get('summary', '')}"
            if not any(k in text for k in keyword_list):
                return False
        if self.related_stock:
            stocks = news.get('related_stocks', [])
            codes = [s.get('code') for s in stocks]
            if self.related_stock not in codes:
                return False
        return True

    def to_dict(self) -> dict:
        return {
            'name': self.name,
            'enabled': self.enabled,
            'keywords': self.keywords,
            'source': self.source,
            'sentiment': self.sentiment,
            'related_stock': self.related_stock,
            'action': self.action,
            'stock_code': self.stock_code,
            'quantity': self.quantity,
            'price': self.price,
            'note': self.note,
        }

    @classmethod
    def from_dict(cls, data: dict):
        return cls(
            name=data.get('name', ''),
            enabled=data.get('enabled', True),
            keywords=data.get('keywords', ''),
            source=data.get('source', ''),
            sentiment=data.get('sentiment', 'any'),
            related_stock=data.get('related_stock', ''),
            action=data.get('action', 'buy'),
            stock_code=data.get('stock_code', ''),
            quantity=data.get('quantity', 100),
            price=data.get('price', 0.0),
            note=data.get('note', '')
        )

# ==================== 策略管理器 ====================
class StrategyManager:
    def __init__(self, config_dir: str = CONFIG_DIR):
        self.config_dir = config_dir
        self.strategies: List[StrategyCondition] = []
        self.lock = threading.Lock()
        os.makedirs(self.config_dir, exist_ok=True)
        self.load()

    def _get_file_path(self, name: str) -> str:
        safe_name = "".join(c for c in name if c.isalnum() or c in (' ', '-', '_')).rstrip()
        return os.path.join(self.config_dir, f"{safe_name}.json")

    def load(self):
        strategies = []
        try:
            for filename in os.listdir(self.config_dir):
                if not filename.endswith('.json'):
                    continue
                file_path = os.path.join(self.config_dir, filename)
                try:
                    with open(file_path, 'r', encoding='utf-8') as f:
                        data = json.load(f)
                    strategy = StrategyCondition.from_dict(data)
                    strategies.append(strategy)
                except Exception as e:
                    log_msg = f"加载文件 {filename} 失败: {e}"
                    print(log_msg)
                    try:
                        with open(LOG_FILE, 'a', encoding='utf-8') as logf:
                            logf.write(f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {log_msg}\n")
                    except:
                        pass
            with self.lock:
                self.strategies = strategies
        except Exception as e:
            print(f"加载策略目录失败: {e}")

    def save_strategy(self, strategy: StrategyCondition):
        file_path = self._get_file_path(strategy.name)
        with open(file_path, 'w', encoding='utf-8') as f:
            json.dump(strategy.to_dict(), f, ensure_ascii=False, indent=2)

    def add_strategy(self, strategy: StrategyCondition):
        with self.lock:
            for existing in self.strategies:
                if existing.name == strategy.name:
                    raise ValueError(f"策略名称 '{strategy.name}' 已存在")
            self.strategies.append(strategy)
        self.save_strategy(strategy)

    def remove_strategy(self, index: int):
        with self.lock:
            if 0 <= index < len(self.strategies):
                strategy = self.strategies.pop(index)
                file_path = self._get_file_path(strategy.name)
                if os.path.exists(file_path):
                    os.remove(file_path)

    def update_strategy(self, index: int, strategy: StrategyCondition):
        with self.lock:
            if 0 <= index < len(self.strategies):
                old = self.strategies[index]
                if old.name != strategy.name:
                    old_path = self._get_file_path(old.name)
                    if os.path.exists(old_path):
                        os.remove(old_path)
                self.strategies[index] = strategy
                self.save_strategy(strategy)

    def get_strategies(self) -> List[StrategyCondition]:
        with self.lock:
            return self.strategies.copy()

# ==================== 监控线程 ====================
class MonitorThread(threading.Thread):
    def __init__(self, manager: StrategyManager, app):
        super().__init__(daemon=True)
        self.manager = manager
        self.app = app
        self.running = True
        self.interval = DEFAULT_CHECK_INTERVAL  # 新闻检查间隔（秒，来自 config.json）
        self.seen_news_ids = set()    # 已见过的新闻ID（用于去重）
        self.analyzed_news_ids = set() # 已分析的新闻ID
        self.stock_last_generate_time = {}  # 记录每个股票/ETF最后一次生成策略的时间
        self.lock = threading.Lock()  # 添加锁，避免多线程同时分析同一新闻
        
        # 初始化时从缓存加载新闻，填充 seen 和 analyzed 集合（确保缓存已加载）
        fetcher = NewsFetcher()
        # 如果缓存尚未加载，这里会触发同步加载（但应该已经由后台线程加载了，不过为了安全，调用一下 get_latest_news 触发加载）
        # 由于是后台线程，同步加载也不会阻塞主界面
        NewsFetcher.get_latest_news(limit=1)  # 触发加载缓存
        self._load_news_state()
        
        # 启动一个后台线程处理所有未分析的新闻（避免阻塞监控循环）
        self.unanalyzed_thread = threading.Thread(target=self._process_unanalyzed_news, daemon=True)
        self.unanalyzed_thread.start()

    def _load_news_state(self):
        """从 NewsFetcher 加载所有新闻，填充 seen 和 analyzed 集合"""
        fetcher = NewsFetcher()
        all_news = fetcher._all_news
        for news in all_news:
            news_id = news['id']
            self.seen_news_ids.add(news_id)
            if news.get('analyzed', False):
                self.analyzed_news_ids.add(news_id)
        print(f"[监控] 已加载 {len(self.seen_news_ids)} 条新闻，其中 {len(self.analyzed_news_ids)} 条已分析")

    def _process_unanalyzed_news(self):
        """单独线程处理所有未分析的新闻，确保每条新闻最终都被分析"""
        time.sleep(2)  # 稍等片刻，让程序完全启动
        fetcher = NewsFetcher()
        all_news = fetcher._all_news
        total = len(all_news)
        analyzed_count = 0
        for idx, news in enumerate(all_news):
            if not self.running:
                break
            news_id = news['id']
            if news_id in self.analyzed_news_ids:
                analyzed_count += 1
                continue
            print(f"[续跑] 处理第 {idx+1}/{total} 条未分析新闻: {news['title'][:30]}...")
            success = self.analyze_news(news)
            if success:
                with self.lock:
                    if news_id not in self.analyzed_news_ids:
                        self.analyzed_news_ids.add(news_id)
                        NewsFetcher.mark_analyzed(news_id)
                        analyzed_count += 1
            time.sleep(1)  # 避免请求过快
        print(f"[续跑] 完成，共处理 {analyzed_count}/{total} 条新闻")

    def set_interval(self, seconds: int):
        self.interval = seconds

    def can_generate_for_stock(self, stock_code: str) -> bool:
        """检查股票/ETF是否在冷却期内"""
        if stock_code not in self.stock_last_generate_time:
            return True
        last_time = self.stock_last_generate_time[stock_code]
        return time.time() - last_time > STOCK_COOLDOWN_SECONDS

    def run(self):
        while self.running:
            try:
                # 强制刷新获取最新新闻（force_refresh=True 会从新浪财经获取并合并）
                news_list = NewsFetcher.get_latest_news(limit=5000, force_refresh=True)
                strategies = self.manager.get_strategies()

                for news in news_list:
                    news_id = news['id']
                    if news_id in self.seen_news_ids:
                        # 已经见过，但可能尚未分析（由续跑线程处理，这里也可重复检查以防遗漏）
                        if news_id not in self.analyzed_news_ids:
                            # 尝试分析（但可能被续跑线程重复处理，这里仅作补充）
                            pass
                        continue
                    
                    # 新新闻
                    self.seen_news_ids.add(news_id)
                    print(f"[新新闻] {news['title'][:50]}...")
                    success = self.analyze_news(news)
                    if success:
                        with self.lock:
                            if news_id not in self.analyzed_news_ids:
                                self.analyzed_news_ids.add(news_id)
                                NewsFetcher.mark_analyzed(news_id)

                    # 检查手动策略
                    for strategy in strategies:
                        if not strategy.enabled:
                            continue
                        if strategy.check(news) and not strategy.triggered:
                            log_msg = f"[手动策略] 触发: {strategy.name} - {news.get('title')}"
                            print(log_msg)
                            with open(LOG_FILE, 'a', encoding='utf-8') as f:
                                f.write(log_msg + "\n")
                            strategy.triggered = True

                    # 控制 seen_news_ids 大小
                    if len(self.seen_news_ids) > 5000:
                        self.seen_news_ids = set(list(self.seen_news_ids)[-2500:])

                self.app.root.after(0, self.app.update_news_list, news_list)
                self.app.root.after(0, self.app.refresh_ai_strategies_list)

            except Exception as e:
                print(f"[监控异常] {e}")
            time.sleep(self.interval)

    def analyze_news(self, news: Dict) -> bool:
        """
        对一条新闻进行AI分析，保存分析日志，为每个有代码的标生成标准格式策略文件
        返回True表示分析成功（即使未生成策略），False表示网络错误等需要重试
        """
        # 如果已经分析过，直接返回True（避免重复分析）
        if news.get('analyzed', False):
            return True
        
        # 使用标准化的时间格式 YYYY-MM-DD HH:MM:SS
        analysis_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        analysis_result = {
            "news_id": news['id'],
            "news_title": news['title'],
            "news_time": news['time'],
            "news_source": news['source'],
            "news_content": news['content'],
            "analysis_time": analysis_time,
            "targets": [],
            "summary": "",
            "risk_factors": [],
            "error": None
        }
        success = False
        try:
            print(f"[分析] 开始分析: {news['title'][:50]}...")
            result = analyze_news_with_deepseek(DEEPSEEK_API_KEY, news['title'], news.get('content', ''))
            
            if result.get('success') and result.get('data'):
                data = result['data']
                analysis_result["summary"] = data.get('summary', '')
                analysis_result["risk_factors"] = data.get('risk_factors', [])
                targets = data.get('targets', [])
                
                # 收集AI返回的股票代码（非空且为6位数字）
                ai_codes = set()
                for target in targets:
                    name = target.get('name', '')
                    if not target.get('code') and name:
                        # 尝试补充代码
                        for key, code in COMMODITY_TO_ETF.items():
                            if key in name:
                                target['code'] = code
                                break
                        if not target.get('code'):
                            for key, code in SECTOR_TO_ETF.items():
                                if key in name:
                                    target['code'] = code
                                    break
                    if not target.get('type'):
                        target['type'] = '未知'
                    
                    # 提取代码
                    code = target.get('code', '').strip()
                    if code and re.match(r'^\d{6}$', code):
                        ai_codes.add(code)
                
                analysis_result["targets"] = targets
                
                # 将AI返回的代码合并到新闻的 related_stocks 中
                if ai_codes:
                    # 获取现有的相关标的（可能为空）
                    existing_codes = {s.get('code') for s in news.get('related_stocks', []) if s.get('code')}
                    all_codes = existing_codes.union(ai_codes)
                    new_related = [{'code': code, 'name': ''} for code in all_codes]
                    # 更新新闻缓存
                    NewsFetcher.update_news(news['id'], {'related_stocks': new_related})
                    # 同时更新内存中的新闻对象，以便后续处理（如策略生成）
                    news['related_stocks'] = new_related
                
                # 处理策略生成（原有逻辑）
                for target in targets:
                    sentiment = target.get('sentiment')
                    stock_code = target.get('code', '').strip()
                    action = target.get('action')
                    confidence = target.get('confidence', 0.5)

                    if stock_code and not re.match(r'^\d{6}$', stock_code):
                        print(f"  无效代码格式: {stock_code}")
                        continue

                    if stock_code and sentiment in ('positive', 'negative') and confidence >= 0.7:
                        if not self.can_generate_for_stock(stock_code):
                            print(f"  标的 {stock_code} 在冷却期内，跳过策略生成")
                            continue

                        price_info = get_stock_realtime(stock_code)
                        if price_info:
                            current_price = price_info.get('price', 0)
                            trade_price = current_price
                            quantity = 100

                            filename = f"{stock_code}.json"
                            filepath = os.path.join(AI_STRATEGY_DIR, filename)

                            operator = "≥" if action == 'sell' else "≤"
                            new_condition = {
                                "id": f"cond_{int(time.time())}",
                                "type": "stock_price",
                                "action": action,
                                "stock_code": stock_code,
                                "operator": operator,
                                "value": round(trade_price, 2),
                                "price": round(trade_price, 2),
                                "quantity": quantity,
                                "status": "pending",
                                "time": None
                            }

                            if os.path.exists(filepath):
                                with open(filepath, 'r', encoding='utf-8') as f:
                                    strategy_data = json.load(f)
                            else:
                                strategy_data = {
                                    "code": stock_code,
                                    "market": 'sh' if stock_code.startswith(('5', '6', '9')) else 'sz',
                                    "cooldown": 60,
                                    "conditions": []
                                }

                            strategy_data["conditions"].append(new_condition)

                            os.makedirs(AI_STRATEGY_DIR, exist_ok=True)
                            with open(filepath, 'w', encoding='utf-8') as f:
                                json.dump(strategy_data, f, ensure_ascii=False, indent=2)

                            self.stock_last_generate_time[stock_code] = time.time()

                            action_str = "买入" if action == 'buy' else "卖出"
                            log_msg = f"[策略生成] {stock_code} {action_str} {trade_price:.2f}"
                            print(f"  {log_msg}")
                            with open(LOG_FILE, 'a', encoding='utf-8') as f:
                                f.write(log_msg + "\n")
                        else:
                            print(f"  获取 {stock_code} 实时股价失败")
                success = True
                print(f"[分析] 完成: {news['title'][:50]}... 识别 {len(targets)} 个标的")
            else:
                analysis_result["error"] = result.get('error', '未知错误')
                print(f"[分析] 失败: {analysis_result['error']}")
                success = False
        except Exception as e:
            analysis_result["error"] = str(e)
            print(f"[分析] 异常: {e}")
            success = False

        # 保存分析日志到每日文件（追加模式，每行一个JSON对象）
        os.makedirs(AI_ANALYSIS_LOG_DIR, exist_ok=True)
        # 使用分析当天日期作为文件名，确保当天所有分析记录在同一个文件中
        today_str = datetime.now().strftime("%Y-%m-%d")
        daily_log_path = os.path.join(AI_ANALYSIS_LOG_DIR, f"analysis_{today_str}.json")
        try:
            with open(daily_log_path, 'a', encoding='utf-8') as f:
                f.write(json.dumps(analysis_result, ensure_ascii=False) + "\n")
        except Exception as e:
            print(f"保存AI分析日志失败: {e}")

        return success

    def stop(self):
        self.running = False

# ==================== 策略编辑对话框 ====================
class StrategyEditDialog:
    def __init__(self, parent, title, strategy=None):
        self.parent = parent
        self.strategy = strategy
        self.result = None
        self.dialog = tk.Toplevel(parent)
        self.dialog.title(title)
        self.dialog.geometry("600x700")
        self.dialog.configure(bg=BG_COLOR)
        self.dialog.transient(parent)
        self.dialog.grab_set()
        self.create_widgets()
        self.center_dialog()

    def create_widgets(self):
        main_frame = tk.Frame(self.dialog, bg=BG_COLOR, padx=20, pady=20)
        main_frame.pack(fill=tk.BOTH, expand=True)

        row = 0
        label_style = {'bg': BG_COLOR, 'fg': FG_COLOR, 'font': FONT}
        entry_style = {'bg': ENTRY_BG, 'fg': FG_COLOR, 'insertbackground': FG_COLOR,
                       'relief': tk.FLAT, 'bd': 2, 'font': FONT}
        check_style = {'bg': BG_COLOR, 'fg': FG_COLOR, 'activebackground': BG_COLOR,
                       'selectcolor': BG_COLOR, 'font': FONT}

        tk.Label(main_frame, text="策略名称:", **label_style).grid(row=row, column=0, sticky=tk.W, pady=5)
        self.name_entry = tk.Entry(main_frame, **entry_style, width=30)
        self.name_entry.grid(row=row, column=1, pady=5, padx=5, sticky=tk.W)
        if self.strategy:
            self.name_entry.insert(0, self.strategy.name)
        row += 1

        self.enabled_var = tk.BooleanVar(value=self.strategy.enabled if self.strategy else True)
        tk.Checkbutton(main_frame, text="启用此策略", variable=self.enabled_var,
                       **check_style).grid(row=row, column=0, columnspan=2, sticky=tk.W, pady=5)
        row += 1

        tk.Label(main_frame, text="关键词 (空格分隔):", **label_style).grid(row=row, column=0, sticky=tk.W, pady=5)
        self.keywords_entry = tk.Entry(main_frame, **entry_style, width=50)
        self.keywords_entry.grid(row=row, column=1, pady=5, padx=5, sticky=tk.W)
        if self.strategy and self.strategy.keywords:
            self.keywords_entry.insert(0, self.strategy.keywords)
        row += 1

        tk.Label(main_frame, text="新闻来源:", **label_style).grid(row=row, column=0, sticky=tk.W, pady=5)
        self.source_var = tk.StringVar()
        source_combo = ttk.Combobox(main_frame, textvariable=self.source_var,
                                     values=['', '财联社'], state='readonly', width=20)
        source_combo.grid(row=row, column=1, pady=5, padx=5, sticky=tk.W)
        if self.strategy and self.strategy.source:
            self.source_var.set(self.strategy.source)
        row += 1

        tk.Label(main_frame, text="相关股票代码 (如 600519):", **label_style).grid(row=row, column=0, sticky=tk.W, pady=5)
        self.related_stock_entry = tk.Entry(main_frame, **entry_style, width=20)
        self.related_stock_entry.grid(row=row, column=1, pady=5, padx=5, sticky=tk.W)
        if self.strategy and self.strategy.related_stock:
            self.related_stock_entry.insert(0, self.strategy.related_stock)
        row += 1

        ttk.Separator(main_frame, orient='horizontal').grid(row=row, column=0, columnspan=2, sticky=tk.EW, pady=15)
        row += 1

        tk.Label(main_frame, text="触发动作:", **label_style).grid(row=row, column=0, sticky=tk.W, pady=5)
        self.action_var = tk.StringVar()
        action_frame = tk.Frame(main_frame, bg=BG_COLOR)
        action_frame.grid(row=row, column=1, pady=5, padx=5, sticky=tk.W)
        tk.Radiobutton(action_frame, text="买入", variable=self.action_var, value='buy',
                       bg=BG_COLOR, fg=FG_COLOR, selectcolor=BG_COLOR, font=FONT).pack(side=tk.LEFT, padx=5)
        tk.Radiobutton(action_frame, text="卖出", variable=self.action_var, value='sell',
                       bg=BG_COLOR, fg=FG_COLOR, selectcolor=BG_COLOR, font=FONT).pack(side=tk.LEFT, padx=5)
        self.action_var.set(self.strategy.action if self.strategy else 'buy')
        row += 1

        tk.Label(main_frame, text="交易股票代码:", **label_style).grid(row=row, column=0, sticky=tk.W, pady=5)
        self.stock_code_entry = tk.Entry(main_frame, **entry_style, width=20)
        self.stock_code_entry.grid(row=row, column=1, pady=5, padx=5, sticky=tk.W)
        if self.strategy and self.strategy.stock_code:
            self.stock_code_entry.insert(0, self.strategy.stock_code)
        row += 1

        tk.Label(main_frame, text="数量 (股):", **label_style).grid(row=row, column=0, sticky=tk.W, pady=5)
        self.quantity_entry = tk.Entry(main_frame, **entry_style, width=15)
        self.quantity_entry.grid(row=row, column=1, pady=5, padx=5, sticky=tk.W)
        self.quantity_entry.insert(0, str(self.strategy.quantity if self.strategy else 100))
        row += 1

        tk.Label(main_frame, text="价格 (0表示市价):", **label_style).grid(row=row, column=0, sticky=tk.W, pady=5)
        self.price_entry = tk.Entry(main_frame, **entry_style, width=15)
        self.price_entry.grid(row=row, column=1, pady=5, padx=5, sticky=tk.W)
        self.price_entry.insert(0, str(self.strategy.price if self.strategy else 0))
        row += 1

        tk.Label(main_frame, text="备注:", **label_style).grid(row=row, column=0, sticky=tk.W, pady=5)
        self.note_entry = tk.Entry(main_frame, **entry_style, width=50)
        self.note_entry.grid(row=row, column=1, pady=5, padx=5, sticky=tk.W)
        if self.strategy and self.strategy.note:
            self.note_entry.insert(0, self.strategy.note)
        row += 1

        btn_frame = tk.Frame(main_frame, bg=BG_COLOR)
        btn_frame.grid(row=row, column=0, columnspan=2, pady=20)

        tk.Button(btn_frame, text="确定", command=self.ok, bg=BTN_BG, fg=FG_COLOR,
                  activebackground=BTN_ACTIVE, relief=tk.FLAT, font=FONT, width=10).pack(side=tk.LEFT, padx=10)
        tk.Button(btn_frame, text="取消", command=self.cancel, bg=BTN_BG, fg=FG_COLOR,
                  activebackground=BTN_ACTIVE, relief=tk.FLAT, font=FONT, width=10).pack(side=tk.LEFT, padx=10)

    def center_dialog(self):
        self.dialog.update_idletasks()
        width = self.dialog.winfo_width()
        height = self.dialog.winfo_height()
        x = (self.dialog.winfo_screenwidth() // 2) - (width // 2)
        y = (self.dialog.winfo_screenheight() // 2) - (height // 2)
        self.dialog.geometry(f'+{x}+{y}')

    def ok(self):
        name = self.name_entry.get().strip()
        if not name:
            messagebox.showerror("错误", "策略名称不能为空", parent=self.dialog)
            return
        try:
            quantity = int(self.quantity_entry.get())
            price = float(self.price_entry.get())
        except ValueError:
            messagebox.showerror("错误", "数量和价格必须为数字", parent=self.dialog)
            return

        self.result = StrategyCondition(
            name=name,
            enabled=self.enabled_var.get(),
            keywords=self.keywords_entry.get().strip(),
            source=self.source_var.get(),
            sentiment='any',
            related_stock=self.related_stock_entry.get().strip(),
            action=self.action_var.get(),
            stock_code=self.stock_code_entry.get().strip(),
            quantity=quantity,
            price=price,
            note=self.note_entry.get().strip()
        )
        self.dialog.destroy()

    def cancel(self):
        self.result = None
        self.dialog.destroy()

# ==================== GUI 主应用 ====================
class NewsStrategyApp:
    def __init__(self, root):
        self.root = root
        self.root.title("财经新闻量化交易策略系统")
        self.root.geometry("1600x950")
        self.root.minsize(1500, 850)
        self.root.configure(bg=BG_COLOR)
        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)

        self.toast_window = None  # 不再使用，保留变量以防后续扩展
        self.manager = StrategyManager()
        self.monitor_thread = MonitorThread(self.manager, self)
        self.monitor_thread.start()

        self.current_news_list = []
        self.updating_paused = False

        self.load_settings()
        self.setup_styles()
        self.create_widgets()

        # 启动时异步加载最新新闻，同时显示加载提示
        self.load_latest_news_async()

        self.refresh_ai_strategies_list()

    def load_latest_news_async(self):
        """异步获取最新新闻，并在获取前显示加载提示"""
        # 清空列表，显示加载提示
        for item in self.news_tree.get_children():
            self.news_tree.delete(item)
        # 加载提示显示5列（最后一列留空）
        self.news_tree.insert('', tk.END, iid='loading', values=('正在加载最新新闻...', '', '', '', ''), tags=('loading',))
        self.news_tree.tag_configure('loading', foreground='gray')
        self.root.update_idletasks()

        def load_task():
            try:
                news_list = NewsFetcher.get_latest_news(limit=5000, force_refresh=True)
                print(f"[异步加载] 获取到 {len(news_list)} 条新闻，最新时间: {news_list[0]['time'] if news_list else '无'}")
                # 打印前3条时间用于调试
                if news_list:
                    print(f"[调试] 前3条时间: {[n['time'] for n in news_list[:3]]}")
                self.root.after(0, self.update_news_list, news_list)
            except Exception as e:
                print(f"[异步加载] 获取新闻异常: {e}")
                # 获取失败时显示提示
                self.root.after(0, lambda: self.update_news_list([]))

        threading.Thread(target=load_task, daemon=True).start()

    def load_settings(self):
        if os.path.exists(SETTINGS_FILE):
            try:
                with open(SETTINGS_FILE, 'r', encoding='utf-8') as f:
                    settings = json.load(f)
                    interval = settings.get("interval", 30)
                    self.monitor_thread.set_interval(interval)
            except:
                pass

    def save_settings(self, interval):
        try:
            with open(SETTINGS_FILE, 'w', encoding='utf-8') as f:
                json.dump({"interval": interval}, f)
        except:
            pass

    def setup_styles(self):
        style = ttk.Style()
        style.theme_use('clam')
        style.configure('.', background=BG_COLOR, foreground=FG_COLOR, font=FONT)
        style.configure('Treeview', background=TREE_BG, foreground=TREE_FG, fieldbackground=TREE_BG, rowheight=25)
        style.map('Treeview', background=[('selected', HIGHLIGHT)])
        style.configure('Treeview.Heading', background=HEADING_BG, foreground=HEADING_FG, font=FONT_BOLD)
        style.configure('TButton', background=BTN_BG, foreground=FG_COLOR, borderwidth=1, font=FONT)
        style.map('TButton', background=[('active', BTN_ACTIVE), ('pressed', BTN_ACTIVE)])
        style.configure('TLabel', background=BG_COLOR, foreground=FG_COLOR)
        style.configure('TLabelframe', background=BG_COLOR, foreground=FG_COLOR)
        style.configure('TLabelframe.Label', background=BG_COLOR, foreground=FG_COLOR, font=FONT_BOLD)

    def create_widgets(self):
        toolbar = ttk.Frame(self.root)
        toolbar.pack(fill=tk.X, padx=10, pady=10)

        ttk.Button(toolbar, text="➕ 添加策略", command=self.add_strategy, width=12).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="✏️ 编辑策略", command=self.edit_strategy, width=12).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="🗑️ 删除策略", command=self.delete_strategy, width=12).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="📥 批量导入", command=self.import_strategies, width=12).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="📤 导出配置", command=self.export_config, width=12).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="⚙️ 设置", command=self.open_settings, width=8).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="🔄 刷新新闻", command=self.manual_refresh_news, width=10).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="🧹 清空缓存", command=self.clear_cache, width=10).pack(side=tk.LEFT, padx=2)
        ttk.Button(toolbar, text="📄 查看分析文件", command=self.view_analysis_file, width=12).pack(side=tk.LEFT, padx=2)
        # 新增查看日志按钮
        ttk.Button(toolbar, text="📅 查看日志", command=self.view_daily_log, width=10).pack(side=tk.LEFT, padx=2)

        self.status_label = ttk.Label(toolbar, text="监控运行中", foreground="#4CAF50")
        self.status_label.pack(side=tk.RIGHT, padx=10)

        paned = ttk.PanedWindow(self.root, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)

        # 左侧新闻列表
        left_frame = ttk.Frame(paned)
        paned.add(left_frame, weight=1)

        left_header = ttk.Frame(left_frame)
        left_header.pack(fill=tk.X, pady=5)
        ttk.Label(left_header, text="📰 财经新闻列表", font=FONT_BOLD).pack(side=tk.LEFT, pady=5)

        tree_frame = ttk.Frame(left_frame)
        tree_frame.pack(fill=tk.BOTH, expand=True)

        # 列数改为5列，包含 'analyzed' 列
        columns = ('title', 'source', 'time', 'analyzed', 'related')
        self.news_tree = ttk.Treeview(tree_frame, columns=columns, show='headings', selectmode='browse', height=20)
        self.news_tree.heading('title', text='标题')
        self.news_tree.heading('source', text='来源')
        self.news_tree.heading('time', text='时间')
        self.news_tree.heading('analyzed', text='已分析')
        self.news_tree.heading('related', text='相关标的')
        self.news_tree.column('title', width=400, anchor='w')
        self.news_tree.column('source', width=100, anchor='center')
        self.news_tree.column('time', width=150, anchor='center')
        self.news_tree.column('analyzed', width=80, anchor='center')
        self.news_tree.column('related', width=200, anchor='center')

        v_scroll = ttk.Scrollbar(tree_frame, orient=tk.VERTICAL, command=self.news_tree.yview)
        self.news_tree.configure(yscrollcommand=v_scroll.set)
        self.news_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        v_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.news_tree.bind('<Double-1>', self.on_news_double_click)

        # 右侧Notebook
        right_frame = ttk.Frame(paned)
        paned.add(right_frame, weight=1)

        notebook = ttk.Notebook(right_frame)
        notebook.pack(fill=tk.BOTH, expand=True, pady=5)

        # 手动策略标签页
        manual_frame = ttk.Frame(notebook)
        notebook.add(manual_frame, text="📋 手动策略")

        manual_header = ttk.Frame(manual_frame)
        manual_header.pack(fill=tk.X, pady=5)
        ttk.Label(manual_header, text="手动创建的策略", font=FONT_BOLD).pack(side=tk.LEFT, pady=5)

        strat_btn_frame = ttk.Frame(manual_header)
        strat_btn_frame.pack(side=tk.RIGHT)
        ttk.Button(strat_btn_frame, text="➕ 添加", command=self.add_strategy, width=8).pack(side=tk.LEFT, padx=2, pady=5)
        ttk.Button(strat_btn_frame, text="✏️ 编辑", command=self.edit_strategy, width=8).pack(side=tk.LEFT, padx=2, pady=5)
        ttk.Button(strat_btn_frame, text="🗑️ 删除", command=self.delete_strategy, width=8).pack(side=tk.LEFT, padx=2, pady=5)
        ttk.Button(strat_btn_frame, text="🔛 启用/禁用", command=self.toggle_strategy, width=10).pack(side=tk.LEFT, padx=2, pady=5)

        strat_tree_frame = ttk.Frame(manual_frame)
        strat_tree_frame.pack(fill=tk.BOTH, expand=True, pady=5)

        strat_columns = ('name', 'keywords', 'source', 'action', 'stock', 'status')
        self.strat_tree = ttk.Treeview(strat_tree_frame, columns=strat_columns, show='headings', selectmode='browse', height=15)
        self.strat_tree.heading('name', text='策略名称')
        self.strat_tree.heading('keywords', text='关键词')
        self.strat_tree.heading('source', text='新闻源')
        self.strat_tree.heading('action', text='动作')
        self.strat_tree.heading('stock', text='标的代码')
        self.strat_tree.heading('status', text='状态')
        self.strat_tree.column('name', width=150)
        self.strat_tree.column('keywords', width=150)
        self.strat_tree.column('source', width=100, anchor='center')
        self.strat_tree.column('action', width=80, anchor='center')
        self.strat_tree.column('stock', width=100, anchor='center')
        self.strat_tree.column('status', width=80, anchor='center')

        strat_v_scroll = ttk.Scrollbar(strat_tree_frame, orient=tk.VERTICAL, command=self.strat_tree.yview)
        self.strat_tree.configure(yscrollcommand=strat_v_scroll.set)
        self.strat_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        strat_v_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.strat_tree.bind('<Double-1>', lambda e: self.edit_strategy())

        # AI策略标签页
        ai_frame = ttk.Frame(notebook)
        notebook.add(ai_frame, text="🤖 AI生成策略")

        ai_header = ttk.Frame(ai_frame)
        ai_header.pack(fill=tk.X, pady=5)
        ttk.Label(ai_header, text="AI生成的策略（股票/ETF）", font=FONT_BOLD).pack(side=tk.LEFT, pady=5)

        ai_btn_frame = ttk.Frame(ai_header)
        ai_btn_frame.pack(side=tk.RIGHT)
        ttk.Button(ai_btn_frame, text="↻ 刷新", command=self.refresh_ai_strategies_list, width=8).pack(side=tk.LEFT, padx=2, pady=5)

        ai_tree_frame = ttk.Frame(ai_frame)
        ai_tree_frame.pack(fill=tk.BOTH, expand=True, pady=5)

        ai_columns = ('stock', 'conditions', 'last_time', 'action', 'price')
        self.ai_tree = ttk.Treeview(ai_tree_frame, columns=ai_columns, show='headings', selectmode='browse', height=15)
        self.ai_tree.heading('stock', text='标的代码')
        self.ai_tree.heading('conditions', text='条件数')
        self.ai_tree.heading('last_time', text='最后生成时间')
        self.ai_tree.heading('action', text='操作')
        self.ai_tree.heading('price', text='价格')
        self.ai_tree.column('stock', width=120, anchor='center')
        self.ai_tree.column('conditions', width=80, anchor='center')
        self.ai_tree.column('last_time', width=150)
        self.ai_tree.column('action', width=80, anchor='center')
        self.ai_tree.column('price', width=100, anchor='center')

        ai_v_scroll = ttk.Scrollbar(ai_tree_frame, orient=tk.VERTICAL, command=self.ai_tree.yview)
        self.ai_tree.configure(yscrollcommand=ai_v_scroll.set)
        self.ai_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        ai_v_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.ai_tree.bind('<Double-1>', self.on_ai_strategy_double_click)

        # 底部日志
        log_frame = ttk.LabelFrame(self.root, text="📋 运行日志", padding=5)
        log_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        self.log_text = scrolledtext.ScrolledText(log_frame, height=6, font=('Consolas', 9), wrap=tk.WORD,
                                                   bg='#1e1e1e', fg='#d4d4d4')
        self.log_text.pack(fill=tk.BOTH, expand=True)

        # 底部状态栏
        bottom_frame = ttk.Frame(self.root)
        bottom_frame.pack(side=tk.BOTTOM, fill=tk.X, padx=10, pady=5)

        self.time_label = ttk.Label(bottom_frame, text="", font=FONT_SMALL)
        self.time_label.pack(side=tk.LEFT)

        self.stats_label = ttk.Label(bottom_frame, text="", font=FONT_SMALL)
        self.stats_label.pack(side=tk.RIGHT)

        self.after_id = self.root.after(1000, self.periodic_update)

    def periodic_update(self):
        if self.updating_paused:
            self.after_id = self.root.after(1000, self.periodic_update)
            return
        self.refresh_strategy_list()
        self.refresh_log()
        self.update_status_bar()
        self.after_id = self.root.after(1000, self.periodic_update)

    def manual_refresh_news(self):
        """手动刷新新闻列表（强制从新浪财经获取）"""
        self.status_label.config(text="正在刷新新闻...", foreground="#FFA500")
        self.root.update()
        def refresh_task():
            news_list = NewsFetcher.get_latest_news(limit=5000, force_refresh=True)
            self.root.after(0, self.update_news_list, news_list)
            self.root.after(0, lambda: self.status_label.config(text="监控运行中", foreground="#4CAF50"))
        threading.Thread(target=refresh_task, daemon=True).start()
        log_msg = f"[{datetime.now().strftime('%H:%M:%S')}] 新闻已手动刷新"
        print(log_msg)
        with open(LOG_FILE, 'a', encoding='utf-8') as f:
            f.write(log_msg + "\n")

    def clear_cache(self):
        """清空新闻缓存"""
        if messagebox.askyesno("确认清空", "确定要清空新闻缓存吗？这将清除所有已缓存的新闻记录。"):
            NewsFetcher.clear_cache()
            log_msg = f"[{datetime.now().strftime('%H:%M:%S')}] 缓存已清空"
            print(log_msg)
            with open(LOG_FILE, 'a', encoding='utf-8') as f:
                f.write(log_msg + "\n")
            self.refresh_news_list(force_refresh=True)

    def refresh_news_list(self, force_refresh=False):
        if self.updating_paused:
            return
        def load_task():
            news_list = NewsFetcher.get_latest_news(limit=5000, force_refresh=force_refresh)
            self.root.after(0, self.update_news_list, news_list)
        threading.Thread(target=load_task, daemon=True).start()

    def update_news_list(self, news_list):
        """在主线程中更新新闻列表"""
        print(f"[界面更新] 收到 {len(news_list)} 条新闻，最新时间: {news_list[0]['time'] if news_list else '无'}")
        if news_list:
            print(f"[界面更新] 前3条时间: {[n['time'] for n in news_list[:3]]}")
        self.current_news_list = news_list
        for item in self.news_tree.get_children():
            self.news_tree.delete(item)
        if not news_list:
            # 如果新闻列表为空，显示提示信息
            self.news_tree.insert('', tk.END, iid='no_news', values=('暂无最新新闻，请稍后重试', '', '', '', ''), tags=('no_news',))
            self.news_tree.tag_configure('no_news', foreground='gray')
            self.root.update_idletasks()
            return
        for news in news_list:
            related_str = ", ".join([f"{s.get('code')}" for s in news.get('related_stocks', [])]) if news.get('related_stocks') else ""
            analyzed_mark = "✅" if news.get('analyzed', False) else "❌"
            try:
                self.news_tree.insert('', tk.END, iid=news['id'], values=(
                    news.get('title', ''),
                    news.get('source', ''),
                    news.get('time', ''),
                    analyzed_mark,
                    related_str
                ))
            except tk.TclError as e:
                print(f"插入新闻失败，可能ID重复: {e}，新闻ID: {news['id']}")
                fallback_id = f"{news['id']}_{int(time.time()*1000)}"
                self.news_tree.insert('', tk.END, iid=fallback_id, values=(
                    news.get('title', ''),
                    news.get('source', ''),
                    news.get('time', ''),
                    analyzed_mark,
                    related_str
                ))
        # 强制滚动到顶部，让用户看到最新新闻
        self.news_tree.yview_moveto(0)
        self.root.update_idletasks()

    def refresh_strategy_list(self):
        if self.updating_paused:
            return
        selected = self.strat_tree.selection()
        selected_iid = selected[0] if selected else None

        for item in self.strat_tree.get_children():
            self.strat_tree.delete(item)

        strategies = self.manager.get_strategies()
        for strat in strategies:
            status = "启用" if strat.enabled else "禁用"
            iid = str(id(strat))
            self.strat_tree.insert('', tk.END, iid=iid, values=(
                strat.name,
                strat.keywords[:20] + "..." if len(strat.keywords) > 20 else strat.keywords,
                strat.source if strat.source else "所有",
                "买入" if strat.action == 'buy' else "卖出",
                strat.stock_code if strat.stock_code else "-",
                status
            ))

        if selected_iid and self.strat_tree.exists(selected_iid):
            self.strat_tree.selection_set(selected_iid)
            self.strat_tree.focus(selected_iid)

    def refresh_ai_strategies_list(self):
        for item in self.ai_tree.get_children():
            self.ai_tree.delete(item)

        if not os.path.exists(AI_STRATEGY_DIR):
            return

        strategies_with_time = []
        for filename in os.listdir(AI_STRATEGY_DIR):
            if not filename.endswith('.json'):
                continue
            filepath = os.path.join(AI_STRATEGY_DIR, filename)
            try:
                with open(filepath, 'r', encoding='utf-8') as f:
                    strategy = json.load(f)
                stock_code = strategy.get('code', '')
                conditions = strategy.get('conditions', [])
                cond_count = len(conditions)
                if conditions:
                    last_cond = conditions[-1]
                    action = "买入" if last_cond.get('action') == 'buy' else "卖出"
                    price = last_cond.get('price', 0)
                    cond_id = last_cond.get('id', '')
                    timestamp = 0
                    if cond_id.startswith('cond_'):
                        try:
                            timestamp = int(cond_id.split('_')[1])
                        except:
                            pass
                else:
                    action = "-"
                    price = 0
                    timestamp = 0
                mtime = os.path.getmtime(filepath)
                sort_time = timestamp if timestamp > 0 else mtime
                strategies_with_time.append({
                    'stock_code': stock_code,
                    'cond_count': cond_count,
                    'last_time': datetime.fromtimestamp(sort_time).strftime("%Y-%m-%d %H:%M:%S"),
                    'action': action,
                    'price': price,
                    'sort_time': sort_time,
                    'filepath': filepath
                })
            except Exception as e:
                print(f"读取AI策略文件 {filename} 失败: {e}")

        strategies_with_time.sort(key=lambda x: x['sort_time'], reverse=True)

        for item in strategies_with_time:
            self.ai_tree.insert('', tk.END, iid=item['stock_code'], values=(
                item['stock_code'],
                item['cond_count'],
                item['last_time'],
                item['action'],
                f"{item['price']:.2f}" if item['price'] else "-"
            ))

    def view_analysis_file(self):
        """查看选中新闻对应的AI分析文件内容"""
        selected = self.news_tree.selection()
        if not selected:
            messagebox.showwarning("警告", "请先选择一条新闻")
            return
        news_id = selected[0]
        # 查找新闻
        news = None
        for n in self.current_news_list:
            if n.get('id') == news_id:
                news = n
                break
        if not news:
            return

        # 查找对应的AI分析日志
        analysis_records = []
        if os.path.exists(AI_ANALYSIS_LOG_DIR):
            for filename in os.listdir(AI_ANALYSIS_LOG_DIR):
                if not filename.startswith('analysis_'):
                    continue
                filepath = os.path.join(AI_ANALYSIS_LOG_DIR, filename)
                try:
                    with open(filepath, 'r', encoding='utf-8') as f:
                        for line in f:
                            try:
                                record = json.loads(line)
                                if record.get('news_id') == news_id:
                                    analysis_records.append(record)
                            except:
                                continue
                except:
                    pass
        if not analysis_records:
            messagebox.showinfo("提示", "该新闻暂无AI分析文件")
            return

        # 显示分析文件内容
        win = tk.Toplevel(self.root)
        win.title(f"AI分析文件 - {news['title'][:50]}...")
        win.geometry("900x700")
        win.configure(bg=BG_COLOR)
        win.transient(self.root)

        text = scrolledtext.ScrolledText(win, wrap=tk.WORD, bg=ENTRY_BG, fg=FG_COLOR,
                                          insertbackground=FG_COLOR, font=('Consolas', 10))
        text.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        for record in analysis_records:
            text.insert(tk.END, json.dumps(record, ensure_ascii=False, indent=2))
            text.insert(tk.END, "\n\n" + "="*80 + "\n\n")

        text.config(state=tk.DISABLED)

    def view_daily_log(self):
        """查看每日AI分析日志"""
        if not os.path.exists(AI_ANALYSIS_LOG_DIR):
            messagebox.showinfo("提示", "暂无AI分析日志")
            return

        # 获取所有日志文件的日期列表
        dates = []
        for filename in os.listdir(AI_ANALYSIS_LOG_DIR):
            if filename.startswith('analysis_') and filename.endswith('.json'):
                date_str = filename[9:-5]  # 提取 YYYY-MM-DD
                dates.append(date_str)
        if not dates:
            messagebox.showinfo("提示", "暂无AI分析日志")
            return
        dates.sort(reverse=True)  # 最新的在前面

        # 创建新窗口
        win = tk.Toplevel(self.root)
        win.title("查看每日AI分析日志")
        win.geometry("1000x700")
        win.configure(bg=BG_COLOR)
        win.transient(self.root)

        # 顶部选择栏
        top_frame = tk.Frame(win, bg=BG_COLOR)
        top_frame.pack(fill=tk.X, padx=10, pady=10)

        tk.Label(top_frame, text="选择日期:", bg=BG_COLOR, fg=FG_COLOR, font=FONT).pack(side=tk.LEFT, padx=5)

        date_var = tk.StringVar()
        date_combo = ttk.Combobox(top_frame, textvariable=date_var, values=dates, state='readonly', width=15)
        date_combo.pack(side=tk.LEFT, padx=5)
        if dates:
            date_combo.current(0)  # 默认选中最新日期

        def load_log():
            selected_date = date_var.get()
            if not selected_date:
                return
            filepath = os.path.join(AI_ANALYSIS_LOG_DIR, f"analysis_{selected_date}.json")
            if not os.path.exists(filepath):
                messagebox.showerror("错误", f"文件不存在: {filepath}", parent=win)
                return
            try:
                with open(filepath, 'r', encoding='utf-8') as f:
                    lines = f.readlines()
                # 清空并显示
                text_area.delete(1.0, tk.END)
                for line in lines:
                    # 尝试格式化每个JSON对象
                    try:
                        obj = json.loads(line)
                        formatted = json.dumps(obj, ensure_ascii=False, indent=2)
                        text_area.insert(tk.END, formatted + "\n\n" + "="*80 + "\n\n")
                    except:
                        # 如果解析失败，直接显示原行
                        text_area.insert(tk.END, line + "\n")
                text_area.see(1.0)  # 滚动到顶部
            except Exception as e:
                messagebox.showerror("错误", f"读取日志失败: {e}", parent=win)

        ttk.Button(top_frame, text="查看", command=load_log).pack(side=tk.LEFT, padx=5)

        # 文本显示区域
        text_frame = tk.Frame(win, bg=BG_COLOR)
        text_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        text_area = scrolledtext.ScrolledText(text_frame, wrap=tk.WORD, bg=ENTRY_BG, fg=FG_COLOR,
                                              insertbackground=FG_COLOR, font=('Consolas', 10))
        text_area.pack(fill=tk.BOTH, expand=True)

        # 自动加载默认日期
        if dates:
            win.after(100, load_log)  # 稍微延迟以确保界面渲染完成

    def on_news_double_click(self, event):
        """双击新闻行，显示新闻详情及AI分析结果（含多个标的的详细逻辑）"""
        selected = self.news_tree.selection()
        if not selected:
            return
        news_id = selected[0]
        news = None
        for n in self.current_news_list:
            if n.get('id') == news_id:
                news = n
                break
        if not news:
            return

        analysis_records = []
        if os.path.exists(AI_ANALYSIS_LOG_DIR):
            for filename in os.listdir(AI_ANALYSIS_LOG_DIR):
                if not filename.startswith('analysis_'):
                    continue
                filepath = os.path.join(AI_ANALYSIS_LOG_DIR, filename)
                try:
                    with open(filepath, 'r', encoding='utf-8') as f:
                        for line in f:
                            try:
                                record = json.loads(line)
                                if record.get('news_id') == news_id:
                                    analysis_records.append(record)
                            except:
                                continue
                except:
                    pass
        analysis_log = analysis_records[0] if analysis_records else None

        win = tk.Toplevel(self.root)
        win.title("新闻详情")
        win.geometry("900x700")
        win.configure(bg=BG_COLOR)
        win.transient(self.root)

        text = scrolledtext.ScrolledText(win, wrap=tk.WORD, bg=ENTRY_BG, fg=FG_COLOR,
                                          insertbackground=FG_COLOR, font=('Consolas', 10))
        text.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        text.insert(tk.END, f"标题: {news.get('title')}\n")
        text.insert(tk.END, f"来源: {news.get('source')}\n")
        text.insert(tk.END, f"时间: {news.get('time')}\n")
        text.insert(tk.END, f"相关标的: {', '.join([s.get('code') for s in news.get('related_stocks', [])])}\n")
        text.insert(tk.END, f"内容: {news.get('content')}\n\n")
        text.insert(tk.END, f"已分析: {'是' if news.get('analyzed', False) else '否'}\n\n")
        
        if analysis_log:
            text.insert(tk.END, "=== AI专业分析报告 ===\n")
            if analysis_log.get('summary'):
                text.insert(tk.END, f"【总体摘要】\n{analysis_log['summary']}\n\n")
            targets = analysis_log.get('targets', [])
            if targets:
                for i, target in enumerate(targets, 1):
                    text.insert(tk.END, f"【目标 {i}】\n")
                    text.insert(tk.END, f"  类型: {target.get('type', '未知')}\n")
                    text.insert(tk.END, f"  名称: {target.get('name', '未知')}\n")
                    if target.get('code'):
                        text.insert(tk.END, f"  代码: {target.get('code')}\n")
                    text.insert(tk.END, f"  情感: {target.get('sentiment')}\n")
                    text.insert(tk.END, f"  建议操作: {target.get('action')}\n")
                    if target.get('price_range'):
                        text.insert(tk.END, f"  买入区间: {target.get('price_range')}\n")
                    if target.get('target_price'):
                        text.insert(tk.END, f"  目标价: {target.get('target_price')}\n")
                    if target.get('stop_loss'):
                        text.insert(tk.END, f"  止损价: {target.get('stop_loss')}\n")
                    if target.get('time_horizon'):
                        text.insert(tk.END, f"  持有期限: {target.get('time_horizon')}\n")
                    text.insert(tk.END, f"  理由: {target.get('reason')}\n")
                    text.insert(tk.END, f"  置信度: {target.get('confidence')}\n\n")
            else:
                text.insert(tk.END, "未识别出任何标的\n")
            if analysis_log.get('risk_factors'):
                text.insert(tk.END, "【风险因素】\n")
                for rf in analysis_log['risk_factors']:
                    text.insert(tk.END, f"  - {rf}\n")
            if analysis_log.get('error'):
                text.insert(tk.END, f"错误: {analysis_log['error']}\n")
        else:
            text.insert(tk.END, "该新闻尚未进行AI分析\n")

        text.config(state=tk.DISABLED)

    def on_ai_strategy_double_click(self, event):
        selected = self.ai_tree.selection()
        if not selected:
            return
        stock_code = selected[0]
        filepath = os.path.join(AI_STRATEGY_DIR, f"{stock_code}.json")
        if not os.path.exists(filepath):
            messagebox.showerror("错误", f"策略文件 {stock_code}.json 不存在")
            return

        try:
            with open(filepath, 'r', encoding='utf-8') as f:
                strategy = json.load(f)
        except Exception as e:
            messagebox.showerror("错误", f"读取文件失败: {e}")
            return

        win = tk.Toplevel(self.root)
        win.title(f"策略详情 - {stock_code}")
        win.geometry("800x600")
        win.configure(bg=BG_COLOR)
        win.transient(self.root)

        text = scrolledtext.ScrolledText(win, wrap=tk.WORD, bg=ENTRY_BG, fg=FG_COLOR,
                                          insertbackground=FG_COLOR, font=('Consolas', 10))
        text.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        text.insert(tk.END, json.dumps(strategy, ensure_ascii=False, indent=2))
        text.config(state=tk.DISABLED)

    def update_status_bar(self):
        now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        strategy_count = len(self.manager.get_strategies())
        interval = self.monitor_thread.interval
        self.time_label.config(text=f"时间: {now}")
        self.stats_label.config(text=f"策略数: {strategy_count} | 检查间隔: {interval}秒")
        self.root.after(1000, self.update_status_bar)

    def refresh_log(self):
        if not os.path.exists(LOG_FILE):
            self.log_text.delete(1.0, tk.END)
            self.log_text.insert(tk.END, "等待系统运行产生日志…")
            return
        try:
            with open(LOG_FILE, 'r', encoding='utf-8') as f:
                lines = f.readlines()
                last_lines = lines[-50:]
                self.log_text.delete(1.0, tk.END)
                for line in last_lines:
                    self.log_text.insert(tk.END, line)
                self.log_text.see(tk.END)
        except Exception as e:
            self.log_text.delete(1.0, tk.END)
            self.log_text.insert(tk.END, f"读取日志失败: {e}")

    def get_selected_strategy_index(self) -> Optional[int]:
        selected = self.strat_tree.selection()
        if not selected:
            return None
        iid = selected[0]
        strategies = self.manager.get_strategies()
        for i, strat in enumerate(strategies):
            if str(id(strat)) == iid:
                return i
        return None

    def get_selected_strategy(self) -> Optional[StrategyCondition]:
        idx = self.get_selected_strategy_index()
        if idx is None:
            return None
        return self.manager.get_strategies()[idx]

    def add_strategy(self):
        self.updating_paused = True
        dlg = StrategyEditDialog(self.root, "添加策略")
        self.root.wait_window(dlg.dialog)
        if dlg.result:
            try:
                self.manager.add_strategy(dlg.result)
                self.refresh_strategy_list()
                log_msg = f"[{datetime.now().strftime('%H:%M:%S')}] 策略 '{dlg.result.name}' 添加成功"
                print(log_msg)
                with open(LOG_FILE, 'a', encoding='utf-8') as f:
                    f.write(log_msg + "\n")
            except ValueError as e:
                messagebox.showerror("错误", str(e))
        self.updating_paused = False

    def edit_strategy(self):
        strategy = self.get_selected_strategy()
        if not strategy:
            messagebox.showwarning("警告", "请先选择一个策略")
            return
        self.updating_paused = True
        dlg = StrategyEditDialog(self.root, "编辑策略", strategy)
        self.root.wait_window(dlg.dialog)
        if dlg.result:
            idx = self.get_selected_strategy_index()
            if idx is not None:
                self.manager.update_strategy(idx, dlg.result)
                self.refresh_strategy_list()
                log_msg = f"[{datetime.now().strftime('%H:%M:%S')}] 策略 '{dlg.result.name}' 更新成功"
                print(log_msg)
                with open(LOG_FILE, 'a', encoding='utf-8') as f:
                    f.write(log_msg + "\n")
        self.updating_paused = False

    def delete_strategy(self):
        strategy = self.get_selected_strategy()
        if not strategy:
            messagebox.showwarning("警告", "请先选择一个策略")
            return
        if messagebox.askyesno("确认删除", f"确定要删除策略 '{strategy.name}' 吗？"):
            idx = self.get_selected_strategy_index()
            if idx is not None:
                self.manager.remove_strategy(idx)
                self.refresh_strategy_list()
                log_msg = f"[{datetime.now().strftime('%H:%M:%S')}] 策略已删除"
                print(log_msg)
                with open(LOG_FILE, 'a', encoding='utf-8') as f:
                    f.write(log_msg + "\n")

    def toggle_strategy(self):
        strategy = self.get_selected_strategy()
        if not strategy:
            messagebox.showwarning("警告", "请先选择一个策略")
            return
        strategy.enabled = not strategy.enabled
        idx = self.get_selected_strategy_index()
        if idx is not None:
            self.manager.update_strategy(idx, strategy)
            self.refresh_strategy_list()
            status = "启用" if strategy.enabled else "禁用"
            log_msg = f"[{datetime.now().strftime('%H:%M:%S')}] 策略已{status}"
            print(log_msg)
            with open(LOG_FILE, 'a', encoding='utf-8') as f:
                f.write(log_msg + "\n")

    def import_strategies(self):
        file_path = filedialog.askopenfilename(title="选择导入文件", filetypes=[("JSON files", "*.json")])
        if not file_path:
            return
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                data = json.load(f)
            if isinstance(data, list):
                count = 0
                for item in data:
                    try:
                        strat = StrategyCondition.from_dict(item)
                        self.manager.add_strategy(strat)
                        count += 1
                    except Exception as e:
                        print(f"导入策略失败: {e}")
                self.refresh_strategy_list()
                messagebox.showinfo("导入完成", f"成功导入 {count} 个策略")
            else:
                messagebox.showerror("错误", "文件格式错误，应为策略列表")
        except Exception as e:
            messagebox.showerror("错误", f"导入失败: {e}")

    def export_config(self):
        file_path = filedialog.asksaveasfilename(defaultextension=".json", filetypes=[("JSON files", "*.json")])
        if not file_path:
            return
        try:
            data = [s.to_dict() for s in self.manager.get_strategies()]
            with open(file_path, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            messagebox.showinfo("导出成功", f"已导出 {len(data)} 个策略")
        except Exception as e:
            messagebox.showerror("错误", f"导出失败: {e}")

    def open_settings(self):
        dlg = tk.Toplevel(self.root)
        dlg.title("设置")
        dlg.geometry("300x150")
        dlg.configure(bg=BG_COLOR)
        dlg.transient(self.root)
        dlg.grab_set()

        frame = tk.Frame(dlg, bg=BG_COLOR, padx=20, pady=20)
        frame.pack(fill=tk.BOTH, expand=True)

        tk.Label(frame, text="新闻检查间隔 (秒):", bg=BG_COLOR, fg=FG_COLOR, font=FONT).grid(row=0, column=0, sticky=tk.W, pady=5)
        interval_var = tk.IntVar(value=self.monitor_thread.interval)
        tk.Spinbox(frame, from_=10, to=300, textvariable=interval_var, width=10,
                   bg=ENTRY_BG, fg=FG_COLOR, font=FONT).grid(row=0, column=1, padx=5)

        btn_frame = tk.Frame(frame, bg=BG_COLOR)
        btn_frame.grid(row=1, column=0, columnspan=2, pady=20)

        def save():
            interval = interval_var.get()
            self.monitor_thread.set_interval(interval)
            self.save_settings(interval)
            dlg.destroy()
            log_msg = f"[{datetime.now().strftime('%H:%M:%S')}] 设置已保存"
            print(log_msg)
            with open(LOG_FILE, 'a', encoding='utf-8') as f:
                f.write(log_msg + "\n")

        tk.Button(btn_frame, text="确定", command=save, bg=BTN_BG, fg=FG_COLOR,
                  activebackground=BTN_ACTIVE, relief=tk.FLAT, font=FONT, width=8).pack(side=tk.LEFT, padx=5)
        tk.Button(btn_frame, text="取消", command=dlg.destroy, bg=BTN_BG, fg=FG_COLOR,
                  activebackground=BTN_ACTIVE, relief=tk.FLAT, font=FONT, width=8).pack(side=tk.LEFT, padx=5)

    def on_strategy_trigger(self, strategy: StrategyCondition, news: Dict):
        pass

    def center_dialog(self, dialog):
        dialog.update_idletasks()
        width = dialog.winfo_width()
        height = dialog.winfo_height()
        x = (self.root.winfo_screenwidth() // 2) - (width // 2)
        y = (self.root.winfo_screenheight() // 2) - (height // 2)
        dialog.geometry(f'+{x}+{y}')

    def on_closing(self):
        if hasattr(self, 'after_id'):
            self.root.after_cancel(self.after_id)
        self.monitor_thread.stop()
        self.root.destroy()

if __name__ == "__main__":
    root = tk.Tk()
    app = NewsStrategyApp(root)
    root.mainloop()