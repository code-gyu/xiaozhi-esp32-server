"""
生产情况查询插件 - 查询炼钢生产计划和执行情况

使用场景:
- 用户说"查看当前生产情况怎么样"、"生产进度如何"等
- 调用业务系统API获取生产数据并播报

工作流程:
1. LLM识别到生产查询意图，调用此函数
2. 调用业务系统API获取TPSSM_PLAN数据
3. 解析数据并返回给LLM润色后播报

作者: AI Assistant
日期: 2025-12-17
"""

import requests
import json
import uuid
from datetime import datetime
from config.logger import setup_logging
from plugins_func.register import register_function, ToolType, ActionResponse, Action

TAG = __name__
logger = setup_logging()

# ==================== 业务API默认配置 ====================
# api_url 可以在智控台中配置覆盖
DEFAULT_API_URL = "http://10.80.248.60:10003/BGS5M/api/CallService/pssm11_inq"
PRODUCTION_API_TIMEOUT = 10  # 秒

# ==================== 函数描述 (供LLM理解) ====================
GET_PRODUCTION_STATUS_FUNCTION_DESC = {
    "type": "function",
    "function": {
        "name": "get_production_status",
        "description": (
            "查询当前炼钢生产情况、生产计划执行进度。\n"
            "使用场景：\n"
            "- 用户说\"查看当前生产情况\"、\"今天生产进度怎么样\"、\"炼钢计划执行情况\"等\n"
            "- 需要了解生产计划、产量、进度等信息时"
        )
        
    },
}


def _generate_signature():
    """生成API签名"""
    return f"202512261442:KE2210:IPLAT4CWEB:IPLAT4C:302c0214461d93c844eabebd7f38a9bd727486e7959585cc02142d72078194156ddc1c42676ada4610fc9929dc2c"


def _call_production_api(api_url: str):
    """
    调用生产情况API
    
    Args:
        api_url: 业务系统API地址
    
    Returns:
        dict: API返回的数据，失败返回None
    """
    request_uuid = str(uuid.uuid4())
    
    headers = {
        "Accept": "application/json, text/plain, */*",
        "Content-Type": "application/json;charset=UTF-8",
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36",
        "signature": _generate_signature(),
        "uuid": request_uuid,
    }
    
    payload = {
        "serviceId": "",
        "__version__": "2.0",
        "__sys__": {
            "descName": "",
            "msg": "",
            "msgKey": "",
            "name": "",
            "status": "0",
            "traceId": ""
        },
        "__context__": {
            "company_code": "ALL",
            "company_name": "默认账套",
            "fore_ip": "",
            "fore_mac": "",
            "fore_machine": "",
            "formname": "PSSMS511",
            "userid": "KE2210",
            "username": "秦兆繁",
            "culture": "zh_Hans",
            "uuid": request_uuid
        },
        "__blocks__": {
            "block1": {
                "meta": {
                    "columns": [
                        {"pos": 0, "name": "main_backlog_code", "type": "C", "descName": ""}
                    ]
                },
                "rows": [["A"]],
                "attr": {}
            }
        }
    }
    
    try:
        response = requests.post(
            api_url,
            headers=headers,
            json=payload,
            timeout=PRODUCTION_API_TIMEOUT,
            verify=False  # 跳过SSL验证
        )
        response.raise_for_status()
        return response.json()
    except requests.exceptions.Timeout:
        logger.bind(tag=TAG).error("调用生产API超时")
        return None
    except requests.exceptions.RequestException as e:
        logger.bind(tag=TAG).error(f"调用生产API失败: {e}")
        return None
    except json.JSONDecodeError as e:
        logger.bind(tag=TAG).error(f"解析API响应失败: {e}")
        return None


