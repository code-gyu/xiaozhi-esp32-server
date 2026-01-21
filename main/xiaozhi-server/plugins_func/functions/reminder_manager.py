"""
提醒管理插件 - 设置定时提醒和闹钟

支持场景:
1. 延时提醒: "10分钟后提醒我检查20号钢的成分情况"
2. 定时提醒: "下午3点提醒我检查设备维护情况"
3. 周期提醒: "每小时提醒我检查铁水温度"
4. 监控任务: "每分钟检查精炼信号"（可配合第三方API）

作者: AI Assistant
日期: 2025-01-19
"""

import asyncio
from datetime import datetime
from config.logger import setup_logging
from plugins_func.register import register_function, ToolType, ActionResponse, Action

TAG = __name__
logger = setup_logging()

# ==================== 函数描述（供LLM理解）====================

SET_REMINDER_FUNCTION_DESC = {
    "type": "function",
    "function": {
        "name": "set_reminder",
        "description": (
            "设置提醒或闹钟，支持以下场景:\n"
            "1. 延时提醒: '10分钟后提醒我xxx' - 使用 delay 类型\n"
            "2. 定时提醒: '下午3点提醒我xxx'、'15:00提醒我' - 使用 fixed_time 类型\n"
            "3. 周期提醒: '每小时提醒我xxx'、'每30分钟检查一次' - 使用 interval 类型\n"
            "4. 监控任务: '监控精炼信号'、'每分钟检查xxx' - 使用 interval 类型，设置 monitor_type\n"
            "提醒会在指定时间通过语音播报，并持久化存储确保不遗漏。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "message": {
                    "type": "string",
                    "description": "提醒内容，如'检查20号钢的成分情况'、'检查设备维护情况'"
                },
                "reminder_type": {
                    "type": "string",
                    "enum": ["delay", "fixed_time", "interval"],
                    "description": "提醒类型: delay(延时)、fixed_time(定时)、interval(周期)"
                },
                "delay_minutes": {
                    "type": "integer",
                    "description": "延时分钟数，仅 delay 类型使用。如'10分钟后'填10"
                },
                "fixed_time": {
                    "type": "string",
                    "description": "固定时间，仅 fixed_time 类型使用。格式: HH:MM 或 ISO格式。如'下午3点'填'15:00'"
                },
                "interval_minutes": {
                    "type": "integer",
                    "description": "间隔分钟数，仅 interval 类型使用。如'每小时'填60，'每30分钟'填30，'每分钟'填1"
                },
                "monitor_type": {
                    "type": "string",
                    "enum": ["refining_signal", "temperature", "equipment_status", "custom"],
                    "description": "监控类型(可选): refining_signal(精炼信号)、temperature(温度)、equipment_status(设备状态)、custom(自定义)"
                },
                "api_url": {
                    "type": "string",
                    "description": "可选的第三方API地址，用于监控场景获取实时数据"
                }
            },
            "required": ["message", "reminder_type"]
        }
    }
}

CANCEL_REMINDER_FUNCTION_DESC = {
    "type": "function",
    "function": {
        "name": "cancel_reminder",
        "description": (
            "取消已设置的提醒。用户说'取消提醒'、'不用提醒了'时调用。\n"
            "如果用户指定了具体提醒内容，尝试匹配并取消；否则列出当前提醒供用户选择。"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "reminder_id": {
                    "type": "integer",
                    "description": "提醒ID，如果知道具体ID则填写"
                },
                "keyword": {
                    "type": "string",
                    "description": "提醒内容关键词，用于模糊匹配"
                }
            },
            "required": []
        }
    }
}

LIST_REMINDERS_FUNCTION_DESC = {
    "type": "function",
    "function": {
        "name": "list_reminders",
        "description": (
            "查询当前设置的提醒列表。用户说'我有哪些提醒'、'查看提醒'时调用。"
        ),
        "parameters": {
            "type": "object",
            "properties": {},
            "required": []
        }
    }
}


# ==================== 插件函数实现 ====================

