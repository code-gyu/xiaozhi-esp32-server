"""
业务系统Webhook接口 - 接收外部系统推送并转发到ESP32设备

功能说明:
1. 提供HTTP POST接口供外部业务系统调用
2. 根据device_id找到对应的WebSocket连接
3. 通过MCP协议控制设备LED灯光（使用项目标准API）

API接口:
POST /api/business/alert
{
    "device_id": "AA:BB:CC:DD:EE:FF",  // 设备MAC地址
    "message": "温度过高警告",           // 告警描述（用于日志）
    "level": "warning",                // 告警级别: info/warning/error
    "duration": 5000                   // 灯光持续时间(毫秒)
}

注意: 
- 设备需启用MCP功能 (features.mcp = true)
- 设备需注册 self.light.warning 工具

作者: AI Assistant
日期: 2025-12-16
"""

import json
from aiohttp import web
from core.api.base_handler import BaseHandler
from core.providers.tools.device_mcp import send_mcp_message

TAG = __name__

# 告警级别到颜色映射
LEVEL_COLOR_MAP = {
    "info": "blue",      # 蓝色 - 一般信息
    "warning": "yellow", # 黄色 - 警告  
    "error": "red",      # 红色 - 错误/危险
}


class BusinessWebhookHandler(BaseHandler):
    """
    业务系统Webhook处理器
    
    继承自BaseHandler，用于接收外部业务系统的告警请求，
    通过MCP协议转发到ESP32设备控制LED灯光。
    """
    
    def __init__(self, config: dict, websocket_server=None):
        """
        初始化Webhook处理器
        
        Args:
            config: 服务器配置
            websocket_server: WebSocket服务器实例，用于获取设备连接
        """
        super().__init__(config)
        self.websocket_server = websocket_server
    
    def set_websocket_server(self, websocket_server):
        """设置WebSocket服务器引用（延迟注入）"""
        self.websocket_server = websocket_server
    
    async def handle_alert(self, request: web.Request) -> web.Response:
        """
        处理告警请求
        
        接收业务系统的告警请求，通过MCP协议控制设备灯光
        
        请求格式:
        POST /api/business/alert
        Content-Type: application/json
        {
            "device_id": "AA:BB:CC:DD:EE:FF",
            "message": "告警描述",
            "level": "warning",
            "duration": 5000
        }
        
        响应格式:
        {
            "status": "ok" | "error",
            "message": "描述信息"
        }
        """
        response = None
        try:
            # ==================== 解析请求 ====================
            data = await request.json()
            device_id = data.get("device_id")
            message = data.get("message", "")
            level = data.get("level", "warning")
            duration = data.get("duration", 5000)
            
            self.logger.bind(tag=TAG).info(
                f"收到告警请求: device_id={device_id}, level={level}, message={message}"
            )
            
            # ==================== 参数校验 ====================
            if not device_id:
                response = web.json_response({
                    "status": "error",
                    "message": "缺少必需参数: device_id"
                }, status=400)
                return response
            
            # ==================== 查找设备连接 ====================
            if not self.websocket_server:
                response = web.json_response({
                    "status": "error",
                    "message": "WebSocket服务器未初始化"
                }, status=500)
                return response
            
            connection = self._find_connection_by_device_id(device_id)
            if not connection:
                response = web.json_response({
                    "status": "error",
                    "message": f"设备未连接: {device_id}"
                }, status=404)
                return response
            
            # ==================== 检查MCP功能支持 ====================
            # 参考 send_mcp_message 的检查逻辑
            if not hasattr(connection, 'features') or not connection.features:
                response = web.json_response({
                    "status": "error",
                    "message": "设备features未初始化"
                }, status=400)
                return response
                
            if not connection.features.get("mcp", False):
                response = web.json_response({
                    "status": "error",
                    "message": "设备不支持MCP功能，请在设备端启用 features.mcp"
                }, status=400)
                return response
            
            # ==================== 使用标准API发送MCP消息 ====================
            color = LEVEL_COLOR_MAP.get(level, "yellow")
            
            # 构造MCP payload（不包含外层type:mcp，由send_mcp_message处理）
            mcp_payload = {
                "jsonrpc": "2.0",
                "method": "tools/call",
                "params": {
                    "name": "self.light.warning",
                    "arguments": {
                        "color": color,
                        "mode": "blink",
                        "duration": duration
                    }
                },
                "id": 1  # 简单递增ID
            }
            
            # 使用项目标准API发送MCP消息
            await send_mcp_message(connection, mcp_payload)
            
            self.logger.bind(tag=TAG).info(
                f"MCP消息已发送: device={device_id}, color={color}, duration={duration}"
            )
            
            response = web.json_response({
                "status": "ok",
                "message": f"告警已发送到设备 {device_id}"
            })
            
        except json.JSONDecodeError:
            response = web.json_response({
                "status": "error",
                "message": "无效的JSON格式"
            }, status=400)
        except Exception as e:
            self.logger.bind(tag=TAG).error(f"处理告警请求失败: {e}")
            response = web.json_response({
                "status": "error",
                "message": f"内部错误: {str(e)}"
            }, status=500)
        finally:
            if response:
                self._add_cors_headers(response)
            return response
    
    def _find_connection_by_device_id(self, device_id: str):
        """
        根据设备ID查找WebSocket连接
        
        从WebSocketServer的connections字典中查找对应的ConnectionHandler。
        
        Args:
            device_id: 设备MAC地址
            
        Returns:
            ConnectionHandler实例，未找到返回None
        """
        if not self.websocket_server:
            self.logger.bind(tag=TAG).warning("WebSocket服务器未设置")
            return None
            
        connection = self.websocket_server.connections.get(device_id)
        
        if connection:
            self.logger.bind(tag=TAG).debug(f"找到设备连接: {device_id}")
            return connection
        
        online_devices = list(self.websocket_server.connections.keys())
        self.logger.bind(tag=TAG).warning(
            f"设备未连接: {device_id}. 当前在线设备: {online_devices}"
        )
        return None
    
    async def handle_options(self, request: web.Request) -> web.Response:
        """处理OPTIONS预检请求（CORS）"""
        response = web.Response(status=200)
        self._add_cors_headers(response)
        return response
    
    def _add_cors_headers(self, response):
        """添加CORS头信息"""
        response.headers["Access-Control-Allow-Origin"] = "*"
        response.headers["Access-Control-Allow-Methods"] = "POST, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type, Device-Id"
