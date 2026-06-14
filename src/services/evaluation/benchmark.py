"""Synthetic benchmark dataset for evaluation.

Generates representative documents and queries for each supported
document type so that evaluations can run without external data.
"""

from __future__ import annotations

from src.services.chunking.models import (
    ClauseNode,
    DocType,
    Document,
    HeadingNode,
    SlideBlock,
    SourceType,
    SpeakerTurn,
    StructureMetadata,
    TableBlock,
)
from src.services.evaluation.models import BenchmarkQuery, BenchmarkRecord


def build_benchmark_dataset() -> list[BenchmarkRecord]:
    """Return a list of synthetic benchmark records covering all doc types."""
    return [
        _legal_benchmark(),
        _report_benchmark(),
        _spreadsheet_benchmark(),
        _slides_benchmark(),
        _meeting_benchmark(),
        _arabic_legal_benchmark(),
    ]


# ── legal ────────────────────────────────────────────────────────────

def _legal_benchmark() -> BenchmarkRecord:
    clauses = [
        ClauseNode("1", "1. Definitions. In this Policy the following terms shall have the meanings set out below. 'Data Controller' means the entity that determines the purposes and means of the processing of personal data.", 0, 180),
        ClauseNode("2", "2. Scope. This Policy applies to all employees, contractors, and third-party agents who access, process, or store personal data on behalf of the organisation. It covers all forms of personal data.", 181, 360),
        ClauseNode("3", "3. Data Collection. Personal data shall only be collected for specified, explicit and legitimate purposes. The data subject must be informed of the purpose at the time of collection.", 361, 540),
        ClauseNode("3.1", "3.1 Consent. Where consent is the legal basis for processing, it must be freely given, specific, informed and unambiguous. The data subject may withdraw consent at any time.", 541, 720, "3"),
        ClauseNode("3.2", "3.2 Retention. Personal data shall not be kept for longer than is necessary for the purposes for which it is processed. Retention periods must be documented and reviewed annually.", 721, 900, "3"),
        ClauseNode("4", "4. Data Security. Appropriate technical and organisational measures shall be implemented to ensure a level of security appropriate to the risk, including encryption, access controls, and regular audits.", 901, 1100),
        ClauseNode("5", "5. Breach Notification. In the event of a personal data breach, the Data Controller shall notify the supervisory authority within 72 hours of becoming aware of the breach. Affected data subjects shall be notified without undue delay.", 1101, 1350),
    ]
    text = "\n".join(c.text for c in clauses)
    doc = Document(
        doc_id="bench-legal-001",
        source_type=SourceType.PDF,
        doc_type=DocType.POLICY,
        title="Data Protection Policy v2.1",
        language="en",
        text=text,
        structure=StructureMetadata(clauses=clauses),
    )
    queries = [
        BenchmarkQuery(
            query_id="q-legal-001",
            text="What is the breach notification period?",
            expected_doc_ids=["bench-legal-001"],
            expected_chunk_ids=[],
            expected_citations=["Clause 5"],
        ),
        BenchmarkQuery(
            query_id="q-legal-002",
            text="How long can personal data be retained?",
            expected_doc_ids=["bench-legal-001"],
            expected_chunk_ids=[],
            expected_citations=["Clause 3.2"],
        ),
    ]
    return BenchmarkRecord(doc_id=doc.doc_id, document=doc, queries=queries)


# ── report ───────────────────────────────────────────────────────────

