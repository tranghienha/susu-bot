# -*- coding: utf-8 -*-
"""
work_planner_engine.py - Động Cơ Đọc Tin Nhắn Zalo Công Việc & Lập Kế Hoạch Su Su 2.0
=====================================================================================
Chức năng:
1. Lọc rác tự động (bỏ qua chào hỏi, sticker, 'ok', tán gẫu) và nhận diện 8 nhóm
   tin nhắn liên quan đến công việc xây dựng (Họp, Giao việc, Nghiệm thu, Hồ sơ RFI/MAS/SDS/MSS,
   Vật tư, Thanh toán/HĐ, Sự cố/NCR/ATLĐ, Tiến độ/Deadline).
2. Trích xuất cấu trúc: Dự án (VST / S.I.S HCM / THHP), Tiêu đề, Người phụ trách,
   Thời hạn chuẩn hóa ngày thật, Mức ưu tiên (P1/P2/P3), Mã hồ sơ & Khu vực.
3. Phân tích sâu cả chuỗi hội thoại Zalo (15-40 tin) bằng Gemini 3.1 Flash Lite (fallback Rule)
   để gom thành Bảng Kế Hoạch Hành Động (Action Plan) không trùng lặp.
4. Lưu trữ an toàn vào user_personal_notes.json + zalo_work_plans.json và tự động
   đồng bộ hai chiều lên Google Sheets Webhook (không bao giờ mất dữ liệu khi Cloud restart).
"""

from __future__ import annotations

import os
import re
import sys
import json
import time
import hashlib
import datetime
import threading
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple

try:
    import requests
except ImportError:
    requests = None

CURRENT_DIR = Path(__file__).resolve().parent
_IO_LOCK = threading.Lock()
VN_TZ = datetime.timezone(datetime.timedelta(hours=7))


def now_vn() -> datetime.datetime:
    """Trả về thời gian hiện tại theo múi giờ Việt Nam (UTC+7), bỏ tzinfo để tương thích nhất quán."""
    return datetime.datetime.now(VN_TZ).replace(tzinfo=None)

# Default Google Sheets Webhook đã cấu hình trong user_personal_notes.json (dùng làm fallback trên Cloud)
DEFAULT_GSHEET_WEBHOOK = os.environ.get(
    "QSH_GSHEET_WEBHOOK_URL",
    "https://script.google.com/macros/s/AKfycbznAA_O1Yz0e_wv7bnUbeTwDjCKAm4pGbXf_htPRyZTwF3FUPzkUcXRHCJawlQ6Ew3s/exec"
)

# Danh mục 8 nhóm công việc xây dựng
WORK_CATEGORIES: Dict[str, Dict[str, Any]] = {
    "HOP": {
        "label": "Lịch họp / Giao ban",
        "icon": "📅",
        "color": "#7c3aed",
        "base_score": 45,
        "keywords": [
            "mời họp", "moi hop", "lịch họp", "lich hop", "thông báo họp", "thong bao hop",
            "cuộc họp", "cuoc hop", "họp giao ban", "hop giao ban", "họp kỹ thuật", "hop ky thuat",
            "họp 3 bên", "hop 3 ben", "họp ba bên", "họp khẩn", "hop khan", "họp đột xuất",
            "họp bch", "họp nội bộ", "họp với tvgs", "họp với cđt", "họp với ban qlda",
            "triệu tập họp", "giao ban tuần", "họp hiện trường", "họp trực tuyến", "link họp",
            "google meet", "zoom meeting", "ms teams", "họp chốt"
        ]
    },
    "NGHIEM_THU": {
        "label": "Nghiệm thu / Thi công",
        "icon": "🏗️",
        "color": "#0284c7",
        "base_score": 42,
        "keywords": [
            "nghiệm thu", "nghiem thu", "đổ bê tông", "do be tong", "bơm bê tông",
            "kiểm tra thép", "kiem tra thep", "cốt thép", "cot thep", "cốp pha", "cop pha",
            "ván khuôn", "van khuon", "chống thấm", "chong tham", "cắt đầu cọc", "cat dau coc",
            "đào đất", "dao dat", "ép cọc", "ep coc", "mạch ngừng", "mach ngung",
            "trắc đạc", "trac dac", "lấy mẫu", "nén mẫu", "độ sụt", "thí nghiệm",
            "bàn giao mặt bằng", "chuyển bước", "đổ lót", "bê tông lót", "đài móng", "vách hầm"
        ]
    },
    "HO_SO": {
        "label": "Hồ sơ / Đệ trình / RFI",
        "icon": "📑",
        "color": "#2563eb",
        "base_score": 40,
        "keywords": [
            "rfi", "rfa", "mas-", "sds-", "mss-", "ots-", "ncr", "submittal",
            "đệ trình", "de trinh", "trình duyệt", "trinh duyet", "phê duyệt", "phe duyet",
            "bản vẽ", "ban ve", "shop drawing", "shopdrawing", "bptc", "biện pháp thi công",
            "công văn", "cong van", "tờ trình", "to trinh", "giải trình", "giai trinh",
            "biên bản", "bien ban", "bbnt", "bbh", "bblv", "hoàn công", "hoan cong",
            "co/cq", "cocq", "cấp phối", "cap phoi", "spec", "chỉ dẫn kỹ thuật", "phản hồi tvgs"
        ]
    },
    "GIAO_VIEC": {
        "label": "Giao việc / Chỉ đạo",
        "icon": "📋",
        "color": "#059669",
        "base_score": 32,
        "keywords": [
            "xử lý giúp", "xu ly giup", "kiểm tra giúp", "kiem tra giup", "gửi giúp",
            "hoàn thiện", "hoan thien", "hoàn thành", "hoan thanh", "cập nhật", "cap nhat",
            "triển khai", "trien khai", "đôn đốc", "don doc", "phối hợp", "phoi hop",
            "đề nghị", "de nghi", "yêu cầu", "yeu cau", "nhờ anh", "nhờ em", "vui lòng",
            "báo cáo lại", "bao cao lai", "làm gấp", "lam gap", "chốt giúp", "chot giup",
            "rà soát", "ra soat", "chuẩn bị", "chuan bi", "giao cho", "phụ trách", "phu trach",
            "cần làm", "nhắc việc", "nhớ gửi", "nhớ kiểm tra", "bổ sung hồ sơ", "soạn công văn"
        ]
    },
    "VAT_TU": {
        "label": "Vật tư / Thiết bị",
        "icon": "🧱",
        "color": "#d97706",
        "base_score": 35,
        "keywords": [
            "vật tư", "vat tu", "nhập thép", "giao thép", "đặt thép", "coupler", "hdpe",
            "băng cản nước", "waterstop", "vữa không co ngót", "grout", "sika", "phụ gia",
            "cẩu tháp", "cau thap", "xe bơm", "máy đào", "trạm trộn", "bê tông smc",
            "tasago", "việt hưng", "viet hung", "tgn", "nhập kho", "xuất kho", "cấp hàng",
            "đặt hàng", "giao hàng", "chứng chỉ vật liệu", "mẫu vật tư", "thiếu vật tư"
        ]
    },
    "TAI_CHINH": {
        "label": "Thanh toán / HĐ / Claim",
        "icon": "💰",
        "color": "#0d9488",
        "base_score": 40,
        "keywords": [
            "thanh toán", "thanh toan", "tạm ứng", "tam ung", "quyết toán", "quyet toan",
            "ipc", "hstt", "bảo lãnh", "bao lanh", "phát sinh", "phat sinh", "claim", "eot",
            "hợp đồng", "hop dong", "phụ lục", "phu luc", "báo giá", "bao gia", "chào giá",
            "khối lượng", "khoi luong", "boq", "dự toán", "du toan", "thầu phụ", "thau phu",
            "tổ đội", "to doi", "giao khoán", "hóa đơn", "hoa don", "dòng tiền", "chi phí"
        ]
    },
    "SU_CO": {
        "label": "Sự cố / Rủi ro / ATLĐ",
        "icon": "🚨",
        "color": "#dc2626",
        "base_score": 48,
        "keywords": [
            "sự cố", "su co", "defect", "khiếm khuyết", "rỗ bê tông", "nứt", "thấm nước",
            "sai lệch", "lệch trục", "tạm dừng", "dừng thi công", "trễ tiến độ", "chậm tiến độ",
            "nghẽn", "vướng mắc", "vuong mac", "phạt hợp đồng", "cảnh báo", "khẩn cấp",
            "an toàn lao động", "atlđ", "atld", "hse", "pccc", "vi phạm an toàn", "mưa bão",
            "ngập nước", "sạt lở", "lún", "chuyển vị", "hư hỏng"
        ]
    },
    "TIEN_DO": {
        "label": "Tiến độ / Kế hoạch",
        "icon": "⏰",
        "color": "#ea580c",
        "base_score": 35,
        "keywords": [
            "tiến độ", "tien do", "kế hoạch", "ke hoach", "deadline", "hạn chót", "han chot",
            "trước ngày", "truoc ngay", "mốc tiến độ", "đường găng", "cam kết tiến độ",
            "cuốn chiếu", "kế hoạch tuần", "lịch thi công", "kịp tiến độ", "chậm mất"
        ]
    }
}

# Các mẫu tin nhắn rác / xã giao tuyệt đối không tạo việc
NOISE_EXACT_PATTERNS = [
    r"^(ok+|oke+|oki+|okay|okie|ok anh|ok em|ok chị|ok bạn|ok sếp|ok nha|ok nhé|ok ạ|ok rồi|ok luôn)$",
    r"^(dạ|da|vâng|vang|dạ vâng|dạ anh|dạ em|dạ rồi|dạ rõ|dạ ok|vâng ạ|rõ ạ|đã rõ|đã nhận|received|noted)$",
    r"^(cảm ơn|cam on|cám ơn|thanks|thank you|tks|ty|cảm ơn anh|cảm ơn em|cảm ơn sếp|cảm ơn mọi người)[!\.\s]*$",
    r"^(chào|hi|hello|alo|chào anh|chào em|chào cả nhà|chào buổi sáng|good morning|chúc ngủ ngon)[!\.\s]*$",
    r"^(\[?sticker\]?|\[?nhãn dán\]?|🏷️\s*\[nhãn dán biểu cảm\]|👍+|👌+|🙏+|❤️+|😂+|🤣+|👏+)$",
    r"^(hihi|haha|hehe|kk+|huhu|\.+|\?+|!+)$"
]

# Từ khóa nhận diện dự án (đồng bộ theo chuẩn gom_file_zalo_drive.py)
PROJECT_DETECT_RULES = [
    ("VST", ["vst", "vietstar", "việt star", "thnmc", "hố rác", "ho rac", "lò đốt", "lo dot", "hố xỉ", "hố rỉ", "sanfeng", "fqm", "vncc", "vcc", "novacons", "nvc", "smc", "tasago", "việt hưng", "zone 1", "zone 2", "zone 3", "bch"]),
    ("S.I.S HCM", ["sis", "s.i.s", "đức tài", "duc tai", "1c26tii"]),
    ("THHP", ["thhp", "hòa phát", "hoa phat", "hiệp phước", "hiep phuoc"]),
]

URGENT_KEYWORDS = [
    "gấp", "khẩn", "ngay lập tức", "ngay trong hôm nay", "hôm nay phải", "trễ hạn",
    "quá hạn", "dừng thi công", "sự cố", "phạt", "ncr", "khẩn cấp", "ưu tiên số 1",
    "@mr", "@hien", "@hiền", "anh hiền", "a hiền", "sếp hiền", "gđda"
]

DOC_CODE_REGEX = re.compile(
    r"\b(?:VST\.[A-Z0-9\.\-_]+|(?:RFI|RFA|MAS|SDS|MSS|OTS|NCR|CV|BBH|BBNT|BBLV|IPC|SI)[\-\.\s]?\d{2,4}(?:\.R\d{1,2})?)\b",
    re.IGNORECASE
)


