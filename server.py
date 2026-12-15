# -*- coding: utf-8 -*-
"""
server.py - Google Cloud Run Serverless Webhook Cho Su Su Telegram Bot
=============================================================================
Triển khai trên Google Cloud Run:
- Tiếp nhận Webhook từ Telegram tại POST /webhook.
- Phản hồi HTTP 200 ngay lập tức (< 5ms) và xử lý AI ngầm.
- Hoàn toàn miễn phí trên Cloud Run Free Tier (2 triệu lượt gọi/tháng).
"""

import os
import sys
import json
import threading
from pathlib import Path
from typing import Dict, Any

from fastapi import FastAPI, Request, Response, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
import uvicorn

# Định vị thư mục
CURRENT_DIR = Path(__file__).resolve().parent
REPO_ROOT = CURRENT_DIR.parent.parent
ADDIN_DIR = REPO_ROOT / "addin"

if str(ADDIN_DIR) not in sys.path:
    sys.path.insert(0, str(ADDIN_DIR))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(CURRENT_DIR) not in sys.path:
    sys.path.insert(0, str(CURRENT_DIR))

try:
    from qshien.desktop_assistant.telegram_bot import SuSuTelegramBot, load_telegram_config
except ImportError:
    # Trường hợp chạy độc lập trong Docker container
    from telegram_bot import SuSuTelegramBot, load_telegram_config

try:
    from qshien.desktop_assistant.zalo_bot_engine import get_zalo_bot_engine
except ImportError:
    try:
        from zalo_bot_engine import get_zalo_bot_engine
    except ImportError:
        get_zalo_bot_engine = None

app = FastAPI(title="Su Su Telegram & Zalo Work Planner Cloud", version="2.0.0")

# Cho phép Chrome Extension nhúng trong Zalo Web (chat.zalo.me) gọi API Cloud an toàn
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)

# Khởi tạo Bot instance
bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
cfg = load_telegram_config()
if bot_token:
    cfg["bot_token"] = bot_token
bot = SuSuTelegramBot(cfg)