def _report_benchmark() -> BenchmarkRecord:
    text = (
        "EXECUTIVE SUMMARY\n\n"
        "This quarterly report covers the period January through March 2025. "
        "Revenue grew by 12% year-over-year, driven primarily by expansion in the "
        "GCC region. Operating expenses remained flat due to cost optimisation "
        "initiatives implemented in Q4 2024.\n\n"
        "REVENUE ANALYSIS\n\n"
        "Total revenue for Q1 2025 reached SAR 450 million, compared to SAR 401 million "
        "in Q1 2024. The enterprise segment contributed 65% of total revenue, "
        "while the consumer segment accounted for the remaining 35%. Key growth "
        "drivers include new government contracts and expansion of managed services.\n\n"
        "COST MANAGEMENT\n\n"
        "Operating expenses totalled SAR 320 million, a 2% decrease from Q4 2024. "
        "Headcount was reduced by 3% through natural attrition. Infrastructure costs "
        "declined following the migration of 40% of workloads to private cloud.\n\n"
        "OUTLOOK\n\n"
        "Management expects continued growth in Q2 2025 supported by a strong pipeline "
        "of government digital transformation projects. The company will invest SAR 50 million "
        "in AI capabilities during H1 2025."
    )
    headings = [
        HeadingNode(1, "EXECUTIVE SUMMARY", 0, 18),
        HeadingNode(1, "REVENUE ANALYSIS", text.index("REVENUE ANALYSIS"), text.index("REVENUE ANALYSIS") + 16),
        HeadingNode(1, "COST MANAGEMENT", text.index("COST MANAGEMENT"), text.index("COST MANAGEMENT") + 15),
        HeadingNode(1, "OUTLOOK", text.index("OUTLOOK"), text.index("OUTLOOK") + 7),
    ]
    doc = Document(
        doc_id="bench-report-001",
        source_type=SourceType.PDF,
        doc_type=DocType.REPORT,
        title="Q1 2025 Quarterly Financial Report",
        language="en",
        text=text,
        structure=StructureMetadata(headings=headings),
    )
    queries = [
        BenchmarkQuery(
            query_id="q-report-001",
            text="What was the total revenue in Q1 2025?",
            expected_doc_ids=["bench-report-001"],
        ),
        BenchmarkQuery(
            query_id="q-report-002",
            text="How much will be invested in AI?",
            expected_doc_ids=["bench-report-001"],
        ),
    ]
    return BenchmarkRecord(doc_id=doc.doc_id, document=doc, queries=queries)


# ── spreadsheet ──────────────────────────────────────────────────────

def _spreadsheet_benchmark() -> BenchmarkRecord:
    table = TableBlock(
        sheet_name="Finance_Q1",
        headers=["Department", "Month", "Revenue", "Expense", "Headcount"],
        rows=[
            ["IT", "Jan", "120000", "85000", "45"],
            ["IT", "Feb", "125000", "87000", "44"],
            ["IT", "Mar", "130000", "84000", "44"],
            ["HR", "Jan", "0", "42000", "12"],
            ["HR", "Feb", "0", "43000", "12"],
            ["HR", "Mar", "0", "41000", "11"],
            ["Sales", "Jan", "320000", "95000", "30"],
            ["Sales", "Feb", "340000", "98000", "31"],
            ["Sales", "Mar", "360000", "100000", "32"],
        ],
        start_row=0,
        end_row=9,
    )
    text = "\n".join(
        f"{table.sheet_name}\t" + "\t".join(row) for row in [table.headers] + table.rows
    )
    doc = Document(
        doc_id="bench-xlsx-001",
        source_type=SourceType.XLSX,
        doc_type=DocType.SPREADSHEET,
        title="Q1 Financial Summary",
        language="en",
        text=text,
        structure=StructureMetadata(tables=[table]),
    )
    queries = [
        BenchmarkQuery(
            query_id="q-xlsx-001",
            text="What is the IT department's revenue in March?",
            expected_doc_ids=["bench-xlsx-001"],
        ),
    ]
    return BenchmarkRecord(doc_id=doc.doc_id, document=doc, queries=queries)


# ── slides ───────────────────────────────────────────────────────────