def _find_data_dir() -> Path:
    """Định vị thư mục Data linh hoạt cho cả Windows Desktop và Render Cloud."""
    candidates = [
        Path(r"C:\QS_Hien\Data"),
        CURRENT_DIR / "Data",
        CURRENT_DIR.parent / "Data",
        CURRENT_DIR.parent.parent / "Data",
        CURRENT_DIR.parent.parent.parent / "Data",
        Path("/app/Data"),
        Path("/app"),
        CURRENT_DIR,
    ]
    for c in candidates:
        if c.is_dir() and (c / "user_personal_notes.json").exists():
            return c
    for c in candidates:
        if c.is_dir():
            return c
    return CURRENT_DIR


def get_notes_file() -> Path:
    return _find_data_dir() / "user_personal_notes.json"


def get_zalo_plans_file() -> Path:
    return _find_data_dir() / "zalo_work_plans.json"


def is_noise_message(text: str) -> bool:
    """Kiểm tra tin nhắn có phải tin tán gẫu/ngắn/rác không liên quan công việc."""
    if not text:
        return True
    cleaned = re.sub(r"\s+", " ", text).strip()
    low = cleaned.lower()

    if len(cleaned) < 5:
        return True

    for pat in NOISE_EXACT_PATTERNS:
        if re.match(pat, low, re.IGNORECASE):
            return True

    # Tin chỉ là mô tả nhãn dán / cuộc gọi nhỡ không kèm nội dung
    if low.startswith("🏷️") or low.startswith("📞"):
        return True

    return False


def detect_project_list(group_name: str = "", text: str = "") -> str:
    """Xác định dự án đích (VST, S.I.S HCM, THHP, Việc cần làm của tôi)."""
    combined = f"{group_name} {text}".lower()
    for list_name, kws in PROJECT_DETECT_RULES:
        if any(kw in combined for kw in kws):
            return list_name
    return "VST"


def extract_doc_codes(text: str) -> List[str]:
    """Trích xuất mã hồ sơ kỹ thuật (RFI-002, MAS-006, SDS.007.R01, MSS-005...)."""
    if not text:
        return []
    found = DOC_CODE_REGEX.findall(text)
    unique = []
    seen = set()
    for code in found:
        c_norm = code.strip().upper()
        if c_norm not in seen:
            seen.add(c_norm)
            unique.append(c_norm)
    return unique[:6]


def extract_deadline(text: str, now: Optional[datetime.datetime] = None) -> Tuple[str, str, bool]:
    """
    Trích xuất thời hạn chuẩn hóa từ văn bản tiếng Việt (hỗ trợ cả có dấu, không dấu và xuyên năm mới).
    Trả về: (due_display, due_iso_date, has_explicit_time)
    """
    if now is None:
        now = now_vn()
    if not text:
        return ("Trong tuần", "", False)

    t_low = " ".join(text.split()).lower()

    # 1. Tìm giờ cụ thể (14h, 14h30, 14:30, 8 giờ 30...)
    hour_str = ""
    m_hour = re.search(r"\b(\d{1,2})\s*(?:h|:|\s*giờ|\s*gio)\s*(\d{2})?\b", t_low)
    if m_hour:
        hh = int(m_hour.group(1))
        mm = m_hour.group(2) or "00"
        if 0 <= hh <= 23:
            hour_str = f"{hh:02d}h{mm}"

    # 2. Tìm ngày cụ thể dd/mm hoặc dd/mm/yyyy hoặc dd-mm (tự xử lý xuyên năm mới)
    target_date: Optional[datetime.date] = None
    explicit_date_str = ""
    m_date = re.search(r"(?:ngày|ngay|trước|truoc|hạn|han)?\s*\b(\d{1,2})[\/\-](\d{1,2})(?:[\/\-](\d{2,4}))?\b", t_low)
    if m_date:
        dd = int(m_date.group(1))
        mo = int(m_date.group(2))
        yy_raw = m_date.group(3)
        yy = int(yy_raw) if yy_raw else now.year
        if yy < 100:
            yy += 2000
        if 1 <= dd <= 31 and 1 <= mo <= 12:
            try:
                cand_date = datetime.date(yy, mo, dd)
                if not yy_raw and (now.date() - cand_date).days > 60:
                    cand_date = datetime.date(yy + 1, mo, dd)
                target_date = cand_date
                explicit_date_str = target_date.strftime("%d/%m/%Y")
            except ValueError:
                target_date = None

    # 3. Tìm ngày tương đối (cả có dấu và không dấu)
    rel_label = ""
    if target_date is None:
        if any(k in t_low for k in ("chiều nay", "chieu nay", "tối nay", "toi nay", "sáng nay", "sang nay", "hôm nay", "hom nay", "trong ngày", "trong ngay", "cuối ngày", "cuoi ngay")):
            target_date = now.date()
            if "sáng nay" in t_low or "sang nay" in t_low:
                rel_label = "Sáng nay"
            elif "chiều nay" in t_low or "chieu nay" in t_low:
                rel_label = "Chiều nay"
            elif "tối nay" in t_low or "toi nay" in t_low:
                rel_label = "Tối nay"
            else:
                rel_label = "Hôm nay"
        elif any(k in t_low for k in ("sáng mai", "sang mai", "chiều mai", "chieu mai", "tối mai", "toi mai", "ngày mai", "ngay mai")) or re.search(r"\bmai\b", t_low):
            target_date = now.date() + datetime.timedelta(days=1)
            if "sáng mai" in t_low or "sang mai" in t_low:
                rel_label = "Sáng mai"
            elif "chiều mai" in t_low or "chieu mai" in t_low:
                rel_label = "Chiều mai"
            else:
                rel_label = "Ngày mai"
        elif any(k in t_low for k in ("ngày kia", "ngay kia", "ngày mốt", "ngay mot")):
            target_date = now.date() + datetime.timedelta(days=2)
            rel_label = "Ngày kia"
        else:
            weekday_map = [
                (["thứ hai", "thu hai", "thứ 2", "thu 2", "t2"], 0, "Thứ 2"),
                (["thứ ba", "thu ba", "thứ 3", "thu 3", "t3"], 1, "Thứ 3"),
                (["thứ tư", "thu tu", "thứ 4", "thu 4", "t4"], 2, "Thứ 4"),
                (["thứ năm", "thu nam", "thứ 5", "thu 5", "t5"], 3, "Thứ 5"),
                (["thứ sáu", "thu sau", "thứ 6", "thu 6", "t6"], 4, "Thứ 6"),
                (["thứ bảy", "thu bay", "thứ 7", "thu 7", "t7"], 5, "Thứ 7"),
                (["chủ nhật", "chu nhat"], 6, "Chủ Nhật"),
            ]
            for kws, wd_idx, wd_label in weekday_map:
                if any(re.search(rf"\b{re.escape(kw)}\b", t_low) for kw in kws):
                    days_ahead = (wd_idx - now.weekday()) % 7
                    if days_ahead == 0:
                        days_ahead = 7
                    target_date = now.date() + datetime.timedelta(days=days_ahead)
                    rel_label = wd_label
                    break
            if target_date is None and any(k in t_low for k in ("tuần này", "tuan nay", "cuối tuần", "cuoi tuan")):
                days_to_sat = (5 - now.weekday()) % 7
                target_date = now.date() + datetime.timedelta(days=days_to_sat)
                rel_label = "Cuối tuần này"
            elif target_date is None and any(k in t_low for k in ("tuần sau", "tuan sau", "tuần tới", "tuan toi")):
                target_date = now.date() + datetime.timedelta(days=7)
                rel_label = "Tuần tới"

    # Tổng hợp hiển thị đẹp
    if target_date is not None:
        iso_str = target_date.strftime("%Y-%m-%d")
        d_short = target_date.strftime("%d/%m")
        parts = []
        if hour_str:
            parts.append(hour_str)
        if rel_label:
            parts.append(f"{rel_label} ({d_short})")
        elif explicit_date_str:
            parts.append(explicit_date_str)
        return (" ".join(parts), iso_str, True)

    if hour_str:
        return (f"{hour_str} Hôm nay ({now.strftime('%d/%m')})", now.strftime("%Y-%m-%d"), True)

    if any(k in t_low for k in ("gấp", "khẩn", "ngay")):
        return (f"Gấp - Hôm nay ({now.strftime('%d/%m')})", now.strftime("%Y-%m-%d"), True)

    return ("Hôm nay / Trong tuần", now.strftime("%Y-%m-%d"), False)


def extract_assignee(text: str, sender_name: str = "") -> str:
    """Trích xuất người phụ trách / bộ phận được giao việc."""
    if not text:
        return sender_name or "BCH Công trường"

    # 1. Tìm @mention trong Zalo
    m_at = re.findall(r"@([A-Za-zÀ-ỹ0-9\._\-\s]{2,28})", text)
    if m_at:
        cleaned = [x.strip().rstrip(".,;:") for x in m_at if x.strip()]
        if cleaned:
            return ", ".join(cleaned[:2])

    # 2. Tìm bộ phận / phòng ban chuyên trách
    dept_patterns = [
        (r"phòng\s+(?:qs|khối lượng)", "Phòng QS"),
        (r"phòng\s+(?:kỹ thuật|shop|bptc)", "Phòng Kỹ thuật / Shop"),
        (r"phòng\s+bim", "Phòng BIM"),
        (r"phòng\s+(?:hợp đồng|hđ|đấu thầu)", "Phòng Hợp đồng"),
        (r"phòng\s+(?:thiết kế|tk)", "Phòng Thiết kế"),
        (r"phòng\s+(?:vật tư|kho|mua hàng)", "Phòng Vật tư"),
        (r"\b(?:tvgs|fqm|vcc)\b", "TVGS (FQM/VCC)"),
        (r"\b(?:cđt|chủ đầu tư|vietstar|vncc)\b", "CĐT / TV QLDA"),
        (r"\b(?:qa/?qc|qc)\b", "Bộ phận QA/QC"),
        (r"\b(?:hse|an toàn|atlđ)\b", "Bộ phận ATLĐ/HSE"),
        (r"\b(?:trắc đạc)\b", "Tổ Trắc đạc"),
    ]
    t_low = text.lower()
    for pat, label in dept_patterns:
        if re.search(pat, t_low):
            return label

    # 3. Tìm tên kỹ sư/cán bộ sau 'anh/em/ks/mr/chị'
    m_person = re.search(
        r"\b(?:anh|a\.?|em|chị|ks\.?|mr\.?|ms\.?|ông)\s+([A-ZÀ-Ỹ][a-zà-ỹ]+(?:\s+[A-ZÀ-Ỹ][a-zà-ỹ]+)?)",
        text
    )
    if m_person:
        return m_person.group(0).strip()

    return sender_name or "BCH Công trường"


def extract_location(text: str) -> str:
    """Trích xuất địa điểm / hạng mục / khu vực thi công."""
    if not text:
        return ""
    m_zone = re.search(
        r"\b(zone\s*\d|phân khu\s*\d|hố rác|hố xỉ|hố rỉ|lò đốt|móng lò đốt|nhà máy chính|đài móng|vách\s*w\d|trục\s*[\(\)0-9A-Za-z\-]+|vp\s*ban\s*qlda|văn phòng\s*bch)\b",
        text,
        re.IGNORECASE
    )
    if m_zone:
        return m_zone.group(0).strip()
    m_loc = re.search(r"(?:tại|ở|khu vực|phòng họp)\s+([^,.\n;\(\)]{3,45})", text, re.IGNORECASE)
    if m_loc:
        return m_loc.group(1).strip()
    return ""