@register_function("set_reminder", SET_REMINDER_FUNCTION_DESC, ToolType.SYSTEM_CTL)
def set_reminder(
    conn,
    message: str,
    reminder_type: str,
    delay_minutes: int = None,
    fixed_time: str = None,
    interval_minutes: int = None,
    monitor_type: str = None,
    api_url: str = None
):
    """
    设置提醒
    
    Args:
        conn: 连接对象
        message: 提醒内容
        reminder_type: 提醒类型 (delay/fixed_time/interval)
        delay_minutes: 延时分钟数
        fixed_time: 固定时间
        interval_minutes: 间隔分钟数
        monitor_type: 监控类型 (refining_signal/temperature/equipment_status/custom)
        api_url: 第三方API地址
    """
    logger.bind(tag=TAG).info(
        f"设置提醒: type={reminder_type}, message={message}, "
        f"delay={delay_minutes}, fixed_time={fixed_time}, interval={interval_minutes}, "
        f"monitor_type={monitor_type}"
    )
    
    device_id = conn.device_id
    
    # 如果指定了监控类型，从配置中获取对应的 API 地址
    if monitor_type and not api_url:
        plugin_config = conn.config.get("plugins", {}).get("reminder_manager", {})
        monitor_apis = plugin_config.get("monitor_apis", {})
        api_url = monitor_apis.get(monitor_type)
        
        # 如果未配置但指定了监控类型，设置默认间隔为1分钟
        if monitor_type and not interval_minutes:
            interval_minutes = 1
            reminder_type = "interval"
    
    try:
        from core.services.scheduler_service import get_scheduler_service
        scheduler = get_scheduler_service()
        
        # 确保有 websocket_server 引用
        if not scheduler.websocket_server and hasattr(conn, 'server'):
            scheduler.websocket_server = conn.server
        
        reminder_id = None
        response_text = ""
        
        if reminder_type == "delay":
            if not delay_minutes or delay_minutes <= 0:
                return ActionResponse(
                    Action.RESPONSE,
                    None,
                    "请告诉我需要延时多少分钟"
                )
            
            # 异步调用需要提交到事件循环
            future = asyncio.run_coroutine_threadsafe(
                scheduler.add_delay_reminder(device_id, message, delay_minutes, api_url),
                conn.loop
            )
            reminder_id = future.result(timeout=10)
            
            response_text = f"好的，我会在{delay_minutes}分钟后提醒你{message}"
        
        elif reminder_type == "fixed_time":
            if not fixed_time:
                return ActionResponse(
                    Action.RESPONSE,
                    None,
                    "请告诉我具体的提醒时间"
                )
            
            future = asyncio.run_coroutine_threadsafe(
                scheduler.add_fixed_time_reminder(device_id, message, fixed_time, api_url),
                conn.loop
            )
            reminder_id = future.result(timeout=10)
            
            response_text = f"好的，我会在{fixed_time}提醒你{message}"
        
        elif reminder_type == "interval":
            if not interval_minutes or interval_minutes <= 0:
                return ActionResponse(
                    Action.RESPONSE,
                    None,
                    "请告诉我提醒的间隔时间"
                )
            
            future = asyncio.run_coroutine_threadsafe(
                scheduler.add_interval_reminder(device_id, message, interval_minutes, api_url),
                conn.loop
            )
            reminder_id = future.result(timeout=10)
            
            if interval_minutes >= 60:
                hours = interval_minutes // 60
                response_text = f"好的，我会每{hours}小时提醒你{message}"
            else:
                response_text = f"好的，我会每{interval_minutes}分钟提醒你{message}"
        
        else:
            return ActionResponse(
                Action.RESPONSE,
                None,
                "不支持的提醒类型，请使用延时、定时或周期提醒"
            )
        
        logger.bind(tag=TAG).info(f"提醒设置成功: id={reminder_id}")
        return ActionResponse(Action.RESPONSE, None, response_text)
    
    except Exception as e:
        logger.bind(tag=TAG).error(f"设置提醒失败: {e}")
        return ActionResponse(
            Action.RESPONSE,
            None,
            f"设置提醒失败，请稍后再试"
        )