def _parse_production_data(api_response):
    """
    解析API返回的生产数据，生成调度计划总结
    
    围绕以下字段进行总结：
    - CC_MACH_NO: 铸机号
    - PONO: 计划编号
    - HEAT_NO: 钢号
    - PONO_STATUS: 状态
    - ST_NO: 出钢记号
    
    Args:
        api_response: API返回的JSON数据
        
    Returns:
        str: 格式化的生产情况总结
    """
    if not api_response:
        return "无法获取生产数据"
    
    try:
        blocks = api_response.get("__blocks__", {})
        tpssm_plan = blocks.get("TPSSM_PLAN", {})
        
        if not tpssm_plan:
            # 尝试其他可能的数据位置
            for key, value in blocks.items():
                if isinstance(value, dict) and "rows" in value:
                    tpssm_plan = value
                    break
        
        if not tpssm_plan:
            return "未找到生产计划数据"
        
        # 获取列定义和数据行
        meta = tpssm_plan.get("meta", {})
        columns = meta.get("columns", [])
        rows = tpssm_plan.get("rows", [])
        
        if not rows:
            return "当前没有生产计划数据"
        
        # 构建列名到索引的映射
        col_index = {}
        for idx, col in enumerate(columns):
            col_name = col.get("name", "")
            if col_name:
                col_index[col_name] = idx
        
        # 关键字段
        KEY_FIELDS = ["CC_MACH_NO", "PONO", "HEAT_NO", "PONO_STATUS", "ST_NO"]
        
        # 按铸机号分组统计
        machine_data = {}  # {铸机号: [炉次列表]}
        status_count = {}  # {状态: 数量}
        total_heats = 0
        
        for row in rows:
            # 提取关键字段值
            cc_mach_no = row[col_index.get("CC_MACH_NO", -1)] if col_index.get("CC_MACH_NO", -1) >= 0 and col_index.get("CC_MACH_NO", -1) < len(row) else ""
            pono = row[col_index.get("PONO", -1)] if col_index.get("PONO", -1) >= 0 and col_index.get("PONO", -1) < len(row) else ""
            heat_no = row[col_index.get("HEAT_NO", -1)] if col_index.get("HEAT_NO", -1) >= 0 and col_index.get("HEAT_NO", -1) < len(row) else ""
            pono_status = row[col_index.get("PONO_STATUS", -1)] if col_index.get("PONO_STATUS", -1) >= 0 and col_index.get("PONO_STATUS", -1) < len(row) else ""
            st_no = row[col_index.get("ST_NO", -1)] if col_index.get("ST_NO", -1) >= 0 and col_index.get("ST_NO", -1) < len(row) else ""
            
            # 跳过空行
            if not cc_mach_no and not heat_no:
                continue
            
            total_heats += 1
            
            # 按铸机分组
            machine_key = str(cc_mach_no) if cc_mach_no else "未分配"
            if machine_key not in machine_data:
                machine_data[machine_key] = []
            machine_data[machine_key].append({
                "pono": pono,
                "heat_no": heat_no,
                "status": pono_status,
                "st_no": st_no
            })
            
            # 状态统计
            status_key = str(pono_status) if pono_status else "未知"
            status_count[status_key] = status_count.get(status_key, 0) + 1
        
        # 生成总结
        summary_parts = []
        
        # 总体概况
        summary_parts.append(f"当前共有{total_heats}炉调度计划")
        
        # 铸机分布
        if machine_data:
            machine_summary = []
            for machine, heats in sorted(machine_data.items()):
                machine_summary.append(f"{machine}号铸机{len(heats)}炉")
            summary_parts.append("，".join(machine_summary))
        
        # 状态分布
        if status_count:
            status_summary = []
            for status, count in status_count.items():
                status_summary.append(f"{status}{count}炉")
            summary_parts.append("状态分布：" + "，".join(status_summary))
        
        # 最近几炉详情（取前3炉）
        recent_heats = []
        for row in rows[:3]:
            heat_no = row[col_index.get("HEAT_NO", -1)] if col_index.get("HEAT_NO", -1) >= 0 and col_index.get("HEAT_NO", -1) < len(row) else ""
            pono_status = row[col_index.get("PONO_STATUS", -1)] if col_index.get("PONO_STATUS", -1) >= 0 and col_index.get("PONO_STATUS", -1) < len(row) else ""
            cc_mach_no = row[col_index.get("CC_MACH_NO", -1)] if col_index.get("CC_MACH_NO", -1) >= 0 and col_index.get("CC_MACH_NO", -1) < len(row) else ""
            if heat_no:
                recent_heats.append(f"钢号{heat_no}在{cc_mach_no}号机状态{pono_status}")
        
        if recent_heats:
            summary_parts.append("最近计划：" + "；".join(recent_heats))
        
        return "。".join(summary_parts)
            
    except Exception as e:
        logger.bind(tag=TAG).error(f"解析生产数据失败: {e}")
        return f"数据解析异常: {str(e)}"


@register_function("get_production_status", GET_PRODUCTION_STATUS_FUNCTION_DESC, ToolType.SYSTEM_CTL)
def get_production_status(conn):
    """
    查询生产情况
    
    此函数调用业务系统API获取生产数据，解析后返回给LLM进行润色播报。
    
    Args:
        conn: 连接对象 (ConnectionHandler实例)
    
    Returns:
        ActionResponse: 返回REQLLM动作，让LLM基于数据生成语音回复
    """
    logger.bind(tag=TAG).info(f"查询生产情况")
    
    # ==================== 从智控台配置读取参数 ====================
    # 配置路径: conn.config["plugins"]["get_production_status"]
    plugin_config = conn.config.get("plugins", {}).get("get_production_status", {})
    
    # 只读取 api_url
    api_url = plugin_config.get("api_url", DEFAULT_API_URL)
    
    logger.bind(tag=TAG).debug(f"使用配置: api_url={api_url}")
    
    # 调用业务API
    api_response = _call_production_api(api_url)
    
    if not api_response:
        return ActionResponse(
            Action.RESPONSE, 
            None,
            "抱歉，无法连接到生产系统，请稍后再试。"
        )
    
    # 检查API返回状态
    sys_info = api_response.get("__sys__", {})
    if sys_info.get("status") != "0":
        error_msg = sys_info.get("msg", "未知错误")
        logger.bind(tag=TAG).warning(f"API返回错误: {error_msg}")
        return ActionResponse(
            Action.RESPONSE,
            None,
            f"查询生产数据时出现问题：{error_msg}"
        )
    
    # 解析生产数据
    production_info = _parse_production_data(api_response)
    
    # 构造提示让LLM润色
    result = (
        f"以下是当前炼钢调度的生产情况数据，请用自然、简洁的语言向用户播报：\n"
        f"{production_info}"
    )
    
    logger.bind(tag=TAG).info(f"生产数据查询成功: {production_info}...")
    
    return ActionResponse(Action.REQLLM, result, None)
