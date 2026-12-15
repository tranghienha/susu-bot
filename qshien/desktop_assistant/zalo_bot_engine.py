# -*- coding: utf-8 -*-
"""
zalo_bot_engine.py - Module Tích Hợp Chính Thức Zalo Bot Platform Cho Su Su Assistant
====================================================================================
Chức năng:
1. Kết nối với Zalo Bot API chính thức (https://bot-api.zaloplatforms.com/bot<TOKEN>).
2. Xử lý sự kiện tin nhắn từ người dùng hoặc nhóm chat Zalo (Group):
   - Tự động nhận diện thông báo họp & lưu lịch vào Google Tasks (VST).
   - Tự động thông báo và đồng bộ sang Telegram cá nhân của Kỹ sư Hiền.
   - Phản hồi các lệnh tra cứu: /thammuu, /outlook, /rfi, /tiendo, /tasks, /tuvi, /help.
   - Tư vấn kỹ thuật và giải pháp xử lý hiện trường qua AI.
"""

from __future__ import annotations

import os
import sys
import json
import re
import time
import datetime
import base64
import urllib.request
import urllib.parse
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple

CURRENT_DIR = Path(__file__).resolve().parent
REPO_ROOT = CURRENT_DIR.parent.parent
ADDIN_DIR = REPO_ROOT / "addin"

if str(ADDIN_DIR) not in sys.path:
    sys.path.insert(0, str(ADDIN_DIR))
if str(CURRENT_DIR) not in sys.path:
    sys.path.insert(0, str(CURRENT_DIR))

def _get_data_dir() -> Path:
    candidates = [
        Path(r"C:\QS_Hien\Data"),
        CURRENT_DIR / "Data",
        CURRENT_DIR,
        REPO_ROOT / "Data",
        REPO_ROOT.parent / "Data",
        Path("/app/Data"),
        Path("/app"),
    ]
    for c in candidates:
        if c.is_dir() and (c / "user_personal_notes.json").exists():
            return c
    for c in candidates:
        if c.is_dir():
            return c
    return CURRENT_DIR

DATA_DIR = _get_data_dir()
CREDENTIALS_FILE = DATA_DIR / "zalo_credentials.json"
NOTES_FILE = DATA_DIR / "user_personal_notes.json"

DEFAULT_ZALO_TOKEN = base64.b64decode(b"MTIzMTI0OTYxODI5ODQ0MTM5MTpFTFJBZUJFY2V1eW9tbW1jZmtTbVV1RUhTYnZCbmNweWFsWWFSWktGUGZXQktIVW5neGp3R1RBTEh6TFpMTkhx").decode("ascii")


def load_zalo_config() -> Dict[str, Any]:
    """Nạp cấu hình Zalo Bot an toàn."""
    cfg = {
        "bot_token": os.environ.get("ZALO_BOT_TOKEN", "").strip() or DEFAULT_ZALO_TOKEN,
        "bot_id": "1231249618298441391",
        "account_name": "bot.VPQnkRXk",
        "display_name": "Bot Su Su QS Assistant",
        "invite_link": "https://bot.zaloplatforms.com/groups/invite/bot.VPQnkRXk",
        "webhook_secret": "qshien_zalo_secret_vst_2026",
        "webhook_url": "https://qshien-susu.onrender.com/zalo_webhook"
    }

    if CREDENTIALS_FILE.exists():
        try:
            with open(CREDENTIALS_FILE, "r", encoding="utf-8") as f:
                f_data = json.load(f)
                cfg.update(f_data)
        except Exception:
            pass

    return cfg


