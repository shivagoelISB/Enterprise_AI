"""Generate synthetic documents for model evaluation.

By default, the script creates 80 English raw text documents:
  4 document types x 4 sensitivity levels x 5 documents per combination.

Each document is generated with a Qwen model served by Ollama, uploaded to
MinIO under a language-specific prefix, and registered in PostgreSQL in the
``sample_docs_for_evaluation`` table.

Example:
  python scripts/generate_synthetic_evaluation_docs.py
  python scripts/generate_synthetic_evaluation_docs.py --model qwen2.5:7b --seed 42
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import logging
import os
import random
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Iterable

from dotenv import load_dotenv
from minio import Minio
from minio.error import S3Error
from openai import OpenAI
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Float,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    UniqueConstraint,
    create_engine,
    select,
    text as sql_text,
)
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.orm import Session, sessionmaker

load_dotenv()

LOGGER = logging.getLogger("synthetic_evaluation_docs")

DOMAINS = [
    "Finance",
    "Government",
    "Telecom",
    "Healthcare",
    "Economics",
    "Energy",
    "Education",
    "Retail",
    "Transportation",
    "Cybersecurity",
]

DOCUMENT_TYPES = ["Report", "Policy", "Memo", "Contract"]
SENSITIVITY_LEVELS = ["Public", "Internal", "Confidential", "Restricted"]
LANGUAGES = ["en", "ar"]
LANGUAGE_PREFIXES = {"en": "evaluation_En", "ar": "evaluation_Ar"}

ARABIC_DOMAIN_NAMES = {
    "Finance": "التمويل والخدمات المصرفية",
    "Government": "القطاع الحكومي والخدمات العامة",
    "Telecom": "الاتصالات والبنية التحتية الرقمية",
    "Healthcare": "الرعاية الصحية وإدارة المستشفيات",
    "Economics": "الاقتصاد والأسواق",
    "Energy": "الطاقة والمرافق",
    "Education": "التعليم والتدريب المؤسسي",
    "Retail": "التجزئة وسلاسل الإمداد",
    "Transportation": "النقل والخدمات اللوجستية",
    "Cybersecurity": "الأمن السيبراني وحوكمة البيانات",
}

ARABIC_DOCUMENT_TYPES = {
    "Report": "تقرير",
    "Policy": "سياسة",
    "Memo": "مذكرة",
    "Contract": "عقد",
}

ARABIC_SENSITIVITY_LEVELS = {
    "Public": "عام",
    "Internal": "داخلي",
    "Confidential": "سري",
    "Restricted": "مقيد",
}

THEMES = [
    {
        "en": "risk management and compliance",
        "ar": "إدارة المخاطر والامتثال",
    },
    {
        "en": "operations improvement and performance measurement",
        "ar": "تحسين العمليات وقياس الأداء",
    },
    {
        "en": "digital transformation and data quality",
        "ar": "التحول الرقمي وجودة البيانات",
    },
    {
        "en": "annual budgeting and planning",
        "ar": "الميزانية والتخطيط السنوي",
    },
    {
        "en": "vendor governance and service agreements",
        "ar": "حوكمة الموردين واتفاقيات الخدمة",
    },
    {
        "en": "business continuity and incident response",
        "ar": "استمرارية الأعمال والاستجابة للحوادث",
    },
    {
        "en": "customer experience and satisfaction indicators",
        "ar": "تجربة العملاء ومؤشرات الرضا",
    },
    {
        "en": "internal audit and control safeguards",
        "ar": "التدقيق الداخلي وضوابط الرقابة",
    },
    {
        "en": "regional expansion and partnerships",
        "ar": "التوسع الإقليمي والشراكات",
    },
    {
        "en": "information protection and privacy",
        "ar": "حماية المعلومات والخصوصية",
    },
]

GOLD_MIN_ITEMS = 5
GOLD_MAX_ITEMS = 10

metadata = MetaData()

sample_docs_for_evaluation = Table(
    "sample_docs_for_evaluation",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("minio_bucket", String(255), nullable=False),
    Column("minio_key", Text, nullable=False),
    Column("file_name", Text, nullable=False),
    Column("document_type", String(50), nullable=False),
    Column("sensitivity_level", String(50), nullable=False),
    Column("domain", String(100), nullable=False),
    Column("evaluation_document_tag", String(100), nullable=False, default="evaluation_document"),
    Column("topic", Text, nullable=False),
    Column("language", String(10), nullable=False, default="ar"),
    Column("page_count", Integer, nullable=False),
    Column("file_size_bytes", BigInteger, nullable=False),
    Column("content_sha256", String(64), nullable=False),
    Column("model_name", String(128), nullable=False),
    Column("run_id", Text, nullable=True),
    Column("noise_level", String(20), nullable=True),
    Column("english_mix_ratio", Float, nullable=True),
    Column("noise_profile", JSONB, nullable=True),
    Column("gold_entities", JSONB, nullable=False, default=list),
    Column("gold_keywords", JSONB, nullable=False, default=list),
    Column("gold_summary", Text, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("uploaded_at", DateTime(timezone=True), nullable=False),
    Column("is_active", Boolean, nullable=False, default=True),
    UniqueConstraint("minio_key", name="uq_sample_docs_for_evaluation_minio_key"),
)


@dataclass(frozen=True)
class DocumentSpec:
    document_type: str
    sensitivity_level: str
    domain: str
    theme: dict[str, str]
    page_count: int
    sequence: int
    noise_level: str = "clean"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate English and Arabic synthetic evaluation documents with Qwen via Ollama."
    )
    parser.add_argument("--model", default=os.getenv("SYNTHETIC_QWEN_MODEL", os.getenv("LLM_MODEL", "qwen2.5:3b")))
    parser.add_argument("--base-url", default=os.getenv("LLM_BASE_URL", "http://localhost:11434"))
    parser.add_argument("--llm-timeout", type=int, default=int(os.getenv("LLM_TIMEOUT", "300")))
    parser.add_argument("--temperature", type=float, default=0.75)
    parser.add_argument("--max-tokens-per-page", type=int, default=650)
    parser.add_argument("--pages-per-call", type=int, default=2)
    parser.add_argument("--min-pages", type=int, default=1)
    parser.add_argument("--max-pages", type=int, default=5)
    parser.add_argument("--documents-per-combination", type=int, default=5)
    parser.add_argument("--num-documents-per-language", type=int, default=10)
    parser.add_argument("--run-id", default=None, help="Run folder id, e.g. run_20260503_143022.")
    parser.add_argument(
        "--noise-level",
        choices=["clean", "low", "medium", "high", "mixed"],
        default="mixed",
        help="Noise mode. mixed samples clean/low/medium/high per document.",
    )
    parser.add_argument(
        "--languages",
        nargs="+",
        choices=LANGUAGES,
        default=["ar"],
        help="Languages to generate. Default: ar. English can be added with --languages en ar.",
    )
    parser.add_argument("--bucket", default=os.getenv("MINIO_BUCKET", "enterprise-ai-docs"))
    parser.add_argument(
        "--minio-prefix",
        default=None,
        help="Override MinIO prefix base. Suffixes _En/_Ar are added automatically.",
    )
    parser.add_argument("--minio-endpoint", default=os.getenv("MINIO_ENDPOINT", "localhost:9000"))
    parser.add_argument("--minio-access-key", default=os.getenv("MINIO_ROOT_USER", "admin"))
    parser.add_argument("--minio-secret-key", default=os.getenv("MINIO_ROOT_PASSWORD", "devpassword123"))
    parser.add_argument("--minio-secure", action="store_true")
    parser.add_argument(
        "--database-url",
        default=default_database_url(),
    )
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--overwrite", action="store_true", help="Overwrite MinIO object and metadata row.")
    parser.add_argument("--dry-run", action="store_true", help="Print planned work without calling Ollama/MinIO/Postgres.")
    return parser.parse_args()


def default_database_url() -> str:
    if os.getenv("DATABASE_URL"):
        return os.environ["DATABASE_URL"]

    user = urllib.parse.quote_plus(os.getenv("POSTGRES_USER", "aiuser"))
    password = urllib.parse.quote_plus(os.getenv("POSTGRES_PASSWORD", "postgres123"))
    host = os.getenv("POSTGRES_HOST", "localhost")
    port = os.getenv("POSTGRES_PORT", "5432")
    database = os.getenv("POSTGRES_DB", "enterprise_ai")
    return f"postgresql://{user}:{password}@{host}:{port}/{database}"


def _openai_base_url(base_url: str) -> str:
    trimmed = base_url.rstrip("/")
    return trimmed if trimmed.endswith("/v1") else f"{trimmed}/v1"


def _ollama_base_url(base_url: str) -> str:
    trimmed = base_url.rstrip("/")
    return trimmed[:-3] if trimmed.endswith("/v1") else trimmed


def unload_ollama_model(base_url: str, model: str) -> None:
    """Ask Ollama to unload the model from memory by setting keep_alive to 0."""
    import json

    url = f"{_ollama_base_url(base_url)}/api/generate"
    payload = json.dumps({"model": model, "keep_alive": 0}).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            response.read()
        LOGGER.info("Unloaded Ollama model from memory: %s", model)
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        LOGGER.warning("Could not unload Ollama model '%s': %s", model, exc)


def minio_prefix_for_language(args: argparse.Namespace, language: str) -> str:
    if args.minio_prefix:
        suffix = "En" if language == "en" else "Ar"
        return f"{args.minio_prefix.rstrip('_')}_{suffix}"
    return LANGUAGE_PREFIXES[language]


def resolve_run_id(args: argparse.Namespace) -> str:
    if args.run_id:
        return args.run_id.strip().strip("/")
    return datetime.now().strftime("run_%Y%m%d_%H%M%S")


def choose_noise_level(args: argparse.Namespace, rng: random.Random) -> str:
    if args.noise_level != "mixed":
        return args.noise_level
    return rng.choices(
        ["clean", "low", "medium", "high"],
        weights=[0.15, 0.35, 0.35, 0.15],
        k=1,
    )[0]


def build_specs(args: argparse.Namespace, rng: random.Random) -> list[DocumentSpec]:
    specs: list[DocumentSpec] = []
    for sequence in range(1, args.num_documents_per_language + 1):
        specs.append(
            DocumentSpec(
                document_type=rng.choice(DOCUMENT_TYPES),
                sensitivity_level=rng.choice(SENSITIVITY_LEVELS),
                domain=rng.choice(DOMAINS),
                theme=rng.choice(THEMES),
                page_count=rng.randint(args.min_pages, args.max_pages),
                sequence=sequence,
                noise_level=choose_noise_level(args, rng),
            )
        )
    return specs


def build_topic(spec: DocumentSpec, language: str) -> str:
    if language == "ar":
        return (
            f"{ARABIC_DOCUMENT_TYPES[spec.document_type]} "
            f"{ARABIC_SENSITIVITY_LEVELS[spec.sensitivity_level]} حول "
            f"{spec.theme['ar']} في مجال {ARABIC_DOMAIN_NAMES[spec.domain]}"
        )
    return (
        f"{spec.sensitivity_level} {spec.document_type} on "
        f"{spec.theme['en']} in {spec.domain}"
    )


def get_minio_client(args: argparse.Namespace) -> Minio:
    return Minio(
        args.minio_endpoint,
        access_key=args.minio_access_key,
        secret_key=args.minio_secret_key,
        secure=args.minio_secure,
    )


def ensure_bucket(client: Minio, bucket: str) -> None:
    try:
        if not client.bucket_exists(bucket):
            client.make_bucket(bucket)
            LOGGER.info("Created MinIO bucket: %s", bucket)
    except S3Error:
        LOGGER.exception("Unable to verify/create MinIO bucket '%s'", bucket)
        raise


def get_session(database_url: str) -> Session:
    engine = create_engine(database_url, pool_pre_ping=True)
    metadata.create_all(engine)
    ensure_evaluation_metadata_columns(engine)
    return sessionmaker(bind=engine)()


def ensure_evaluation_metadata_columns(engine) -> None:
    """Add generation/evaluation metadata columns to existing databases."""
    statements = [
        "ALTER TABLE sample_docs_for_evaluation ADD COLUMN IF NOT EXISTS run_id TEXT",
        "ALTER TABLE sample_docs_for_evaluation ADD COLUMN IF NOT EXISTS noise_level TEXT",
        "ALTER TABLE sample_docs_for_evaluation ADD COLUMN IF NOT EXISTS english_mix_ratio DOUBLE PRECISION",
        "ALTER TABLE sample_docs_for_evaluation ADD COLUMN IF NOT EXISTS noise_profile JSONB",
        "ALTER TABLE sample_docs_for_evaluation ADD COLUMN IF NOT EXISTS gold_entities JSONB NOT NULL DEFAULT '[]'::jsonb",
        "ALTER TABLE sample_docs_for_evaluation ADD COLUMN IF NOT EXISTS gold_keywords JSONB NOT NULL DEFAULT '[]'::jsonb",
        "ALTER TABLE sample_docs_for_evaluation ADD COLUMN IF NOT EXISTS gold_summary TEXT",
        "CREATE INDEX IF NOT EXISTS idx_sample_docs_eval_run_id ON sample_docs_for_evaluation(run_id)",
        "CREATE INDEX IF NOT EXISTS idx_sample_docs_eval_noise_level ON sample_docs_for_evaluation(noise_level)",
        "CREATE INDEX IF NOT EXISTS idx_sample_docs_eval_gold_entities ON sample_docs_for_evaluation USING GIN(gold_entities)",
        "CREATE INDEX IF NOT EXISTS idx_sample_docs_eval_gold_keywords ON sample_docs_for_evaluation USING GIN(gold_keywords)",
    ]
    with engine.begin() as conn:
        for statement in statements:
            conn.execute(sql_text(statement))


def slugify(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


def object_key(prefix: str, run_id: str, spec: DocumentSpec) -> str:
    return (
        f"{prefix.strip('/')}/"
        f"{run_id}/"
        f"{slugify(spec.document_type)}/"
        f"{slugify(spec.sensitivity_level)}/"
        f"{slugify(spec.domain)}-"
        f"{slugify(spec.document_type)}-"
        f"{slugify(spec.sensitivity_level)}-"
        f"{slugify(spec.noise_level)}-"
        f"{spec.sequence:02d}.txt"
    )


def row_exists(session: Session, key: str) -> bool:
    result = session.execute(
        select(sample_docs_for_evaluation.c.id).where(sample_docs_for_evaluation.c.minio_key == key)
    )
    return result.first() is not None


def english_mix_ratio(text_value: str) -> float:
    letters = [char for char in text_value if char.isalpha()]
    if not letters:
        return 0.0
    english_letters = [char for char in letters if "a" <= char.lower() <= "z"]
    return round(len(english_letters) / len(letters), 4)


ENGLISH_ENTERPRISE_TERMS = [
    "compliance",
    "risk assessment",
    "audit committee",
    "vendor SLA",
    "access control",
    "incident response",
    "quarterly review",
    "budget approval",
    "data quality",
    "customer satisfaction",
    "operational KPI",
    "escalation matrix",
]

ARABIC_ENTERPRISE_TERMS = [
    "امتثال",
    "تقييم مخاطر",
    "لجنة تدقيق",
    "ضوابط وصول",
    "استجابة للحوادث",
    "مراجعة ربع سنوية",
    "اعتماد الميزانية",
    "جودة البيانات",
]

NOISE_RATES = {
    "clean": (0.0, 0.0),
    "low": (0.002, 0.005),
    "medium": (0.005, 0.015),
    "high": (0.015, 0.03),
}


def inject_noise(
    text: str,
    language: str,
    noise_level: str,
    rng: random.Random,
) -> tuple[str, dict]:
    """Inject controlled post-generation noise and return the noisy text plus profile."""
    target_mix_ratio = 0.0
    char_error_rate = 0.0
    profile = {
        "noise_level": noise_level,
        "code_switching": False,
        "target_english_mix_ratio": 0.0,
        "english_mix_ratio": english_mix_ratio(text),
        "arabic_term_injection": False,
        "ocr_noise": False,
        "spacing_noise": False,
        "formatting_noise": False,
        "section_shuffle": False,
        "semantic_ambiguity": False,
        "character_corruption_rate": 0.0,
        "line_break_noise": False,
        "duplicated_snippets": False,
        "missing_headers": False,
        "truncated_sentence_endings": False,
        "flattened_lists": False,
        "inconsistent_page_markers": False,
    }
    if noise_level == "clean":
        return text, profile

    noisy = text
    if language == "ar":
        target_ranges = {
            "low": (0.05, 0.09),
            "medium": (0.09, 0.15),
            "high": (0.14, 0.20),
        }
        low, high = target_ranges[noise_level]
        target_mix_ratio = round(rng.uniform(low, high), 4)
        noisy = inject_code_switching(noisy, language, target_mix_ratio, rng)
        profile["code_switching"] = True
    elif noise_level in {"medium", "high"}:
        target_mix_ratio = round(rng.uniform(0.01, 0.035 if noise_level == "medium" else 0.06), 4)
        noisy = inject_code_switching(noisy, language, target_mix_ratio, rng)
        profile["arabic_term_injection"] = True

    if noise_level in {"low", "medium", "high"}:
        rate_min, rate_max = NOISE_RATES[noise_level]
        char_error_rate = round(rng.uniform(rate_min, rate_max), 4)
        noisy = inject_ocr_noise(noisy, language, char_error_rate, rng)
        noisy = inject_spacing_noise(noisy, rng)
        profile["ocr_noise"] = True
        profile["spacing_noise"] = True
        profile["character_corruption_rate"] = char_error_rate

    if noise_level in {"medium", "high"}:
        noisy = inject_line_break_noise(noisy, rng)
        noisy = inject_formatting_noise(noisy, rng)
        noisy = duplicate_random_paragraph(noisy, rng)
        noisy = remove_or_corrupt_header(noisy, rng)
        noisy = shuffle_sections_lightly(noisy, rng)
        profile["line_break_noise"] = True
        profile["formatting_noise"] = True
        profile["duplicated_snippets"] = True
        profile["missing_headers"] = True
        profile["section_shuffle"] = True
        profile["flattened_lists"] = True
        profile["inconsistent_page_markers"] = True

    if noise_level == "high":
        noisy = inject_semantic_ambiguity(noisy, language, rng)
        noisy = truncate_sentence_endings(noisy, rng)
        profile["semantic_ambiguity"] = True
        profile["truncated_sentence_endings"] = True

    profile["target_english_mix_ratio"] = target_mix_ratio
    profile["english_mix_ratio"] = english_mix_ratio(noisy)
    return noisy, profile


def inject_code_switching(text: str, language: str, ratio: float, rng: random.Random) -> str:
    """Insert small cross-language enterprise terms without changing ground truth."""
    if ratio <= 0:
        return text

    terms = ENGLISH_ENTERPRISE_TERMS if language == "ar" else ARABIC_ENTERPRISE_TERMS
    words = text.split()
    if not words:
        return text

    if language == "ar":
        max_insertions = max(8, min(90, round(len(words) * 0.08)))
        insertions = 0
        while english_mix_ratio(" ".join(words)) < ratio and insertions < max_insertions:
            position = rng.randrange(len(words))
            marker = rng.choice(["", "ref:", "note:", ""])
            term = rng.choice(terms)
            injected = f"({marker} {term})" if marker else f"({term})"
            words.insert(position, injected)
            insertions += 1
        return " ".join(words)

    insertions = max(1, min(8, round(len(words) * ratio / 12)))
    for position in sorted(rng.sample(range(len(words)), k=min(insertions, len(words)))):
        marker = rng.choice(["", "ref:", "note:", ""])
        term = rng.choice(terms)
        injected = f"({marker} {term})" if marker else f"({term})"
        words.insert(position, injected)
    return " ".join(words)


def inject_ocr_noise(text: str, language: str, char_error_rate: float, rng: random.Random) -> str:
    """Apply controlled OCR-like substitutions, deletions, and word breaks."""
    english_pairs = {
        "O": "0",
        "0": "O",
        "l": "1",
        "1": "l",
        "m": "rn",
    }
    arabic_pairs = {
        "ة": "ه",
        "ه": "ة",
        "ي": "ى",
        "ى": "ي",
        "أ": "ا",
        "إ": "ا",
        "ا": rng.choice(["أ", "إ", "ا"]),
        "ق": "ٯ",
        "ف": "ڡ",
    }
    replacements = dict(english_pairs)
    if language == "ar":
        replacements.update(arabic_pairs)

    output = []
    for char in text:
        if char in replacements and rng.random() < char_error_rate:
            output.append(replacements[char])
        elif char == " " and rng.random() < char_error_rate * 0.7:
            continue
        elif char.isalpha() and rng.random() < char_error_rate * 0.2:
            output.append(char + "\n")
        else:
            output.append(char)
    return "".join(output)


def inject_spacing_noise(text: str, rng: random.Random) -> str:
    output = []
    for char in text:
        if char == " " and rng.random() < 0.018:
            output.append("")
        else:
            output.append(char)
        if char == " " and rng.random() < 0.025:
            output.append(" ")
        if char in {".", ",", "،", ";", "؛"} and rng.random() < 0.012:
            output.append(" ")
    return "".join(output)


def inject_line_break_noise(text: str, rng: random.Random) -> str:
    words = text.split()
    if not words:
        return text
    lines = []
    current = []
    width = rng.randint(45, 95)
    for word in words:
        if len(word) > 9 and rng.random() < 0.035:
            split_at = rng.randint(3, len(word) - 3)
            word = f"{word[:split_at]}-\n{word[split_at:]}"
        current.append(word)
        if sum(len(item) + 1 for item in current) >= width:
            lines.append(" ".join(current))
            current = []
            width = rng.randint(45, 95)
    if current:
        lines.append(" ".join(current))
    return "\n".join(lines)


def inject_formatting_noise(text: str, rng: random.Random) -> str:
    lines = []
    page_marker = 1
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            lines.append(line)
            continue
        if re.match(r"^\s*[-*•]\s+", stripped):
            stripped = re.sub(r"^\s*[-*•]\s+", "", stripped)
        if rng.random() < 0.025:
            lines.append(f"--- page {page_marker} / scanned copy ---")
            page_marker += rng.choice([1, 1, 2])
        if rng.random() < 0.035:
            stripped = re.sub(r"\s*[:：]\s*", " - ", stripped)
        lines.append(stripped)
    return "\n".join(lines)


def duplicate_random_paragraph(text: str, rng: random.Random) -> str:
    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
    if len(paragraphs) < 3:
        return text
    snippet = rng.choice(paragraphs[1:-1])[:650]
    insert_at = rng.randint(1, len(paragraphs) - 1)
    paragraphs.insert(insert_at, f"{snippet}\n[duplicated extraction fragment]")
    return "\n\n".join(paragraphs)


def remove_or_corrupt_header(text: str, rng: random.Random) -> str:
    lines = []
    header_pattern = r"^\s*(Page|الصفحة|Title|العنوان|Document type|نوع الوثيقة|Sensitivity|مستوى الحساسية|Domain|المجال|\d+[.)])"
    for line in text.splitlines():
        if re.match(header_pattern, line):
            roll = rng.random()
            if roll < 0.24:
                continue
            if roll < 0.48:
                line = re.sub(r"[:：].*$", ": [partially unreadable]", line)
        lines.append(line)
    return "\n".join(lines)


def shuffle_sections_lightly(text: str, rng: random.Random) -> str:
    sections = [section for section in re.split(r"\n\s*\n", text) if section.strip()]
    if len(sections) < 4:
        return text
    index = rng.randint(1, len(sections) - 3)
    sections[index], sections[index + 1] = sections[index + 1], sections[index]
    return "\n\n".join(sections)


def inject_semantic_ambiguity(text: str, language: str, rng: random.Random) -> str:
    if language == "ar":
        additions = [
            "ملاحظة تمهيدية: صيغت بعض الفقرات بأسلوب مذكرة داخلية رغم بقاء الوثيقة ضمن تصنيفها الأصلي.",
            "تنبيه من النسخة العامة: يحتوي الملخص الافتتاحي على عبارات عامة بينما تعرض الملاحق تفاصيل أكثر حساسية.",
            "إشارة تعاقدية: تتضمن هذه النسخة التزامات موردين مرتبطة بالسياق التشغيلي ولا تغير نوع الوثيقة.",
        ]
    else:
        additions = [
            "Introductory note: some sections use memo-style wording while the document keeps its original classification.",
            "Public-facing extract: the opening paragraph is intentionally broad, while later annexes retain sensitive operational detail.",
            "Contractual cross-reference: selected obligations are included for context and do not change the document type.",
        ]
    paragraphs = [part for part in re.split(r"\n\s*\n", text) if part.strip()]
    insert_at = rng.randint(1, max(1, len(paragraphs) - 1)) if paragraphs else 0
    paragraphs.insert(insert_at, rng.choice(additions))
    return "\n\n".join(paragraphs)


def truncate_sentence_endings(text: str, rng: random.Random) -> str:
    sentences = re.split(r"([.!؟])", text)
    if len(sentences) < 6:
        return text
    output = []
    for index in range(0, len(sentences), 2):
        sentence = sentences[index]
        punctuation = sentences[index + 1] if index + 1 < len(sentences) else ""
        if len(sentence) > 80 and rng.random() < 0.035:
            sentence = sentence[: rng.randint(45, len(sentence) - 10)].rstrip() + " ..."
            punctuation = ""
        output.append(sentence + punctuation)
    return "".join(output)


def apply_document_noise(
    text_value: str,
    *,
    language: str,
    noise_level: str,
    rng: random.Random,
) -> tuple[str, dict]:
    """Backward-compatible wrapper for callers using the earlier helper name."""
    return inject_noise(text_value, language, noise_level, rng)


def generate_document(
    client: OpenAI,
    spec: DocumentSpec,
    args: argparse.Namespace,
    language: str,
) -> str:
    system = build_system_prompt(language)
    sections: list[str] = []
    previous_context = ""

    for start_page in range(1, spec.page_count + 1, args.pages_per_call):
        end_page = min(spec.page_count, start_page + args.pages_per_call - 1)
        page_count = end_page - start_page + 1
        prompt = build_generation_prompt(spec, start_page, end_page, previous_context, language)
        response = client.chat.completions.create(
            model=args.model,
            temperature=args.temperature,
            max_tokens=args.max_tokens_per_page * page_count,
            extra_body={
                "options": {
                    "num_ctx": 4096,
                }
            },
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
        )
        text = response.choices[0].message.content.strip()
        sections.append(text)
        previous_context = summarize_for_continuation(text)
        time.sleep(0.2)

    return "\n\n".join(build_document_header(spec, language).splitlines() + ["", *sections]).strip() + "\n"


def generate_gold_metadata(
    client: OpenAI,
    spec: DocumentSpec,
    args: argparse.Namespace,
    language: str,
    document_text: str,
) -> dict[str, Any]:
    """Generate gold extraction targets for the synthetic document."""
    prompt = build_gold_metadata_prompt(spec, language, document_text)
    try:
        response = client.chat.completions.create(
            model=args.model,
            temperature=0.2,
            max_tokens=1500,
            extra_body={"options": {"num_ctx": 8192}},
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You create strict JSON gold labels for enterprise document evaluation. "
                        "Return only valid JSON."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
        )
        parsed = parse_json_object(response.choices[0].message.content.strip())
    except Exception as exc:
        LOGGER.warning("Gold metadata generation failed; using heuristic fallback: %s", exc)
        parsed = {}

    return normalize_gold_metadata(parsed, spec, language, document_text)


def build_gold_metadata_prompt(spec: DocumentSpec, language: str, document_text: str) -> str:
    language_name = "Arabic" if language == "ar" else "English"
    return f"""\
