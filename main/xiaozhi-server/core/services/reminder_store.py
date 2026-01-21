"""
提醒数据持久化存储模块

使用 SQLite 存储提醒任务和生产记录
支持 WAL 模式以提高并发性能

作者: AI Assistant
日期: 2025-01-19
"""

import os
import json
import sqlite3
import threading
from datetime import datetime
from typing import List, Dict, Any, Optional
from config.logger import setup_logging

TAG = __name__
logger = setup_logging()


class ReminderStore:
    """提醒数据存储类 - SQLite 实现"""
    
    _instance = None
    _lock = threading.Lock()
    
    def __new__(cls, db_path: str = None):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance
    
    def __init__(self, db_path: str = None):
        if self._initialized:
            return
        
        if db_path is None:
            db_path = "data/reminders.db"
        
        self.db_path = db_path
        self._ensure_db_dir()
        self._init_db()
        self._initialized = True
        logger.bind(tag=TAG).info(f"提醒存储初始化完成: {db_path}")
    
    def _ensure_db_dir(self):
        """确保数据库目录存在"""
        db_dir = os.path.dirname(self.db_path)
        if db_dir and not os.path.exists(db_dir):
            os.makedirs(db_dir, exist_ok=True)
    
    def _get_connection(self) -> sqlite3.Connection:
        """获取数据库连接"""
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        return conn
    
    def _init_db(self):
        """初始化数据库表结构"""
        conn = self._get_connection()
        try:
            cursor = conn.cursor()
            
            # 提醒/闹钟表
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS reminders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    device_id TEXT NOT NULL,
                    reminder_type TEXT NOT NULL,
                    trigger_time TEXT,
                    interval_seconds INTEGER,
                    cron_expression TEXT,
                    message TEXT NOT NULL,
                    status TEXT DEFAULT 'active',
                    created_at TEXT NOT NULL,
                    next_run_at TEXT,
                    last_run_at TEXT,
                    metadata TEXT,
                    job_id TEXT
                )
            """)
            
            # 创建索引
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_reminders_device_id 
                ON reminders(device_id)
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_reminders_status 
                ON reminders(status)
            """)
            
            # 生产记录表
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS production_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    device_id TEXT NOT NULL,
                    log_type TEXT NOT NULL,
                    content TEXT NOT NULL,
                    recorded_at TEXT NOT NULL,
                    speaker TEXT,
                    metadata TEXT
                )
            """)
            
            # 创建索引
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_production_logs_device_id 
                ON production_logs(device_id)
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_production_logs_recorded_at 
                ON production_logs(recorded_at)
            """)
            
            conn.commit()
            logger.bind(tag=TAG).debug("数据库表初始化完成")
        finally:
            conn.close()
    
    # ==================== 提醒操作 ====================
    
    def add_reminder(
        self,
        device_id: str,
        reminder_type: str,
        message: str,
        trigger_time: str = None,
        interval_seconds: int = None,
        cron_expression: str = None,
        metadata: Dict = None,
        job_id: str = None
    ) -> int:
        """添加提醒任务"""
        conn = self._get_connection()
        try:
            cursor = conn.cursor()
            now = datetime.now().isoformat()
            
            cursor.execute("""
                INSERT INTO reminders 
                (device_id, reminder_type, trigger_time, interval_seconds, 
                 cron_expression, message, status, created_at, next_run_at, metadata, job_id)
                VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?)
            """, (
                device_id, reminder_type, trigger_time, interval_seconds,
                cron_expression, message, now, trigger_time,
                json.dumps(metadata) if metadata else None, job_id
            ))
            
            conn.commit()
            reminder_id = cursor.lastrowid
            logger.bind(tag=TAG).info(f"添加提醒: id={reminder_id}, device={device_id}, type={reminder_type}")
            return reminder_id
        finally:
            conn.close()
    
    def get_reminder(self, reminder_id: int) -> Optional[Dict]:
        """获取单个提醒"""
        conn = self._get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM reminders WHERE id = ?", (reminder_id,))
            row = cursor.fetchone()
            return dict(row) if row else None
        finally:
            conn.close()
    
    def get_active_reminders(self, device_id: str = None) -> List[Dict]:
        """获取活跃的提醒列表"""
        conn = self._get_connection()
        try:
            cursor = conn.cursor()
            if device_id:
                cursor.execute(
                    "SELECT * FROM reminders WHERE status = 'active' AND device_id = ?",
                    (device_id,)
                )
            else:
                cursor.execute("SELECT * FROM reminders WHERE status = 'active'")
            return [dict(row) for row in cursor.fetchall()]
        finally:
            conn.close()
    
    def update_reminder_status(self, reminder_id: int, status: str):
        """更新提醒状态"""
        conn = self._get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "UPDATE reminders SET status = ? WHERE id = ?",
                (status, reminder_id)
            )
            conn.commit()
            logger.bind(tag=TAG).debug(f"更新提醒状态: id={reminder_id}, status={status}")
        finally:
            conn.close()
    
    def update_reminder_last_run(self, reminder_id: int, next_run_at: str = None):
        """更新提醒最后运行时间"""
        conn = self._get_connection()
        try:
            cursor = conn.cursor()
            now = datetime.now().isoformat()
            cursor.execute(
                "UPDATE reminders SET last_run_at = ?, next_run_at = ? WHERE id = ?",
                (now, next_run_at, reminder_id)
            )
            conn.commit()
        finally:
            conn.close()
    
    def delete_reminder(self, reminder_id: int) -> bool:
        """删除提醒"""
        conn = self._get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM reminders WHERE id = ?", (reminder_id,))
            conn.commit()
            deleted = cursor.rowcount > 0
            if deleted:
                logger.bind(tag=TAG).info(f"删除提醒: id={reminder_id}")
            return deleted
        finally:
            conn.close()
    
    def cancel_reminder(self, reminder_id: int) -> bool:
        """取消提醒（软删除）"""
        self.update_reminder_status(reminder_id, 'cancelled')
        return True
    
    # ==================== 生产记录操作 ====================
    
    def add_production_log(
        self,
        device_id: str,
        log_type: str,
        content: str,
        speaker: str = None,
        metadata: Dict = None
    ) -> int:
        """添加生产记录"""
        conn = self._get_connection()
        try:
            cursor = conn.cursor()
            now = datetime.now().isoformat()
            
            cursor.execute("""
                INSERT INTO production_logs 
                (device_id, log_type, content, recorded_at, speaker, metadata)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                device_id, log_type, content, now, speaker,
                json.dumps(metadata) if metadata else None
            ))
            
            conn.commit()
            log_id = cursor.lastrowid
            logger.bind(tag=TAG).info(f"添加生产记录: id={log_id}, device={device_id}, type={log_type}")
            return log_id
        finally:
            conn.close()
    
    def get_production_logs(
        self,
        device_id: str = None,
        log_type: str = None,
        start_date: str = None,
        end_date: str = None,
        limit: int = 100
    ) -> List[Dict]:
        """查询生产记录"""
        conn = self._get_connection()
        try:
            cursor = conn.cursor()
            
            query = "SELECT * FROM production_logs WHERE 1=1"
            params = []
            
            if device_id:
                query += " AND device_id = ?"
                params.append(device_id)
            if log_type:
                query += " AND log_type = ?"
                params.append(log_type)
            if start_date:
                query += " AND recorded_at >= ?"
                params.append(start_date)
            if end_date:
                query += " AND recorded_at <= ?"
                params.append(end_date)
            
            query += " ORDER BY recorded_at DESC LIMIT ?"
            params.append(limit)
            
            cursor.execute(query, params)
            return [dict(row) for row in cursor.fetchall()]
        finally:
            conn.close()


# 全局单例获取函数
_store_instance = None

def get_reminder_store(db_path: str = None) -> ReminderStore:
    """获取提醒存储单例"""
    global _store_instance
    if _store_instance is None:
        _store_instance = ReminderStore(db_path)
    return _store_instance