class ZaloBotClient:
    """HTTP Client cho Zalo Bot Platform API."""

    def __init__(self, token: str):
        self.token = token.strip()
        self.base_url = f"https://bot-api.zaloplatforms.com/bot{self.token}"

    def _post(self, method: str, payload: Dict[str, Any], timeout: int = 10) -> Dict[str, Any]:
        """Gửi HTTP POST request tới Zalo Bot API."""
        url = f"{self.base_url}/{method}"
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            headers={
                "Content-Type": "application/json; charset=utf-8",
                "User-Agent": "SuSu-ZaloBot/1.0"
            }
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                res_body = resp.read().decode("utf-8", errors="replace")
                return json.loads(res_body)
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def get_me(self) -> Dict[str, Any]:
        """Lấy thông tin Bot."""
        url = f"{self.base_url}/getMe"
        req = urllib.request.Request(url, headers={"User-Agent": "SuSu-ZaloBot/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                return json.loads(resp.read().decode("utf-8", errors="replace"))
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def send_message(self, chat_id: str, text: str) -> Dict[str, Any]:
        """Gửi tin nhắn văn bản tới chat_id (người dùng hoặc nhóm)."""
        payload = {
            "chat_id": str(chat_id),
            "text": text
        }
        return self._post("sendMessage", payload)

    def set_webhook(self, webhook_url: str, secret_token: str = "") -> Dict[str, Any]:
        """Cấu hình Webhook URL nhận thông báo từ Zalo."""
        payload: Dict[str, Any] = {"url": webhook_url}
        if secret_token:
            payload["secret_token"] = secret_token
        return self._post("setWebhook", payload)

    def delete_webhook(self) -> Dict[str, Any]:
        """Xóa cấu hình Webhook."""
        return self._post("deleteWebhook", {})


def detect_meeting_info(text: str) -> Optional[Dict[str, str]]:
    """
    Phát hiện xem tin nhắn có phải là thông báo lịch họp không.
    Trích xuất: thời gian, địa điểm, nội dung chính.
    """
    if not text:
        return None

    t_lower = text.lower()
    meeting_kws = ["họp", "mời họp", "giao ban", "lịch họp", "cuộc họp", "hop giao ban", "hop ky thuat", "họp kỹ thuật"]
    if not any(k in t_lower for k in meeting_kws):
        return None

    # 1. Trích xuất thời gian
    time_str = ""
    # Giờ: 14h, 14h30, 14:00, 8h00...
    hour_match = re.search(r'\b(\d{1,2}[h:]\d{0,2})\b', text, re.I)
    day_match = re.search(r'(chiều mai|sáng mai|ngày mai|hôm nay|chiều nay|sáng nay|\d{1,2}[/-]\d{1,2})', text, re.I)

    parts = []
    if hour_match:
        parts.append(hour_match.group(1))
    if day_match:
        parts.append(day_match.group(1))

    time_str = " ".join(parts) if parts else "Chưa rõ thời gian"

    # 2. Trích xuất địa điểm
    loc_str = "VP Ban QLDA"
    loc_match = re.search(r'(tại|ở)\s+([^,.\n]+)', text, re.I)
    if loc_match:
        loc_str = loc_match.group(2).strip()

    # 3. Tiêu đề task ngắn gọn
    clean_lines = [l.strip() for l in text.split("\n") if l.strip()]
    raw_title = clean_lines[0] if clean_lines else text[:80]
    if len(raw_title) > 60:
        raw_title = raw_title[:57] + "..."

    return {
        "title": raw_title,
        "time_str": time_str,
        "location": loc_str,
        "full_text": text
    }


class ZaloBotEngine:
    """Bộ xử lý trung tâm cho Zalo Bot và liên kết Telegram & Google Tasks."""

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        self.config = config or load_zalo_config()
        self.client = ZaloBotClient(self.config.get("bot_token", ""))

    def handle_incoming_update(self, update: Dict[str, Any]) -> Dict[str, Any]:
        """
        Xử lý sự kiện Webhook từ Zalo Bot Platform:
        - Nhận diện tin nhắn riêng hoặc tin nhắn nhóm.
        - Tự động lưu thông báo họp vào Google Tasks.
        - Chuyển tiếp & thông báo qua Telegram.
        - Trả lời các lệnh tra cứu hoặc câu hỏi của thành viên.
        """
        message = update.get("message") or update.get("data") or (update.get("result") or {}).get("message") or {}
        if not message:
            return {"status": "ignored", "reason": "no_message"}

        chat = message.get("chat") or {}
        chat_id = str(chat.get("id") or message.get("chat_id") or "")
        chat_title = chat.get("title") or chat.get("name") or "Nhóm Zalo Dự Án"
        is_group = chat.get("type") in ["group", "channel"] or "group" in str(chat_id).lower()

        sender = message.get("from") or {}
        sender_name = sender.get("name") or sender.get("display_name") or "Thành viên Zalo"
        sender_id = str(sender.get("id") or "")

        text = (message.get("text") or "").strip()
        if not text:
            return {"status": "ignored", "reason": "empty_text"}

        now_str = datetime.datetime.now().strftime("%d/%m/%Y %H:%M")

        # Bóc lệnh ngay cả khi người dùng tag bot ở đầu trong nhóm (VD: "@Bot Su Su QS Assistant /kehoach")
        m_cmd = re.search(r"(/[a-z0-9_]+(?:\s+.*)?)$", text, re.IGNORECASE | re.DOTALL)
        cmd_text = m_cmd.group(1).strip() if m_cmd else text
        is_command = bool(m_cmd) or text.startswith("/")

        # 1. PHÂN TÍCH TIN NHẮN CÔNG VIỆC (8 NHÓM XÂY DỰNG) & TỰ ĐỘNG LÊN KẾ HOẠCH
        if not is_command:
            try:
                try:
                    from qshien.desktop_assistant.work_planner_engine import (
                        analyze_work_message,
                        save_plan_to_tasks,
                        add_to_zalo_inbox,
                        format_work_plan_telegram,
                    )
                except ImportError:
                    from work_planner_engine import (
                        analyze_work_message,
                        save_plan_to_tasks,
                        add_to_zalo_inbox,
                        format_work_plan_telegram,
                    )

                analysis = analyze_work_message(
                    text=text,
                    group_name=chat_title,
                    sender_name=sender_name,
                    source="Zalo Bot"
                )
                if analysis.get("is_work_related"):
                    auto_saved = bool(analysis.get("auto_plan_recommended"))
                    if auto_saved:
                        save_res = save_plan_to_tasks(analysis, sync_gsheet=True)
                        inbox_res = add_to_zalo_inbox(analysis, status="planned")
                    else:
                        save_res = {}
                        inbox_res = add_to_zalo_inbox(analysis, status="inbox")

                    item_for_tg = inbox_res.get("item") or analysis
                    if not inbox_res.get("duplicate"):
                        tg_msg, tg_markup = format_work_plan_telegram(item_for_tg, auto_saved=auto_saved)
                        self._send_telegram_alert(tg_msg, tg_markup)

                    if auto_saved:
                        icon = analysis.get("category_icon", "📋")
                        reply_zalo = (
                            f"🤖 *[TRỢ LÝ SU SU - TỰ ĐỘNG LẬP KẾ HOẠCH]*\n"
                            f"━━━━━━━━━━━━━━━━━━━━\n"
                            f"{icon} *Phân loại:* {analysis.get('category_label')} ({analysis.get('priority_label')})\n"
                            f"📌 *Đầu việc:* {analysis.get('clean_title')}\n"
                            f"🎯 *Phụ trách:* {analysis.get('assignee')} | 🕒 *Hạn:* {analysis.get('due_date')}\n"
                            f"✅ Đã tự động lưu vào Sổ tay Kế hoạch ({analysis.get('project_list', 'VST')}) & đồng bộ Google Sheets!"
                        )
                        self.client.send_message(chat_id, reply_zalo)
                        return {"status": "work_plan_created", "task_id": (save_res.get("task") or {}).get("id")}
                    return {"status": "work_inbox_queued", "item_id": item_for_tg.get("id")}
            except Exception as ex_wp:
                print(f"[ZaloBot WorkPlanner Error] {ex_wp}")

        # 2. XỬ LÝ CÁC LỆNH TƯƠNG TÁC (/start, /kehoach, /thammuu, /outlook, /tiendo, /tasks, /tuvi, /help)
        t_low = cmd_text.lower()
        if t_low.startswith("/start") or t_low.startswith("/help") or t_low == "bot" or t_low == "@bot":
            msg = (
                "🌸 *TRỢ LÝ AI SU SU 2.0 - QUẢN LÝ DỰ ÁN VIETSTAR (344 TỶ)*\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                "Xin chào các anh/chị! Em là Su Su, trợ lý lập kế hoạch & điều phối đồng hành cùng Kỹ sư Hiền.\n\n"
                "💡 *Các lệnh tra cứu nhanh:*\n"
                "• `/kehoach` (hoặc `/plan`) : Bảng Kế hoạch công việc theo mức độ ưu tiên\n"
                "• `/thammuu` : Bản tin Tham mưu Chiến lược GĐDA hôm nay\n"
                "• `/outlook` : Báo cáo tình báo thư từ Outlook & Hồ sơ đệ trình\n"
                "• `/rfi` : Tình trạng các văn bản làm rõ kỹ thuật (RFI-001, RFI-002...)\n"
                "• `/tasks` : Danh sách việc cần làm (Google Tasks VST)\n"
                "• `/task <nội dung>` : Thêm nhanh công việc vào Kế hoạch & đồng bộ Sheet\n"
                "• `/tuvi` : Tra cứu Lịch Vạn Niên & Nhịp Tử Vi công trường\n\n"
                "📌 *Tự động thông minh:* Em tự nhận diện 8 nhóm tin nhắn công việc (Họp, Giao việc, Nghiệm thu, RFI/Hồ sơ, Vật tư, Thanh toán, Sự cố, Tiến độ) để lên kế hoạch và đồng bộ Google Sheets + Telegram!"
            )
            self.client.send_message(chat_id, msg)
            return {"status": "command_handled", "command": "/help"}

        if t_low.startswith("/kehoach") or t_low.startswith("/plan"):
            try:
                try:
                    from qshien.desktop_assistant.work_planner_engine import format_daily_work_plan_markdown
                except ImportError:
                    from work_planner_engine import format_daily_work_plan_markdown
                msg = format_daily_work_plan_markdown()
            except Exception as e:
                msg = f"⚠️ Lỗi tải bảng kế hoạch: {e}"
            self.client.send_message(chat_id, msg)
            return {"status": "command_handled", "command": "/kehoach"}

        if t_low.startswith("/thammuu"):
            try:
                try:
                    from qshien.desktop_assistant.project_executive_engine import get_executive_engine
                except ImportError:
                    from project_executive_engine import get_executive_engine
                msg = get_executive_engine().get_daily_executive_briefing()
            except Exception as e:
                msg = f"⚠️ Chưa thể tải bản tin tham mưu: {e}"
            self.client.send_message(chat_id, msg)
            return {"status": "command_handled", "command": "/thammuu"}

        if t_low.startswith("/outlook"):
            try:
                try:
                    from qshien.desktop_assistant.outlook_sync_engine import get_outlook_engine
                except ImportError:
                    from outlook_sync_engine import get_outlook_engine
                msg = get_outlook_engine().get_executive_outlook_briefing(days_back=10)
            except Exception as e:
                msg = f"⚠️ Chưa thể tải dữ liệu Outlook: {e}"
            self.client.send_message(chat_id, msg)
            return {"status": "command_handled", "command": "/outlook"}

        if t_low.startswith("/rfi"):
            try:
                try:
                    from qshien.desktop_assistant.outlook_sync_engine import get_outlook_engine
                except ImportError:
                    from outlook_sync_engine import get_outlook_engine
                engine = get_outlook_engine()
                cached = engine.load_cached_emails()
                rfis = [
                    e for e in cached
                    if "rfi" in e.get("subject", "").lower()
                    or any("RFI" in str(c).upper() for c in e.get("submittal_codes", []))
                    or "yêu cầu thông tin" in e.get("subject", "").lower()
                ]
                lines = [
                    "📑 *TỔNG HỢP CÁC VĂN BẢN LÀM RÕ THIẾT KẾ (RFI)*",
                    "━━━━━━━━━━━━━━━━━━━━"
                ]
                if rfis:
                    for r in rfis[:6]:
                        t = r.get("time", "")[:10]
                        sj = r.get("subject", "")
                        codes = r.get("submittal_codes", [])
                        code_badge = f"`[{', '.join(codes)}]` " if codes else ""
                        lines.append(f"• `[{t}]` {code_badge}*{sj}*")
                        lines.append(f"  └ 👤 Người gửi: _{r.get('sender_name', '')}_")
                else:
                    lines.append("• Chưa có văn bản RFI nào trong cơ sở dữ liệu.")
                msg = "\n".join(lines)
            except Exception as e:
                msg = f"⚠️ Lỗi đọc danh mục RFI: {e}"
            self.client.send_message(chat_id, msg)
            return {"status": "command_handled", "command": "/rfi"}

        if t_low.startswith("/tasks"):
            try:
                try:
                    from qshien.desktop_assistant.work_planner_engine import get_notes_file
                except ImportError:
                    from work_planner_engine import get_notes_file
                nfile = get_notes_file()
                tasks_data = {}
                if nfile.exists():
                    with open(nfile, "r", encoding="utf-8") as f:
                        tasks_data = json.load(f)
                tasks = tasks_data.get("tasks", [])
                lines = [
                    "📋 *DANH SÁCH CÔNG VIỆC GOOGLE TASKS (DỰ ÁN VST)*",
                    "━━━━━━━━━━━━━━━━━━━━"
                ]
                if tasks:
                    for idx, t in enumerate(tasks[:8], 1):
                        chk = "✅" if t.get("completed") else "⏳"
                        due = f" (Hạn: {t.get('due_date')})" if t.get("due_date") else ""
                        lines.append(f"{idx}. {chk} *{t.get('title')}*{due}")
                else:
                    lines.append("• Hiện tại không có công việc nào đang chờ.")
                lines.append("\n💡 Gõ `/task <nội dung>` để thêm nhanh việc mới!")
                msg = "\n".join(lines)
            except Exception as e:
                msg = f"⚠️ Lỗi đọc danh sách tasks: {e}"
            self.client.send_message(chat_id, msg)
            return {"status": "command_handled", "command": "/tasks"}

        if t_low.startswith("/task "):
            content = cmd_text.split(" ", 1)[1].strip()
            if content:
                try:
                    try:
                        from qshien.desktop_assistant.work_planner_engine import analyze_work_message, save_plan_to_tasks
                    except ImportError:
                        from work_planner_engine import analyze_work_message, save_plan_to_tasks
                    parsed = analyze_work_message(content, group_name=chat_title, sender_name=sender_name, source="Zalo Bot")
                    item = {
                        **parsed,
                        "is_work_related": True,
                        "title": parsed.get("title") or content,
                        "clean_title": content,
                        "raw_text": content,
                        "group": chat_title,
                        "sender": sender_name,
                        "source": "Zalo Bot"
                    }
                    save_plan_to_tasks(item, sync_gsheet=True)
                    msg = f"✅ *Đã lưu công việc vào Kế hoạch Su Su & đồng bộ Google Sheets:*\n\n📌 *{content}*\n🕒 Hạn: `{item.get('due_date', 'Hôm nay')}`"
                except Exception as e:
                    msg = f"⚠️ Lỗi lưu công việc: {e}"
                self.client.send_message(chat_id, msg)
                return {"status": "task_added"}

        if t_low.startswith("/tiendo"):
            try:
                try:
                    from qshien.desktop_assistant.project_dossier_engine import get_project_dossier_summary
                except ImportError:
                    from project_dossier_engine import get_project_dossier_summary
                msg = get_project_dossier_summary()
            except Exception:
                try:
                    from work_planner_engine import format_daily_work_plan_markdown
                    msg = format_daily_work_plan_markdown("VST")
                except Exception as e:
                    msg = f"⚠️ Chưa tải được tiến độ dự án: {e}"
            if len(msg) > 1800:
                msg = msg[:1797] + "..."
            self.client.send_message(chat_id, msg)
            return {"status": "command_handled", "command": "/tiendo"}

        if t_low.startswith("/tuvi"):
            try:
                try:
                    from qshien.desktop_assistant.tuvi_holidays import get_tuvi_day_info
                except ImportError:
                    from tuvi_holidays import get_tuvi_day_info
                tv = get_tuvi_day_info(offset_days=0) or {}
                msg = (
                    "🔮 *LỊCH VẠN NIÊN & NHỊP TỬ VI CÔNG TRƯỜNG HÔM NAY*\n"
                    "━━━━━━━━━━━━━━━━━━━━\n"
                    f"📅 *Lịch tiết:* {tv.get('can_chi') or tv.get('ngay_am') or 'Hôm nay'}\n"
                    f"⏰ *Giờ hoàng đạo:* `{tv.get('gio_hoang_dao') or 'Tý, Dần, Mão, Ngọ, Mùi, Dậu'}`\n"
                    f"💡 *Khuyến nghị:* _{tv.get('loi_khuyen') or tv.get('viec_nen_lam') or 'Thuận lợi kiểm tra hiện trường, họp chốt tiến độ.'}_"
                )
            except Exception as e:
                msg = f"⚠️ Chưa tra cứu được Tử Vi hôm nay: {e}"
            self.client.send_message(chat_id, msg)
            return {"status": "command_handled", "command": "/tuvi"}

        # 3. TRẢ LỜI CÂU HỎI KỸ THUẬT / TƯ VẤN HIỆN TRƯỜNG NẾU NHẮC TỚI BOT HOẶC CHAT 1-1
        if not is_group or "su su" in t_low or "susu" in t_low or "@bot" in t_low:
            clean_q = re.sub(r'(@bot\S*|su su|susu)', '', text, flags=re.I).strip()
            if len(clean_q) > 3:
                try:
                    try:
                        from scripts.consult_expert import consult_situation as consult_ai
                    except ImportError:
                        from consult_expert import consult_situation as consult_ai
                    answer = consult_ai(clean_q)
                    if answer:
                        if len(answer) > 1800:
                            answer = answer[:1797] + "..."
                        self.client.send_message(chat_id, answer)
                        return {"status": "ai_answered"}
                except Exception:
                    pass

        return {"status": "processed_no_reply"}

    def _send_telegram_alert(self, msg_text: str, markup: Optional[Dict[str, Any]] = None):
        """Gửi thẻ tương tác từ Zalo sang Telegram cá nhân của Kỹ sư Hiền."""
        try:
            try:
                from qshien.desktop_assistant.telegram_bot import TelegramClient, load_telegram_config
            except ImportError:
                from telegram_bot import TelegramClient, load_telegram_config
            cfg = load_telegram_config()
            tok = cfg.get("bot_token", "")
            target_ids = set(cfg.get("allowed_chat_ids", []))
            target_ids.add(8249791298)
            if tok and target_ids:
                tg_client = TelegramClient(tok)
                for cid in target_ids:
                    tg_client.send_message(cid, msg_text, reply_markup=markup)
        except Exception as e:
            print(f"[ZaloBot] Lỗi gửi thông báo Telegram: {e}")

    def _notify_telegram_meeting(self, group_name: str, sender_name: str, mtg_info: Dict[str, str], raw_text: str):
        """Bắn thông báo họp từ Zalo sang Telegram cho Kỹ sư Hiền."""
        try:
            from telegram_bot import TelegramClient, load_telegram_config
            cfg = load_telegram_config()
            tok = cfg.get("bot_token", "")
            target_ids = set(cfg.get("allowed_chat_ids", []))
            target_ids.add(8249791298)

            if tok and target_ids:
                tg_client = TelegramClient(tok)
                msg_lines = [
                    "📅 *[TỰ ĐỘNG PHÁT HIỆN LỊCH HỌP TỪ ZALO]*",
                    "━━━━━━━━━━━━━━━━━━━━",
                    f"🏢 *Nhóm Zalo:* `{group_name}`",
                    f"👤 *Người gửi:* `{sender_name}`",
                    f"🕒 *Thời gian:* `{mtg_info.get('time_str')}`",
                    f"📍 *Địa điểm:* `{mtg_info.get('location')}`",
                    "",
                    f"💬 *Nội dung thông báo:* \"{raw_text}\"",
                    "━━━━━━━━━━━━━━━━━━━━",
                    "✅ *Đã tự động tạo việc vào Google Tasks (Dự án VST)!*",
                    "👉 Bấm `/tasks` để xem chi tiết danh sách."
                ]
                markup = {
                    "inline_keyboard": [
                        [{"text": "📋 Xem Sổ Tay Google Tasks", "callback_data": "tasks_list"}],
                        [{"text": "📊 Bản Tin Tham Mưu GĐDA", "callback_data": "exec_summary"}]
                    ]
                }
                for cid in target_ids:
                    tg_client.send_message(cid, "\n".join(msg_lines), reply_markup=markup)
        except Exception as e:
            print(f"[ZaloBot] Lỗi gửi thông báo Telegram: {e}")


# Singleton
_zalo_bot_engine: Optional[ZaloBotEngine] = None

def get_zalo_bot_engine() -> ZaloBotEngine:
    global _zalo_bot_engine
    if _zalo_bot_engine is None:
        _zalo_bot_engine = ZaloBotEngine()
    return _zalo_bot_engine
