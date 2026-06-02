from __future__ import annotations

import base64
import io
import json
import mimetypes
import os
import re
import sys
import traceback
import urllib.parse
import zipfile
from email.parser import BytesParser
from email.policy import default as email_default_policy
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET


ROOT = Path(__file__).resolve().parent
ENV_PATH = ROOT / ".env"


DEFAULT_STATE: dict[str, Any] = {
    "items": [],
    "stats": {
        "total": 0,
        "high_risk": 0,
        "by_type": {},
    },
}


CONTRACT_TYPES: list[dict[str, Any]] = [
    {
        "code": "procurement",
        "name": "采购合同",
        "keywords": ["采购", "供货", "交付", "验收", "质保", "发票"],
        "subtypes": ["设备采购", "原材料采购", "软件采购"],
        "key_clauses": ["交付", "验收", "付款", "发票", "质保", "违约责任", "终止", "争议解决"],
        "high_risks": ["验收标准缺失", "付款前置过多", "质保责任过弱"],
    },
    {
        "code": "service",
        "name": "服务合同",
        "keywords": ["服务", "SLA", "支持", "咨询", "运维", "培训"],
        "subtypes": ["咨询服务", "运维服务", "SaaS 服务", "培训服务"],
        "key_clauses": ["服务范围", "交付", "验收", "付款", "SLA", "保密", "终止", "责任限制"],
        "high_risks": ["服务边界不清", "验收标准缺失", "SLA 不可执行"],
    },
    {
        "code": "outsourcing",
        "name": "外包/劳务合同",
        "keywords": ["外包", "劳务", "驻场", "人员", "替换", "成果", "交付物"],
        "subtypes": ["人力外包", "项目外包", "驻场服务"],
        "key_clauses": ["人员管理", "成果归属", "保密", "违约责任", "替换机制", "交接", "验收", "付款"],
        "high_risks": ["成果归属不清", "人员替换无约束", "交接不完整"],
    },
    {
        "code": "nda",
        "name": "保密协议",
        "keywords": ["保密", "秘密", "返还", "销毁", "例外", "泄露"],
        "subtypes": ["单独 NDA", "合作保密"],
        "key_clauses": ["保密范围", "例外", "期限", "返还/销毁", "违约责任", "争议解决"],
        "high_risks": ["保密范围过窄", "违约责任过轻", "终止后义务不清"],
    },
    {
        "code": "data",
        "name": "数据/信息处理协议",
        "keywords": ["数据", "个人信息", "授权", "存储", "传输", "删除", "安全"],
        "subtypes": ["数据处理", "接口对接", "系统对接"],
        "key_clauses": ["数据范围", "用途", "存储", "传输", "删除", "安全", "保密", "终止"],
        "high_risks": ["数据范围不清", "权限过宽", "安全责任不明"],
    },
    {
        "code": "license",
        "name": "许可/授权合同",
        "keywords": ["许可", "授权", "地域", "期限", "限制", "转授权"],
        "subtypes": ["软件许可", "商标授权", "版权授权"],
        "key_clauses": ["授权范围", "期限", "费用", "限制", "终止", "争议解决"],
        "high_risks": ["授权边界模糊", "可转授权不清", "终止后继续使用"],
    },
    {
        "code": "framework",
        "name": "联合合作/框架协议",
        "keywords": ["合作", "框架", "分工", "成果", "结算", "退出"],
        "subtypes": ["框架采购", "长期合作", "联合开发"],
        "key_clauses": ["分工", "结算", "知识产权", "退出", "争议解决", "责任限制"],
        "high_risks": ["责任边界不清", "成果归属不清", "退出机制缺失"],
    },
    {
        "code": "lease",
        "name": "租赁合同",
        "keywords": ["租赁", "租金", "押金", "返还", "维修", "租期"],
        "subtypes": ["设备租赁", "场地租赁"],
        "key_clauses": ["租期", "租金", "押金", "维修", "返还", "违约责任"],
        "high_risks": ["维修责任不清", "押金退还模糊"],
    },
    {
        "code": "employment",
        "name": "劳动/顾问/兼职协议",
        "keywords": ["工作内容", "报酬", "成果", "保密", "解除", "兼职", "顾问"],
        "subtypes": ["劳务", "顾问", "兼职"],
        "key_clauses": ["工作内容", "报酬", "保密", "成果归属", "解除", "争议解决"],
        "high_risks": ["关系定性不清", "成果归属不清", "解除条件弱"],
    },
]


CLAUSE_CATALOG = [
    {"category": "basic_info", "title": "基础信息", "keywords": ["甲方", "乙方", "签署", "日期", "金额", "期限"]},
    {"category": "service_scope", "title": "服务范围", "keywords": ["服务范围", "服务内容", "工作说明", "任务清单"]},
    {"category": "delivery", "title": "交付条款", "keywords": ["交付", "里程碑", "阶段成果", "交付物"]},
    {"category": "acceptance", "title": "验收条款", "keywords": ["验收", "通过", "整改", "复验", "拒收"]},
    {"category": "payment", "title": "付款条款", "keywords": ["付款", "价款", "发票", "账期", "尾款", "预付款"]},
    {"category": "liability", "title": "违约责任", "keywords": ["违约", "赔偿", "违约金", "损失", "责任"]},
    {"category": "termination", "title": "终止/解除", "keywords": ["解除", "终止", "提前通知", "交接"]},
    {"category": "confidentiality", "title": "保密条款", "keywords": ["保密", "秘密", "返还", "销毁", "例外"]},
    {"category": "ip", "title": "知识产权", "keywords": ["知识产权", "著作权", "成果归属", "许可"]},
    {"category": "data_security", "title": "数据安全", "keywords": ["数据", "个人信息", "加密", "删除", "安全"]},
    {"category": "dispute", "title": "争议解决", "keywords": ["争议", "管辖", "仲裁", "法院", "适用法"]},
    {"category": "liability_cap", "title": "责任限制", "keywords": ["责任上限", "间接损失", "免责", "封顶"]},
    {"category": "change", "title": "变更管理", "keywords": ["变更", "补充协议", "调整", "审批"]},
    {"category": "handover", "title": "交接/返还", "keywords": ["返还", "移交", "注销", "删除", "交接"]},
]