@app.on_event("startup")
def on_startup():
    """Tự động đăng ký danh mục lệnh Menu với Telegram API khi khởi động."""
    try:
        commands = [
            {"command": "start", "description": "🌸 Khởi động & Menu chính"},
            {"command": "kehoach", "description": "📋 Bảng Kế hoạch công việc (Zalo & VST)"},
            {"command": "digest", "description": "⚡ Báo cáo tiêu điểm 17h30 (Daily)"},
            {"command": "thammuu", "description": "📊 Bản tin Tham mưu GĐDA"},
            {"command": "duan", "description": "🏢 Hồ sơ dự án Vietstar (344 Tỷ)"},
            {"command": "14bai", "description": "🌟 14 bài học hôm nay (Lật thẻ)"},
            {"command": "tuvi", "description": "📈 Lịch vạn niên & Nhịp Tử Vi"},
            {"command": "tasks", "description": "📋 Danh sách G-Tasks VST"},
            {"command": "tk", "description": "🔍 Tra cứu 5.449 tình huống"},
            {"command": "claim", "description": "📄 Ghi nhanh Claim & EOT"},
            {"command": "risk", "description": "🚨 Ghi nhanh rủi ro hiện trường"},
            {"command": "help", "description": "❓ Hướng dẫn sử dụng"}
        ]
        import requests
        url = f"{bot.client.api_url}/setMyCommands"
        requests.post(url, json={"commands": commands}, timeout=5)
        print("[Startup] setMyCommands updated successfully.")

        # Tự động đồng bộ và bảo đảm Webhook nhận đủ cả callback_query
        try:
            wh_url = f"{bot.client.api_url}/setWebhook"
            wh_payload = {
                "url": "https://qshien-susu.onrender.com/webhook",
                "allowed_updates": ["message", "edited_message", "callback_query", "channel_post", "edited_channel_post"]
            }
            requests.post(wh_url, json=wh_payload, timeout=5)
            print("[Startup] Webhook verified with callback_query.")
        except Exception as ex_wh:
            print(f"[Startup setWebhook Error] {ex_wh}")

        # Tự động cấu hình Webhook với Zalo Bot Platform
        try:
            if get_zalo_bot_engine:
                z_eng = get_zalo_bot_engine()
                res_zwh = z_eng.client.set_webhook("https://qshien-susu.onrender.com/zalo_webhook", "qshien_zalo_secret_vst_2026")
                print(f"[Startup] Zalo Webhook registered: {res_zwh}", flush=True)
        except Exception as ex_z:
            print(f"[Startup Zalo Webhook Error] {ex_z}", flush=True)
    except Exception as e:
        print(f"[Startup setMyCommands Error] {e}")

    # Khởi động luồng chạy ngầm quét IMAP 24/7 trên Cloud (không phụ thuộc máy tính)
    def _cloud_imap_sync_worker():
        import time
        print("[Cloud IMAP Worker] Khởi động tiến trình ngầm giám sát hòm thư 24/7...", flush=True)
        time.sleep(15)
        loop_count = 0
        while True:
            loop_count += 1
            try:
                try:
                    from qshien.desktop_assistant.outlook_sync_engine import get_outlook_engine
                except ImportError:
                    from outlook_sync_engine import get_outlook_engine

                engine = get_outlook_engine()
                res = engine.sync_imap_data(limit=20)
                new_emails = res.get("new_records", []) if res.get("success") else []
                if res.get("success") and len(new_emails) > 0:
                    print(f"[Cloud IMAP] 📬 Phát hiện {len(new_emails)} email mới! Gửi cảnh báo Telegram...", flush=True)
                    engine.check_and_notify_telegram(new_emails=new_emails, admin_chat_id=8249791298)
                else:
                    print(f"[Cloud IMAP] Đã kiểm tra hộp thư, không có email mới ({res.get('total_cached', 0)} cached).", flush=True)
                    # Định kỳ mỗi 2 tiếng (8 chu kỳ 15 phút) gửi báo cáo định kỳ 1 lần để GĐDA yên tâm
                    if loop_count % 8 == 0:
                        engine.check_and_notify_telegram(notify_always=True, admin_chat_id=8249791298)
            except Exception as e:
                print(f"[Cloud IMAP Worker Error] {e}", flush=True)

            # Quét định kỳ mỗi 15 phút (900 giây)
            time.sleep(900)

    # Khởi động luồng Keep-Alive Self-Ping để chống ngủ đông (Render Free Tier Spin-Down)
    def _keep_alive_worker():
        import time
        import urllib.request
        print("[Keep-Alive Worker] Khởi động luồng giữ kết nối liên tục 24/7...", flush=True)
        time.sleep(60)
        while True:
            try:
                url = "https://qshien-susu.onrender.com/health"
                req = urllib.request.Request(url, headers={"User-Agent": "SuSu-Cloud-KeepAlive/1.0"})
                with urllib.request.urlopen(req, timeout=15) as resp:
                    if resp.status == 200:
                        print("[Keep-Alive] Ping thành công, dịch vụ duy trì thức 24/7.", flush=True)
            except Exception as e:
                print(f"[Keep-Alive Ping Error] {e}", flush=True)

            # Ping mỗi 8 phút (480s < 900s timeout của Render Free Tier)
            time.sleep(480)

    # Khởi động luồng Báo Cáo Tiêu Điểm 17h30 Tự Động (Daily Construction Digest)
    def _daily_digest_scheduler_worker():
        import time
        import datetime
        print("[Daily Digest Scheduler] Khởi động luồng hẹn giờ Báo cáo Tiêu điểm 17h30...", flush=True)
        last_sent_date = ""
        time.sleep(30)
        while True:
            try:
                # Tính giờ hiện tại theo múi giờ Việt Nam (UTC+7)
                utc_now = datetime.datetime.now(datetime.timezone.utc)
                vn_now = utc_now + datetime.timedelta(hours=7)
                today_str = vn_now.strftime("%Y-%m-%d")

                # Kích hoạt vào khoảng 17:30 đến 17:35 hàng ngày
                if vn_now.hour == 17 and 30 <= vn_now.minute <= 35:
                    if last_sent_date != today_str:
                        print(f"[Daily Digest Scheduler] ⏰ Đã đến 17h30 ngày {today_str}! Bắt đầu tổng hợp và gửi Báo cáo Tiêu điểm...", flush=True)
                        try:
                            from daily_digest_engine import send_daily_digest_to_admin
                        except ImportError:
                            from qshien.desktop_assistant.daily_digest_engine import send_daily_digest_to_admin

                        ok = send_daily_digest_to_admin(bot_token=bot.client.token, admin_chat_id=8249791298)
                        if ok:
                            last_sent_date = today_str
                            print(f"[Daily Digest Scheduler] ✅ Đã gửi Báo cáo Tiêu điểm 17h30 thành công tới Telegram Admin!", flush=True)
            except Exception as ex_dig:
                print(f"[Daily Digest Scheduler Error] {ex_dig}", flush=True)

            time.sleep(60)

    t_imap = threading.Thread(target=_cloud_imap_sync_worker, daemon=True)
    t_imap.start()

    t_ping = threading.Thread(target=_keep_alive_worker, daemon=True)
    t_ping.start()

    t_digest = threading.Thread(target=_daily_digest_scheduler_worker, daemon=True)
    t_digest.start()

    # Kéo gộp dữ liệu kế hoạch từ Google Sheets khi Cloud khởi động (chống mất task do ephemeral disk)
    def _pull_gsheet_on_startup():
        import time
        time.sleep(5)
        try:
            wp = _import_work_planner()
            res = wp.pull_tasks_from_gsheet_merge()
            print(f"[Startup GSheet Merge] {res}", flush=True)
        except Exception as ex_gs:
            print(f"[Startup GSheet Merge Error] {ex_gs}", flush=True)

    threading.Thread(target=_pull_gsheet_on_startup, daemon=True).start()


