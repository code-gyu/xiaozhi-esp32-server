"""
业务告警插件 - 触发灯光预警和语音播报

使用场景:
- 用户说"发出红色警报"、"黄灯闪烁"、"警告提醒"等
- 设备端需支持 self.light.warning MCP工具

工作流程:
1. LLM识别到告警意图，调用此函数
2. 通过MCP协议调用ESP32设备的 self.light.warning 工具
3. 返回结果让LLM生成语音回复

依赖:
- ESP32端需注册 self.light.warning 工具
- 设备需开启MCP功能 (features.mcp = true)

作者: AI Assistant
日期: 2025-12-16
"""

from config.logger import setup_logging
from plugins_func.register import register_function, ToolType, ActionResponse, Action

TAG = __name__
logger = setup_logging()

# ==================== 函数描述 (供LLM理解) ====================
TRIGGER_ALERT_FUNCTION_DESC = {
    "type": "function",
    "function": {
        "name": "trigger_alert",
        "description": (
            "触发设备灯光预警和语音播报，用于警告、提醒或通知用户。\n"
            "使用场景：\n"
            "- 用户说\"发出警报\"、\"红灯闪烁\"、\"提醒我一下\"等\n"
            "- 需要紧急通知用户某些信息时\n"
            "注意：调用后设备的LED灯会改变颜色并闪烁"
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "message": {
                    "type": "string",
                    "description": "要播报的告警内容，例如'温度过高警告'",
                },
                "level": {
                    "type": "string",
                    "enum": ["info", "warning", "error"],
                    "description": "告警级别：info(蓝色/信息)、warning(黄色/警告)、error(红色/错误)",
                },
                "duration": {
                    "type": "integer",
                    "description": "灯光持续时间(毫秒)，默认5000毫秒(5秒)",
                },
            },
            "required": ["message"],
        },
    },
}

# 告警级别到颜色映射
LEVEL_COLOR_MAP = {
    "info": "blue",      # 蓝色 - 一般信息
    "warning": "yellow", # 黄色 - 警告
    "error": "red",      # 红色 - 错误/危险
}


@register_function("trigger_alert", TRIGGER_ALERT_FUNCTION_DESC, ToolType.IOT_CTL)
def trigger_alert(conn, message: str, level: str = "warning", duration: int = 5000):
    """
    触发灯光预警和语音播报
    
    此函数通过MCP协议调用ESP32设备端的 self.light.warning 工具，
    使设备LED灯以指定颜色闪烁，同时返回内容让LLM进行语音播报。
    
    Args:
        conn: 连接对象 (ConnectionHandler实例)
        message: 告警播报内容
        level: 告警级别 (info/warning/error)，对应不同颜色
        duration: 灯光持续时间(毫秒)
    
    Returns:
        ActionResponse: 返回REQLLM动作，让LLM基于结果生成语音回复
    """
    logger.bind(tag=TAG).info(
        f"触发告警: message={message}, level={level}, duration={duration}"
    )
    
    color = LEVEL_COLOR_MAP.get(level, "yellow")
    level_cn = {"info": "信息", "warning": "警告", "error": "错误"}.get(level, "警告")
    
    # ==================== 调用设备端MCP工具 ====================
    # 检查设备是否支持MCP
    mcp_success = False
    
    try:
        # 检查设备是否启用了MCP功能
        if not hasattr(conn, 'features') or not conn.features:
            logger.bind(tag=TAG).warning("设备features未初始化")
        elif not conn.features.get('mcp', False):
            logger.bind(tag=TAG).warning("设备未启用MCP功能")
        elif not hasattr(conn, 'mcp_client') or not conn.mcp_client:
            logger.bind(tag=TAG).warning("设备MCP客户端未初始化")
        else:
            # 使用sanitized后的工具名 (self.light.warning -> self_light_warning)
            tool_name = "self_light_warning"
            
            if conn.mcp_client.has_tool(tool_name):
                # 导入MCP调用函数
                from core.providers.tools.device_mcp import call_mcp_tool
                import asyncio
                
                args = {
                    "color": color,
                    "mode": "blink",
                    "duration": duration
                }
                
                # 创建异步任务调用MCP工具
                async def call_light_warning():
                    try:
                        result = await call_mcp_tool(
                            conn, conn.mcp_client, 
                            tool_name, args, timeout=10
                        )
                        logger.bind(tag=TAG).info(f"MCP工具调用成功: {result}")
                        return True
                    except Exception as e:
                        logger.bind(tag=TAG).error(f"MCP工具调用失败: {e}")
                        return False
                
                # 提交异步任务
                if hasattr(conn, 'loop') and conn.loop and conn.loop.is_running():
                    future = asyncio.run_coroutine_threadsafe(
                        call_light_warning(), conn.loop
                    )
                    # 不等待结果，让灯光控制异步执行
                    mcp_success = True
                    logger.bind(tag=TAG).info("已提交MCP工具调用任务")
            else:
                logger.bind(tag=TAG).warning(
                    f"设备不支持{tool_name}工具，可用工具: "
                    f"{list(conn.mcp_client.tools.keys()) if conn.mcp_client.tools else '无'}"
                )
                
    except Exception as e:
        logger.bind(tag=TAG).error(f"调用MCP工具失败: {e}")
    
    # ==================== 返回结果让LLM播报 ====================
    if mcp_success:
        result = (
            f"已成功触发{level_cn}级别告警，设备灯光正在{color}色闪烁，"
            f"将持续{duration/1000}秒。请播报告警内容：{message}"
        )
    else:
        result = (
            f"告警触发完成（灯光控制未生效，可能设备不支持）。"
            f"请播报告警内容：{message}"
        )
    
    return ActionResponse(Action.REQLLM, result, None)
