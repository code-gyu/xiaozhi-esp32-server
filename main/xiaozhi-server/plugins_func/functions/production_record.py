"""
生产记录插件 - 记录和查询生产信息

支持场景:
1. 记录产量: "今天铁水量不足，1CC生产了10炉，2CC生产了10炉"
2. 记录设备状态: "3号高炉出现异常，已停机检修"
3. 记录异常情况: "精炼过程温度偏高"
4. 查询记录: "查看今天的生产记录"

所有记录会持久化保存，方便日后查询和分析。

作者: AI Assistant
日期: 2025-01-19
"""

import json
from datetime import datetime, timedelta
from config.logger import setup_logging
from plugins_func.register import register_function, ToolType, ActionResponse, Action

TAG = __name__
logger = setup_logging()

# ==================== 函数描述（供LLM理解）====================

SAVE_PRODUCTION_LOG_FUNCTION_DESC = {
    "type": "function",
    "function": {
        "name": "save_production_log",
        "description": (
            "记录生产相关信息并持久化保存。用于记录产量、设备状态、异常情况等。\n"
            "使用场景:\n"
            "- 用户说'今天铁水量不足，1CC生产了10炉，2CC生产了10炉'\n"
            "- 用户说'3号高炉出现异常，已停机检修'\n"
            "- 用户说'记录一下，精炼过程温度偏高'\n"
            "记录内容会持久化保存，确保不会遗漏。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "content": {
                    "type": "string",
                    "description": "记录内容，完整记录用户所说的生产信息"
                },
                "log_type": {
                    "type": "string",
                    "enum": ["iron_output", "equipment", "exception", "custom"],
                    "description": "记录类型: iron_output(产量)、equipment(设备)、exception(异常)、custom(其他)"
                },
                "structured_data": {
                    "type": "object",
                    "description": "可选的结构化数据，如 {\"1CC\": 10, \"2CC\": 10, \"3CC\": 9}"
                }
            },
            "required": ["content"]
        }
    }
}

QUERY_PRODUCTION_LOG_FUNCTION_DESC = {
    "type": "function",
    "function": {
        "name": "query_production_log",
        "description": (
            "查询生产记录。用户说'查看生产记录'、'今天记录了什么'时调用。\n"
            "支持按日期、类型筛选。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "log_type": {
                    "type": "string",
                    "enum": ["iron_output", "equipment", "exception", "custom", "all"],
                    "description": "记录类型，默认 all 查询所有类型"
                },
                "date_range": {
                    "type": "string",
                    "enum": ["today", "yesterday", "week", "month"],
                    "description": "时间范围，默认 today"
                },
                "keyword": {
                    "type": "string",
                    "description": "关键词搜索"
                }
            },
            "required": []
        }
    }
}


# ==================== 辅助函数 ====================

def _infer_log_type(content: str) -> str:
    """根据内容推断记录类型"""
    content_lower = content.lower()
    
    # 产量相关关键词
    iron_keywords = ["铁水", "产量", "炉数", "出钢", "CC", "铸机", "生产了", "产出"]
    if any(kw in content for kw in iron_keywords):
        return "iron_output"
    
    # 设备相关关键词
    equipment_keywords = ["设备", "高炉", "检修", "维护", "运行", "停机", "启动"]
    if any(kw in content for kw in equipment_keywords):
        return "equipment"
    
    # 异常相关关键词
    exception_keywords = ["异常", "故障", "报警", "超标", "偏高", "偏低", "不足", "问题"]
    if any(kw in content for kw in exception_keywords):
        return "exception"
    
    return "custom"


def _parse_structured_data(content: str) -> dict:
    """尝试从内容中解析结构化数据"""
    import re
    
    data = {}
    
    # 尝试解析 "1CC生产了10炉" 格式
    cc_pattern = r'(\d+)CC[生产了]*(\d+)炉'
    matches = re.findall(cc_pattern, content)
    if matches:
        for cc_num, count in matches:
            data[f"{cc_num}CC"] = int(count)
    
    # 尝试解析温度
    temp_pattern = r'温度[是为：:]*(\d+(?:\.\d+)?)[度℃]?'
    temp_match = re.search(temp_pattern, content)
    if temp_match:
        data["temperature"] = float(temp_match.group(1))
    
    return data if data else None


# ==================== 插件函数实现 ====================