@app.get("/")
@app.get("/health")
def health_check():
    """Kiểm tra tình trạng hoạt động của bot."""
    return {
        "status": "healthy",
        "service": "Su Su QS Assistant - Cloud 24/7",
        "bot_username": "@Hienqs_susu_bot",
        "ecosystem": "Render Cloud + IMAP 24/7 Autonomous Daemon",
        "ai_engine": "Google Gemini Ultra + Vector RAG 5,589 chunks",
        "mailbox_monitored": "BCHVIETSTAR@novacons.com.vn"
    }


@app.get("/sync")
@app.get("/cron-trigger")
def manual_sync_trigger(background_tasks: BackgroundTasks):
    """Endpoint cho phép kích hoạt quét và đồng bộ hộp thư ngay lập tức (hỗ trợ external cron)."""
    import datetime

    def _do_sync():
        try:
            try:
                from qshien.desktop_assistant.outlook_sync_engine import get_outlook_engine
            except ImportError:
                from outlook_sync_engine import get_outlook_engine

            engine = get_outlook_engine()
            res = engine.sync_imap_data(limit=20, download_attachments=True)
            new_recs = res.get("new_records", []) if res.get("success") else []
            if len(new_recs) > 0:
                print(f"[ManualSync] Phát hiện {len(new_recs)} email mới, gửi alert...", flush=True)
                engine.check_and_notify_telegram(new_emails=new_recs, admin_chat_id=8249791298)
            else:
                print("[ManualSync] Không có email mới, gửi heartbeat...", flush=True)
                engine.check_and_notify_telegram(notify_always=True, admin_chat_id=8249791298)
        except Exception as e:
            print(f"[ManualSync Error] {e}", flush=True)

    background_tasks.add_task(_do_sync)
    return {
        "status": "triggered",
        "message": "Đã tiếp nhận yêu cầu đồng bộ hộp thư trong nền và gửi báo cáo Telegram.",
        "timestamp": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    }