RISK_RULES = [
    {
        "id": "ACPT-001",
        "title": "验收标准缺失",
        "severity": "high",
        "trigger_keywords": ["验收"],
        "negative_patterns": [r"验收标准", r"验收指标", r"验收清单", r"复验", r"拒收"],
        "suggestion": "补充可量化验收标准、验收期限和复验机制。",
    },
    {
        "id": "PAY-001",
        "title": "付款前置过多",
        "severity": "high",
        "trigger_keywords": ["付款", "预付款", "尾款"],
        "negative_patterns": [r"里程碑", r"分期", r"验收后", r"按阶段"],
        "suggestion": "增加里程碑付款，降低预付款比例。",
    },
    {
        "id": "SCOPE-001",
        "title": "服务边界不清",
        "severity": "high",
        "trigger_keywords": ["服务", "工作内容", "范围"],
        "negative_patterns": [r"服务范围", r"工作说明", r"任务清单", r"交付物"],
        "suggestion": "明确范围、产物、版本、交付清单和排除项。",
    },
    {
        "id": "IP-001",
        "title": "成果归属不清",
        "severity": "high",
        "trigger_keywords": ["知识产权", "成果", "著作权"],
        "negative_patterns": [r"成果归属", r"权利归属", r"转让", r"许可"],
        "suggestion": "明确背景 IP、成果 IP、许可边界和使用权。",
    },
    {
        "id": "DATA-001",
        "title": "数据条款缺失",
        "severity": "high",
        "trigger_keywords": ["数据", "个人信息", "接口"],
        "negative_patterns": [r"删除", r"存储", r"传输", r"安全", r"加密"],
        "suggestion": "明确数据范围、用途、存储、删除和安全义务。",
    },
    {
        "id": "TERM-001",
        "title": "自动续约或终止条件不清",
        "severity": "medium",
        "trigger_keywords": ["续约", "终止", "解除"],
        "negative_patterns": [r"提前通知", r"交接", r"补偿", r"退出"],
        "suggestion": "补充提前通知期、退出条件和交接义务。",
    },
    {
        "id": "DISPUTE-001",
        "title": "争议管辖不利或缺失",
        "severity": "medium",
        "trigger_keywords": ["争议", "管辖", "仲裁", "法院"],
        "negative_patterns": [r"管辖", r"仲裁", r"法院", r"适用法"],
        "suggestion": "统一争议解决方式并确认对我方可接受。",
    },
    {
        "id": "CONF-001",
        "title": "保密义务过弱",
        "severity": "medium",
        "trigger_keywords": ["保密", "秘密"],
        "negative_patterns": [r"例外", r"期限", r"返还", r"销毁", r"违约"],
        "suggestion": "补充保密范围、例外、期限、返还和违约责任。",
    },
]


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    FILES_DIR.mkdir(parents=True, exist_ok=True)


def load_env_file(path: Path = ENV_PATH) -> None:
    if not path.exists():
        return
    try:
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value
    except Exception:
        return


load_env_file()

DATA_DIR = Path(os.environ.get("CONTRACT_TOOL_DATA_DIR", str(ROOT / "contract_review_tool_data")))
FILES_DIR = DATA_DIR / "files"
STATE_PATH = DATA_DIR / "state.json"
PORT = int(os.environ.get("CONTRACT_TOOL_PORT", "8790"))


def load_state() -> dict[str, Any]:
    ensure_dirs()
    if not STATE_PATH.exists():
        return json.loads(json.dumps(DEFAULT_STATE, ensure_ascii=False))
    try:
        payload = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            return json.loads(json.dumps(DEFAULT_STATE, ensure_ascii=False))
        return payload
    except Exception:
        return json.loads(json.dumps(DEFAULT_STATE, ensure_ascii=False))