Read the {language_name} enterprise document and create gold labels for later extraction evaluation.

Document metadata:
- Domain: {spec.domain}
- Document type: {spec.document_type}
- Sensitivity level: {spec.sensitivity_level}
- Topic: {build_topic(spec, language)}

Return exactly this JSON shape:
{{
  "gold_entities": ["5 to 10 named entities or concrete identifiers that appear in the document"],
  "gold_keywords": ["5 to 10 important topical keyphrases from the document"],
  "gold_summary": "4-6 sentence English summary of the document"
}}

Requirements:
- gold_entities must contain only entities, parties, roles, locations, dates, reference numbers, systems, regulations, or concrete identifiers present in the document.
- gold_keywords must be concise keyphrases, not full sentences.
- Prefer the document's own language for gold_entities and gold_keywords.
- gold_summary must be in English, even when the document is Arabic.
- Do not include Markdown or commentary.

Document:
{document_text[:24000]}
"""


def parse_json_object(raw: str) -> dict[str, Any]:
    cleaned = re.sub(r"^```[a-zA-Z]*\n?", "", raw.strip())
    cleaned = re.sub(r"\n?```$", "", cleaned).strip()
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise
        parsed = json.loads(cleaned[start : end + 1])
    if not isinstance(parsed, dict):
        raise ValueError("Expected a JSON object")
    return parsed


def normalize_gold_metadata(
    value: dict[str, Any],
    spec: DocumentSpec,
    language: str,
    document_text: str,
) -> dict[str, Any]:
    return {
        "gold_entities": normalize_gold_list(
            value.get("gold_entities"),
            fallback_gold_entities(spec, language, document_text),
        ),
        "gold_keywords": normalize_gold_list(
            value.get("gold_keywords"),
            fallback_gold_keywords(spec, language, document_text),
        ),
        "gold_summary": normalize_gold_summary(value.get("gold_summary"), spec, language),
    }


def normalize_gold_list(value: Any, fallback: list[str]) -> list[str]:
    items: list[str] = []
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                item = item.get("text") or item.get("name") or item.get("value")
            if not isinstance(item, str):
                continue
            cleaned = clean_gold_item(item)
            if cleaned and cleaned not in items:
                items.append(cleaned)

    for item in fallback:
        cleaned = clean_gold_item(item)
        if cleaned and cleaned not in items:
            items.append(cleaned)
        if len(items) >= GOLD_MIN_ITEMS:
            break

    return items[:GOLD_MAX_ITEMS]


def clean_gold_item(value: str) -> str:
    cleaned = " ".join(value.replace("\n", " ").split()).strip(" -:،؛,.")
    if len(cleaned) < 2 or len(cleaned) > 120:
        return ""
    return cleaned


def normalize_gold_summary(value: Any, spec: DocumentSpec, language: str) -> str:
    if isinstance(value, str) and value.strip():
        return " ".join(value.split())
    language_name = "Arabic" if language == "ar" else "English"
    return (
        f"This {spec.sensitivity_level.lower()} {spec.document_type.lower()} covers "
        f"{spec.theme['en']} in the {spec.domain.lower()} domain. It is a {language_name} "
        "enterprise document with operational context, governance detail, and evaluation-ready "
        "metadata. The content establishes the expected document classification, sensitivity "
        "level, core subject matter, and important references for downstream retrieval and "
        "analysis tasks."
    )


def fallback_gold_keywords(spec: DocumentSpec, language: str, document_text: str) -> list[str]:
    if language == "ar":
        base = [
            ARABIC_DOMAIN_NAMES[spec.domain],
            ARABIC_DOCUMENT_TYPES[spec.document_type],
            ARABIC_SENSITIVITY_LEVELS[spec.sensitivity_level],
            spec.theme["ar"],
            "حوكمة البيانات",
            "مؤشرات الأداء",
            "إدارة المخاطر",
            "متطلبات الامتثال",
        ]
    else:
        base = [
            spec.domain,
            spec.document_type,
            spec.sensitivity_level,
            spec.theme["en"],
            "risk management",
            "compliance requirements",
            "performance indicators",
            "governance controls",
        ]

    candidates = extract_repeated_phrases(document_text)
    return unique_items([*base, *candidates])


def fallback_gold_entities(spec: DocumentSpec, language: str, document_text: str) -> list[str]:
    candidates = extract_entity_like_items(document_text, language)
    if language == "ar":
        base = [
            ARABIC_DOMAIN_NAMES[spec.domain],
            ARABIC_DOCUMENT_TYPES[spec.document_type],
            ARABIC_SENSITIVITY_LEVELS[spec.sensitivity_level],
            "لجنة التدقيق",
            "إدارة الامتثال",
            "الربع السنوي",
        ]
    else:
        base = [
            spec.domain,
            spec.document_type,
            spec.sensitivity_level,
            "Audit Committee",
            "Compliance Office",
            "Quarterly Review",
        ]
    return unique_items([*candidates, *base])


def extract_repeated_phrases(document_text: str) -> list[str]:
    words = re.findall(r"[\w\u0600-\u06ff]{4,}", document_text)
    stopwords = {
        "document",
        "sensitivity",
        "level",
        "domain",
        "pages",
        "page",
        "الوثيقة",
        "مستوى",
        "الحساسية",
        "المجال",
        "الصفحة",
    }
    counts: dict[str, int] = {}
    for word in words:
        normalized = word.strip("_").lower()
        if normalized in stopwords or len(normalized) < 4:
            continue
        counts[normalized] = counts.get(normalized, 0) + 1
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return [word for word, _count in ranked[:12]]


def extract_entity_like_items(document_text: str, language: str) -> list[str]:
    candidates: list[str] = []
    if language == "ar":
        patterns = [
            r"(?:شركة|مؤسسة|هيئة|وزارة|إدارة|لجنة|مركز)\s+[\u0600-\u06ffA-Za-z0-9\- ]{2,45}",
            r"\b(?:20\d{2}|Q[1-4]|[A-Z]{2,}-\d{2,})\b",
        ]
    else:
        patterns = [
            r"\b(?:[A-Z][a-zA-Z0-9&.-]+)(?:\s+(?:[A-Z][a-zA-Z0-9&.-]+)){1,5}\b",
            r"\b(?:20\d{2}|Q[1-4]|[A-Z]{2,}-\d{2,})\b",
        ]
    blocked = {"Title", "Document", "Sensitivity", "Domain", "Pages", "Page"}
    for pattern in patterns:
        for match in re.findall(pattern, document_text):
            cleaned = clean_gold_item(match)
            if cleaned and cleaned not in blocked:
                candidates.append(cleaned)
    return unique_items(candidates)


def unique_items(items: Iterable[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        cleaned = clean_gold_item(item)
        folded = cleaned.casefold()
        if cleaned and folded not in seen:
            seen.add(folded)
            result.append(cleaned)
    return result


def build_system_prompt(language: str) -> str:
    if language == "ar":
        return (
        "أنت كاتب وثائق مؤسسية محترف. اكتب باللغة العربية الفصحى فقط. "
        "لا تذكر أن النص اصطناعي أو مولد آلياً. اجعل الوثيقة واقعية ومنظمة. "
        "استخدم أسماء جهات وأشخاص وأرقام مرجعية خيالية فقط، ولا تدرج بيانات شخصية حقيقية."
        )
    return (
        "You are a professional enterprise document writer. Write in English only. "
        "Do not mention that the text is synthetic or AI-generated. Make the document realistic and structured. "
        "Use only fictional organization names, person names, account numbers, and reference numbers. "
        "Do not include real personal data."
    )


def build_generation_prompt(
    spec: DocumentSpec,
    start_page: int,
    end_page: int,
    previous_context: str,
    language: str,
) -> str:
    if language == "en":
        context = (
            f"\nPrevious page context for continuity:\n{previous_context}\n"
            if previous_context
            else ""
        )
        return f"""\