def _build_clean_title(text: str, category: str, doc_codes: List[str]) -> str:
    """Rút gọn nội dung tin nhắn thành tiêu đề công việc rõ ràng, dễ quét."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    best_line = ""

    # Ưu tiên dòng có từ khóa hành động/hồ sơ/họp
    cat_kws = WORK_CATEGORIES.get(category, {}).get("keywords", [])
    for line in lines:
        low = line.lower()
        if any(k in low for k in cat_kws) or any(c.lower() in low for c in doc_codes):
            best_line = line
            break
    if not best_line and lines:
        best_line = lines[0]

    # Làm sạch lời chào đầu dòng
    clean = re.sub(
        r"^(?:kính gửi[^:,\n]*[:,]?\s*|chào\s+(?:anh|em|mọi người|cả nhà|bch)[^:,\n]*[:,]?\s*|thông báo[:,]?\s*|nhờ\s+|vui lòng\s+|@[^\s]+\s*)",
        "",
        best_line,
        flags=re.IGNORECASE
    ).strip()
    clean = re.sub(r"^[-\*\•\d\.\s:]+", "", clean).strip()
    clean = re.sub(r"\s+", " ", clean)

    if len(clean) < 6:
        clean = " ".join(text.split())

    if len(clean) > 78:
        clean = clean[:75].rstrip() + "..."

    # Gắn mã hồ sơ vào đầu nếu tiêu đề chưa có
    if doc_codes and doc_codes[0].lower() not in clean.lower():
        prefix = f"[{doc_codes[0]}] "
        if len(prefix) + len(clean) <= 88:
            clean = prefix + clean

    return clean


def _suggest_steps_by_category(category: str, doc_codes: List[str]) -> List[str]:
    """Sinh 2-3 bước hành động chuyên ngành xây dựng theo nhóm công việc."""
    code_hint = f" ({', '.join(doc_codes[:2])})" if doc_codes else ""
    mapping = {
        "HOP": [
            "Xác nhận thành phần tham dự và chuẩn bị số liệu/bản vẽ liên quan trước giờ họp 30 phút.",
            "Ghi nhận các quyết định chốt trong cuộc họp thành đầu việc (Action Items) và ấn định người chịu trách nhiệm."
        ],
        "NGHIEM_THU": [
            "Kiểm tra nghiệm thu nội bộ (thép, cốp pha, độ sụt, vệ sinh mạch ngừng) trước khi mời TVGS.",
            "Chụp ảnh lưu vết hiện trường và hoàn thiện biên bản nghiệm thu chuyển bước ngay trong ngày."
        ],
        "HO_SO": [
            f"Rà soát nội dung kỹ thuật và kiểm tra chéo hồ sơ{code_hint} trước khi phát hành/phản hồi.",
            "Theo dõi mốc thời hạn phản hồi của TVGS/CĐT (Time-bar) để không ảnh hưởng đường găng."
        ],
        "VAT_TU": [
            "Đối chiếu chứng chỉ CO/CQ, khối lượng giao nhận thực tế và cấp phối được duyệt.",
            "Xác nhận lịch nhập hàng với kho công trường và bố trí mặt bằng tập kết/cẩu tháp."
        ],
        "TAI_CHINH": [
            "Kiểm tra đối chiếu điều khoản Hợp đồng, khối lượng BOQ và hồ sơ chứng từ làm cơ sở pháp lý.",
            "Cập nhật tiến độ thanh toán/phát sinh vào bảng theo dõi dòng tiền GĐDA."
        ],
        "SU_CO": [
            "Khoanh vùng ngay hiện trường, đánh giá mức độ ảnh hưởng chất lượng/ATLĐ và chụp ảnh hiện trạng.",
            "Lập phương án khắc phục kỹ thuật gửi TVGS/CĐT và ghi nhận nhật ký để phòng ngừa tranh chấp."
        ],
        "TIEN_DO": [
            "Đối chiếu mốc yêu cầu với Master Schedule để xác định tác động lên đường găng (Critical Path).",
            "Phân bổ bổ sung nhân lực/thiết bị nếu có nguy cơ chậm mốc cam kết."
        ]
    }
    return mapping.get(category, [
        "Xác nhận lại phạm vi công việc, người phụ trách và thời hạn hoàn thành rõ ràng.",
        "Theo dõi kết quả thực hiện và cập nhật trạng thái vào Sổ tay Su Su."
    ])


def analyze_work_message(
    text: str,
    group_name: str = "Nhóm Zalo",
    sender_name: str = "Thành viên",
    recent_context: str = "",
    source: str = "Zalo Web"
) -> Dict[str, Any]:
    """
    Phân tích 1 tin nhắn Zalo để xác định xem có liên quan đến công việc không
    và trích xuất đầy đủ thông tin để lên kế hoạch.
    """
    raw_text = (text or "").strip()
    if is_noise_message(raw_text):
        return {
            "is_work_related": False,
            "work_score": 0,
            "reason": "Tin nhắn ngắn hoặc tán gẫu/phản hồi không chứa đầu việc."
        }

    combined_low = f"{group_name} {raw_text}".lower()
    text_low = raw_text.lower()

    # Chấm điểm từng nhóm công việc
    cat_scores: Dict[str, int] = {}
    matched_kws_all: List[str] = []

    for cat_key, cfg in WORK_CATEGORIES.items():
        hits = [kw for kw in cfg["keywords"] if kw in text_low]
        if hits:
            score = cfg["base_score"] + min(25, (len(hits) - 1) * 10)
            cat_scores[cat_key] = score
            matched_kws_all.extend(hits[:3])

    doc_codes = extract_doc_codes(raw_text)
    due_display, due_iso, has_time = extract_deadline(raw_text)
    location = extract_location(raw_text)
    assignee = extract_assignee(raw_text, sender_name)
    project_list = detect_project_list(group_name, raw_text)

    # Xác định nhóm chính
    if cat_scores:
        primary_cat = max(cat_scores.items(), key=lambda x: x[1])[0]
        work_score = cat_scores[primary_cat]
    else:
        primary_cat = "GIAO_VIEC"
        work_score = 0

    # Điểm cộng ngữ cảnh & tính hành động
    if doc_codes:
        work_score += 25
        if primary_cat == "GIAO_VIEC" and not cat_scores:
            primary_cat = "HO_SO"
    if has_time:
        work_score += 18
    if location:
        work_score += 10

    is_mention_gdda = any(k in text_low for k in ("@mr", "@hien", "@hiền", "anh hiền", "a hiền", "sếp hiền", "gđda"))
    is_urgent_kw = any(k in text_low for k in URGENT_KEYWORDS)
    if is_mention_gdda:
        work_score += 25
    elif is_urgent_kw:
        work_score += 15

    # Điểm cộng nếu nằm trong nhóm dự án công trường
    is_work_group = any(
        kw in (group_name or "").lower()
        for _, kws in PROJECT_DETECT_RULES
        for kw in kws
    ) or any(w in (group_name or "").lower() for w in ("dự án", "du an", "công trường", "bch", "kỹ thuật", "qs", "shop", "bim", "hợp đồng", "tvgs"))
    if is_work_group and work_score > 0:
        work_score += 12

    work_score = min(100, work_score)
    is_work_related = work_score >= 35

    if not is_work_related:
        return {
            "is_work_related": False,
            "work_score": work_score,
            "reason": "Chưa đủ dấu hiệu đầu việc/hành động cần lập kế hoạch."
        }

    # Xác định mức ưu tiên
    if is_mention_gdda or primary_cat == "SU_CO" or (is_urgent_kw and (has_time or primary_cat in ("HOP", "NGHIEM_THU", "HO_SO"))):
        priority = "P1_KHAN"
        priority_label = "🔴 KHẨN CẤP (P1)"
        auto_plan_recommended = True
    elif primary_cat in ("HOP", "NGHIEM_THU", "HO_SO", "TAI_CHINH") or has_time or work_score >= 60:
        priority = "P2_QUAN_TRONG"
        priority_label = "🟠 QUAN TRỌNG (P2)"
        auto_plan_recommended = primary_cat in ("HOP", "NGHIEM_THU")
    else:
        priority = "P3_THEO_DOI"
        priority_label = "🔵 THEO DÕI (P3)"
        auto_plan_recommended = False

    cat_meta = WORK_CATEGORIES[primary_cat]
    clean_title = _build_clean_title(raw_text, primary_cat, doc_codes)
    plan_title = f"[{cat_meta['icon']} {project_list}] {clean_title}"

    # Sinh fingerprint ổn định để chống trùng lặp
    fp_raw = f"{group_name.lower()}|{primary_cat}|{clean_title[:45].lower()}|{due_iso}"
    fingerprint = hashlib.md5(fp_raw.encode("utf-8")).hexdigest()[:12]

    now_str = now_vn().strftime("%d/%m/%Y %H:%M")
    steps = _suggest_steps_by_category(primary_cat, doc_codes)

    return {
        "is_work_related": True,
        "work_score": work_score,
        "fingerprint": fingerprint,
        "category": primary_cat,
        "category_label": cat_meta["label"],
        "category_icon": cat_meta["icon"],
        "category_color": cat_meta["color"],
        "priority": priority,
        "priority_label": priority_label,
        "auto_plan_recommended": auto_plan_recommended,
        "is_mention_gdda": is_mention_gdda,
        "project_list": project_list,
        "title": plan_title,
        "clean_title": clean_title,
        "assignee": assignee,
        "due_date": due_display,
        "due_iso": due_iso,
        "location": location,
        "doc_codes": doc_codes,
        "matched_keywords": list(dict.fromkeys(matched_kws_all))[:6],
        "suggested_steps": steps,
        "source": source,
        "group": group_name,
        "sender": sender_name,
        "raw_text": raw_text[:600],
        "recent_context": (recent_context or "")[:450],
        "detected_at": now_str,
    }


def _call_gemini_json(prompt: str, timeout: int = 24, max_tokens: int = 4096) -> Optional[Dict[str, Any]]:
    """Gọi nhanh Gemini 3.1 Flash Lite / 3.5 Flash Lite để trích xuất JSON kế hoạch (tự fallback key nếu 401)."""
    try:
        try:
            from consult_expert import get_candidate_gemini_keys, ULTRA_MODELS_PRIORITY
        except ImportError:
            from qshien.desktop_assistant.consult_expert import get_candidate_gemini_keys, ULTRA_MODELS_PRIORITY
    except Exception:
        return None

    candidate_keys = get_candidate_gemini_keys()
    if not candidate_keys:
        return None

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.15,
            "topP": 0.9,
            "maxOutputTokens": max_tokens
        }
    }

    models_to_try = list(ULTRA_MODELS_PRIORITY[:3]) if ULTRA_MODELS_PRIORITY else ["gemini-3.1-flash-lite", "gemini-3.5-flash-lite"]
    for api_key in candidate_keys:
        key_invalid = False
        for model_name in models_to_try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={api_key}"
            try:
                if requests is not None:
                    resp = requests.post(url, json=payload, timeout=timeout)
                    if resp.status_code in (401, 403):
                        key_invalid = True
                        break
                    if resp.status_code != 200:
                        continue
                    data = resp.json()
                else:
                    req = urllib.request.Request(
                        url,
                        data=json.dumps(payload).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST"
                    )
                    with urllib.request.urlopen(req, timeout=timeout) as r:
                        if r.status != 200:
                            continue
                        data = json.loads(r.read().decode("utf-8", errors="replace"))

                cands = data.get("candidates", [])
                if not cands:
                    continue
                parts = cands[0].get("content", {}).get("parts", [])
                if not parts or "text" not in parts[0]:
                    continue
                raw = parts[0]["text"].strip()
                raw = re.sub(r"^```(?:json)?\s*", "", raw)
                raw = re.sub(r"\s*```$", "", raw)
                try:
                    return json.loads(raw)
                except Exception:
                    m = re.search(r"\{[\s\S]*\}", raw)
                    if m:
                        return json.loads(m.group(0))
            except Exception:
                continue
        if not key_invalid:
            break
    return None


def _normalize_ai_plan_items(
    raw_items: List[Dict[str, Any]],
    group_name: str,
    project_hint: str,
    total_scanned: int,
    max_items: int = 25
) -> List[Dict[str, Any]]:
    """Chuẩn hóa danh sách đầu việc từ AI thành schema thống nhất của Su Su (kèm chuẩn hóa due_iso cho Google Tasks)."""
    now = now_vn()
    normalized: List[Dict[str, Any]] = []
    seen_fp = set()

    for it in (raw_items or [])[:max_items]:
        if not isinstance(it, dict):
            continue
        cat = str(it.get("category") or "GIAO_VIEC").upper()
        if cat not in WORK_CATEGORIES:
            cat = "GIAO_VIEC"
        cat_meta = WORK_CATEGORIES[cat]
        pri = str(it.get("priority") or "P2_QUAN_TRONG").upper()
        if pri not in ("P1_KHAN", "P2_QUAN_TRONG", "P3_THEO_DOI"):
            pri = "P2_QUAN_TRONG"
        pri_label = {
            "P1_KHAN": "🔴 KHẨN CẤP (P1)",
            "P2_QUAN_TRONG": "🟠 QUAN TRỌNG (P2)",
            "P3_THEO_DOI": "🔵 THEO DÕI (P3)"
        }[pri]

        proj = str(it.get("project_list") or project_hint or "VST").strip()
        clean_t = str(it.get("title") or "").strip()
        if not clean_t:
            continue

        due_d = str(it.get("due_date") or "Trong tuần").strip()
        _, parsed_iso, _ = extract_deadline(due_d, now=now)
        due_iso = str(it.get("due_iso") or parsed_iso or now.strftime("%Y-%m-%d")).strip()
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", due_iso):
            due_iso = parsed_iso or now.strftime("%Y-%m-%d")

        fp = hashlib.md5(f"{group_name}|{cat}|{clean_t[:45]}".lower().encode("utf-8")).hexdigest()[:12]
        if fp in seen_fp:
            continue
        seen_fp.add(fp)

        doc_codes = it.get("doc_codes") if isinstance(it.get("doc_codes"), list) else extract_doc_codes(f"{clean_t} {it.get('notes', '')}")
        normalized.append({
            "is_work_related": True,
            "work_score": 92 if pri == "P1_KHAN" else (76 if pri == "P2_QUAN_TRONG" else 58),
            "fingerprint": fp,
            "category": cat,
            "category_label": cat_meta["label"],
            "category_icon": cat_meta["icon"],
            "category_color": cat_meta["color"],
            "priority": pri,
            "priority_label": pri_label,
            "project_list": proj,
            "title": f"[{cat_meta['icon']} {proj}] {clean_t}",
            "clean_title": clean_t,
            "assignee": str(it.get("assignee") or "BCH Công trường"),
            "due_date": due_d,
            "due_iso": due_iso,
            "location": str(it.get("location") or ""),
            "doc_codes": doc_codes,
            "suggested_steps": _suggest_steps_by_category(cat, doc_codes),
            "raw_text": str(it.get("notes") or clean_t)[:600],
            "group": group_name,
            "sender": f"Hội thoại Zalo ({total_scanned} tin)",
            "source": "Zalo AI Thread Scan",
            "detected_at": now.strftime("%d/%m/%Y %H:%M")
        })

    # Sắp xếp ưu tiên P1 -> P2 -> P3
    pri_rank = {"P1_KHAN": 0, "P2_QUAN_TRONG": 1, "P3_THEO_DOI": 2}
    normalized.sort(key=lambda x: pri_rank.get(x.get("priority", "P2_QUAN_TRONG"), 1))
    return normalized


def _analyze_chunk_with_gemini(
    group_name: str,
    chunk_msgs: List[Dict[str, str]],
    chunk_idx: int,
    total_chunks: int,
    today_str: str,
    project_hint: str,
    max_items_per_chunk: int = 10
) -> Optional[Dict[str, Any]]:
    """Phân tích 1 lô tin nhắn (tối đa ~120 tin có nghĩa) bằng Gemini Flash Lite."""
    transcript = "\n".join(
        f"[{i+1}][{m['time']}] {m['sender']}: {m['text'][:320]}"
        for i, m in enumerate(chunk_msgs)
    )
    chunk_tag = f"(Phần {chunk_idx}/{total_chunks} theo thứ tự thời gian từ cũ đến mới)" if total_chunks > 1 else ""
    prompt = f"""Bạn là Su Su - Trợ lý Điều phối Dự án Xây dựng cho Giám đốc Dự án (Kỹ sư Hiền).