@register_function("save_production_log", SAVE_PRODUCTION_LOG_FUNCTION_DESC, ToolType.SYSTEM_CTL)
def save_production_log(
    conn,
    content: str,
    log_type: str = None,
    structured_data: dict = None
):
    """
    保存生产记录
    
    Args:
        conn: 连接对象
        content: 记录内容
        log_type: 记录类型
        structured_data: 结构化数据
    """
    logger.bind(tag=TAG).info(f"保存生产记录: content={content[:50]}...")
    
    device_id = conn.device_id
    
    # 如果未指定类型，自动推断
    if not log_type:
        log_type = _infer_log_type(content)
    
    # 尝试解析结构化数据
    if not structured_data:
        structured_data = _parse_structured_data(content)
    
    # 获取说话人信息（如果有声纹识别）
    speaker = None
    if hasattr(conn, 'current_speaker'):
        speaker = conn.current_speaker
    
    try:
        from core.services.reminder_store import get_reminder_store
        store = get_reminder_store()
        
        log_id = store.add_production_log(
            device_id=device_id,
            log_type=log_type,
            content=content,
            speaker=speaker,
            metadata=structured_data
        )
        
        # 根据类型生成确认消息
        type_names = {
            "iron_output": "产量记录",
            "equipment": "设备记录",
            "exception": "异常记录",
            "custom": "生产记录"
        }
        type_name = type_names.get(log_type, "记录")
        
        response = f"好的，已保存{type_name}。"
        
        # 如果解析出结构化数据，确认一下
        if structured_data:
            if any(k.endswith('CC') for k in structured_data.keys()):
                cc_summary = "、".join([f"{k}{v}炉" for k, v in structured_data.items() if k.endswith('CC')])
                response += f"已记录：{cc_summary}。"
        
        logger.bind(tag=TAG).info(f"生产记录保存成功: id={log_id}, type={log_type}")
        return ActionResponse(Action.RESPONSE, None, response)
    
    except Exception as e:
        logger.bind(tag=TAG).error(f"保存生产记录失败: {e}")
        return ActionResponse(Action.RESPONSE, None, "保存记录失败，请稍后再试")


@register_function("query_production_log", QUERY_PRODUCTION_LOG_FUNCTION_DESC, ToolType.SYSTEM_CTL)
def query_production_log(
    conn,
    log_type: str = "all",
    date_range: str = "today",
    keyword: str = None
):
    """
    查询生产记录
    
    Args:
        conn: 连接对象
        log_type: 记录类型
        date_range: 时间范围
        keyword: 关键词
    """
    logger.bind(tag=TAG).info(f"查询生产记录: type={log_type}, range={date_range}")
    
    device_id = conn.device_id
    
    # 计算日期范围
    now = datetime.now()
    start_date = None
    end_date = None
    
    if date_range == "today":
        start_date = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    elif date_range == "yesterday":
        yesterday = now - timedelta(days=1)
        start_date = yesterday.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
        end_date = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    elif date_range == "week":
        start_date = (now - timedelta(days=7)).isoformat()
    elif date_range == "month":
        start_date = (now - timedelta(days=30)).isoformat()
    
    try:
        from core.services.reminder_store import get_reminder_store
        store = get_reminder_store()
        
        logs = store.get_production_logs(
            device_id=device_id,
            log_type=log_type if log_type != "all" else None,
            start_date=start_date,
            end_date=end_date,
            limit=20
        )
        
        # 关键词过滤
        if keyword and logs:
            logs = [log for log in logs if keyword in log['content']]
        
        if not logs:
            range_names = {
                "today": "今天",
                "yesterday": "昨天",
                "week": "本周",
                "month": "本月"
            }
            range_name = range_names.get(date_range, date_range)
            return ActionResponse(Action.RESPONSE, None, f"{range_name}没有生产记录")
        
        # 格式化记录
        type_names = {
            "iron_output": "产量",
            "equipment": "设备",
            "exception": "异常",
            "custom": "其他"
        }
        
        log_texts = []
        for log in logs[:10]:
            recorded_at = log['recorded_at']
            try:
                dt = datetime.fromisoformat(recorded_at)
                time_str = dt.strftime("%H:%M")
            except:
                time_str = recorded_at
            
            log_type_name = type_names.get(log['log_type'], "记录")
            content = log['content'][:50]
            
            log_texts.append(f"- {time_str} [{log_type_name}] {content}")
        
        result = f"查询到{len(logs)}条记录：\n" + "\n".join(log_texts)
        
        return ActionResponse(Action.REQLLM, result, None)
    
    except Exception as e:
        logger.bind(tag=TAG).error(f"查询生产记录失败: {e}")
        return ActionResponse(Action.RESPONSE, None, "查询记录失败，请稍后再试")