@app.post("/api/telegram-proxy")
async def telegram_proxy(request: Request):
    """Proxy gửi tin nhắn Telegram an toàn từ Chrome extension (tránh bị chặn ISP)."""
    try:
        data = await request.json()
        token = data.get("bot_token") or bot.client.token
        chat_id = data.get("chat_id", 8249791298)
        text = data.get("text", "")
        parse_mode = data.get("parse_mode", "Markdown")
        markup = data.get("reply_markup")

        url = f"https://api.telegram.org/bot{token}/sendMessage"
        payload = {"chat_id": chat_id, "text": text}
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if markup:
            payload["reply_markup"] = markup

        import requests
        r = requests.post(url, json=payload, timeout=15)
        if r.status_code != 200:
            payload.pop("parse_mode", None)
            r = requests.post(url, json=payload, timeout=15)
        return {"ok": r.status_code == 200, "result": r.json() if r.status_code == 200 else r.text}
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.post("/api/auto-schedule-meeting")
async def auto_schedule_meeting(request: Request):
    """Tiếp nhận thông tin tin nhắn từ Zalo/Outlook và tự động lên lịch vào Google Tasks nếu là thông báo họp."""
    try:
        data = await request.json()
        text = data.get("text", "")
        group = data.get("group", "Nhóm Zalo")
        sender = data.get("sender", "Thành viên")
        source = data.get("source", "Zalo")

        try:
            from qshien.desktop_assistant.meeting_scheduler import auto_save_meeting_to_tasks, format_meeting_telegram_banner, is_meeting_notice
        except ImportError:
            from meeting_scheduler import auto_save_meeting_to_tasks, format_meeting_telegram_banner, is_meeting_notice

        if not is_meeting_notice(text):
            return {"is_meeting": False, "saved": False}

        task = auto_save_meeting_to_tasks(text=text, group_name=group, sender_name=sender, source_type=source)
        if task:
            banner = format_meeting_telegram_banner(task)
            return {"is_meeting": True, "saved": True, "task": task, "banner": banner}
        return {"is_meeting": True, "saved": False}
    except Exception as e:
        return {"error": str(e), "saved": False}


@app.post("/api/zalo-webhook")
async def zalo_webhook(request: Request):
    """Tiếp nhận payload từ Zalo Extension để phân tích 8 nhóm công việc và tự động lên kế hoạch."""
    try:
        payload = await request.json()
        text = payload.get("text", "")
        group = payload.get("group", "Nhóm Zalo")
        sender = payload.get("sender", "Thành viên")
        recent_ctx = payload.get("recentContext", "")

        try:
            from qshien.desktop_assistant.work_planner_engine import analyze_work_message, add_to_zalo_inbox, save_plan_to_tasks
        except ImportError:
            from work_planner_engine import analyze_work_message, add_to_zalo_inbox, save_plan_to_tasks

        analysis = analyze_work_message(text=text, group_name=group, sender_name=sender, recent_context=recent_ctx, source="Zalo Web")
        if analysis.get("is_work_related"):
            if analysis.get("auto_plan_recommended"):
                save_plan_to_tasks(analysis, sync_gsheet=True)
                add_to_zalo_inbox(analysis, status="planned")
            else:
                add_to_zalo_inbox(analysis, status="inbox")
        return {"ok": True, "analysis": analysis}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# =============================================================================
# SU SU ZALO WORK PLANNER API v2.0 (Tương thích 100% với Local Bridge 127.0.0.1:8765)
# =============================================================================

def _import_work_planner():
    try:
        from qshien.desktop_assistant import work_planner_engine as wp
        return wp
    except ImportError:
        import work_planner_engine as wp
        return wp