Hôm nay là: {today_str}.
Nhóm Zalo: "{group_name}" (Dự án dự đoán: {project_hint}) {chunk_tag}.

Dưới đây là {len(chunk_msgs)} tin nhắn trong nhóm Zalo:
{transcript}

NHIỆM VỤ:
Đọc kỹ toàn bộ hội thoại, BỎ QUA tin tán gẫu/chào hỏi/xác nhận rỗng, trích xuất các ĐẦU VIỆC CÔNG VIỆC CẦN LÊN KẾ HOẠCH (gom nhiều tin trao đổi về cùng 1 chủ đề thành 1 đầu việc dứt khoát; nếu tin nhắn phía sau xác nhận đầu việc đã hoàn thành xong dứt điểm thì KHÔNG đưa vào việc cần làm nữa, chỉ nhắc ngắn trong summary).

Trả về JSON THUẦN TÚY đúng cấu trúc sau:
{{
  "thread_summary": "Tóm tắt súc tích 2-3 câu về các nội dung công việc chính và tiến độ trong đoạn chat",
  "items": [
    {{
      "title": "Tên công việc ngắn gọn, rõ hành động (dưới 75 ký tự)",
      "category": "HOP | NGHIEM_THU | HO_SO | GIAO_VIEC | VAT_TU | TAI_CHINH | SU_CO | TIEN_DO",
      "priority": "P1_KHAN | P2_QUAN_TRONG | P3_THEO_DOI",
      "project_list": "VST | S.I.S HCM | THHP | Việc cần làm của tôi",
      "assignee": "Người/bộ phận phụ trách",
      "due_date": "Thời hạn cụ thể (VD: 14h00 16/12/2026 hoặc Hôm nay 15/12)",
      "due_iso": "YYYY-MM-DD (nếu xác định được, không rõ để rỗng)",
      "location": "Khu vực/hạng mục nếu có",
      "doc_codes": ["Mã hồ sơ nếu có"],
      "notes": "Ghi chú chi tiết, căn cứ trao đổi, diễn biến mới nhất và hành động cần làm"
    }}
  ]
}}
Tối đa {max_items_per_chunk} đầu việc quan trọng nhất. Nếu không có việc nào thì trả về "items": []."""

    return _call_gemini_json(prompt, timeout=24, max_tokens=4096)


def analyze_conversation_thread(
    group_name: str,
    messages: List[Dict[str, str]],
    use_ai: bool = True,
    max_messages: int = 1000,
    progress_cb: Optional[Any] = None
) -> Dict[str, Any]:
    """
    Đọc chuỗi hội thoại Zalo quy mô lớn (lên tới 1.000+ tin nhắn) và lập Bảng Kế Hoạch Hành Động.
    - <= 120 tin sau lọc rác: gọi trực tiếp 1 lượt Gemini Flash Lite (tối đa 15 đầu việc).
    - > 120 tin sau lọc rác (VD: 200-1.000 tin): chạy kiến trúc Map-Reduce song song (ThreadPoolExecutor 4 luồng)
      rồi tổng hợp khử trùng lặp, đối chiếu trạng thái mới nhất (tối đa 25 đầu việc).
    - Hỗ trợ progress_cb(stage, detail, pct) để báo tiến độ trực tiếp về giao diện Zalo Web.
    """
    def _emit(stage: str, detail: str, pct: int) -> None:
        if progress_cb:
            try:
                progress_cb(stage, detail, pct)
            except Exception:
                pass

    group_name = re.sub(r"[\u00a0\s]+", " ", str(group_name or "Nhóm Zalo")).strip()
    now = now_vn()
    today_str = now.strftime("%d/%m/%Y (%A)")
    cap = max(30, min(int(max_messages or 1000), 1500))
    raw_slice = (messages or [])[-cap:]
    raw_count = len(raw_slice)
    _emit("filtering", f"Đang lọc rác & khử trùng lặp trên {raw_count} tin nhắn...", 10)

    # Khử trùng lặp và lọc rác giữ nguyên thứ tự thời gian (cũ -> mới)
    clean_msgs: List[Dict[str, str]] = []
    seen_keys = set()
    for m in raw_slice:
        if not isinstance(m, dict):
            continue
        txt = (m.get("text") or "").strip()
        if not txt or is_noise_message(txt):
            continue
        sender = (m.get("sender") or "Thành viên").strip()
        t_str = (m.get("time") or "").strip()
        dedup_k = f"{sender}|{t_str}|{txt[:80]}".lower()
        if dedup_k in seen_keys:
            continue
        seen_keys.add(dedup_k)
        clean_msgs.append({
            "sender": sender,
            "time": t_str,
            "text": txt[:450]
        })

    if not clean_msgs:
        return {
            "ok": True,
            "group": group_name,
            "engine": "none",
            "raw_messages": raw_count,
            "scanned_messages": 0,
            "chunks_processed": 0,
            "thread_summary": f"Đã đọc {raw_count} tin nhắn nhưng không phát hiện nội dung công việc nào cần lập kế hoạch.",
            "items": []
        }

    sample_text = " ".join(m["text"] for m in clean_msgs[-40:])
    project_hint = detect_project_list(group_name, sample_text)

    # =========================================================================
    # CHẾ ĐỘ AI GEMINI: SINGLE-PASS (<=120 tin) HOẶC MAP-REDUCE SONG SONG (<=1000+ tin)
    # =========================================================================
    if use_ai:
        CHUNK_SIZE = 120
        if len(clean_msgs) <= CHUNK_SIZE:
            _emit("ai_single", f"Đang phân tích {len(clean_msgs)} tin công việc bằng Gemini 3.1 Flash Lite...", 35)
            ai_res = _analyze_chunk_with_gemini(
                group_name=group_name,
                chunk_msgs=clean_msgs,
                chunk_idx=1,
                total_chunks=1,
                today_str=today_str,
                project_hint=project_hint,
                max_items_per_chunk=15
            )
            if ai_res and isinstance(ai_res.get("items"), list):
                norm_items = _normalize_ai_plan_items(
                    ai_res["items"], group_name, project_hint, raw_count, max_items=15
                )
                return {
                    "ok": True,
                    "group": group_name,
                    "engine": "gemini-ai",
                    "raw_messages": raw_count,
                    "scanned_messages": len(clean_msgs),
                    "chunks_processed": 1,
                    "thread_summary": str(ai_res.get("thread_summary") or f"Đã phân tích {raw_count} tin nhắn ({len(clean_msgs)} tin công việc) từ nhóm {group_name}."),
                    "items": norm_items
                }
        else:
            # PHA MAP: Chia tối đa 9 lô (mỗi lô ~120 tin có nghĩa), chạy song song 4 luồng
            chunks: List[List[Dict[str, str]]] = [
                clean_msgs[i:i + CHUNK_SIZE] for i in range(0, len(clean_msgs), CHUNK_SIZE)
            ]
            if len(chunks) > 9:
                # Nếu quá nhiều lô, tăng kích thước lô để giữ <= 9 lượt gọi
                dyn_size = (len(clean_msgs) + 8) // 9
                chunks = [clean_msgs[i:i + dyn_size] for i in range(0, len(clean_msgs), dyn_size)]

            total_chunks = len(chunks)
            chunk_outputs: Dict[int, Dict[str, Any]] = {}
            completed_chunks = 0
            _emit("ai_map", f"Bắt đầu AI Map song song {total_chunks} lô ({len(clean_msgs)}/{raw_count} tin có nghĩa)...", 20)

            with ThreadPoolExecutor(max_workers=min(4, total_chunks)) as pool:
                future_map = {
                    pool.submit(
                        _analyze_chunk_with_gemini,
                        group_name,
                        ch,
                        idx + 1,
                        total_chunks,
                        today_str,
                        project_hint,
                        8
                    ): idx
                    for idx, ch in enumerate(chunks)
                }
                for fut in as_completed(future_map):
                    idx = future_map[fut]
                    completed_chunks += 1
                    pct_now = 20 + int((completed_chunks / total_chunks) * 52)
                    _emit("ai_map", f"AI Map hoàn tất lô {completed_chunks}/{total_chunks} ({len(clean_msgs)} tin có nghĩa)...", pct_now)
                    try:
                        out = fut.result()
                        if out and isinstance(out, dict):
                            chunk_outputs[idx] = out
                    except Exception as ex_ch:
                        print(f"[WorkPlanner Map Chunk {idx+1} Error] {ex_ch}")

            if chunk_outputs:
                _emit("ai_reduce", f"AI Reduce đang tổng hợp & khử trùng lặp từ {total_chunks} lô...", 76)
                ordered_summaries = []
                candidate_items = []
                for idx in sorted(chunk_outputs.keys()):
                    co = chunk_outputs[idx]
                    sm = str(co.get("thread_summary") or "").strip()
                    if sm:
                        ordered_summaries.append(f"Giai đoạn {idx+1}/{total_chunks}: {sm}")
                    for it in (co.get("items") or []):
                        if isinstance(it, dict):
                            it_copy = dict(it)
                            it_copy["_stage"] = f"{idx+1}/{total_chunks}"
                            candidate_items.append(it_copy)

                # PHA REDUCE: Tổng hợp, khử trùng lặp, đối soát tiến độ mới nhất thành 1 Kế hoạch tổng thể
                reduce_prompt = f"""Bạn là Su Su - Trợ lý Điều phối Cấp Cao cho Giám đốc Dự án Xây dựng (Kỹ sư Hiền).
