"""Upload local files into the project MinIO instance.

Usage:
  python scripts/minio_upload.py <local-file-path> [local-file-path ...] [--bucket my-bucket] [--recursive]

Examples:
  python scripts/minio_upload.py ./data/example.pdf --bucket enterprise-ai-docs
  python scripts/minio_upload.py ./data/ --recursive --bucket enterprise-ai-docs

This uses MINIO_ROOT_USER / MINIO_ROOT_PASSWORD (from .env) and targets
http://localhost:9000 by default.
"""

import argparse
import os
import glob
import sys

from dotenv import load_dotenv
from minio import Minio
from minio.error import S3Error

load_dotenv()

# Reconfigure stdout/stderr to UTF-8 so non-ASCII filenames (e.g. Arabic)
# don't crash on Windows consoles using cp1252.
for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, "reconfigure"):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Upload files to MinIO")
    parser.add_argument("paths", nargs="+", help="Local file paths or directories to upload")
    parser.add_argument("--bucket", default="enterprise-ai-docs", help="Bucket name")
    parser.add_argument("--recursive", action="store_true", help="Recursively upload files from directories")
    parser.add_argument("--endpoint", default=os.getenv("MINIO_ENDPOINT", "localhost:9000"),
                        help="MinIO endpoint (host:port)")
    parser.add_argument("--access-key", default=os.getenv("MINIO_ROOT_USER", "admin"))
    parser.add_argument("--secret-key", default=os.getenv("MINIO_ROOT_PASSWORD", "devpassword123"))
    parser.add_argument("--secure", action="store_true", help="Use HTTPS (default is HTTP)")
    return parser.parse_args()


def get_files_to_upload(paths, recursive=False):
    files = []
    for path in paths:
        if os.path.isfile(path):
            files.append((path, os.path.basename(path)))
        elif os.path.isdir(path):
            if recursive:
                for root, dirs, filenames in os.walk(path):
                    for filename in filenames:
                        full_path = os.path.join(root, filename)
                        # Object name relative to the input directory
                        rel_path = os.path.relpath(full_path, os.path.dirname(path) or '.')
                        files.append((full_path, rel_path))
            else:
                for filename in os.listdir(path):
                    full_path = os.path.join(path, filename)
                    if os.path.isfile(full_path):
                        files.append((full_path, filename))
        else:
            print(f"Warning: {path} is not a file or directory, skipping.")
    return files


def main():
    args = parse_args()

    files = get_files_to_upload(args.paths, args.recursive)

    if not files:
        raise SystemExit("No files found to upload.")

    client = Minio(
        args.endpoint,
        access_key=args.access_key,
        secret_key=args.secret_key,
        secure=args.secure,
    )

    # Ensure bucket exists
    try:
        client.make_bucket(args.bucket)
        print(f"Created bucket: {args.bucket}")
    except S3Error as e:
        if e.code in ('BucketAlreadyExists', 'BucketAlreadyOwnedByYou'):
            pass
        else:
            raise

    for file_path, object_name in files:
        print(f"Uploading {file_path} -> {args.bucket}/{object_name} ...")
        client.fput_object(args.bucket, object_name, file_path)
    print("All uploads complete!")


if __name__ == "__main__":
    main()
