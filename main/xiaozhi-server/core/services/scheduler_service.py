"""
定时任务调度服务

基于 APScheduler 实现提醒任务的调度和触发
支持一次性、周期性和 Cron 表达式触发

作者: AI Assistant
日期: 2025-01-19
"""

import uuid
import asyncio
import aiohttp
from datetime import datetime, timedelta
from typing import Optional, Dict, Any, Callable
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.jobstores.memory import MemoryJobStore
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger
from apscheduler.triggers.cron import CronTrigger
from config.logger import setup_logging
from core.services.reminder_store import get_reminder_store

TAG = __name__
logger = setup_logging()


class SchedulerService:
    """定时任务调度服务"""
    
    _instance = None
    
    def __new__(cls, *args, **kwargs):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance
    
    def __init__(self, websocket_server=None, db_path: str = None):
        if self._initialized:
            if websocket_server:
                self.websocket_server = websocket_server
            return
        
        self.websocket_server = websocket_server
        self.db_path = db_path or "data/reminders.db"
        self.store = get_reminder_store(self.db_path)
        
        jobstores = {
            'default': MemoryJobStore()
        }
        
        self.scheduler = AsyncIOScheduler(
            jobstores=jobstores,
            timezone='Asia/Shanghai'
        )
        
        self._initialized = True
        logger.bind(tag=TAG).info("调度服务初始化完成")
    
    async def start(self):
        """启动调度服务"""
        if not self.scheduler.running:
            self.scheduler.start()
            logger.bind(tag=TAG).info("调度服务已启动")
            
            # 加载已有的活跃提醒任务
            await self._load_active_reminders()
    
    async def stop(self):
        """停止调度服务"""
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)
            logger.bind(tag=TAG).info("调度服务已停止")
    
    async def _load_active_reminders(self):
        """加载数据库中的活跃提醒任务"""
        try:
            active_reminders = self.store.get_active_reminders()
            loaded_count = 0
            
            for reminder in active_reminders:
                try:
                    await self._schedule_reminder_job(reminder)
                    loaded_count += 1
                except Exception as e:
                    logger.bind(tag=TAG).error(
                        f"加载提醒任务失败: id={reminder['id']}, error={e}"
                    )
            
            logger.bind(tag=TAG).info(f"已加载 {loaded_count} 个活跃提醒任务")
        except Exception as e:
            logger.bind(tag=TAG).error(f"加载活跃提醒失败: {e}")
    
    async def _schedule_reminder_job(self, reminder: Dict) -> str:
        """根据提醒配置创建调度任务"""
        reminder_id = reminder['id']
        device_id = reminder['device_id']
        reminder_type = reminder['reminder_type']
        message = reminder['message']
        metadata = reminder.get('metadata')
        
        if metadata and isinstance(metadata, str):
            import json
            metadata = json.loads(metadata)
        
        api_url = metadata.get('api_url') if metadata else None
        job_id = f"reminder_{reminder_id}"
        
        # 根据类型创建不同的触发器
        trigger = None
        
        if reminder_type == 'once':
            trigger_time = reminder.get('trigger_time')
            if trigger_time:
                trigger_dt = datetime.fromisoformat(trigger_time)
                if trigger_dt > datetime.now():
                    trigger = DateTrigger(run_date=trigger_dt)
                else:
                    # 时间已过，标记为完成
                    self.store.update_reminder_status(reminder_id, 'completed')
                    return None
        
        elif reminder_type == 'interval':
            interval_seconds = reminder.get('interval_seconds', 3600)
            trigger = IntervalTrigger(seconds=interval_seconds)
        
        elif reminder_type == 'cron':
            cron_expr = reminder.get('cron_expression')
            if cron_expr:
                parts = cron_expr.split()
                if len(parts) >= 5:
                    trigger = CronTrigger(
                        minute=parts[0],
                        hour=parts[1],
                        day=parts[2],
                        month=parts[3],
                        day_of_week=parts[4]
                    )
        
        if trigger is None:
            logger.bind(tag=TAG).warning(f"无法创建触发器: reminder_id={reminder_id}")
            return None
        
        # 添加调度任务
        self.scheduler.add_job(
            self._trigger_reminder,
            trigger=trigger,
            id=job_id,
            args=[device_id, message, reminder_id, api_url],
            replace_existing=True,
            misfire_grace_time=60
        )
        
        logger.bind(tag=TAG).debug(f"调度任务已创建: job_id={job_id}")
        return job_id
    
    async def add_delay_reminder(
        self,
        device_id: str,
        message: str,
        delay_minutes: int,
        api_url: str = None
    ) -> int:
        """添加延时提醒"""
        trigger_time = datetime.now() + timedelta(minutes=delay_minutes)
        
        metadata = {'api_url': api_url} if api_url else None
        
        reminder_id = self.store.add_reminder(
            device_id=device_id,
            reminder_type='once',
            message=message,
            trigger_time=trigger_time.isoformat(),
            metadata=metadata
        )
        
        job_id = f"reminder_{reminder_id}"
        
        self.scheduler.add_job(
            self._trigger_reminder,
            trigger=DateTrigger(run_date=trigger_time),
            id=job_id,
            args=[device_id, message, reminder_id, api_url],
            replace_existing=True
        )
        
        # 更新 job_id
        self.store._get_connection().execute(
            "UPDATE reminders SET job_id = ? WHERE id = ?",
            (job_id, reminder_id)
        )
        
        logger.bind(tag=TAG).info(
            f"添加延时提醒: id={reminder_id}, delay={delay_minutes}分钟"
        )
        return reminder_id
    
    async def add_fixed_time_reminder(
        self,
        device_id: str,
        message: str,
        fixed_time: str,
        api_url: str = None
    ) -> int:
        """添加定时提醒"""
        # 解析时间
        try:
            if 'T' in fixed_time or '-' in fixed_time:
                trigger_dt = datetime.fromisoformat(fixed_time)
            else:
                # 假设是 HH:MM 格式，使用今天的日期
                today = datetime.now().date()
                time_parts = fixed_time.split(':')
                trigger_dt = datetime.combine(
                    today,
                    datetime.strptime(fixed_time, '%H:%M').time()
                )
                # 如果时间已过，设为明天
                if trigger_dt < datetime.now():
                    trigger_dt += timedelta(days=1)
        except Exception as e:
            logger.bind(tag=TAG).error(f"解析时间失败: {fixed_time}, error={e}")
            raise ValueError(f"无效的时间格式: {fixed_time}")
        
        metadata = {'api_url': api_url} if api_url else None
        
        reminder_id = self.store.add_reminder(
            device_id=device_id,
            reminder_type='once',
            message=message,
            trigger_time=trigger_dt.isoformat(),
            metadata=metadata
        )
        
        job_id = f"reminder_{reminder_id}"
        
        self.scheduler.add_job(
            self._trigger_reminder,
            trigger=DateTrigger(run_date=trigger_dt),
            id=job_id,
            args=[device_id, message, reminder_id, api_url],
            replace_existing=True
        )
        
        logger.bind(tag=TAG).info(
            f"添加定时提醒: id={reminder_id}, time={trigger_dt}"
        )
        return reminder_id
    
    async def add_interval_reminder(
        self,
        device_id: str,
        message: str,
        interval_minutes: int,
        api_url: str = None
    ) -> int:
        """添加周期提醒"""
        interval_seconds = interval_minutes * 60
        metadata = {'api_url': api_url} if api_url else None
        
        reminder_id = self.store.add_reminder(
            device_id=device_id,
            reminder_type='interval',
            message=message,
            interval_seconds=interval_seconds,
            metadata=metadata
        )
        
        job_id = f"reminder_{reminder_id}"
        
        self.scheduler.add_job(
            self._trigger_reminder,
            trigger=IntervalTrigger(seconds=interval_seconds),
            id=job_id,
            args=[device_id, message, reminder_id, api_url],
            replace_existing=True
        )
        
        logger.bind(tag=TAG).info(
            f"添加周期提醒: id={reminder_id}, interval={interval_minutes}分钟"
        )
        return reminder_id
    
    async def cancel_reminder(self, reminder_id: int) -> bool:
        """取消提醒"""
        job_id = f"reminder_{reminder_id}"
        
        try:
            self.scheduler.remove_job(job_id)
        except Exception:
            pass
        
        self.store.cancel_reminder(reminder_id)
        logger.bind(tag=TAG).info(f"取消提醒: id={reminder_id}")
        return True
    
    async def _trigger_reminder(
        self,
        device_id: str,
        message: str,
        reminder_id: int,
        api_url: str = None
    ):
        """触发提醒 - 向设备播报"""
        logger.bind(tag=TAG).info(f"触发提醒: id={reminder_id}, device={device_id}")
        
        # 如果配置了 API，先获取数据
        if api_url:
            try:
                api_data = await self._fetch_api_data(api_url)
                if api_data:
                    message = f"{message}。当前状态：{api_data}"
            except Exception as e:
                logger.bind(tag=TAG).error(f"获取API数据失败: {e}")
        
        # 查找设备连接
        conn = None
        if self.websocket_server:
            conn = self.websocket_server.connections.get(device_id)
        
        if conn:
            # 设备在线，直接播报
            await self._speak_to_device(conn, message)
        else:
            # 设备离线，跳过播报（过期了就过期了）
            logger.bind(tag=TAG).warning(f"设备离线，跳过提醒播报: device={device_id}")
        
        # 更新提醒状态
        reminder = self.store.get_reminder(reminder_id)
        if reminder and reminder['reminder_type'] == 'once':
            self.store.update_reminder_status(reminder_id, 'completed')
        else:
            self.store.update_reminder_last_run(reminder_id)
    
    async def _speak_to_device(self, conn, text: str):
        """向设备主动播报语音"""
        try:
            import uuid as uuid_module
            from core.handle.sendAudioHandle import send_stt_message
            from core.providers.tts.dto.dto import TTSMessageDTO, SentenceType, ContentType
            
            # 发送 STT 消息
            await send_stt_message(conn, f"提醒: {text}")
            
            # 生成唯一会话ID
            conn.sentence_id = str(uuid_module.uuid4().hex)
            
            # 通过 TTS 队列播报
            conn.tts.tts_text_queue.put(TTSMessageDTO(
                sentence_id=conn.sentence_id,
                sentence_type=SentenceType.FIRST,
                content_type=ContentType.ACTION,
            ))
            conn.tts.tts_text_queue.put(TTSMessageDTO(
                sentence_id=conn.sentence_id,
                sentence_type=SentenceType.MIDDLE,
                content_type=ContentType.TEXT,
                content_detail=text,
            ))
            conn.tts.tts_text_queue.put(TTSMessageDTO(
                sentence_id=conn.sentence_id,
                sentence_type=SentenceType.LAST,
                content_type=ContentType.TEXT,
            ))
            
            logger.bind(tag=TAG).info(f"已向设备播报: {text[:50]}...")
        except Exception as e:
            logger.bind(tag=TAG).error(f"播报失败: {e}")
    
    async def _fetch_api_data(self, api_url: str) -> Optional[str]:
        """获取第三方 API 数据"""
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(api_url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        # 简单提取关键信息
                        if isinstance(data, dict):
                            if 'status' in data:
                                return str(data['status'])
                            elif 'data' in data:
                                return str(data['data'])[:100]
                        return str(data)[:100]
        except Exception as e:
            logger.bind(tag=TAG).error(f"API请求失败: {api_url}, error={e}")
        return None


# 全局单例获取函数
_scheduler_instance = None

def get_scheduler_service(websocket_server=None, db_path: str = None) -> SchedulerService:
    """获取调度服务单例"""
    global _scheduler_instance
    if _scheduler_instance is None:
        _scheduler_instance = SchedulerService(websocket_server, db_path)
    elif websocket_server:
        _scheduler_instance.websocket_server = websocket_server
    return _scheduler_instance