Hôm nay là: {today_str}.
Nhóm Zalo: "{group_name}" (Dự án: {project_hint}).
Hệ thống vừa đọc tổng cộng {raw_count} tin nhắn lịch sử ({len(clean_msgs)} tin có nội dung, chia thành {total_chunks} giai đoạn từ cũ đến mới).

TÓM TẮT CÁC GIAI ĐOẠN (từ cũ nhất -> mới nhất):
{chr(10).join(ordered_summaries)}

DANH SÁCH CÁC ĐẦU VIỆC ỨNG VIÊN TRÍCH TỪ CÁC GIAI ĐOẠN:
{json.dumps(candidate_items, ensure_ascii=False)}

NHIỆM VỤ TỔNG HỢP (REDUCE):
1. Hợp nhất các đầu việc trùng chủ đề/cùng mã hồ sơ thành 1 đầu việc duy nhất, lấy thông tin và thời hạn MỚI NHẤT.
2. Loại bỏ các đầu việc cũ đã được các giai đoạn sau xác nhận hoàn thành xong; ưu tiên các đầu việc CÒN TỒN ĐỌNG, SẮP ĐẾN HẠN, hoặc MỚI PHÁT SINH.
3. Sắp xếp theo mức độ ưu tiên: P1_KHAN (khẩn cấp/đường găng/sự cố/họp sắp tới) -> P2_QUAN_TRONG -> P3_THEO_DOI.
4. Trả về JSON THUẦN TÚY (tối đa 25 đầu việc quan trọng nhất):
{{
  "thread_summary": "Bản tóm tắt điều hành 3-4 câu bao quát toàn bộ {raw_count} tin nhắn (việc đã chốt, điểm nghẽn nổi bật, ưu tiên hiện tại)",
  "items": [
    {{
      "title": "Tên công việc ngắn gọn, rõ hành động (dưới 75 ký tự)",
      "category": "HOP | NGHIEM_THU | HO_SO | GIAO_VIEC | VAT_TU | TAI_CHINH | SU_CO | TIEN_DO",
      "priority": "P1_KHAN | P2_QUAN_TRONG | P3_THEO_DOI",
      "project_list": "VST | S.I.S HCM | THHP | Việc cần làm của tôi",
      "assignee": "Người/bộ phận phụ trách",
      "due_date": "Thời hạn cụ thể",
      "due_iso": "YYYY-MM-DD",
      "location": "Khu vực/hạng mục",
      "doc_codes": ["Mã hồ sơ"],
      "notes": "Diễn biến tổng hợp & hành động cần triển khai"
    }}
  ]
}}"""

                reduced = _call_gemini_json(reduce_prompt, timeout=30, max_tokens=4096)
                if reduced and isinstance(reduced.get("items"), list):
                    norm_items = _normalize_ai_plan_items(
                        reduced["items"], group_name, project_hint, raw_count, max_items=25
                    )
                    return {
                        "ok": True,
                        "group": group_name,
                        "engine": f"gemini-map-reduce ({total_chunks} lô)",
                        "raw_messages": raw_count,
                        "scanned_messages": len(clean_msgs),
                        "chunks_processed": total_chunks,
                        "thread_summary": str(reduced.get("thread_summary") or " ".join(ordered_summaries[-2:])),
                        "items": norm_items
                    }

                # Nếu Reduce timeout, vẫn trả về bản gộp trực tiếp từ các lô Map!
                norm_fallback = _normalize_ai_plan_items(
                    candidate_items, group_name, project_hint, raw_count, max_items=25
                )
                return {
                    "ok": True,
                    "group": group_name,
                    "engine": f"gemini-map-only ({total_chunks} lô)",
                    "raw_messages": raw_count,
                    "scanned_messages": len(clean_msgs),
                    "chunks_processed": total_chunks,
                    "thread_summary": " | ".join(ordered_summaries[-3:]),
                    "items": norm_fallback
                }

    # Fallback Rule Engine (siêu nhanh, hoạt động cả khi offline)
    rule_items: List[Dict[str, Any]] = []
    seen_fp = set()
    for m in reversed(clean_msgs):
        res = analyze_work_message(
            text=m["text"],
            group_name=group_name,
            sender_name=m["sender"],
            source="Zalo Thread Scan"
        )
        if res.get("is_work_related") and res["fingerprint"] not in seen_fp:
            seen_fp.add(res["fingerprint"])
            rule_items.append(res)
        if len(rule_items) >= 20:
            break

    rule_items.reverse()
    summary_txt = (
        f"Đã quét {raw_count} tin nhắn ({len(clean_msgs)} tin có nội dung), phát hiện {len(rule_items)} đầu việc trong nhóm {group_name}."
        if rule_items else
        f"Đã quét {raw_count} tin nhắn trong nhóm {group_name}, chưa thấy đầu việc mới cần lên kế hoạch."
    )
    return {
        "ok": True,
        "group": group_name,
        "engine": "rule-engine",
        "raw_messages": raw_count,
        "scanned_messages": len(clean_msgs),
        "chunks_processed": 1,
        "thread_summary": summary_txt,
        "items": rule_items
    }


# =============================================================================
# LƯU TRỮ & ĐỒNG BỘ 3 CHIỀU (LOCAL JSON + ZALO INBOX + GOOGLE SHEETS WEBHOOK)
# =============================================================================

def _load_json_safe(path: Path, default: Any) -> Any:
    if path.exists():
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception as e:
            print(f"[WorkPlanner] WARN đọc {path}: {e}")
    return default


def _save_json_safe(path: Path, data: Any) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return True
    except Exception as e:
        print(f"[WorkPlanner] WARN ghi {path}: {e}")
        return False


def sync_tasks_to_google_sync(
    tasks: List[Dict[str, Any]],
    webhook_url: str = "",
    sync_google_tasks: bool = True,
    timeout: int = 20
) -> Dict[str, Any]:
    """
    Đẩy đồng bộ CÓ XÁC NHẬN lên Google Sheets + Google Tasks THẬT (qua Apps Script Webhook).
    Trả về chi tiết: gsheet_ok, sheet_url, gtasks_enabled, gtasks_synced, gtasks_url, message.
    """
    notes_path = get_notes_file()
    notes_data = _load_json_safe(notes_path, {})
    gs_cfg = notes_data.get("gsheet_config") or {}
    url = (webhook_url or gs_cfg.get("webhook_url") or DEFAULT_GSHEET_WEBHOOK or "").strip()

    base_result: Dict[str, Any] = {
        "gsheet_ok": False,
        "sheet_url": gs_cfg.get("sheet_url") or (f"https://docs.google.com/spreadsheets/d/{gs_cfg['sheet_id']}/edit" if gs_cfg.get("sheet_id") else ""),
        "sheet_id": gs_cfg.get("sheet_id", ""),
        "gtasks_url": "https://tasks.google.com",
        "gtasks_enabled": bool(gs_cfg.get("gtasks_enabled", False)),
        "gtasks_synced": 0,
        "gtasks_created": 0,
        "gtasks_updated": 0,
        "script_version": gs_cfg.get("script_version", "1.0"),
        "synced_count": 0,
        "message": ""
    }

    if not url or not url.startswith("http"):
        base_result["message"] = "Chưa cấu hình URL Webhook Google Sheet."
        return base_result

    payload = {
        "action": "sync_tasks",
        "sync_google_tasks": bool(sync_google_tasks),
        "timestamp": now_vn().strftime("%d/%m/%Y %H:%M:%S"),
        "tasks": tasks
    }

    try:
        res_json: Dict[str, Any] = {}
        if requests is not None:
            resp = requests.post(url, json=payload, timeout=timeout)
            if resp.status_code != 200:
                base_result["message"] = f"Google Webhook trả HTTP {resp.status_code}"
                return base_result
            try:
                res_json = resp.json()
            except Exception:
                res_json = {"status": "success", "message": resp.text[:160]}
        else:
            req = urllib.request.Request(
                url,
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": "SuSu-WorkPlanner/2.1"},
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=timeout) as r:
                if r.status != 200:
                    base_result["message"] = f"Google Webhook trả HTTP {r.status}"
                    return base_result
                raw_txt = r.read().decode("utf-8", errors="replace")
                try:
                    res_json = json.loads(raw_txt)
                except Exception:
                    res_json = {"status": "success", "message": raw_txt[:160]}

        ok = res_json.get("status") != "error"
        base_result["gsheet_ok"] = ok
        base_result["synced_count"] = int(res_json.get("count") or len(tasks))
        base_result["script_version"] = str(res_json.get("version") or "1.0")
        if res_json.get("sheet_url"):
            base_result["sheet_url"] = str(res_json["sheet_url"])
        if res_json.get("sheet_id"):
            base_result["sheet_id"] = str(res_json["sheet_id"])
        if res_json.get("gtasks_url"):
            base_result["gtasks_url"] = str(res_json["gtasks_url"])

        base_result["gtasks_enabled"] = bool(res_json.get("gtasks_enabled", False))
        base_result["gtasks_synced"] = int(res_json.get("gtasks_synced") or 0)
        base_result["gtasks_created"] = int(res_json.get("gtasks_created") or 0)
        base_result["gtasks_updated"] = int(res_json.get("gtasks_updated") or 0)
        base_result["message"] = str(res_json.get("message") or ("Đã đồng bộ Google Sheet thành công" if ok else "Lỗi đồng bộ"))

        # Lưu ngược metadata sheet_url + google_task_id vào user_personal_notes.json
        mapping = res_json.get("gtasks_mapping") if isinstance(res_json.get("gtasks_mapping"), dict) else {}
        with _IO_LOCK:
            nd = _load_json_safe(notes_path, {})
            if isinstance(nd, dict):
                gcfg = nd.setdefault("gsheet_config", {})
                gcfg["webhook_url"] = url
                gcfg["auto_sync"] = True
                if base_result["sheet_url"]:
                    gcfg["sheet_url"] = base_result["sheet_url"]
                if base_result["sheet_id"]:
                    gcfg["sheet_id"] = base_result["sheet_id"]
                gcfg["gtasks_enabled"] = base_result["gtasks_enabled"]
                gcfg["script_version"] = base_result["script_version"]
                gcfg["last_sync_time"] = now_vn().strftime("%H:%M %d/%m")
                gcfg["last_sync_status"] = "OK" if ok else "ERROR"

                if mapping:
                    for t in nd.get("tasks", []):
                        tid = str(t.get("id") or "")
                        if tid in mapping and isinstance(mapping[tid], dict):
                            t["google_task_id"] = mapping[tid].get("google_task_id", "")
                            t["google_tasklist_id"] = mapping[tid].get("google_tasklist_id", "")
                            t["synced_google_tasks"] = True
                if ok:
                    for t in nd.get("tasks", []):
                        t["synced_google_sheet"] = True
                _save_json_safe(notes_path, nd)

        return base_result
    except Exception as ex:
        base_result["message"] = f"Không thể kết nối Google Webhook: {ex}"
        return base_result


def sync_tasks_to_gsheet_async(tasks: List[Dict[str, Any]], webhook_url: str = "") -> None:
    """Đẩy danh sách tasks lên Google Sheets + Google Tasks Webhook trong nền."""
    threading.Thread(
        target=sync_tasks_to_google_sync,
        args=(tasks, webhook_url, True, 20),
        daemon=True
    ).start()


def pull_tasks_from_gsheet_merge(webhook_url: str = "") -> Dict[str, Any]:
    """Kéo toàn bộ tasks từ Google Sheets Webhook và gộp thông minh vào user_personal_notes.json (chống mất dữ liệu trên Render Cloud)."""
    notes_path = get_notes_file()
    notes_data = _load_json_safe(notes_path, {
        "lists": ["VST", "Việc cần làm của tôi", "S.I.S HCM", "Tết 2027"],
        "current_list": "VST",
        "tasks": [],
        "gsheet_config": {"webhook_url": DEFAULT_GSHEET_WEBHOOK, "auto_sync": True},
        "scratchpad": "",
        "history": []
    })
    url = (webhook_url or notes_data.get("gsheet_config", {}).get("webhook_url") or DEFAULT_GSHEET_WEBHOOK).strip()
    if not url or not url.startswith("http"):
        return {"ok": False, "added": 0, "reason": "no_url"}

    get_url = f"{url}?action=get_tasks" if "?" not in url else f"{url}&action=get_tasks"
    try:
        if requests is not None:
            resp = requests.get(get_url, timeout=18)
            if resp.status_code != 200:
                return {"ok": False, "added": 0, "reason": f"HTTP {resp.status_code}"}
            raw = resp.json()
        else:
            req = urllib.request.Request(get_url, headers={"User-Agent": "SuSu-WorkPlanner/2.0"})
            with urllib.request.urlopen(req, timeout=18) as r:
                raw = json.loads(r.read().decode("utf-8", errors="replace"))

        remote_tasks = raw.get("tasks", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        added = 0
        updated_done = 0
        with _IO_LOCK:
            notes_data = _load_json_safe(notes_path, notes_data)
            gcfg = notes_data.setdefault("gsheet_config", {})
            if isinstance(raw, dict):
                if raw.get("sheet_url"):
                    gcfg["sheet_url"] = str(raw["sheet_url"])
                if raw.get("sheet_id"):
                    gcfg["sheet_id"] = str(raw["sheet_id"])
                if "gtasks_enabled" in raw:
                    gcfg["gtasks_enabled"] = bool(raw["gtasks_enabled"])
                if raw.get("version"):
                    gcfg["script_version"] = str(raw["version"])

            local_tasks = notes_data.setdefault("tasks", [])
            by_id = {str(t.get("id", "")): t for t in local_tasks if t.get("id")}
            by_title = {str(t.get("title", "")).strip().lower(): t for t in local_tasks if t.get("title")}

            for rt in remote_tasks:
                if not isinstance(rt, dict):
                    continue
                rid = str(rt.get("id") or "")
                rtitle = str(rt.get("title") or "").strip()
                if not rtitle:
                    continue
                ex_task = by_id.get(rid) or by_title.get(rtitle.lower())
                if ex_task is not None:
                    # Cập nhật 2 chiều nếu bên Google Tasks / Sheet đã tích hoàn thành
                    if bool(rt.get("completed")) and not ex_task.get("completed"):
                        ex_task["completed"] = True
                        ex_task["completed_at"] = str(rt.get("completed_at") or now_vn().strftime("%d/%m/%Y %H:%M"))
                        updated_done += 1
                    if rt.get("google_task_id") and not ex_task.get("google_task_id"):
                        ex_task["google_task_id"] = str(rt["google_task_id"])
                        ex_task["synced_google_tasks"] = True
                    continue

                proj = rt.get("list") or "VST"
                if proj not in notes_data.setdefault("lists", ["VST"]):
                    notes_data["lists"].append(proj)
                new_t = {
                    "id": rid or f"tsk_gs_{int(time.time())}_{added}",
                    "list": proj,
                    "title": rtitle,
                    "details": str(rt.get("details") or ""),
                    "due_date": str(rt.get("due_date") or ""),
                    "assignee": str(rt.get("assignee") or ""),
                    "priority": str(rt.get("priority") or ""),
                    "starred": bool(rt.get("starred")),
                    "completed": bool(rt.get("completed")),
                    "created_at": str(rt.get("created_at") or ""),
                    "completed_at": str(rt.get("completed_at") or ""),
                    "source": rt.get("source") or "GoogleSheet",
                    "google_task_id": str(rt.get("google_task_id") or ""),
                    "synced_google_sheet": True,
                    "synced_google_tasks": bool(rt.get("google_task_id"))
                }
                local_tasks.append(new_t)
                by_id[new_t["id"]] = new_t
                by_title[rtitle.lower()] = new_t
                added += 1

            _save_json_safe(notes_path, notes_data)
        return {"ok": True, "added": added, "updated_done": updated_done, "remote_total": len(remote_tasks)}
    except Exception as ex:
        return {"ok": False, "added": 0, "error": str(ex)}


def add_to_zalo_inbox(plan_item: Dict[str, Any], status: str = "inbox") -> Dict[str, Any]:
    """Lưu đầu việc phát hiện từ Zalo vào kho zalo_work_plans.json (tránh trùng lặp)."""
    with _IO_LOCK:
        pfile = get_zalo_plans_file()
        store = _load_json_safe(pfile, {"inbox": [], "history": [], "updated_at": ""})
        inbox = store.setdefault("inbox", [])

        fp = plan_item.get("fingerprint") or hashlib.md5(
            str(plan_item.get("title", "")).encode("utf-8")
        ).hexdigest()[:12]

        for ex in inbox:
            if ex.get("fingerprint") == fp:
                # Cập nhật trạng thái nếu cần
                if status != "inbox":
                    ex["status"] = status
                _save_json_safe(pfile, store)
                return {"item": ex, "duplicate": True}

        entry = dict(plan_item)
        entry["id"] = entry.get("id") or f"zplan_{int(time.time())}_{fp[:4]}"
        entry["fingerprint"] = fp
        entry["status"] = status
        entry["created_at"] = entry.get("detected_at") or now_vn().strftime("%d/%m/%Y %H:%M")

        inbox.insert(0, entry)
        store["inbox"] = inbox[:120]
        store["updated_at"] = now_vn().strftime("%d/%m/%Y %H:%M:%S")
        _save_json_safe(pfile, store)
        return {"item": entry, "duplicate": False}


def save_plan_to_tasks(plan_item: Dict[str, Any], sync_gsheet: bool = True) -> Dict[str, Any]:
    """
    Chuyển 1 đầu việc kế hoạch (từ Zalo Web hoặc Zalo Bot) thành Task chính thức trong
    user_personal_notes.json (tương thích Desktop Widget + Telegram + Google Sheets).
    """
    with _IO_LOCK:
        notes_path = get_notes_file()
        notes_data = _load_json_safe(notes_path, {
            "lists": ["VST", "Việc cần làm của tôi", "S.I.S HCM", "Tết 2027"],
            "current_list": "VST",
            "tasks": [],
            "gsheet_config": {
                "webhook_url": DEFAULT_GSHEET_WEBHOOK,
                "sheet_id": "",
                "auto_sync": True,
                "last_sync_time": ""
            },
            "scratchpad": "",
            "history": []
        })

        proj = plan_item.get("project_list") or "VST"
        lists = notes_data.setdefault("lists", ["VST", "Việc cần làm của tôi"])
        if proj not in lists:
            lists.append(proj)

        title = (plan_item.get("title") or plan_item.get("clean_title") or "Công việc từ Zalo").strip()
        due_date = (plan_item.get("due_date") or "Hôm nay").strip()
        fp = plan_item.get("fingerprint") or ""
        tasks = notes_data.setdefault("tasks", [])

        # Chống trùng lặp trong 30 việc gần nhất
        for ex in tasks[:30]:
            if (fp and ex.get("fingerprint") == fp) or (
                ex.get("title", "").lower() == title.lower() and ex.get("due_date") == due_date
            ):
                return {"saved": True, "duplicate": True, "task": ex}

        now_dt = now_vn()
        now_str = now_dt.strftime("%d/%m/%Y %H:%M")
        steps = plan_item.get("suggested_steps") or []
        steps_txt = "\n".join(f"  - {s}" for s in steps[:3])
        codes = plan_item.get("doc_codes") or []
        codes_str = ", ".join(codes) if codes else "Không"

        details_lines = [
            f"🏢 Nguồn: {plan_item.get('group', 'Nhóm Zalo')} ({plan_item.get('source', 'Zalo')})",
            f"👤 Người gửi: {plan_item.get('sender', 'Thành viên')} | 🎯 Phụ trách: {plan_item.get('assignee', 'BCH')}",
            f"🏷️ Phân loại: {plan_item.get('category_label', 'Công việc')} | {plan_item.get('priority_label', '🟠 P2')}",
            f"🕒 Thời hạn: {due_date}",
        ]
        if plan_item.get("location"):
            details_lines.append(f"📍 Khu vực/Địa điểm: {plan_item['location']}")
        if codes:
            details_lines.append(f"📎 Mã hồ sơ: {codes_str}")
        if plan_item.get("raw_text"):
            details_lines.append(f"💬 Trích dẫn Zalo: \"{plan_item['raw_text'][:280]}\"")
        if steps_txt:
            details_lines.append(f"🛠️ Gợi ý triển khai:\n{steps_txt}")
        details_lines.append(f"🤖 Tự động lập kế hoạch bởi Su Su lúc {now_str}")

        task_id = f"tsk_zalo_{int(time.time())}_{now_dt.microsecond // 1000}"
        new_task = {
            "id": task_id,
            "fingerprint": fp,
            "list": proj,
            "title": title,
            "details": "\n".join(details_lines),
            "due_date": due_date,
            "due_iso": plan_item.get("due_iso", ""),
            "category": plan_item.get("category", "GIAO_VIEC"),
            "priority": plan_item.get("priority", "P2_QUAN_TRONG"),
            "assignee": plan_item.get("assignee", "BCH Công trường"),
            "location": plan_item.get("location", ""),
            "doc_codes": codes,
            "source": plan_item.get("source", "Zalo"),
            "group": plan_item.get("group", "Nhóm Zalo"),
            "starred": plan_item.get("priority") == "P1_KHAN" or plan_item.get("category") in ("HOP", "SU_CO"),
            "remind": True,
            "completed": False,
            "created_at": now_str,
            "completed_at": "",
            "synced_google_sheet": False,
            "synced_google_tasks": False,
            "google_task_id": ""
        }

        tasks.insert(0, new_task)
        notes_data.setdefault("history", []).insert(0, {
            "action": "ZALO KẾ HOẠCH",
            "text": f"[{proj}] {title}",
            "timestamp": now_str
        })
        notes_data["history"] = notes_data["history"][:60]

        _save_json_safe(notes_path, notes_data)

        # Cập nhật trạng thái trong inbox zalo_work_plans.json
        pfile = get_zalo_plans_file()
        store = _load_json_safe(pfile, {"inbox": [], "history": []})
        found_in_inbox = False
        for it in store.get("inbox", []):
            if (fp and it.get("fingerprint") == fp) or it.get("id") == plan_item.get("id"):
                it["status"] = "planned"
                it["task_id"] = task_id
                found_in_inbox = True
                break
        if not found_in_inbox:
            entry = dict(plan_item)
            entry["id"] = entry.get("id") or f"zplan_{int(time.time())}"
            entry["status"] = "planned"
            entry["task_id"] = task_id
            store.setdefault("inbox", []).insert(0, entry)
        store["inbox"] = store.get("inbox", [])[:120]
        _save_json_safe(pfile, store)

        # Đồng bộ Google Sheets trong nền
        if sync_gsheet:
            gs_cfg = notes_data.get("gsheet_config", {})
            wh_url = gs_cfg.get("webhook_url") or DEFAULT_GSHEET_WEBHOOK
            if gs_cfg.get("auto_sync", True) and wh_url:
                sync_tasks_to_gsheet_async(tasks, wh_url)

        return {"saved": True, "duplicate": False, "task": new_task}


def approve_inbox_item(item_id: str, overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Duyệt 1 mục trong Zalo Inbox và chuyển thành Task chính thức."""
    pfile = get_zalo_plans_file()
    store = _load_json_safe(pfile, {"inbox": []})
    target = None
    for it in store.get("inbox", []):
        if it.get("id") == item_id or it.get("fingerprint") == item_id:
            target = dict(it)
            break

    if not target:
        if overrides and overrides.get("title"):
            target = dict(overrides)
        else:
            return {"ok": False, "error": "Không tìm thấy mục công việc trong hộp thư Zalo."}

    if overrides:
        for k in ("title", "clean_title", "due_date", "assignee", "priority", "project_list", "location", "category"):
            if overrides.get(k):
                target[k] = overrides[k]

    res = save_plan_to_tasks(target, sync_gsheet=True)
    return {"ok": True, **res}