@app.post("/api/analyze-message")
async def api_analyze_message(request: Request):
    """Phân tích 1 tin nhắn Zalo mới và tự lưu kế hoạch / hộp chờ duyệt + đồng bộ Google Sheets."""
    try:
        body = await request.json()
        wp = _import_work_planner()
        text = str(body.get("text") or "").strip()
        group = str(body.get("group") or "Nhóm Zalo").strip()
        sender = str(body.get("sender") or "Thành viên").strip()
        recent_ctx = str(body.get("recentContext") or body.get("recent_context") or "")
        auto_mode = str(body.get("autoMode") or "smart").lower()

        analysis = wp.analyze_work_message(text=text, group_name=group, sender_name=sender, recent_context=recent_ctx, source="Zalo Web")
        if not analysis.get("is_work_related"):
            return {"ok": True, "analysis": analysis, "saved_to_tasks": False, "saved_to_inbox": False}

        should_auto = auto_mode == "all" or (auto_mode == "smart" and bool(analysis.get("auto_plan_recommended")))
        saved_to_tasks = False
        task_obj = None

        if should_auto:
            save_res = wp.save_plan_to_tasks(analysis, sync_gsheet=True)
            saved_to_tasks = bool(save_res.get("saved"))
            task_obj = save_res.get("task")
            inbox_res = wp.add_to_zalo_inbox(analysis, status="planned")
        else:
            inbox_res = wp.add_to_zalo_inbox(analysis, status="inbox")

        return {
            "ok": True,
            "analysis": analysis,
            "inbox_item": inbox_res.get("item"),
            "saved_to_tasks": saved_to_tasks,
            "saved_to_inbox": True,
            "task": task_obj,
            "duplicate": bool(inbox_res.get("duplicate"))
        }
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.post("/api/analyze-thread-start")
async def api_analyze_thread_start(request: Request):
    """Khởi chạy Async Job phân tích AI (tối đa 1.000 tin) + tự link Google Tasks/Sheet, trả ngay job_id chống timeout Chrome MV3."""
    try:
        body = await request.json()
        wp = _import_work_planner()
        return wp.start_thread_analysis_job(
            group_name=str(body.get("group") or "Nhóm Zalo").strip(),
            messages=body.get("messages") or [],
            use_ai=bool(body.get("useAi", True)),
            auto_run=bool(body.get("autoRunAndLink", True)),
            max_messages=int(body.get("maxMessages") or 1000)
        )
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.get("/api/analyze-thread-status")
async def api_analyze_thread_status(request: Request):
    """Kiểm tra tiến độ và lấy kết quả Async Job phân tích AI."""
    try:
        wp = _import_work_planner()
        job_id = request.query_params.get("job_id", "")
        return wp.get_thread_analysis_job(job_id)
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.post("/api/analyze-thread")
async def api_analyze_thread(request: Request):
    """Phân tích AI cả chuỗi hội thoại Zalo (lên tới 1.000 tin nhắn Map-Reduce) thành Action Plan; hỗ trợ tự chạy & link Google Tasks + Sheet."""
    try:
        body = await request.json()
        wp = _import_work_planner()
        group = str(body.get("group") or "Nhóm Zalo").strip()
        messages = body.get("messages") or []
        use_ai = bool(body.get("useAi", True))
        auto_run = bool(body.get("autoRunAndLink", False))
        max_msgs = int(body.get("maxMessages") or 1000)

        res = wp.analyze_conversation_thread(group_name=group, messages=messages, use_ai=use_ai, max_messages=max_msgs)
        saved_items = []
        for it in res.get("items", []):
            box = wp.add_to_zalo_inbox(it, status="planned" if auto_run else "inbox")
            saved_items.append(box["item"])
        res["items"] = saved_items
        if auto_run and saved_items:
            res["execution"] = wp.approve_batch_and_link(
                saved_items,
                group_name=group,
                thread_summary=res.get("thread_summary", ""),
                notify_telegram=True
            )
        return res
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.get("/api/plans")
async def api_get_plans(request: Request):
    """Lấy danh sách Zalo Inbox + Sổ tay Kế hoạch cho giao diện nhúng trên Zalo Web."""
    try:
        wp = _import_work_planner()
        list_filter = request.query_params.get("list", "")
        return wp.get_plans_snapshot(list_filter=list_filter)
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.get("/api/daily-plan")
async def api_daily_plan(request: Request):
    """Xuất bản Kế hoạch Công việc rút gọn dạng Markdown."""
    try:
        wp = _import_work_planner()
        list_filter = request.query_params.get("list", "")
        return {"ok": True, "markdown": wp.format_daily_work_plan_markdown(list_filter=list_filter)}
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.post("/api/plans/approve")
async def api_approve_plan(request: Request):
    """Duyệt 1 mục Zalo Inbox hoặc tạo nhanh 1 đầu việc thành Kế hoạch chính thức."""
    try:
        body = await request.json()
        wp = _import_work_planner()
        item_id = str(body.get("id") or body.get("fingerprint") or "").strip()
        if item_id:
            return wp.approve_inbox_item(item_id, overrides=body.get("overrides") or body)
        direct_item = wp.analyze_work_message(
            text=str(body.get("raw_text") or body.get("title") or ""),
            group_name=str(body.get("group") or "Zalo Web"),
            sender_name=str(body.get("sender") or "GĐDA"),
            source="Zalo Quick Plan"
        )
        merged = {
            **direct_item,
            "is_work_related": True,
            "title": str(body.get("title") or direct_item.get("title") or "Công việc từ Zalo"),
            "clean_title": str(body.get("clean_title") or body.get("title") or ""),
            "due_date": str(body.get("due_date") or direct_item.get("due_date") or "Hôm nay"),
            "assignee": str(body.get("assignee") or direct_item.get("assignee") or "BCH Công trường"),
            "priority": str(body.get("priority") or direct_item.get("priority") or "P2_QUAN_TRONG"),
            "project_list": str(body.get("project_list") or direct_item.get("project_list") or "VST"),
            "group": str(body.get("group") or "Zalo Web"),
            "raw_text": str(body.get("raw_text") or body.get("title") or ""),
            "source": str(body.get("source") or "Zalo Quick Plan"),
        }
        return {"ok": True, **wp.save_plan_to_tasks(merged, sync_gsheet=True)}
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.post("/api/plans/approve-batch")
async def api_approve_batch(request: Request):
    """Lưu & chạy hàng loạt các đầu việc sau khi Quét Hội Thoại AI + đồng bộ xác nhận Google Tasks & Google Sheet."""
    try:
        body = await request.json()
        wp = _import_work_planner()
        return wp.approve_batch_and_link(
            items=body.get("items") or [],
            group_name=str(body.get("group") or ""),
            thread_summary=str(body.get("thread_summary") or ""),
            notify_telegram=bool(body.get("notify_telegram", True))
        )
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.post("/api/plans/sync-google")
async def api_sync_google():
    """Đồng bộ 2 chiều ngay lập tức giữa Su Su <-> Google Sheet <-> Google Tasks."""
    try:
        wp = _import_work_planner()
        return wp.sync_two_way_google()
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.post("/api/plans/config-google")
async def api_config_google(request: Request):
    """Lưu URL Google Sheet hoặc Apps Script Webhook."""
    try:
        body = await request.json()
        wp = _import_work_planner()
        return wp.update_google_config(
            sheet_url=str(body.get("sheet_url") or ""),
            webhook_url=str(body.get("webhook_url") or "")
        )
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.post("/api/plans/dismiss")
async def api_dismiss_plan(request: Request):
    try:
        body = await request.json()
        wp = _import_work_planner()
        return {"ok": wp.dismiss_inbox_item(str(body.get("id") or body.get("fingerprint") or ""))}
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.post("/api/plans/toggle")
async def api_toggle_task(request: Request):
    try:
        body = await request.json()
        wp = _import_work_planner()
        return wp.toggle_task_completed(str(body.get("id") or ""))
    except Exception as e:
        return {"ok": False, "error": str(e)}


