"""Interactive CLI for querying the RAG pipeline.

Usage:
    python scripts/query.py
    python scripts/query.py --question "What are the financial highlights of 2023?"
    python scripts/query.py --question "..." --top-k 8 --stream
    python scripts/query.py --interactive

Via Make:
    make query Q="What is the FSR report about?"
"""

import argparse
import logging
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

logging.basicConfig(
    level=logging.WARNING,    # suppress verbose logs in CLI mode
    format="%(levelname)s %(name)s — %(message)s",
)

from src.services.rag.pipeline import ask, ask_stream  # noqa: E402


def print_response(response) -> None:
    print(f"\n{'='*60}")
    print(f"  Question: {response.question}")
    print(f"{'='*60}")
    print(f"\n{response.answer}\n")
    if response.sources:
        print(f"{'─'*60}")
        print(f"  Sources ({response.chunks_used} chunks used):")
        for i, src in enumerate(response.sources, 1):
            doc = src.doc_id.rsplit("/", 1)[-1]
            print(f"  [{i}] {doc} — Page {src.page_num} ({src.source}) "
                  f"[score: {src.combined_score:.3f}]")
            print(f"      \"{src.excerpt[:100]}...\"")
    print(f"{'='*60}\n")


def run_question(question: str, top_k: int, stream: bool) -> None:
    if stream:
        print(f"\nQuestion: {question}\n")
        print("Answer: ", end="", flush=True)
        for token in ask_stream(question, top_k=top_k):
            print(token, end="", flush=True)
        print("\n")
    else:
        response = ask(question, top_k=top_k)
        print_response(response)


def interactive_mode(top_k: int, stream: bool) -> None:
    print("\nEnterprise AI — RAG Query Interface")
    print("Type your question and press Enter. Type 'exit' to quit.\n")
    while True:
        try:
            question = input("Question: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye.")
            break
        if not question:
            continue
        if question.lower() in ("exit", "quit", "q"):
            print("Goodbye.")
            break
        run_question(question, top_k, stream)


def main() -> None:
    parser = argparse.ArgumentParser(description="Query the Enterprise AI RAG pipeline")
    parser.add_argument("--question", "-q", help="Question to ask")
    parser.add_argument("--top-k", type=int, default=5, help="Number of chunks to retrieve (default: 5)")
    parser.add_argument("--stream", action="store_true", help="Stream the response token by token")
    parser.add_argument("--interactive", "-i", action="store_true", help="Start interactive session")
    args = parser.parse_args()

    if args.interactive or not args.question:
        interactive_mode(args.top_k, args.stream)
    else:
        run_question(args.question, args.top_k, args.stream)


if __name__ == "__main__":
    main()