def dismiss_inbox_item(item_id: str) -> bool:
    """Đánh dấu bỏ qua 1 tin trong Zalo Inbox."""
    with _IO_LOCK:
        pfile = get_zalo_plans_file()
        store = _load_json_safe(pfile, {"inbox": []})
        changed = False
        for it in store.get("inbox", []):
            if it.get("id") == item_id or it.get("fingerprint") == item_id:
                it["status"] = "dismissed"
                changed = True
                break
        if changed:
            _save_json_safe(pfile, store)
        return changed


def toggle_task_completed(task_id: str) -> Dict[str, Any]:
    """Đánh dấu hoàn thành hoặc mở lại 1 công việc trong Sổ tay Su Su."""
    with _IO_LOCK:
        notes_path = get_notes_file()
        notes_data = _load_json_safe(notes_path, {"tasks": []})
        tasks = notes_data.get("tasks", [])
        for t in tasks:
            if t.get("id") == task_id:
                now_str = now_vn().strftime("%d/%m/%Y %H:%M")
                t["completed"] = not bool(t.get("completed"))
                t["completed_at"] = now_str if t["completed"] else ""
                _save_json_safe(notes_path, notes_data)

                gs_cfg = notes_data.get("gsheet_config", {})
                wh_url = gs_cfg.get("webhook_url") or DEFAULT_GSHEET_WEBHOOK
                if gs_cfg.get("auto_sync", True) and wh_url:
                    sync_tasks_to_gsheet_async(tasks, wh_url)
                return {"ok": True, "task": t}
        return {"ok": False, "error": "Không tìm thấy task_id."}