@app.get("/zalo_webhook")
async def zalo_platform_webhook_verify(request: Request):
    """Xác thực Webhook liveness và kiểm tra kết nối từ Zalo Bot Platform."""
    params = dict(request.query_params)
    challenge = params.get("challenge") or params.get("hub.challenge")
    if challenge:
        return Response(content=str(challenge), media_type="text/plain")
    return {"ok": True, "status": "active", "service": "Zalo Bot Webhook"}


@app.post("/zalo_webhook")
async def zalo_platform_webhook(request: Request, background_tasks: BackgroundTasks):
    """
    Tiếp nhận sự kiện Webhook chính thức từ Zalo Bot Platform.
    Tự động xử lý trong nền (background_tasks):
    - Nhận diện thông báo họp & lưu vào Google Tasks (VST).
    - Bắn cảnh báo tức thì sang Telegram cho Kỹ sư Hiền.
    - Phản hồi các lệnh tra cứu: /thammuu, /outlook, /tasks, /rfi, /tiendo, /tuvi, /help.
    """
    try:
        payload = await request.json()
        print(f"[Zalo Webhook Received] {payload}", flush=True)
        if get_zalo_bot_engine:
            engine = get_zalo_bot_engine()
            background_tasks.add_task(engine.handle_incoming_update, payload)
    except Exception as e:
        print(f"[Zalo Webhook Error] {e}", flush=True)
    return {"ok": True}