def save_state(state: dict[str, Any]) -> None:
    ensure_dirs()
    STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def compact_spaces(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def split_sentences(text: str) -> list[str]:
    raw = re.split(r"(?<=[。！？；;\n])", text)
    items = [item.strip() for item in raw if item.strip()]
    return items


def extract_docx_text(blob: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        xml = zf.read("word/document.xml")
    root = ET.fromstring(xml)
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    paragraphs: list[str] = []
    for paragraph in root.findall(".//w:p", ns):
        runs = [node.text for node in paragraph.findall(".//w:t", ns) if node.text]
        if runs:
            paragraphs.append("".join(runs))
    return compact_spaces("\n".join(paragraphs))


def try_extract_pdf_text(blob: bytes) -> tuple[str, list[str]]:
    try:
        from pypdf import PdfReader  # type: ignore
    except Exception:
        return "", []

    reader = PdfReader(io.BytesIO(blob))
    pages: list[str] = []
    texts: list[str] = []
    for page in reader.pages:
        page_text = page.extract_text() or ""
        pages.append(page_text)
        texts.append(page_text.strip())
    return compact_spaces("\n".join(texts)), pages


def try_extract_image_text(blob: bytes) -> str:
    try:
        from PIL import Image  # type: ignore
        import pytesseract  # type: ignore
    except Exception:
        return ""
    try:
        image = Image.open(io.BytesIO(blob))
        text = pytesseract.image_to_string(image, lang="chi_sim+eng")
        return compact_spaces(text)
    except Exception:
        return ""


def extract_upload_text(filename: str, blob: bytes) -> dict[str, Any]:
    ext = Path(filename).suffix.lower()
    result: dict[str, Any] = {
        "text": "",
        "source_type": "binary",
        "pages": [],
        "warnings": [],
    }
    if ext in {".txt", ".md", ".csv", ".log"}:
        result["text"] = compact_spaces(blob.decode("utf-8", errors="ignore"))
        result["source_type"] = "text"
        return result
    if ext == ".docx":
        result["text"] = extract_docx_text(blob)
        result["source_type"] = "docx"
        return result
    if ext == ".pdf":
        text, pages = try_extract_pdf_text(blob)
        result["text"] = text
        result["pages"] = pages
        result["source_type"] = "pdf"
        if not text:
            result["warnings"].append("当前环境没有可用的 PDF 文本解析库，建议先上传 DOCX/TXT，或安装 pypdf 后重试。")
        return result
    if ext in {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"}:
        result["text"] = try_extract_image_text(blob)
        result["source_type"] = "image"
        if not result["text"]:
            result["warnings"].append("当前环境未配置 OCR，图片合同无法自动识别文本。")
        return result
    try:
        result["text"] = compact_spaces(blob.decode("utf-8", errors="ignore"))
        result["source_type"] = "text"
    except Exception:
        result["warnings"].append(f"无法识别文件类型: {ext or 'unknown'}")
    return result


def detect_contract_type(text: str, file_name: str = "") -> dict[str, Any]:
    haystack = f"{file_name}\n{text}"
    scores = []
    for item in CONTRACT_TYPES:
        score = 0
        for kw in item["keywords"]:
            if kw and kw in haystack:
                score += 2
        if re.search(r"服务范围|SLA|验收|交付", haystack) and item["code"] == "service":
            score += 2
        if re.search(r"保密|秘密|返还|销毁", haystack) and item["code"] == "nda":
            score += 2
        scores.append((score, item))
    scores.sort(key=lambda x: x[0], reverse=True)
    best_score, best = scores[0]
    if best_score <= 0:
        best = {
            "code": "general",
            "name": "通用合同",
            "keywords": [],
            "subtypes": [],
            "key_clauses": ["基础信息", "付款", "违约责任", "争议解决"],
            "high_risks": ["条款类型不明"],
        }
    subtypes: list[str] = []
    for subtype in best.get("subtypes", []):
        if subtype in haystack:
            subtypes.append(subtype)
    if not subtypes and best.get("subtypes"):
        subtypes = [best["subtypes"][0]]
    return {
        "contract_type": best["code"],
        "contract_type_name": best["name"],
        "subtypes": subtypes,
        "score": best_score,
    }


def segment_clauses(text: str) -> list[dict[str, Any]]:
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    clauses: list[dict[str, Any]] = []
    current_title = "全文"
    current_lines: list[str] = []
    title_pattern = re.compile(r"^(第[一二三四五六七八九十百千0-9]+[章节条]|[0-9]+[.)、]|[一二三四五六七八九十]+[.)、])")
    for line in lines:
        is_heading = bool(len(line) <= 120 and title_pattern.search(line))
        if is_heading:
            if current_lines:
                clauses.append({"title": current_title, "text": " ".join(current_lines).strip()})
            current_title = line[:80]
            current_lines = [line]
        else:
            current_lines.append(line)
    if current_lines:
        clauses.append({"title": current_title, "text": " ".join(current_lines).strip()})
    if not clauses:
        clauses.append({"title": "全文", "text": text})
    return clauses


def pick_snippet(text: str, keywords: list[str], fallback: str = "") -> str:
    for kw in keywords:
        idx = text.find(kw)
        if idx >= 0:
            start = max(0, idx - 60)
            end = min(len(text), idx + 140)
            return text[start:end].strip()
    return fallback or text[:180].strip()


def classify_clause(clause_text: str) -> tuple[str, str]:
    best_category = "other"
    best_title = "其他"
    best_score = 0
    haystack = clause_text
    for item in CLAUSE_CATALOG:
        score = 0
        for kw in item["keywords"]:
            if kw in haystack:
                score += 1
        if score > best_score:
            best_score = score
            best_category = item["category"]
            best_title = item["title"]
    return best_category, best_title


def extract_basic_info(text: str) -> dict[str, str]:
    patterns = {
        "contract_name": [r"合同名称[:：]\s*([^\n。]{2,40})", r"《([^》]{2,40})》", r"^([^\n]{2,40}合同)"],
        "party_a": [r"(?:甲方|委托方|买方|乙方之前的甲方)[:：]\s*([^\n。]{2,60})"],
        "party_b": [r"(?:乙方|受托方|卖方)[:：]\s*([^\n。]{2,60})"],
        "sign_date": [r"([0-9]{4}[年./-][0-9]{1,2}[月./-][0-9]{1,2}日?)"],
        "amount": [r"([0-9,.]+(?:万|万元|元|人民币))"],
        "term": [r"(?:期限|期限为|合作期限|服务期限|租期)[:：]?\s*([^\n。]{2,40})"],
    }
    result = {key: "" for key in patterns}
    for key, regs in patterns.items():
        for reg in regs:
            match = re.search(reg, text)
            if match:
                result[key] = match.group(1).strip()
                break
    return result


def detect_missing_items(contract_type: str, full_text: str) -> list[str]:
    type_map = {
        "service": ["验收标准未明确", "数据删除时点未明确", "服务边界未完全明确"],
        "procurement": ["验收标准未明确", "质保条款不完整", "发票/付款节点未明确"],
        "outsourcing": ["成果归属不清", "人员替换机制不清", "交接清单不完整"],
        "nda": ["保密范围不完整", "返还/销毁义务未明确", "违约责任不完整"],
        "data": ["数据删除/留存未明确", "安全责任未明确", "授权用途未明确"],
    }
    missing = []
    need = type_map.get(contract_type, ["验收标准未明确", "付款节点未明确", "争议解决未明确"])
    for item in need:
        if "验收" in item and "验收" in full_text and re.search(r"验收标准|验收清单|验收指标|复验", full_text):
            continue
        if "质保" in item and re.search(r"质保|保修", full_text):
            continue
        if "发票" in item and re.search(r"发票", full_text):
            continue
        if "数据" in item and re.search(r"删除|留存|存储|安全", full_text):
            continue
        if "保密范围" in item and re.search(r"保密范围|保密信息|例外", full_text):
            continue
        if "成果归属" in item and re.search(r"成果归属|知识产权|著作权", full_text):
            continue
        if "争议解决" in item and re.search(r"争议|管辖|仲裁|法院", full_text):
            continue
        missing.append(item)
    return missing


def detect_risks(contract_type: str, text: str, clauses: list[dict[str, Any]]) -> list[dict[str, Any]]:
    risks: list[dict[str, Any]] = []
    for rule in RISK_RULES:
        if any(kw in text for kw in rule["trigger_keywords"]):
            matched_positive = any(re.search(pattern, text) for pattern in rule["negative_patterns"])
            if matched_positive:
                continue
            risk = {
                "rule_id": rule["id"],
                "title": rule["title"],
                "severity": rule["severity"],
                "reason": "",
                "suggestion": rule["suggestion"],
                "evidence": {"clause_title": "", "snippet": ""},
            }
            if rule["id"] == "ACPT-001":
                risk["reason"] = "出现验收相关表述，但没有看到可量化的验收标准或复验机制。"
            elif rule["id"] == "PAY-001":
                risk["reason"] = "出现付款/预付款表述，但没有看到里程碑或验收后付款约束。"
            elif rule["id"] == "SCOPE-001":
                risk["reason"] = "出现服务或范围表述，但没有看到可执行的范围边界定义。"
            elif rule["id"] == "IP-001":
                risk["reason"] = "出现成果或知识产权表述，但没有明确权利归属和使用边界。"
            elif rule["id"] == "DATA-001":
                risk["reason"] = "出现数据相关表述，但没有看到删除、存储或安全义务。"
            elif rule["id"] == "TERM-001":
                risk["reason"] = "出现终止或续约相关表述，但退出条件不够明确。"
            elif rule["id"] == "DISPUTE-001":
                risk["reason"] = "出现争议解决表述，但具体管辖或仲裁方式不够清晰。"
            elif rule["id"] == "CONF-001":
                risk["reason"] = "出现保密相关表述，但没有看到完整的例外、期限和违约责任。"
            for clause in clauses:
                if any(kw in clause["text"] for kw in rule["trigger_keywords"]):
                    risk["evidence"] = {
                        "clause_title": clause["title"],
                        "snippet": pick_snippet(clause["text"], rule["trigger_keywords"]),
                    }
                    break
            risks.append(risk)
    return risks


def analyze_contract(text: str, file_name: str = "") -> dict[str, Any]:
    text = compact_spaces(text)
    type_info = detect_contract_type(text, file_name=file_name)
    clauses_raw = segment_clauses(text)
    basic_info = extract_basic_info(text)
    key_clauses = []
    for idx, clause in enumerate(clauses_raw, start=1):
        category, title = classify_clause(clause["text"])
        key_clauses.append(
            {
                "index": idx,
                "category": category,
                "title": title,
                "summary": clause["text"][:220],
                "evidence": {
                    "clause_title": clause["title"],
                    "snippet": clause["text"][:320],
                },
            }
        )
    risks = detect_risks(type_info["contract_type"], text, clauses_raw)
    missing = detect_missing_items(type_info["contract_type"], text)

    risk_level = "low"
    if any(item["severity"] == "high" for item in risks) or len(missing) >= 2:
        risk_level = "high"
    elif risks or missing:
        risk_level = "medium"

    highlights = []
    for clause in key_clauses[:8]:
        highlights.append(
            {
                "title": clause["title"],
                "category": clause["category"],
                "snippet": clause["summary"],
            }
        )

    return {
        "id": f"ct-{int(datetime.now().timestamp())}",
        "file_name": file_name,
        "analyzed_at": now_iso(),
        "contract_type": type_info["contract_type"],
        "contract_type_name": type_info["contract_type_name"],
        "subtypes": type_info["subtypes"],
        "risk_level": risk_level,
        "basic_info": basic_info,
        "highlights": highlights,
        "key_clauses": key_clauses,
        "risks": risks,
        "missing_items": missing,
        "stats": {
            "clause_count": len(key_clauses),
            "high_risk_count": sum(1 for item in risks if item["severity"] == "high"),
        },
        "raw_text": text,
    }


def update_state_with_analysis(result: dict[str, Any]) -> None:
    state = load_state()
    item = {
        "id": result["id"],
        "file_name": result.get("file_name", ""),
        "contract_type": result["contract_type"],
        "contract_type_name": result["contract_type_name"],
        "subtypes": result.get("subtypes", []),
        "risk_level": result["risk_level"],
        "analyzed_at": result["analyzed_at"],
        "basic_info": result["basic_info"],
        "stats": result["stats"],
    }
    state.setdefault("items", [])
    state["items"] = [item] + [x for x in state["items"] if x.get("id") != item["id"]]
    by_type = {}
    high_risk = 0
    for existing in state["items"]:
        by_type[existing.get("contract_type_name", "未知")] = by_type.get(existing.get("contract_type_name", "未知"), 0) + 1
        if existing.get("risk_level") == "high":
            high_risk += 1
    state["stats"] = {
        "total": len(state["items"]),
        "high_risk": high_risk,
        "by_type": by_type,
    }
    save_state(state)


def json_response(handler: BaseHTTPRequestHandler, payload: Any, status: int = 200) -> None:
    body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def read_body(handler: BaseHTTPRequestHandler) -> bytes:
    length = int(handler.headers.get("Content-Length", "0") or 0)
    return handler.rfile.read(length) if length else b""


def parse_multipart(body: bytes, content_type: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    raw = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8") + body
    message = BytesParser(policy=email_default_policy).parsebytes(raw)
    fields: dict[str, Any] = {}
    files: list[dict[str, Any]] = []
    if not message.is_multipart():
        return fields, files
    for part in message.iter_parts():
        disposition = part.get_content_disposition()
        name = part.get_param("name", header="content-disposition")
        filename = part.get_filename()
        payload = part.get_payload(decode=True) or b""
        if filename:
            files.append(
                {
                    "name": name or "file",
                    "filename": filename,
                    "content": payload,
                    "content_type": part.get_content_type(),
                }
            )
        elif name:
            try:
                fields[name] = payload.decode(part.get_content_charset() or "utf-8", errors="ignore")
            except Exception:
                fields[name] = payload.decode("utf-8", errors="ignore")
    return fields, files


def html_page() -> str:
    return """<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>合同解读工具</title>
  <style>
    :root {
      --bg: #f7f6f3;
      --panel: #ffffff;
      --text: #1f1f1f;
      --muted: #6b7280;
      --line: #e5e7eb;
      --accent: #0f766e;
      --accent-soft: rgba(15, 118, 110, 0.12);
      --blue: #2563eb;
      --amber: #d97706;
      --red: #dc2626;
      --radius: 16px;
      --radius-sm: 12px;
      --shadow: 0 12px 40px rgba(15, 23, 42, 0.06);
    }
    * { box-sizing: border-box; }
    body { margin: 0; font-family: Inter, "PingFang SC", "Microsoft YaHei", system-ui, sans-serif; background: var(--bg); color: var(--text); }
    button, input, textarea, select { font: inherit; }
    button {
      border: 1px solid var(--line); background: #fff; color: var(--text); padding: 10px 14px;
      border-radius: 10px; cursor: pointer; transition: 0.15s ease;
    }
    button:hover { transform: translateY(-1px); box-shadow: 0 6px 20px rgba(15,23,42,0.06); }
    button.primary { background: var(--text); color: white; border-color: var(--text); }
    .app { display: grid; grid-template-columns: 250px 1fr 340px; min-height: 100vh; gap: 16px; padding: 16px; }
    .sidebar, .main, .right {
      background: var(--panel); border: 1px solid var(--line); border-radius: var(--radius); box-shadow: var(--shadow); overflow: hidden;
    }
    .sidebar { padding: 18px 14px; display: flex; flex-direction: column; gap: 16px; }
    .brand { display: flex; align-items: center; gap: 12px; padding: 6px 8px 10px; }
    .brand-mark { width: 36px; height: 36px; border-radius: 12px; background: linear-gradient(135deg, #111827, #3b82f6); }
    .brand h1 { margin: 0; font-size: 16px; }
    .brand p { margin: 3px 0 0; color: var(--muted); font-size: 12px; }
    .nav { display: grid; gap: 6px; }
    .nav button { text-align: left; padding: 11px 12px; background: #fafafa; border-color: transparent; border-radius: 12px; }
    .nav button.active { background: var(--accent-soft); color: var(--accent); border-color: rgba(15, 118, 110, 0.14); }
    .panel { padding: 16px; border-bottom: 1px solid var(--line); }
    .panel:last-child { border-bottom: 0; }
    .muted { color: var(--muted); }
    .grid { display: grid; gap: 12px; }
    .stats { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; }
    .card {
      background: #fff; border: 1px solid var(--line); border-radius: 14px; padding: 14px;
    }
    .card .label { color: var(--muted); font-size: 12px; margin-bottom: 6px; }
    .card .value { font-size: 24px; font-weight: 700; }
    .tag { display: inline-flex; align-items: center; gap: 6px; padding: 6px 10px; border-radius: 999px; font-size: 12px; border: 1px solid var(--line); background: #fff; }
    .tag.high { color: var(--red); background: rgba(220,38,38,0.08); border-color: rgba(220,38,38,0.15); }
    .tag.medium { color: var(--amber); background: rgba(217,119,6,0.08); border-color: rgba(217,119,6,0.15); }
    .tag.low { color: var(--accent); background: var(--accent-soft); border-color: rgba(15,118,110,0.15); }
    textarea, input[type="text"] {
      width: 100%; border: 1px solid var(--line); border-radius: 12px; padding: 12px 14px; background: #fff; color: var(--text);
    }
    textarea { min-height: 260px; resize: vertical; }
    .toolbar { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
    .list { display: grid; gap: 10px; }
    .item { border: 1px solid var(--line); border-radius: 12px; padding: 12px; background: #fff; }
    .item h4 { margin: 0 0 6px; font-size: 14px; }
    .item p { margin: 0; color: var(--muted); font-size: 12px; line-height: 1.5; }
    .split { display: grid; gap: 12px; }
    .section-title { display: flex; align-items: center; justify-content: space-between; gap: 8px; margin-bottom: 12px; }
    .small { font-size: 12px; color: var(--muted); }
    pre { white-space: pre-wrap; word-break: break-word; margin: 0; font-size: 12px; line-height: 1.6; }
    .badge { display: inline-flex; align-items: center; padding: 4px 8px; border-radius: 999px; background: #f3f4f6; font-size: 12px; }
    .risk-row { border-left: 4px solid var(--red); padding-left: 10px; }
    .risk-row.medium { border-left-color: var(--amber); }
    .risk-row.low { border-left-color: var(--accent); }
    .hint { color: var(--muted); font-size: 12px; line-height: 1.5; }
    .hidden { display: none !important; }
    @media (max-width: 1200px) {
      .app { grid-template-columns: 1fr; }
    }
  </style>
</head>
<body>
  <div class="app">
    <aside class="sidebar">
      <div class="brand">
        <div class="brand-mark"></div>
        <div>
          <h1>合同解读工具</h1>
          <p>本地可用 · 结构化抽取 · 风险提示</p>
        </div>
      </div>
      <div class="nav">
        <button class="active" data-tab="analyze">新建解读</button>
        <button data-tab="history">历史记录</button>
        <button data-tab="rules">规则说明</button>
      </div>
      <div class="card">
        <div class="label">当前状态</div>
        <div class="value" id="totalCount">0</div>
        <div class="small">累计解析合同</div>
      </div>
      <div class="card">
        <div class="label">高风险</div>
        <div class="value" id="highRiskCount">0</div>
        <div class="small">需要人工复核的合同</div>
      </div>
      <div class="card">
        <div class="label">类型分布</div>
        <div class="list" id="typeSummary"></div>
      </div>
    </aside>

    <main class="main">
      <div class="panel" id="tab-analyze">
        <div class="section-title">
          <div>
            <h2 style="margin:0 0 4px;">新建合同解读</h2>
            <div class="small">支持粘贴文本、上传 txt/md/docx/pdf/jpg/png 文件。PDF/图片若缺少依赖，会提示原因。</div>
          </div>
          <button class="primary" id="analyzeBtn">开始解读</button>
        </div>
        <div class="grid">
          <div class="toolbar">
            <input id="contractFile" type="file" />
            <input id="fileName" type="text" placeholder="可选：文件名或合同标题" style="max-width:320px;" />
            <select id="hintType" style="max-width:220px;">
              <option value="">自动识别类型</option>
              <option value="procurement">采购合同</option>
              <option value="service">服务合同</option>
              <option value="outsourcing">外包/劳务合同</option>
              <option value="nda">保密协议</option>
              <option value="data">数据/信息处理协议</option>
              <option value="license">许可/授权合同</option>
              <option value="framework">联合合作/框架协议</option>
              <option value="lease">租赁合同</option>
              <option value="employment">劳动/顾问/兼职协议</option>
            </select>
          </div>
          <textarea id="contractText" placeholder="把合同正文粘贴到这里；如果你上传了文件，解析结果也会出现在这里。"></textarea>
          <div class="toolbar">
            <button id="clearBtn">清空</button>
            <button id="saveBtn">保存结果</button>
            <button id="downloadBtn">导出 JSON</button>
            <span class="hint" id="statusHint">等待输入合同文本。</span>
          </div>
        </div>
      </div>

      <div class="panel hidden" id="tab-history">
        <div class="section-title">
          <div>
            <h2 style="margin:0 0 4px;">历史记录</h2>
            <div class="small">最近解析的合同会保存在本地。</div>
          </div>
          <button id="refreshBtn">刷新</button>
        </div>
        <div class="list" id="historyList"></div>
      </div>

      <div class="panel hidden" id="tab-rules">
        <h2 style="margin:0 0 12px;">规则说明</h2>
        <div class="split">
          <div class="item">
            <h4>工作方式</h4>
            <p>先识别合同类型，再按类型抽关键条款和风险。识别不到时，退回通用模板。</p>
          </div>
          <div class="item">
            <h4>输出内容</h4>
            <p>基础信息、合同类型、关键条款、风险提醒、缺失项、原文片段、人工审核记录。</p>
          </div>
          <div class="item">
            <h4>边界</h4>
            <p>这是辅助审阅工具，不替代法务最终判断。所有提醒都应该回到原文复核。</p>
          </div>
        </div>
      </div>
    </main>

    <aside class="right">
      <div class="panel">
        <div class="section-title">
          <div>
            <h2 style="margin:0 0 4px;">解读结果</h2>
            <div class="small" id="resultMeta">尚未解析</div>
          </div>
          <span class="badge" id="riskTag">-</span>
        </div>
        <div class="grid">
          <div class="card">
            <div class="label">合同类型</div>
            <div class="value" style="font-size:18px;" id="typeName">-</div>
            <div class="small" id="subtypeText"></div>
          </div>
          <div class="card">
            <div class="label">基础信息</div>
            <div class="small" id="basicInfoBox">等待解析</div>
          </div>
          <div class="card">
            <div class="label">关键条款</div>
            <div class="list" id="clauseList"></div>
          </div>
          <div class="card">
            <div class="label">风险提醒</div>
            <div class="list" id="riskList"></div>
          </div>
          <div class="card">
            <div class="label">缺失项</div>
            <div class="list" id="missingList"></div>
          </div>
        </div>
      </div>
    </aside>
  </div>

  <script>
    const state = {
      result: null,
      history: [],
    };

    const $ = (id) => document.getElementById(id);

    function setStatus(text) {
      $("statusHint").textContent = text;
    }

    function riskLabel(level) {
      if (level === "high") return "高风险";
      if (level === "medium") return "中风险";
      return "低风险";
    }

    function renderStats(payload) {
      $("totalCount").textContent = payload.stats?.total ?? 0;
      $("highRiskCount").textContent = payload.stats?.high_risk ?? 0;
      const byType = payload.stats?.by_type || {};
      const list = Object.entries(byType).slice(0, 6).map(([name, count]) => `<div class="item"><h4>${name}</h4><p>${count} 份</p></div>`).join("");
      $("typeSummary").innerHTML = list || '<div class="hint">暂无历史记录</div>';
    }

    function renderResult(result) {
      state.result = result;
      $("resultMeta").textContent = `${result.analyzed_at} · ${result.stats.clause_count} 条条款`;
      $("riskTag").textContent = riskLabel(result.risk_level);
      $("riskTag").className = `badge ${result.risk_level}`;
      $("typeName").textContent = result.contract_type_name || "-";
      $("subtypeText").textContent = (result.subtypes || []).join(" / ") || "未识别子类型";
      const basic = result.basic_info || {};
      $("basicInfoBox").innerHTML = `
        合同名称: ${basic.contract_name || "-"}<br/>
        甲方: ${basic.party_a || "-"}<br/>
        乙方: ${basic.party_b || "-"}<br/>
        签署日期: ${basic.sign_date || "-"}<br/>
        期限: ${basic.term || "-"}<br/>
        金额: ${basic.amount || "-"}
      `;
      $("clauseList").innerHTML = (result.highlights || []).map(item => `
        <div class="item">
          <h4>${item.title}</h4>
          <p>${item.snippet || "-"}</p>
        </div>
      `).join("") || '<div class="hint">暂无条款</div>';
      $("riskList").innerHTML = (result.risks || []).map(item => `
        <div class="item risk-row ${item.severity}">
          <h4>${item.title}</h4>
          <p>${item.reason || ""}</p>
          <p class="hint">${item.suggestion || ""}</p>
        </div>
      `).join("") || '<div class="hint">未发现明显风险</div>';
      $("missingList").innerHTML = (result.missing_items || []).map(item => `
        <div class="item"><h4>${item}</h4></div>
      `).join("") || '<div class="hint">未发现明显缺失项</div>';
    }

    async function refreshState() {
      const resp = await fetch("/api/state");
      const payload = await resp.json();
      state.history = payload.items || [];
      renderStats(payload);
      renderHistory();
    }

    function renderHistory() {
      $("historyList").innerHTML = state.history.map(item => `
        <div class="item">
          <h4>${item.file_name || "未命名合同"} · ${item.contract_type_name || "未知类型"}</h4>
          <p>风险等级：${riskLabel(item.risk_level)} · ${item.analyzed_at || ""}</p>
          <p>甲方：${item.basic_info?.party_a || "-"} / 乙方：${item.basic_info?.party_b || "-"}</p>
        </div>
      `).join("") || '<div class="hint">暂无历史记录</div>';
    }

    async function analyzeCurrent() {
      const fileInput = $("contractFile");
      const file = fileInput.files[0];
      const text = $("contractText").value.trim();
      const fileName = $("fileName").value.trim();
      const hintType = $("hintType").value;
      const fd = new FormData();
      fd.append("text", text);
      fd.append("file_name", fileName);
      fd.append("hint_type", hintType);
      if (file) fd.append("file", file);
      setStatus("正在解读...");
      const resp = await fetch("/api/analyze", { method: "POST", body: fd });
      const payload = await resp.json();
      if (!resp.ok) {
        setStatus(payload.error || "解读失败");
        return;
      }
      renderResult(payload.result);
      await refreshState();
      setStatus("解读完成，结果已保存。");
    }

    async function saveResult() {
      if (!state.result) {
        setStatus("没有可保存的结果。");
        return;
      }
      const resp = await fetch("/api/save", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(state.result),
      });
      const payload = await resp.json();
      setStatus(payload.ok ? "结果已保存。" : "保存失败。");
      await refreshState();
    }

    function downloadResult() {
      if (!state.result) {
        setStatus("没有可导出的结果。");
        return;
      }
      const blob = new Blob([JSON.stringify(state.result, null, 2)], { type: "application/json;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${state.result.file_name || "contract_analysis"}.json`;
      a.click();
      URL.revokeObjectURL(url);
    }

    document.querySelectorAll(".nav button").forEach(btn => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".nav button").forEach(x => x.classList.remove("active"));
        btn.classList.add("active");
        const tab = btn.dataset.tab;
        ["analyze", "history", "rules"].forEach(name => {
          $("tab-" + name).classList.toggle("hidden", name !== tab);
        });
      });
    });

    $("analyzeBtn").addEventListener("click", analyzeCurrent);
    $("clearBtn").addEventListener("click", () => {
      $("contractText").value = "";
      $("contractFile").value = "";
      $("fileName").value = "";
      $("hintType").value = "";
      setStatus("已清空。");
    });
    $("saveBtn").addEventListener("click", saveResult);
    $("downloadBtn").addEventListener("click", downloadResult);
    $("refreshBtn").addEventListener("click", refreshState);

    $("contractFile").addEventListener("change", async (ev) => {
      const file = ev.target.files[0];
      if (!file) return;
      $("fileName").value = file.name;
      setStatus("正在读取文件...");
      const fd = new FormData();
      fd.append("file", file);
      fd.append("file_name", file.name);
      const resp = await fetch("/api/analyze", { method: "POST", body: fd });
      const payload = await resp.json();
      if (!resp.ok) {
        setStatus(payload.error || "文件解析失败");
        return;
      }
      $("contractText").value = payload.result.raw_text || "";
      renderResult(payload.result);
      await refreshState();
      setStatus("文件已解析。");
    });

    refreshState();
  </script>
</body>
</html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path in {"/", "/index.html"}:
            body = html_page().encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if parsed.path == "/api/state":
            json_response(self, load_state())
            return
        if parsed.path == "/api/rules":
            json_response(self, {"contract_types": CONTRACT_TYPES, "clauses": CLAUSE_CATALOG, "risk_rules": RISK_RULES})
            return
        self.send_error(404)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urllib.parse.urlparse(self.path)
        try:
            if parsed.path == "/api/analyze":
                self.handle_analyze()
                return
            if parsed.path == "/api/save":
                self.handle_save()
                return
            self.send_error(404)
        except Exception as exc:
            json_response(
                self,
                {
                    "error": str(exc),
                    "trace": traceback.format_exc(limit=3),
                },
                status=500,
            )

    def handle_analyze(self) -> None:
        ctype = self.headers.get("Content-Type", "")
        fields: dict[str, Any] = {}
        files: list[dict[str, Any]] = []
        if ctype.startswith("multipart/form-data"):
            body = read_body(self)
            fields, files = parse_multipart(body, ctype)
        else:
            payload = json.loads(read_body(self) or b"{}")
            fields = payload if isinstance(payload, dict) else {}

        text = str(fields.get("text", "") or "")
        file_name = str(fields.get("file_name", "") or "")
        hint_type = str(fields.get("hint_type", "") or "")
        source = {}
        if files:
            file_item = files[0]
            file_name = file_name or file_item["filename"] or "uploaded_file"
            source = extract_upload_text(file_name, file_item["content"])
            if source.get("text"):
                text = source["text"]
        elif text and not file_name:
            file_name = "pasted_text"

        if not text.strip():
            json_response(self, {"error": "没有可分析的合同文本。请粘贴正文或上传文件。"}, status=400)
            return

        result = analyze_contract(text, file_name=file_name)
        if hint_type:
            for item in CONTRACT_TYPES:
                if item["code"] == hint_type:
                    result["contract_type"] = item["code"]
                    result["contract_type_name"] = item["name"]
                    result["subtypes"] = [item["subtypes"][0]] if item.get("subtypes") else []
                    break

        if source:
            result["source"] = {
                "source_type": source.get("source_type"),
                "warnings": source.get("warnings", []),
            }
            if source.get("pages"):
                result["source"]["page_count"] = len(source["pages"])

        update_state_with_analysis(result)
        json_response(self, {"result": result})

    def handle_save(self) -> None:
        payload = json.loads(read_body(self) or b"{}")
        if not isinstance(payload, dict) or not payload.get("id"):
            json_response(self, {"ok": False, "error": "缺少结果 id"}, status=400)
            return
        state = load_state()
        saved = False
        for idx, item in enumerate(state.get("items", [])):
            if item.get("id") == payload["id"]:
                state["items"][idx] = item
                saved = True
                break
        if not saved:
            state.setdefault("items", []).insert(0, {
                "id": payload["id"],
                "file_name": payload.get("file_name", ""),
                "contract_type": payload.get("contract_type", ""),
                "contract_type_name": payload.get("contract_type_name", ""),
                "subtypes": payload.get("subtypes", []),
                "risk_level": payload.get("risk_level", "low"),
                "analyzed_at": payload.get("analyzed_at", now_iso()),
                "basic_info": payload.get("basic_info", {}),
                "stats": payload.get("stats", {}),
            })
        save_state(state)
        json_response(self, {"ok": True})


def main() -> None:
    ensure_dirs()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"Contract review tool running at http://127.0.0.1:{PORT}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
