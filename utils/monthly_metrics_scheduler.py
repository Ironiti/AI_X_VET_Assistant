"""
Scheduler для автоматической отправки метрик в предпоследний день месяца
"""
import asyncio
import logging
from datetime import datetime, timedelta
from calendar import monthrange
import os

from src.database.feature_usage import FEATURE_USAGE_COLUMNS, FeatureUsageTracker
from utils.metrics_exporter import MetricsExporter
from utils.email_sender import send_monthly_metrics_email
from utils.monthly_metrics_config import merge_monthly_metrics_recipients
from utils.monthly_metrics_delivery import build_operations_workbook, split_metrics_recipients
from src.database.db_init import db

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

MONTH_NAMES_RU = {
    1: "Январь", 2: "Февраль", 3: "Март", 4: "Апрель",
    5: "Май", 6: "Июнь", 7: "Июль", 8: "Август",
    9: "Сентябрь", 10: "Октябрь", 11: "Ноябрь", 12: "Декабрь"
}
DEFAULT_METRICS_SOURCE_NAME = "Telegram"
OPERATIONS_REPORT_RECIPIENT = "operations@ai-agentix.by"


def monthly_report_day(year: int, month: int) -> int:
    return monthrange(year, month)[1] - 1


class MonthlyMetricsScheduler:
    """
    Планировщик для автоматической отправки метрик в предпоследний день месяца
    """
    
    def __init__(self):
        self.is_running = False
        self.task = None
        self.metrics_email = merge_monthly_metrics_recipients(
            os.getenv('METRICS_EMAIL') or os.getenv('EMAIL_TO')
        )
        self.metrics_source_name = os.getenv(
            'METRICS_SOURCE_NAME', DEFAULT_METRICS_SOURCE_NAME
        )
        
    async def check_and_send_metrics(self):
        """
        Проверяет, является ли сегодня предпоследним днем месяца,
        и если да - отправляет метрики на email
        """
        try:
            now = datetime.now()
            current_day = now.day
            current_month = now.month
            current_year = now.year

            # Отчет отправляется в 23:55 предпоследнего дня месяца.
            report_day = monthly_report_day(current_year, current_month)
            if current_day == report_day:
                logger.info(
                    "[MONTHLY METRICS] Today is the report day: "
                    f"{current_day}/{current_month}/{current_year}"
                )
                
                # Отчет строится по данным с начала месяца до дня отправки.
                days_in_month = current_day
                
                # Формируем название месяца для отчета
                month_name = f"{MONTH_NAMES_RU[current_month]} {current_year}"
                
                logger.info(f"[MONTHLY METRICS] Generating metrics report for {days_in_month} days ({month_name})...")
                
                if not await self._deliver_report(days_in_month, month_name):
                    return False
                
                logger.info("[MONTHLY METRICS] Email report sent successfully")
                logger.info(f"[MONTHLY METRICS] Monthly cycle complete. Data preserved for annual metrics.")
                return True
            else:
                days_until_report = report_day - current_day
                logger.debug(
                    f"[MONTHLY METRICS] Not the report day. "
                    f"{days_until_report} days until scheduled send"
                )
                return False
                
        except Exception as e:
            logger.error(f"[MONTHLY METRICS] Error in check_and_send_metrics: {e}")
            import traceback
            traceback.print_exc()
            return False
    
    async def _deliver_report(self, days: int, month_name: str) -> bool:
        full_recipients, operations_recipients = split_metrics_recipients(
            self.metrics_email, OPERATIONS_REPORT_RECIPIENT
        )
        if not (full_recipients or operations_recipients):
            logger.error("[MONTHLY METRICS] No report recipients configured")
            return False

        delivered = True
        for recipients, operations_only in (
            (full_recipients, False),
            (operations_recipients, True),
        ):
            if not recipients:
                continue
            label = "operations" if operations_only else "full"
            try:
                if operations_only:
                    daily_usage = await FeatureUsageTracker(db.db_path).get_daily(days=days)
                    excel_data = build_operations_workbook(daily_usage, FEATURE_USAGE_COLUMNS)
                else:
                    excel_data = await MetricsExporter(db).export_comprehensive_metrics(days=days)
                if not excel_data:
                    logger.error("[MONTHLY METRICS] Failed to generate %s Excel report", label)
                    delivered = False
                    continue
                if not await send_monthly_metrics_email(
                    excel_data=excel_data,
                    month_name=f"{month_name} [{self.metrics_source_name}]",
                    metrics_recipient=recipients,
                    operations_only=operations_only,
                ):
                    logger.error("[MONTHLY METRICS] Failed to send %s email report", label)
                    delivered = False
                else:
                    logger.info("[MONTHLY METRICS] %s email report sent successfully", label)
            except Exception:
                logger.exception("[MONTHLY METRICS] Failed to deliver %s report", label)
                delivered = False
        return delivered

    async def run_daily_check(self):
        """
        Запускает ежедневную проверку в 23:55.
        """
        logger.info("[MONTHLY METRICS SCHEDULER] Starting daily check loop...")
        
        while self.is_running:
            try:
                now = datetime.now()
                
                # Следующая проверка — в 23:55 по локальному времени сервера.
                next_check_time = now.replace(hour=23, minute=55, second=0, microsecond=0)
                
                if now >= next_check_time:
                    # Если 23:55 уже прошло, планируем на завтра.
                    next_check_time += timedelta(days=1)
                
                # Вычисляем время ожидания до следующей проверки
                wait_seconds = (next_check_time - now).total_seconds()
                
                logger.info(f"[MONTHLY METRICS SCHEDULER] Next check at: {next_check_time.strftime('%d.%m.%Y %H:%M')}")
                logger.info(f"[MONTHLY METRICS SCHEDULER] Waiting {wait_seconds / 3600:.1f} hours...")
                
                # Ждем до следующей проверки
                await asyncio.sleep(wait_seconds)
                
                # Выполняем проверку
                if self.is_running:  # Проверяем, что не было остановки во время ожидания
                    logger.info("[MONTHLY METRICS SCHEDULER] Running scheduled check...")
                    await self.check_and_send_metrics()
                    
            except asyncio.CancelledError:
                logger.info("[MONTHLY METRICS SCHEDULER] Task cancelled, stopping...")
                break
            except Exception as e:
                logger.error(f"[MONTHLY METRICS SCHEDULER] Error in run_daily_check: {e}")
                import traceback
                traceback.print_exc()
                # Ждем час перед повторной попыткой в случае ошибки
                await asyncio.sleep(3600)
    
    async def start(self):
        """Запускает scheduler"""
        if self.is_running:
            logger.warning("[MONTHLY METRICS SCHEDULER] Already running")
            return
        
        if not self.metrics_email:
            logger.error("[MONTHLY METRICS SCHEDULER] METRICS_EMAIL not configured in .env")
            return
        
        logger.info(f"[MONTHLY METRICS SCHEDULER] Starting scheduler (email: {self.metrics_email})")
        self.is_running = True
        self.task = asyncio.create_task(self.run_daily_check())
        logger.info("[MONTHLY METRICS SCHEDULER] Scheduler started successfully")
    
    async def stop(self):
        """Останавливает scheduler"""
        if not self.is_running:
            return
        
        logger.info("[MONTHLY METRICS SCHEDULER] Stopping scheduler...")
        self.is_running = False
        
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
        
        logger.info("[MONTHLY METRICS SCHEDULER] Scheduler stopped")
    
    async def force_send_now(self):
        """
        Принудительная отправка метрик прямо сейчас (для тестирования)
        Отправляет метрики за текущий месяц БЕЗ очистки данных
        """
        try:
            now = datetime.now()
            current_month = now.month
            current_year = now.year
            current_day = now.day
            
            month_name = f"{MONTH_NAMES_RU[current_month]} {current_year} (тестовая отправка)"
            
            logger.info(f"[MONTHLY METRICS] FORCE SEND: Generating report for current period ({current_day} days)...")
            
            if await self._deliver_report(current_day, month_name):
                logger.info("[MONTHLY METRICS] FORCE SEND: Email sent successfully (data NOT cleared)")
                return True
            else:
                logger.error("[MONTHLY METRICS] FORCE SEND: Failed to send email")
                return False
                
        except Exception as e:
            logger.error(f"[MONTHLY METRICS] Error in force_send_now: {e}")
            import traceback
            traceback.print_exc()
            return False


# Глобальный экземпляр scheduler
monthly_scheduler = MonthlyMetricsScheduler()