def sync_two_way_google(webhook_url: str = "") -> Dict[str, Any]:
    """Đồng bộ 2 chiều đầy đủ: Kéo trạng thái từ Google Tasks/Sheet -> Đẩy toàn bộ kế hoạch lên Google Sheet & Google Tasks."""
    pull_res = pull_tasks_from_gsheet_merge(webhook_url=webhook_url)
    notes_data = _load_json_safe(get_notes_file(), {"tasks": []})
    push_res = sync_tasks_to_google_sync(notes_data.get("tasks", []), webhook_url=webhook_url, sync_google_tasks=True)
    return {
        "ok": bool(push_res.get("gsheet_ok")),
        "pull": pull_res,
        "push": push_res,
        "sheet_url": push_res.get("sheet_url", ""),
        "gtasks_url": push_res.get("gtasks_url", "https://tasks.google.com"),
        "gtasks_enabled": push_res.get("gtasks_enabled", False),
        "gtasks_synced": push_res.get("gtasks_synced", 0),
        "message": push_res.get("message", "")
    }


def _notify_telegram_batch_plan(group_name: str, summary: str, tasks: List[Dict[str, Any]], sync_res: Dict[str, Any]) -> None:
    """Gửi tóm tắt kết quả chạy Kế hoạch hội thoại Zalo AI sang Telegram GĐDA kèm nút mở Google Sheet/Tasks."""
    def _worker():
        try:
            try:
                from qshien.desktop_assistant.telegram_bot import TelegramClient, load_telegram_config
            except ImportError:
                from telegram_bot import TelegramClient, load_telegram_config
            cfg = load_telegram_config()
            tok = cfg.get("bot_token", "")
            cids = set(cfg.get("allowed_chat_ids", []))
            cids.add(8249791298)
            if not tok:
                return

            lines = [
                "🚀 *SU SU AI — ĐÃ CHẠY & LINK KẾ HOẠCH HỘI THOẠI ZALO*",
                "━━━━━━━━━━━━━━━━━━━━",
                f"🏢 *Nhóm Zalo:* `{group_name or 'Zalo Web'}`",
                f"📌 *Số tác vụ kích hoạt:* *{len(tasks)} đầu việc*",
            ]
            if summary:
                lines.append(f"🧠 *Tóm tắt:* _{summary[:240]}_")
            lines.append("")
            for i, t in enumerate(tasks[:8], 1):
                due = f" • 🕒 `{t.get('due_date')}`" if t.get("due_date") else ""
                pic = f" • 🎯 {t.get('assignee')}" if t.get("assignee") else ""
                lines.append(f"{i}. *{t.get('title')}*{due}{pic}")

            lines.append("")
            gs_line = "✅ Đã ghi Google Sheet" if sync_res.get("gsheet_ok") else "⚠️ Chưa đẩy được Google Sheet"
            gt_line = (
                f"✅ Đã đẩy {sync_res.get('gtasks_synced', 0)} việc sang Google Tasks"
                if sync_res.get("gtasks_enabled") else
                "ℹ️ Google Sheet OK (bật Google Tasks API trong Apps Script v2.0 để hiện trên app Google Tasks)"
            )
            lines.append(f"📊 *Google Sheet:* {gs_line}")
            lines.append(f"☑️ *Google Tasks:* {gt_line}")

            kb_row = [{"text": "☑️ Mở Google Tasks", "url": sync_res.get("gtasks_url") or "https://tasks.google.com"}]
            if sync_res.get("sheet_url"):
                kb_row.insert(0, {"text": "📊 Mở Google Sheet", "url": sync_res["sheet_url"]})
            markup = {
                "inline_keyboard": [
                    kb_row,
                    [{"text": "📋 Xem Kế Hoạch Hôm Nay", "callback_data": "work_plan_today"}]
                ]
            }
            tg = TelegramClient(tok)
            for cid in cids:
                tg.send_message(cid, "\n".join(lines), reply_markup=markup)
        except Exception as ex:
            print(f"[WorkPlanner] WARN gửi Telegram batch: {ex}")

    threading.Thread(target=_worker, daemon=True).start()


def approve_batch_and_link(
    items: List[Dict[str, Any]],
    group_name: str = "",
    thread_summary: str = "",
    notify_telegram: bool = True
) -> Dict[str, Any]:
    """
    Chạy trọn gói sau khi AI lập kế hoạch hội thoại Zalo:
    1. Lưu toàn bộ các tác vụ đã chọn vào Sổ tay Su Su (bật nhắc việc remind=True).
    2. Đồng bộ trực tiếp CÓ XÁC NHẬN lên Google Sheet + Google Tasks THẬT.
    3. Gửi thẻ tổng hợp sang Telegram kèm nút mở trực tiếp Google Sheet & Google Tasks.
    """
    saved_tasks: List[Dict[str, Any]] = []
    new_count = 0
    for it in (items or []):
        if not isinstance(it, dict):
            continue
        res = save_plan_to_tasks(it, sync_gsheet=False)
        if res.get("task"):
            saved_tasks.append(res["task"])
            if not res.get("duplicate"):
                new_count += 1

    notes_data = _load_json_safe(get_notes_file(), {"tasks": []})
    sync_res = sync_tasks_to_google_sync(notes_data.get("tasks", []), sync_google_tasks=True)

    if saved_tasks and notify_telegram:
        _notify_telegram_batch_plan(
            group_name=group_name or (items[0].get("group") if items else "Zalo Web"),
            summary=thread_summary,
            tasks=saved_tasks,
            sync_res=sync_res
        )

    return {
        "ok": True,
        "saved_count": len(saved_tasks),
        "new_count": new_count,
        "tasks": saved_tasks,
        "google_sync": sync_res
    }


def update_google_config(sheet_url: str = "", webhook_url: str = "") -> Dict[str, Any]:
    """Lưu cấu hình link Google Sheet hoặc Webhook URL vào user_personal_notes.json."""
    with _IO_LOCK:
        notes_path = get_notes_file()
        nd = _load_json_safe(notes_path, {"lists": ["VST"], "tasks": [], "gsheet_config": {}})
        gcfg = nd.setdefault("gsheet_config", {})
        if sheet_url:
            gcfg["sheet_url"] = sheet_url.strip()
            m = re.search(r"/spreadsheets/d/([a-zA-Z0-9\-_]+)", sheet_url)
            if m:
                gcfg["sheet_id"] = m.group(1)
        if webhook_url:
            gcfg["webhook_url"] = webhook_url.strip()
        _save_json_safe(notes_path, nd)
        return {"ok": True, "gsheet_config": gcfg}