@register_function("cancel_reminder", CANCEL_REMINDER_FUNCTION_DESC, ToolType.SYSTEM_CTL)
def cancel_reminder(conn, reminder_id: int = None, keyword: str = None):
    """
    取消提醒
    
    Args:
        conn: 连接对象
        reminder_id: 提醒ID
        keyword: 关键词匹配
    """
    logger.bind(tag=TAG).info(f"取消提醒: id={reminder_id}, keyword={keyword}")
    
    device_id = conn.device_id
    
    try:
        from core.services.scheduler_service import get_scheduler_service
        from core.services.reminder_store import get_reminder_store
        
        scheduler = get_scheduler_service()
        store = get_reminder_store()
        
        if reminder_id:
            # 直接取消指定ID的提醒
            future = asyncio.run_coroutine_threadsafe(
                scheduler.cancel_reminder(reminder_id),
                conn.loop
            )
            future.result(timeout=10)
            return ActionResponse(Action.RESPONSE, None, "已取消该提醒")
        
        # 获取该设备的活跃提醒
        reminders = store.get_active_reminders(device_id)
        
        if not reminders:
            return ActionResponse(Action.RESPONSE, None, "你当前没有设置任何提醒")
        
        if keyword:
            # 模糊匹配
            matched = [r for r in reminders if keyword in r['message']]
            if len(matched) == 1:
                future = asyncio.run_coroutine_threadsafe(
                    scheduler.cancel_reminder(matched[0]['id']),
                    conn.loop
                )
                future.result(timeout=10)
                return ActionResponse(
                    Action.RESPONSE, None,
                    f"已取消提醒：{matched[0]['message']}"
                )
            elif len(matched) > 1:
                reminder_list = "\n".join([
                    f"- {r['message']}" for r in matched
                ])
                return ActionResponse(
                    Action.REQLLM,
                    f"找到多个匹配的提醒，请确认要取消哪一个：\n{reminder_list}",
                    None
                )
        
        # 列出所有提醒让用户选择
        reminder_list = "\n".join([
            f"- {r['message']}" for r in reminders[:5]
        ])
        return ActionResponse(
            Action.REQLLM,
            f"你当前有以下提醒，请告诉我要取消哪一个：\n{reminder_list}",
            None
        )
    
    except Exception as e:
        logger.bind(tag=TAG).error(f"取消提醒失败: {e}")
        return ActionResponse(Action.RESPONSE, None, "取消提醒失败，请稍后再试")


@register_function("list_reminders", LIST_REMINDERS_FUNCTION_DESC, ToolType.SYSTEM_CTL)
def list_reminders(conn):
    """
    查询提醒列表
    
    Args:
        conn: 连接对象
    """
    logger.bind(tag=TAG).info("查询提醒列表")
    
    device_id = conn.device_id
    
    try:
        from core.services.reminder_store import get_reminder_store
        store = get_reminder_store()
        
        reminders = store.get_active_reminders(device_id)
        
        if not reminders:
            return ActionResponse(Action.RESPONSE, None, "你当前没有设置任何提醒")
        
        # 格式化提醒列表
        reminder_texts = []
        for r in reminders[:10]:
            reminder_type = r['reminder_type']
            message = r['message']
            
            if reminder_type == 'once':
                trigger_time = r.get('trigger_time', '')
                if trigger_time:
                    try:
                        dt = datetime.fromisoformat(trigger_time)
                        time_str = dt.strftime("%m月%d日 %H:%M")
                    except:
                        time_str = trigger_time
                    reminder_texts.append(f"- {time_str}: {message}")
                else:
                    reminder_texts.append(f"- {message}")
            elif reminder_type == 'interval':
                interval = r.get('interval_seconds', 0) // 60
                if interval >= 60:
                    reminder_texts.append(f"- 每{interval//60}小时: {message}")
                else:
                    reminder_texts.append(f"- 每{interval}分钟: {message}")
            else:
                reminder_texts.append(f"- {message}")
        
        result = f"你当前有{len(reminders)}个提醒：\n" + "\n".join(reminder_texts)
        
        return ActionResponse(Action.REQLLM, result, None)
    
    except Exception as e:
        logger.bind(tag=TAG).error(f"查询提醒失败: {e}")
        return ActionResponse(Action.RESPONSE, None, "查询提醒失败，请稍后再试")