def _slides_benchmark() -> BenchmarkRecord:
    slides = [
        SlideBlock(1, "Company Overview", "Founded in 2010. Headquarters in Riyadh. 2,500 employees across GCC."),
        SlideBlock(2, "Mission Statement", "To deliver enterprise AI solutions that are secure, compliant, and multilingual."),
        SlideBlock(3, "Q1 Highlights", "Revenue: SAR 450M (+12% YoY)\nNew contracts: 15\nCustomer retention: 97%"),
        SlideBlock(4, "Product Roadmap", "H1 2025: Launch RAG platform\nH2 2025: Agentic workflows\n2026: Full multimodal support"),
        SlideBlock(5, "Thank You", "Questions? Contact: ai-team@company.sa"),
    ]
    text = "\n\n".join(f"Slide {s.slide_no}: {s.title}\n{s.body}" for s in slides)
    doc = Document(
        doc_id="bench-pptx-001",
        source_type=SourceType.PPTX,
        doc_type=DocType.SLIDES,
        title="Company Strategy Deck Q1 2025",
        language="en",
        text=text,
        structure=StructureMetadata(slides=slides),
    )
    queries = [
        BenchmarkQuery(
            query_id="q-pptx-001",
            text="What is planned for H2 2025?",
            expected_doc_ids=["bench-pptx-001"],
        ),
    ]
    return BenchmarkRecord(doc_id=doc.doc_id, document=doc, queries=queries)


# ── meeting transcript ───────────────────────────────────────────────

def _meeting_benchmark() -> BenchmarkRecord:
    turns = [
        SpeakerTurn("Ahmed", "Good morning everyone. Let us begin with the status update on the data migration project.", 0, 8000),
        SpeakerTurn("Sara", "The migration is 70% complete. We finished the customer database last week and are now working on the transaction history.", 8001, 20000),
        SpeakerTurn("Ahmed", "What about the data validation checks?", 20001, 25000),
        SpeakerTurn("Sara", "We have automated validation running after each batch. So far the error rate is below 0.1%.", 25001, 35000),
        SpeakerTurn("Khalid", "I want to raise a concern about the timeline. The compliance team needs at least two weeks to review before go-live.", 35001, 48000),
        SpeakerTurn("Ahmed", "Good point. Action item: Sara to share the migration schedule with compliance by end of week.", 48001, 58000),
        SpeakerTurn("Sara", "Will do. I will also prepare a rollback plan in case we hit issues during go-live.", 58001, 68000),
        SpeakerTurn("Ahmed", "Excellent. Let us move to the next topic. Khalid, can you give us an update on the new API gateway?", 68001, 78000),
    ]
    text = "\n".join(f"[{t.speaker}] {t.text}" for t in turns)
    doc = Document(
        doc_id="bench-meeting-001",
        source_type=SourceType.TRANSCRIPT,
        doc_type=DocType.TRANSCRIPT,
        title="Weekly Engineering Sync — 2025-03-15",
        language="en",
        text=text,
        structure=StructureMetadata(speaker_turns=turns),
    )
    queries = [
        BenchmarkQuery(
            query_id="q-meet-001",
            text="What is the action item from the meeting?",
            expected_doc_ids=["bench-meeting-001"],
        ),
        BenchmarkQuery(
            query_id="q-meet-002",
            text="What is the current status of the data migration?",
            expected_doc_ids=["bench-meeting-001"],
        ),
    ]
    return BenchmarkRecord(doc_id=doc.doc_id, document=doc, queries=queries)


# ── Arabic legal document ────────────────────────────────────────────