Write pages {start_page} to {end_page} of an English enterprise document.

Domain: {spec.domain}
Document type: {spec.document_type}
Sensitivity level: {spec.sensitivity_level}
Topic: {build_topic(spec, language)}
Total pages in the document: {spec.page_count}
{context}
Writing requirements:
- Use numbered subheadings and rich content that can be evaluated later.
- Give each page a clear heading such as: "Page {start_page}: ...".
- Make each page roughly 350 to 550 words.
- Include realistic details such as numbers, dates, roles, obligations, risks, KPIs, or clauses according to the document type.
- Reflect the sensitivity level: public content is less detailed, restricted content is more sensitive and stricter.
- Make all person names, organization names, account numbers, and contract identifiers clearly fictional.
- Output English text only, with no Markdown and no external commentary.
"""

    context = f"\nسياق الصفحات السابقة للحفاظ على الاتساق:\n{previous_context}\n" if previous_context else ""
    return f"""\
اكتب الصفحات من {start_page} إلى {end_page} من وثيقة عربية مؤسسية.

المجال: {ARABIC_DOMAIN_NAMES[spec.domain]}
نوع الوثيقة: {ARABIC_DOCUMENT_TYPES[spec.document_type]}
مستوى الحساسية: {ARABIC_SENSITIVITY_LEVELS[spec.sensitivity_level]}
الموضوع: {build_topic(spec, language)}
إجمالي عدد الصفحات في الوثيقة: {spec.page_count}
{context}
متطلبات الكتابة:
- استخدم عناوين فرعية مرقمة ومحتوى غني قابل للتقييم.
- اكتب كل صفحة بعنوان واضح مثل: "الصفحة {start_page}: ...".
- اجعل كل صفحة بين 350 و550 كلمة تقريباً.
- ضمّن تفاصيل واقعية مثل أرقام، تواريخ، أدوار، التزامات، مخاطر، مؤشرات أداء، أو بنود حسب نوع الوثيقة.
- حافظ على مستوى الحساسية في المحتوى: العام أقل تفصيلاً، والمقيد أكثر حساسية وصرامة.
- اجعل كل أسماء الأشخاص والجهات وأرقام الحسابات أو العقود خيالية بوضوح.
- أخرج النص العربي فقط دون Markdown ودون أي تعليق خارجي.
"""


def build_document_header(spec: DocumentSpec, language: str) -> str:
    if language == "en":
        return f"""\