def get_plans_snapshot(list_filter: str = "") -> Dict[str, Any]:
    """Lấy toàn bộ trạng thái Zalo Inbox + Danh sách Kế hoạch + Link Google Tasks/Sheet cho UI nhúng."""
    notes_data = _load_json_safe(get_notes_file(), {"lists": ["VST"], "tasks": []})
    zalo_store = _load_json_safe(get_zalo_plans_file(), {"inbox": []})

    tasks = notes_data.get("tasks", [])
    if list_filter and list_filter not in ("ALL", "Tất cả"):
        tasks = [t for t in tasks if t.get("list") == list_filter]

    inbox_pending = [it for it in zalo_store.get("inbox", []) if it.get("status") == "inbox"]
    inbox_planned = [it for it in zalo_store.get("inbox", []) if it.get("status") == "planned"]

    open_tasks = [t for t in tasks if not t.get("completed")]
    done_tasks = [t for t in tasks if t.get("completed")]

    gcfg = notes_data.get("gsheet_config") or {}
    sheet_url = gcfg.get("sheet_url") or (
        f"https://docs.google.com/spreadsheets/d/{gcfg['sheet_id']}/edit" if gcfg.get("sheet_id") else ""
    )

    return {
        "ok": True,
        "lists": notes_data.get("lists", ["VST", "Việc cần làm của tôi"]),
        "stats": {
            "inbox_pending": len(inbox_pending),
            "inbox_planned": len(inbox_planned),
            "tasks_open": len(open_tasks),
            "tasks_done": len(done_tasks),
            "p1_urgent": sum(1 for t in open_tasks if t.get("starred") or t.get("priority") == "P1_KHAN")
        },
        "google_links": {
            "webhook_url": gcfg.get("webhook_url") or DEFAULT_GSHEET_WEBHOOK,
            "sheet_url": sheet_url,
            "sheet_id": gcfg.get("sheet_id", ""),
            "gtasks_url": "https://tasks.google.com",
            "gtasks_enabled": bool(gcfg.get("gtasks_enabled", False)),
            "script_version": gcfg.get("script_version", "1.0"),
            "last_sync_time": gcfg.get("last_sync_time", ""),
            "last_sync_status": gcfg.get("last_sync_status", "")
        },
        "inbox": inbox_pending[:30],
        "tasks": (open_tasks + done_tasks[:10])[:50],
        "updated_at": now_vn().strftime("%H:%M %d/%m/%Y")
    }


def format_daily_work_plan_markdown(list_filter: str = "") -> str:
    """Xuất bản Kế Hoạch Công Việc rút gọn (cho Telegram /kehoach, Zalo /kehoach và nút Copy)."""
    snap = get_plans_snapshot(list_filter=list_filter)
    open_tasks = [t for t in snap["tasks"] if not t.get("completed")]
    p1 = [t for t in open_tasks if t.get("priority") == "P1_KHAN" or t.get("starred")]
    p2 = [t for t in open_tasks if t not in p1]
    now_str = now_vn().strftime("%d/%m/%Y %H:%M")

    lines = [
        f"📋 *KẾ HOẠCH CÔNG VIỆC SU SU — {now_str}*",
        f"_(Mở: {snap['stats']['tasks_open']} việc | Khẩn P1: {len(p1)} | Chờ duyệt từ Zalo: {snap['stats']['inbox_pending']})_",
        "━━━━━━━━━━━━━━━━━━━━"
    ]

    if p1:
        lines.append("🔴 *ƯU TIÊN KHẨN / TRỌNG TÂM (P1):*")
        for idx, t in enumerate(p1[:8], 1):
            due = f" • 🕒 `{t.get('due_date')}`" if t.get("due_date") else ""
            pic = f" • 👤 {t.get('assignee')}" if t.get("assignee") else ""
            lines.append(f"{idx}. *{t.get('title')}*{due}{pic}")
        lines.append("")

    if p2:
        lines.append("🟠 *KẾ HOẠCH TRIỂN KHAI & THEO DÕI (P2/P3):*")
        for idx, t in enumerate(p2[:8], 1):
            due = f" • 🕒 `{t.get('due_date')}`" if t.get("due_date") else ""
            lines.append(f"{idx}. {t.get('title')}{due}")
        lines.append("")

    if not open_tasks:
        lines.append("✅ Hiện không còn đầu việc tồn đọng nào!")

    if snap["inbox"]:
        lines.append(f"📥 *Đang có {len(snap['inbox'])} tin công việc mới từ Zalo chờ duyệt trong bảng nhúng.*")

    return "\n".join(lines)


def format_work_plan_telegram(plan_item: Dict[str, Any], auto_saved: bool = False) -> Tuple[str, Dict[str, Any]]:
    """Tạo tin nhắn cảnh báo Telegram kèm nút bấm tương tác 1 chạm cho công việc đọc từ Zalo."""
    icon = plan_item.get("category_icon", "📋")
    cat_label = plan_item.get("category_label", "Công việc")
    pri_label = plan_item.get("priority_label", "🟠 QUAN TRỌNG (P2)")
    status_line = (
        "✅ *ĐÃ TỰ ĐỘNG LƯU VÀO KẾ HOẠCH SU SU & ĐỒNG BỘ GOOGLE SHEETS!*"
        if auto_saved else
        "📥 *PHÁT HIỆN ĐẦU VIỆC MỚI TỪ ZALO — CHỜ GĐDA XÁC NHẬN LÊN KẾ HOẠCH:*"
    )

    lines = [
        f"{icon} *SU SU ZALO WORK PLANNER — {cat_label.upper()}*",
        "━━━━━━━━━━━━━━━━━━━━",
        f"🏢 *Nhóm:* `{plan_item.get('group', 'Zalo')}` | 📂 *Dự án:* `{plan_item.get('project_list', 'VST')}`",
        f"👤 *Người gửi:* `{plan_item.get('sender', 'Thành viên')}` | 🎯 *Phụ trách:* `{plan_item.get('assignee', 'BCH')}`",
        f"⚡ *Mức độ:* {pri_label}",
        f"🕒 *Thời hạn:* `{plan_item.get('due_date', 'Trong tuần')}`",
    ]
    if plan_item.get("location"):
        lines.append(f"📍 *Khu vực:* `{plan_item['location']}`")
    if plan_item.get("doc_codes"):
        lines.append(f"📎 *Mã hồ sơ:* `{', '.join(plan_item['doc_codes'])}`")

    lines.extend([
        "",
        f"📌 *ĐẦU VIỆC:* *{plan_item.get('clean_title') or plan_item.get('title')}*",
        f"💬 _Trích dẫn:_ \"{str(plan_item.get('raw_text', ''))[:260]}\"",
        "━━━━━━━━━━━━━━━━━━━━",
        status_line
    ])

    item_ref = plan_item.get("id") or plan_item.get("fingerprint") or "latest"
    buttons = []
    if not auto_saved:
        buttons.append([
            {"text": "✅ Thêm Vào Kế Hoạch", "callback_data": f"zplan_ok:{item_ref[:40]}"},
            {"text": "🗑️ Bỏ Qua", "callback_data": f"zplan_no:{item_ref[:40]}"}
        ])
    buttons.append([
        {"text": "📋 Xem Kế Hoạch Hôm Nay", "callback_data": "work_plan_today"},
        {"text": "💬 Mở Zalo Web", "url": "https://chat.zalo.me"}
    ])
    return "\n".join(lines), {"inline_keyboard": buttons}


# =============================================================================
# ASYNC JOB RUNNER (CHỐNG TIMEOUT CHROME MV3 30S KHI ĐỌC 1.000 TIN & ĐỒNG BỘ GOOGLE)
# =============================================================================

_ASYNC_JOBS: Dict[str, Dict[str, Any]] = {}
_JOBS_LOCK = threading.Lock()


def start_thread_analysis_job(
    group_name: str,
    messages: List[Dict[str, str]],
    use_ai: bool = True,
    auto_run: bool = True,
    max_messages: int = 1000,
    on_complete_cb: Optional[Any] = None
) -> Dict[str, Any]:
    """Khởi chạy tác vụ phân tích AI (tối đa 1.000 tin) + tự đồng bộ Google ở luồng nền, trả ngay job_id."""
    clean_group = re.sub(r"[\u00a0\s]+", " ", str(group_name or "Nhóm Zalo")).strip()
    job_id = f"job_{int(time.time() * 1000)}_{hashlib.md5(clean_group.encode('utf-8')).hexdigest()[:6]}"

    with _JOBS_LOCK:
        # Dọn giữ tối đa 20 job gần nhất
        if len(_ASYNC_JOBS) > 20:
            oldest_keys = sorted(_ASYNC_JOBS.keys())[:-15]
            for k in oldest_keys:
                _ASYNC_JOBS.pop(k, None)
        _ASYNC_JOBS[job_id] = {
            "job_id": job_id,
            "status": "running",
            "stage": "starting",
            "detail": f"Đang tiếp nhận {len(messages or [])} tin nhắn từ nhóm {clean_group}...",
            "percent": 5,
            "group": clean_group,
            "started_at": now_vn().strftime("%H:%M:%S"),
            "result": None,
            "error": ""
        }

    def _update(stage: str, detail: str, pct: int) -> None:
        with _JOBS_LOCK:
            if job_id in _ASYNC_JOBS:
                _ASYNC_JOBS[job_id]["stage"] = stage
                _ASYNC_JOBS[job_id]["detail"] = detail
                _ASYNC_JOBS[job_id]["percent"] = pct

    def _worker() -> None:
        try:
            res = analyze_conversation_thread(
                group_name=clean_group,
                messages=messages,
                use_ai=use_ai,
                max_messages=max_messages,
                progress_cb=_update
            )
            saved_items = []
            for it in res.get("items", []):
                box = add_to_zalo_inbox(it, status="planned" if auto_run else "inbox")
                saved_items.append(box["item"])
            res["items"] = saved_items

            if auto_run and saved_items:
                _update("syncing_google", f"Đang chạy {len(saved_items)} tác vụ & đẩy lên Google Sheet + Google Tasks...", 88)
                res["execution"] = approve_batch_and_link(
                    saved_items,
                    group_name=clean_group,
                    thread_summary=res.get("thread_summary", ""),
                    notify_telegram=True
                )

            with _JOBS_LOCK:
                if job_id in _ASYNC_JOBS:
                    _ASYNC_JOBS[job_id]["status"] = "done"
                    _ASYNC_JOBS[job_id]["stage"] = "done"
                    _ASYNC_JOBS[job_id]["percent"] = 100
                    _ASYNC_JOBS[job_id]["detail"] = f"Hoàn tất phân tích {res.get('raw_messages', 0)} tin nhắn!"
                    _ASYNC_JOBS[job_id]["result"] = res

            if on_complete_cb:
                try:
                    on_complete_cb()
                except Exception:
                    pass
        except Exception as ex:
            with _JOBS_LOCK:
                if job_id in _ASYNC_JOBS:
                    _ASYNC_JOBS[job_id]["status"] = "error"
                    _ASYNC_JOBS[job_id]["stage"] = "error"
                    _ASYNC_JOBS[job_id]["error"] = str(ex)
                    _ASYNC_JOBS[job_id]["detail"] = f"Lỗi phân tích: {ex}"

    threading.Thread(target=_worker, daemon=True, name=f"SuSuJob-{job_id}").start()
    return {"ok": True, "job_id": job_id, "status": "running"}


def get_thread_analysis_job(job_id: str) -> Dict[str, Any]:
    """Lấy trạng thái và kết quả của Async Job phân tích hội thoại."""
    with _JOBS_LOCK:
        job = _ASYNC_JOBS.get(job_id)
        if not job:
            return {"ok": False, "status": "not_found", "error": "Không tìm thấy tiến trình phân tích (có thể máy chủ vừa khởi động lại)."}
        return {"ok": True, **job}


if __name__ == "__main__":
    # Smoke test CLI nhanh
    samples = [
        ("BCH Vietstar - Novacons", "Mr Long CHT", "Ok anh"),
        ("BCH Vietstar - Novacons", "Mr Long CHT", "Nhờ phòng Shop hoàn thiện bản vẽ SDS.007.R01 thép vách hố rác Zone 1 trước 15h chiều mai 16/12 để kịp nghiệm thu đổ bê tông"),
        ("TVGS FQM - Vietstar", "Anh Tuấn VCC", "Mời BCH họp giao ban kỹ thuật 3 bên lúc 09h00 thứ 5 tại VP Ban QLDA về tiến độ cấp phối bê tông M450R28W12"),
    ]
    for grp, snd, msg in samples:
        res = analyze_work_message(msg, group_name=grp, sender_name=snd)
        print(f"[{grp}] '{msg[:45]}...' -> work={res.get('is_work_related')} score={res.get('work_score')} cat={res.get('category')} due={res.get('due_date')} pic={res.get('assignee')}")