def _arabic_legal_benchmark() -> BenchmarkRecord:
    text = (
        "\u0627\u0644\u0645\u0627\u062F\u0629 1 - \u0627\u0644\u062A\u0639\u0631\u064A\u0641\u0627\u062A\n"   # المادة 1 - التعريفات
        "\u064A\u0642\u0635\u062F \u0628\u0627\u0644\u0645\u0635\u0637\u0644\u062D\u0627\u062A \u0627\u0644\u062A\u0627\u0644\u064A\u0629 \u0641\u064A \u0647\u0630\u0627 \u0627\u0644\u0646\u0638\u0627\u0645 \u0627\u0644\u0645\u0639\u0627\u0646\u064A \u0627\u0644\u0645\u0628\u064A\u0646\u0629 \u0623\u0645\u0627\u0645 \u0643\u0644 \u0645\u0646\u0647\u0627. "
        "\u0627\u0644\u0628\u064A\u0627\u0646\u0627\u062A \u0627\u0644\u0634\u062E\u0635\u064A\u0629: \u0643\u0644 \u0628\u064A\u0627\u0646 \u064A\u062A\u0639\u0644\u0642 \u0628\u0634\u062E\u0635 \u0637\u0628\u064A\u0639\u064A \u0645\u062D\u062F\u062F \u0627\u0644\u0647\u0648\u064A\u0629.\n\n"
        "\u0627\u0644\u0645\u0627\u062F\u0629 2 - \u0646\u0637\u0627\u0642 \u0627\u0644\u062A\u0637\u0628\u064A\u0642\n"  # المادة 2 - نطاق التطبيق
        "\u064A\u0633\u0631\u064A \u0647\u0630\u0627 \u0627\u0644\u0646\u0638\u0627\u0645 \u0639\u0644\u0649 \u062C\u0645\u064A\u0639 \u0627\u0644\u062C\u0647\u0627\u062A \u0627\u0644\u062D\u0643\u0648\u0645\u064A\u0629 \u0648\u0627\u0644\u062E\u0627\u0635\u0629 \u0627\u0644\u062A\u064A \u062A\u0639\u0627\u0644\u062C \u0627\u0644\u0628\u064A\u0627\u0646\u0627\u062A \u0627\u0644\u0634\u062E\u0635\u064A\u0629 \u062F\u0627\u062E\u0644 \u0627\u0644\u0645\u0645\u0644\u0643\u0629.\n\n"
        "\u0627\u0644\u0645\u0627\u062F\u0629 3 - \u0627\u0644\u0645\u0648\u0627\u0641\u0642\u0629\n"  # المادة 3 - الموافقة
        "\u064A\u062C\u0628 \u0627\u0644\u062D\u0635\u0648\u0644 \u0639\u0644\u0649 \u0645\u0648\u0627\u0641\u0642\u0629 \u0635\u0627\u062D\u0628 \u0627\u0644\u0628\u064A\u0627\u0646\u0627\u062A \u0642\u0628\u0644 \u062C\u0645\u0639 \u0628\u064A\u0627\u0646\u0627\u062A\u0647 \u0627\u0644\u0634\u062E\u0635\u064A\u0629 \u0623\u0648 \u0645\u0639\u0627\u0644\u062C\u062A\u0647\u0627. "
        "\u064A\u062C\u0648\u0632 \u0644\u0635\u0627\u062D\u0628 \u0627\u0644\u0628\u064A\u0627\u0646\u0627\u062A \u0633\u062D\u0628 \u0645\u0648\u0627\u0641\u0642\u062A\u0647 \u0641\u064A \u0623\u064A \u0648\u0642\u062A."
    )
    doc = Document(
        doc_id="bench-legal-ar-001",
        source_type=SourceType.PDF,
        doc_type=DocType.POLICY,
        title="\u0646\u0638\u0627\u0645 \u062D\u0645\u0627\u064A\u0629 \u0627\u0644\u0628\u064A\u0627\u0646\u0627\u062A \u0627\u0644\u0634\u062E\u0635\u064A\u0629",  # نظام حماية البيانات الشخصية
        language="ar",
        text=text,
    )
    queries = [
        BenchmarkQuery(
            query_id="q-ar-001",
            text="\u0645\u0627 \u0647\u0648 \u0646\u0637\u0627\u0642 \u062A\u0637\u0628\u064A\u0642 \u0627\u0644\u0646\u0638\u0627\u0645\u061F",  # ما هو نطاق تطبيق النظام؟
            expected_doc_ids=["bench-legal-ar-001"],
        ),
    ]
    return BenchmarkRecord(doc_id=doc.doc_id, document=doc, queries=queries)