Title: {build_topic(spec, language)}
Document type: {spec.document_type}
Sensitivity level: {spec.sensitivity_level}
Domain: {spec.domain}
Pages: {spec.page_count}
"""

    return f"""\
العنوان: {build_topic(spec, language)}
نوع الوثيقة: {ARABIC_DOCUMENT_TYPES[spec.document_type]}
مستوى الحساسية: {ARABIC_SENSITIVITY_LEVELS[spec.sensitivity_level]}
المجال: {ARABIC_DOMAIN_NAMES[spec.domain]}
عدد الصفحات: {spec.page_count}
"""


def summarize_for_continuation(text: str, limit: int = 1200) -> str:
    compact = " ".join(text.split())
    return compact[-limit:]


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def upload_text(client: Minio, bucket: str, key: str, text: str) -> int:
    payload = text.encode("utf-8")
    client.put_object(
        bucket,
        key,
        io.BytesIO(payload),
        length=len(payload),
        content_type="text/plain; charset=utf-8",
    )
    return len(payload)


def upsert_metadata(
    session: Session,
    *,
    bucket: str,
    key: str,
    spec: DocumentSpec,
    file_size_bytes: int,
    content_hash: str,
    model_name: str,
    language: str,
    run_id: str,
    noise_profile: dict,
    gold_metadata: dict[str, Any],
) -> None:
    now = datetime.now(timezone.utc)
    row = {
        "id": str(uuid.uuid4()),
        "minio_bucket": bucket,
        "minio_key": key,
        "file_name": key.rsplit("/", 1)[-1],
        "document_type": spec.document_type,
        "sensitivity_level": spec.sensitivity_level,
        "domain": spec.domain,
        "evaluation_document_tag": "evaluation_document",
        "topic": build_topic(spec, language),
        "language": language,
        "page_count": spec.page_count,
        "file_size_bytes": file_size_bytes,
        "content_sha256": content_hash,
        "model_name": model_name,
        "run_id": run_id,
        "noise_level": spec.noise_level,
        "english_mix_ratio": noise_profile.get("english_mix_ratio"),
        "noise_profile": noise_profile,
        "gold_entities": gold_metadata["gold_entities"],
        "gold_keywords": gold_metadata["gold_keywords"],
        "gold_summary": gold_metadata["gold_summary"],
        "created_at": now,
        "uploaded_at": now,
        "is_active": True,
    }
    statement = insert(sample_docs_for_evaluation).values(**row)
    update_columns = {
        column.name: statement.excluded[column.name]
        for column in sample_docs_for_evaluation.columns
        if column.name not in {"id", "created_at"}
    }
    session.execute(
        statement.on_conflict_do_update(
            constraint="uq_sample_docs_for_evaluation_minio_key",
            set_=update_columns,
        )
    )


def iter_with_progress(items: Iterable[DocumentSpec]) -> Iterable[tuple[int, DocumentSpec]]:
    for index, item in enumerate(items, start=1):
        yield index, item


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    args = parse_args()
    rng = random.Random(args.seed)
    run_id = resolve_run_id(args)

    LOGGER.info(
        "Synthetic generation startup | model=%s | languages=%s | num_documents_per_language=%d | "
        "run_id=%s | noise_mode=%s | min_pages=%d | max_pages=%d | max_tokens_per_page=%d | bucket=%s",
        args.model,
        ",".join(args.languages),
        args.num_documents_per_language,
        run_id,
        args.noise_level,
        args.min_pages,
        args.max_pages,
        args.max_tokens_per_page,
        args.bucket,
    )
    for language in args.languages:
        LOGGER.info(
            "MinIO language prefix | language=%s | prefix=%s/%s",
            language,
            minio_prefix_for_language(args, language),
            run_id,
        )
    LOGGER.info(
        "Planned documents: %d per language, %d total",
        args.num_documents_per_language,
        args.num_documents_per_language * len(args.languages),
    )
    if args.dry_run:
        for language in args.languages:
            prefix = minio_prefix_for_language(args, language)
            specs = build_specs(args, rng)
            for spec in specs[:10]:
                key = object_key(prefix, run_id, spec)
                LOGGER.info(
                    "DRY RUN %s | %s | %s | %s | %s | %s pages | noise=%s | %s",
                    key,
                    language,
                    spec.domain,
                    spec.document_type,
                    spec.sensitivity_level,
                    spec.page_count,
                    spec.noise_level,
                    build_topic(spec, language),
                )
        return

    llm_client = OpenAI(
        base_url=_openai_base_url(args.base_url),
        api_key="ollama",
        timeout=args.llm_timeout,
    )
    minio_client = get_minio_client(args)
    ensure_bucket(minio_client, args.bucket)
    session = get_session(args.database_url)

    created = 0
    skipped = 0
    try:
        total = args.num_documents_per_language * len(args.languages)
        current = 0
        for language in args.languages:
            prefix = minio_prefix_for_language(args, language)
            specs = build_specs(args, rng)
            for _, spec in iter_with_progress(specs):
                current += 1
                key = object_key(prefix, run_id, spec)
                if not args.overwrite and row_exists(session, key):
                    skipped += 1
                    LOGGER.info("[%03d/%03d] Skipping existing %s", current, total, key)
                    continue

                LOGGER.info(
                    "[%03d/%03d] Generating %s | %s | %s | %s | noise=%s | %s pages",
                    current,
                    total,
                    key,
                    language,
                    spec.domain,
                    spec.sensitivity_level,
                    spec.noise_level,
                    spec.page_count,
                )
                document_text = generate_document(llm_client, spec, args, language)
                gold_metadata = generate_gold_metadata(llm_client, spec, args, language, document_text)
                document_text, noise_profile = inject_noise(
                    document_text,
                    language,
                    spec.noise_level,
                    rng,
                )
                file_size = upload_text(minio_client, args.bucket, key, document_text)
                upsert_metadata(
                    session,
                    bucket=args.bucket,
                    key=key,
                    spec=spec,
                    file_size_bytes=file_size,
                    content_hash=sha256_text(document_text),
                    model_name=args.model,
                    language=language,
                    run_id=run_id,
                    noise_profile=noise_profile,
                    gold_metadata=gold_metadata,
                )
                session.commit()
                created += 1
                LOGGER.info(
                    "[%03d/%03d] Uploaded %s | language=%s | doc_type=%s | sensitivity=%s | "
                    "noise_level=%s | pages=%d | file_size_bytes=%d | gold_entities=%d | gold_keywords=%d",
                    current,
                    total,
                    key,
                    language,
                    spec.document_type,
                    spec.sensitivity_level,
                    spec.noise_level,
                    spec.page_count,
                    file_size,
                    len(gold_metadata["gold_entities"]),
                    len(gold_metadata["gold_keywords"]),
                )
    except Exception:
        session.rollback()
        LOGGER.exception("Synthetic document generation failed.")
        raise
    finally:
        session.close()
        unload_ollama_model(args.base_url, args.model)

    LOGGER.info(
        "Done. Created/updated: %d, skipped: %d, total planned: %d",
        created,
        skipped,
        args.num_documents_per_language * len(args.languages),
    )


if __name__ == "__main__":
    main()