@app.get("/api/daily-digest")
@app.post("/api/daily-digest")
def trigger_daily_digest_api(background_tasks: BackgroundTasks):
    """Endpoint kích hoạt gửi Báo cáo Tiêu điểm 17h30 ngay lập tức tới Admin."""
    def _do_send():
        try:
            try:
                from daily_digest_engine import send_daily_digest_to_admin
            except ImportError:
                from qshien.desktop_assistant.daily_digest_engine import send_daily_digest_to_admin
            send_daily_digest_to_admin(bot_token=bot.client.token, admin_chat_id=8249791298)
        except Exception as e:
            print(f"[API Daily Digest Error] {e}", flush=True)

    background_tasks.add_task(_do_send)
    return {
        "ok": True,
        "message": "Đã tiếp nhận yêu cầu gửi Báo cáo Tiêu điểm 17h30 tới Telegram cá nhân của GĐDA."
    }


def _safe_process_update(update_data: Dict[str, Any]):
    try:
        if "callback_query" in update_data:
            cb = update_data["callback_query"]
            sender = cb.get("from", {}).get("username") or cb.get("from", {}).get("id")
            act = cb.get("data", "")
            print(f"[Webhook Callback] From: {sender} | Action: {act}", flush=True)
        else:
            msg = update_data.get("message", {})
            txt = msg.get("text", "")
            sender = msg.get("from", {}).get("username") or msg.get("from", {}).get("id")
            is_photo = bool(msg.get("photo"))
            desc = f"[PHOTO caption: {msg.get('caption')}]" if is_photo else txt
            print(f"[Webhook Process] From: {sender} | Content: {desc}", flush=True)

        bot.process_update(update_data)
    except Exception as e:
        import traceback
        print(f"[Webhook Process Error] {e}", flush=True)
        traceback.print_exc()


@app.post("/webhook")
async def telegram_webhook(request: Request):
    """
    Tiếp nhận sự kiện tin nhắn từ Telegram Webhook.
    Xử lý bất đồng bộ để tránh bị Telegram timeout (yêu cầu < 3s).
    """
    try:
        update_data = await request.json()
        if update_data:
            threading.Thread(target=_safe_process_update, args=(update_data,), daemon=True).start()
    except Exception as e:
        print(f"[Webhook Error] {e}", flush=True)

    return {"ok": True}


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    uvicorn.run(app, host="0.0.0.0", port=port)

